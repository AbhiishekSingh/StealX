"""Stockist side, part 1 (FINAL_MODULES_FEATURES §3–§4): workspace context and home, warehouses,
services, team (warehouse assignment and "may show prices"), today's stock, selling rates and the
owner's product approvals.

Every endpoint: permission checked on the server, company scope on every query, warehouse scope for
people without `warehouse.manage`, one audit event per change in the same transaction.
"""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app import permissions
from app.trade_common import terms_label
from app.admin_common import bad, get_setting, mask_tail, need_reason, notify, rec
from app.db import get_db, mark_stock_move
from app.deps import ClientCtx, Principal, client_ctx
from app.gst import clean, get_provider, gstin_problems, pan_matches_gstin
from app.models import OrgStatus, OverrideEffect, Scope, User, UserPermissionOverride, UserRole, UserStatus
from app.models_admin import (
    Deal, Dispute, MasterRecord, Order, OrgItem, Payment, ProductChange, Quote, RateHistory, Requirement, StockLine, StockMovement,
    Warehouse, WarehouseService, WarehouseUser,
)
from app.security import decrypt, encrypt, utcnow
from app.stockist_common import (
    SERVICES, all_warehouses, available, brand_name, buyer_visible, cutoff_passed, f, fresh, get_line, get_warehouse,
    hours_since, iso, master_of, masters, my_warehouse_ids, my_warehouses, needs_approval, next_no, not_found,
    org_people_with, stockist, today_start, window,
)

router = APIRouter(prefix="/api/v1/stockist", tags=["stockist"])
MAX_RATE = 500000  # ₹/MT sanity ceiling
FLAG_PCT = 15


# ================================================================ context, masters, home

@router.get("/context")
def context(p: Principal = Depends(stockist()), db: Session = Depends(get_db)):
    """Workspace context: what this person may do, their warehouses, counts for the sidebar."""
    org = p.user.org
    can = {k: p.perms.has(c) for k, c in (
        ("stock", "product.update"), ("approve", "product.approve"), ("show_price", "price.show"),
        ("quote", "price.negotiate"), ("negotiations", "negotiation.view"), ("deals", "deal.approve"),
        ("orders", "order.view"), ("dispatch", "dispatch.manage"), ("disputes", "dispute.respond"),
        ("team", "staff.manage"), ("warehouses", "warehouse.manage"), ("view", "product.view"),
        ("profile", "company.view"), ("company_manage", "company.manage"), ("support", "support.raise"))}
    can["rates"] = can["stock"] and can["show_price"]
    whs = my_warehouses(db, p)
    return {
        "org": {"id": str(org.id), "name": org.trade_name or org.legal_name, "status": org.status.value},
        "can": can, "all_warehouses": all_warehouses(p), "needs_approval": needs_approval(db, p),
        "warehouses": [{"id": str(w.id), "name": w.name, "city": w.city, "state": w.state} for w in whs],
        "counts": _counts(db, p, {w.id for w in whs}),
        "cutoff": get_setting(db, "stock_cutoff_time"), "cutoff_passed": cutoff_passed(db),
        "pay_terms": {"terms": org.default_pay_terms or "advance", "credit_days": org.default_credit_days,
                      "label": terms_label(org.default_pay_terms or "advance", org.default_credit_days)},
    }


class PayTermsIn(BaseModel):
    terms: str
    credit_days: int | None = None


@router.put("/payment-terms")
def set_pay_terms(body: PayTermsIn, p: Principal = Depends(stockist("company.manage")), ctx: ClientCtx = Depends(client_ctx),
                  db: Session = Depends(get_db)):
    """The company's usual payment terms: used for Buy at shown price and as the starting terms on new quotes.
    Deals already agreed keep the terms they were agreed on."""
    from app.trade_common import check_terms

    terms, days = check_terms(body.terms, body.credit_days)
    org = p.user.org
    before = {"terms": org.default_pay_terms, "credit_days": org.default_credit_days}
    org.default_pay_terms, org.default_credit_days = terms, days
    rec(db, p, ctx, "company.pay_terms", entity_type="organisation", entity_id=str(org.id),
        changes={"terms": [before["terms"], terms], "credit_days": [before["credit_days"], days]})
    db.commit()
    return {"terms": terms, "credit_days": days, "label": terms_label(terms, days)}


def _counts(db: Session, p: Principal, wh: set) -> dict:
    org = p.user.org_id
    out = {}
    if p.perms.has("product.update"):
        lines = db.execute(select(StockLine).where(StockLine.warehouse_id.in_(wh), StockLine.status != "sold_out")).scalars().all() if wh else []
        out["stock"] = sum(1 for s in lines if not fresh(s))
    if p.perms.has("product.approve"):
        out["approvals"] = db.scalar(select(func.count()).select_from(ProductChange).where(
            ProductChange.org_id == org, ProductChange.status == "pending")) or 0
    if p.perms.has("price.negotiate"):
        out["enquiries"] = len(_open_unquoted(db, p))
    if p.perms.has("deal.approve"):
        out["deals"] = db.scalar(select(func.count()).select_from(Deal).where(
            Deal.stockist_org_id == org, Deal.status == "awaiting_approval", Deal.stockist_decision == "pending")) or 0
    if p.perms.has("dispatch.manage"):
        from app.trade_common import latest_pending_ids

        pending = latest_pending_ids()
        q = select(func.count()).select_from(Order).join(Deal, Deal.id == Order.deal_id).where(
            Order.stockist_org_id == org, Order.status.in_(["paid", "to_dispatch"]) | Order.id.in_(pending))
        if not all_warehouses(p):
            q = q.where(Deal.warehouse_id.in_(wh) if wh else False)
        out["orders"] = db.scalar(q) or 0
    if p.perms.has("dispute.respond") or p.perms.has("deal.approve"):
        out["disputes"] = db.scalar(select(func.count()).select_from(Dispute).join(Order, Order.id == Dispute.order_id).where(
            Order.stockist_org_id == org, Dispute.status.in_(["open", "info_requested"]))) or 0
    from app.routers.buyer import _support_waiting

    out["support"] = _support_waiting(db, p.user.org_id)
    return out


def _open_unquoted(db: Session, p: Principal) -> list[Requirement]:
    org = p.user.org_id
    items = select(OrgItem.item_id).where(OrgItem.org_id == org)
    reqs = db.execute(select(Requirement).where(
        Requirement.status == "open", Requirement.open_until > utcnow(),
        or_(and_(Requirement.kind == "post", Requirement.item_id.in_(items)), and_(Requirement.kind == "direct", Requirement.target_org_id == org)),
    )).scalars().all()
    quoted = set(db.execute(select(Quote.requirement_id).where(Quote.stockist_org_id == org)).scalars())
    return [r for r in reqs if r.id not in quoted]


@router.get("/masters")
def stockist_masters(p: Principal = Depends(stockist()), db: Session = Depends(get_db)):
    cat_names = {c.code: c.name for c in masters(db, "category").values()}
    items = sorted(masters(db, "item").values(), key=lambda m: (m.sort, m.name))
    brands = sorted(masters(db, "manufacturer").values(), key=lambda m: m.sort)
    dealt = set(db.execute(select(OrgItem.item_id).where(OrgItem.org_id == p.user.org_id)).scalars())
    reasons = [m for m in masters(db, "reason").values() if m.status == "active"]
    return {
        "items": [{"id": str(m.id), "name": m.name, "category": cat_names.get(m.data.get("category"), m.data.get("category")),
                   "product": m.data.get("product"), "grade": m.data.get("grade"), "size": m.data.get("size"), "dealt": m.id in dealt}
                  for m in items if m.status == "active"],
        "brands": [{"id": str(b.id), "name": b.name, "short": brand_name(b)} for b in brands if b.status == "active"],
        "reasons": {k: [r.name for r in sorted(reasons, key=lambda r: r.sort) if r.data.get("list") == k]
                    for k in ("product_rejection", "deal_rejection", "cancellation")},
        "gst_pct": float(get_setting(db, "gst_percent")),
        "quote_validity_hours": get_setting(db, "quote_validity_hours"),
    }


@router.get("/home")
def home(p: Principal = Depends(stockist()), db: Session = Depends(get_db)):
    """Needs your action (most urgent first), today's figures, and my rate ticker."""
    org = p.user.org_id
    wh = my_warehouse_ids(db, p)
    actions = []
    c = _counts(db, p, wh)
    if c.get("deals"):
        actions.append({"kind": "deals", "title": f"{c['deals']} deal{'s' if c['deals'] > 1 else ''} waiting for your approval", "link": "/stockist/deals", "urgent": True})
    if c.get("orders"):
        actions.append({"kind": "orders", "title": f"{c['orders']} paid order{'s' if c['orders'] > 1 else ''} to dispatch", "link": "/stockist/orders", "urgent": True})
    if c.get("disputes"):
        actions.append({"kind": "disputes", "title": f"{c['disputes']} open dispute{'s' if c['disputes'] > 1 else ''}", "link": "/stockist/disputes", "urgent": True})
    if c.get("approvals"):
        actions.append({"kind": "approvals", "title": f"{c['approvals']} stock change{'s' if c['approvals'] > 1 else ''} waiting for approval", "link": "/stockist/approvals"})
    if c.get("enquiries"):
        actions.append({"kind": "enquiries", "title": f"{c['enquiries']} enquir{'ies' if c['enquiries'] > 1 else 'y'} with no quote from us", "link": "/stockist/enquiries"})
    if p.perms.has("price.negotiate"):
        turn = _my_turn_count(db, org)
        if turn:
            actions.append({"kind": "negotiations", "title": f"{turn} buyer counter-offer{'s' if turn > 1 else ''} to answer", "link": "/stockist/enquiries?tab=negotiating", "urgent": True})
    if c.get("stock"):
        actions.append({"kind": "stock", "title": f"{c['stock']} stock line{'s' if c['stock'] > 1 else ''} not confirmed today"
                        + (" (hidden from buyers)" if cutoff_passed(db) else f" (cutoff {get_setting(db, 'stock_cutoff_time')})"),
                        "link": "/stockist/stock", "urgent": cutoff_passed(db)})
    if not p.perms.has("product.approve"):
        mine = db.execute(select(ProductChange).where(ProductChange.submitted_by == p.user.id, ProductChange.status == "rejected",
                                                      ProductChange.decided_at > window(3))).scalars().all()
        if mine:
            actions.append({"kind": "rejected", "title": f"{len(mine)} of your stock changes rejected by the owner", "link": "/stockist/approvals?tab=mine"})
    actions.sort(key=lambda a: not a.get("urgent"))

    lines = db.execute(select(StockLine).where(StockLine.warehouse_id.in_(wh))).scalars().all() if wh else []
    live = [s for s in lines if s.status != "sold_out"]
    d0 = today_start()
    paid_today = db.scalar(select(func.coalesce(func.sum(Payment.amount), 0)).join(Order, Order.id == Payment.order_id).where(
        Order.stockist_org_id == org, Payment.status == "success", Payment.at >= d0)) or 0
    figures = {
        "stock_mt": round(sum(available(s) for s in live), 1),
        "lines": len(live), "fresh": sum(1 for s in live if fresh(s)),
        "shown": sum(1 for s in live if s.show_price),
        "held_mt": round(sum(float(s.held_mt or 0) for s in lines), 1),
        "payments_today": float(paid_today),
    }
    ticker = _ticker(db, lines)
    return {"actions": actions, "figures": figures, "ticker": ticker}


def _my_turn_count(db: Session, org) -> int:
    last = _last_actions(db, org)
    return sum(1 for q in last.values() if q.side == "buyer" and q.action == "counter")


def _last_actions(db: Session, org) -> dict:
    out = {}
    for q in db.execute(select(Quote).where(Quote.stockist_org_id == org).order_by(Quote.created_at)).scalars():
        out[q.requirement_id] = q
    reqs = {r.id: r for r in db.execute(select(Requirement).where(Requirement.id.in_(list(out)))).scalars()} if out else {}
    return {k: v for k, v in out.items() if reqs.get(k) and reqs[k].status == "open"}


def _ticker(db: Session, lines: list[StockLine]) -> list[dict]:
    if not lines:
        return []
    items = masters(db, "item")
    brands = masters(db, "manufacturer")
    whs = {w.id: w for w in db.execute(select(Warehouse).where(Warehouse.id.in_({s.warehouse_id for s in lines}))).scalars()}
    prev = _previous_rates(db, [s.id for s in lines])
    out = []
    for s in lines:
        if s.status == "sold_out":
            continue
        pr = prev.get(s.id)
        out.append({"id": str(s.id), "item": items[s.item_id].name if s.item_id in items else "?", "brand": brand_name(brands.get(s.brand_id)),
                    "warehouse": whs[s.warehouse_id].name, "rate": f(s.rate), "prev": pr,
                    "change_pct": round((float(s.rate) - pr) / pr * 100, 2) if pr else None, "show_price": s.show_price})
    out.sort(key=lambda x: -abs(x["change_pct"] or 0))
    return out[:12]


def _previous_rates(db: Session, line_ids: list) -> dict:
    """Rate before today's for each line (from the append-only rate history)."""
    if not line_ids:
        return {}
    d0 = today_start()
    rows = db.execute(select(RateHistory.stock_line_id, RateHistory.rate, RateHistory.recorded_at)
                      .where(RateHistory.stock_line_id.in_(line_ids), RateHistory.recorded_at < d0)
                      .order_by(RateHistory.stock_line_id, RateHistory.recorded_at.desc())).all()
    out = {}
    for lid, rate, _ in rows:
        out.setdefault(lid, float(rate))
    return out


# ================================================================ warehouses (K1) + services (K5)

def _services(db: Session, wid) -> dict:
    rows = {s.service: s for s in db.execute(select(WarehouseService).where(WarehouseService.warehouse_id == wid)).scalars()}
    return {k: {"mode": rows[k].mode, "rate": f(rows[k].rate)} if k in rows else {"mode": "not_offered", "rate": None} for k in SERVICES}


@router.get("/warehouses")
def warehouses(p: Principal = Depends(stockist("product.view")), db: Session = Depends(get_db)):
    whs = my_warehouses(db, p, include_inactive=all_warehouses(p))
    ids = [w.id for w in whs]
    people = {}
    for wid, u in db.execute(select(WarehouseUser.warehouse_id, User).join(User, User.id == WarehouseUser.user_id)
                             .where(WarehouseUser.warehouse_id.in_(ids))).all() if ids else []:
        people.setdefault(wid, []).append({"id": str(u.id), "name": u.full_name, "status": u.status.value})
    lines = db.execute(select(StockLine).where(StockLine.warehouse_id.in_(ids))).scalars().all() if ids else []
    out = []
    for w in whs:
        mine = [s for s in lines if s.warehouse_id == w.id and s.status != "sold_out"]
        out.append({"id": str(w.id), "name": w.name, "city": w.city, "state": w.state, "address": w.address,
                    "gstin": mask_tail(w.gstin_last4, 15), "status": w.status, "people": people.get(w.id, []),
                    "lines": len(mine), "fresh": sum(1 for s in mine if fresh(s)), "stock_mt": round(sum(available(s) for s in mine), 1),
                    "services": _services(db, w.id)})
    return out


class GstinIn(BaseModel):
    gstin: str = Field(max_length=20)


def _check_gstin(p: Principal, gstin: str) -> str:
    g = clean(gstin)
    probs = gstin_problems(g)
    if probs:
        raise bad(422, "bad_gstin", probs[0])
    pan = decrypt(p.user.org.pan_enc) if p.user.org.pan_enc else None
    if not pan or not pan_matches_gstin(pan, g):
        raise bad(422, "gstin_other_pan", "This GSTIN belongs to a different PAN. A warehouse must be registered under your company's PAN.")
    return g


@router.post("/warehouses/lookup")
def warehouse_lookup(body: GstinIn, p: Principal = Depends(stockist("warehouse.manage")), ctx: ClientCtx = Depends(client_ctx),
                     db: Session = Depends(get_db)):
    g = _check_gstin(p, body.gstin)
    data = get_provider().gst(g)
    if data.get("status") != "Active":
        raise bad(422, "gst_inactive", f"This GST registration is {data.get('status', 'not active').lower()}. Only active registrations can be used.")
    rec(db, p, ctx, "warehouse.gst_lookup", entity_type="organisation", entity_id=str(p.user.org_id), meta={"gstin_last4": g[-4:]})
    db.commit()
    places = [data.get("principal_place")] + list(data.get("additional_places") or [])
    return {"state": data.get("state"), "places": [x for x in places if x], "source": data.get("source")}


class WarehouseIn(BaseModel):
    gstin: str = Field(max_length=20)
    name: str = Field(min_length=2, max_length=120)
    address: str = Field(min_length=5, max_length=500)
    city: str = Field(min_length=2, max_length=80)
    user_ids: list[uuid.UUID] = []


@router.post("/warehouses")
def add_warehouse(body: WarehouseIn, p: Principal = Depends(stockist("warehouse.manage")), ctx: ClientCtx = Depends(client_ctx),
                  db: Session = Depends(get_db)):
    g = _check_gstin(p, body.gstin)
    data = get_provider().gst(g)
    if data.get("status") != "Active":
        raise bad(422, "gst_inactive", "Only an active GST registration can be used for a warehouse.")
    name = body.name.strip()
    if db.scalar(select(func.count()).select_from(Warehouse).where(Warehouse.org_id == p.user.org_id, func.lower(Warehouse.name) == name.lower())):
        raise bad(409, "duplicate_name", "You already have a warehouse with this name.")
    w = Warehouse(org_id=p.user.org_id, name=name, address=body.address.strip(), city=body.city.strip(), state=data.get("state") or "",
                  gstin_enc=encrypt(g), gstin_last4=g[-4:])
    db.add(w)
    db.flush()
    assigned = _assign(db, p, w, body.user_ids)
    rec(db, p, ctx, "warehouse.add", entity_type="warehouse", entity_id=str(w.id),
        changes={"name": name, "city": w.city, "state": w.state, "gstin_last4": g[-4:], "people": assigned})
    db.commit()
    return {"id": str(w.id)}


def _assign(db: Session, p: Principal, w: Warehouse, user_ids: list) -> list[str]:
    names = []
    for uid in set(user_ids):
        u = db.get(User, uid)
        if not u or u.org_id != p.user.org_id or u.status in (UserStatus.deactivated,):
            raise bad(422, "bad_person", "Choose people from your own team.")
        db.merge(WarehouseUser(warehouse_id=w.id, user_id=u.id))
        names.append(u.full_name)
    return names


class PeopleIn(BaseModel):
    user_ids: list[uuid.UUID]


@router.put("/warehouses/{wid}/people")
def warehouse_people(wid: uuid.UUID, body: PeopleIn, p: Principal = Depends(stockist("warehouse.manage")),
                     ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    w = get_warehouse(db, p, ctx, wid)
    before = {str(x) for x in db.execute(select(WarehouseUser.user_id).where(WarehouseUser.warehouse_id == w.id)).scalars()}
    for wu in db.execute(select(WarehouseUser).where(WarehouseUser.warehouse_id == w.id)).scalars():
        if wu.user_id not in body.user_ids:
            db.delete(wu)
    db.flush()
    _assign(db, p, w, body.user_ids)
    after = {str(x) for x in body.user_ids}
    if before != after:
        rec(db, p, ctx, "warehouse.people", entity_type="warehouse", entity_id=str(w.id),
            changes={"people": [sorted(before), sorted(after)]})
    db.commit()
    return {"ok": True}


class WhStatusIn(BaseModel):
    active: bool
    reason: str | None = None


@router.post("/warehouses/{wid}/status")
def warehouse_status(wid: uuid.UUID, body: WhStatusIn, p: Principal = Depends(stockist("warehouse.manage")),
                     ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    w = db.get(Warehouse, wid)
    if not w or w.org_id != p.user.org_id:
        raise not_found(p, ctx, "warehouse", wid, w.org_id if w else None)
    reason = need_reason(body.reason, "changing the warehouse status")
    if not body.active:
        held = db.scalar(select(func.coalesce(func.sum(StockLine.held_mt), 0)).where(StockLine.warehouse_id == w.id)) or 0
        if float(held):
            raise bad(409, "stock_held", "Stock at this warehouse is held for deals. Finish or cancel those deals first.")
    new = "active" if body.active else "inactive"
    if new != w.status:
        rec(db, p, ctx, "warehouse.status", entity_type="warehouse", entity_id=str(w.id), reason=reason, changes={"status": [w.status, new]})
        w.status = new
    db.commit()
    return {"status": w.status}


class ServiceIn(BaseModel):
    mode: str
    rate: float | None = None


@router.put("/warehouses/{wid}/services")
def set_services(wid: uuid.UUID, body: dict[str, ServiceIn], p: Principal = Depends(stockist("warehouse.manage")),
                 ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Services I offer at this warehouse, priced per MT. They pre-fill every quote and can be changed on a quote."""
    w = get_warehouse(db, p, ctx, wid)
    before = _services(db, w.id)
    for k, v in body.items():
        if k not in SERVICES:
            raise bad(422, "bad_service", "Unknown service.")
        if v.mode not in ("free", "per_mt", "on_request", "not_offered"):
            raise bad(422, "bad_mode", "Choose Free, ₹ per MT, On request or Not offered.")
        rate = None
        if v.mode == "per_mt":
            if v.rate is None or not (0 < v.rate <= 20000):
                raise bad(422, "bad_rate", f"{k.title()}: enter a rate between ₹1 and ₹20,000 per MT.")
            rate = round(v.rate, 2)
        row = db.get(WarehouseService, (w.id, k)) or WarehouseService(warehouse_id=w.id, service=k)
        row.mode, row.rate, row.updated_by, row.updated_at = v.mode, rate, p.user.id, utcnow()
        db.add(row)
    db.flush()
    after = _services(db, w.id)
    if before != after:
        rec(db, p, ctx, "warehouse.services", entity_type="warehouse", entity_id=str(w.id),
            changes={k: [before[k], after[k]] for k in SERVICES if before[k] != after[k]})
    db.commit()
    return after


# ================================================================ team: warehouses and "may show prices" (§3.4)

@router.get("/team")
def team(p: Principal = Depends(stockist("staff.manage")), db: Session = Depends(get_db)):
    org = p.user.org_id
    whs = {w.id: w for w in db.execute(select(Warehouse).where(Warehouse.org_id == org)).scalars()}
    assign = {}
    for wu in db.execute(select(WarehouseUser).where(WarehouseUser.warehouse_id.in_(list(whs)))).scalars() if whs else []:
        assign.setdefault(wu.user_id, []).append(str(wu.warehouse_id))
    out = []
    for u in db.execute(select(User).where(User.org_id == org).order_by(User.full_name)).scalars():
        eff = permissions.effective(db, u) if u.status == UserStatus.active else None
        is_owner = u.id == p.user.id or (eff is not None and eff.has("staff.manage"))
        out.append({"id": str(u.id), "name": u.full_name, "phone": u.phone, "status": u.status.value,
                    "roles": [r.role.name for r in db.execute(select(UserRole).where(UserRole.user_id == u.id)).scalars()],
                    "warehouse_ids": assign.get(u.id, []), "owner": is_owner,
                    "price_allowed": _price_allowed(db, u), "last_login_at": iso(u.last_login_at)})
    return {"people": out, "warehouses": [{"id": str(w.id), "name": w.name, "city": w.city} for w in whs.values() if w.status == "active"]}


def _price_allowed(db: Session, u: User) -> bool:
    return not db.scalar(select(func.count()).select_from(UserPermissionOverride).where(
        UserPermissionOverride.user_id == u.id, UserPermissionOverride.permission_code == "price.show",
        UserPermissionOverride.effect == OverrideEffect.revoke,
        or_(UserPermissionOverride.expires_at.is_(None), UserPermissionOverride.expires_at > utcnow())))


def _staff(db: Session, p: Principal, ctx: ClientCtx, uid: uuid.UUID) -> User:
    u = db.get(User, uid)
    if not u or u.org_id != p.user.org_id:
        raise not_found(p, ctx, "user", uid, u.org_id if u else None)
    if u.id == p.user.id or permissions.effective(db, u).has("staff.manage"):
        raise bad(409, "owner", "Owners' own rights are managed by Steel Exchange support.")
    return u


class WhIdsIn(BaseModel):
    warehouse_ids: list[uuid.UUID]


@router.put("/team/{uid}/warehouses")
def team_warehouses(uid: uuid.UUID, body: WhIdsIn, p: Principal = Depends(stockist("staff.manage")),
                    ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    u = _staff(db, p, ctx, uid)
    org_wh = set(db.execute(select(Warehouse.id).where(Warehouse.org_id == p.user.org_id, Warehouse.status == "active")).scalars())
    if any(w not in org_wh for w in body.warehouse_ids):
        raise bad(422, "bad_warehouse", "Choose warehouses of your own company.")
    before = sorted(str(x) for x in db.execute(select(WarehouseUser.warehouse_id).where(WarehouseUser.user_id == u.id)).scalars())
    for wu in db.execute(select(WarehouseUser).where(WarehouseUser.user_id == u.id)).scalars():
        if wu.warehouse_id not in body.warehouse_ids:
            db.delete(wu)
    db.flush()
    for wid in set(body.warehouse_ids):
        db.merge(WarehouseUser(warehouse_id=wid, user_id=u.id))
    after = sorted(str(x) for x in set(body.warehouse_ids))
    if before != after:
        rec(db, p, ctx, "staff.warehouses", entity_type="user", entity_id=str(u.id), changes={"warehouses": [before, after]})
        notify(db, [u.id], "warehouses_changed", "Your warehouses were changed", "Open Today's stock to see the warehouses you work on.", "/stockist/stock")
    db.commit()
    return {"warehouse_ids": after}


class PriceIn(BaseModel):
    allowed: bool


@router.put("/team/{uid}/show-price")
def team_show_price(uid: uuid.UUID, body: PriceIn, p: Principal = Depends(stockist("staff.manage", "price.show")),
                    ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Owner allows or blocks "Show price to buyers" for one Stockist admin (a personal override, logged)."""
    u = _staff(db, p, ctx, uid)
    now_allowed = _price_allowed(db, u)
    if now_allowed == body.allowed:
        return {"allowed": now_allowed}
    if body.allowed:
        for o in db.execute(select(UserPermissionOverride).where(
                UserPermissionOverride.user_id == u.id, UserPermissionOverride.permission_code == "price.show",
                UserPermissionOverride.effect == OverrideEffect.revoke)).scalars():
            db.delete(o)
    else:
        db.add(UserPermissionOverride(user_id=u.id, permission_code="price.show", effect=OverrideEffect.revoke, scope=Scope.own_org,
                                      granted_by=p.user.id, reason="Owner blocked showing prices"))
    u.perm_version += 1
    rec(db, p, ctx, "staff.show_price", entity_type="user", entity_id=str(u.id), changes={"price.show": [now_allowed, body.allowed]})
    notify(db, [u.id], "rights_changed", "You may now show prices to buyers" if body.allowed else "Showing prices to buyers was turned off for you",
           None, "/stockist/stock")
    db.commit()
    permissions.invalidate(u.id)
    return {"allowed": body.allowed}


# ================================================================ today's stock (K2)

_CATS: dict = {}


def _cat(db, code):
    if code not in _CATS:
        m = db.execute(select(MasterRecord).where(MasterRecord.kind == "category", MasterRecord.code == code)).scalar()
        _CATS[code] = m.name if m else code
    return _CATS[code]


def _line_out(db, s: StockLine, items, brands, whs, prev, pending, trend) -> dict:
    it = items.get(s.item_id)
    pc = pending.get(s.id)
    return {
        "id": str(s.id), "version": s.version, "warehouse_id": str(s.warehouse_id), "warehouse": whs[s.warehouse_id].name,
        "item_id": str(s.item_id), "item": it.name if it else "?", "category": _cat(db, (it.data or {}).get("category")) if it else None,
        "size": (it.data or {}).get("size") if it else None, "brand_id": str(s.brand_id) if s.brand_id else None,
        "brand": brand_name(brands.get(s.brand_id)), "qty_mt": f(s.qty_mt), "held_mt": f(s.held_mt), "available_mt": available(s),
        "rate": f(s.rate), "last_rate": prev.get(s.id), "show_price": s.show_price, "status": s.status, "fresh": fresh(s),
        "buyer_visible": buyer_visible(db, s), "qty_confirmed_at": iso(s.qty_confirmed_at), "rate_updated_at": iso(s.rate_updated_at),
        "updated_at": iso(s.updated_at), "trend": trend.get(s.id, []),
        "pending": {"id": str(pc.id), "change": pc.change, "kind": pc.kind, "at": iso(pc.submitted_at)} if pc else None,
    }


def _trend(db: Session, ids: list, days: int = 7) -> dict:
    if not ids:
        return {}
    rows = db.execute(select(RateHistory.stock_line_id, func.date(RateHistory.recorded_at), func.max(RateHistory.rate))
                      .where(RateHistory.stock_line_id.in_(ids), RateHistory.recorded_at >= window(days))
                      .group_by(RateHistory.stock_line_id, func.date(RateHistory.recorded_at))
                      .order_by(func.date(RateHistory.recorded_at))).all()
    out = {}
    for lid, _, r in rows:
        out.setdefault(lid, []).append(float(r))
    return out


@router.get("/stock")
def stock(warehouse_id: uuid.UUID | None = None, q: str | None = None, view: str = "all",
          p: Principal = Depends(stockist("product.view")), db: Session = Depends(get_db)):
    _CATS.clear()  # category names are looked up once per request
    wh = my_warehouse_ids(db, p)
    if warehouse_id:
        wh = wh & {warehouse_id}
    lines = db.execute(select(StockLine).where(StockLine.warehouse_id.in_(wh))).scalars().all() if wh else []
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    whs = {w.id: w for w in db.execute(select(Warehouse).where(Warehouse.org_id == p.user.org_id)).scalars()}
    if q:
        t = q.lower()
        lines = [s for s in lines if t in (items[s.item_id].name.lower() if s.item_id in items else "") or t in (brand_name(brands.get(s.brand_id)) or "").lower()]
    pending = {c.stock_line_id: c for c in db.execute(select(ProductChange).where(
        ProductChange.org_id == p.user.org_id, ProductChange.status == "pending", ProductChange.stock_line_id.isnot(None))).scalars()}
    if view == "stale":
        lines = [s for s in lines if not fresh(s) and s.status != "sold_out"]
    elif view == "shown":
        lines = [s for s in lines if s.show_price]
    elif view == "sold_out":
        lines = [s for s in lines if s.status == "sold_out"]
    elif view == "pending":
        lines = [s for s in lines if s.id in pending]
    ids = [s.id for s in lines]
    prev, trend = _previous_rates(db, ids), _trend(db, ids)
    out = [_line_out(db, s, items, brands, whs, prev, pending, trend) for s in lines]
    out.sort(key=lambda r: (r["warehouse"], r["item"], r["brand"] or ""))
    new_pending = db.execute(select(ProductChange).where(ProductChange.org_id == p.user.org_id, ProductChange.status == "pending",
                                                         ProductChange.kind == "new_line", ProductChange.warehouse_id.in_(wh))).scalars().all() if wh else []
    return {
        "lines": out,
        "new_pending": [{"id": str(c.id), "warehouse": whs[c.warehouse_id].name, "item": items[c.item_id].name if c.item_id in items else "?",
                         "brand": brand_name(brands.get(c.brand_id)), "change": c.change, "at": iso(c.submitted_at)} for c in new_pending],
        "cutoff": get_setting(db, "stock_cutoff_time"), "cutoff_passed": cutoff_passed(db), "needs_approval": needs_approval(db, p),
        "can_show_price": p.perms.has("price.show"), "can_update": p.perms.has("product.update"),
    }


class NewLineIn(BaseModel):
    warehouse_id: uuid.UUID
    item_id: uuid.UUID
    brand_id: uuid.UUID
    qty_mt: float = Field(ge=0, le=100000)
    rate: float | None = None
    show_price: bool = False


def _rate_ok(rate) -> float:
    if rate is None:
        raise bad(422, "rate_required", "Enter a rate. Every stock line needs a rate, even when it isn't shown to buyers.")
    if not (0 < rate <= MAX_RATE):
        raise bad(422, "bad_rate", f"Enter a rate between ₹1 and ₹{MAX_RATE:,} per MT.")
    return round(float(rate), 2)


def _history(db: Session, s: StockLine, w: Warehouse, by, how: str, batch: str | None = None, approved_by=None):
    db.add(RateHistory(stock_line_id=s.id, org_id=s.org_id, warehouse_id=s.warehouse_id, item_id=s.item_id, brand_id=s.brand_id,
                       city=w.city, state=w.state, rate=s.rate, qty_mt=s.qty_mt, show_price=s.show_price,
                       recorded_at=utcnow(), recorded_by=by, how=how, batch=batch, approved_by=approved_by))


def _ensure_dealt(db: Session, p: Principal, ctx: ClientCtx, org_id, item_id):
    if not db.get(OrgItem, (org_id, item_id)):
        db.add(OrgItem(org_id=org_id, item_id=item_id))
        rec(db, p, ctx, "company.item_added", entity_type="organisation", entity_id=str(org_id), meta={"item_id": str(item_id)})


def _owners(db: Session, org_id) -> list:
    return [u.id for u in org_people_with(db, org_id, "product.approve")]


@router.post("/stock/lines")
def add_line(body: NewLineIn, p: Principal = Depends(stockist("product.update")), ctx: ClientCtx = Depends(client_ctx),
             db: Session = Depends(get_db)):
    w = get_warehouse(db, p, ctx, body.warehouse_id)
    item = master_of(db, "item", body.item_id, "item")
    brand = master_of(db, "manufacturer", body.brand_id, "brand")
    rate = _rate_ok(body.rate)
    if body.show_price and not p.perms.has("price.show"):
        raise bad(403, "price_not_allowed", "Your owner hasn't allowed you to show prices to buyers.")
    dup = db.scalar(select(func.count()).select_from(StockLine).where(StockLine.warehouse_id == w.id, StockLine.item_id == item.id,
                                                                      StockLine.brand_id == brand.id))
    dup_pending = db.scalar(select(func.count()).select_from(ProductChange).where(
        ProductChange.warehouse_id == w.id, ProductChange.item_id == item.id, ProductChange.brand_id == brand.id,
        ProductChange.kind == "new_line", ProductChange.status == "pending"))
    if dup or dup_pending:
        raise bad(409, "duplicate_line", f"{item.name} ({brand_name(brand)}) is already listed at {w.name}. Update that line instead.")
    if needs_approval(db, p):
        pc = ProductChange(org_id=p.user.org_id, warehouse_id=w.id, item_id=item.id, brand_id=brand.id, kind="new_line",
                           change={"qty_mt": body.qty_mt, "rate": rate, "show_price": body.show_price}, submitted_by=p.user.id)
        db.add(pc)
        db.flush()
        rec(db, p, ctx, "stock.change_submitted", entity_type="product_change", entity_id=str(pc.id),
            changes={"kind": "new_line", "item": item.name, "brand": brand_name(brand), "warehouse": w.name, "qty_mt": body.qty_mt, "rate": rate})
        notify(db, _owners(db, p.user.org_id), "product_approval", f"New stock line waiting: {item.name} ({brand_name(brand)})",
               f"{p.user.full_name} added it at {w.name}.", "/stockist/approvals")
        db.commit()
        return {"status": "waiting_approval", "change_id": str(pc.id)}
    now = utcnow()
    s = StockLine(org_id=p.user.org_id, warehouse_id=w.id, item_id=item.id, brand_id=brand.id, qty_mt=body.qty_mt, rate=rate,
                  show_price=body.show_price, status="live" if body.qty_mt > 0 else "sold_out", updated_by=p.user.id, updated_at=now,
                  rate_updated_at=now, qty_confirmed_at=now, held_mt=0, version=1)
    db.add(s)
    db.flush()
    _history(db, s, w, p.user.id, "new")
    _ensure_dealt(db, p, ctx, p.user.org_id, item.id)
    rec(db, p, ctx, "stock.line_add", entity_type="stock_line", entity_id=str(s.id),
        changes={"item": item.name, "brand": brand_name(brand), "warehouse": w.name, "qty_mt": body.qty_mt, "rate": rate, "show_price": body.show_price})
    db.commit()
    return {"status": "live", "id": str(s.id)}


class LineEdit(BaseModel):
    id: uuid.UUID
    version: int
    qty_mt: float | None = Field(default=None, ge=0, le=100000)
    rate: float | None = None
    show_price: bool | None = None
    confirm: bool = False  # confirm today's quantity even if unchanged


class SaveIn(BaseModel):
    lines: list[LineEdit] = Field(min_length=1, max_length=500)


@router.post("/stock/save")
def save_stock(body: SaveIn, p: Principal = Depends(stockist("product.update")), ctx: ClientCtx = Depends(client_ctx),
               db: Session = Depends(get_db)):
    """Save Today's stock. Quantity changes (or an explicit confirm) mark today's quantity as confirmed.
    All rows are checked first; if any row fails nothing is saved."""
    approval = needs_approval(db, p)
    lines, problems = [], []
    for e in body.lines:
        s = get_line(db, p, ctx, e.id)
        label = f"{masters(db, 'item').get(s.item_id).name} at {db.get(Warehouse, s.warehouse_id).name}"
        if s.version != e.version:
            problems.append({"id": str(s.id), "message": f"{label} was changed by someone else. Reload to see the latest."})
            continue
        if e.rate is not None:
            try:
                _rate_ok(e.rate)
            except Exception as ex:  # noqa: BLE001
                problems.append({"id": str(s.id), "message": f"{label}: {ex.detail['message']}"})
                continue
        if e.qty_mt is not None and e.qty_mt < float(s.held_mt or 0):
            problems.append({"id": str(s.id), "message": f"{label}: quantity can't go below {float(s.held_mt):g} MT held for deals."})
            continue
        if e.show_price is not None and e.show_price != s.show_price and not p.perms.has("price.show"):
            problems.append({"id": str(s.id), "message": f"{label}: your owner hasn't allowed you to show prices to buyers."})
            continue
        lines.append((s, e))
    if problems:
        raise bad(409, "save_refused", "Nothing was saved. Fix these rows and try again.", rows=problems)

    now, live, waiting = utcnow(), 0, 0
    batch = next_no("STK") if len(lines) > 1 else None
    whs = {w.id: w for w in db.execute(select(Warehouse).where(Warehouse.org_id == p.user.org_id)).scalars()}
    for s, e in lines:
        new = {"qty_mt": e.qty_mt if e.qty_mt is not None else float(s.qty_mt), "rate": round(e.rate, 2) if e.rate is not None else float(s.rate),
               "show_price": e.show_price if e.show_price is not None else s.show_price}
        old = {"qty_mt": float(s.qty_mt), "rate": float(s.rate), "show_price": s.show_price}
        diff = {k: [old[k], new[k]] for k in new if old[k] != new[k]}
        qty_changed = "qty_mt" in diff
        if not diff:
            if e.confirm:  # confirming an unchanged quantity is a statement, not a change: no approval needed
                s.qty_confirmed_at, s.updated_at, s.updated_by = now, now, p.user.id
                if s.status == "hidden_cutoff":
                    s.status = "live"
                s.version += 1
                rec(db, p, ctx, "stock.confirm", entity_type="stock_line", entity_id=str(s.id))
                live += 1
            continue
        if approval:
            for old_pc in db.execute(select(ProductChange).where(ProductChange.stock_line_id == s.id, ProductChange.status == "pending")).scalars():
                old_pc.status = "withdrawn"
            pc = ProductChange(org_id=s.org_id, warehouse_id=s.warehouse_id, item_id=s.item_id, brand_id=s.brand_id, stock_line_id=s.id,
                               kind="update", change={**diff, "_version": s.version, "_confirm": bool(e.confirm or qty_changed)},
                               submitted_by=p.user.id, batch=batch)
            db.add(pc)
            db.flush()
            rec(db, p, ctx, "stock.change_submitted", entity_type="product_change", entity_id=str(pc.id), changes=diff, meta={"line": str(s.id)})
            waiting += 1
            continue
        _apply(s, new, now, p.user.id, confirm=e.confirm or qty_changed, rate_changed="rate" in diff)
        _history(db, s, whs[s.warehouse_id], p.user.id, "manual", batch)
        rec(db, p, ctx, "stock.update", entity_type="stock_line", entity_id=str(s.id), changes=diff, meta={"batch": batch} if batch else None)
        live += 1
    if waiting:
        notify(db, _owners(db, p.user.org_id), "product_approval", f"{waiting} stock change{'s' if waiting > 1 else ''} waiting for your approval",
               f"From {p.user.full_name}.", "/stockist/approvals")
    db.commit()
    return {"saved": live, "waiting_approval": waiting, "batch": batch}


def _apply(s: StockLine, new: dict, now, by, *, confirm: bool, rate_changed: bool):
    s.qty_mt, s.rate, s.show_price = new["qty_mt"], new["rate"], new["show_price"]
    if rate_changed:
        s.rate_updated_at = now
    if confirm:
        s.qty_confirmed_at = now
    available_now = float(s.qty_mt) - float(s.held_mt or 0)
    if available_now <= 0:
        s.status = "sold_out"
    elif s.status in ("sold_out", "hidden_cutoff") and (confirm or fresh(s)):
        s.status = "live"
    s.updated_at, s.updated_by = now, by
    s.version += 1


@router.get("/stock/{lid}/movements")
def movements(lid: uuid.UUID, p: Principal = Depends(stockist("product.view", "product.update", any_of=True)), ctx: ClientCtx = Depends(client_ctx),
              db: Session = Depends(get_db)):
    """Every quantity change of one line, newest first (append-only record, C10)."""
    s = get_line(db, p, ctx, lid)
    rows = db.execute(select(StockMovement).where(StockMovement.stock_line_id == s.id).order_by(StockMovement.at.desc()).limit(200)).scalars().all()
    people = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({r.actor for r in rows if r.actor}))).scalars()} if rows else {}
    return [{"at": iso(r.at), "reason": r.reason, "ref": r.ref, "old_qty": f(r.old_qty), "new_qty": f(r.new_qty), "delta": f(r.delta),
             "by": people.get(r.actor)} for r in rows]


@router.post("/stock/{lid}/sold-out")
def sold_out(lid: uuid.UUID, p: Principal = Depends(stockist("product.update")), ctx: ClientCtx = Depends(client_ctx),
             db: Session = Depends(get_db)):
    """Sold out: available becomes 0 (quantity held for deals stays)."""
    s = get_line(db, p, ctx, lid)
    held = float(s.held_mt or 0)
    if needs_approval(db, p):
        pc = ProductChange(org_id=s.org_id, warehouse_id=s.warehouse_id, item_id=s.item_id, brand_id=s.brand_id, stock_line_id=s.id,
                           kind="sold_out", change={"qty_mt": [float(s.qty_mt), held], "_version": s.version, "_confirm": True},
                           submitted_by=p.user.id)
        db.add(pc)
        db.flush()
        rec(db, p, ctx, "stock.change_submitted", entity_type="product_change", entity_id=str(pc.id), changes={"kind": "sold_out"})
        notify(db, _owners(db, p.user.org_id), "product_approval", "A stock line was marked sold out", f"From {p.user.full_name}.", "/stockist/approvals")
        db.commit()
        return {"status": "waiting_approval"}
    before = float(s.qty_mt)
    mark_stock_move(db, "sold_out")
    _apply(s, {"qty_mt": held, "rate": float(s.rate), "show_price": s.show_price}, utcnow(), p.user.id, confirm=True, rate_changed=False)
    s.status = "sold_out"
    _history(db, s, db.get(Warehouse, s.warehouse_id), p.user.id, "manual")
    rec(db, p, ctx, "stock.sold_out", entity_type="stock_line", entity_id=str(s.id), changes={"qty_mt": [before, held]})
    db.commit()
    return {"status": "sold_out"}


# ================================================================ selling rates (K3, decision v1.8)

def _rates_access(p: Principal):
    if not p.perms.has("price.show"):
        raise bad(403, "price_not_allowed", "Selling rates need the right to show prices. Ask your owner to allow it.")


@router.get("/rates")
def rates(warehouse_id: uuid.UUID, p: Principal = Depends(stockist("product.update")), ctx: ClientCtx = Depends(client_ctx),
          db: Session = Depends(get_db)):
    _rates_access(p)
    _CATS.clear()
    w = get_warehouse(db, p, ctx, warehouse_id)
    lines = db.execute(select(StockLine).where(StockLine.warehouse_id == w.id)).scalars().all()
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    pending = {c.stock_line_id: c for c in db.execute(select(ProductChange).where(
        ProductChange.warehouse_id == w.id, ProductChange.status == "pending")).scalars() if c.stock_line_id}
    rows = [_line_out(db, s, items, brands, {w.id: w}, {}, pending, {}) for s in lines]
    rows.sort(key=lambda r: (r["category"] or "", r["item"], r["brand"] or ""))
    return {"warehouse": {"id": str(w.id), "name": w.name}, "rows": rows, "flag_pct": FLAG_PCT,
            "needs_approval": needs_approval(db, p), "opened_at": iso(utcnow())}


class RateRow(BaseModel):
    id: uuid.UUID
    version: int
    new_rate: float


class RatesIn(BaseModel):
    warehouse_id: uuid.UUID
    rows: list[RateRow] = Field(min_length=1, max_length=1000)
    how: str = "manual"  # manual | bulk (±%, ±₹ or set)
    method: str | None = None  # description of the bulk change, e.g. "+2%"


@router.post("/rates")
def save_rates(body: RatesIn, p: Principal = Depends(stockist("product.update")), ctx: ClientCtx = Depends(client_ctx),
               db: Session = Depends(get_db)):
    """Save N rates. Refused (nothing saved) if any line changed since the screen was opened.
    A rate-only change does not confirm today's quantity."""
    _rates_access(p)
    w = get_warehouse(db, p, ctx, body.warehouse_id)
    changed, rows = [], []
    for r in body.rows:
        s = get_line(db, p, ctx, r.id)
        if s.warehouse_id != w.id:
            raise bad(422, "wrong_warehouse", "All rows must belong to the chosen warehouse.")
        if s.version != r.version:
            changed.append(str(s.id))
        if r.new_rate <= 0:
            raise bad(422, "bad_rate", "A rate must be more than ₹0. Nothing was saved.")
        _rate_ok(r.new_rate)
        rows.append((s, round(r.new_rate, 2)))
    if changed:
        raise bad(409, "changed_since_opened", "Someone changed some of these rates after you opened the screen. Nothing was saved; reload and try again.",
                  rows=changed)
    batch = next_no("BRU") if len(rows) > 1 else None
    approval = needs_approval(db, p)
    now, saved, waiting, flagged = utcnow(), 0, 0, 0
    for s, rate in rows:
        old = float(s.rate)
        if old == rate:
            continue
        if old and abs(rate - old) / old * 100 > FLAG_PCT:
            flagged += 1
        if approval:
            for old_pc in db.execute(select(ProductChange).where(ProductChange.stock_line_id == s.id, ProductChange.status == "pending")).scalars():
                old_pc.status = "withdrawn"
            db.add(ProductChange(org_id=s.org_id, warehouse_id=s.warehouse_id, item_id=s.item_id, brand_id=s.brand_id, stock_line_id=s.id,
                                 kind="update", change={"rate": [old, rate], "_version": s.version, "_confirm": False, "_how": body.how},
                                 submitted_by=p.user.id, batch=batch))
            waiting += 1
            continue
        _apply(s, {"qty_mt": float(s.qty_mt), "rate": rate, "show_price": s.show_price}, now, p.user.id, confirm=False, rate_changed=True)
        _history(db, s, w, p.user.id, "bulk" if body.how == "bulk" else "manual", batch)
        saved += 1
    rec(db, p, ctx, "rates.save", entity_type="warehouse", entity_id=str(w.id),
        meta={"batch": batch, "saved": saved, "waiting": waiting, "flagged": flagged, "how": body.how, "method": body.method})
    if waiting:
        notify(db, _owners(db, p.user.org_id), "product_approval", f"{waiting} rate change{'s' if waiting > 1 else ''} waiting for your approval",
               f"From {p.user.full_name} at {w.name}.", "/stockist/approvals")
    db.commit()
    return {"saved": saved, "waiting_approval": waiting, "batch": batch, "flagged": flagged}


@router.get("/rates/history")
def rates_history(warehouse_id: uuid.UUID | None = None, days: int = Query(30, ge=1, le=365),
                  p: Principal = Depends(stockist("product.view")), db: Session = Depends(get_db)):
    """Old → new, how, batch, who, status (Live / Waiting approval / Approved by / Rejected by)."""
    wh = my_warehouse_ids(db, p)
    if warehouse_id:
        wh &= {warehouse_id}
    if not wh:
        return []
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    whs = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.id.in_(wh))).scalars()}
    people = {u.id: u.full_name for u in db.execute(select(User).where(User.org_id == p.user.org_id)).scalars()}
    rows = db.execute(select(RateHistory).where(RateHistory.warehouse_id.in_(wh), RateHistory.recorded_at >= window(days))
                      .order_by(RateHistory.stock_line_id, RateHistory.recorded_at)).scalars().all()
    out, last = [], {}
    for h in rows:
        prev = last.get(h.stock_line_id)
        last[h.stock_line_id] = float(h.rate)
        if prev is not None and prev == float(h.rate):
            continue
        out.append({"at": iso(h.recorded_at), "warehouse": whs.get(h.warehouse_id), "item": items[h.item_id].name if h.item_id in items else "?",
                    "brand": brand_name(brands.get(h.brand_id)), "old": prev, "new": float(h.rate), "how": h.how or "manual",
                    "batch": h.batch, "by": people.get(h.recorded_by), "status": "Approved" if h.approved_by else "Live",
                    "approved_by": people.get(h.approved_by)})
    for c in db.execute(select(ProductChange).where(ProductChange.warehouse_id.in_(wh), ProductChange.submitted_at >= window(days),
                                                    ProductChange.status.in_(["pending", "rejected"]))).scalars():
        r = (c.change or {}).get("rate")
        if not r:
            continue
        old, new = (r if isinstance(r, list) else (None, r))
        out.append({"at": iso(c.submitted_at), "warehouse": whs.get(c.warehouse_id), "item": items[c.item_id].name if c.item_id in items else "?",
                    "brand": brand_name(brands.get(c.brand_id)), "old": old, "new": new, "how": (c.change or {}).get("_how", "manual"),
                    "batch": c.batch, "by": people.get(c.submitted_by),
                    "status": "Waiting approval" if c.status == "pending" else "Rejected", "approved_by": people.get(c.decided_by),
                    "reason": c.reject_reason})
    out.sort(key=lambda x: x["at"], reverse=True)
    return out[:1000]


# ================================================================ product approvals (K4)

def _pc_out(c: ProductChange, items, brands, whs, people) -> dict:
    return {"id": str(c.id), "kind": c.kind, "status": c.status, "warehouse": whs.get(c.warehouse_id),
            "item": items[c.item_id].name if c.item_id in items else "?", "brand": brand_name(brands.get(c.brand_id)),
            "change": {k: v for k, v in (c.change or {}).items() if not k.startswith("_")}, "batch": c.batch,
            "submitted_by": people.get(c.submitted_by), "submitted_at": iso(c.submitted_at), "waiting_hours": hours_since(c.submitted_at),
            "decided_by": people.get(c.decided_by), "decided_at": iso(c.decided_at), "reason": c.reject_reason}


@router.get("/approvals")
def approvals(tab: str = "pending", p: Principal = Depends(stockist("product.update", "product.approve", any_of=True)),
              db: Session = Depends(get_db)):
    """Owner: the queue. Stockist admin (tab=mine): my own submissions and their outcome."""
    q = select(ProductChange).where(ProductChange.org_id == p.user.org_id)
    if tab == "mine" or not p.perms.has("product.approve"):
        q = q.where(ProductChange.submitted_by == p.user.id, ProductChange.status != "withdrawn")
    elif tab == "pending":
        q = q.where(ProductChange.status == "pending")
    else:
        q = q.where(ProductChange.status.in_(["approved", "rejected"]))
    rows = db.execute(q.order_by(ProductChange.submitted_at.desc()).limit(500)).scalars().all()
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    whs = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.org_id == p.user.org_id)).scalars()}
    people = {u.id: u.full_name for u in db.execute(select(User).where(User.org_id == p.user.org_id)).scalars()}
    return [_pc_out(c, items, brands, whs, people) for c in rows]


def _pending_change(db: Session, p: Principal, ctx: ClientCtx, cid: uuid.UUID) -> ProductChange:
    c = db.get(ProductChange, cid)
    if not c or c.org_id != p.user.org_id:
        raise not_found(p, ctx, "product_change", cid, c.org_id if c else None)
    if c.status != "pending":
        raise bad(409, "already_decided", "This change was already decided or withdrawn.")
    return c


def _approve_one(db: Session, p: Principal, ctx: ClientCtx, c: ProductChange) -> None:
    now = utcnow()
    mark_stock_move(db, "approved_change", f"{c.kind}:{str(c.submitted_by)[:8]}")
    w = db.get(Warehouse, c.warehouse_id)
    if c.kind == "new_line":
        if db.scalar(select(func.count()).select_from(StockLine).where(StockLine.warehouse_id == c.warehouse_id,
                                                                       StockLine.item_id == c.item_id, StockLine.brand_id == c.brand_id)):
            raise bad(409, "duplicate_line", "This item and brand is already listed at that warehouse. Reject this request.")
        ch = c.change
        s = StockLine(org_id=c.org_id, warehouse_id=c.warehouse_id, item_id=c.item_id, brand_id=c.brand_id, qty_mt=ch["qty_mt"], rate=ch["rate"],
                      show_price=bool(ch.get("show_price")), status="live" if ch["qty_mt"] > 0 else "sold_out", updated_by=c.submitted_by,
                      updated_at=now, rate_updated_at=now, qty_confirmed_at=now, held_mt=0, version=1)
        db.add(s)
        db.flush()
        c.stock_line_id = s.id
        _history(db, s, w, c.submitted_by, "approval", approved_by=p.user.id)
        _ensure_dealt(db, p, ctx, c.org_id, c.item_id)
    else:
        s = db.get(StockLine, c.stock_line_id)
        ch = c.change or {}
        if s.version != ch.get("_version"):
            raise bad(409, "line_changed", "This stock line changed after the request was made. Reject it and ask for a fresh update.")
        new = {"qty_mt": float(s.qty_mt), "rate": float(s.rate), "show_price": s.show_price}
        for k in ("qty_mt", "rate", "show_price"):
            if k in ch:
                new[k] = ch[k][1] if isinstance(ch[k], list) else ch[k]
        if new["qty_mt"] < float(s.held_mt or 0):
            raise bad(409, "below_held", f"Quantity would go below {float(s.held_mt):g} MT held for deals. Reject this request.")
        _apply(s, new, now, c.submitted_by, confirm=bool(ch.get("_confirm")), rate_changed="rate" in ch)
        if c.kind == "sold_out":
            s.status = "sold_out"
        _history(db, s, w, c.submitted_by, "approval", c.batch, approved_by=p.user.id)
    c.status, c.decided_at, c.decided_by = "approved", now, p.user.id
    rec(db, p, ctx, "stock.change_approved", entity_type="product_change", entity_id=str(c.id),
        changes={k: v for k, v in (c.change or {}).items() if not k.startswith("_")})


@router.post("/approvals/{cid}/approve")
def approve_change(cid: uuid.UUID, p: Principal = Depends(stockist("product.approve")), ctx: ClientCtx = Depends(client_ctx),
                   db: Session = Depends(get_db)):
    c = _pending_change(db, p, ctx, cid)
    _approve_one(db, p, ctx, c)
    notify(db, [c.submitted_by], "product_decision", "Your stock change was approved", None, "/stockist/approvals?tab=mine")
    db.commit()
    return {"status": "approved"}


class IdsIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


@router.post("/approvals/approve-many")
def approve_many(body: IdsIn, p: Principal = Depends(stockist("product.approve")), ctx: ClientCtx = Depends(client_ctx),
                 db: Session = Depends(get_db)):
    """All or nothing: if one change can't be applied, none is."""
    done = []
    for cid in body.ids:
        c = _pending_change(db, p, ctx, cid)
        _approve_one(db, p, ctx, c)
        done.append(c)
    for uid in {c.submitted_by for c in done}:
        n = sum(1 for c in done if c.submitted_by == uid)
        notify(db, [uid], "product_decision", f"{n} of your stock changes approved", None, "/stockist/approvals?tab=mine")
    db.commit()
    return {"approved": len(done)}


class RejectIn(BaseModel):
    reason: str


@router.post("/approvals/{cid}/reject")
def reject_change(cid: uuid.UUID, body: RejectIn, p: Principal = Depends(stockist("product.approve")),
                  ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    c = _pending_change(db, p, ctx, cid)
    reason = need_reason(body.reason, "rejecting")
    c.status, c.decided_at, c.decided_by, c.reject_reason = "rejected", utcnow(), p.user.id, reason
    rec(db, p, ctx, "stock.change_rejected", entity_type="product_change", entity_id=str(c.id), reason=reason)
    notify(db, [c.submitted_by], "product_decision", "Your stock change was rejected", f"Reason: {reason}. Edit it and send it again.",
           "/stockist/approvals?tab=mine")
    db.commit()
    return {"status": "rejected"}


@router.post("/approvals/{cid}/remind")
def remind_owner(cid: uuid.UUID, p: Principal = Depends(stockist("product.update")), ctx: ClientCtx = Depends(client_ctx),
                 db: Session = Depends(get_db)):
    c = _pending_change(db, p, ctx, cid)
    if c.submitted_by != p.user.id:
        raise bad(403, "not_yours", "You can only send reminders for your own changes.")
    if c.reminders_sent and hours_since(c.submitted_at) is not None and c.reminders_sent >= 3:
        raise bad(429, "too_many", "Three reminders were already sent for this change.")
    c.reminders_sent += 1
    notify(db, _owners(db, p.user.org_id), "product_approval", "Reminder: stock change waiting for your approval", f"From {p.user.full_name}.", "/stockist/approvals")
    rec(db, p, ctx, "stock.change_reminder", entity_type="product_change", entity_id=str(c.id))
    db.commit()
    return {"reminders_sent": c.reminders_sent}


@router.post("/approvals/{cid}/withdraw")
def withdraw_change(cid: uuid.UUID, p: Principal = Depends(stockist("product.update")), ctx: ClientCtx = Depends(client_ctx),
                    db: Session = Depends(get_db)):
    c = _pending_change(db, p, ctx, cid)
    if c.submitted_by != p.user.id:
        raise bad(403, "not_yours", "You can only withdraw your own changes.")
    c.status, c.decided_at = "withdrawn", utcnow()
    rec(db, p, ctx, "stock.change_withdrawn", entity_type="product_change", entity_id=str(c.id))
    db.commit()
    return {"status": "withdrawn"}


_ = (OrgStatus, timedelta, buyer_visible)

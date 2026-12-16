"""Stockist side, part 2 (FINAL_MODULES_FEATURES §3.7–§3.11, §4; PRICE_BASIS_AND_SERVICES; v1.8–v1.9):
enquiries received, quotes and negotiation, deal approvals and cancellation, orders (payment
confirmation, dispatch), disputes, reports.

Prices are the metal base rate per MT, ex-warehouse, before GST. Services (loading, transport,
unloading) are priced per MT and listed separately. Buyers see enquiry numbers (ENQ-xxxx, item n),
never internal requirement ids.
"""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session

from app import storage
from app.db import mark_stock_move
from app.admin_common import DEALS, bad, export, get_setting, need_reason, notify, notify_org, order_link, rec
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx
from app.models import Organisation, User
from app.models_admin import (
    Cancellation, Deal, DealApproval, Dispatch, Dispute, DisputeMessage, MasterRecord, Order, OrgItem, Payment, Quote,
    RateHistory, Requirement, StockLine, Warehouse, WarehouseService,
)
from app.security import utcnow
from app.trade_common import (
    CANCELLABLE, both_approved, can_dispatch_status, check_terms, latest_pending, latest_pending_ids, paid_or_sent_ids, received_ids, order_qty, payment_info, release, reopen_if_open, start_due_clock,
    terms_label,
)
from app.stockist_common import (
    SERVICES, all_warehouses, available, brand_name, breakup, f, get_warehouse, hours_since, iso, master_of, masters,
    my_warehouse_ids, my_warehouses, next_no, not_found, org_people_with, stockist, window,
)

router = APIRouter(prefix="/api/v1/stockist", tags=["stockist trade"])


def _org_name(o: Organisation | None) -> str | None:
    return (o.trade_name or o.legal_name) if o else None


def _enq_label(r: Requirement) -> str:
    return f"{r.enquiry_no or 'ENQ'} · item {r.line_no}" if r.enquiry_no else "Direct request"


# ================================================================ enquiries received (K6)

def _visible_reqs(db: Session, p: Principal):
    """Requirements this company may see: posts for items it deals in, and direct requests to it (N2 assumption)."""
    org = p.user.org_id
    items = select(OrgItem.item_id).where(OrgItem.org_id == org)
    return select(Requirement).where(or_(and_(Requirement.kind == "post", Requirement.item_id.in_(items)),
                                         and_(Requirement.kind == "direct", Requirement.target_org_id == org)))


def _thread(db: Session, org, req_id) -> list[Quote]:
    return list(db.execute(select(Quote).where(Quote.requirement_id == req_id, Quote.stockist_org_id == org)
                           .order_by(Quote.created_at)).scalars())


def _state(thread: list[Quote]) -> str:
    """none | my_turn | waiting_buyer | expired | agreed | declined"""
    if not thread:
        return "none"
    last = thread[-1]
    if last.action == "accept":
        return "agreed"
    if last.action == "decline":
        return "declined"
    if last.side == "buyer":
        return "my_turn"
    if last.valid_until and last.valid_until < utcnow():
        return "expired"
    return "waiting_buyer"


def _req_out(db: Session, r: Requirement, thread: list[Quote], items, brands, buyers, stock_by_item, had_by_item) -> dict:
    it = items.get(r.item_id)
    rule = r.manufacturer_rule or {"mode": "any", "brands": []}
    last = thread[-1] if thread else None
    return {
        "id": str(r.id), "label": _enq_label(r), "enquiry_no": r.enquiry_no, "line_no": r.line_no, "kind": r.kind,
        "buyer": _org_name(buyers.get(r.buyer_org_id)), "item_id": str(r.item_id), "item": it.name if it else "?",
        "spec": r.spec or {}, "qty_mt": f(r.qty_mt), "city": r.city, "state": r.state, "address": r.address,
        "required_by": r.required_by.isoformat() if r.required_by else None, "open_until": iso(r.open_until),
        "hours_left": round((r.open_until - utcnow()).total_seconds() / 3600, 1) if r.open_until else None,
        "status": r.status if not (r.status == "open" and r.open_until < utcnow()) else "expired",
        "services_wanted": r.services_wanted or [], "note": r.note,
        "manufacturer_rule": {"mode": rule.get("mode", "any"),
                              "brands": [brand_name(brands.get(uuid.UUID(b))) for b in rule.get("brands", []) if uuid.UUID(b) in brands]},
        "my_state": _state(thread), "last": _quote_out(last, brands) if last else None,
        "in_stock_mt": round(stock_by_item.get(r.item_id, 0), 1), "had_recently": r.item_id in had_by_item,
        "created_at": iso(r.created_at),
    }


def _quote_out(q: Quote, brands) -> dict:
    return {"id": str(q.id), "side": q.side, "action": q.action, "rate": f(q.rate), "qty_mt": f(q.qty_mt),
            "brand": brand_name(brands.get(q.brand_id)), "brand_id": str(q.brand_id) if q.brand_id else None,
            "warehouse_id": str(q.warehouse_id) if q.warehouse_id else None,
            "services": q.services, "quoted_incl_gst": f(q.quoted_incl_gst), "credit_days": q.credit_days, "terms": q.terms,
            "pay_terms": q.pay_terms, "pay_label": terms_label(q.pay_terms, q.credit_days),
            "valid_until": iso(q.valid_until), "at": iso(q.created_at)}


def _stock_maps(db: Session, org):
    lines = db.execute(select(StockLine).where(StockLine.org_id == org, StockLine.status == "live")).scalars().all()
    by_item = {}
    for s in lines:
        by_item[s.item_id] = by_item.get(s.item_id, 0) + available(s)
    had = set(db.execute(select(RateHistory.item_id).where(RateHistory.org_id == org, RateHistory.recorded_at >= window(183),
                                                           RateHistory.qty_mt > 0).distinct()).scalars())
    return by_item, had


@router.get("/enquiries")
def enquiries(tab: str = "open", q: str | None = None, p: Principal = Depends(stockist("negotiation.view", "price.negotiate", any_of=True)),
              db: Session = Depends(get_db)):
    """tab: open (no quote yet) | direct | negotiating | agreed | closed"""
    org = p.user.org_id
    reqs = db.execute(_visible_reqs(db, p).where(Requirement.created_at >= window(90)).order_by(Requirement.created_at.desc())).scalars().all()
    threads = {}
    for x in db.execute(select(Quote).where(Quote.stockist_org_id == org, Quote.requirement_id.in_([r.id for r in reqs])).order_by(Quote.created_at)).scalars():
        threads.setdefault(x.requirement_id, []).append(x)
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    buyers = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({r.buyer_org_id for r in reqs}))).scalars()} if reqs else {}
    by_item, had = _stock_maps(db, org)
    out = []
    now = utcnow()
    for r in reqs:
        th = threads.get(r.id, [])
        st = _state(th)
        is_open = r.status == "open" and r.open_until > now
        keep = {"open": is_open and st == "none" and r.kind == "post", "direct": r.kind == "direct" and (is_open or st != "none"),
                "negotiating": is_open and st in ("my_turn", "waiting_buyer", "expired"), "agreed": st == "agreed",
                "closed": not is_open and st != "agreed"}.get(tab, True)
        if not keep:
            continue
        row = _req_out(db, r, th, items, brands, buyers, by_item, had)
        if q and q.lower() not in f"{row['label']} {row['buyer']} {row['item']}".lower():
            continue
        out.append(row)
    if tab == "negotiating":
        out.sort(key=lambda x: x["my_state"] != "my_turn")
    counts = {}
    for r in reqs:
        th = threads.get(r.id, [])
        st, is_open = _state(th), r.status == "open" and r.open_until > now
        counts["open"] = counts.get("open", 0) + (is_open and st == "none" and r.kind == "post")
        counts["direct"] = counts.get("direct", 0) + (r.kind == "direct" and is_open and st == "none")
        counts["negotiating"] = counts.get("negotiating", 0) + (is_open and st == "my_turn")
    return {"rows": out, "counts": counts}


def _req_for(db: Session, p: Principal, ctx: ClientCtx, rid: uuid.UUID) -> Requirement:
    r = db.execute(_visible_reqs(db, p).where(Requirement.id == rid)).scalar()
    if not r:
        raw = db.get(Requirement, rid)
        raise not_found(p, ctx, "requirement", rid, raw.target_org_id if raw and raw.kind == "direct" else None)
    return r


@router.get("/enquiries/{rid}")
def enquiry(rid: uuid.UUID, p: Principal = Depends(stockist("negotiation.view", "price.negotiate", any_of=True)),
            ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """One item of an enquiry: the buyer's spec on top, our own thread below, and our stock to offer from.
    Only our own quotes are visible; other stockists' quotes never are."""
    org = p.user.org_id
    r = _req_for(db, p, ctx, rid)
    th = _thread(db, org, r.id)
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    by_item, had = _stock_maps(db, org)
    buyer = db.get(Organisation, r.buyer_org_id)
    out = _req_out(db, r, th, items, brands, {buyer.id: buyer}, by_item, had)
    whs = my_warehouses(db, p)
    lines = db.execute(select(StockLine).where(StockLine.item_id == r.item_id, StockLine.warehouse_id.in_([w.id for w in whs]))).scalars().all() if whs else []
    wname = {w.id: w for w in whs}
    rule = r.manufacturer_rule or {"mode": "any", "brands": []}
    out["thread"] = [_quote_out(x, brands) for x in th]
    out["offer_from"] = [{"stock_line_id": str(s.id), "warehouse_id": str(s.warehouse_id), "warehouse": wname[s.warehouse_id].name,
                          "city": wname[s.warehouse_id].city, "brand_id": str(s.brand_id) if s.brand_id else None,
                          "brand": brand_name(brands.get(s.brand_id)), "available_mt": available(s), "rate": f(s.rate),
                          "rate_updated_at": iso(s.rate_updated_at), "status": s.status,
                          "brand_allowed": _brand_allowed(rule, s.brand_id)} for s in lines]
    out["warehouses"] = [{"id": str(w.id), "name": w.name, "city": w.city, "services": _wh_services(db, w.id)} for w in whs]
    out["can_quote"] = p.perms.has("price.negotiate") and out["status"] == "open" and out["my_state"] in ("none", "my_turn", "expired")
    out["gst_pct"] = float(get_setting(db, "gst_percent"))
    out["quote_validity_hours"] = get_setting(db, "quote_validity_hours")
    if th:
        last = th[-1]
        out["breakup"] = breakup(db, last.rate, last.qty_mt, last.services) if last.rate and last.qty_mt else None
    return out


def _wh_services(db: Session, wid) -> dict:
    rows = {s.service: s for s in db.execute(select(WarehouseService).where(WarehouseService.warehouse_id == wid)).scalars()}
    return {k: {"mode": rows[k].mode, "rate": f(rows[k].rate)} if k in rows else {"mode": "not_offered", "rate": None} for k in SERVICES}


def _brand_allowed(rule: dict, brand_id) -> bool:
    mode = (rule or {}).get("mode", "any")
    listed = {str(b) for b in (rule or {}).get("brands", [])}
    if mode == "exclude":
        return str(brand_id) not in listed
    if mode == "only":
        return str(brand_id) in listed
    return True


class SvcIn(BaseModel):
    mode: str  # free | per_mt | not_offered
    rate: float | None = None


class QuoteIn(BaseModel):
    warehouse_id: uuid.UUID
    brand_id: uuid.UUID
    rate: float = Field(gt=0, le=500000)
    rate_incl_gst: bool = False
    qty_mt: float = Field(gt=0, le=100000)
    services: dict[str, SvcIn] = {}
    valid_hours: int | None = Field(default=None, ge=1, le=720)
    terms: str | None = Field(default=None, max_length=255)
    pay_terms: str | None = None          # advance | on_delivery | credit (defaults to the company's terms)
    credit_days: int | None = Field(default=None, ge=1, le=180)


@router.post("/enquiries/{rid}/quote")
def send_quote(rid: uuid.UUID, body: QuoteIn, p: Principal = Depends(stockist("price.negotiate")), ctx: ClientCtx = Depends(client_ctx),
               db: Session = Depends(get_db)):
    """Send a quote, or counter the buyer's counter-offer. Strict turns; quotes expire."""
    org = p.user.org_id
    r = _req_for(db, p, ctx, rid)
    if r.status != "open" or r.open_until <= utcnow():
        raise bad(409, "enquiry_closed", "This enquiry is closed or its open period has ended.")
    if p.user.org.status.value != "active":
        raise bad(403, "org_inactive", "Your company can't quote right now.")
    th = _thread(db, org, r.id)
    st = _state(th)
    if st == "waiting_buyer":
        raise bad(409, "not_your_turn", "Your last offer is still with the buyer. Wait for their reply or for it to expire.")
    if st in ("agreed", "declined"):
        raise bad(409, "thread_closed", "This negotiation has ended.")
    w = get_warehouse(db, p, ctx, body.warehouse_id)
    brand = master_of(db, "manufacturer", body.brand_id, "brand")
    if not _brand_allowed(r.manufacturer_rule or {}, brand.id):
        raise bad(422, "brand_not_allowed", f"The buyer's manufacturer rule doesn't allow {brand_name(brand)}. Offer another brand.")
    if body.qty_mt > float(r.qty_mt):
        raise bad(422, "qty_over", f"You can offer up to {float(r.qty_mt):g} MT, the quantity asked for.")
    line = db.execute(select(StockLine).where(StockLine.warehouse_id == w.id, StockLine.item_id == r.item_id,
                                              StockLine.brand_id == brand.id)).scalar()
    gst = float(get_setting(db, "gst_percent"))
    base = round(body.rate / (1 + gst / 100), 2) if body.rate_incl_gst else round(body.rate, 2)
    wanted = set(r.services_wanted or [])
    services = {}
    for k, v in body.services.items():
        if k not in SERVICES:
            raise bad(422, "bad_service", "Unknown service.")
        if v.mode not in ("free", "per_mt", "not_offered"):
            raise bad(422, "bad_service_mode", f"{k.title()}: choose Free, ₹ per MT or Not offered. A quote can't say \"on request\".")
        if v.mode == "per_mt" and (v.rate is None or not 0 < v.rate <= 20000):
            raise bad(422, "bad_service_rate", f"{k.title()}: enter a rate between ₹1 and ₹20,000 per MT.")
        if v.mode != "not_offered":
            services[k] = {"mode": v.mode, "rate": round(v.rate, 2) if v.mode == "per_mt" else None}
    for k in wanted:
        services.setdefault(k, {"mode": "not_offered", "rate": None})
    if st == "my_turn":  # a counter keeps the services as first priced (only metal rate, qty, credit days move)
        first = next((x for x in th if x.side == "stockist"), None)
        if first and first.services is not None:
            services = first.services
    pt, cdays = check_terms(body.pay_terms or p.user.org.default_pay_terms or "advance",
                            body.credit_days if body.pay_terms else (body.credit_days or p.user.org.default_credit_days))
    hours = body.valid_hours or int(get_setting(db, "quote_validity_hours"))
    valid_until = min(utcnow() + timedelta(hours=hours), r.open_until)
    action = "counter" if st == "my_turn" else "quote"
    qte = Quote(requirement_id=r.id, stockist_org_id=org, buyer_org_id=r.buyer_org_id, side="stockist", action=action, rate=base,
                qty_mt=body.qty_mt, warehouse_id=w.id, brand_id=brand.id, stock_line_id=line.id if line else None, services=services,
                quoted_incl_gst=round(body.rate, 2) if body.rate_incl_gst else None, terms=(body.terms or "").strip() or None,
                pay_terms=pt, credit_days=cdays,
                valid_until=valid_until, created_by=p.user.id)
    db.add(qte)
    db.flush()
    item = db.get(MasterRecord, r.item_id)
    rec(db, p, ctx, f"quote.{action}", entity_type="requirement", entity_id=str(r.id),
        changes={"rate": base, "qty_mt": body.qty_mt, "brand": brand_name(brand), "warehouse": w.name, "services": services,
                 "valid_until": iso(valid_until), "pay_terms": pt, "credit_days": cdays}, meta={"enquiry": _enq_label(r)})
    org_name = _org_name(p.user.org)
    notify_org(db, r.buyer_org_id, "quote_received" if action == "quote" else "counter_offer",
               f"{'Quote' if action == 'quote' else 'Counter-offer'} from {org_name} for {item.name}",
               f"₹{base:,.0f}/MT + GST, {body.qty_mt:g} MT, {brand_name(brand)}. {terms_label(pt, cdays)}. {_enq_label(r)}.", channels=("in_app",),
               link=f"/buyer/items/{r.id}", perm="negotiation.view")
    db.commit()
    return {"id": str(qte.id), "action": action, "rate": base, "valid_until": iso(valid_until),
            "breakup": breakup(db, base, body.qty_mt, services)}


# ================================================================ deal approvals + cancellation (K8)

def _deal_out(db: Session, d: Deal, items, brands, orgs, whs) -> dict:
    snap = d.snapshot or {}
    return {
        "id": str(d.id), "deal_no": d.deal_no, "source": d.source, "status": d.status, "buyer": _org_name(orgs.get(d.buyer_org_id)),
        "item": items[d.item_id].name if d.item_id in items else snap.get("item"), "brand": brand_name(brands.get(d.brand_id)),
        "warehouse": whs.get(d.warehouse_id), "qty_mt": f(d.qty_mt), "rate": f(d.rate), "value": f(d.value),
        "breakup": breakup(db, d.rate, d.qty_mt, d.services), "delivery": snap.get("delivery"),
        "delivery_terms": "Stockist delivers" if (d.services or {}).get("transport", {}).get("mode") in ("free", "per_mt") else "Ex-warehouse: buyer collects",
        "stockist_decision": d.stockist_decision, "buyer_decision": d.buyer_decision, "agreed_at": iso(d.agreed_at),
        "waiting_hours": hours_since(d.agreed_at), "reminders_sent": d.reminders_sent, "escalated": bool(d.escalated_at),
        "decided_at": iso(d.decided_at), "held_mt": f(d.held_mt),
        "enquiry": snap.get("enquiry"),
        "payment_mode": d.payment_mode, "pay_terms": terms_label(d.pay_terms, d.credit_days) if d.payment_mode == "self" else "NBFC credit",
    }


@router.get("/deals")
def deals(tab: str = "awaiting", p: Principal = Depends(stockist("deal.approve", "negotiation.view", any_of=True)), db: Session = Depends(get_db)):
    org = p.user.org_id
    q = select(Deal).where(Deal.stockist_org_id == org)
    if tab == "awaiting":
        q = q.where(Deal.status == "awaiting_approval")
    else:
        q = q.where(Deal.status != "awaiting_approval")
    rows = db.execute(q.order_by(Deal.agreed_at.desc()).limit(300)).scalars().all()
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({d.buyer_org_id for d in rows}))).scalars()} if rows else {}
    whs = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.org_id == org)).scalars()}
    return [_deal_out(db, d, items, brands, orgs, whs) for d in rows]


def _my_deal(db: Session, p: Principal, ctx: ClientCtx, did: uuid.UUID) -> Deal:
    d = db.get(Deal, did)
    if not d or d.stockist_org_id != p.user.org_id:
        raise not_found(p, ctx, "deal", did, d.stockist_org_id if d else None)
    return d


def _release(db: Session, d: Deal) -> None:
    release(db, d)


@router.post("/deals/{did}/approve")
def approve_deal(did: uuid.UUID, p: Principal = Depends(stockist("deal.approve")), ctx: ClientCtx = Depends(client_ctx),
                 db: Session = Depends(get_db)):
    d = _my_deal(db, p, ctx, did)
    if d.status != "awaiting_approval" or d.stockist_decision != "pending":
        raise bad(409, "already_decided", "This deal was already decided.")
    now = utcnow()
    d.stockist_decision = "approved"
    db.add(DealApproval(deal_id=d.id, side="stockist", decision="approved", by_user=p.user.id, role_snapshot="Stockist owner", at=now))
    order = None
    if d.buyer_decision == "approved":
        order = both_approved(db, d, now)
    else:
        notify_org(db, d.buyer_org_id, "deal_approval", f"Deal {d.deal_no} approved by the stockist", "It needs your approval.", channels=("in_app",), link=DEALS, perm="deal.approve")
    rec(db, p, ctx, "deal.approve", entity_type="deal", entity_id=str(d.id), changes={"stockist_decision": ["pending", "approved"]},
        meta={"order": order.order_no if order else None})
    db.commit()
    return {"status": d.status, "order_no": order.order_no if order else None}


class ReasonIn(BaseModel):
    reason: str


@router.post("/deals/{did}/reject")
def reject_deal(did: uuid.UUID, body: ReasonIn, p: Principal = Depends(stockist("deal.approve")), ctx: ClientCtx = Depends(client_ctx),
                db: Session = Depends(get_db)):
    """Rejecting releases the held stock and reopens the negotiation (while the enquiry is still open)."""
    d = _my_deal(db, p, ctx, did)
    if d.status != "awaiting_approval" or d.stockist_decision != "pending":
        raise bad(409, "already_decided", "This deal was already decided.")
    reason = need_reason(body.reason, "rejecting the deal")
    now = utcnow()
    d.stockist_decision, d.status, d.decided_at = "rejected", "rejected", now
    db.add(DealApproval(deal_id=d.id, side="stockist", decision="rejected", by_user=p.user.id, role_snapshot="Stockist owner", reason=reason, at=now))
    _release(db, d)
    reopened = reopen_if_open(db, d)
    rec(db, p, ctx, "deal.reject", entity_type="deal", entity_id=str(d.id), reason=reason, meta={"reopened": reopened})
    notify_org(db, d.buyer_org_id, "deal_rejected", f"Deal {d.deal_no} rejected by the stockist", f"Reason: {reason}.", channels=("in_app",),
              link="/buyer/deals?tab=decided", perm="negotiation.view")
    db.commit()
    return {"status": "rejected", "negotiation_reopened": reopened}


@router.post("/orders/{oid}/cancel")
def cancel_order(oid: uuid.UUID, body: ReasonIn, p: Principal = Depends(stockist("deal.approve")), ctx: ClientCtx = Depends(client_ctx),
                 db: Session = Depends(get_db)):
    """Cancellation needs both owners and is possible only before any payment or dispatch."""
    o = _my_order(db, p, ctx, oid)
    if o.status not in CANCELLABLE or db.scalar(select(func.count()).select_from(Dispatch).where(Dispatch.order_id == o.id)):
        raise bad(409, "too_late", "Orders can be cancelled only before payment and before anything is dispatched.")
    if db.scalar(select(func.count()).select_from(paid_or_sent_ids().subquery()).where(text("order_id = :oid")).params(oid=o.id)):
        raise bad(409, "payment_started", "A payment has been made or reported for this order, so it can't be cancelled.")
    reason = need_reason(body.reason, "cancelling")
    c = db.execute(select(Cancellation).where(Cancellation.order_id == o.id, Cancellation.status == "pending")).scalar()
    if c is None:
        c = Cancellation(order_id=o.id, requested_side="stockist", reason=reason[:120], stockist_agreed=True)
        db.add(c)
        msg = "requested"
        notify_org(db, o.buyer_org_id, "cancel_request", f"Stockist asks to cancel order {o.order_no}", f"Reason: {reason}.", channels=("in_app",),
                   link=order_link(o.id), perm="deal.approve")
    else:
        if c.stockist_agreed:
            raise bad(409, "already_requested", "You already asked to cancel. Waiting for the buyer owner.")
        c.stockist_agreed = True
    if c.stockist_agreed and c.buyer_agreed:
        c.status, o.status = "done", "cancelled"
        d = db.get(Deal, o.deal_id)
        _release(db, d)
        msg = "cancelled"
        notify_org(db, o.buyer_org_id, "order_cancelled", f"Order {o.order_no} cancelled", "Both owners agreed.", channels=("in_app",),
                   link=order_link(o.id), perm="order.view")
    rec(db, p, ctx, "order.cancel_" + msg, entity_type="order", entity_id=str(o.id), reason=reason)
    db.commit()
    return {"result": msg}


# ================================================================ orders, payment confirmation, dispatch (K9)

def _my_order(db: Session, p: Principal, ctx: ClientCtx, oid: uuid.UUID) -> Order:
    o = db.get(Order, oid)
    if not o or o.stockist_org_id != p.user.org_id:
        raise not_found(p, ctx, "order", oid, o.stockist_org_id if o else None)
    if not all_warehouses(p):
        d = db.get(Deal, o.deal_id)
        if d.warehouse_id and d.warehouse_id not in my_warehouse_ids(db, p):
            raise bad(403, "warehouse_not_assigned", "This order ships from a warehouse that isn't assigned to you.")
    return o


def _order_out(db: Session, o: Order, d: Deal, items, brands, orgs, whs, pays, disp, people, full=False) -> dict:
    dsp = disp.get(o.id, [])
    sent = round(sum(float(x.qty_mt) for x in dsp), 3)
    ok_pay = next((x for x in pays.get(o.id, []) if x.status == "success"), None)
    pend = latest_pending(pays.get(o.id, []))
    pi = payment_info(o, pays.get(o.id, []))
    transport = (d.services or {}).get("transport", {}).get("mode") in ("free", "per_mt")
    out = {
        "id": str(o.id), "order_no": o.order_no, "deal_no": d.deal_no, "status": o.status, "buyer": _org_name(orgs.get(o.buyer_org_id)),
        "item": items[d.item_id].name if d.item_id in items else (d.snapshot or {}).get("item"), "brand": brand_name(brands.get(d.brand_id)),
        "warehouse": whs.get(d.warehouse_id), "qty_mt": order_qty(o, d), "dispatched_mt": sent, "remaining_mt": round(order_qty(o, d) - sent, 3),
        "value": f(o.value), "delivery": (d.snapshot or {}).get("delivery"), "stockist_delivers": transport,
        "payment": {"reference": ok_pay.reference, "amount": f(ok_pay.amount), "at": iso(ok_pay.at)} if ok_pay else None,
        "payment_confirmed_at": iso(o.payment_confirmed_at), "hold_reason": o.hold_reason,
        "created_at": iso(o.created_at), "paid_at": iso(o.paid_at), "dispatched_at": iso(o.dispatched_at),
        "delivered_at": iso(o.delivered_at), "accepted_at": iso(o.accepted_at),
        "payment_mode": o.payment_mode, "pay": pi,
        "can_confirm_payment": (bool(ok_pay) and o.status == "paid" and not o.payment_confirmed_at) if o.payment_mode == "nbfc" else bool(pend),
        "can_record_payment": o.payment_mode == "self" and not ok_pay and not pend and o.status != "cancelled",
        "can_dispatch": can_dispatch_status(o) and order_qty(o, d) - sent > 0,
        "can_cancel": o.status in CANCELLABLE and not ok_pay and not pend and not dsp,
    }
    if full:
        out["breakup"] = breakup(db, d.rate, order_qty(o, d), d.services)
        out["dispatches"] = [{"id": str(x.id), "seq": x.seq, "qty_mt": f(x.qty_mt), "vehicle_no": x.vehicle_no, "lr_no": x.lr_no,
                              "transporter": x.transporter, "note": x.note, "by": people.get(x.by_user), "at": iso(x.at),
                              "photos": [{"name": ph.get("name"), "idx": i} for i, ph in enumerate(x.photos or [])],
                              "weighbridge": (x.weighbridge or {}).get("name")} for x in dsp]
        out["payments"] = [{"attempt": x.attempt, "status": x.status, "amount": f(x.amount), "reference": x.reference,
                            "error": x.error, "at": iso(x.at)} for x in pays.get(o.id, [])]
        if o.dispatch and not dsp:  # orders dispatched before dispatch records existed
            out["legacy_dispatch"] = o.dispatch
        c = db.execute(select(Cancellation).where(Cancellation.order_id == o.id).order_by(Cancellation.at.desc())).scalar()
        out["cancellation"] = {"status": c.status, "stockist_agreed": c.stockist_agreed, "buyer_agreed": c.buyer_agreed,
                               "reason": c.reason, "requested_side": c.requested_side} if c else None
        dsps = db.execute(select(Dispute).where(Dispute.order_id == o.id)).scalars().all()
        out["disputes"] = [{"id": str(x.id), "dispute_no": x.dispute_no, "status": x.status} for x in dsps]
    return out


TAB_STATUS = {"to_confirm": ["paid"], "to_dispatch": ["paid", "to_dispatch"], "with_nbfc": ["waiting_nbfc", "on_hold", "confirmed"],
              "buyer_to_pay": ["awaiting_payment"],
              "in_transit": ["dispatched", "delivered"], "done": ["accepted", "closed", "disputed", "cancelled"]}


@router.get("/orders")
def orders(tab: str = "to_dispatch", p: Principal = Depends(stockist("order.view")), db: Session = Depends(get_db)):
    org = p.user.org_id
    q = select(Order, Deal).join(Deal, Deal.id == Order.deal_id).where(Order.stockist_org_id == org)
    if tab in TAB_STATUS:
        q = q.where(Order.status.in_(TAB_STATUS[tab]))
    pending = latest_pending_ids()
    if tab == "to_confirm":  # NBFC paid and not confirmed yet, or a buyer reported paying
        q = select(Order, Deal).join(Deal, Deal.id == Order.deal_id).where(Order.stockist_org_id == org, or_(
            and_(Order.status == "paid", Order.payment_confirmed_at.is_(None), Order.payment_mode == "nbfc"), Order.id.in_(pending)))
    if tab == "to_dispatch":
        q = q.where(or_(Order.payment_confirmed_at.isnot(None), Order.status == "to_dispatch"))
    if tab == "to_collect":  # pay-later orders the buyer hasn't paid yet
        q = q.where(Order.payment_mode == "self", Order.pay_terms != "advance", Order.status != "cancelled", Order.id.not_in(received_ids()))
    if not all_warehouses(p):
        wh = my_warehouse_ids(db, p)
        q = q.where(Deal.warehouse_id.in_(wh) if wh else False)
    rows = db.execute(q.order_by(Order.created_at.desc()).limit(300)).all()
    ctx = _order_ctx(db, org, [o for o, _ in rows])
    return [_order_out(db, o, d, *ctx) for o, d in rows]


def _order_ctx(db: Session, org, orders_: list[Order]):
    ids = [o.id for o in orders_]
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({x.buyer_org_id for x in orders_}))).scalars()} if orders_ else {}
    whs = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.org_id == org)).scalars()}
    pays, disp = {}, {}
    for x in db.execute(select(Payment).where(Payment.order_id.in_(ids)).order_by(Payment.attempt)).scalars() if ids else []:
        pays.setdefault(x.order_id, []).append(x)
    for x in db.execute(select(Dispatch).where(Dispatch.order_id.in_(ids)).order_by(Dispatch.seq)).scalars() if ids else []:
        disp.setdefault(x.order_id, []).append(x)
    people = {u.id: u.full_name for u in db.execute(select(User).where(User.org_id == org)).scalars()}
    return items, brands, orgs, whs, pays, disp, people


@router.get("/orders/{oid}")
def order(oid: uuid.UUID, p: Principal = Depends(stockist("order.view")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    o = _my_order(db, p, ctx, oid)
    d = db.get(Deal, o.deal_id)
    return _order_out(db, o, d, *_order_ctx(db, p.user.org_id, [o]), full=True)


class PayConfirmIn(BaseModel):
    reference: str | None = Field(default=None, max_length=80)   # only when recording a payment the buyer didn't report
    paid_on: str | None = None


@router.post("/orders/{oid}/confirm-payment")
def confirm_payment(oid: uuid.UUID, body: PayConfirmIn | None = None, p: Principal = Depends(stockist("dispatch.manage", "deal.approve", any_of=True)),
                    ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """The stockist confirms the money reached them. NBFC orders: the NBFC's payment. Pay-myself orders: the payment the
    buyer reported, or one the stockist records itself (cash, cheque, a transfer the buyer didn't report)."""
    from datetime import date

    o = _my_order(db, p, ctx, oid)
    now = utcnow()
    if o.payment_mode == "nbfc":
        ok = db.execute(select(Payment).where(Payment.order_id == o.id, Payment.status == "success")).scalar()
        if o.status != "paid" or not ok:
            raise bad(409, "not_paid", "The NBFC hasn't paid for this order yet. You can confirm only after their payment.")
        if o.payment_confirmed_at:
            raise bad(409, "already_confirmed", "Payment was already confirmed.")
        o.payment_confirmed_at, o.payment_confirmed_by = now, p.user.id
        rec(db, p, ctx, "order.payment_confirmed", entity_type="order", entity_id=str(o.id), meta={"reference": ok.reference, "amount": float(ok.amount)})
        db.commit()
        return {"payment_confirmed_at": iso(o.payment_confirmed_at)}
    if o.status == "cancelled":
        raise bad(409, "cancelled", "This order was cancelled.")
    pays = list(db.execute(select(Payment).where(Payment.order_id == o.id).order_by(Payment.attempt)).scalars())
    if any(x.status == "success" for x in pays):
        raise bad(409, "already_confirmed", "Payment was already confirmed.")
    reported = latest_pending(pays)
    if reported is not None:  # a newer row records the confirmation (payments are append-only)
        x = Payment(order_id=o.id, attempt=len(pays) + 1, amount=reported.amount, status="success", reference=reported.reference,
                    source=reported.source, reported_by=p.user.id, proof=reported.proof, paid_on=reported.paid_on)
        db.add(x)
    else:
        ref = " ".join((body.reference if body else "") .split()).upper() if body and body.reference else ""
        if len(ref) < 3:
            raise bad(422, "reference_required", "The buyer hasn't reported this payment. Enter the UTR, cheque no. or \"CASH\" to record it.")
        try:
            day = date.fromisoformat(body.paid_on) if body and body.paid_on else now.date()
        except ValueError:
            raise bad(422, "bad_date", "Enter the date you received it.")
        if day > now.date():
            raise bad(422, "bad_date", "The date can't be in the future.")
        x = Payment(order_id=o.id, attempt=len(pays) + 1, amount=o.value, status="success", reference=ref, source="stockist",
                    reported_by=p.user.id, paid_on=day)
        db.add(x)
    o.paid_at = now
    o.payment_confirmed_at, o.payment_confirmed_by = now, p.user.id
    if o.status == "awaiting_payment":
        o.status = "paid"
    rec(db, p, ctx, "order.payment_confirmed", entity_type="order", entity_id=str(o.id),
        meta={"reference": x.reference, "amount": float(x.amount), "reported_by": x.source})
    notify_org(db, o.buyer_org_id, "payment_received", f"Order {o.order_no}: stockist confirmed your payment",
               f"₹{float(x.amount):,.0f}, reference {x.reference}." + (" The goods can now be dispatched." if o.status == "paid" else ""),
               channels=("in_app",), link=order_link(o.id), perm="order.view")
    db.commit()
    return {"payment_confirmed_at": iso(o.payment_confirmed_at), "status": o.status}


@router.post("/orders/{oid}/payment-not-received")
def payment_not_received(oid: uuid.UUID, body: ReasonIn, p: Principal = Depends(stockist("dispatch.manage", "deal.approve", any_of=True)),
                         ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """The buyer reported paying but the money hasn't arrived. The buyer is told and can report it again."""
    o = _my_order(db, p, ctx, oid)
    pays = list(db.execute(select(Payment).where(Payment.order_id == o.id).order_by(Payment.attempt)).scalars())
    x = latest_pending(pays)
    if o.payment_mode != "self" or x is None:
        raise bad(409, "nothing_reported", "There's no reported payment waiting for you on this order.")
    reason = need_reason(body.reason, "saying the payment didn't arrive")
    db.add(Payment(order_id=o.id, attempt=len(pays) + 1, amount=x.amount, status="failed", reference=x.reference, source=x.source,
                   reported_by=p.user.id, error=reason[:255], paid_on=x.paid_on))
    o.buyer_paid_at = None
    rec(db, p, ctx, "order.payment_not_received", entity_type="order", entity_id=str(o.id), reason=reason, meta={"reference": x.reference})
    notify_org(db, o.buyer_org_id, "payment_not_received", f"Order {o.order_no}: the stockist hasn't received your payment",
               f"Reference {x.reference}. {reason}. Check with your bank and report the payment again.", channels=("in_app",),
               link=order_link(o.id), perm="deal.approve")
    db.commit()
    return {"status": "not_received"}


@router.get("/orders/{oid}/payment-proof")
def payment_proof(oid: uuid.UUID, attempt: int, p: Principal = Depends(stockist("order.view")), ctx: ClientCtx = Depends(client_ctx),
                  db: Session = Depends(get_db)):
    o = _my_order(db, p, ctx, oid)
    x = db.execute(select(Payment).where(Payment.order_id == o.id, Payment.attempt == attempt)).scalar()
    if not x or not x.proof:
        raise bad(404, "not_found", "We couldn't find that receipt.")
    rec(db, p, ctx, "file.download", entity_type="payment", entity_id=str(x.id), meta={"sha256": x.proof["sha256"]})
    db.commit()
    return Response(storage.get(x.proof["key"]), media_type=x.proof["mime"],
                    headers={"Content-Disposition": f'inline; filename="{x.proof["name"]}"', "Cache-Control": "no-store"})


def _store(files: list[UploadFile], max_files: int, what: str) -> list[dict]:
    out = []
    if len(files) > max_files:
        raise bad(422, "too_many_files", f"Attach up to {max_files} {what}.")
    for up in files:
        data = up.file.read()
        try:
            key, mime, sha = storage.put(data)
        except ValueError as e:
            raise bad(422, "bad_file", f"{up.filename}: {e}")
        out.append({"key": key, "mime": mime, "sha256": sha, "name": (up.filename or "file")[:120], "bytes": len(data)})
    return out


@router.post("/orders/{oid}/dispatch")
def dispatch(oid: uuid.UUID, qty_mt: float = Form(...), vehicle_no: str = Form(...), lr_no: str | None = Form(None),
             transporter: str | None = Form(None), note: str | None = Form(None),
             photos: list[UploadFile] = File(...), weighbridge: UploadFile = File(...),
             p: Principal = Depends(stockist("dispatch.manage")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Record one vehicle. Several vehicles = partial dispatch. Loading photos and the weighbridge slip are required."""
    o = _my_order(db, p, ctx, oid)
    d = db.get(Deal, o.deal_id)
    if not can_dispatch_status(o):
        raise bad(409, "not_confirmed", "Confirm the payment first. Goods can't be dispatched before payment is confirmed."
                  if o.status in ("paid", "awaiting_payment") else "This order can't be dispatched now.")
    sent = db.scalar(select(func.coalesce(func.sum(Dispatch.qty_mt), 0)).where(Dispatch.order_id == o.id)) or 0
    remaining = round(order_qty(o, d) - float(sent), 3)
    if not 0 < qty_mt <= remaining:
        raise bad(422, "bad_qty", f"Enter a quantity between 0 and {remaining:g} MT (what's left to dispatch).")
    v = "".join(ch for ch in vehicle_no.upper() if ch.isalnum())
    if not 6 <= len(v) <= 12:
        raise bad(422, "bad_vehicle", "Enter the vehicle number, like MH 46 AB 1234.")
    stored = _store(photos, 10, "loading photos")
    if not stored:
        raise bad(422, "photos_required", "Attach at least one loading photo.")
    wb = _store([weighbridge], 1, "weighbridge slip")[0]
    seq = (db.scalar(select(func.max(Dispatch.seq)).where(Dispatch.order_id == o.id)) or 0) + 1
    x = Dispatch(order_id=o.id, seq=seq, qty_mt=qty_mt, vehicle_no=v, lr_no=(lr_no or "").strip()[:40] or None,
                 transporter=(transporter or "").strip()[:120] or None, photos=stored, weighbridge=wb,
                 note=(note or "").strip()[:255] or None, by_user=p.user.id)
    db.add(x)
    # stock leaves the warehouse: quantity and the held amount both go down
    if d.stock_line_id:
        s = db.get(StockLine, d.stock_line_id)
        mark_stock_move(db, "dispatch", o.order_no)
        s.qty_mt = max(0, float(s.qty_mt) - qty_mt)
        s.held_mt = max(0, float(s.held_mt) - qty_mt)
        d.held_mt = max(0, float(d.held_mt or 0) - qty_mt)
        s.version += 1
    full = round(remaining - qty_mt, 3) <= 0
    if full:
        o.status, o.dispatched_at = "dispatched", utcnow()
        o.dispatch = {"vehicles": seq, "qty_mt": order_qty(o, d)}
        start_due_clock(o, o.dispatched_at)
    rec(db, p, ctx, "order.dispatch", entity_type="order", entity_id=str(o.id),
        changes={"seq": seq, "qty_mt": qty_mt, "vehicle_no": v, "lr_no": x.lr_no, "photos": len(stored), "full": full},
        meta={"files": [s_["sha256"] for s_ in stored] + [wb["sha256"]]})
    notify_org(db, o.buyer_org_id, "dispatched", f"Order {o.order_no}: {qty_mt:g} MT dispatched",
               f"Vehicle {v}" + (f", LR {x.lr_no}" if x.lr_no else "") + ("." if full else f". {round(remaining - qty_mt, 3):g} MT still to come."),
               channels=("in_app",), link=order_link(o.id), perm="order.view")
    db.commit()
    return {"seq": seq, "full": full, "remaining_mt": round(remaining - qty_mt, 3)}


@router.get("/orders/{oid}/dispatches/{seq}/file")
def dispatch_file(oid: uuid.UUID, seq: int, which: str = "photo", idx: int = 0, p: Principal = Depends(stockist("order.view")),
                  ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    o = _my_order(db, p, ctx, oid)
    x = db.execute(select(Dispatch).where(Dispatch.order_id == o.id, Dispatch.seq == seq)).scalar()
    if not x:
        raise bad(404, "not_found", "We couldn't find that file.")
    meta = x.weighbridge if which == "weighbridge" else ((x.photos or [])[idx] if 0 <= idx < len(x.photos or []) else None)
    if not meta:
        raise bad(404, "not_found", "We couldn't find that file.")
    rec(db, p, ctx, "file.download", entity_type="dispatch", entity_id=str(x.id), meta={"which": which, "sha256": meta["sha256"]})
    db.commit()
    return Response(storage.get(meta["key"]), media_type=meta["mime"],
                    headers={"Content-Disposition": f'inline; filename="{meta["name"]}"', "Cache-Control": "no-store"})


# ================================================================ disputes (K10)

def _my_dispute(db: Session, p: Principal, ctx: ClientCtx, did: uuid.UUID) -> tuple[Dispute, Order]:
    x = db.get(Dispute, did)
    o = db.get(Order, x.order_id) if x else None
    if not x or o.stockist_org_id != p.user.org_id:
        raise not_found(p, ctx, "dispute", did, o.stockist_org_id if o else None)
    return x, o


def _visible_message(m: DisputeMessage) -> bool:
    return not (m.side == "admin" and m.body.startswith("[To buyer]"))


@router.get("/disputes")
def disputes(p: Principal = Depends(stockist("dispute.respond", "deal.approve", any_of=True)), db: Session = Depends(get_db)):
    org = p.user.org_id
    rows = db.execute(select(Dispute, Order).join(Order, Order.id == Dispute.order_id).where(Order.stockist_org_id == org)
                      .order_by(Dispute.raised_at.desc())).all()
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({o.buyer_org_id for _, o in rows}))).scalars()} if rows else {}
    last_side = {}
    for m in db.execute(select(DisputeMessage).where(DisputeMessage.dispute_id.in_([x.id for x, _ in rows])).order_by(DisputeMessage.at)).scalars() if rows else []:
        if _visible_message(m):
            last_side[m.dispute_id] = m.side
    return [{"id": str(x.id), "dispute_no": x.dispute_no, "order_no": o.order_no, "order_id": str(o.id), "buyer": _org_name(orgs.get(o.buyer_org_id)),
             "kind": x.kind, "status": x.status, "raised_at": iso(x.raised_at), "decision": x.decision,
             "needs_reply": x.status in ("open", "info_requested") and last_side.get(x.id) != "stockist"} for x, o in rows]


@router.get("/disputes/{did}")
def dispute(did: uuid.UUID, p: Principal = Depends(stockist("dispute.respond", "deal.approve", any_of=True)),
            ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    x, o = _my_dispute(db, p, ctx, did)
    d = db.get(Deal, o.deal_id)
    people = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_(
        select(DisputeMessage.by_user).where(DisputeMessage.dispute_id == x.id)))).scalars()}
    msgs = [m for m in db.execute(select(DisputeMessage).where(DisputeMessage.dispute_id == x.id).order_by(DisputeMessage.at)).scalars()
            if _visible_message(m)]
    return {"id": str(x.id), "dispute_no": x.dispute_no, "kind": x.kind, "status": x.status, "description": x.description,
            "raised_at": iso(x.raised_at), "decision": x.decision, "decision_reason": x.decision_reason, "decided_at": iso(x.decided_at),
            "order": {"id": str(o.id), "order_no": o.order_no, "qty_mt": f(d.qty_mt), "item": (d.snapshot or {}).get("item"),
                      "buyer": _org_name(db.get(Organisation, o.buyer_org_id))},
            "messages": [{"side": m.side, "body": m.body.replace("[To stockist] ", ""), "by": people.get(m.by_user) if m.side != "admin" else "Steel Exchange",
                          "evidence": [{"name": e.get("name"), "kind": e.get("kind")} for e in (m.evidence or [])], "at": iso(m.at)} for m in msgs],
            "can_respond": p.perms.has("dispute.respond") and x.status in ("open", "info_requested")}


@router.post("/disputes/{did}/respond")
def respond(did: uuid.UUID, body: str = Form(..., min_length=5, max_length=4000), files: list[UploadFile] = File(default=[]),
            p: Principal = Depends(stockist("dispute.respond")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    x, o = _my_dispute(db, p, ctx, did)
    if x.status not in ("open", "info_requested"):
        raise bad(409, "dispute_decided", "This dispute has been decided. Steel Exchange's decision is final.")
    stored = _store(files, 10, "files")
    db.add(DisputeMessage(dispute_id=x.id, side="stockist", body=body.strip(), by_user=p.user.id,
                          evidence=[{"name": s["name"], "kind": "photo" if s["mime"].startswith("image") else "document", "key": s["key"],
                                     "sha256": s["sha256"]} for s in stored]))
    rec(db, p, ctx, "dispute.respond", entity_type="dispute", entity_id=str(x.id), meta={"files": len(stored)})
    from app.admin_common import alert_supers  # admins decide disputes
    alert_supers(db, f"Stockist replied on {x.dispute_no}", f"Order {o.order_no}.", "/admin/disputes", kind="dispute")
    db.commit()
    return {"ok": True}


# ================================================================ reports (K11)

@router.get("/reports/price-history")
def price_history(item_id: uuid.UUID, warehouse_id: uuid.UUID | None = None, brand_id: uuid.UUID | None = None,
                  days: int = Query(30, ge=7, le=365), p: Principal = Depends(stockist("product.view")), db: Session = Depends(get_db)):
    """Our own daily rate and quantity per warehouse and brand."""
    wh = my_warehouse_ids(db, p)
    if warehouse_id:
        wh &= {warehouse_id}
    if not wh:
        return {"series": []}
    q = select(RateHistory.warehouse_id, RateHistory.brand_id, func.date(RateHistory.recorded_at).label("d"),
               func.avg(RateHistory.rate), func.avg(RateHistory.qty_mt)).where(
        RateHistory.org_id == p.user.org_id, RateHistory.item_id == item_id, RateHistory.warehouse_id.in_(wh),
        RateHistory.recorded_at >= window(days)).group_by(RateHistory.warehouse_id, RateHistory.brand_id, "d").order_by("d")
    if brand_id:
        q = q.where(RateHistory.brand_id == brand_id)
    brands = masters(db, "manufacturer")
    whs = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.id.in_(wh))).scalars()}
    series = {}
    for w, b, d, r, qty in db.execute(q).all():
        k = (w, b)
        series.setdefault(k, {"warehouse": whs.get(w), "brand": brand_name(brands.get(b)), "points": []})["points"].append(
            {"d": d.isoformat(), "rate": round(float(r), 2), "qty_mt": round(float(qty), 1)})
    return {"series": list(series.values())}


def _summary_rows(db: Session, org, days: int):
    since = window(days)
    quotes = db.execute(select(Quote).where(Quote.stockist_org_id == org, Quote.created_at >= since)).scalars().all()
    reqs = {r.id: r for r in db.execute(select(Requirement).where(Requirement.id.in_({q.requirement_id for q in quotes}))).scalars()} if quotes else {}
    first = {}
    for q in sorted(quotes, key=lambda x: x.created_at):
        if q.side == "stockist":
            first.setdefault(q.requirement_id, q)
    deals_ = db.execute(select(Deal).where(Deal.stockist_org_id == org, Deal.agreed_at >= since)).scalars().all()
    won = {d.requirement_id for d in deals_ if d.requirement_id and d.status != "rejected"}
    resp = [(q.created_at - reqs[q.requirement_id].created_at).total_seconds() / 3600 for q in first.values() if q.requirement_id in reqs]
    return quotes, first, deals_, won, resp


@router.get("/reports/summary")
def summary(days: int = Query(30, ge=7, le=365), p: Principal = Depends(stockist("product.view")), db: Session = Depends(get_db)):
    org = p.user.org_id
    quotes, first, deals_, won, resp = _summary_rows(db, org, days)
    items = masters(db, "item")
    by_item = {}
    for d in deals_:
        if d.status in ("approved",):
            k = items[d.item_id].name if d.item_id in items else "?"
            e = by_item.setdefault(k, {"item": k, "deals": 0, "qty_mt": 0.0, "value": 0.0})
            e["deals"] += 1
            e["qty_mt"] += float(d.qty_mt)
            e["value"] += float(d.qty_mt) * float(d.rate)
    resp_sorted = sorted(resp)
    return {
        "enquiries_quoted": len(first), "quotes_sent": sum(1 for q in quotes if q.side == "stockist"),
        "won": len(won), "win_rate": round(len(won) / len(first) * 100, 1) if first else None,
        "median_response_hours": round(resp_sorted[len(resp_sorted) // 2], 1) if resp_sorted else None,
        "deals_approved": sum(1 for d in deals_ if d.status == "approved"),
        "sales_value": round(sum(e["value"] for e in by_item.values()), 2),
        "by_item": sorted(({**e, "qty_mt": round(e["qty_mt"], 1), "value": round(e["value"], 2)} for e in by_item.values()), key=lambda e: -e["value"]),
    }


@router.get("/reports/export")
def report_export(kind: str = "quotes", days: int = Query(30, ge=7, le=365), format: str = "xlsx",
                  p: Principal = Depends(stockist("product.view")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    org = p.user.org_id
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    if kind == "quotes":
        quotes, *_ = _summary_rows(db, org, days)
        reqs = {r.id: r for r in db.execute(select(Requirement).where(Requirement.id.in_({q.requirement_id for q in quotes}))).scalars()} if quotes else {}
        rows = [[q.created_at, _enq_label(reqs[q.requirement_id]) if q.requirement_id in reqs else "", items[reqs[q.requirement_id].item_id].name if q.requirement_id in reqs else "",
                 q.side, q.action, f(q.rate), f(q.qty_mt), brand_name(brands.get(q.brand_id))] for q in quotes]
        return export(db, p, ctx, "my-quotes", ["When", "Enquiry", "Item", "By", "Action", "Rate ₹/MT", "Qty MT", "Brand"], rows, format)
    if kind == "sales":
        deals_ = db.execute(select(Deal).where(Deal.stockist_org_id == org, Deal.agreed_at >= window(days))).scalars().all()
        rows = [[d.deal_no, d.agreed_at, items[d.item_id].name if d.item_id in items else "", brand_name(brands.get(d.brand_id)), f(d.qty_mt), f(d.rate),
                 d.status] for d in deals_]
        return export(db, p, ctx, "my-sales", ["Deal", "Agreed", "Item", "Brand", "Qty MT", "Rate ₹/MT", "Status"], rows, format)
    wh = my_warehouse_ids(db, p)
    hist = db.execute(select(RateHistory).where(RateHistory.org_id == org, RateHistory.warehouse_id.in_(wh), RateHistory.recorded_at >= window(days))
                      .order_by(RateHistory.recorded_at)).scalars().all() if wh else []
    whs = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.org_id == org)).scalars()}
    rows = [[h.recorded_at, whs.get(h.warehouse_id), items[h.item_id].name if h.item_id in items else "", brand_name(brands.get(h.brand_id)),
             f(h.rate), f(h.qty_mt), h.how] for h in hist]
    return export(db, p, ctx, "my-rates", ["When", "Warehouse", "Item", "Brand", "Rate ₹/MT", "Qty MT", "How"], rows, format)


_ = (org_people_with, Organisation)

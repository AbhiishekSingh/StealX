"""Buyer side, part 1 (FINAL_MODULES_FEATURES §5–§6; ITEM_MASTER_ENQUIRY_RATES v1.7; CLIENT_FEEDBACK v1.8–v1.9;
PRICE_BASIS_AND_SERVICES): workspace context and home, find steel and stockists, enquiries (cart with saved
drafts, submit, extend, close item, close enquiry), direct requests, and the quotes page (compare, counter,
accept, decline).

Rules applied on the server:
- Only verified (active) buyer companies trade. Every query is limited to the caller's company.
- Buyers see a price only where the stockist switched on "Show price to buyers" for that line; a hidden
  price never leaves the server. Buyers never see internal requirement ids, only ENQ numbers.
- Strict turns in negotiation; quotes expire; a Purchase manager's accepted deal waits for the Buyer
  owner, an owner's acceptance counts as the buyer-side approval (decision: owner who accepts is auto-approved).
"""
import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app import audit, permissions
from app.admin_common import bad, get_setting, need_reason, notify, rec
from app.db import SessionLocal, get_db
from app.deps import ClientCtx, Principal, client_ctx, current_principal
from app.models import AuditEvent, AuditOutcome, Organisation, OrgStatus, OrgType, User, UserStatus
from app.item_spec import UNITS, clean_values, missing_required, to_mt
from app.models_admin import (
    CreditProfile, Deal, DealApproval, Document, EmiInstallment, Enquiry, MasterRecord, Order, OrgItem, Quote, RateHistory,
    Requirement, StockLine, Warehouse, WarehouseService,
)
from app.security import utcnow
from app.stockist_common import (
    IST, SERVICES, available, brand_name, breakup, buyer_visible, f, hours_since, iso, masters, next_no, org_people_with, window,
)
from app.trade_common import agreed_qty, check_payment_mode, check_terms, hold_stock, terms_label

router = APIRouter(prefix="/api/v1/buyer", tags=["buyer"])
MAX_LINES = 30


# ================================================================ access

def buyer(*codes: str, any_of: bool = False, trading: bool = True):
    """Dependency: a user of a buyer company holding the permission(s). Trading needs a verified company."""

    def checker(p: Principal = Depends(current_principal), ctx: ClientCtx = Depends(client_ctx)) -> Principal:
        if p.user.org.org_type == OrgType.buyer and trading and p.user.org.status != OrgStatus.active:
            raise HTTPException(403, detail={"code": "not_verified", "message": "Your company isn't verified yet, so it can't trade."})
        missing = [c for c in codes if not p.perms.has(c)]
        ok = (len(missing) < len(codes)) if any_of else not missing
        reason = None
        if p.user.org.org_type != OrgType.buyer:
            reason = "not a buyer"
        elif codes and not ok:
            reason = f"missing {', '.join(missing)}"
        if reason:
            with SessionLocal() as s:
                audit.record(s, "access.denied", outcome=AuditOutcome.denied, actor_user_id=p.user.id, actor_org_id=p.user.org_id,
                             ip=ctx.ip, user_agent=ctx.user_agent, reason=reason, meta={"permissions": list(codes)})
                s.commit()
            raise HTTPException(403, detail={"code": "forbidden", "message": "You don't have access to do this."})
        return p

    return checker


def _nf(p: Principal, ctx: ClientCtx, entity: str, eid, owner=None) -> HTTPException:
    from app.stockist_common import not_found

    return not_found(p, ctx, entity, eid, owner)


def _name(o: Organisation | None) -> str | None:
    return (o.trade_name or o.legal_name) if o else None


def _label(r: Requirement) -> str:
    return f"{r.enquiry_no} · item {r.line_no}" if r.enquiry_no else "Request"


def _cats(db: Session) -> dict:
    return {c.code: c.name for c in masters(db, "category").values()}


def _addresses(db: Session, org_id) -> list[Warehouse]:
    return list(db.execute(select(Warehouse).where(Warehouse.org_id == org_id, Warehouse.status == "active").order_by(Warehouse.name)).scalars())


def _owner_ids(db: Session, org_id) -> list:
    return [u.id for u in org_people_with(db, org_id, "deal.approve")]


# ================================================================ context, masters, home

@router.get("/context")
def context(p: Principal = Depends(buyer(trading=False)), db: Session = Depends(get_db)):
    org = p.user.org
    can = {k: p.perms.has(c) for k, c in (
        ("find", "product.view"), ("post", "requirement.post"), ("negotiate", "price.negotiate"), ("buy", "deal.buy_shown"),
        ("negotiations", "negotiation.view"), ("approve", "deal.approve"), ("orders", "order.view"), ("delivery", "delivery.respond"),
        ("disputes", "dispute.respond"), ("credit", "credit.manage"), ("team", "staff.manage"),
        ("profile", "company.view"), ("company_manage", "company.manage"), ("support", "support.raise"), ("addresses", "address.manage"))}
    return {"org": {"id": str(org.id), "name": _name(org), "status": org.status.value, "city": org.city},
            "can": can, "nbfc_credit": bool(org.linked_nbfc_id), "verified": org.status == OrgStatus.active, "counts": _counts(db, p) if org.status == OrgStatus.active else {}}


def _threads(db: Session, org, req_ids) -> dict:
    """requirement id -> stockist org id -> quotes (oldest first)."""
    out: dict = {}
    if not req_ids:
        return out
    for q in db.execute(select(Quote).where(Quote.buyer_org_id == org, Quote.requirement_id.in_(list(req_ids))).order_by(Quote.created_at)).scalars():
        out.setdefault(q.requirement_id, {}).setdefault(q.stockist_org_id, []).append(q)
    return out


def thread_state(th: list[Quote]) -> str:
    """From the buyer's side: offer (our turn) | waiting_stockist | expired | agreed | declined"""
    last = th[-1]
    if last.action == "accept":
        return "agreed"
    if last.action == "decline":
        return "declined"
    if last.side == "buyer":
        return "waiting_stockist"
    if last.valid_until and last.valid_until < utcnow():
        return "expired"
    return "offer"


def _open_reqs(db: Session, org) -> list[Requirement]:
    return list(db.execute(select(Requirement).where(Requirement.buyer_org_id == org, Requirement.status == "open",
                                                     Requirement.open_until > utcnow())).scalars())


def _counts(db: Session, p: Principal) -> dict:
    org = p.user.org_id
    out = {}
    reqs = _open_reqs(db, org)
    th = _threads(db, org, [r.id for r in reqs])
    out["enquiries"] = sum(1 for r in reqs for t in th.get(r.id, {}).values() if thread_state(t) == "offer")
    q = select(func.count()).select_from(Deal).where(Deal.buyer_org_id == org, Deal.status == "awaiting_approval", Deal.buyer_decision == "pending")
    out["deals"] = db.scalar(q) or 0
    out["orders"] = db.scalar(select(func.count()).select_from(Order).where(Order.buyer_org_id == org, Order.status.in_(["on_hold", "dispatched", "delivered"]))) or 0
    out["to_pay"] = _to_pay(db, org)
    from app.models_admin import Dispute

    out["disputes"] = db.scalar(select(func.count()).select_from(Dispute).join(Order, Order.id == Dispute.order_id).where(
        Order.buyer_org_id == org, Dispute.status.in_(["open", "info_requested"]))) or 0
    out["credit"] = db.scalar(select(func.count()).select_from(Document).where(Document.org_id == org, Document.requested_by_nbfc.isnot(None),
                                                                               Document.status.in_(["pending", "reupload"]))) or 0
    out["support"] = _support_waiting(db, org)
    return out


def _to_pay(db: Session, org) -> int:
    from app.trade_common import paid_or_sent_ids

    paid = paid_or_sent_ids()
    return db.scalar(select(func.count()).select_from(Order).where(
        Order.buyer_org_id == org, Order.payment_mode == "self", Order.status != "cancelled", Order.id.not_in(paid),
        (Order.status == "awaiting_payment") | (Order.pay_due_at.isnot(None)))) or 0


def _support_waiting(db: Session, org) -> int:
    from app.models_admin import SupportTicket

    return db.scalar(select(func.count()).select_from(SupportTicket).where(SupportTicket.org_id == org, SupportTicket.status == "waiting_company")) or 0


@router.get("/masters")
def buyer_masters(p: Principal = Depends(buyer(trading=False)), db: Session = Depends(get_db)):
    cats = _cats(db)
    items = sorted(masters(db, "item").values(), key=lambda m: (m.sort, m.name))
    bought = set(db.execute(select(OrgItem.item_id).where(OrgItem.org_id == p.user.org_id)).scalars())
    reasons = [m for m in masters(db, "reason").values() if m.status == "active"]
    return {
        "items": [{"id": str(m.id), "name": m.name, "category": cats.get(m.data.get("category"), m.data.get("category")),
                   "category_code": m.data.get("category"),
                   "product": m.data.get("product"), "grade": m.data.get("grade"), "size": m.data.get("size"), "form": m.data.get("form"),
                   "spec": m.data.get("spec") or [], "grades": m.data.get("grades") or [], "weight": m.data.get("weight") or {"method": "none"},
                   "mine": m.id in bought} for m in items if m.status == "active"],
        "brands": [{"id": str(b.id), "name": b.name, "short": brand_name(b)} for b in sorted(masters(db, "manufacturer").values(), key=lambda m: m.sort) if b.status == "active"],
        "addresses": [{"id": str(w.id), "name": w.name, "address": w.address, "city": w.city, "state": w.state} for w in _addresses(db, p.user.org_id)],
        "reasons": {k: [r.name for r in sorted(reasons, key=lambda r: r.sort) if r.data.get("list") == k]
                    for k in ("deal_rejection", "cancellation", "dispute_type")},
        "gst_pct": float(get_setting(db, "gst_percent")), "open_days": int(get_setting(db, "requirement_open_days")),
        "delivery_window_hours": int(get_setting(db, "delivery_window_hours")),
        "direct_reply_hours": int(get_setting(db, "direct_request_reply_hours")),
    }


@router.get("/home")
def home(p: Principal = Depends(buyer()), db: Session = Depends(get_db)):
    org = p.user.org_id
    c = _counts(db, p)
    acts = []
    if c.get("enquiries") and p.perms.has("price.negotiate"):
        acts.append(("quotes", f"{c['enquiries']} offer{'s' if c['enquiries'] > 1 else ''} from stockists to answer", "/buyer/enquiries", True))
    if c.get("deals"):
        if p.perms.has("deal.approve"):
            acts.append(("deals", f"{c['deals']} deal{'s' if c['deals'] > 1 else ''} waiting for your approval", "/buyer/deals", True))
        else:
            acts.append(("deals", f"{c['deals']} deal{'s' if c['deals'] > 1 else ''} waiting for the Buyer owner", "/buyer/deals", False))
    rows = db.execute(select(Order.status, func.count()).where(Order.buyer_org_id == org).group_by(Order.status)).all()
    by = dict(rows)
    if c.get("to_pay"):
        acts.append(("pay", f"{c['to_pay']} order{'s' if c['to_pay'] > 1 else ''} to pay the stockist for", "/buyer/orders?tab=to_pay", True))
    if by.get("delivered"):
        acts.append(("accept", f"{by['delivered']} deliver{'ies' if by['delivered'] > 1 else 'y'} to accept or dispute", "/buyer/orders?tab=to_accept", True))
    if by.get("dispatched"):
        acts.append(("receive", f"{by['dispatched']} order{'s' if by['dispatched'] > 1 else ''} on the way: confirm when received", "/buyer/orders?tab=on_the_way", False))
    if by.get("on_hold"):
        acts.append(("hold", f"{by['on_hold']} order{'s' if by['on_hold'] > 1 else ''} held by the NBFC for credit", "/buyer/orders?tab=with_nbfc", True))
    if c.get("credit"):
        acts.append(("credit", f"The NBFC asked for {c['credit']} document{'s' if c['credit'] > 1 else ''}", "/buyer/credit", True))
    if c.get("disputes"):
        acts.append(("disputes", f"{c['disputes']} open dispute{'s' if c['disputes'] > 1 else ''}", "/buyer/disputes", False))
    hrs = int(get_setting(db, "direct_request_reply_hours"))
    stale_direct = [r for r in _open_reqs(db, org) if r.kind == "direct" and r.created_at < utcnow() - timedelta(hours=hrs)
                    and not db.scalar(select(func.count()).select_from(Quote).where(Quote.requirement_id == r.id))]
    if stale_direct and p.perms.has("requirement.post"):
        acts.append(("direct", f"{len(stale_direct)} direct request{'s' if len(stale_direct) > 1 else ''} with no reply: post to all stockists?", "/buyer/enquiries?tab=open", False))
    soon = [r for r in _open_reqs(db, org) if r.open_until < utcnow() + timedelta(hours=12)]
    if soon:
        acts.append(("expiring", f"{len(soon)} enquiry item{'s' if len(soon) > 1 else ''} closing in the next 12 hours", "/buyer/enquiries", False))
    acts.sort(key=lambda a: not a[3])

    open_items = len(_open_reqs(db, org))
    in_progress = sum(v for k, v in by.items() if k in ("waiting_nbfc", "on_hold", "confirmed", "paid", "dispatched", "delivered"))
    cp = db.execute(select(CreditProfile).where(CreditProfile.buyer_org_id == org).order_by(CreditProfile.updated_at.desc())).scalar()
    nxt = db.execute(select(EmiInstallment).where(EmiInstallment.buyer_org_id == org, EmiInstallment.status.in_(["due", "overdue"]))
                     .order_by(EmiInstallment.due_date)).scalar()
    return {
        "actions": [{"kind": k, "title": t, "link": l, "urgent": u} for k, t, l, u in acts],
        "figures": {"open_items": open_items, "offers": c.get("enquiries", 0), "orders_in_progress": in_progress,
                    "credit_available": f(max(0, float(cp.limit_amount) - float(cp.used_amount))) if cp and cp.status == "approved" else None,
                    "credit_status": cp.status if cp else None,
                    "next_emi": {"amount": f(nxt.amount), "due": nxt.due_date.isoformat(), "overdue": nxt.status == "overdue"} if nxt else None},
    }


# ================================================================ find steel (B1)

def _visible_lines(db: Session, item_id=None):
    q = (select(StockLine, Warehouse, Organisation).join(Warehouse, Warehouse.id == StockLine.warehouse_id)
         .join(Organisation, Organisation.id == StockLine.org_id)
         .where(Organisation.status == OrgStatus.active, Warehouse.status == "active", StockLine.status == "live"))
    if item_id:
        q = q.where(StockLine.item_id == item_id)
    return [(s, w, o) for s, w, o in db.execute(q).all() if buyer_visible(db, s)]


def _row(db, s: StockLine, w: Warehouse, o: Organisation, items, brands, cats, svc) -> dict:
    it = items.get(s.item_id)
    shown = bool(s.show_price)
    return {
        "stock_line_id": str(s.id), "stockist_id": str(o.id), "stockist": _name(o), "warehouse": w.name, "city": w.city, "state": w.state,
        "item_id": str(s.item_id), "item": it.name if it else "?", "category": cats.get((it.data or {}).get("category")) if it else None,
        "size": (it.data or {}).get("size") if it else None, "grade": (it.data or {}).get("grade") if it else None,
        "brand_id": str(s.brand_id) if s.brand_id else None, "brand": brand_name(brands.get(s.brand_id)),
        "available_mt": round(available(s), 3), "min_order_mt": f(o.min_order_qty),
        # the rate leaves the server only where the stockist shows it
        "rate": f(s.rate) if shown else None, "rate_updated_at": iso(s.rate_updated_at) if shown else None, "price_shown": shown,
        "services": svc.get(w.id, {}),
        "pay_terms": o.default_pay_terms, "pay_label": terms_label(o.default_pay_terms or "advance", o.default_credit_days),
    }


def _svc_map(db: Session, wh_ids) -> dict:
    out = {}
    for x in db.execute(select(WarehouseService).where(WarehouseService.warehouse_id.in_(list(wh_ids)))).scalars() if wh_ids else []:
        out.setdefault(x.warehouse_id, {})[x.service] = {"mode": x.mode, "rate": f(x.rate)}
    return out


@router.get("/find")
def find(item_id: uuid.UUID | None = None, category: str | None = None, state: str | None = None, city: str | None = None,
         brand_id: uuid.UUID | None = None, shown_only: bool = False, q: str | None = None,
         p: Principal = Depends(buyer("product.view")), db: Session = Depends(get_db)):
    items, brands, cats = masters(db, "item"), masters(db, "manufacturer"), _cats(db)
    rows = _visible_lines(db, item_id)
    svc = _svc_map(db, {w.id for _, w, _ in rows})
    out = [_row(db, s, w, o, items, brands, cats, svc) for s, w, o in rows]
    out = [r for r in out if (not category or r["category"] == category) and (not state or r["state"] == state) and (not city or r["city"] == city)
           and (not brand_id or r["brand_id"] == str(brand_id)) and (not shown_only or r["price_shown"])
           and (not q or q.lower() in f"{r['item']} {r['stockist']} {r['brand']} {r['city']}".lower())]
    out.sort(key=lambda r: (r["item"], r["rate"] is None, r["rate"] or 0, -r["available_mt"]))
    return {"rows": out[:500], "total": len(out),
            "facets": {"states": sorted({r["state"] for r in out}), "cities": sorted({r["city"] for r in out}),
                       "categories": sorted({r["category"] for r in out if r["category"]})}}


@router.get("/find/stockists")
def stockists_for(item_id: uuid.UUID, p: Principal = Depends(buyer("product.view")), db: Session = Depends(get_db)):
    """(a) Available now; (b) had this item in the last 6 months (last date, typical quantity, city)."""
    items, brands, cats = masters(db, "item"), masters(db, "manufacturer"), _cats(db)
    now_rows = _visible_lines(db, item_id)
    svc = _svc_map(db, {w.id for _, w, _ in now_rows})
    now_orgs = {o.id for _, _, o in now_rows}
    hist = db.execute(select(RateHistory.org_id, RateHistory.city, func.max(RateHistory.recorded_at), func.avg(RateHistory.qty_mt))
                      .join(Organisation, Organisation.id == RateHistory.org_id)
                      .where(RateHistory.item_id == item_id, RateHistory.recorded_at >= window(183), RateHistory.qty_mt > 0,
                             Organisation.status == OrgStatus.active, Organisation.org_type == OrgType.stockist)
                      .group_by(RateHistory.org_id, RateHistory.city)).all()
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({h[0] for h in hist}))).scalars()} if hist else {}
    had = {}
    for oid, city, last, avg_q in hist:
        if oid in now_orgs:
            continue
        e = had.setdefault(oid, {"stockist_id": str(oid), "stockist": _name(orgs.get(oid)), "cities": set(), "last_available": last, "typical_mt": 0})
        e["cities"].add(city)
        e["last_available"] = max(e["last_available"], last)
        e["typical_mt"] = max(e["typical_mt"], round(float(avg_q)))
    return {"available": [_row(db, s, w, o, items, brands, cats, svc) for s, w, o in now_rows],
            "had_recently": [{**e, "cities": sorted(e["cities"]), "last_available": iso(e["last_available"])}
                             for e in sorted(had.values(), key=lambda e: e["last_available"], reverse=True)]}


# ================================================================ enquiries: drafts (B2)

class LineIn(BaseModel):
    item_id: uuid.UUID
    qty: float = Field(gt=0, le=100000)
    unit: str = "MT"  # MT | KG | PCS (pieces need the item's weight rule and its fields)
    spec: dict = Field(default_factory=dict)  # values for the item's specification template
    grade: str | None = Field(default=None, max_length=80)
    rule_mode: str = "any"  # any | preferred | exclude | only
    brand_ids: list[uuid.UUID] = []
    note: str | None = Field(default=None, max_length=500)


class EnquiryIn(BaseModel):
    delivery_warehouse_id: uuid.UUID | None = None
    required_by: date | None = None
    open_hours: int | None = Field(default=None, ge=1, le=60 * 24)
    services_wanted: list[str] = []
    note: str | None = Field(default=None, max_length=1000)
    lines: list[LineIn] = Field(default=[], max_length=MAX_LINES)
    version: int | None = None


def _next_enquiry_no(db: Session) -> str:
    n = db.scalar(select(func.count()).select_from(Enquiry)) or 0
    return f"ENQ-{5001 + n}"


def _enq(db: Session, p: Principal, ctx: ClientCtx, eid: uuid.UUID) -> Enquiry:
    e = db.get(Enquiry, eid)
    if not e or e.buyer_org_id != p.user.org_id:
        raise _nf(p, ctx, "enquiry", eid, e.buyer_org_id if e else None)
    return e


def _apply_draft(db: Session, p: Principal, e: Enquiry, body: EnquiryIn) -> None:
    if body.delivery_warehouse_id:
        w = db.get(Warehouse, body.delivery_warehouse_id)
        if not w or w.org_id != p.user.org_id or w.status != "active":
            raise bad(422, "bad_address", "Choose one of your delivery addresses.")
        e.delivery_warehouse_id, e.address, e.city, e.state = w.id, w.address, w.city, w.state
    bad_svc = [s for s in body.services_wanted if s not in SERVICES]
    if bad_svc:
        raise bad(422, "bad_service", "Unknown service.")
    e.required_by, e.open_hours, e.note = body.required_by, body.open_hours, (body.note or "").strip() or None
    e.services_wanted = sorted(set(body.services_wanted))
    e.lines = [{**ln.model_dump(mode="json")} for ln in body.lines]
    e.updated_at = utcnow()
    e.version += 1


@router.post("/enquiries")
def create_draft(body: EnquiryIn, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
                 db: Session = Depends(get_db)):
    e = Enquiry(enquiry_no=_next_enquiry_no(db), buyer_org_id=p.user.org_id, status="draft", created_by=p.user.id, version=0, lines=[])
    db.add(e)
    _apply_draft(db, p, e, body)
    db.flush()
    rec(db, p, ctx, "enquiry.draft_saved", entity_type="enquiry", entity_id=str(e.id), meta={"lines": len(body.lines)})
    db.commit()
    return _enq_out(db, e)


@router.put("/enquiries/{eid}")
def save_draft(eid: uuid.UUID, body: EnquiryIn, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
               db: Session = Depends(get_db)):
    e = _enq(db, p, ctx, eid)
    if e.status != "draft":
        raise bad(409, "not_draft", "This enquiry was already submitted. Change it from its items instead.")
    if body.version is not None and body.version != e.version:
        raise bad(409, "changed", "Someone else changed this draft. Reload to see the latest.")
    _apply_draft(db, p, e, body)
    db.commit()
    return _enq_out(db, e)


@router.delete("/enquiries/{eid}")
def delete_draft(eid: uuid.UUID, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
                 db: Session = Depends(get_db)):
    e = _enq(db, p, ctx, eid)
    if e.status != "draft":
        raise bad(409, "not_draft", "Only drafts can be deleted. Close a submitted enquiry instead.")
    rec(db, p, ctx, "enquiry.draft_deleted", entity_type="enquiry", entity_id=str(e.id))
    db.delete(e)
    db.commit()
    return {"ok": True}


def _rule_ok(db: Session, ln: dict, brands: dict) -> dict:
    mode = ln.get("rule_mode") or "any"
    if mode not in ("any", "preferred", "exclude", "only"):
        raise bad(422, "bad_rule", "Choose Any, Preferred, Exclude or Only selected.")
    ids = [str(b) for b in ln.get("brand_ids") or []]
    if any(uuid.UUID(b) not in brands for b in ids):
        raise bad(422, "bad_brand", "Choose manufacturers from the list.")
    if mode != "any" and not ids:
        raise bad(422, "brands_needed", "Pick at least one manufacturer for this rule, or choose Any.")
    return {"mode": mode, "brands": ids if mode != "any" else []}


def _reach(db: Session, item_id, qty_mt: float, target=None) -> list[Organisation]:
    """Stockists this item reaches: active, dealing in the item, minimum order not higher than the quantity."""
    q = select(Organisation).join(OrgItem, OrgItem.org_id == Organisation.id).where(
        OrgItem.item_id == item_id, Organisation.org_type == OrgType.stockist, Organisation.status == OrgStatus.active)
    if target:
        q = q.where(Organisation.id == target)
    return [o for o in db.execute(q).scalars() if not o.min_order_qty or float(o.min_order_qty) <= qty_mt]


@router.post("/enquiries/{eid}/submit")
def submit(eid: uuid.UUID, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
           db: Session = Depends(get_db)):
    """Each line becomes a requirement sent all-India to every active stockist that deals in the item
    (including those with no stock today). The specification is a snapshot."""
    e = _enq(db, p, ctx, eid)
    if e.status != "draft":
        raise bad(409, "not_draft", "This enquiry was already submitted.")
    return _submit(db, p, ctx, e)


def _submit(db: Session, p: Principal, ctx: ClientCtx, e: Enquiry, target: Organisation | None = None):
    if not e.lines:
        raise bad(422, "no_lines", "Add at least one item.")
    if not e.delivery_warehouse_id:
        raise bad(422, "address_needed", "Choose the delivery address.")
    today = datetime.now(IST).date()
    if not e.required_by or e.required_by < today:
        raise bad(422, "bad_date", "Choose a required-by date from today onwards.")
    hours = e.open_hours or int(get_setting(db, "requirement_open_days")) * 24
    now = utcnow()
    open_until = now + timedelta(hours=hours)
    ends = datetime(e.required_by.year, e.required_by.month, e.required_by.day, 23, 59, tzinfo=IST)
    if open_until > ends:
        raise bad(422, "open_after_required", "The enquiry would stay open past the required-by date. Shorten the open period or move the date.")
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    plan = []
    for i, ln in enumerate(e.lines, start=1):
        it = items.get(uuid.UUID(str(ln["item_id"])))
        if not it or it.status != "active":
            raise bad(422, "bad_item", f"Item {i}: choose an item from the list.")
        unit = (ln.get("unit") or "MT").upper()
        if unit not in UNITS:
            raise bad(422, "bad_unit", f"Item {i}: quantity must be in MT, kg or pieces.")
        d = it.data or {}
        values, problems = clean_values(d, ln.get("spec"))
        if problems:
            raise bad(422, "bad_spec", f"Item {i} ({it.name}): {problems[0]}")
        need = missing_required(d, values, unit)
        if need:
            raise bad(422, "spec_needed", f"Item {i} ({it.name}): enter {', '.join(need)}.")
        if ln.get("grade") and d.get("grades") and ln["grade"] not in d["grades"]:
            raise bad(422, "bad_grade", f"Item {i} ({it.name}): choose a grade from the list.")
        qty_mt, why = to_mt(d, float(ln["qty"]), unit, values)
        if qty_mt is None:
            raise bad(422, "weight_pending", f"Item {i} ({it.name}): weight pending. {why}")
        ln = {**ln, "spec": values}
        if qty_mt < 0.1:
            raise bad(422, "qty_small", f"Item {i}: the smallest quantity is 0.1 MT (100 kg).")
        rule = _rule_ok(db, ln, brands)
        reach = _reach(db, it.id, qty_mt, target.id if target else None)
        if not reach:
            raise bad(422, "no_stockist", f"Item {i} ({it.name}): no verified stockist can take this"
                      + (" (they don't deal in it or their minimum order is higher)." if not target else " request. Choose another stockist or post to all."))
        plan.append((i, it, unit, qty_mt, rule, reach, ln))
    for i, it, unit, qty_mt, rule, reach, ln in plan:
        d = it.data or {}  # the snapshot below doesn't change when the master changes later
        r = Requirement(ref=next_no("REQ"), enquiry_id=e.id, enquiry_no=e.enquiry_no, line_no=i, buyer_org_id=e.buyer_org_id,
                        kind="direct" if target else "post", target_org_id=target.id if target else None, item_id=it.id, qty_mt=qty_mt,
                        qty_unit=unit, city=e.city, state=e.state, required_by=e.required_by, open_until=open_until, status="open",
                        notified_count=len(reach), created_by=p.user.id, created_at=now,
                        spec={"item": it.name, "product": d.get("product"), "grade": ln.get("grade") or d.get("grade"), "size": d.get("size"),
                              "form": d.get("form"), "qty": ln["qty"], "unit": unit, "values": ln.get("spec") or {},
                              "fields": [{"key": f["key"], "label": f["label"], "unit": f.get("unit")} for f in d.get("spec") or []
                                         if (ln.get("spec") or {}).get(f["key"]) not in (None, "")]},
                        manufacturer_rule=rule, services_wanted=e.services_wanted or [], address=e.address,
                        note=((ln.get("note") or "").strip() or None))
        db.add(r)
        db.flush()
        people = {u.id for o in reach for u in org_people_with(db, o.id, "price.negotiate")}
        notify(db, people, "enquiry" if not target else "direct_request",
               f"{'Direct request' if target else 'New enquiry'}: {it.name}, {qty_mt:g} MT",
               f"{_name(p.user.org)} · {e.city} · {e.enquiry_no} item {i}", "/stockist/enquiries" + ("?tab=direct" if target else ""))
    e.status, e.submitted_at, e.submitted_by = "submitted", now, p.user.id
    rec(db, p, ctx, "enquiry.submit", entity_type="enquiry", entity_id=str(e.id),
        changes={"lines": len(plan), "open_until": iso(open_until), "kind": "direct" if target else "post"},
        meta={"enquiry_no": e.enquiry_no, "stockists": sum(len(x[5]) for x in plan)})
    db.commit()
    return {"enquiry_no": e.enquiry_no, "items": len(plan), "stockists_notified": sum(len(x[5]) for x in plan), "open_until": iso(open_until)}


# ================================================================ ask a stockist directly (B3)

class AskIn(BaseModel):
    stockist_id: uuid.UUID
    delivery_warehouse_id: uuid.UUID
    required_by: date
    open_hours: int | None = Field(default=None, ge=1, le=60 * 24)
    services_wanted: list[str] = []
    line: LineIn


@router.post("/ask")
def ask_stockist(body: AskIn, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
                 db: Session = Depends(get_db)):
    """A private price request to one stockist for one item."""
    st = db.get(Organisation, body.stockist_id)
    if not st or st.org_type != OrgType.stockist or st.status != OrgStatus.active:
        raise bad(422, "bad_stockist", "Choose a verified stockist.")
    e = Enquiry(enquiry_no=_next_enquiry_no(db), buyer_org_id=p.user.org_id, kind="direct", target_org_id=st.id, status="draft",
                created_by=p.user.id, version=0, lines=[])
    db.add(e)
    _apply_draft(db, p, e, EnquiryIn(delivery_warehouse_id=body.delivery_warehouse_id, required_by=body.required_by, open_hours=body.open_hours,
                                     services_wanted=body.services_wanted, lines=[body.line]))
    db.flush()
    return _submit(db, p, ctx, e, target=st)


# ================================================================ enquiries: list, detail, quotes (B2/B4)

def _enq_out(db: Session, e: Enquiry, reqs: list[Requirement] | None = None, threads: dict | None = None, orgs: dict | None = None) -> dict:
    out = {"id": str(e.id), "enquiry_no": e.enquiry_no, "kind": e.kind, "status": e.status, "address": e.address, "city": e.city, "state": e.state,
           "delivery_warehouse_id": str(e.delivery_warehouse_id) if e.delivery_warehouse_id else None,
           "required_by": e.required_by.isoformat() if e.required_by else None, "open_hours": e.open_hours,
           "services_wanted": e.services_wanted or [], "note": e.note, "lines": e.lines or [], "version": e.version,
           "created_at": iso(e.created_at), "submitted_at": iso(e.submitted_at), "closed_at": iso(e.closed_at), "close_reason": e.close_reason,
           "stockist": _name(orgs.get(e.target_org_id)) if orgs and e.target_org_id else None}
    if reqs is not None:
        out["items"] = [_req_summary(db, r, (threads or {}).get(r.id, {})) for r in reqs]
    return out


def _req_status(r: Requirement) -> str:
    return "expired" if r.status == "open" and r.open_until <= utcnow() else r.status


def _req_summary(db: Session, r: Requirement, th: dict) -> dict:
    states = [thread_state(t) for t in th.values()]
    offers = [t[-1] for t in th.values() if thread_state(t) == "offer"]
    return {"id": str(r.id), "label": _label(r), "line_no": r.line_no, "item": (r.spec or {}).get("item"), "spec": r.spec or {},
            "qty_mt": f(r.qty_mt), "agreed_mt": agreed_qty(db, r.id), "status": _req_status(r), "kind": r.kind,
            "open_until": iso(r.open_until), "hours_left": round((r.open_until - utcnow()).total_seconds() / 3600, 1),
            "notified": r.notified_count, "quotes": len(th), "to_answer": states.count("offer"),
            "lowest": min((float(q.rate) for q in offers), default=None), "agreed": states.count("agreed")}


@router.get("/enquiries")
def enquiries(tab: str = "open", p: Principal = Depends(buyer("negotiation.view", "requirement.post", any_of=True)), db: Session = Depends(get_db)):
    """tab: open | drafts | closed"""
    org = p.user.org_id
    q = select(Enquiry).where(Enquiry.buyer_org_id == org)
    q = q.where(Enquiry.status == "draft") if tab == "drafts" else q.where(Enquiry.status != "draft")
    es = db.execute(q.order_by(Enquiry.created_at.desc()).limit(200)).scalars().all()
    reqs = db.execute(select(Requirement).where(Requirement.enquiry_id.in_([e.id for e in es])).order_by(Requirement.line_no)).scalars().all() if es else []
    # legacy requirements (posted before enquiries existed) appear as their own enquiry
    legacy = db.execute(select(Requirement).where(Requirement.buyer_org_id == org, Requirement.enquiry_id.is_(None),
                                                  Requirement.created_at >= window(90))).scalars().all() if tab != "drafts" else []
    th = _threads(db, org, [r.id for r in reqs] + [r.id for r in legacy])
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({e.target_org_id for e in es if e.target_org_id}))).scalars()}
    by_e = {}
    for r in reqs:
        by_e.setdefault(r.enquiry_id, []).append(r)
    out = [_enq_out(db, e, by_e.get(e.id, []), th, orgs) for e in es]
    for r in legacy:
        out.append({"id": None, "enquiry_no": r.enquiry_no or "Request", "kind": r.kind, "status": "submitted", "city": r.city, "address": r.address,
                    "required_by": r.required_by.isoformat() if r.required_by else None, "submitted_at": iso(r.created_at),
                    "services_wanted": r.services_wanted or [], "items": [_req_summary(db, r, th.get(r.id, {}))], "legacy": True})
    if tab == "open":
        out = [x for x in out if any(i["status"] == "open" for i in x.get("items", []))]
    elif tab == "closed":
        out = [x for x in out if x.get("items") and not any(i["status"] == "open" for i in x["items"])]
    out.sort(key=lambda x: x.get("submitted_at") or x.get("created_at") or "", reverse=True)
    return out


def _req(db: Session, p: Principal, ctx: ClientCtx, rid: uuid.UUID) -> Requirement:
    r = db.get(Requirement, rid)
    if not r or r.buyer_org_id != p.user.org_id:
        raise _nf(p, ctx, "requirement", rid, r.buyer_org_id if r else None)
    return r


def _quote_view(db: Session, q: Quote, brands, whs, base_req: Requirement) -> dict:
    w = whs.get(q.warehouse_id)
    return {"id": str(q.id), "side": q.side, "action": q.action, "rate": f(q.rate), "qty_mt": f(q.qty_mt), "brand": brand_name(brands.get(q.brand_id)),
            "warehouse": w.name if w else None, "city": w.city if w else None, "services": q.services, "credit_days": q.credit_days,
            "pay_terms": q.pay_terms, "pay_label": terms_label(q.pay_terms, q.credit_days),
            "quoted_incl_gst": f(q.quoted_incl_gst), "terms": q.terms, "valid_until": iso(q.valid_until), "at": iso(q.created_at)}


@router.get("/items/{rid}")
def item_quotes(rid: uuid.UUID, p: Principal = Depends(buyer("negotiation.view", "requirement.post", any_of=True)),
                ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Quotes page (v1.9): the item card on top, quotes received below, one thread per stockist."""
    r = _req(db, p, ctx, rid)
    th = _threads(db, p.user.org_id, [r.id]).get(r.id, {})
    brands = masters(db, "manufacturer")
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_(list(th) + ([r.target_org_id] if r.target_org_id else [])))).scalars()} if th or r.target_org_id else {}
    whs = {w.id: w for w in db.execute(select(Warehouse).where(Warehouse.id.in_({q.warehouse_id for t in th.values() for q in t if q.warehouse_id}))).scalars()} if th else {}
    offers = [t[-1] for t in th.values() if thread_state(t) == "offer"]
    lowest = min((float(q.rate) for q in offers), default=None)
    rule = r.manufacturer_rule or {"mode": "any", "brands": []}
    remaining = round(float(r.qty_mt) - agreed_qty(db, r.id), 3)
    threads = []
    for oid, t in th.items():
        st = thread_state(t)
        last_offer = next((q for q in reversed(t) if q.side == "stockist"), None)
        first_offer = next((q for q in t if q.side == "stockist"), None)
        services = (first_offer.services if first_offer else None) or {}
        threads.append({
            "stockist_id": str(oid), "stockist": _name(orgs.get(oid)), "city": (orgs.get(oid).city if orgs.get(oid) else None), "state": st,
            "offer": _quote_view(db, last_offer, brands, whs, r) if last_offer else None, "services": services,
            "lowest": last_offer is not None and lowest is not None and float(last_offer.rate) == lowest and st == "offer",
            "breakup": breakup(db, last_offer.rate, last_offer.qty_mt, services) if last_offer else None,
            "history": [_quote_view(db, q, brands, whs, r) for q in t],
        })
    threads.sort(key=lambda x: (x["state"] != "offer", x["offer"]["rate"] if x["offer"] else 1e12))
    hrs = int(get_setting(db, "direct_request_reply_hours"))
    deals = db.execute(select(Deal).where(Deal.requirement_id == r.id)).scalars().all()
    return {
        "id": str(r.id), "label": _label(r), "enquiry_id": str(r.enquiry_id) if r.enquiry_id else None, "kind": r.kind,
        "stockist": _name(orgs.get(r.target_org_id)) if r.target_org_id else None, "item": (r.spec or {}).get("item"), "spec": r.spec or {},
        "qty_mt": f(r.qty_mt), "agreed_mt": round(float(r.qty_mt) - remaining, 3), "remaining_mt": remaining, "address": r.address, "city": r.city,
        "required_by": r.required_by.isoformat() if r.required_by else None, "open_until": iso(r.open_until),
        "hours_left": round((r.open_until - utcnow()).total_seconds() / 3600, 1), "status": _req_status(r),
        "services_wanted": r.services_wanted or [], "note": r.note, "notified": r.notified_count,
        "manufacturer_rule": {"mode": rule.get("mode", "any"), "brands": [brand_name(brands.get(uuid.UUID(b))) for b in rule.get("brands", []) if uuid.UUID(b) in brands]},
        "threads": threads, "gst_pct": float(get_setting(db, "gst_percent")),
        "suggest_post_to_all": r.kind == "direct" and r.status == "open" and not th and r.created_at < utcnow() - timedelta(hours=hrs),
        "deals": [{"deal_no": d.deal_no, "status": d.status, "qty_mt": f(d.qty_mt), "rate": f(d.rate), "buyer_decision": d.buyer_decision,
                   "stockist_decision": d.stockist_decision} for d in deals],
        "can": {"negotiate": p.perms.has("price.negotiate") and _req_status(r) == "open" and remaining > 0,
                "manage": p.perms.has("requirement.post") and _req_status(r) == "open"},
    }


def _latest_offer(db: Session, p: Principal, ctx: ClientCtx, qid: uuid.UUID) -> tuple[Quote, Requirement, list[Quote]]:
    q = db.get(Quote, qid)
    if not q or q.buyer_org_id != p.user.org_id:
        raise _nf(p, ctx, "quote", qid, q.buyer_org_id if q else None)
    r = db.get(Requirement, q.requirement_id)
    th = list(db.execute(select(Quote).where(Quote.requirement_id == r.id, Quote.stockist_org_id == q.stockist_org_id).order_by(Quote.created_at)).scalars())
    if th[-1].id != q.id:
        raise bad(409, "not_latest", "There's a newer offer in this negotiation. Reload to see it.")
    if q.side != "stockist" or q.action not in ("quote", "counter"):
        raise bad(409, "not_your_turn", "It's the stockist's turn. Wait for their reply.")
    if q.valid_until and q.valid_until < utcnow():
        raise bad(409, "quote_expired", "This offer has expired. Ask the stockist for a fresh quote.")
    if _req_status(r) != "open":
        raise bad(409, "enquiry_closed", "This enquiry item is closed.")
    return q, r, th


class CounterIn(BaseModel):
    quote_id: uuid.UUID
    rate: float = Field(gt=0, le=500000)
    qty_mt: float | None = Field(default=None, gt=0, le=100000)
    credit_days: int | None = Field(default=None, ge=0, le=180)
    pay_terms: str | None = None
    terms: str | None = Field(default=None, max_length=255)


@router.post("/items/{rid}/counter")
def counter(rid: uuid.UUID, body: CounterIn, p: Principal = Depends(buyer("price.negotiate")), ctx: ClientCtx = Depends(client_ctx),
            db: Session = Depends(get_db)):
    """A counter changes only the metal rate, quantity and credit days. Services stay as the stockist priced them."""
    q, r, th = _latest_offer(db, p, ctx, body.quote_id)
    if r.id != rid:
        raise bad(422, "wrong_item", "This offer belongs to another item.")
    remaining = float(r.qty_mt) - agreed_qty(db, r.id)
    qty = body.qty_mt or float(q.qty_mt)
    if qty > remaining:
        raise bad(422, "qty_over", f"You can ask for up to {remaining:g} MT (the rest is already agreed).")
    pt, days = check_terms(body.pay_terms, body.credit_days) if body.pay_terms else (q.pay_terms, body.credit_days if body.credit_days is not None else q.credit_days)
    c = Quote(requirement_id=r.id, stockist_org_id=q.stockist_org_id, buyer_org_id=r.buyer_org_id, side="buyer", action="counter", pay_terms=pt,
              rate=round(body.rate, 2), qty_mt=qty, warehouse_id=q.warehouse_id, brand_id=q.brand_id, stock_line_id=q.stock_line_id,
              credit_days=days, terms=(body.terms or "").strip() or None, created_by=p.user.id)
    db.add(c)
    db.flush()
    rec(db, p, ctx, "quote.counter", entity_type="requirement", entity_id=str(r.id),
        changes={"rate": [float(q.rate), body.rate], "qty_mt": [float(q.qty_mt), qty], "credit_days": days, "pay_terms": pt})
    item = (r.spec or {}).get("item")
    notify(db, [u.id for u in org_people_with(db, q.stockist_org_id, "price.negotiate")], "counter_offer",
           f"Counter-offer from {_name(p.user.org)} for {item}", f"₹{body.rate:,.0f}/MT + GST, {qty:g} MT. {_label(r)}.",
           f"/stockist/enquiries/{r.id}")
    db.commit()
    return {"ok": True}


class AcceptIn(BaseModel):
    quote_id: uuid.UUID
    keep_services: list[str] = []
    payment_mode: str = "self"


@router.post("/items/{rid}/accept")
def accept(rid: uuid.UUID, body: AcceptIn, p: Principal = Depends(buyer("price.negotiate")), ctx: ClientCtx = Depends(client_ctx),
           db: Session = Depends(get_db)):
    """Accept a stockist's offer: a deal is created at that rate with only the services the buyer kept.
    Stock is held from the brand offered. The owner's acceptance is the buyer-side approval."""
    q, r, th = _latest_offer(db, p, ctx, body.quote_id)
    if r.id != rid:
        raise bad(422, "wrong_item", "This offer belongs to another item.")
    remaining = float(r.qty_mt) - agreed_qty(db, r.id)
    if float(q.qty_mt) > remaining + 1e-9:
        raise bad(409, "qty_over", f"Only {remaining:g} MT of this item is still open; this offer is for {float(q.qty_mt):g} MT. Counter with a lower quantity.")
    first = next(x for x in th if x.side == "stockist")
    offered = first.services or {}
    kept = {}
    for k in body.keep_services:
        s = offered.get(k)
        if not s or s.get("mode") not in ("free", "per_mt"):
            raise bad(422, "service_not_offered", f"{k.title()} isn't offered in this quote.")
        kept[k] = s
    line_id = q.stock_line_id
    if not line_id and q.warehouse_id and q.brand_id:
        line_id = db.scalar(select(StockLine.id).where(StockLine.warehouse_id == q.warehouse_id, StockLine.item_id == r.item_id, StockLine.brand_id == q.brand_id))
    st = db.get(Organisation, q.stockist_org_id)
    mode = check_payment_mode(db, p.user.org, body.payment_mode)
    terms = (q.pay_terms or st.default_pay_terms or "advance") if mode == "self" else None
    days = (q.credit_days if q.pay_terms == "credit" else st.default_credit_days) if terms == "credit" else None
    hold_stock(db, line_id, float(q.qty_mt))
    now = utcnow()
    w = db.get(Warehouse, q.warehouse_id) if q.warehouse_id else None
    owner = p.perms.has("deal.approve")
    d = Deal(deal_no=next_no("DEAL"), requirement_id=r.id, stockist_org_id=q.stockist_org_id, buyer_org_id=r.buyer_org_id, item_id=r.item_id,
             qty_mt=q.qty_mt, rate=q.rate, value=round(float(q.qty_mt) * float(q.rate), 2), source="negotiation",
             snapshot={"item": (r.spec or {}).get("item"), "spec": r.spec, "qty_mt": float(q.qty_mt), "rate": float(q.rate),
                       "stockist": {"name": _name(st), "city": st.city}, "buyer": {"name": _name(p.user.org), "city": p.user.org.city},
                       "warehouse": w.name if w else None, "delivery": r.address or f"{r.city}, {r.state}", "enquiry": _label(r),
                       "services_offered": offered, "credit_days": q.credit_days},
             agreed_at=now, warehouse_id=q.warehouse_id, brand_id=q.brand_id, stock_line_id=line_id, held_mt=float(q.qty_mt) if line_id else 0,
             services=kept, buyer_decision="approved" if owner else "pending", payment_mode=mode, pay_terms=terms, credit_days=days)
    db.add(d)
    db.flush()
    db.add(Quote(requirement_id=r.id, stockist_org_id=q.stockist_org_id, buyer_org_id=r.buyer_org_id, side="buyer", action="accept",
                 rate=q.rate, qty_mt=q.qty_mt, warehouse_id=q.warehouse_id, brand_id=q.brand_id, stock_line_id=line_id, services=kept,
                 created_by=p.user.id))
    if owner:
        db.add(DealApproval(deal_id=d.id, side="buyer", decision="approved", by_user=p.user.id, role_snapshot="Buyer owner", at=now,
                            reason="Accepted by the Buyer owner"))
    if agreed_qty(db, r.id) >= float(r.qty_mt) - 1e-9:
        r.status = "converted"
    removed = [k for k in offered if k not in kept and offered[k].get("mode") in ("free", "per_mt")]
    rec(db, p, ctx, "quote.accept", entity_type="deal", entity_id=str(d.id),
        changes={"deal_no": d.deal_no, "rate": float(q.rate), "qty_mt": float(q.qty_mt), "services_kept": sorted(kept), "services_removed": removed,
                 "payment_mode": mode, "pay_terms": terms, "credit_days": days},
        meta={"enquiry": _label(r), "buyer_approved": owner})
    notify(db, [u.id for u in org_people_with(db, q.stockist_org_id, "deal.approve")], "deal_approval",
           f"Deal {d.deal_no} waiting for your approval", f"{_name(p.user.org)} accepted your offer for {(r.spec or {}).get('item')}.", "/stockist/deals")
    if not owner:
        notify(db, _owner_ids(db, p.user.org_id), "deal_approval", f"Deal {d.deal_no} waiting for your approval",
               f"{p.user.full_name} accepted {_name(st)}'s offer.", "/buyer/deals")
    db.commit()
    return {"deal_no": d.deal_no, "buyer_approved": owner, "breakup": breakup(db, d.rate, d.qty_mt, kept)}


class DeclineIn(BaseModel):
    quote_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=255)


@router.post("/items/{rid}/decline")
def decline(rid: uuid.UUID, body: DeclineIn, p: Principal = Depends(buyer("price.negotiate")), ctx: ClientCtx = Depends(client_ctx),
            db: Session = Depends(get_db)):
    q, r, _ = _latest_offer(db, p, ctx, body.quote_id)
    if r.id != rid:
        raise bad(422, "wrong_item", "This offer belongs to another item.")
    db.add(Quote(requirement_id=r.id, stockist_org_id=q.stockist_org_id, buyer_org_id=r.buyer_org_id, side="buyer", action="decline",
                 rate=q.rate, qty_mt=q.qty_mt, terms=(body.reason or "").strip() or None, created_by=p.user.id))
    rec(db, p, ctx, "quote.decline", entity_type="requirement", entity_id=str(r.id), reason=body.reason, meta={"stockist": str(q.stockist_org_id)})
    notify(db, [u.id for u in org_people_with(db, q.stockist_org_id, "price.negotiate")], "quote_declined",
           f"{_name(p.user.org)} declined your offer", f"{_label(r)}" + (f". {body.reason}" if body.reason else ""), "/stockist/enquiries?tab=closed")
    db.commit()
    return {"ok": True}


# ================================================================ manage items: extend, close, post to all

class ExtendIn(BaseModel):
    hours: int = Field(ge=1, le=14 * 24)


@router.post("/items/{rid}/extend")
def extend(rid: uuid.UUID, body: ExtendIn, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
           db: Session = Depends(get_db)):
    r = _req(db, p, ctx, rid)
    if r.status not in ("open",):
        raise bad(409, "not_open", "Only open items can be extended.")
    new = max(r.open_until, utcnow()) + timedelta(hours=body.hours)
    if r.required_by:
        ends = datetime(r.required_by.year, r.required_by.month, r.required_by.day, 23, 59, tzinfo=IST)
        if new > ends:
            raise bad(422, "open_after_required", "That would keep it open past the required-by date.")
    rec(db, p, ctx, "requirement.extend", entity_type="requirement", entity_id=str(r.id), changes={"open_until": [iso(r.open_until), iso(new)]})
    r.open_until = new
    db.commit()
    return {"open_until": iso(new)}


def _close_req(db: Session, p: Principal, ctx: ClientCtx, r: Requirement, reason: str | None) -> int:
    if db.scalar(select(func.count()).select_from(Deal).where(Deal.requirement_id == r.id, Deal.status == "awaiting_approval")):
        raise bad(409, "deal_pending", f"{_label(r)} has a deal waiting for approval. Approve or reject it first.")
    if r.status != "open":
        return 0
    r.status, r.closed_at, r.close_reason = "closed", utcnow(), reason
    told = {q.stockist_org_id for q in db.execute(select(Quote).where(Quote.requirement_id == r.id)).scalars()}
    for oid in told:
        notify(db, [u.id for u in org_people_with(db, oid, "price.negotiate")], "enquiry_closed", f"{_label(r)} was closed by the buyer",
               reason, "/stockist/enquiries?tab=closed")
    rec(db, p, ctx, "requirement.close", entity_type="requirement", entity_id=str(r.id), reason=reason)
    return 1


class CloseIn(BaseModel):
    reason: str | None = Field(default=None, max_length=255)


@router.post("/items/{rid}/close")
def close_item(rid: uuid.UUID, body: CloseIn, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
               db: Session = Depends(get_db)):
    r = _req(db, p, ctx, rid)
    _close_req(db, p, ctx, r, (body.reason or "").strip() or None)
    db.commit()
    return {"status": r.status}


@router.post("/enquiries/{eid}/close")
def close_enquiry(eid: uuid.UUID, body: CloseIn, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
                  db: Session = Depends(get_db)):
    """Close every open item and its open quotes. Agreed items and deals are untouched.
    Blocked while a deal from it waits for approval (v1.9)."""
    e = _enq(db, p, ctx, eid)
    if e.status != "submitted":
        raise bad(409, "not_submitted", "Only a submitted enquiry can be closed.")
    reason = (body.reason or "").strip() or None
    reqs = db.execute(select(Requirement).where(Requirement.enquiry_id == e.id)).scalars().all()
    for r in reqs:  # check all first: all or nothing
        if db.scalar(select(func.count()).select_from(Deal).where(Deal.requirement_id == r.id, Deal.status == "awaiting_approval")):
            raise bad(409, "deal_pending", f"{_label(r)} has a deal waiting for approval. Approve or reject it first.")
    closed = sum(_close_req(db, p, ctx, r, reason) for r in reqs)
    e.status, e.closed_at, e.close_reason = "closed", utcnow(), reason
    rec(db, p, ctx, "enquiry.close", entity_type="enquiry", entity_id=str(e.id), reason=reason, meta={"items_closed": closed})
    db.commit()
    return {"closed_items": closed}


@router.post("/items/{rid}/post-to-all")
def post_to_all(rid: uuid.UUID, p: Principal = Depends(buyer("requirement.post")), ctx: ClientCtx = Depends(client_ctx),
                db: Session = Depends(get_db)):
    """A direct request with no reply becomes a post to every stockist dealing in the item."""
    r = _req(db, p, ctx, rid)
    if r.kind != "direct" or r.status != "open":
        raise bad(409, "not_direct", "Only an open direct request can be posted to all.")
    reach = _reach(db, r.item_id, float(r.qty_mt))
    if not reach:
        raise bad(422, "no_stockist", "No verified stockist deals in this item.")
    old_target = r.target_org_id
    r.kind, r.target_org_id, r.notified_count = "post", None, len(reach)
    if r.enquiry_id:
        e = db.get(Enquiry, r.enquiry_id)
        e.kind, e.target_org_id = "post", None
    people = {u.id for o in reach if o.id != old_target for u in org_people_with(db, o.id, "price.negotiate")}
    notify(db, people, "enquiry", f"New enquiry: {(r.spec or {}).get('item')}, {float(r.qty_mt):g} MT", f"{_name(p.user.org)} · {r.city} · {_label(r)}",
           "/stockist/enquiries")
    rec(db, p, ctx, "requirement.post_to_all", entity_type="requirement", entity_id=str(r.id), meta={"stockists": len(reach)})
    db.commit()
    return {"stockists_notified": len(reach)}


HISTORY_TEXT = {
    "enquiry.draft_saved": "Draft saved", "enquiry.submit": "Sent to stockists", "enquiry.close": "Enquiry closed",
    "quote.counter": "You countered", "quote.decline": "You declined an offer", "requirement.close": "Item closed",
    "requirement.extend": "Kept open longer", "requirement.post_to_all": "Sent to every stockist",
}


@router.get("/enquiries/{eid}/history")
def enquiry_history(eid: uuid.UUID, p: Principal = Depends(buyer("negotiation.view", "requirement.post", any_of=True)),
                    ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Everything that happened to an enquiry, newest first: our actions (from the audit trail), stockists'
    quotes and the deals made from it (v1.9: "recorded in the enquiry history")."""
    e = _enq(db, p, ctx, eid)
    reqs = {r.id: r for r in db.execute(select(Requirement).where(Requirement.enquiry_id == e.id)).scalars()}
    label = {str(k): f"item {r.line_no}" for k, r in reqs.items()}
    ids = [str(k) for k in reqs]
    ev = db.execute(select(AuditEvent).where(
        ((AuditEvent.entity_type == "enquiry") & (AuditEvent.entity_id == str(e.id)))
        | ((AuditEvent.entity_type == "requirement") & (AuditEvent.entity_id.in_(ids or ["-"])))).order_by(AuditEvent.occurred_at)).scalars().all()
    people = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({x.actor_user_id for x in ev if x.actor_user_id}))).scalars()} if ev else {}
    out, saved = [], 0
    for x in ev:
        if x.action == "enquiry.draft_saved":
            saved += 1
            if saved > 1:
                continue  # one "draft started" line is enough
        text = HISTORY_TEXT.get(x.action, x.action)
        if x.action == "enquiry.draft_saved":
            text = "Draft started"
        detail = x.reason or None
        if x.action == "enquiry.submit":
            detail = f"{(x.meta or {}).get('stockists', 0)} stockist notifications"
        if x.action == "quote.counter" and x.changes:
            rate = (x.changes or {}).get("rate")
            detail = f"₹{float(rate[-1] if isinstance(rate, list) else rate):,.0f}/MT" if rate else None
        out.append({"at": iso(x.occurred_at), "who": people.get(x.actor_user_id), "text": text, "item": label.get(x.entity_id or ""), "detail": detail, "side": "buyer"})
    if reqs:
        orgs = {}
        for q in db.execute(select(Quote).where(Quote.requirement_id.in_(list(reqs)), Quote.side == "stockist")).scalars():
            o = orgs.get(q.stockist_org_id) or orgs.setdefault(q.stockist_org_id, db.get(Organisation, q.stockist_org_id))
            out.append({"at": iso(q.created_at), "who": _name(o), "text": {"quote": "Quoted", "counter": "Countered", "accept": "Accepted your counter",
                        "decline": "Declined"}.get(q.action, q.action), "item": label.get(str(q.requirement_id)),
                        "detail": f"₹{float(q.rate):,.0f}/MT · {float(q.qty_mt):g} MT" if q.rate else None, "side": "stockist"})
        for d in db.execute(select(Deal).where(Deal.requirement_id.in_(list(reqs)))).scalars():
            out.append({"at": iso(d.agreed_at), "who": None, "text": f"Deal {d.deal_no} agreed", "item": label.get(str(d.requirement_id)),
                        "detail": f"{float(d.qty_mt):g} MT at ₹{float(d.rate):,.0f}/MT", "side": "deal"})
            if d.decided_at:
                out.append({"at": iso(d.decided_at), "who": None, "text": f"Deal {d.deal_no} {d.status.replace('_', ' ')}",
                            "item": label.get(str(d.requirement_id)), "detail": None, "side": "deal"})
    out.sort(key=lambda r: r["at"] or "", reverse=True)
    return out


@router.get("/enquiries/{eid}")
def enquiry(eid: uuid.UUID, p: Principal = Depends(buyer("negotiation.view", "requirement.post", any_of=True)),
            ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    e = _enq(db, p, ctx, eid)
    reqs = db.execute(select(Requirement).where(Requirement.enquiry_id == e.id).order_by(Requirement.line_no)).scalars().all()
    th = _threads(db, p.user.org_id, [r.id for r in reqs])
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id == e.target_org_id)).scalars()} if e.target_org_id else {}
    return _enq_out(db, e, list(reqs), th, orgs)


_ = (and_, User, UserStatus, need_reason, hours_since, MasterRecord, permissions)

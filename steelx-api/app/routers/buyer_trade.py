"""Buyer side, part 2 (FINAL_MODULES_FEATURES §5.7–§5.11, §6): buy at shown price, deal approvals and
cancellation, orders and delivery (reduce while on credit hold, confirm receipt, accept, dispute), disputes,
and credit (NBFC consent, documents the NBFC asks for, limit and EMI schedule)."""
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import storage
from app.admin_common import alert_supers, bad, get_setting, need_reason, notify, rec
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx
from app.models import Organisation, OrgStatus, OrgType
from app.models_admin import (
    Cancellation, ConsentRecord, CreditProfile, Deal, DealApproval, Dispatch, Dispute, DisputeMessage, Document, DocumentVersion,
    EmiInstallment, MasterRecord, Order, Payment, StockLine, Warehouse, WarehouseService,
)
from app.routers.buyer import _name, _nf, _owner_ids, buyer
from app.security import utcnow
from app.stockist_common import (
    SERVICES, available, brand_name, breakup, buyer_visible, f, hours_since, iso, masters, next_no, org_people_with,
)
from app.trade_common import (
    CANCELLABLE, both_approved, check_payment_mode, latest_pending, paid_or_sent_ids, hold_stock, order_qty, payment_info, release, reopen_if_open, start_due_clock,
    terms_label,
)

router = APIRouter(prefix="/api/v1/buyer", tags=["buyer trade"])
CONSENT_TEXT_VERSION = "nbfc-1.0"


# ================================================================ buy at shown price (B5)

class BuyIn(BaseModel):
    stock_line_id: uuid.UUID
    qty_mt: float = Field(gt=0, le=100000)
    delivery_warehouse_id: uuid.UUID
    services: list[str] = []
    payment_mode: str = "self"


@router.post("/buy")
def buy_shown(body: BuyIn, p: Principal = Depends(buyer("deal.buy_shown")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Buy part or all of a stock line at its shown rate. Several buyers can each buy part; the quantity
    is held when the deal is created and released if it's rejected."""
    s = db.execute(select(StockLine).where(StockLine.id == body.stock_line_id).with_for_update()).scalar()
    st = db.get(Organisation, s.org_id) if s else None
    if not s or not st or st.status != OrgStatus.active or not s.show_price or not buyer_visible(db, s):
        raise bad(409, "not_for_sale", "This price isn't on offer any more. Refresh the list or ask the stockist.")
    w = db.get(Warehouse, s.warehouse_id)
    if w.status != "active":
        raise bad(409, "not_for_sale", "This warehouse isn't trading right now.")
    qty = round(body.qty_mt, 3)
    avail = available(s)
    if qty > avail + 1e-9:
        raise bad(409, "not_enough_stock", f"Only {avail:g} MT is available.")
    mo = float(st.min_order_qty or 0)
    if mo and qty < mo and abs(qty - avail) > 1e-9:
        raise bad(422, "below_minimum", f"{_name(st)}'s minimum order is {mo:g} MT (or the whole {avail:g} MT available).")
    addr = db.get(Warehouse, body.delivery_warehouse_id)
    if not addr or addr.org_id != p.user.org_id or addr.status != "active":
        raise bad(422, "bad_address", "Choose one of your delivery addresses.")
    rows = {x.service: x for x in db.execute(select(WarehouseService).where(WarehouseService.warehouse_id == w.id)).scalars()}
    services = {}
    for k in body.services:
        x = rows.get(k)
        if k not in SERVICES or not x or x.mode in ("not_offered",):
            raise bad(422, "service_not_offered", f"{k.title()} isn't offered at this warehouse.")
        if x.mode == "on_request":
            raise bad(422, "service_on_request", f"{k.title()} is priced on request here. Use Ask this stockist to get a price.")
        services[k] = {"mode": x.mode, "rate": f(x.rate)}
    mode = check_payment_mode(db, p.user.org, body.payment_mode)
    terms, days = (st.default_pay_terms or "advance", st.default_credit_days) if mode == "self" else (None, None)
    hold_stock(db, s.id, qty)
    now = utcnow()
    owner = p.perms.has("deal.approve")
    it = db.get(MasterRecord, s.item_id)
    d = Deal(deal_no=next_no("DEAL"), stockist_org_id=st.id, buyer_org_id=p.user.org_id, item_id=s.item_id, qty_mt=qty, rate=s.rate,
             value=round(qty * float(s.rate), 2), source="shown_price",
             snapshot={"item": it.name, "spec": it.data, "qty_mt": qty, "rate": float(s.rate), "rate_updated_at": iso(s.rate_updated_at),
                       "stockist": {"name": _name(st), "city": st.city}, "buyer": {"name": _name(p.user.org), "city": p.user.org.city},
                       "warehouse": w.name, "delivery": addr.address or f"{addr.city}, {addr.state}"},
             agreed_at=now, warehouse_id=w.id, brand_id=s.brand_id, stock_line_id=s.id, held_mt=qty, services=services,
             buyer_decision="approved" if owner else "pending", payment_mode=mode, pay_terms=terms,
             credit_days=days if terms == "credit" else None)
    db.add(d)
    db.flush()
    if owner:
        db.add(DealApproval(deal_id=d.id, side="buyer", decision="approved", by_user=p.user.id, role_snapshot="Buyer owner", at=now,
                            reason="Bought by the Buyer owner"))
    rec(db, p, ctx, "deal.buy_shown", entity_type="deal", entity_id=str(d.id),
        changes={"deal_no": d.deal_no, "item": it.name, "qty_mt": qty, "rate": float(s.rate), "services": sorted(services),
                 "payment_mode": mode, "pay_terms": terms, "credit_days": d.credit_days},
        meta={"stock_line": str(s.id), "buyer_approved": owner})
    notify(db, [u.id for u in org_people_with(db, st.id, "deal.approve")], "deal_approval", f"Deal {d.deal_no}: bought at your shown price",
           f"{_name(p.user.org)} bought {qty:g} MT of {it.name}. It needs your approval.", "/stockist/deals")
    if not owner:
        notify(db, _owner_ids(db, p.user.org_id), "deal_approval", f"Deal {d.deal_no} waiting for your approval",
               f"{p.user.full_name} bought {qty:g} MT of {it.name} from {_name(st)}.", "/buyer/deals")
    db.commit()
    return {"deal_no": d.deal_no, "buyer_approved": owner, "breakup": breakup(db, d.rate, qty, services)}


# ================================================================ deals (B6)

def _deal_view(db: Session, d: Deal, items, brands, orgs) -> dict:
    snap = d.snapshot or {}
    return {"id": str(d.id), "deal_no": d.deal_no, "source": d.source, "status": d.status, "stockist": _name(orgs.get(d.stockist_org_id)),
            "item": items[d.item_id].name if d.item_id in items else snap.get("item"), "brand": brand_name(brands.get(d.brand_id)),
            "warehouse": snap.get("warehouse"), "qty_mt": f(d.qty_mt), "rate": f(d.rate), "breakup": breakup(db, d.rate, d.qty_mt, d.services),
            "services_removed": [k for k in (snap.get("services_offered") or {}) if k not in (d.services or {})],
            "delivery": snap.get("delivery"), "enquiry": snap.get("enquiry"), "credit_days": snap.get("credit_days"),
            "payment_mode": d.payment_mode, "pay_terms": terms_label(d.pay_terms, d.credit_days) if d.payment_mode == "self" else "NBFC credit",
            "delivery_terms": "Stockist delivers" if (d.services or {}).get("transport") else "Ex-warehouse: you collect",
            "buyer_decision": d.buyer_decision, "stockist_decision": d.stockist_decision, "agreed_at": iso(d.agreed_at),
            "waiting_hours": hours_since(d.agreed_at), "escalated": bool(d.escalated_at), "decided_at": iso(d.decided_at)}


@router.get("/deals")
def deals(tab: str = "awaiting", p: Principal = Depends(buyer("negotiation.view", "deal.approve", any_of=True)), db: Session = Depends(get_db)):
    q = select(Deal).where(Deal.buyer_org_id == p.user.org_id)
    q = q.where(Deal.status == "awaiting_approval") if tab == "awaiting" else q.where(Deal.status != "awaiting_approval")
    rows = db.execute(q.order_by(Deal.agreed_at.desc()).limit(300)).scalars().all()
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({d.stockist_org_id for d in rows}))).scalars()} if rows else {}
    items, brands = masters(db, "item"), masters(db, "manufacturer")
    return [_deal_view(db, d, items, brands, orgs) for d in rows]


def _my_deal(db: Session, p: Principal, ctx: ClientCtx, did: uuid.UUID) -> Deal:
    d = db.get(Deal, did)
    if not d or d.buyer_org_id != p.user.org_id:
        raise _nf(p, ctx, "deal", did, d.buyer_org_id if d else None)
    if d.status != "awaiting_approval" or d.buyer_decision != "pending":
        raise bad(409, "already_decided", "This deal was already decided.")
    return d


@router.post("/deals/{did}/approve")
def approve_deal(did: uuid.UUID, p: Principal = Depends(buyer("deal.approve")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    d = _my_deal(db, p, ctx, did)
    now = utcnow()
    d.buyer_decision = "approved"
    db.add(DealApproval(deal_id=d.id, side="buyer", decision="approved", by_user=p.user.id, role_snapshot="Buyer owner", at=now))
    order = both_approved(db, d, now) if d.stockist_decision == "approved" else None
    if not order:
        notify(db, [u.id for u in org_people_with(db, d.stockist_org_id, "deal.approve")], "deal_approval",
               f"Deal {d.deal_no} approved by the buyer", "It needs your approval.", "/stockist/deals")
    rec(db, p, ctx, "deal.approve", entity_type="deal", entity_id=str(d.id), changes={"buyer_decision": ["pending", "approved"]},
        meta={"order": order.order_no if order else None})
    db.commit()
    return {"status": d.status, "order_no": order.order_no if order else None}


class ReasonIn(BaseModel):
    reason: str


@router.post("/deals/{did}/reject")
def reject_deal(did: uuid.UUID, body: ReasonIn, p: Principal = Depends(buyer("deal.approve")), ctx: ClientCtx = Depends(client_ctx),
                db: Session = Depends(get_db)):
    d = _my_deal(db, p, ctx, did)
    reason = need_reason(body.reason, "rejecting the deal")
    now = utcnow()
    d.buyer_decision, d.status, d.decided_at = "rejected", "rejected", now
    db.add(DealApproval(deal_id=d.id, side="buyer", decision="rejected", by_user=p.user.id, role_snapshot="Buyer owner", reason=reason, at=now))
    release(db, d)
    reopened = reopen_if_open(db, d)
    rec(db, p, ctx, "deal.reject", entity_type="deal", entity_id=str(d.id), reason=reason, meta={"reopened": reopened})
    notify(db, [u.id for u in org_people_with(db, d.stockist_org_id, "deal.approve")], "deal_rejected",
           f"Deal {d.deal_no} rejected by the buyer", f"Reason: {reason}.", "/stockist/deals?tab=decided")
    db.commit()
    return {"status": "rejected", "negotiation_reopened": reopened}


# ================================================================ orders & delivery (B7)

def _paid_or_sent(db: Session, oid) -> bool:
    return db.scalar(select(func.count()).select_from(paid_or_sent_ids().subquery()).where(text("order_id = :oid")).params(oid=oid)) > 0


def _my_order(db: Session, p: Principal, ctx: ClientCtx, oid: uuid.UUID) -> Order:
    o = db.get(Order, oid)
    if not o or o.buyer_org_id != p.user.org_id:
        raise _nf(p, ctx, "order", oid, o.buyer_org_id if o else None)
    return o


TABS = {"to_pay": ["awaiting_payment"], "with_nbfc": ["waiting_nbfc", "on_hold", "confirmed"], "on_the_way": ["paid", "to_dispatch", "dispatched"],
        "to_accept": ["delivered"],
        "done": ["accepted", "closed", "disputed", "cancelled"]}


def _order_view(db: Session, o: Order, d: Deal, orgs, items, brands, disp, pays, full=False) -> dict:
    sent = round(sum(float(x.qty_mt) for x in disp.get(o.id, [])), 3)
    qty = order_qty(o, d)
    out = {"id": str(o.id), "order_no": o.order_no, "deal_no": d.deal_no, "status": o.status, "stockist": _name(orgs.get(o.stockist_org_id)),
           "nbfc": _name(orgs.get(o.nbfc_org_id)), "item": items[d.item_id].name if d.item_id in items else (d.snapshot or {}).get("item"),
           "brand": brand_name(brands.get(d.brand_id)), "qty_mt": qty, "dispatched_mt": sent, "value": f(o.value), "hold_reason": o.hold_reason,
           "delivery": (d.snapshot or {}).get("delivery"), "stockist_delivers": bool((d.services or {}).get("transport")),
           "created_at": iso(o.created_at), "paid_at": iso(o.paid_at), "dispatched_at": iso(o.dispatched_at), "delivered_at": iso(o.delivered_at),
           "window_ends": iso(o.delivery_window_ends), "accepted_at": iso(o.accepted_at), "auto_accepted": o.auto_accepted,
           "payment_mode": o.payment_mode, "payment": payment_info(o, pays.get(o.id, []))}
    pi = out["payment"]
    out["can_pay"] = bool(pi) and pi["state"] in ("due", "overdue", "later") and o.status != "cancelled"
    if full:
        out["breakup"] = breakup(db, d.rate, qty, d.services)
        out["rate"] = f(d.rate)
        out["dispatches"] = [{"seq": x.seq, "qty_mt": f(x.qty_mt), "vehicle_no": x.vehicle_no, "lr_no": x.lr_no, "transporter": x.transporter,
                              "at": iso(x.at), "photos": [{"name": ph.get("name"), "idx": i} for i, ph in enumerate(x.photos or [])],
                              "weighbridge": (x.weighbridge or {}).get("name")} for x in disp.get(o.id, [])]
        c = db.execute(select(Cancellation).where(Cancellation.order_id == o.id).order_by(Cancellation.at.desc())).scalar()
        out["cancellation"] = {"status": c.status, "requested_side": c.requested_side, "reason": c.reason, "buyer_agreed": c.buyer_agreed,
                               "stockist_agreed": c.stockist_agreed} if c else None
        paid = _paid_or_sent(db, o.id)
        out["can_cancel"] = o.status in CANCELLABLE and not paid and not disp.get(o.id)
        out["can_reduce"] = o.status == "on_hold"
        x = db.execute(select(Dispute).where(Dispute.order_id == o.id)).scalars().all()
        out["disputes"] = [{"id": str(y.id), "dispute_no": y.dispute_no, "status": y.status, "decision": y.decision} for y in x]
        out["emis"] = [{"seq": e.seq, "due": e.due_date.isoformat(), "amount": f(e.amount), "status": e.status}
                       for e in db.execute(select(EmiInstallment).where(EmiInstallment.order_id == o.id).order_by(EmiInstallment.seq)).scalars()]
    return out


def _ctx(db: Session, rows):
    ids = [o.id for o, _ in rows]
    org_ids = {o.stockist_org_id for o, _ in rows} | {o.nbfc_org_id for o, _ in rows if o.nbfc_org_id}
    orgs = {x.id: x for x in db.execute(select(Organisation).where(Organisation.id.in_(org_ids))).scalars()} if org_ids else {}
    disp, pays = {}, {}
    for x in db.execute(select(Dispatch).where(Dispatch.order_id.in_(ids)).order_by(Dispatch.seq)).scalars() if ids else []:
        disp.setdefault(x.order_id, []).append(x)
    for x in db.execute(select(Payment).where(Payment.order_id.in_(ids)).order_by(Payment.attempt)).scalars() if ids else []:
        pays.setdefault(x.order_id, []).append(x)
    return orgs, masters(db, "item"), masters(db, "manufacturer"), disp, pays


@router.get("/orders")
def orders(tab: str = "all", p: Principal = Depends(buyer("order.view")), db: Session = Depends(get_db)):
    q = select(Order, Deal).join(Deal, Deal.id == Order.deal_id).where(Order.buyer_org_id == p.user.org_id)
    if tab in TABS:
        q = q.where(Order.status.in_(TABS[tab]))
    if tab == "to_pay":  # advance orders not paid yet, plus pay-later orders now due
        paid = paid_or_sent_ids()
        q = select(Order, Deal).join(Deal, Deal.id == Order.deal_id).where(
            Order.buyer_org_id == p.user.org_id, Order.payment_mode == "self", Order.status != "cancelled", Order.id.not_in(paid),
            (Order.status == "awaiting_payment") | (Order.pay_due_at.isnot(None)))
    rows = db.execute(q.order_by(Order.created_at.desc()).limit(300)).all()
    c = _ctx(db, rows)
    return [_order_view(db, o, d, *c) for o, d in rows]


@router.get("/orders/{oid}")
def order(oid: uuid.UUID, p: Principal = Depends(buyer("order.view")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    o = _my_order(db, p, ctx, oid)
    d = db.get(Deal, o.deal_id)
    return _order_view(db, o, d, *_ctx(db, [(o, d)]), full=True)


class ReduceIn(BaseModel):
    qty_mt: float = Field(gt=0, le=100000)


@router.post("/orders/{oid}/reduce")
def reduce_qty(oid: uuid.UUID, body: ReduceIn, p: Principal = Depends(buyer("deal.approve")), ctx: ClientCtx = Depends(client_ctx),
               db: Session = Depends(get_db)):
    """While the NBFC holds an order against the credit limit, the buyer owner can reduce the quantity.
    The freed stock goes back to the stockist and the order returns to the NBFC."""
    o = _my_order(db, p, ctx, oid)
    if o.status != "on_hold":
        raise bad(409, "not_on_hold", "Quantity can be reduced only while the NBFC holds the order.")
    d = db.get(Deal, o.deal_id)
    old = order_qty(o, d)
    new = round(body.qty_mt, 3)
    if new >= old:
        raise bad(422, "not_lower", f"Enter less than the current {old:g} MT.")
    release(db, d, old - new)
    old_value = float(o.value)
    o.qty_mt = new
    o.value = breakup(db, d.rate, new, d.services)["total"]
    o.status, o.hold_reason = "waiting_nbfc", None
    rec(db, p, ctx, "order.reduce", entity_type="order", entity_id=str(o.id), changes={"qty_mt": [old, new], "value": [old_value, float(o.value)]})
    if o.nbfc_org_id:
        notify(db, [u.id for u in org_people_with(db, o.nbfc_org_id, "credit.decide")], "order_waiting",
               f"Order {o.order_no} reduced to {new:g} MT", "It's back with you for a decision.", "/nbfc")
    notify(db, [u.id for u in org_people_with(db, o.stockist_org_id, "order.view")], "order_reduced",
           f"Order {o.order_no} reduced to {new:g} MT", f"{old - new:g} MT released back to your stock.", "/stockist/orders?tab=with_nbfc")
    db.commit()
    return {"qty_mt": new, "value": f(o.value)}


@router.post("/orders/{oid}/cancel")
def cancel(oid: uuid.UUID, body: ReasonIn, p: Principal = Depends(buyer("deal.approve")), ctx: ClientCtx = Depends(client_ctx),
           db: Session = Depends(get_db)):
    """Cancellation needs both owners and is possible only before any payment or dispatch."""
    o = _my_order(db, p, ctx, oid)
    if o.status not in CANCELLABLE or db.scalar(select(func.count()).select_from(Dispatch).where(Dispatch.order_id == o.id)):
        raise bad(409, "too_late", "Orders can be cancelled only before payment and before anything is dispatched.")
    if _paid_or_sent(db, o.id):
        raise bad(409, "payment_started", "A payment has been made or reported for this order, so it can't be cancelled.")
    reason = need_reason(body.reason, "cancelling")
    c = db.execute(select(Cancellation).where(Cancellation.order_id == o.id, Cancellation.status == "pending")).scalar()
    result = "requested"
    if c is None:
        c = Cancellation(order_id=o.id, requested_side="buyer", reason=reason[:120], buyer_agreed=True)
        db.add(c)
        notify(db, [u.id for u in org_people_with(db, o.stockist_org_id, "deal.approve")], "cancel_request",
               f"Buyer asks to cancel order {o.order_no}", f"Reason: {reason}.", "/stockist/orders?tab=with_nbfc")
    else:
        if c.buyer_agreed:
            raise bad(409, "already_requested", "You already asked to cancel. Waiting for the stockist owner.")
        c.buyer_agreed = True
    if c.buyer_agreed and c.stockist_agreed:
        c.status, o.status, result = "done", "cancelled", "cancelled"
        d = db.get(Deal, o.deal_id)
        release(db, d)
        notify(db, [u.id for u in org_people_with(db, o.stockist_org_id, "order.view")], "order_cancelled", f"Order {o.order_no} cancelled",
               "Both owners agreed.", "/stockist/orders?tab=done")
    rec(db, p, ctx, f"order.cancel_{result}", entity_type="order", entity_id=str(o.id), reason=reason)
    db.commit()
    return {"result": result}


@router.post("/orders/{oid}/paid")
def mark_paid(oid: uuid.UUID, reference: str = Form(..., min_length=4, max_length=80), paid_on: str = Form(...),
              proof: UploadFile | None = File(None), p: Principal = Depends(buyer("deal.approve")), ctx: ClientCtx = Depends(client_ctx),
              db: Session = Depends(get_db)):
    """Pay-myself orders: the Buyer owner reports paying the stockist (UTR / cheque no.). The stockist confirms it arrived."""
    from datetime import date

    o = _my_order(db, p, ctx, oid)
    if o.payment_mode != "self":
        raise bad(409, "nbfc_order", "The NBFC pays for this order.")
    if o.status == "cancelled":
        raise bad(409, "cancelled", "This order was cancelled.")
    pays = list(db.execute(select(Payment).where(Payment.order_id == o.id).order_by(Payment.attempt)).scalars())
    if any(x.status == "success" for x in pays):
        raise bad(409, "already_paid", "The stockist has already confirmed this payment.")
    if latest_pending(pays):
        raise bad(409, "already_reported", "You already reported this payment. Waiting for the stockist to confirm it.")
    try:
        day = date.fromisoformat(paid_on)
    except ValueError:
        raise bad(422, "bad_date", "Enter the date you paid.")
    if day > utcnow().date() or day < (o.created_at.date() - timedelta(days=30)):
        raise bad(422, "bad_date", "The payment date can't be in the future or long before the order.")
    ref = " ".join(reference.split()).upper()
    stored = None
    if proof is not None and proof.filename:
        data = proof.file.read()
        try:
            key, mime, sha = storage.put(data)
        except ValueError as e:
            raise bad(422, "bad_file", f"{proof.filename}: {e}")
        stored = {"key": key, "mime": mime, "sha256": sha, "name": (proof.filename or "receipt")[:120], "bytes": len(data)}
    x = Payment(order_id=o.id, attempt=len(pays) + 1, amount=o.value, status="pending", reference=ref, source="buyer",
                reported_by=p.user.id, proof=stored, paid_on=day, due_at=o.pay_due_at)
    db.add(x)
    o.buyer_paid_at = utcnow()
    rec(db, p, ctx, "order.payment_reported", entity_type="order", entity_id=str(o.id),
        changes={"reference": ref, "amount": float(o.value), "paid_on": paid_on}, meta={"proof": stored["sha256"] if stored else None})
    notify(db, [u.id for u in org_people_with(db, o.stockist_org_id, "dispatch.manage")], "payment_reported",
           f"Order {o.order_no}: buyer says ₹{float(o.value):,.0f} paid", f"Reference {ref}, paid on {day.strftime('%d %b')}. Check your bank and confirm.",
           "/stockist/orders?tab=to_confirm")
    db.commit()
    return {"status": "reported", "reference": ref}


@router.get("/orders/{oid}/payment-proof")
def payment_proof(oid: uuid.UUID, attempt: int, p: Principal = Depends(buyer("order.view")), ctx: ClientCtx = Depends(client_ctx),
                  db: Session = Depends(get_db)):
    o = _my_order(db, p, ctx, oid)
    x = db.execute(select(Payment).where(Payment.order_id == o.id, Payment.attempt == attempt)).scalar()
    if not x or not x.proof:
        raise bad(404, "not_found", "We couldn't find that receipt.")
    rec(db, p, ctx, "file.download", entity_type="payment", entity_id=str(x.id), meta={"sha256": x.proof["sha256"]})
    db.commit()
    return Response(storage.get(x.proof["key"]), media_type=x.proof["mime"],
                    headers={"Content-Disposition": f'inline; filename="{x.proof["name"]}"', "Cache-Control": "no-store"})


@router.post("/orders/{oid}/received")
def received(oid: uuid.UUID, p: Principal = Depends(buyer("delivery.respond")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Goods reached us. The acceptance window starts; when it ends without a dispute, delivery is accepted."""
    o = _my_order(db, p, ctx, oid)
    if o.status != "dispatched":
        raise bad(409, "not_dispatched", "You can confirm receipt once the whole order has been dispatched.")
    now = utcnow()
    o.status, o.delivered_at = "delivered", now
    o.delivery_window_ends = now + timedelta(hours=int(get_setting(db, "delivery_window_hours")))
    start_due_clock(o, now)
    rec(db, p, ctx, "order.received", entity_type="order", entity_id=str(o.id), meta={"window_ends": iso(o.delivery_window_ends)})
    db.commit()
    return {"status": o.status, "window_ends": iso(o.delivery_window_ends)}


@router.post("/orders/{oid}/accept")
def accept_delivery(oid: uuid.UUID, p: Principal = Depends(buyer("delivery.respond")), ctx: ClientCtx = Depends(client_ctx),
                    db: Session = Depends(get_db)):
    o = _my_order(db, p, ctx, oid)
    if o.status not in ("dispatched", "delivered"):
        raise bad(409, "not_deliverable", "Only a dispatched or delivered order can be accepted.")
    now = utcnow()
    if not o.delivered_at:
        o.delivered_at = now
    o.status, o.accepted_at = "accepted", now
    start_due_clock(o, now)
    rec(db, p, ctx, "order.accept", entity_type="order", entity_id=str(o.id))
    notify(db, [u.id for u in org_people_with(db, o.stockist_org_id, "order.view")], "delivery_accepted",
           f"Order {o.order_no}: delivery accepted", None, "/stockist/orders?tab=done")
    if o.nbfc_org_id:
        notify(db, [u.id for u in org_people_with(db, o.nbfc_org_id, "credit.decide")], "delivery_accepted",
               f"Order {o.order_no}: delivery accepted", "The EMI schedule can start.", "/nbfc")
    db.commit()
    return {"status": "accepted"}


@router.get("/orders/{oid}/dispatches/{seq}/file")
def dispatch_file(oid: uuid.UUID, seq: int, which: str = "photo", idx: int = 0, p: Principal = Depends(buyer("order.view")),
                  ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    o = _my_order(db, p, ctx, oid)
    x = db.execute(select(Dispatch).where(Dispatch.order_id == o.id, Dispatch.seq == seq)).scalar()
    meta = (x.weighbridge if which == "weighbridge" else ((x.photos or [])[idx] if 0 <= idx < len(x.photos or []) else None)) if x else None
    if not meta:
        raise bad(404, "not_found", "We couldn't find that file.")
    rec(db, p, ctx, "file.download", entity_type="dispatch", entity_id=str(x.id), meta={"which": which, "sha256": meta["sha256"]})
    db.commit()
    return Response(storage.get(meta["key"]), media_type=meta["mime"],
                    headers={"Content-Disposition": f'inline; filename="{meta["name"]}"', "Cache-Control": "no-store"})


# ================================================================ disputes (B8)

def _store(files: list[UploadFile], max_files: int = 10) -> list[dict]:
    if len(files) > max_files:
        raise bad(422, "too_many_files", f"Attach up to {max_files} files.")
    out = []
    for up in files:
        data = up.file.read()
        try:
            key, mime, sha = storage.put(data)
        except ValueError as e:
            raise bad(422, "bad_file", f"{up.filename}: {e}")
        out.append({"name": (up.filename or "file")[:120], "kind": "photo" if mime.startswith("image") else "document", "key": key, "sha256": sha})
    return out


KINDS = {"partial": "Short quantity", "damaged": "Damaged", "wrong_item": "Wrong item", "other": "Other"}


@router.post("/orders/{oid}/dispute")
def raise_dispute(oid: uuid.UUID, kind: str = Form(...), description: str = Form(..., min_length=10, max_length=4000),
                  files: list[UploadFile] = File(default=[]), p: Principal = Depends(buyer("delivery.respond")),
                  ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Only the Buyer owner raises a dispute: within the acceptance window (or before confirming receipt)."""
    o = _my_order(db, p, ctx, oid)
    if kind not in KINDS:
        raise bad(422, "bad_kind", "Choose short quantity, damaged, wrong item or other.")
    if o.status not in ("dispatched", "delivered"):
        raise bad(409, "not_disputable", "You can dispute a delivery only before it's accepted.")
    if o.status == "delivered" and o.delivery_window_ends and o.delivery_window_ends < utcnow():
        raise bad(409, "window_over", "The acceptance window has ended, so the delivery counts as accepted.")
    stored = _store(files)
    x = Dispute(dispute_no=next_no("DSP"), order_id=o.id, kind=kind, status="open", raised_by=p.user.id, description=description.strip())
    db.add(x)
    db.flush()
    db.add(DisputeMessage(dispute_id=x.id, side="buyer", body=description.strip(), by_user=p.user.id, evidence=stored))
    o.status = "disputed"
    rec(db, p, ctx, "dispute.raise", entity_type="dispute", entity_id=str(x.id), changes={"kind": kind, "order": o.order_no}, meta={"files": len(stored)})
    notify(db, [u.id for u in org_people_with(db, o.stockist_org_id, "dispute.respond")], "dispute_raised",
           f"Dispute {x.dispute_no} on order {o.order_no}", f"{KINDS[kind]}. Reply with your delivery evidence.", "/stockist/disputes")
    alert_supers(db, f"New dispute {x.dispute_no}", f"{_name(p.user.org)} · {KINDS[kind]} · order {o.order_no}", "/admin/disputes", kind="dispute")
    db.commit()
    return {"dispute_no": x.dispute_no}


def _my_dispute(db: Session, p: Principal, ctx: ClientCtx, did: uuid.UUID):
    x = db.get(Dispute, did)
    o = db.get(Order, x.order_id) if x else None
    if not x or o.buyer_org_id != p.user.org_id:
        raise _nf(p, ctx, "dispute", did, o.buyer_org_id if o else None)
    return x, o


def _visible(m: DisputeMessage) -> bool:
    return not (m.side == "admin" and m.body.startswith("[To stockist]"))


@router.get("/disputes")
def disputes(p: Principal = Depends(buyer("order.view")), db: Session = Depends(get_db)):
    rows = db.execute(select(Dispute, Order).join(Order, Order.id == Dispute.order_id).where(Order.buyer_org_id == p.user.org_id)
                      .order_by(Dispute.raised_at.desc())).all()
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_({o.stockist_org_id for _, o in rows}))).scalars()} if rows else {}
    last = {}
    for m in db.execute(select(DisputeMessage).where(DisputeMessage.dispute_id.in_([x.id for x, _ in rows])).order_by(DisputeMessage.at)).scalars() if rows else []:
        if _visible(m):
            last[m.dispute_id] = m.side
    return [{"id": str(x.id), "dispute_no": x.dispute_no, "order_no": o.order_no, "order_id": str(o.id), "stockist": _name(orgs.get(o.stockist_org_id)),
             "kind": x.kind, "status": x.status, "raised_at": iso(x.raised_at), "decision": x.decision,
             "needs_reply": x.status == "info_requested" and last.get(x.id) == "admin"} for x, o in rows]


@router.get("/disputes/{did}")
def dispute(did: uuid.UUID, p: Principal = Depends(buyer("order.view")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    x, o = _my_dispute(db, p, ctx, did)
    msgs = [m for m in db.execute(select(DisputeMessage).where(DisputeMessage.dispute_id == x.id).order_by(DisputeMessage.at)).scalars() if _visible(m)]
    from app.models import User

    people = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({m.by_user for m in msgs if m.by_user}))).scalars()}
    st = db.get(Organisation, o.stockist_org_id)
    return {"id": str(x.id), "dispute_no": x.dispute_no, "kind": x.kind, "status": x.status, "description": x.description,
            "raised_at": iso(x.raised_at), "decision": x.decision, "decision_reason": x.decision_reason, "decided_at": iso(x.decided_at),
            "order": {"id": str(o.id), "order_no": o.order_no, "stockist": _name(st)},
            "messages": [{"side": m.side, "body": m.body.replace("[To buyer] ", ""), "by": "Steel Exchange" if m.side == "admin" else people.get(m.by_user),
                          "evidence": [{"name": e.get("name"), "kind": e.get("kind")} for e in (m.evidence or [])], "at": iso(m.at)} for m in msgs],
            "can_reply": p.perms.has("dispute.respond") and x.status in ("open", "info_requested")}


@router.post("/disputes/{did}/reply")
def reply(did: uuid.UUID, body: str = Form(..., min_length=5, max_length=4000), files: list[UploadFile] = File(default=[]),
          p: Principal = Depends(buyer("dispute.respond")), ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    x, o = _my_dispute(db, p, ctx, did)
    if x.status not in ("open", "info_requested"):
        raise bad(409, "dispute_decided", "This dispute has been decided. Steel Exchange's decision is final.")
    stored = _store(files)
    db.add(DisputeMessage(dispute_id=x.id, side="buyer", body=body.strip(), by_user=p.user.id, evidence=stored))
    rec(db, p, ctx, "dispute.reply", entity_type="dispute", entity_id=str(x.id), meta={"files": len(stored)})
    alert_supers(db, f"Buyer replied on {x.dispute_no}", f"Order {o.order_no}.", "/admin/disputes", kind="dispute")
    db.commit()
    return {"ok": True}


# ================================================================ credit & EMIs (B9)

def _consent(db: Session, org_id) -> ConsentRecord | None:
    return db.execute(select(ConsentRecord).where(ConsentRecord.org_id == org_id, ConsentRecord.purpose == "nbfc_lead_sharing",
                                                  ConsentRecord.withdrawn_at.is_(None)).order_by(ConsentRecord.given_at.desc())).scalar()


@router.get("/credit")
def credit(p: Principal = Depends(buyer("order.view")), db: Session = Depends(get_db)):
    """Owner: everything. Purchase manager: limit and available credit only."""
    org = p.user.org
    full = p.perms.has("credit.manage")
    cp = db.execute(select(CreditProfile).where(CreditProfile.buyer_org_id == org.id).order_by(CreditProfile.updated_at.desc())).scalar()
    nbfc = db.get(Organisation, cp.nbfc_org_id) if cp else (db.get(Organisation, org.linked_nbfc_id) if org.linked_nbfc_id else None)
    out = {"nbfc": _name(nbfc), "status": cp.status if cp else "none",
           "limit": f(cp.limit_amount) if cp else None, "used": f(cp.used_amount) if cp else None,
           "available": f(max(0.0, float(cp.limit_amount) - float(cp.used_amount))) if cp else None, "emi_status": cp.emi_status if cp else None,
           "full": full}
    if not full:
        return out
    c = _consent(db, org.id)
    types = {m.code: m.name for m in masters(db, "document_type").values()}
    docs = db.execute(select(Document).where(Document.org_id == org.id, Document.requested_by_nbfc.isnot(None)).order_by(Document.created_at.desc())).scalars().all()
    emis = db.execute(select(EmiInstallment, Order.order_no).join(Order, Order.id == EmiInstallment.order_id)
                      .where(EmiInstallment.buyer_org_id == org.id).order_by(EmiInstallment.due_date)).all()
    out.update({
        "consent": {"given": bool(c), "at": iso(c.given_at) if c else None, "text_version": CONSENT_TEXT_VERSION},
        "documents": [{"id": str(d.id), "type": types.get(d.doc_type, d.doc_type), "status": d.status, "reason": d.reason, "note": d.note,
                       "requested_at": iso(d.created_at), "version": d.current_version} for d in docs],
        "emis": [{"order_no": no, "seq": e.seq, "due": e.due_date.isoformat(), "amount": f(e.amount), "principal": f(e.principal),
                  "interest": f(e.interest), "status": e.status, "paid_at": iso(e.paid_at)} for e, no in emis],
    })
    return out


class ConsentIn(BaseModel):
    give: bool


@router.post("/credit/consent")
def consent(body: ConsentIn, p: Principal = Depends(buyer("credit.manage", trading=False)), ctx: ClientCtx = Depends(client_ctx),
            db: Session = Depends(get_db)):
    """DPDP: buyer's consent before its details go to NBFCs as a lead (N4). Withdrawing stops new leads."""
    c = _consent(db, p.user.org_id)
    if body.give and not c:
        db.add(ConsentRecord(user_id=p.user.id, org_id=p.user.org_id, purpose="nbfc_lead_sharing", text_version=CONSENT_TEXT_VERSION, channel="web"))
        rec(db, p, ctx, "consent.give", entity_type="organisation", entity_id=str(p.user.org_id), meta={"purpose": "nbfc_lead_sharing"})
    elif not body.give and c:
        for x in db.execute(select(ConsentRecord).where(ConsentRecord.org_id == p.user.org_id, ConsentRecord.purpose == "nbfc_lead_sharing",
                                                        ConsentRecord.withdrawn_at.is_(None))).scalars():
            x.withdrawn_at = utcnow()
        rec(db, p, ctx, "consent.withdraw", entity_type="organisation", entity_id=str(p.user.org_id), meta={"purpose": "nbfc_lead_sharing"})
    db.commit()
    return {"given": body.give}


@router.post("/credit/documents/{doc_id}")
def upload_document(doc_id: uuid.UUID, file: UploadFile = File(...), p: Principal = Depends(buyer("credit.manage", trading=False)),
                    ctx: ClientCtx = Depends(client_ctx), db: Session = Depends(get_db)):
    """Upload (or re-upload) a document the NBFC asked for. Old versions are kept."""
    from app.routers.admin_config import store_document

    d = db.get(Document, doc_id)
    if not d or d.org_id != p.user.org_id or not d.requested_by_nbfc:
        raise _nf(p, ctx, "document", doc_id, d.org_id if d else None)
    if d.status == "approved":
        raise bad(409, "already_approved", "This document is already approved.")
    data = file.file.read()
    d2 = store_document(db, p.user.org_id, d.doc_type, data, file.filename or "document", p.user.id)
    rec(db, p, ctx, "document.upload", entity_type="document", entity_id=str(d2.id), meta={"version": d2.current_version, "for_nbfc": True})
    notify(db, [u.id for u in org_people_with(db, d.requested_by_nbfc, "document.verify")], "nbfc_document",
           f"{_name(p.user.org)} uploaded a document you asked for", None, "/nbfc")
    db.commit()
    return {"status": d2.status, "version": d2.current_version}


_ = (DocumentVersion, OrgType, Query, available)

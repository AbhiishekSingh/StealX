"""Trade steps shared by the stockist and buyer sides, so both apply exactly the same rules."""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.admin_common import notify_org, order_link
from app.models import Organisation
from app.models_admin import Deal, Order, Requirement, StockLine
from app.security import utcnow
from app.stockist_common import available, breakup, next_no


def order_qty(o: Order, d: Deal) -> float:
    return float(o.qty_mt if o.qty_mt is not None else d.qty_mt)


def hold_stock(db: Session, line_id, qty: float) -> StockLine | None:
    """Hold quantity on a stock line for a deal (row-locked). Refuses if not enough is available."""
    from app.admin_common import bad

    if not line_id:
        return None
    s = db.execute(select(StockLine).where(StockLine.id == line_id).with_for_update()).scalar()
    if s is None or s.status not in ("live", "hidden_cutoff") or available(s) < qty:
        raise bad(409, "not_enough_stock", f"The stockist no longer has {qty:g} MT available"
                  + (f" (only {available(s):g} MT left)." if s and available(s) > 0 else "."))
    s.held_mt = float(s.held_mt or 0) + qty
    if available(s) <= 0:
        s.status = "sold_out"
    s.version += 1
    return s


def release(db: Session, d: Deal, qty: float | None = None) -> None:
    """Give held stock back (all of it, or `qty` when an order is reduced)."""
    if not d.stock_line_id or not float(d.held_mt or 0):
        return
    q = float(d.held_mt) if qty is None else min(qty, float(d.held_mt))
    s = db.get(StockLine, d.stock_line_id)
    s.held_mt = max(0, float(s.held_mt) - q)
    if s.status == "sold_out" and available(s) > 0:
        s.status = "live"
    s.version += 1
    d.held_mt = float(d.held_mt) - q


PAY_TERMS = ("advance", "on_delivery", "credit")


def latest_pending_ids():
    """Orders whose latest payment row is 'pending' (reported, not yet confirmed or rejected). Payments are append-only:
    a confirmation or rejection is a newer row for the same order."""
    from sqlalchemy import exists
    from sqlalchemy.orm import aliased

    from app.models_admin import Payment

    later = aliased(Payment)
    return select(Payment.order_id).where(Payment.status == "pending", ~exists().where(later.order_id == Payment.order_id,
                                                                                        later.attempt > Payment.attempt))


def received_ids():
    from app.models_admin import Payment

    return select(Payment.order_id).where(Payment.status == "success")


def paid_or_sent_ids():
    return received_ids().union(latest_pending_ids())


def latest_pending(pays: list):
    return pays[-1] if pays and pays[-1].status == "pending" else None
CANCELLABLE = ("waiting_nbfc", "on_hold", "confirmed", "awaiting_payment", "to_dispatch")


def terms_label(terms: str | None, days: int | None = None) -> str | None:
    if terms == "advance":
        return "Full payment before dispatch"
    if terms == "on_delivery":
        return "Pay on delivery"
    if terms == "credit":
        return f"Credit: pay within {days or 0} days of dispatch"
    return None


def check_terms(terms: str | None, days: int | None) -> tuple[str, int | None]:
    """Validate payment terms set by a stockist. Credit needs 1–180 days; other terms carry no days."""
    from app.admin_common import bad

    if terms not in PAY_TERMS:
        raise bad(422, "bad_pay_terms", "Choose the payment terms: full payment before dispatch, pay on delivery, or credit days.")
    if terms == "credit":
        if not days or not 1 <= int(days) <= 180:
            raise bad(422, "bad_credit_days", "Enter credit days between 1 and 180.")
        return terms, int(days)
    return terms, None


def check_payment_mode(db: Session, buyer_org: Organisation, mode: str) -> str:
    from app.admin_common import bad

    if mode not in ("self", "nbfc"):
        raise bad(422, "bad_payment_mode", "Choose how you will pay: pay the stockist yourself, or NBFC credit.")
    if mode == "nbfc" and not buyer_org.linked_nbfc_id:
        raise bad(409, "no_nbfc", "Your company doesn't have NBFC credit yet. Choose Pay myself.")
    return mode


def both_approved(db: Session, d: Deal, now) -> Order:
    """Both owners approved: the deal is final. NBFC orders go to the buyer's NBFC; pay-myself orders either wait
    for the buyer's advance payment or are ready to dispatch (pay on delivery / credit)."""
    from datetime import timedelta

    from app.admin_common import get_setting

    d.status, d.decided_at = "approved", now
    buyer = db.get(Organisation, d.buyer_org_id)
    bk = breakup(db, d.rate, d.qty_mt, d.services)
    o = Order(order_no=next_no("ORD"), deal_id=d.id, stockist_org_id=d.stockist_org_id, buyer_org_id=d.buyer_org_id,
              value=bk["total"], qty_mt=d.qty_mt, created_at=now, payment_mode=d.payment_mode or "nbfc")
    if o.payment_mode == "self":
        o.pay_terms, o.credit_days, o.confirmed_at = d.pay_terms or "advance", d.credit_days, now
        if o.pay_terms == "advance":
            o.status = "awaiting_payment"
            o.pay_due_at = now + timedelta(days=int(get_setting(db, "self_pay_advance_days")))
        else:
            o.status = "to_dispatch"
    else:
        o.nbfc_org_id, o.status = buyer.linked_nbfc_id, "waiting_nbfc"
    db.add(o)
    db.flush()
    terms = terms_label(o.pay_terms, o.credit_days)
    if o.payment_mode == "self" and o.status == "awaiting_payment":
        notify_org(db, d.buyer_org_id, "pay_now", f"Order {o.order_no}: pay ₹{float(o.value):,.0f} to the stockist",
                   f"Deal {d.deal_no} approved by both owners. {terms}. Then mark it paid.", channels=("in_app",), link=order_link(o.id),
                   perm="order.view")
        notify_org(db, d.stockist_org_id, "deal_approved", f"Deal {d.deal_no} approved by both owners",
                   f"Order {o.order_no} waits for the buyer's payment.", channels=("in_app",), link=order_link(o.id), perm="order.view")
    elif o.payment_mode == "self":
        notify_org(db, d.buyer_org_id, "deal_approved", f"Deal {d.deal_no} approved by both owners",
                   f"Order {o.order_no}: {terms}.", channels=("in_app",), link=order_link(o.id), perm="order.view")
        notify_org(db, d.stockist_org_id, "deal_approved", f"Order {o.order_no} ready to dispatch",
                   f"Deal {d.deal_no} approved by both owners. {terms}.", channels=("in_app",), link=order_link(o.id), perm="order.view")
    else:
        for org in (d.buyer_org_id, d.stockist_org_id):
            notify_org(db, org, "deal_approved", f"Deal {d.deal_no} approved by both owners", f"Order {o.order_no} goes to the NBFC.",
                       channels=("in_app",), link=order_link(o.id), perm="order.view")
        if buyer.linked_nbfc_id:
            notify_org(db, buyer.linked_nbfc_id, "order_waiting", f"Order {o.order_no} waiting for your decision", None, channels=("in_app",))
    return o


def can_dispatch_status(o: Order) -> bool:
    """Goods may leave when the payment is confirmed (NBFC / advance) or the terms allow paying later."""
    return (o.status == "paid" and bool(o.payment_confirmed_at)) or o.status == "to_dispatch"


def start_due_clock(o: Order, now) -> None:
    """Set when a pay-later order must be paid: on delivery when received, credit N days after full dispatch."""
    from datetime import timedelta

    if o.payment_mode != "self" or o.paid_at or o.pay_due_at:
        return
    if o.pay_terms == "on_delivery" and o.delivered_at:
        o.pay_due_at = o.delivered_at
    elif o.pay_terms == "credit" and o.dispatched_at:
        o.pay_due_at = o.dispatched_at + timedelta(days=int(o.credit_days or 0))


def payment_info(o: Order, pays: list, now=None) -> dict | None:
    """What the screens show about a pay-myself order's payment."""
    if o.payment_mode != "self":
        return None
    now = now or utcnow()
    ok = next((x for x in pays if x.status == "success"), None)
    pending = latest_pending(pays)
    last_failed = pays[-1] if pays and pays[-1].status == "failed" else None
    if ok:
        state = "received"
    elif pending:
        state = "sent"
    elif o.status == "cancelled":
        state = "cancelled"
    elif o.pay_due_at and o.pay_due_at < now:
        state = "overdue"
    elif o.pay_terms == "advance" or o.pay_due_at:
        state = "due"
    else:
        state = "later"
    def _p(x):
        return {"amount": float(x.amount), "reference": x.reference, "paid_on": x.paid_on.isoformat() if x.paid_on else None,
                "source": x.source, "at": x.at.isoformat(), "has_proof": bool(x.proof), "attempt": x.attempt, "error": x.error}
    return {"terms": o.pay_terms, "credit_days": o.credit_days, "label": terms_label(o.pay_terms, o.credit_days), "state": state,
            "due_at": o.pay_due_at.isoformat() if o.pay_due_at else None, "amount": float(o.value),
            "received": _p(ok) if ok else None, "sent": _p(pending) if pending else None,
            "rejected": _p(last_failed) if last_failed and not ok else None}


def agreed_qty(db: Session, req_id) -> float:
    """Quantity already agreed for a requirement (deals that are not rejected or cancelled)."""
    return float(db.scalar(select(func.coalesce(func.sum(Deal.qty_mt), 0)).where(
        Deal.requirement_id == req_id, Deal.status.in_(["awaiting_approval", "approved"]))) or 0)


def reopen_if_open(db: Session, d: Deal) -> bool:
    """A rejected or cancelled deal frees its quantity: the requirement opens again if its period hasn't ended."""
    if not d.requirement_id:
        return False
    r = db.get(Requirement, d.requirement_id)
    if r and r.status == "converted" and r.open_until > utcnow():
        r.status = "open"
        return True
    return False

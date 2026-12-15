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


def both_approved(db: Session, d: Deal, now) -> Order:
    """Both owners approved: the deal is final and the order goes to the buyer's NBFC."""
    d.status, d.decided_at = "approved", now
    buyer = db.get(Organisation, d.buyer_org_id)
    bk = breakup(db, d.rate, d.qty_mt, d.services)
    o = Order(order_no=next_no("ORD"), deal_id=d.id, stockist_org_id=d.stockist_org_id, buyer_org_id=d.buyer_org_id,
              nbfc_org_id=buyer.linked_nbfc_id, value=bk["total"], qty_mt=d.qty_mt, status="waiting_nbfc", created_at=now)
    db.add(o)
    db.flush()
    for org in (d.buyer_org_id, d.stockist_org_id):
        notify_org(db, org, "deal_approved", f"Deal {d.deal_no} approved by both owners", f"Order {o.order_no} goes to the NBFC.",
                   channels=("in_app",), link=order_link(o.id), perm="order.view")
    if buyer.linked_nbfc_id:
        notify_org(db, buyer.linked_nbfc_id, "order_waiting", f"Order {o.order_no} waiting for your decision", None, channels=("in_app",))
    return o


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

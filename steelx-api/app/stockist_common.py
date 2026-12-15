"""Shared helpers for the stockist side (Stockist owner + Stockist admin).

Rules carried here so every endpoint applies them the same way:
- Only stockist companies use these endpoints; every query is limited to the caller's company.
- Warehouse scope: a person who holds `warehouse.manage` works on every warehouse of the company;
  anyone else only on the warehouses the owner assigned to them.
- A record of another company answers 404 (nothing leaks) and the attempt is audited.
- Changes by someone without `product.approve` wait for the owner when the platform setting
  "Stockist admin changes need owner approval" is on.
"""
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, permissions
from app.admin_common import bad, get_setting
from app.db import SessionLocal
from app.deps import ClientCtx, Principal, client_ctx, current_principal
from app.models import AuditOutcome, OrgType, User, UserStatus
from app.models_admin import MasterRecord, StockLine, Warehouse, WarehouseUser
from app.security import utcnow

IST = ZoneInfo("Asia/Kolkata")
SERVICES = ("loading", "transport", "unloading")
SERVICE_LABEL = {"loading": "Loading", "transport": "Transport", "unloading": "Unloading"}


# ---------------------------------------------------------------- access

def stockist(*codes: str, any_of: bool = False):
    """Dependency: caller is a stockist user holding the permission(s). Denials are audited."""

    def checker(p: Principal = Depends(current_principal), ctx: ClientCtx = Depends(client_ctx)) -> Principal:
        missing = [c for c in codes if not p.perms.has(c)]
        ok = (len(missing) < len(codes)) if any_of else not missing
        if p.user.org.org_type != OrgType.stockist or (codes and not ok):
            with SessionLocal() as s:
                audit.record(s, "access.denied", outcome=AuditOutcome.denied, actor_user_id=p.user.id,
                             actor_org_id=p.user.org_id, ip=ctx.ip, user_agent=ctx.user_agent,
                             reason="not a stockist" if p.user.org.org_type != OrgType.stockist else f"missing {', '.join(missing)}",
                             meta={"permissions": list(codes)})
                s.commit()
            raise HTTPException(403, detail={"code": "forbidden", "message": "You don't have access to do this."})
        return p

    return checker


def _hidden_owner(entity: str, entity_id) -> uuid.UUID | None:
    """A record row-level security hid from the caller: look up its company without the company filter
    (a fresh session has none), so the attempt is still audited as cross-company."""
    from app.models_admin import Deal, Dispute, Document, Enquiry, Order, Quote

    models = {"enquiry": (Enquiry, "buyer_org_id"), "quote": (Quote, "stockist_org_id"), "deal": (Deal, "buyer_org_id"),
              "order": (Order, "buyer_org_id"), "document": (Document, "org_id"), "dispute": (Dispute, None)}
    if entity not in models:
        return None
    try:
        rid = uuid.UUID(str(entity_id))
    except ValueError:
        return None
    model, col = models[entity]
    with SessionLocal() as s:
        row = s.get(model, rid)
        if row is None:
            return None
        if col is None:  # dispute -> its order
            row, col = s.get(Order, row.order_id), "buyer_org_id"
        return getattr(row, col, None) if row else None


def not_found(p: Principal, ctx: ClientCtx, entity: str, entity_id, owner_org: uuid.UUID | None = None) -> HTTPException:
    """404 for a record the caller can't see. Another company's record is audited as a cross-company attempt."""
    if owner_org is None:
        owner_org = _hidden_owner(entity, entity_id)
    if owner_org is not None and owner_org != p.user.org_id:
        with SessionLocal() as s:
            audit.record(s, "access.cross_org_denied", outcome=AuditOutcome.denied, actor_user_id=p.user.id,
                         actor_org_id=p.user.org_id, entity_type=entity, entity_id=str(entity_id),
                         ip=ctx.ip, user_agent=ctx.user_agent, meta={"owner_org": str(owner_org)})
            s.commit()
    return HTTPException(404, detail={"code": "not_found", "message": "We couldn't find that."})


def all_warehouses(p: Principal) -> bool:
    return p.perms.has("warehouse.manage")


def my_warehouses(db: Session, p: Principal, include_inactive: bool = False) -> list[Warehouse]:
    q = select(Warehouse).where(Warehouse.org_id == p.user.org_id)
    if not include_inactive:
        q = q.where(Warehouse.status == "active")
    if not all_warehouses(p):
        q = q.join(WarehouseUser, WarehouseUser.warehouse_id == Warehouse.id).where(WarehouseUser.user_id == p.user.id)
    return list(db.execute(q.order_by(Warehouse.name)).scalars())


def my_warehouse_ids(db: Session, p: Principal) -> set[uuid.UUID]:
    return {w.id for w in my_warehouses(db, p)}


def get_warehouse(db: Session, p: Principal, ctx: ClientCtx, wid: uuid.UUID) -> Warehouse:
    w = db.get(Warehouse, wid)
    if not w or w.org_id != p.user.org_id:
        raise not_found(p, ctx, "warehouse", wid, w.org_id if w else None)
    if w.status != "active" or (not all_warehouses(p) and w.id not in my_warehouse_ids(db, p)):
        raise bad(403, "warehouse_not_assigned", "You can only work on the warehouses assigned to you.")
    return w


def get_line(db: Session, p: Principal, ctx: ClientCtx, lid: uuid.UUID) -> StockLine:
    sl = db.get(StockLine, lid)
    if not sl or sl.org_id != p.user.org_id:
        raise not_found(p, ctx, "stock_line", lid, sl.org_id if sl else None)
    if sl.warehouse_id not in my_warehouse_ids(db, p):
        raise bad(403, "warehouse_not_assigned", "You can only work on the warehouses assigned to you.")
    return sl


def needs_approval(db: Session, p: Principal) -> bool:
    """Owner (holder of product.approve) goes live at once; others wait when the setting is on."""
    return not p.perms.has("product.approve") and bool(get_setting(db, "stockist_admin_needs_approval"))


def org_people_with(db: Session, org_id: uuid.UUID, code: str) -> list[User]:
    """Active people of a company who hold a permission (checked through the engine, never by role name)."""
    out = []
    for u in db.execute(select(User).where(User.org_id == org_id, User.status == UserStatus.active)).scalars():
        if permissions.effective(db, u).has(code):
            out.append(u)
    return out


# ---------------------------------------------------------------- masters & formatting

def masters(db: Session, kind: str) -> dict[uuid.UUID, MasterRecord]:
    return {m.id: m for m in db.execute(select(MasterRecord).where(MasterRecord.kind == kind)).scalars()}


def master_of(db: Session, kind: str, mid: uuid.UUID | None, what: str) -> MasterRecord:
    m = db.get(MasterRecord, mid) if mid else None
    if not m or m.kind != kind or m.status != "active":
        raise bad(422, f"bad_{kind}", f"Choose a {what} from the list.")
    return m


def brand_name(m: MasterRecord | None) -> str | None:
    return (m.data or {}).get("short") or m.name if m else None


def f(v) -> float | None:
    return None if v is None else float(v)


def money(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"))


def today_start() -> datetime:
    n = datetime.now(IST)
    return datetime(n.year, n.month, n.day, tzinfo=IST)


def cutoff_passed(db: Session) -> bool:
    h, m = map(int, str(get_setting(db, "stock_cutoff_time")).split(":"))
    n = datetime.now(IST)
    return (n.hour, n.minute) >= (h, m)


def fresh(sl: StockLine) -> bool:
    at = sl.qty_confirmed_at or sl.updated_at
    return at is not None and at >= today_start()


def available(sl: StockLine) -> float:
    return max(0.0, float(sl.qty_mt) - float(sl.held_mt or 0))


def buyer_visible(db: Session, sl: StockLine, org_active: bool = True) -> bool:
    """What buyers can see: live, in stock, and confirmed today once the cutoff has passed."""
    if not org_active or sl.status not in ("live",) or available(sl) <= 0:
        return False
    return fresh(sl) or not cutoff_passed(db)


def gst_pct(db: Session) -> float:
    return float(get_setting(db, "gst_percent"))


def breakup(db: Session, rate, qty, services: dict | None) -> dict:
    """Price breakup: metal at the base rate (ex-warehouse, before GST) + priced services per MT + GST."""
    rate, qty = float(rate), float(qty)
    metal = round(rate * qty, 2)
    lines = []
    for k in SERVICES:
        s = (services or {}).get(k)
        if not s or s.get("mode") in (None, "not_offered", "removed"):
            continue
        amt = round(float(s.get("rate") or 0) * qty, 2) if s.get("mode") == "per_mt" else 0.0
        lines.append({"service": k, "label": SERVICE_LABEL[k], "mode": s["mode"], "rate": f(s.get("rate")), "amount": amt})
    taxable = round(metal + sum(x["amount"] for x in lines), 2)
    pct = gst_pct(db)
    gst = round(taxable * pct / 100, 2)
    return {"metal": metal, "services": lines, "taxable": taxable, "gst_pct": pct, "gst": gst, "total": round(taxable + gst, 2)}


def hours_since(t: datetime | None) -> float | None:
    return None if t is None else round((utcnow() - t).total_seconds() / 3600, 1)


def iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


def next_no(prefix: str) -> str:
    return f"{prefix}-{utcnow().strftime('%y%m%d')}-{uuid.uuid4().hex[:4].upper()}"


def window(days: int) -> datetime:
    return utcnow() - timedelta(days=days)

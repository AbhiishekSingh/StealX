"""Dashboard (§3, §2.1), Stock tracker & price history (§2.6), Product approvals monitor (§2.7),
Requirements monitor (§2.8). The admin sees every price, hidden ones included."""
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.admin_common import bad, export, get_setting, jsonable, level, manage, notify, notify_org, own_only, rec, view
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx
from app.models import AuditEvent, AuditOutcome, Organisation, OrgStatus, OrgType, User
from app.models_admin import (
    AccessChangeRequest, CommissionEntry, CommissionInvoice, Deal, JobRun, Dispute, Document, MasterRecord, Order, Payment, ProductChange, Quote,
    RateHistory, Requirement, StockLine, Warehouse,
)
from app.security import utcnow

router = APIRouter(prefix="/api/v1/admin", tags=["admin: dashboard & market"])
IST = ZoneInfo("Asia/Kolkata")


def ist_today() -> date:
    return datetime.now(IST).date()


def ist_day_start(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=IST)


def _items(db: Session) -> dict:
    return {m.id: m for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "item")).scalars()}


def daily_rates(db: Session, start: datetime, end: datetime, item_id=None, org_id=None, state=None, city=None):
    """Per (item, city, day): low, high, avg rate and qty, from every recorded price (hidden included)."""
    day = func.date(func.timezone("Asia/Kolkata", RateHistory.recorded_at))
    q = select(RateHistory.item_id, RateHistory.city, RateHistory.state, day.label("d"),
               func.min(RateHistory.rate), func.max(RateHistory.rate), func.avg(RateHistory.rate), func.sum(RateHistory.qty_mt)) \
        .where(RateHistory.recorded_at >= start, RateHistory.recorded_at < end)
    if item_id:
        q = q.where(RateHistory.item_id == item_id)
    if org_id:
        q = q.where(RateHistory.org_id == org_id)
    if state:
        q = q.where(RateHistory.state == state)
    if city:
        q = q.where(RateHistory.city == city)
    return db.execute(q.group_by(RateHistory.item_id, RateHistory.city, RateHistory.state, day)).all()


def rates_by_location(db: Session, city: str | None = None) -> dict:
    """Today's average rate per item and city, with change vs yesterday. A city with no price today but one in the
    last 3 days is shown with its last price and how many days old it is (stale), so gaps are visible, not hidden."""
    today = ist_today()
    rows = daily_rates(db, ist_day_start(today - timedelta(days=3)), ist_day_start(today + timedelta(days=1)), city=city)
    items = _items(db)
    grid: dict = defaultdict(dict)
    for item_id, c, _state, d, lo, hi, avg, qty in rows:
        grid[(item_id, c)][d] = float(avg)
    cities = sorted({c for (_, c) in grid})
    out_rows = []
    movers = []
    for item_id in sorted({i for (i, _) in grid}, key=lambda i: items[i].name if i in items else ""):
        cells = {}
        for c in cities:
            v = grid.get((item_id, c), {})
            if not v:
                continue
            t, y = v.get(today), v.get(today - timedelta(days=1))
            if t is None:
                last = max(v)
                cells[c] = {"avg": round(v[last], 0), "change": None, "change_pct": None, "stale_days": (today - last).days}
                continue
            chg = round(t - y, 2) if y else None
            cells[c] = {"avg": round(t, 0), "change": chg, "change_pct": round(100 * chg / y, 2) if y and chg is not None else None,
                        "stale_days": 0}
            if chg is not None:
                movers.append({"item": items[item_id].name, "item_id": str(item_id), "city": c, "avg": round(t, 0),
                               "change": chg, "change_pct": round(100 * chg / y, 2)})
        fresh = [x["avg"] for x in cells.values() if not x["stale_days"]]
        spread = round(100 * (max(fresh) - min(fresh)) / min(fresh), 1) if len(fresh) > 1 and min(fresh) else None
        out_rows.append({"item_id": str(item_id), "item": items[item_id].name if item_id in items else "?", "cells": cells,
                         "spread_pct": spread})
    movers.sort(key=lambda m: abs(m["change_pct"]), reverse=True)
    return {"cities": cities, "rows": out_rows, "movers": movers[:8]}


# ================================================================ dashboard

DASH_PERIODS = {"today": 1, "7d": 7, "30d": 30}
# Work-queue key -> setting holding its target time (hours).
TARGETS = {"signups": "target_signup_hours", "documents": "target_document_hours", "product_approvals": "target_product_hours",
           "unanswered": "target_quote_hours", "deals_waiting": "approver_escalate_hours", "escalated": "target_escalation_hours",
           "held": "target_nbfc_hold_hours", "access": "target_access_hours", "disputes": "dispute_decision_hours_admin"}
ACTION_WORD = {"escalated": "Resolve", "signups": "Review", "documents": "Review", "product_approvals": "Review",
               "access": "Decide", "disputes": "Decide"}
NOISE = {"preferences.update", "auth.login", "auth.logout", "auth.password_ok", "auth.otp_requested", "auth.mfa_enrolled", "support.view_page",
         "system.seed_demo", "system.seed_catalogue"}
SECURITY_PREFIX = ("auth.", "access.", "admin.officer", "user.", "support.", "privacy.", "restricted.", "export.",
                   "document.download", "settings.", "health.")


def _in_city(org_col, city: str | None):
    return org_col.in_(select(Organisation.id).where(Organisation.city == city)) if city else True


def _daily(db: Session, col, agg, first: date, days: int, *where) -> list[float]:
    """One value per IST day from `first` for `days` days (0 where nothing happened)."""
    d = func.date(func.timezone("Asia/Kolkata", col))
    got = dict(db.execute(select(d, agg).where(col >= ist_day_start(first), col < ist_day_start(first + timedelta(days=days)),
                                               *where).group_by(d)).all())
    return [float(got.get(first + timedelta(days=i)) or 0) for i in range(days)]


def _lakh(v) -> str:
    """Indian short form used across the admin: ₹1.15 Cr, ₹37.51 L, ₹53,012."""
    v = float(v or 0)
    if v >= 1e7:
        return f"₹{v / 1e7:.2f} Cr"
    if v >= 1e5:
        return f"₹{v / 1e5:.2f} L"
    return f"₹{v:,.0f}"


def _hours(now: datetime, t: datetime | None) -> int | None:
    return int((now - t).total_seconds() // 3600) if t else None


@router.get("/dashboard")
def dashboard(period: str = "today", city: str | None = None,
              p: Principal = Depends(view("dashboard")), db: Session = Depends(get_db)):
    if period not in DASH_PERIODS:
        raise bad(422, "invalid_period", "Period must be today, 7d or 30d.")
    city = city or None
    now = utcnow()
    today_d = ist_today()
    today = ist_day_start(today_d)
    can = lambda m: level(p, m) != "none"  # noqa: E731
    attention: list[dict] = []

    def add(key, label, count, oldest=None, link=None, tone="normal", detail=None, amount=None):
        attention.append({"key": key, "label": label, "count": count, "oldest_hours": _hours(now, oldest),
                          "link": link, "tone": tone, "detail": detail, "amount": amount})

    late_q = or_(Payment.status == "failed", and_(Payment.status == "pending", Payment.due_at < now))
    if can("signups"):
        base = and_(Organisation.status == OrgStatus.pending_verification, _in_city(Organisation.id, city))
        c, o = db.execute(select(func.count(), func.min(Organisation.submitted_at)).where(base)).one()
        by = dict(db.execute(select(Organisation.source, func.count()).where(base).group_by(Organisation.source)).all())
        admin_added = sum(v for k, v in by.items() if k in ("admin", "bulk"))
        add("signups", "Sign-ups waiting", c, o, "/admin/signups",
            detail=f"{admin_added} added by admin, {c - admin_added} self sign-up" if c else None)
    if can("documents"):
        base = and_(Document.status == "pending", _in_city(Document.org_id, city))
        c, o, orgs = db.execute(select(func.count(), func.min(Document.updated_at), func.count(func.distinct(Document.org_id))).where(base)).one()
        add("documents", "Documents to verify", c, o, "/admin/documents", detail=f"from {orgs} {'company' if orgs == 1 else 'companies'}" if c else None)
        c = db.execute(select(func.count()).select_from(Document).where(
            Document.status == "approved", _in_city(Document.org_id, city),
            Document.expiry_date.between(today_d, today_d + timedelta(days=30)))).scalar()
        add("expiring", "Documents expiring in 30 days", c, None, "/admin/documents?queue=expiring",
            detail="Companies get automatic reminders" if c else None)
    if can("stock"):
        c = db.execute(select(func.count()).select_from(StockLine).where(
            StockLine.updated_at < today, StockLine.status != "sold_out", _in_city(StockLine.org_id, city))).scalar()
        add("stale_stock", "Stock not updated today", c, None, "/admin/stock?fresh=not_updated",
            detail=f"Hidden from buyers after {get_setting(db, 'stock_cutoff_time')}" if c else None)
    if can("products"):
        c, o = db.execute(select(func.count(), func.min(ProductChange.submitted_at)).where(
            ProductChange.status == "pending", _in_city(ProductChange.org_id, city))).one()
        add("product_approvals", "Product approvals waiting", c, o, "/admin/products", detail="Waiting on stockist owners" if c else None)
    if can("requirements"):
        quoted = select(Quote.requirement_id).where(Quote.side == "stockist")
        base = and_(Requirement.status == "open", Requirement.id.not_in(quoted), Requirement.city == city if city else True)
        c, o, buyers = db.execute(select(func.count(), func.min(Requirement.created_at), func.count(func.distinct(Requirement.buyer_org_id))).where(base)).one()
        add("unanswered", "Open requirements with no quotes", c, o, "/admin/requirements?view=unanswered",
            detail=f"{buyers} {'buyer' if buyers == 1 else 'buyers'} waiting" if c else None)
    if can("deals"):
        base = and_(Deal.status == "awaiting_approval", Deal.escalated_at.is_(None), _in_city(Deal.buyer_org_id, city))
        c, o, bw, sw = db.execute(select(func.count(), func.min(Deal.agreed_at),
                                         func.count().filter(Deal.buyer_decision == "pending"),
                                         func.count().filter(Deal.stockist_decision == "pending")).where(base)).one()
        add("deals_waiting", "Deals waiting on an approver", c, o, "/admin/deals?view=waiting",
            detail=f"buyer side {bw}, stockist side {sw}" if c else None)
        esc = db.execute(select(Deal).where(Deal.status == "awaiting_approval", Deal.escalated_at.is_not(None),
                                            _in_city(Deal.buyer_org_id, city)).order_by(Deal.escalated_at)).scalars().all()
        detail = None
        if esc:
            names = dict(db.execute(select(Organisation.id, func.coalesce(Organisation.trade_name, Organisation.legal_name)).where(
                Organisation.id.in_([esc[0].stockist_org_id, esc[0].buyer_org_id]))).all())
            detail = f"Oldest: {esc[0].deal_no}, {names.get(esc[0].stockist_org_id, '?')} ↔ {names.get(esc[0].buyer_org_id, '?')}"
        add("escalated", "Escalated deals", len(esc), esc[0].escalated_at if esc else None, "/admin/deals?view=escalated",
            "hot" if esc else "normal", detail=detail, amount=float(sum(d.value for d in esc)) if esc else None)
    if can("orders"):
        base = and_(Order.status == "on_hold", _in_city(Order.buyer_org_id, city))
        c, o, v = db.execute(select(func.count(), func.min(Order.created_at), func.coalesce(func.sum(Order.value), 0)).where(base)).one()
        add("held", "Orders held by the NBFC", c, o, "/admin/orders?status=on_hold",
            detail=f"{_lakh(v)} waiting on credit" if c else None, amount=float(v) if c else None)
        late_orders = select(Payment.order_id).where(late_q)
        base = and_(Order.status.in_(["confirmed", "waiting_nbfc"]), Order.id.in_(late_orders), _in_city(Order.buyer_org_id, city))
        c, v = db.execute(select(func.count(), func.coalesce(func.sum(Order.value), 0)).where(base)).one()
        due = db.execute(select(func.min(Payment.due_at)).where(late_q, Payment.order_id.in_(select(Order.id).where(base)))).scalar()
        add("payments", "Failed or late payments", c, due if due and due < now else None, "/admin/orders?view=payments", "hot" if c else "normal",
            detail=f"{_lakh(v)} across {c} {'order' if c == 1 else 'orders'}" if c else None, amount=float(v) if c else None)
    if can("disputes"):
        base = and_(Dispute.status != "decided", Dispute.order_id.in_(select(Order.id).where(_in_city(Order.buyer_org_id, city))))
        c, o = db.execute(select(func.count(), func.min(Dispute.raised_at)).where(base)).one()
        limit = get_setting(db, "dispute_decision_hours_admin")
        overdue = db.execute(select(func.count()).select_from(Dispute).where(
            base, Dispute.raised_at < now - timedelta(hours=limit))).scalar() if limit else 0
        add("disputes", "Open disputes" + (f" ({overdue} overdue)" if overdue else ""), c, o, "/admin/disputes",
            "hot" if overdue else "normal", detail=None if limit else ("No decision deadline set" if c else None))
    if can("audit") and not own_only(p, "audit"):
        n = len(security_alerts(db, 1))
        add("security", "Security alerts (24 h)", n, None, "/admin/audit?tab=alerts", detail="Review in Audit & security" if n else None)
    if can("access"):
        c, o = db.execute(select(func.count(), func.min(AccessChangeRequest.requested_at)).where(AccessChangeRequest.status == "pending")).one()
        add("access", "Access changes waiting", c, o, "/admin/access?tab=pending", "hot" if c else "normal",
            detail="Needs a second Super admin" if c else None)

    # Work queue: each item scored against its target time, most overdue first.
    queue = []
    for a in attention:
        target = get_setting(db, TARGETS[a["key"]]) if a["key"] in TARGETS else None
        prog = (a["oldest_hours"] / target) if target and a["oldest_hours"] is not None else None
        overdue = bool(a["count"] and ((prog is not None and prog >= 1) or a["tone"] == "hot"))
        state = "ok" if not a["count"] else "overdue" if overdue else "due"
        queue.append({**a, "target_hours": target, "progress": round(min(prog, 1.0), 3) if prog is not None else None,
                      "state": state, "action": ACTION_WORD.get(a["key"], "Open")})
    rank = {"overdue": 0, "due": 1, "ok": 2}
    queue.sort(key=lambda q: (rank[q["state"]], -(q["progress"] or 0), -(q["count"] or 0)))

    # Headline numbers for the chosen period, with the period before it and a daily trend line.
    n = DASH_PERIODS[period]
    days = max(2 * n, 8)
    first = today_d - timedelta(days=days - 1)
    kpis = []

    def kpi(key, label, series, unit=None):
        cur, prev = sum(series[-n:]), sum(series[-2 * n:-n])
        kpis.append({"key": key, "label": label, "value": cur, "previous": prev, "unit": unit,
                     "avg7": round(sum(series[-8:-1]) / 7, 2) if n == 1 else None, "series": series[-max(n, 7):]})

    if can("deals") or can("orders"):
        kpi("trade_value", "Trade value", _daily(db, Deal.agreed_at, func.sum(Deal.value), first, days, _in_city(Deal.buyer_org_id, city)), "₹")
        kpi("deals", "Deals agreed", _daily(db, Deal.agreed_at, func.count(), first, days, _in_city(Deal.buyer_org_id, city)))
        kpi("orders", "Orders confirmed", _daily(db, Order.confirmed_at, func.count(), first, days, _in_city(Order.buyer_org_id, city)))
    if can("commission"):
        kpi("commission", "Commission earned", _daily(db, CommissionEntry.at, func.sum(CommissionEntry.amount), first, days,
                                                      _in_city(CommissionEntry.payer_org_id, city)), "₹")
    if can("signups"):
        kpi("signups", "New sign-ups", _daily(db, Organisation.submitted_at, func.count(), first, days, _in_city(Organisation.id, city)))
    if can("stock") or can("deals"):
        lines, qty = db.execute(select(func.count(), func.coalesce(func.sum(StockLine.qty_mt), 0)).where(
            StockLine.status == "live", _in_city(StockLine.org_id, city))).one()
        kpis.append({"key": "steel", "label": "Steel available", "value": float(qty), "previous": None, "unit": "MT",
                     "avg7": None, "series": [], "note": f"in {lines} live stock {'line' if lines == 1 else 'lines'}"})

    # Trade funnel: requirements posted in the window, followed through to payment.
    funnel = None
    if can("requirements") and (can("deals") or can("orders")):
        fd = max(n, 7)
        start = ist_day_start(today_d - timedelta(days=fd - 1))
        reqs = select(Requirement.id).where(Requirement.created_at >= start, Requirement.city == city if city else True)
        posted = db.execute(select(func.count()).select_from(reqs.subquery())).scalar()
        quoted = db.execute(select(func.count(func.distinct(Quote.requirement_id))).where(
            Quote.side == "stockist", Quote.requirement_id.in_(reqs))).scalar()
        deals_q = select(Deal.id).where(Deal.requirement_id.in_(reqs))
        deals = db.execute(select(func.count()).select_from(deals_q.subquery())).scalar()
        orders_q = select(Order.id).where(Order.deal_id.in_(deals_q), Order.confirmed_at.is_not(None))
        orders = db.execute(select(func.count()).select_from(orders_q.subquery())).scalar()
        held = db.execute(select(func.count()).select_from(Order).where(Order.deal_id.in_(deals_q), Order.status == "on_hold")).scalar()
        paid = db.execute(select(func.count()).select_from(Order).where(Order.id.in_(orders_q), Order.paid_at.is_not(None))).scalar()
        late = db.execute(select(func.count(func.distinct(Payment.order_id))).where(Payment.order_id.in_(orders_q), late_q)).scalar()
        direct = db.execute(select(func.count()).select_from(Deal).where(Deal.requirement_id.is_(None), Deal.agreed_at >= start,
                                                                          _in_city(Deal.buyer_org_id, city))).scalar()
        funnel = {"days": fd, "direct_deals": direct, "steps": [
            {"label": "Requirements posted", "value": posted, "note": None},
            {"label": "Got a quote", "value": quoted, "note": f"{posted - quoted} had no quote" if posted - quoted else None},
            {"label": "Deals agreed", "value": deals, "note": None},
            {"label": "Orders confirmed", "value": orders, "note": f"{held} held by NBFC" if held else None},
            {"label": "Paid", "value": paid, "note": f"{late} late" if late else None},
        ]}

    # Money at risk: rupees stuck somewhere that needs follow-up.
    money = []
    if can("orders"):
        late_ids = select(Order.id).where(Order.status.in_(["confirmed", "waiting_nbfc"]), _in_city(Order.buyer_org_id, city),
                                          Order.id.in_(select(Payment.order_id).where(late_q)))
        r = db.execute(select(func.count(), func.coalesce(func.sum(Order.value), 0)).where(Order.id.in_(late_ids))).one()
        due = db.execute(select(func.min(Payment.due_at)).where(late_q, Payment.order_id.in_(late_ids))).scalar()
        money.append({"key": "late", "label": "Late or failed payments", "amount": float(r[1]), "count": r[0], "tone": "bad",
                      "note": f"{r[0]} {'order' if r[0] == 1 else 'orders'}" + (f" · oldest due {max(0, (now - due).days)} days ago" if due else ""),
                      "link": "/admin/orders?view=payments"})
        r = db.execute(select(func.count(), func.coalesce(func.sum(Order.value), 0), func.min(Order.created_at)).where(
            Order.status == "on_hold", _in_city(Order.buyer_org_id, city))).one()
        money.append({"key": "held", "label": "Orders held by NBFC", "amount": float(r[1]), "count": r[0], "tone": "warn",
                      "note": f"{r[0]} {'order' if r[0] == 1 else 'orders'}" + (f" · oldest {max(0, (now - r[2]).days)} days" if r[2] else ""),
                      "link": "/admin/orders?status=on_hold"})
    if can("disputes"):
        r = db.execute(select(func.count(), func.coalesce(func.sum(Order.value), 0)).select_from(Dispute).join(Order, Order.id == Dispute.order_id)
                       .where(Dispute.status != "decided", _in_city(Order.buyer_org_id, city))).one()
        money.append({"key": "disputes", "label": "Order value under dispute", "amount": float(r[1]), "count": r[0], "tone": None,
                      "note": f"{r[0]} open {'dispute' if r[0] == 1 else 'disputes'}", "link": "/admin/disputes"})
    if can("commission"):
        r = db.execute(select(func.count(), func.coalesce(func.sum(CommissionInvoice.amount + CommissionInvoice.gst_amount), 0)).where(
            CommissionInvoice.status == "issued", _in_city(CommissionInvoice.org_id, city))).one()
        money.append({"key": "commission", "label": "Commission to collect", "amount": float(r[1]), "count": r[0], "tone": None,
                      "note": f"{r[0]} {'invoice' if r[0] == 1 else 'invoices'} issued, not collected", "link": "/admin/commission"})

    # Old figures list, kept for older clients.
    figures = [{"label": k["label"], "value": k["value"], **({"unit": k["unit"]} if k["unit"] else {})} for k in kpis]
    active = {}
    if can("orgs"):
        for t, c in db.execute(select(Organisation.org_type, func.count()).where(Organisation.status == OrgStatus.active,
                                                                                Organisation.org_type != OrgType.platform).group_by(Organisation.org_type)):
            active[t.value] = c

    rates = rates_by_location(db, city) if can("stock") else None

    # Activity: business and security events, sign-in noise left out; officers see only their own.
    feed: list = []
    if can("audit"):
        q = select(AuditEvent).where(AuditEvent.action.not_in(NOISE)).order_by(AuditEvent.seq.desc()).limit(40)
        if own_only(p, "audit"):
            q = q.where(AuditEvent.actor_user_id == p.user.id)
        feed = db.execute(q).scalars().all()
    users = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({e.actor_user_id for e in feed if e.actor_user_id}))).scalars()} if feed else {}
    def _uid(v):
        try:
            return uuid.UUID(str(v))
        except (TypeError, ValueError):
            return None

    ent_org: dict = {}
    by_type: dict = defaultdict(set)
    for e in feed:
        if e.entity_id and _uid(e.entity_id):
            by_type[e.entity_type].add(_uid(e.entity_id))
    for e_id in by_type.get("organisation", ()):
        ent_org[e_id] = e_id
    lookups = {"document": (Document.id, Document.org_id), "deal": (Deal.id, Deal.buyer_org_id),
               "product_change": (ProductChange.id, ProductChange.org_id),
               "user": (User.id, User.org_id)}
    for t, (idc, orgc) in lookups.items():
        if by_type.get(t):
            ent_org.update(dict(db.execute(select(idc, orgc).where(idc.in_(by_type[t]))).all()))
    if by_type.get("dispute"):
        ent_org.update(dict(db.execute(select(Dispute.id, Order.buyer_org_id).join(Order, Order.id == Dispute.order_id)
                                       .where(Dispute.id.in_(by_type["dispute"]))).all()))
    org_ids = set(ent_org.values()) | {e.actor_org_id for e in feed if e.actor_org_id}
    orgs = {o.id: o for o in db.execute(select(Organisation).where(Organisation.id.in_(org_ids))).scalars()} if org_ids else {}

    def company(e):
        o = orgs.get(ent_org.get(_uid(e.entity_id))) if e.entity_id else None
        o = o or orgs.get(e.actor_org_id)
        return (o.trade_name or o.legal_name) if o and o.org_type != OrgType.platform else None

    activity = [{"at": jsonable(e.occurred_at), "who": users.get(e.actor_user_id) or "System", "action": e.action,
                 "outcome": e.outcome.value, "company": company(e),
                 "category": "security" if e.action.startswith(SECURITY_PREFIX) or e.outcome != AuditOutcome.success else "business"}
                for e in feed]

    health = None
    if can("health"):
        from app.routers.admin_ops import integrations

        integ = {i["name"]: i for i in integrations(p, db)}
        failed = db.execute(select(func.count()).select_from(JobRun).where(JobRun.status == "failed",
                                                                           JobRun.started_at > now - timedelta(hours=24))).scalar()
        ran = db.execute(select(func.max(JobRun.started_at))).scalar()
        state = {"ok": "ok", "down": "bad", "test": "warn"}
        health = [{"name": "Database", "status": state.get(integ["Database (PostgreSQL)"]["status"], "warn")},
                  {"name": "File storage", "status": state.get(integ["File storage"]["status"], "warn")},
                  {"name": "SMS OTP" + (" (test mode)" if integ["SMS OTP"]["status"] == "test" else ""), "status": state.get(integ["SMS OTP"]["status"], "warn")},
                  {"name": "GST lookup" + (" (test provider)" if integ["GST / PAN verification"]["status"] == "test" else ""),
                   "status": state.get(integ["GST / PAN verification"]["status"], "warn")},
                  {"name": f"Scheduled jobs: {failed} failed in 24 h" if failed else ("Scheduled jobs OK" if ran else "Scheduled jobs: none run yet"),
                   "status": "bad" if failed else "ok" if ran else "warn"}]

    cities = sorted({c for (c,) in db.execute(select(Organisation.city).where(Organisation.status == OrgStatus.active,
                                                                             Organisation.city.is_not(None)).distinct())})
    overdue_n = sum(q["count"] for q in queue if q["state"] == "overdue")
    return {"period": period, "city": city, "cities": cities, "updated_at": jsonable(now),
            "summary": {"overdue": overdue_n, "waiting": sum(q["count"] for q in queue),
                        "queues": sum(1 for q in queue if q["count"]), "at_risk": sum(m["amount"] for m in money if m["key"] in ("late", "held", "disputes"))},
            "queue": queue, "kpis": kpis, "funnel": funnel, "money": money, "health": health,
            "attention": attention, "figures": figures, "active_companies": active, "rates": rates, "activity": activity}


@router.get("/dashboard/export")
def dashboard_export(period: str = "today", city: str | None = None, format: str = "xlsx",
                     p: Principal = Depends(view("dashboard")), db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    d = dashboard(period, city, p, db)
    rows = [["Headline", k["label"], k["value"], k["previous"] if k["previous"] is not None else ""] for k in d["kpis"]]
    rows += [["Work queue", q["label"], q["count"], f"oldest {q['oldest_hours']} h" if q["oldest_hours"] is not None else ""] for q in d["queue"]]
    rows += [["Money at risk", m["label"], m["amount"], m["note"]] for m in d["money"]]
    if d["funnel"]:
        rows += [["Trade funnel", s["label"], s["value"], s["note"] or ""] for s in d["funnel"]["steps"]]
    return export(db, p, ctx, "dashboard", ["Section", "Measure", "Value", "Previous period / note"], rows,
                  "csv" if format == "csv" else "xlsx")


def security_alerts(db: Session, days: int = 7) -> list[dict]:
    """Access changes, repeated failed sign-ins, repeated denials, unusual prices, support views."""
    since = utcnow() - timedelta(days=days)
    out = []
    for e in db.execute(select(AuditEvent).where(AuditEvent.occurred_at >= since, or_(
            AuditEvent.action == "access.change", AuditEvent.action == "admin.officer_create",
            AuditEvent.action == "support.view_start")).order_by(AuditEvent.seq.desc()).limit(100)).scalars():
        kind = "Support view" if e.action == "support.view_start" else "Access change"
        out.append({"kind": kind, "at": jsonable(e.occurred_at), "text": (e.meta or {}).get("summary") or e.reason or e.action,
                    "severity": "medium", "user_id": str(e.actor_user_id) if e.actor_user_id else None})
    fails = db.execute(select(AuditEvent.actor_user_id, AuditEvent.ip, func.count()).where(
        AuditEvent.occurred_at >= since, AuditEvent.action.in_(["auth.password_failed", "auth.otp_failed", "auth.mfa_failed"]))
        .group_by(AuditEvent.actor_user_id, AuditEvent.ip).having(func.count() >= 3)).all()
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    for uid, ip, c in fails:
        out.append({"kind": "Repeated failed sign-ins", "at": None, "severity": "high",
                    "text": f"{c} failed attempts for {users.get(uid, 'an unknown account')} from {ip or 'unknown network'}"})
    denied = db.execute(select(AuditEvent.actor_user_id, func.count()).where(
        AuditEvent.occurred_at >= since, AuditEvent.outcome == AuditOutcome.denied, AuditEvent.actor_user_id.is_not(None))
        .group_by(AuditEvent.actor_user_id).having(func.count() >= 3)).all()
    for uid, c in denied:
        out.append({"kind": "Repeated denied actions", "at": None, "severity": "high",
                    "text": f"{users.get(uid, 'Someone')} was refused {c} times"})
    pct = float(get_setting(db, "unusual_price_pct"))
    items = _items(db)
    for m in rates_by_location(db)["movers"]:
        if abs(m["change_pct"]) >= pct:
            out.append({"kind": "Unusual price", "at": None, "severity": "medium",
                        "text": f"{m['item']} in {m['city']} moved {m['change_pct']:+.1f}% today (avg ₹{m['avg']:,.0f}/MT)"})
    _ = items
    return out


# ================================================================ stock tracker

@router.get("/stock/board")
def stock_board(item_id: uuid.UUID | None = None, city: str | None = None, state: str | None = None,
                stockist_id: uuid.UUID | None = None, fresh: str | None = None, shown: str | None = None,
                p: Principal = Depends(view("stock")), db: Session = Depends(get_db)):
    today = ist_day_start(ist_today())
    q = select(StockLine, Warehouse, Organisation).join(Warehouse, Warehouse.id == StockLine.warehouse_id) \
        .join(Organisation, Organisation.id == StockLine.org_id)
    if item_id:
        q = q.where(StockLine.item_id == item_id)
    if city:
        q = q.where(Warehouse.city == city)
    if state:
        q = q.where(Warehouse.state == state)
    if stockist_id:
        q = q.where(StockLine.org_id == stockist_id)
    if fresh == "updated_today":
        q = q.where(StockLine.updated_at >= today)
    elif fresh == "not_updated":
        q = q.where(StockLine.updated_at < today)
    if shown == "shown":
        q = q.where(StockLine.show_price.is_(True))
    elif shown == "hidden":
        q = q.where(StockLine.show_price.is_(False))
    lines = db.execute(q).all()
    items = _items(db)
    # previous-day rate and 7-day trend per stock line
    start7 = ist_day_start(ist_today() - timedelta(days=7))
    day = func.date(func.timezone("Asia/Kolkata", RateHistory.recorded_at))
    hist = defaultdict(dict)
    if lines:
        for sl_id, d, avg in db.execute(select(RateHistory.stock_line_id, day, func.avg(RateHistory.rate)).where(
                RateHistory.recorded_at >= start7, RateHistory.stock_line_id.in_([s.id for s, _, _ in lines]))
                .group_by(RateHistory.stock_line_id, day)).all():
            hist[sl_id][d] = float(avg)
    users = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({s.updated_by for s, _, _ in lines if s.updated_by}))).scalars()} if lines else {}
    yday = ist_today() - timedelta(days=1)
    groups: dict = defaultdict(list)
    for s, w, o in lines:
        trend = [round(hist[s.id][d], 0) for d in sorted(hist[s.id])]
        prev = hist[s.id].get(yday)
        groups[s.item_id].append({
            "id": str(s.id), "stockist": o.trade_name or o.legal_name, "stockist_id": str(o.id), "warehouse": w.name,
            "city": w.city, "state": w.state, "qty_mt": jsonable(s.qty_mt), "rate": jsonable(s.rate), "show_price": s.show_price,
            "status": s.status, "change": round(float(s.rate) - prev, 2) if prev else None, "trend": trend,
            "updated_at": jsonable(s.updated_at), "updated_by": users.get(s.updated_by), "fresh": s.updated_at >= today})
    board = []
    for iid, rows in groups.items():
        live = [r for r in rows if r["status"] == "live"]
        rates = [r["rate"] for r in live] or [r["rate"] for r in rows]
        changes = [r["change"] for r in rows if r["change"] is not None]
        board.append({"item_id": str(iid), "item": items[iid].name if iid in items else "?",
                      "lowest": min(rates), "highest": max(rates), "avg_change": round(sum(changes) / len(changes), 2) if changes else None,
                      "total_mt": round(sum(r["qty_mt"] for r in live), 3), "live_locations": len({r["city"] for r in live}),
                      "freshness": round(100 * sum(1 for r in rows if r["fresh"]) / len(rows)),
                      "lines": sorted(rows, key=lambda r: r["rate"])})
    board.sort(key=lambda b: b["item"])
    facets = {"cities": sorted({w.city for _, w, _ in lines}), "states": sorted({w.state for _, w, _ in lines}),
              # items with stock first, so price history opens on an item that has prices
              "items": [{"id": str(i.id), "name": i.name, "stocked": i.id in groups}
                        for i in sorted(items.values(), key=lambda i: (i.id not in groups, i.name))],
              "stockists": sorted([{"id": str(o.id), "name": o.trade_name or o.legal_name} for o in {o for _, _, o in lines}], key=lambda x: x["name"])}
    return {"board": board, "facets": facets, "cutoff": get_setting(db, "stock_cutoff_time")}


PERIODS = {"7d": 7, "30d": 30, "90d": 90, "6m": 182, "1y": 365}


@router.get("/stock/history")
def price_history(item_id: uuid.UUID, period: str = "30d", frm: str | None = None, to: str | None = None,
                  stockist_id: uuid.UUID | None = None, state: str | None = None, city: str | None = None,
                  format: str | None = None, p: Principal = Depends(view("stock")), db: Session = Depends(get_db),
                  ctx: ClientCtx = Depends(client_ctx)):
    if frm or to:
        start = ist_day_start(date.fromisoformat(frm)) if frm else ist_day_start(ist_today() - timedelta(days=30))
        end = ist_day_start(date.fromisoformat(to) + timedelta(days=1)) if to else ist_day_start(ist_today() + timedelta(days=1))
    else:
        days = PERIODS.get(period, 30)
        start, end = ist_day_start(ist_today() - timedelta(days=days - 1)), ist_day_start(ist_today() + timedelta(days=1))
    rows = daily_rates(db, start, end, item_id=item_id, org_id=stockist_id, state=state, city=city)
    item = db.get(MasterRecord, item_id)
    if not item:
        raise bad(404, "not_found", "Item not found.")
    series: dict = defaultdict(list)
    for _, c, st, d, lo, hi, avg, qty in sorted(rows, key=lambda r: r[3]):
        series[c].append({"date": d.isoformat(), "low": float(lo), "high": float(hi), "avg": round(float(avg), 2), "qty_mt": float(qty)})
    if format in ("csv", "xlsx"):
        flat = [[item.name, c, pt["date"], pt["low"], pt["high"], pt["avg"], pt["qty_mt"]] for c, pts in series.items() for pt in pts]
        return export(db, p, ctx, "price-history", ["Item", "Location", "Date", "Low ₹/MT", "High ₹/MT", "Average ₹/MT", "Quantity MT"], flat, format)
    return {"item": item.name, "from": start.date().isoformat(), "to": (end - timedelta(days=1)).date().isoformat(),
            "series": [{"location": c, "points": pts} for c, pts in sorted(series.items())]}


@router.get("/stock/rates-by-location")
def rates_grid(p: Principal = Depends(view("stock")), db: Session = Depends(get_db)):
    return rates_by_location(db)


# ================================================================ product approvals monitor

@router.get("/product-approvals")
def product_approvals(p: Principal = Depends(view("products")), db: Session = Depends(get_db)):
    now = utcnow()
    rows = db.execute(select(ProductChange).where(ProductChange.status == "pending").order_by(ProductChange.submitted_at)).scalars().all()
    items, orgs = _items(db), {o.id: o for o in db.execute(select(Organisation)).scalars()}
    whs = {w.id: w for w in db.execute(select(Warehouse)).scalars()}
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    return [{"id": str(r.id), "stockist": orgs[r.org_id].trade_name or orgs[r.org_id].legal_name, "item": items[r.item_id].name,
             "warehouse": whs[r.warehouse_id].name, "city": whs[r.warehouse_id].city, "change": r.change,
             "submitted_by": users.get(r.submitted_by), "submitted_at": jsonable(r.submitted_at),
             "waiting_hours": int((now - r.submitted_at).total_seconds() // 3600), "reminders_sent": r.reminders_sent} for r in rows]


@router.post("/product-approvals/{change_id}/remind")
def remind_owner(change_id: uuid.UUID, p: Principal = Depends(manage("products")), db: Session = Depends(get_db),
                 ctx: ClientCtx = Depends(client_ctx)):
    r = db.get(ProductChange, change_id)
    if not r or r.status != "pending":
        raise bad(404, "not_found", "Nothing waiting.")
    r.reminders_sent += 1
    notify_org(db, r.org_id, "product_approval_reminder", "Stock changes are waiting for your approval",
               "Open Product approvals in the app to approve or reject them.", link="/stockist/approvals", perm="product.approve")
    rec(db, p, ctx, "products.remind_owner", entity_type="product_change", entity_id=r.id)
    db.commit()
    return {"reminders_sent": r.reminders_sent}


# ================================================================ requirements monitor

@router.get("/requirements")
def requirements(view_: str | None = Query(default=None, alias="view"), status: str | None = None, kind: str | None = None,
                 p: Principal = Depends(view("requirements")), db: Session = Depends(get_db)):
    q = select(Requirement)
    if status:
        q = q.where(Requirement.status == status)
    if kind:
        q = q.where(Requirement.kind == kind)
    reqs = db.execute(q.order_by(Requirement.created_at.desc()).limit(500)).scalars().all()
    items, orgs = _items(db), {o.id: o for o in db.execute(select(Organisation)).scalars()}
    out = []
    for r in reqs:
        qs = db.execute(select(Quote).where(Quote.requirement_id == r.id, Quote.side == "stockist", Quote.action == "quote")
                        .order_by(Quote.created_at)).scalars().all()
        if view_ == "unanswered" and (qs or r.status != "open"):
            continue
        out.append({"id": str(r.id), "ref": r.ref, "kind": r.kind,
                    "buyer": orgs[r.buyer_org_id].trade_name or orgs[r.buyer_org_id].legal_name,
                    "target": (orgs[r.target_org_id].trade_name or orgs[r.target_org_id].legal_name) if r.target_org_id else None,
                    "item": items[r.item_id].name, "qty_mt": jsonable(r.qty_mt), "city": r.city, "state": r.state,
                    "required_by": jsonable(r.required_by), "open_until": jsonable(r.open_until), "status": r.status,
                    "notified": r.notified_count, "quotes": len(qs),
                    "first_quote_minutes": int((qs[0].created_at - r.created_at).total_seconds() // 60) if qs else None,
                    "created_at": jsonable(r.created_at)})
    return out


@router.get("/requirements/response-report")
def response_report(frm: str | None = None, to: str | None = None, format: str | None = None,
                    p: Principal = Depends(view("requirements")), db: Session = Depends(get_db),
                    ctx: ClientCtx = Depends(client_ctx)):
    """Who quotes, how fast, win rate (per stockist)."""
    from app.admin_common import period as _period

    start, end = _period(frm, to, 30)
    stockists = db.execute(select(Organisation).where(Organisation.org_type == OrgType.stockist)).scalars().all()
    rows = []
    for s in stockists:
        quotes = db.execute(select(Quote).where(Quote.stockist_org_id == s.id, Quote.side == "stockist", Quote.action == "quote",
                                                Quote.created_at >= start, Quote.created_at < end)).scalars().all()
        received = db.execute(select(func.count()).select_from(Requirement).where(
            Requirement.created_at >= start, Requirement.created_at < end,
            or_(Requirement.kind == "post", Requirement.target_org_id == s.id))).scalar()
        times = []
        for qq in quotes:
            r = db.get(Requirement, qq.requirement_id)
            times.append((qq.created_at - r.created_at).total_seconds() / 60)
        won = db.execute(select(func.count()).select_from(Deal).where(Deal.stockist_org_id == s.id, Deal.source == "negotiation",
                                                                       Deal.agreed_at >= start, Deal.agreed_at < end)).scalar()
        reqs_quoted = len({qq.requirement_id for qq in quotes})
        rows.append({"stockist": s.trade_name or s.legal_name, "requests": received, "quoted": reqs_quoted,
                     "response_rate": round(100 * reqs_quoted / received) if received else None,
                     "avg_minutes": round(sum(times) / len(times)) if times else None, "won": won,
                     "win_rate": round(100 * won / reqs_quoted) if reqs_quoted else None})
    rows.sort(key=lambda r: (r["quoted"] or 0), reverse=True)
    if format in ("csv", "xlsx"):
        return export(db, p, ctx, "stockist-response", ["Stockist", "Requests", "Quoted", "Response %", "Avg minutes to quote", "Won", "Win %"],
                      [[r["stockist"], r["requests"], r["quoted"], r["response_rate"], r["avg_minutes"], r["won"], r["win_rate"]] for r in rows], format)
    return rows


_ = (and_, notify)


# ================================================================ UI support: trends, sidebar counts, global search

@router.get("/dashboard/trends")
def trends(p: Principal = Depends(view("dashboard")), db: Session = Depends(get_db)):
    """Last 7 days (IST) per figure, for the dashboard sparklines."""
    days = [ist_today() - timedelta(days=i) for i in range(6, -1, -1)]
    start = ist_day_start(days[0])
    d_ist = lambda col: func.date(func.timezone("Asia/Kolkata", col))  # noqa: E731

    def series(col, agg=None, where=()):
        d = d_ist(col)
        q = select(d, agg if agg is not None else func.count()).where(col >= start, *where).group_by(d)
        got = {d: float(v or 0) for d, v in db.execute(q).all()}
        return [got.get(d, 0.0) for d in days]

    out = {"days": [d.isoformat() for d in days]}
    if level(p, "signups") != "none":
        out["New sign-ups"] = series(Organisation.submitted_at)
        out["Approved today"] = series(Organisation.approved_at)
    if level(p, "deals") != "none" or level(p, "stock") != "none" or level(p, "orders") != "none":
        out["Requirements posted"] = series(Requirement.created_at)
        out["Quotes sent"] = series(Quote.created_at, where=(Quote.side == "stockist",))
        out["Deals agreed"] = series(Deal.agreed_at)
        out["Orders confirmed"] = series(Order.confirmed_at)
        out["Trade value"] = series(Deal.agreed_at, func.sum(Deal.value))
    if level(p, "commission") != "none":
        out["Commission earned"] = series(CommissionEntry.at, func.sum(CommissionEntry.amount))
    return out


@router.get("/nav-counts")
def nav_counts(p: Principal = Depends(view("dashboard")), db: Session = Depends(get_db)):
    """Small numbers shown beside sidebar links. Only modules the person can see."""
    out = {}
    if level(p, "signups") != "none":
        out["signups"] = db.execute(select(func.count()).select_from(Organisation).where(Organisation.status == OrgStatus.pending_verification)).scalar()
    if level(p, "documents") != "none":
        out["documents"] = db.execute(select(func.count()).select_from(Document).where(Document.status == "pending")).scalar()
    if level(p, "products") != "none":
        out["products"] = db.execute(select(func.count()).select_from(ProductChange).where(ProductChange.status == "pending")).scalar()
    if level(p, "deals") != "none":
        esc = get_setting(db, "approver_escalate_hours")
        out["deals"] = db.execute(select(func.count()).select_from(Deal).where(Deal.status == "awaiting_approval", or_(
            Deal.escalated_at.is_not(None), Deal.agreed_at < utcnow() - timedelta(hours=esc)))).scalar()
    if level(p, "disputes") != "none":
        out["disputes"] = db.execute(select(func.count()).select_from(Dispute).where(Dispute.status != "decided")).scalar()
    if level(p, "access") != "none":
        out["access"] = db.execute(select(func.count()).select_from(AccessChangeRequest).where(AccessChangeRequest.status == "pending")).scalar()
    if level(p, "orgs") != "none":
        from app.models_admin import SupportTicket

        out["support"] = db.execute(select(func.count()).select_from(SupportTicket).where(SupportTicket.status == "open")).scalar()
    return {k: v for k, v in out.items() if v}


@router.get("/search")
def search(q: str, p: Principal = Depends(view("dashboard")), db: Session = Depends(get_db)):
    """Jump-to search across companies, people, deals, orders and disputes the person may see."""
    term = (q or "").strip()
    if len(term) < 2:
        return []
    like = f"%{term}%"
    out = []
    if level(p, "orgs") != "none":
        for o in db.execute(select(Organisation).where(Organisation.org_type != OrgType.platform, or_(
                Organisation.legal_name.ilike(like), Organisation.trade_name.ilike(like), Organisation.code.ilike(like))).limit(6)).scalars():
            out.append({"kind": "Company", "title": o.trade_name or o.legal_name, "sub": f"{o.org_type.value.title()} · {o.city or ''} · {o.status.value.replace('_', ' ')}",
                        "link": f"/admin/orgs/{o.id}"})
    if level(p, "users") != "none":
        for u in db.execute(select(User).where(or_(User.full_name.ilike(like), User.phone.ilike(like), User.email.ilike(like))).limit(6)).scalars():
            out.append({"kind": "Person", "title": u.full_name, "sub": f"{u.org.trade_name or u.org.legal_name} · {u.phone or u.email or ''}",
                        "link": f"/admin/users/{u.id}"})
    if level(p, "deals") != "none":
        for d in db.execute(select(Deal).where(Deal.deal_no.ilike(like)).limit(5)).scalars():
            out.append({"kind": "Deal", "title": d.deal_no, "sub": d.status.replace("_", " "), "link": f"/admin/deals?view=all&open={d.id}"})
    if level(p, "orders") != "none":
        for o in db.execute(select(Order).where(Order.order_no.ilike(like)).limit(5)).scalars():
            out.append({"kind": "Order", "title": o.order_no, "sub": o.status.replace("_", " "), "link": f"/admin/orders?open={o.id}"})
    if level(p, "disputes") != "none":
        for x in db.execute(select(Dispute).where(Dispute.dispute_no.ilike(like)).limit(5)).scalars():
            out.append({"kind": "Dispute", "title": x.dispute_no, "sub": x.status.replace("_", " "), "link": f"/admin/disputes?open={x.id}"})
    return out

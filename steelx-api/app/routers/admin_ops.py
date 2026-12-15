"""Reports (§15, D8), Audit & security (§16), Notifications (§17), View as user (§18, D5),
Privacy & retention (§19), System health (§20), in-app inbox, and owners managing their own staff (§7.3)."""
import os
import re
import uuid
from collections import Counter, defaultdict
from datetime import timedelta

import jwt
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app import audit, gst, jobs, sessions, storage
from app.admin_common import (
    bad, export, get_setting, jsonable, manage, need_reason, notify, own_only, period, rec, view,
)
from app.config import get_settings
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx, current_principal, require
from app.models import (
    AuditEvent, AuditOutcome, LoginChannel, LoginMethod, Organisation, OrgStatus, OrgType, Role, User, UserRole,
    UserStatus,
)
from app.models_admin import (
    Announcement, CommissionEntry, ConsentRecord, CreditProfile, Deal, Dispute, Document, InboxItem, JobRun, LegalHold,
    MasterRecord, NbfcCriteria, NotificationLog, NotificationTemplate, Order, PrivacyRequest, ProductChange, Quote,
    Requirement, StockLine, ViewAsSession, Warehouse, WarehouseUser,
)
from app.security import normalise_phone, utcnow

router = APIRouter(prefix="/api/v1/admin", tags=["admin: reports, audit, notifications, support, privacy, health"])
public = APIRouter(prefix="/api/v1", tags=["inbox & company staff"])


# ================================================================ reports

REPORTS = [
    ("trade_value", "Trade value", "Total deal value by period, category, stockist and buyer.", False),
    ("deals", "Deals and conversion", "Price requests, quotes, agreed, rejected, expired; conversion rate.", False),
    ("commission", "Commission", "Earned, invoiced, collected, outstanding.", False),
    ("turnaround", "Turnaround", "Request → agreed → approved → paid → dispatched → accepted.", False),
    ("disputes", "Disputes", "Count, type, outcome and time to decide, by stockist.", False),
    ("company_activity", "Company activity", "Most active stockists and buyers; inactive companies.", False),
    ("onboarding", "Onboarding", "Sign-ups, approvals, rejections, time to approve.", True),
    ("documents", "Document checks", "Documents reviewed, approved, rejected, by officer.", True),
    ("listings", "Stock and rates by location", "Live, hidden by cutoff, sold out, pending approval; average rates.", False),
    ("requirements", "Requirements and response", "Requirements posted, answered, time to first quote.", False),
    ("credit", "Credit (totals only)", "NBFC credit approved and used; orders held for credit.", False),
    ("nbfc_leads", "NBFC leads", "Buyers matching each NBFC's criteria.", False),
    ("access_security", "Access and security", "Access changes, failed sign-ins, denied actions, support views.", False),
]


def _bucket(dt, group: str) -> str:
    if group == "day":
        return dt.strftime("%Y-%m-%d")
    if group == "week":
        return f"{dt.isocalendar().year}-W{dt.isocalendar().week:02d}"
    return dt.strftime("%Y-%m")


def build_report(db: Session, key: str, start, end, group: str, p: Principal) -> dict:
    orgs = {o.id: o for o in db.execute(select(Organisation)).scalars()}
    oname = lambda i: (orgs[i].trade_name or orgs[i].legal_name) if i in orgs else "—"  # noqa: E731
    items = {m.id: m for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "item")).scalars()}
    deals = db.execute(select(Deal).where(Deal.agreed_at >= start, Deal.agreed_at < end)).scalars().all()

    if key == "trade_value":
        by_p, by_cat, by_s, by_b = defaultdict(float), defaultdict(float), defaultdict(float), defaultdict(float)
        for d in deals:
            if d.status in ("rejected", "cancelled"):
                continue
            v = float(d.value)
            by_p[_bucket(d.agreed_at, group)] += v
            by_cat[(items[d.item_id].data or {}).get("category", "—") if d.item_id in items else "—"] += v
            by_s[oname(d.stockist_org_id)] += v
            by_b[oname(d.buyer_org_id)] += v
        rows = [[k, round(v, 2)] for k, v in sorted(by_p.items())]
        return {"columns": ["Period", "Trade value ₹"], "rows": rows,
                "breakdowns": {"By category": sorted(by_cat.items(), key=lambda x: -x[1]),
                               "By stockist": sorted(by_s.items(), key=lambda x: -x[1])[:15],
                               "By buyer": sorted(by_b.items(), key=lambda x: -x[1])[:15]},
                "summary": {"Total ₹": round(sum(by_p.values()), 2), "Deals": len(deals)}}
    if key == "deals":
        reqs = db.execute(select(Requirement).where(Requirement.created_at >= start, Requirement.created_at < end)).scalars().all()
        quotes = db.execute(select(func.count()).select_from(Quote).where(Quote.created_at >= start, Quote.created_at < end,
                                                                           Quote.side == "stockist", Quote.action == "quote")).scalar()
        per = defaultdict(lambda: Counter())
        for r in reqs:
            per[_bucket(r.created_at, group)]["requests"] += 1
            if r.status == "expired":
                per[_bucket(r.created_at, group)]["expired"] += 1
        for d in deals:
            per[_bucket(d.agreed_at, group)]["agreed"] += 1
            if d.status == "rejected":
                per[_bucket(d.agreed_at, group)]["rejected"] += 1
        rows = [[k, c["requests"], c["agreed"], c["rejected"], c["expired"],
                 round(100 * c["agreed"] / c["requests"], 1) if c["requests"] else None] for k, c in sorted(per.items())]
        return {"columns": ["Period", "Price requests", "Deals agreed", "Rejected", "Expired", "Conversion %"], "rows": rows,
                "summary": {"Requests": len(reqs), "Quotes": quotes, "Agreed": len(deals),
                            "Conversion %": round(100 * len(deals) / len(reqs), 1) if reqs else None}}
    if key == "commission":
        agg = defaultdict(lambda: [0.0, 0.0, 0.0])
        for e in db.execute(select(CommissionEntry).where(CommissionEntry.at >= start, CommissionEntry.at < end)).scalars():
            a = agg[(oname(e.payer_org_id), _bucket(e.at, group))]
            a[0] += float(e.amount)
            a[1] += float(e.amount) if e.invoice_id else 0
            a[2] += float(e.amount) if e.collected else 0
        rows = [[k[0], k[1], round(a[0], 2), round(a[1], 2), round(a[2], 2), round(a[0] - a[2], 2)] for k, a in sorted(agg.items())]
        return {"columns": ["Company", "Period", "Earned ₹", "Invoiced ₹", "Collected ₹", "Outstanding ₹"], "rows": rows,
                "summary": {"Earned ₹": round(sum(r[2] for r in rows), 2), "Outstanding ₹": round(sum(r[5] for r in rows), 2)}}
    if key == "turnaround":
        steps = defaultdict(list)
        for d in deals:
            if d.requirement_id:
                r = db.get(Requirement, d.requirement_id)
                steps["Request → agreed"].append((d.agreed_at - r.created_at).total_seconds() / 3600)
            if d.decided_at and d.status == "approved":
                steps["Agreed → approved"].append((d.decided_at - d.agreed_at).total_seconds() / 3600)
            o = db.execute(select(Order).where(Order.deal_id == d.id)).scalar()
            if o:
                if o.paid_at and d.decided_at:
                    steps["Approved → paid"].append((o.paid_at - d.decided_at).total_seconds() / 3600)
                if o.dispatched_at and o.paid_at:
                    steps["Paid → dispatched"].append((o.dispatched_at - o.paid_at).total_seconds() / 3600)
                if o.accepted_at and o.dispatched_at:
                    steps["Dispatched → accepted"].append((o.accepted_at - o.dispatched_at).total_seconds() / 3600)
        order = ["Request → agreed", "Agreed → approved", "Approved → paid", "Paid → dispatched", "Dispatched → accepted"]
        rows = [[s, len(steps[s]), round(sum(steps[s]) / len(steps[s]), 1) if steps[s] else None,
                 round(sorted(steps[s])[len(steps[s]) // 2], 1) if steps[s] else None] for s in order]
        return {"columns": ["Step", "Deals", "Average hours", "Median hours"], "rows": rows, "summary": {}}
    if key == "disputes":
        ds = db.execute(select(Dispute).where(Dispute.raised_at >= start, Dispute.raised_at < end, Dispute.corrects_id.is_(None))).scalars().all()
        per = defaultdict(lambda: {"count": 0, "kinds": Counter(), "outcomes": Counter(), "hours": []})
        for x in ds:
            o = db.get(Order, x.order_id)
            a = per[oname(o.stockist_org_id)]
            a["count"] += 1
            a["kinds"][x.kind] += 1
            if x.decision:
                a["outcomes"][x.decision] += 1
                a["hours"].append((x.decided_at - x.raised_at).total_seconds() / 3600)
        rows = [[s, a["count"], ", ".join(f"{k} {v}" for k, v in a["kinds"].items()), ", ".join(f"{k} {v}" for k, v in a["outcomes"].items()) or "—",
                 round(sum(a["hours"]) / len(a["hours"]), 1) if a["hours"] else None] for s, a in sorted(per.items(), key=lambda kv: -kv[1]["count"])]
        return {"columns": ["Stockist", "Disputes", "Types", "Outcomes", "Avg hours to decide"], "rows": rows,
                "summary": {"Disputes": len(ds), "Open": sum(1 for x in ds if x.status != "decided"),
                            **{f"Type: {k}": v for k, v in Counter(x.kind for x in ds).items()}}}
    if key == "company_activity":
        act = Counter()
        for d in deals:
            act[d.stockist_org_id] += 1
            act[d.buyer_org_id] += 1
        qcount = Counter(q.stockist_org_id for q in db.execute(select(Quote).where(Quote.created_at >= start, Quote.created_at < end)).scalars())
        rows = []
        for o in orgs.values():
            if o.org_type not in (OrgType.stockist, OrgType.buyer) or o.status != OrgStatus.active:
                continue
            last = db.execute(select(func.max(User.last_login_at)).where(User.org_id == o.id)).scalar()
            rows.append([oname(o.id), o.org_type.value, act[o.id], qcount[o.id], jsonable(last),
                         "Inactive" if not last or last < utcnow() - timedelta(days=30) else "Active"])
        rows.sort(key=lambda r: -(r[2] + r[3]))
        return {"columns": ["Company", "Type", "Deals", "Quotes", "Last sign-in", "Activity"], "rows": rows,
                "summary": {"Inactive (30 days)": sum(1 for r in rows if r[5] == "Inactive")}}
    if key == "onboarding":
        from app.models_admin import SignupReview

        revs = db.execute(select(SignupReview).where(SignupReview.at >= start, SignupReview.at < end)).scalars().all()
        if own_only(p, "reports"):
            revs = [r for r in revs if r.by_user == p.user.id or r.action == "submitted"]
        per = defaultdict(Counter)
        hours = []
        for r in revs:
            per[_bucket(r.at, group)][r.action] += 1
            if r.action == "approved":
                o = orgs.get(r.org_id)
                if o and o.submitted_at:
                    hours.append((r.at - o.submitted_at).total_seconds() / 3600)
        rows = [[k, c["submitted"], c["approved"], c["rejected"], c["more_info"]] for k, c in sorted(per.items())]
        return {"columns": ["Period", "Sign-ups", "Approved", "Rejected", "Asked for more"], "rows": rows,
                "summary": {"Avg hours to approve": round(sum(hours) / len(hours), 1) if hours else None,
                            "Waiting now": sum(1 for o in orgs.values() if o.status == OrgStatus.pending_verification)}}
    if key == "documents":
        ev = db.execute(select(AuditEvent).where(AuditEvent.action.in_(["document.approve", "document.reject", "document.reupload_requested"]),
                                                 AuditEvent.occurred_at >= start, AuditEvent.occurred_at < end)).scalars().all()
        if own_only(p, "reports"):
            ev = [e for e in ev if e.actor_user_id == p.user.id]
        users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
        per = defaultdict(Counter)
        for e in ev:
            per[users.get(e.actor_user_id, "—")][e.action.split(".")[1]] += 1
        rows = [[u, c["approve"], c["reject"], c["reupload_requested"], sum(c.values())] for u, c in per.items()]
        return {"columns": ["Officer", "Approved", "Rejected", "Asked to re-upload", "Total"], "rows": rows,
                "summary": {"Waiting now": db.execute(select(func.count()).select_from(Document).where(Document.status == "pending")).scalar()}}
    if key == "listings":
        st = Counter(s for (s,) in db.execute(select(StockLine.status)).all())
        pending = db.execute(select(func.count()).select_from(ProductChange).where(ProductChange.status == "pending")).scalar()
        rows = []
        q = db.execute(select(StockLine.item_id, Warehouse.city, func.count(), func.avg(StockLine.rate), func.sum(StockLine.qty_mt))
                       .join(Warehouse, Warehouse.id == StockLine.warehouse_id).where(StockLine.status == "live")
                       .group_by(StockLine.item_id, Warehouse.city)).all()
        for iid, city, n, avg, qty in sorted(q, key=lambda r: (items[r[0]].name if r[0] in items else "", r[1])):
            rows.append([items[iid].name if iid in items else "?", city, n, round(float(avg), 0), round(float(qty), 3)])
        return {"columns": ["Item", "City", "Live lines", "Average rate ₹/MT", "Available MT"], "rows": rows,
                "summary": {"Live": st.get("live", 0), "Hidden by cutoff": st.get("hidden_cutoff", 0),
                            "Sold out": st.get("sold_out", 0), "Pending approval": pending}}
    if key == "requirements":
        reqs = db.execute(select(Requirement).where(Requirement.created_at >= start, Requirement.created_at < end)).scalars().all()
        per = defaultdict(lambda: [0, 0, []])
        for r in reqs:
            qs = db.execute(select(Quote).where(Quote.requirement_id == r.id, Quote.side == "stockist").order_by(Quote.created_at)).scalars().first()
            a = per[(items[r.item_id].name if r.item_id in items else "?", r.kind)]
            a[0] += 1
            if qs:
                a[1] += 1
                a[2].append((qs.created_at - r.created_at).total_seconds() / 60)
        rows = [[k[0], k[1], a[0], a[1], round(100 * a[1] / a[0]) if a[0] else None,
                 round(sum(a[2]) / len(a[2])) if a[2] else None] for k, a in sorted(per.items())]
        return {"columns": ["Item", "Kind", "Posted", "Answered", "Answered %", "Avg minutes to first quote"], "rows": rows,
                "summary": {"Posted": len(reqs), "Unanswered": sum(r[2] - r[3] for r in rows)}}
    if key == "credit":
        rows = []
        for n in [o for o in orgs.values() if o.org_type == OrgType.nbfc]:
            cps = db.execute(select(CreditProfile).where(CreditProfile.nbfc_org_id == n.id, CreditProfile.status == "approved")).scalars().all()
            held = db.execute(select(func.count()).select_from(Order).where(Order.nbfc_org_id == n.id, Order.status == "on_hold")).scalar()
            lim, used = sum(float(c.limit_amount) for c in cps), sum(float(c.used_amount) for c in cps)
            rows.append([oname(n.id), len(cps), round(lim, 2), round(used, 2), round(100 * used / lim, 1) if lim else None, held])
        return {"columns": ["NBFC", "Buyers approved", "Credit approved ₹", "Credit used ₹", "Utilisation %", "Orders on hold"],
                "rows": rows, "summary": {"Credit approved ₹": round(sum(r[2] for r in rows), 2), "Orders on hold": sum(r[5] for r in rows)}}
    if key == "nbfc_leads":
        from app.routers.admin_onboarding import matching_buyers

        rows = []
        for n in [o for o in orgs.values() if o.org_type == OrgType.nbfc]:
            c = db.get(NbfcCriteria, n.id)
            m = matching_buyers(db, c.data if c else {})
            rows.append([oname(n.id), len(m), ", ".join(x["name"] for x in m[:5]) + ("…" if len(m) > 5 else "")])
        return {"columns": ["NBFC", "Matching buyers", "Examples"], "rows": rows, "summary": {}}
    if key == "access_security":
        ev = db.execute(select(AuditEvent).where(AuditEvent.occurred_at >= start, AuditEvent.occurred_at < end, or_(
            AuditEvent.action.like("access.%"), AuditEvent.action.in_(["auth.password_failed", "auth.otp_failed", "auth.mfa_failed",
                                                                      "support.view_start", "admin.officer_create"]),
            AuditEvent.outcome == AuditOutcome.denied))).scalars().all()
        per = defaultdict(Counter)
        for e in ev:
            kind = ("Access changes" if e.action.startswith("access.change") else "Failed sign-ins" if "failed" in e.action
                    else "Support views" if e.action == "support.view_start" else "Officers created" if e.action == "admin.officer_create"
                    else "Denied actions" if e.outcome == AuditOutcome.denied else "Other access")
            per[_bucket(e.occurred_at, group)][kind] += 1
        kinds = ["Access changes", "Failed sign-ins", "Denied actions", "Support views", "Officers created"]
        rows = [[k] + [c[x] for x in kinds] for k, c in sorted(per.items())]
        return {"columns": ["Period"] + kinds, "rows": rows, "summary": {x: sum(r[i + 1] for r in rows) for i, x in enumerate(kinds)}}
    raise bad(404, "not_found", "Unknown report.")


@router.get("/reports")
def report_list(p: Principal = Depends(view("reports"))):
    limited = own_only(p, "reports")
    return [{"key": k, "name": n, "description": d} for k, n, d, verification in REPORTS if verification or not limited]


@router.get("/reports/{key}")
def report(key: str, frm: str | None = None, to: str | None = None, group: str = "month", format: str | None = None,
           p: Principal = Depends(view("reports")), db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    meta = next((r for r in REPORTS if r[0] == key), None)
    if not meta:
        raise bad(404, "not_found", "Unknown report.")
    if own_only(p, "reports") and not meta[3]:
        raise bad(403, "forbidden", "Your access covers verification reports only.")
    start, end = period(frm, to, 90)
    data = build_report(db, key, start, end, group if group in ("day", "week", "month") else "month", p)
    if format in ("csv", "xlsx"):
        return export(db, p, ctx, f"report-{key}", data["columns"], data["rows"], format)
    return {"key": key, "name": meta[1], "from": start.date().isoformat(), "to": (end - timedelta(days=1)).date().isoformat(),
            **{k: ([list(map(jsonable, r)) for r in v] if k == "rows" else v) for k, v in data.items()}}


# ================================================================ audit & security

@router.get("/audit")
def audit_trail(user_id: uuid.UUID | None = None, org_id: uuid.UUID | None = None, action: str | None = None,
                entity: str | None = None, outcome: str | None = None, frm: str | None = None, to: str | None = None,
                q: str | None = None, page: int = 1, format: str | None = None,
                p: Principal = Depends(view("audit")), db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    start, end = period(frm, to, 30)
    s = select(AuditEvent).where(AuditEvent.occurred_at >= start, AuditEvent.occurred_at < end)
    if own_only(p, "audit"):
        s = s.where(AuditEvent.actor_user_id == p.user.id)  # officers: own actions only
    elif user_id:
        s = s.where(AuditEvent.actor_user_id == user_id)
    if org_id:
        s = s.where(or_(AuditEvent.actor_org_id == org_id, AuditEvent.entity_id == str(org_id)))
    if action:
        s = s.where(AuditEvent.action.like(f"{action}%"))
    if entity:
        s = s.where(or_(AuditEvent.entity_type == entity, AuditEvent.entity_id == entity))
    if outcome:
        s = s.where(AuditEvent.outcome == AuditOutcome(outcome))
    if q:
        s = s.where(or_(AuditEvent.action.ilike(f"%{q}%"), AuditEvent.reason.ilike(f"%{q}%")))
    s = s.order_by(AuditEvent.seq.desc())
    total = db.execute(select(func.count()).select_from(s.subquery())).scalar()
    rows = db.execute(s.limit(5000 if format else 100).offset(0 if format else (max(page, 1) - 1) * 100)).scalars().all()
    users = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({e.actor_user_id for e in rows if e.actor_user_id}))).scalars()} if rows else {}
    orgs = {o.id: o.trade_name or o.legal_name for o in db.execute(select(Organisation)).scalars()}
    data = [{"seq": e.seq, "at": jsonable(e.occurred_at), "who": users.get(e.actor_user_id) or e.actor_type.value,
             "company": orgs.get(e.actor_org_id), "action": e.action, "record": f"{e.entity_type or ''} {e.entity_id or ''}".strip(),
             "outcome": e.outcome.value, "reason": e.reason, "ip": str(e.ip) if e.ip else None, "changes": e.changes,
             "meta": e.meta, "hash": e.hash[:12]} for e in rows]
    if format in ("csv", "xlsx"):
        return export(db, p, ctx, "audit-trail", ["#", "When", "Who", "Company", "Action", "Record", "Outcome", "Reason", "IP"],
                      [[d["seq"], d["at"], d["who"], d["company"], d["action"], d["record"], d["outcome"], d["reason"], d["ip"]] for d in data], format)
    return {"rows": data, "total": total, "page": page, "own_only": own_only(p, "audit")}


@router.get("/audit/alerts")
def alerts(days: int = 7, p: Principal = Depends(view("audit")), db: Session = Depends(get_db)):
    if own_only(p, "audit"):
        raise bad(403, "forbidden", "Your access covers your own actions only.")
    from app.routers.admin_market import security_alerts

    return security_alerts(db, min(max(days, 1), 90))


@router.get("/audit/exports")
def export_log(p: Principal = Depends(view("audit")), db: Session = Depends(get_db)):
    s = select(AuditEvent).where(AuditEvent.action == "export.download")
    if own_only(p, "audit"):
        s = s.where(AuditEvent.actor_user_id == p.user.id)
    rows = db.execute(s.order_by(AuditEvent.seq.desc()).limit(300)).scalars().all()
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    return [{"at": jsonable(e.occurred_at), "who": users.get(e.actor_user_id), "what": e.entity_id,
             "format": (e.meta or {}).get("format"), "rows": (e.meta or {}).get("rows")} for e in rows]


@router.get("/audit/verify")
def verify(p: Principal = Depends(manage("audit")), db: Session = Depends(get_db)):
    ok, bad_seq = audit.verify_chain(db)
    total = db.execute(select(func.count()).select_from(AuditEvent)).scalar()
    return {"ok": ok, "first_bad_seq": bad_seq, "events": total}


# ================================================================ notifications

EVENTS = {
    "signup_approved": ["company", "name"], "signup_rejected": ["company", "reason"], "signup_more_info": ["company", "note"],
    "document_expiring": ["company", "document", "days"], "document_expired": ["company", "document"],
    "requirement_posted": ["buyer", "item", "qty", "city"], "direct_request": ["buyer", "item"],
    "quote_received": ["stockist", "item", "rate"], "counter_offer": ["company", "item", "rate"],
    "deal_approval": ["deal_no", "item", "value"], "deal_approval_reminder": ["deal_no"],
    "order_confirmed": ["order_no"], "order_on_hold": ["order_no", "reason"], "payment_received": ["order_no", "amount"],
    "dispatched": ["order_no", "vehicle", "lr_no"], "delivery_window_ending": ["order_no", "hours"],
    "dispute_raised": ["dispute_no", "order_no"], "dispute_decided": ["dispute_no", "decision"],
    "stock_update_reminder": ["cutoff"], "emi_due": ["order_no", "amount", "date"], "announcement": ["title", "body"],
}
CHANNELS = ["whatsapp", "push", "email", "sms", "in_app"]


@router.get("/notifications/templates")
def templates(p: Principal = Depends(view("notifications")), db: Session = Depends(get_db)):
    rows = db.execute(select(NotificationTemplate).order_by(NotificationTemplate.event, NotificationTemplate.channel)).scalars().all()
    return {"events": EVENTS, "channels": CHANNELS,
            "templates": [{"id": str(t.id), "event": t.event, "channel": t.channel, "title": t.title, "body": t.body,
                           "active": t.active, "version": t.version, "updated_at": jsonable(t.updated_at),
                           "history": t.history[-5:]} for t in rows]}


class TemplateIn(BaseModel):
    event: str | None = None
    channel: str | None = None
    title: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=2, max_length=2000)
    active: bool = True
    reason: str = Field(max_length=255)


def _check_placeholders(event: str, body: str, title: str | None) -> None:
    used = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", (title or "") + " " + body))
    unknown = used - set(EVENTS.get(event, []))
    if unknown:
        raise bad(422, "bad_placeholder", f"Unknown placeholder(s): {', '.join(sorted(unknown))}. "
                                          f"Use: {', '.join(EVENTS.get(event, [])) or 'none'}.")


@router.post("/notifications/templates")
def create_template(body: TemplateIn, p: Principal = Depends(manage("notifications")), db: Session = Depends(get_db),
                    ctx: ClientCtx = Depends(client_ctx)):
    if body.event not in EVENTS or body.channel not in CHANNELS:
        raise bad(422, "bad_template", "Choose an event and a channel.")
    if db.execute(select(NotificationTemplate).where(NotificationTemplate.event == body.event, NotificationTemplate.channel == body.channel)).scalar():
        raise bad(409, "duplicate", "That event already has a template for this channel. Edit it instead.")
    _check_placeholders(body.event, body.body, body.title)
    t = NotificationTemplate(event=body.event, channel=body.channel, title=body.title, body=body.body, active=body.active,
                             updated_by=p.user.id, history=[])
    db.add(t)
    db.flush()
    rec(db, p, ctx, "notifications.template_create", entity_type="template", entity_id=t.id, reason=need_reason(body.reason))
    db.commit()
    return {"id": str(t.id)}


@router.put("/notifications/templates/{template_id}")
def update_template(template_id: uuid.UUID, body: TemplateIn, p: Principal = Depends(manage("notifications")),
                    db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    t = db.get(NotificationTemplate, template_id)
    if not t:
        raise bad(404, "not_found", "Template not found.")
    _check_placeholders(t.event, body.body, body.title)
    reason = need_reason(body.reason)
    hist = list(t.history or []) + [{"version": t.version, "title": t.title, "body": t.body, "active": t.active,
                                     "at": jsonable(t.updated_at)}]
    t.title, t.body, t.active, t.history = body.title, body.body, body.active, hist
    t.version += 1
    t.updated_by, t.updated_at = p.user.id, utcnow()
    rec(db, p, ctx, "notifications.template_update", entity_type="template", entity_id=t.id, reason=reason, meta={"version": t.version})
    db.commit()
    return {"version": t.version}


@router.get("/notifications/log")
def delivery_log(channel: str | None = None, status: str | None = None, event: str | None = None,
                 p: Principal = Depends(view("notifications")), db: Session = Depends(get_db)):
    s = select(NotificationLog)
    if channel:
        s = s.where(NotificationLog.channel == channel)
    if status:
        s = s.where(NotificationLog.status == status)
    if event:
        s = s.where(NotificationLog.event == event)
    rows = db.execute(s.order_by(NotificationLog.at.desc()).limit(300)).scalars().all()
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    counts = dict(db.execute(select(NotificationLog.status, func.count()).group_by(NotificationLog.status)).all())
    return {"counts": counts, "rows": [{"at": jsonable(r.at), "event": r.event, "channel": r.channel, "to": users.get(r.to_user),
                                        "status": r.status, "detail": r.detail} for r in rows]}


class AnnounceIn(BaseModel):
    audience: str
    org_ids: list[uuid.UUID] = Field(default_factory=list)
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=2000)
    channels: list[str] = Field(default_factory=lambda: ["in_app"])


@router.post("/notifications/announce")
def announce(body: AnnounceIn, p: Principal = Depends(manage("notifications")), db: Session = Depends(get_db),
             ctx: ClientCtx = Depends(client_ctx)):
    types = {"all": [OrgType.stockist, OrgType.buyer, OrgType.nbfc], "stockists": [OrgType.stockist],
             "buyers": [OrgType.buyer], "nbfcs": [OrgType.nbfc], "selected": None}
    if body.audience not in types or not body.channels or any(c not in CHANNELS for c in body.channels):
        raise bad(422, "bad_audience", "Choose who receives it and at least one channel.")
    q = select(User).join(Organisation).where(User.status == UserStatus.active, Organisation.status == OrgStatus.active)
    if body.audience == "selected":
        if not body.org_ids:
            raise bad(422, "no_companies", "Pick at least one company.")
        q = q.where(User.org_id.in_(body.org_ids))
    else:
        q = q.where(Organisation.org_type.in_(types[body.audience]))
    recipients = db.execute(q).scalars().all()
    a = Announcement(audience=body.audience, org_ids=[str(i) for i in body.org_ids], title=body.title, body=body.body,
                     channels=body.channels, recipients=len(recipients), sent_by=p.user.id)
    db.add(a)
    db.flush()
    for u in recipients:
        for ch in body.channels:
            if ch == "in_app":
                db.add(InboxItem(user_id=u.id, kind="announcement", title=body.title, body=body.body))
                db.add(NotificationLog(event="announcement", channel=ch, to_user=u.id, to_org=u.org_id, status="delivered", announcement_id=a.id))
            else:
                db.add(NotificationLog(event="announcement", channel=ch, to_user=u.id, to_org=u.org_id, status="failed",
                                       detail="Provider not connected", announcement_id=a.id))
    rec(db, p, ctx, "notifications.announce", entity_type="announcement", entity_id=a.id,
        meta={"audience": body.audience, "recipients": len(recipients), "channels": body.channels})
    db.commit()
    return {"recipients": len(recipients)}


@router.get("/notifications/announcements")
def announcements(p: Principal = Depends(view("notifications")), db: Session = Depends(get_db)):
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    return [{"id": str(a.id), "audience": a.audience, "title": a.title, "body": a.body, "channels": a.channels,
             "recipients": a.recipients, "by": users.get(a.sent_by), "at": jsonable(a.sent_at)}
            for a in db.execute(select(Announcement).order_by(Announcement.sent_at.desc())).scalars()]


# ================================================================ view as user (support view)

class ViewAsIn(BaseModel):
    user_id: uuid.UUID
    reason: str = Field(max_length=255)


@router.post("/view-as")
def view_as_start(body: ViewAsIn, p: Principal = Depends(manage("view_as")), db: Session = Depends(get_db),
                  ctx: ClientCtx = Depends(client_ctx)):
    """Read-only, time-limited support view. Reason required; start, end and pages are audited; the user is told."""
    target = db.get(User, body.user_id)
    if not target or target.org.org_type == OrgType.platform:
        raise bad(422, "bad_user", "Support view works for company users only.")
    if target.status != UserStatus.active:
        raise bad(409, "not_active", "This user isn't active.")
    reason = need_reason(body.reason, "the support view")
    minutes = int(get_setting(db, "view_as_minutes"))
    now = utcnow()
    va = ViewAsSession(admin_user_id=p.user.id, target_user_id=target.id, reason=reason, expires_at=now + timedelta(minutes=minutes), pages=[])
    db.add(va)
    db.flush()
    token = jwt.encode({"sub": str(target.id), "sid": str(va.id), "typ": "access", "va": True, "adm": str(p.user.id),
                        "pv": target.perm_version, "iss": "steelx-api", "iat": int(now.timestamp()),
                        "exp": int(va.expires_at.timestamp())}, get_settings().jwt_secret, algorithm="HS256")
    rec(db, p, ctx, "support.view_start", entity_type="user", entity_id=target.id, reason=reason,
        meta={"session": str(va.id), "minutes": minutes, "summary": f"Support view of {target.full_name}"})
    notify(db, [target.id], "support_view", "Steel Exchange support viewed your account",
           f"Read-only view for {minutes} minutes. Reason: {reason}")
    db.commit()
    return {"session_id": str(va.id), "token": token, "expires_at": jsonable(va.expires_at), "minutes": minutes,
            "user": {"name": target.full_name, "org": target.org.trade_name or target.org.legal_name}}


@router.post("/view-as/{session_id}/end")
def view_as_end(session_id: uuid.UUID, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx),
                p: Principal = Depends(current_principal)):
    """Ended from the support banner (inside the view) or from the admin panel."""
    va = db.get(ViewAsSession, session_id)
    if not va or va.ended_at:
        return {"ended": True}
    if p.user.id not in (va.admin_user_id, va.target_user_id) and not p.perms.has("admin.view_as.manage"):
        raise bad(403, "forbidden", "You don't have access to do this.")
    va.ended_at = utcnow()
    audit.record(db, "support.view_end", actor_user_id=va.admin_user_id, entity_type="user", entity_id=va.target_user_id,
                 meta={"session": str(va.id), "pages": len(va.pages or [])}, ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    return {"ended": True}


@router.get("/view-as")
def view_as_history(p: Principal = Depends(view("view_as")), db: Session = Depends(get_db)):
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    now = utcnow()
    return [{"id": str(v.id), "admin": users.get(v.admin_user_id), "user": users.get(v.target_user_id), "reason": v.reason,
             "started_at": jsonable(v.started_at), "ended_at": jsonable(v.ended_at), "expires_at": jsonable(v.expires_at),
             "active": not v.ended_at and v.expires_at > now, "pages": v.pages or []}
            for v in db.execute(select(ViewAsSession).order_by(ViewAsSession.started_at.desc()).limit(200)).scalars()]


# ================================================================ privacy & retention

RETENTION = [
    ("Audit trail", "Restricted / evidence", "Proposed: 8 years, write-once copy"),
    ("Deals, orders, invoices", "Confidential", "Proposed: 8 years (GST record keeping)"),
    ("Legal documents (GST, PAN, bank)", "Restricted", "Proposed: account life + 8 years"),
    ("Sign-in and security logs", "Internal", "CERT-In requires at least 180 days"),
    ("Notification delivery log", "Internal", "Proposed: 1 year"),
    ("Deactivated user personal data", "Restricted", "anonymised after retention unless on legal hold"),
]


@router.get("/privacy/consents")
def consents(q: str | None = None, p: Principal = Depends(view("privacy")), db: Session = Depends(get_db)):
    users = {u.id: u for u in db.execute(select(User)).scalars()}
    rows = db.execute(select(ConsentRecord).order_by(ConsentRecord.given_at.desc()).limit(500)).scalars().all()
    out = []
    for c in rows:
        u = users.get(c.user_id)
        name = u.full_name if u else "—"
        if q and q.lower() not in name.lower():
            continue
        out.append({"user": name, "company": (u.org.trade_name or u.org.legal_name) if u else None, "purpose": c.purpose,
                    "version": c.text_version, "channel": c.channel, "given_at": jsonable(c.given_at),
                    "withdrawn_at": jsonable(c.withdrawn_at)})
    return out


@router.get("/privacy/requests")
def privacy_requests(p: Principal = Depends(view("privacy")), db: Session = Depends(get_db)):
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    now = utcnow()
    return [{"id": str(r.id), "ref": r.ref, "user": users.get(r.user_id), "user_id": str(r.user_id) if r.user_id else None,
             "kind": r.kind, "details": r.details, "status": r.status, "due_at": jsonable(r.due_at),
             "overdue": r.status in ("received", "in_progress") and r.due_at < now, "history": r.history,
             "created_at": jsonable(r.created_at), "closed_at": jsonable(r.closed_at)}
            for r in db.execute(select(PrivacyRequest).order_by(PrivacyRequest.created_at.desc())).scalars()]


class PrivacyIn(BaseModel):
    user_id: uuid.UUID
    kind: str
    details: str = Field(max_length=2000)


@router.post("/privacy/requests")
def log_privacy_request(body: PrivacyIn, p: Principal = Depends(manage("privacy")), db: Session = Depends(get_db),
                        ctx: ClientCtx = Depends(client_ctx)):
    if body.kind not in ("access", "correct", "delete"):
        raise bad(422, "bad_kind", "Choose see, correct or delete.")
    u = db.get(User, body.user_id)
    if not u:
        raise bad(404, "not_found", "User not found.")
    n = db.execute(select(func.count()).select_from(PrivacyRequest)).scalar() + 1
    r = PrivacyRequest(ref=f"PR-{n:04d}", user_id=u.id, org_id=u.org_id, kind=body.kind, details=body.details,
                       due_at=utcnow() + timedelta(days=30),
                       history=[{"status": "received", "by": p.user.full_name, "at": jsonable(utcnow()), "note": "Logged by support"}])
    db.add(r)
    db.flush()
    rec(db, p, ctx, "privacy.request_logged", entity_type="privacy_request", entity_id=r.id, meta={"kind": body.kind})
    db.commit()
    return {"id": str(r.id), "ref": r.ref}


class PrivacyStatusIn(BaseModel):
    status: str
    note: str = Field(max_length=1000)


@router.post("/privacy/requests/{req_id}/status")
def privacy_status(req_id: uuid.UUID, body: PrivacyStatusIn, p: Principal = Depends(manage("privacy")),
                   db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    r = db.get(PrivacyRequest, req_id)
    if not r:
        raise bad(404, "not_found", "Request not found.")
    if body.status not in ("in_progress", "completed", "rejected"):
        raise bad(422, "bad_status", "Choose in progress, completed or rejected.")
    note = need_reason(body.note, "the update")
    old = r.status
    r.status = body.status
    r.history = list(r.history or []) + [{"status": body.status, "by": p.user.full_name, "at": jsonable(utcnow()), "note": note}]
    if body.status in ("completed", "rejected"):
        r.closed_at = utcnow()
    rec(db, p, ctx, "privacy.request_status", entity_type="privacy_request", entity_id=r.id, reason=note, changes={"status": [old, body.status]})
    db.commit()
    return {"status": r.status}


def active_hold(db: Session, entity_id: uuid.UUID) -> LegalHold | None:
    return db.execute(select(LegalHold).where(LegalHold.entity_id == entity_id, LegalHold.released_at.is_(None))).scalar()


@router.post("/privacy/requests/{req_id}/anonymise")
def anonymise(req_id: uuid.UUID, p: Principal = Depends(manage("privacy")), db: Session = Depends(get_db),
              ctx: ClientCtx = Depends(client_ctx)):
    """Carry out a deletion request by anonymising the person. Blocked by any legal hold."""
    r = db.get(PrivacyRequest, req_id)
    if not r or r.kind != "delete" or r.status in ("completed", "rejected"):
        raise bad(409, "not_open", "Only an open deletion request can be carried out.")
    u = db.get(User, r.user_id)
    hold = active_hold(db, u.id) or active_hold(db, u.org_id)
    if hold:
        raise bad(409, "legal_hold", f"A legal hold blocks this: {hold.reason}")
    if db.execute(select(UserRole).join(Role).where(UserRole.user_id == u.id, Role.code.in_(["stockist_owner", "buyer_owner"]))).scalar():
        raise bad(409, "owner", "This person is a company owner. Transfer ownership before anonymising.")
    sessions.revoke_all(db, u.id, "anonymised")
    u.full_name, u.phone, u.email, u.status, u.password_hash = "Deleted user", None, None, UserStatus.deactivated, None
    r.status, r.closed_at = "completed", utcnow()
    r.history = list(r.history or []) + [{"status": "completed", "by": p.user.full_name, "at": jsonable(utcnow()), "note": "Personal data anonymised"}]
    rec(db, p, ctx, "privacy.anonymise", entity_type="user", entity_id=u.id, meta={"request": r.ref})
    db.commit()
    return {"status": "completed"}


@router.get("/privacy/holds")
def holds(p: Principal = Depends(view("privacy")), db: Session = Depends(get_db)):
    users = {u.id: u.full_name for u in db.execute(select(User)).scalars()}
    orgs = {o.id: o.trade_name or o.legal_name for o in db.execute(select(Organisation)).scalars()}
    return [{"id": str(h.id), "entity_type": h.entity_type, "entity": orgs.get(h.entity_id) or users.get(h.entity_id) or str(h.entity_id),
             "reason": h.reason, "placed_by": users.get(h.placed_by), "placed_at": jsonable(h.placed_at),
             "released_at": jsonable(h.released_at), "released_by": users.get(h.released_by), "release_reason": h.release_reason}
            for h in db.execute(select(LegalHold).order_by(LegalHold.placed_at.desc())).scalars()]


class HoldIn(BaseModel):
    entity_type: str
    entity_id: uuid.UUID
    reason: str = Field(max_length=255)


@router.post("/privacy/holds")
def place_hold(body: HoldIn, p: Principal = Depends(manage("privacy")), db: Session = Depends(get_db),
               ctx: ClientCtx = Depends(client_ctx)):
    if body.entity_type not in ("organisation", "user", "order", "deal"):
        raise bad(422, "bad_type", "Choose a company, user, order or deal.")
    model = {"organisation": Organisation, "user": User, "order": Order, "deal": Deal}[body.entity_type]
    if not db.get(model, body.entity_id):
        raise bad(404, "not_found", "Record not found.")
    if active_hold(db, body.entity_id):
        raise bad(409, "exists", "This record is already on legal hold.")
    h = LegalHold(entity_type=body.entity_type, entity_id=body.entity_id, reason=need_reason(body.reason), placed_by=p.user.id)
    db.add(h)
    db.flush()
    rec(db, p, ctx, "privacy.hold_place", entity_type=body.entity_type, entity_id=body.entity_id, reason=h.reason)
    db.commit()
    return {"id": str(h.id)}


class ReleaseIn(BaseModel):
    reason: str = Field(max_length=255)


@router.post("/privacy/holds/{hold_id}/release")
def release_hold(hold_id: uuid.UUID, body: ReleaseIn, p: Principal = Depends(manage("privacy")), db: Session = Depends(get_db),
                 ctx: ClientCtx = Depends(client_ctx)):
    h = db.get(LegalHold, hold_id)
    if not h or h.released_at:
        raise bad(404, "not_found", "No active hold with that id.")
    h.released_at, h.released_by, h.release_reason = utcnow(), p.user.id, need_reason(body.reason)
    rec(db, p, ctx, "privacy.hold_release", entity_type=h.entity_type, entity_id=h.entity_id, reason=h.release_reason)
    db.commit()
    return {"released": True}


@router.get("/privacy/retention")
def retention(p: Principal = Depends(view("privacy"))):
    return {"status": "Retention periods not set yet. Nothing is deleted automatically.",
            "rows": [{"data": a, "class": b, "rule": c} for a, b, c in RETENTION]}


# ================================================================ system health

@router.get("/health/jobs")
def health_jobs(p: Principal = Depends(view("health")), db: Session = Depends(get_db)):
    out = []
    for key, (label, _) in jobs.JOBS.items():
        last = db.execute(select(JobRun).where(JobRun.job == key).order_by(JobRun.started_at.desc()).limit(1)).scalar()
        fails = db.execute(select(func.count()).select_from(JobRun).where(JobRun.job == key, JobRun.status == "failed",
                                                                           JobRun.started_at > utcnow() - timedelta(days=7))).scalar()
        every = jobs.SCHEDULE.get(key)
        out.append({"job": key, "label": label, "schedule": (f"every {every} min" if isinstance(every, int) else f"daily at {every}") if every else None,
                    "last_status": last.status if last else "never",
                    "last_run": jsonable(last.started_at) if last else None, "last_result": last.result if last else None,
                    "last_error": last.error if last else None, "failures_7d": fails, "last_id": str(last.id) if last else None})
    recent = db.execute(select(JobRun).order_by(JobRun.started_at.desc()).limit(50)).scalars().all()
    return {"jobs": out, "recent": [{"id": str(r.id), "job": r.job, "status": r.status, "trigger": r.trigger, "attempt": r.attempt,
                                     "result": r.result, "error": r.error, "started_at": jsonable(r.started_at),
                                     "finished_at": jsonable(r.finished_at)} for r in recent]}


@router.post("/health/jobs/{job}/run")
def run_job_now(job: str, p: Principal = Depends(manage("health")), db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    if job not in jobs.JOBS:
        raise bad(404, "not_found", "Unknown job.")
    r = jobs.run_job(job, "manual")
    rec(db, p, ctx, "health.job_run", entity_type="job", entity_id=job, meta={"status": r.status})
    db.commit()
    return {"status": r.status, "result": r.result, "error": r.error}


@router.post("/health/runs/{run_id}/retry")
def retry_run(run_id: uuid.UUID, p: Principal = Depends(manage("health")), db: Session = Depends(get_db),
              ctx: ClientCtx = Depends(client_ctx)):
    old = db.get(JobRun, run_id)
    if not old or old.status != "failed":
        raise bad(409, "not_failed", "Only a failed run can be retried.")
    r = jobs.run_job(old.job, "retry", retry_of=old.id, attempt=old.attempt + 1)
    rec(db, p, ctx, "health.job_retry", entity_type="job", entity_id=old.job, meta={"status": r.status, "retry_of": str(old.id)})
    db.commit()
    return {"status": r.status, "result": r.result, "error": r.error}


@router.get("/health/integrations")
def integrations(p: Principal = Depends(view("health")), db: Session = Depends(get_db)):
    s = get_settings()
    try:
        ver = db.execute(text("SHOW server_version")).scalar()
        db_ok = True
    except Exception:  # noqa: BLE001
        ver, db_ok = None, False
    try:
        probe = storage.ROOT / ".health"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok")
        store_ok = True
    except Exception:  # noqa: BLE001
        store_ok = False
    from app.sms import ConsoleSender, get_sms_sender

    sms_test = isinstance(get_sms_sender(), ConsoleSender)
    prov = gst.get_provider()
    return [
        {"name": "Database (PostgreSQL)", "status": "ok" if db_ok else "down", "detail": f"Version {ver}" if ver else "Not reachable"},
        {"name": "File storage", "status": "ok" if store_ok else "down",
         "detail": "Local folder" if store_ok else "Can't write files"},
        {"name": "GST / PAN verification", "status": "test" if prov.name == "test" else "ok",
         "detail": "Test provider" if prov.name == "test" else prov.name},
        {"name": "SMS OTP", "status": "test" if sms_test else "ok",
         "detail": ("Test mode" if s.otp_dev_mode else "Codes logged only") if sms_test else "Connected"},
        {"name": "WhatsApp Business", "status": "not_connected", "detail": "Not connected"},
        {"name": "Email", "status": "not_connected", "detail": "Not connected"},
        {"name": "App push (Firebase)", "status": "not_connected", "detail": "Not connected"},
        {"name": "NBFC connection", "status": "pending", "detail": "Portal mode"},
        {"name": "Background workers", "status": "manual", "detail": "Run on demand"},
        {"name": "Environment", "status": "ok", "detail": f"{s.env} · dev tools {'on' if s.dev_tools else 'off'} · pid {os.getpid()}"},
    ]


# ================================================================ inbox (every signed-in user)

@public.get("/inbox")
def inbox(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    rows = db.execute(select(InboxItem).where(InboxItem.user_id == p.user.id).order_by(InboxItem.created_at.desc()).limit(50)).scalars().all()
    unread = db.execute(select(func.count()).select_from(InboxItem).where(InboxItem.user_id == p.user.id, InboxItem.read_at.is_(None))).scalar()
    return {"unread": unread, "items": [{"id": str(i.id), "kind": i.kind, "title": i.title, "body": i.body, "link": i.link,
                                         "at": jsonable(i.created_at), "read": bool(i.read_at)} for i in rows]}


@public.post("/inbox/read-all")
def inbox_read_all(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    db.execute(InboxItem.__table__.update().where(InboxItem.user_id == p.user.id, InboxItem.read_at.is_(None)).values(read_at=utcnow()))
    db.commit()
    return {"ok": True}


# ================================================================ owners manage their own staff (§7.3, D3)

OWN_SIDE = {"stockist": "stockist_admin", "buyer": "purchase_manager"}


@public.get("/company/staff")
def company_staff(p: Principal = Depends(require("staff.manage")), db: Session = Depends(get_db)):
    out = []
    for u in db.execute(select(User).where(User.org_id == p.user.org_id).order_by(User.full_name)).scalars():
        roles = [ur.role for ur in db.execute(select(UserRole).where(UserRole.user_id == u.id)).scalars()]
        whs = db.execute(select(Warehouse).join(WarehouseUser).where(WarehouseUser.user_id == u.id)).scalars().all()
        out.append({"id": str(u.id), "name": u.full_name, "phone": u.phone, "status": u.status.value,
                    "roles": [r.name for r in roles], "warehouses": [w.name for w in whs],
                    "manageable": any(r.code == OWN_SIDE.get(p.user.org.org_type.value) for r in roles) and u.id != p.user.id,
                    "last_login_at": jsonable(u.last_login_at)})
    warehouses = [{"id": str(w.id), "name": w.name} for w in db.execute(select(Warehouse).where(Warehouse.org_id == p.user.org_id)).scalars()]
    return {"staff": out, "warehouses": warehouses, "can_add_role": OWN_SIDE.get(p.user.org.org_type.value)}


class StaffIn(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    mobile: str = Field(max_length=20)
    warehouse_ids: list[uuid.UUID] = Field(default_factory=list)


@public.post("/company/staff")
def add_staff(body: StaffIn, p: Principal = Depends(require("staff.manage")), db: Session = Depends(get_db),
              ctx: ClientCtx = Depends(client_ctx)):
    """Owners add Stockist admins / Purchase managers in their own company only. No admin approval (D3)."""
    role_code = OWN_SIDE.get(p.user.org.org_type.value)
    if not role_code:
        raise bad(403, "forbidden", "Your company type can't add staff here.")
    phone = normalise_phone(body.mobile)
    if not phone:
        raise bad(422, "bad_mobile", "Enter a 10-digit Indian mobile number.")
    if db.execute(select(User).where(User.phone == phone)).scalar():
        raise bad(409, "duplicate", "This mobile number already belongs to a Steel Exchange user.")
    role = db.execute(select(Role).where(Role.code == role_code)).scalar()
    u = User(org_id=p.user.org_id, full_name=body.name.strip(), phone=phone, login_method=LoginMethod.otp,
             login_channel=LoginChannel(role.login_channel), status=UserStatus.invited, created_by=p.user.id)
    db.add(u)
    db.flush()
    db.add(UserRole(user_id=u.id, role_id=role.id, granted_by=p.user.id, reason="Added by company owner"))
    for wid in body.warehouse_ids:
        w = db.get(Warehouse, wid)
        if not w or w.org_id != p.user.org_id:
            raise bad(422, "bad_warehouse", "Choose warehouses of your own company.")
        db.add(WarehouseUser(warehouse_id=w.id, user_id=u.id))
    audit.record(db, "staff.add", actor_user_id=p.user.id, actor_org_id=p.user.org_id, entity_type="user", entity_id=u.id,
                 meta={"role": role.name, "warehouses": [str(w) for w in body.warehouse_ids]}, ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    return {"id": str(u.id)}


class StaffActionIn(BaseModel):
    action: str
    reason: str | None = Field(default=None, max_length=255)


@public.post("/company/staff/{user_id}")
def staff_action(user_id: uuid.UUID, body: StaffActionIn, p: Principal = Depends(require("staff.manage")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u = db.get(User, user_id)
    role_code = OWN_SIDE.get(p.user.org.org_type.value)
    # Never reveal users of other companies; owners only manage their own side's staff role.
    if not u or u.org_id != p.user.org_id or u.id == p.user.id or not db.execute(
            select(UserRole).join(Role).where(UserRole.user_id == u.id, Role.code == role_code)).scalar():
        raise bad(404, "not_found", "Staff member not found.")
    new = {"suspend": UserStatus.suspended, "reactivate": UserStatus.active, "remove": UserStatus.deactivated}.get(body.action)
    if not new:
        raise bad(422, "bad_action", "Choose suspend, reactivate or remove.")
    old = u.status.value
    u.status = new
    if new != UserStatus.active:
        sessions.revoke_all(db, u.id, f"owner_{body.action}")
    audit.record(db, f"staff.{body.action}", actor_user_id=p.user.id, actor_org_id=p.user.org_id, entity_type="user",
                 entity_id=u.id, reason=body.reason, changes={"status": [old, new.value]}, ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    return {"status": new.value}


_ = (Counter, StockLine, MasterRecord)

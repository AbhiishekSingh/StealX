"""Background jobs (SECURITY_AND_DATA_DESIGN §10). Each run is recorded in job_runs so System health
can show running / failed / retried jobs and retry them. In AWS these run on Celery beat; locally:

    python -m app.jobs <job>        e.g. python -m app.jobs approver_reminders
"""
import sys
import traceback
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.admin_common import get_setting, notify_org
from app.db import SessionLocal
from app.models import ActorType, User
from app.models_admin import (
    CommissionEntry, CommissionRule, Deal, Document, JobRun, LedgerEntry, MasterRecord, Order, Requirement, StockLine,
)
from app.security import utcnow

IST = ZoneInfo("Asia/Kolkata")


def _audit(db: Session, job: str, meta: dict) -> None:
    audit.record(db, f"job.{job}", actor_type=ActorType.system_job, meta=meta)


def stock_cutoff(db: Session) -> dict:
    """Hide stock lines not updated today once the daily cutoff has passed."""
    now_ist = datetime.now(IST)
    h, m = map(int, str(get_setting(db, "stock_cutoff_time")).split(":"))
    if (now_ist.hour, now_ist.minute) < (h, m):
        return {"hidden": 0, "note": "Cutoff not reached yet"}
    start = datetime(now_ist.year, now_ist.month, now_ist.day, tzinfo=IST)
    hidden = 0
    for s in db.execute(select(StockLine).where(StockLine.status == "live", func.coalesce(StockLine.qty_confirmed_at, StockLine.updated_at) < start)).scalars():
        s.status = "hidden_cutoff"
        hidden += 1
    return {"hidden": hidden}


def quote_expiry(db: Session) -> dict:
    """Close requirements whose open period ended."""
    n = 0
    for r in db.execute(select(Requirement).where(Requirement.status == "open", Requirement.open_until < utcnow())).scalars():
        r.status = "expired"
        n += 1
    return {"expired": n}


def approver_reminders(db: Session) -> dict:
    """Remind a silent Stockist owner / Buyer owner, then escalate to the admin queue."""
    now = utcnow()
    remind_h = get_setting(db, "approver_reminder_hours")
    esc_h = get_setting(db, "approver_escalate_hours")
    reminded = escalated = 0
    for d in db.execute(select(Deal).where(Deal.status == "awaiting_approval")).scalars():
        age = (now - d.agreed_at).total_seconds() / 3600
        silent = [org for org, dec in ((d.stockist_org_id, d.stockist_decision), (d.buyer_org_id, d.buyer_decision)) if dec == "pending"]
        if age >= esc_h and not d.escalated_at:
            d.escalated_at = now
            escalated += 1
        elif age >= remind_h and (not d.last_reminder_at or (now - d.last_reminder_at) > timedelta(hours=remind_h)):
            for org in silent:
                notify_org(db, org, "deal_approval_reminder", f"Deal {d.deal_no} is waiting for your approval")
            d.reminders_sent += 1
            d.last_reminder_at = now
            reminded += 1
    return {"reminded": reminded, "escalated": escalated}


def delivery_auto_accept(db: Session) -> dict:
    now = utcnow()
    n = 0
    for o in db.execute(select(Order).where(Order.status == "delivered", Order.delivery_window_ends < now)).scalars():
        o.status, o.accepted_at, o.auto_accepted = "accepted", now, True
        n += 1
    return {"auto_accepted": n}


def doc_expiry(db: Session) -> dict:
    """Remind 30/15/7 days before expiry; on expiry pause trading until a new document is approved."""
    today = date.today()
    days = get_setting(db, "doc_expiry_reminder_days")
    reminded = expired = 0
    for d in db.execute(select(Document).where(Document.status == "approved", Document.expiry_date.is_not(None))).scalars():
        left = (d.expiry_date - today).days
        sent = list(d.reminders_sent or [])
        if left < 0:
            d.status = "expired"
            expired += 1
            notify_org(db, d.org_id, "document_expired", f"Your {d.doc_type.replace('_', ' ')} has expired",
                       "Trading is paused until a new document is uploaded and approved.")
            for u in db.execute(select(User).where(User.org_id == d.org_id)).scalars():
                u.perm_version += 1
            continue
        due = [x for x in days if left <= x and x not in sent]
        if due:
            sent.append(max(due))
            d.reminders_sent = sent
            reminded += 1
            notify_org(db, d.org_id, "document_expiring", f"Your {d.doc_type.replace('_', ' ')} expires in {left} days")
    return {"reminded": reminded, "expired": expired}


def rule_at(db: Session, when: datetime) -> CommissionRule | None:
    return db.execute(select(CommissionRule).where(CommissionRule.status == "active", CommissionRule.effective_from <= when)
                      .order_by(CommissionRule.effective_from.desc()).limit(1)).scalar()


def commission_for(db: Session, order: Order, deal: Deal, rule: CommissionRule) -> list[tuple[uuid.UUID, float, float]]:
    """[(payer org, rate used, amount)] for one order under one rule."""
    item = db.get(MasterRecord, deal.item_id)
    rate = float(rule.rate)
    cat = (item.data or {}).get("category") if item else None
    payers = {"stockist": [(deal.stockist_org_id, 100.0)], "buyer": [(deal.buyer_org_id, 100.0)],
              "both": [(deal.stockist_org_id, 100 - float(rule.buyer_share_pct)), (deal.buyer_org_id, float(rule.buyer_share_pct))]}[rule.payer]
    out = []
    for org_id, share in payers:
        r = float((rule.company_overrides or {}).get(str(org_id), (rule.category_overrides or {}).get(cat, rate)))
        full = float(order.value) * r / 100 if rule.rate_type == "percent" else r
        out.append((org_id, r, round(full * share / 100, 2)))
    return out


def commission_accrue(db: Session) -> dict:
    """Earn commission at the trigger point set in the rule; reverse it on cancellation/return if the rule says so."""
    earned = reversed_ = 0
    triggers = {"order_confirmed": ("confirmed_at", ("confirmed", "paid", "dispatched", "delivered", "accepted", "disputed", "closed")),
                "delivery_accepted": ("accepted_at", ("accepted", "closed"))}
    have = {e.order_id for e in db.execute(select(CommissionEntry).where(CommissionEntry.kind == "earned")).scalars()}
    for o in db.execute(select(Order)).scalars():
        deal = db.get(Deal, o.deal_id)
        rule = rule_at(db, deal.agreed_at)
        if not rule:
            continue
        field, statuses = triggers[rule.trigger]
        if o.id not in have and o.status in statuses and getattr(o, field):
            for org_id, r, amt in commission_for(db, o, deal, rule):
                db.add(CommissionEntry(order_id=o.id, deal_id=deal.id, payer_org_id=org_id, rule_id=rule.id, kind="earned",
                                       base=o.value, rate_used=r, amount=amt))
                db.add(LedgerEntry(order_id=o.id, org_id=org_id, entry="commission", direction="dr", amount=amt,
                                   note=f"Commission ({rule.name})"))
                earned += 1
        if o.status == "cancelled" and rule.refund_on_cancel:
            entries = db.execute(select(CommissionEntry).where(CommissionEntry.order_id == o.id)).scalars().all()
            done = {e.reverses_id for e in entries if e.kind == "reversal"}
            for e in entries:
                if e.kind == "earned" and e.id not in done:
                    db.add(CommissionEntry(order_id=o.id, deal_id=e.deal_id, payer_org_id=e.payer_org_id, rule_id=e.rule_id,
                                           kind="reversal", base=e.base, rate_used=e.rate_used, amount=-float(e.amount), reverses_id=e.id))
                    reversed_ += 1
    return {"earned": earned, "reversed": reversed_}


JOBS = {
    "stock_cutoff": ("Daily stock cutoff", stock_cutoff),
    "quote_expiry": ("Quote and requirement expiry", quote_expiry),
    "approver_reminders": ("Approver reminders and escalation", approver_reminders),
    "delivery_auto_accept": ("Delivery auto-accept", delivery_auto_accept),
    "doc_expiry": ("Document expiry reminders", doc_expiry),
    "commission_accrue": ("Commission accrual", commission_accrue),
}


def run_job(name: str, trigger: str = "schedule", retry_of: uuid.UUID | None = None, attempt: int = 1) -> JobRun:
    if name not in JOBS:
        raise KeyError(name)
    with SessionLocal() as log:
        run = JobRun(job=name, status="running", trigger=trigger, attempt=attempt, retry_of=retry_of)
        log.add(run)
        log.commit()
        run_id = run.id
    with SessionLocal() as db:
        try:
            result = JOBS[name][1](db)
            _audit(db, name, result)
            db.commit()
            status, error = "succeeded", None
        except Exception as e:  # noqa: BLE001 — recorded for System health
            db.rollback()
            status, error, result = "failed", "".join(traceback.format_exception_only(type(e), e))[:2000], None
    with SessionLocal() as log:
        run = log.get(JobRun, run_id)
        run.status, run.result, run.error, run.finished_at = status, result, error, utcnow()
        log.commit()
        log.refresh(run)
        return run


if __name__ == "__main__":
    for job in (sys.argv[1:] or list(JOBS)):
        r = run_job(job, "manual")
        print(f"{job}: {r.status} {r.result or r.error}")

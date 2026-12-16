"""Background jobs (SECURITY_AND_DATA_DESIGN §10, control C08). Each run is recorded in job_runs so System
health can show running / failed / retried jobs and retry them.

    python -m app.jobs --due        what the server runs every minute (systemd timer steelx-jobs.timer):
                                    runs each job when its schedule says so, retries failures with a growing
                                    wait, and alerts all Super admins once a job has used all its attempts
    python -m app.jobs <job>        run one job now, e.g. python -m app.jobs approver_reminders

Only one --due pass runs at a time (PostgreSQL advisory lock), so overlapping timers are harmless.
"""
import sys
import traceback
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import audit
from app.admin_common import DEALS, PROFILE, alert_supers, get_setting, notify_org, order_link
from app.db import SessionLocal
from app.models import ActorType, User
from app.models_admin import (
    CommissionEntry, CommissionRule, Deal, Document, InboxItem, JobRun, LedgerEntry, MasterRecord, Order, Requirement, StockLine,
)
from app.models import OrgStatus, OrgType, Organisation
from app.security import utcnow
from app.trade_common import start_due_clock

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
                notify_org(db, org, "deal_approval_reminder", f"Deal {d.deal_no} is waiting for your approval", link=DEALS, perm="deal.approve")
            d.reminders_sent += 1
            d.last_reminder_at = now
            reminded += 1
    return {"reminded": reminded, "escalated": escalated}


def delivery_auto_accept(db: Session) -> dict:
    """The buyer stayed silent through the acceptance window: the delivery counts as accepted."""
    now = utcnow()
    n = 0
    for o in db.execute(select(Order).where(Order.status == "delivered", Order.delivery_window_ends < now)).scalars():
        o.status, o.accepted_at, o.auto_accepted = "accepted", now, True
        start_due_clock(o, now)
        for org in (o.buyer_org_id, o.stockist_org_id):
            notify_org(db, org, "delivery_auto_accepted", f"Order {o.order_no}: delivery accepted automatically",
                       "The acceptance window ended without a dispute.", channels=("in_app",), link=order_link(o.id), perm="order.view")
        n += 1
    return {"auto_accepted": n}


def delivery_window_reminder(db: Session) -> dict:
    """Tell the Buyer owner a few hours before a delivery is accepted automatically."""
    now = utcnow()
    ahead = timedelta(hours=float(get_setting(db, "delivery_window_reminder_hours")))
    n = 0
    for o in db.execute(select(Order).where(Order.status == "delivered", Order.window_reminded_at.is_(None),
                                            Order.delivery_window_ends > now, Order.delivery_window_ends <= now + ahead)).scalars():
        left = max(1, round((o.delivery_window_ends - now).total_seconds() / 3600))
        notify_org(db, o.buyer_org_id, "delivery_window_ending", f"Order {o.order_no}: accept or dispute within {left} h",
                   "After that the delivery counts as accepted.", link=order_link(o.id), perm="delivery.respond")
        o.window_reminded_at = now
        n += 1
    return {"reminded": n}


def stock_reminder(db: Session) -> dict:
    """Before the daily cutoff, remind stockists whose live lines aren't confirmed today (once a day per company)."""
    now_ist = datetime.now(IST)
    h, m = map(int, str(get_setting(db, "stock_cutoff_time")).split(":"))
    cutoff = datetime(now_ist.year, now_ist.month, now_ist.day, h, m, tzinfo=IST)
    lead = timedelta(minutes=float(get_setting(db, "stock_reminder_minutes")))
    if not (cutoff - lead <= now_ist < cutoff):
        return {"reminded": 0, "note": "Outside the reminder window"}
    start = datetime(now_ist.year, now_ist.month, now_ist.day, tzinfo=IST)
    stale = db.execute(select(StockLine.org_id, func.count()).join(Organisation, Organisation.id == StockLine.org_id)
                       .where(StockLine.status == "live", Organisation.status == OrgStatus.active, Organisation.org_type == OrgType.stockist,
                              func.coalesce(StockLine.qty_confirmed_at, StockLine.updated_at) < start)
                       .group_by(StockLine.org_id)).all()
    n = 0
    for org_id, lines in stale:
        told = db.scalar(select(func.count()).select_from(InboxItem).join(User, User.id == InboxItem.user_id)
                         .where(User.org_id == org_id, InboxItem.kind == "stock_reminder", InboxItem.created_at >= start))
        if told:
            continue
        notify_org(db, org_id, "stock_reminder", f"Confirm today's stock before {h:02d}:{m:02d}",
                   f"{lines} stock line{'s' if lines != 1 else ''} not confirmed today. Unconfirmed lines are hidden from buyers after the cutoff.",
                   link="/stockist/stock", perm="product.update")
        n += 1
    return {"reminded": n}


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
                       "Trading is paused until a new document is uploaded and approved.", link=PROFILE)
            for u in db.execute(select(User).where(User.org_id == d.org_id)).scalars():
                u.perm_version += 1
            continue
        due = [x for x in days if left <= x and x not in sent]
        if due:
            sent.append(max(due))
            d.reminders_sent = sent
            reminded += 1
            notify_org(db, d.org_id, "document_expiring", f"Your {d.doc_type.replace('_', ' ')} expires in {left} days", link=PROFILE)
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


def self_payments(db: Session) -> dict:
    """Pay-myself orders: cancel advance orders the buyer never paid (stock goes back), and tell both sides once
    when a pay-later order passes its due date unpaid."""
    from app.trade_common import release, terms_label

    now = utcnow()
    cancelled = reminded = 0
    from app.trade_common import paid_or_sent_ids, received_ids

    reported = paid_or_sent_ids()
    for o in db.execute(select(Order).where(Order.payment_mode == "self", Order.status == "awaiting_payment", Order.pay_due_at < now,
                                            Order.id.not_in(reported)).with_for_update(skip_locked=True)).scalars():
        o.status = "cancelled"
        release(db, db.get(Deal, o.deal_id))
        audit.record(db, "order.auto_cancel_unpaid", actor_type=ActorType.system_job, entity_type="order", entity_id=str(o.id),
                     meta={"order_no": o.order_no, "due_at": o.pay_due_at.isoformat()})
        for org in (o.buyer_org_id, o.stockist_org_id):
            notify_org(db, org, "order_cancelled", f"Order {o.order_no} cancelled: not paid in time",
                       "The advance payment wasn't reported by the deadline, so the held stock was released.", channels=("in_app",),
                       link=order_link(o.id), perm="order.view")
        cancelled += 1
    received = received_ids()
    for o in db.execute(select(Order).where(Order.payment_mode == "self", Order.pay_terms != "advance", Order.status != "cancelled",
                                            Order.pay_due_at < now, Order.pay_reminded_at.is_(None), Order.id.not_in(received))).scalars():
        o.pay_reminded_at = now
        notify_org(db, o.buyer_org_id, "payment_overdue", f"Order {o.order_no}: payment of ₹{float(o.value):,.0f} is due",
                   f"{terms_label(o.pay_terms, o.credit_days)}. Pay the stockist and mark it paid.", channels=("in_app",),
                   link=order_link(o.id), perm="deal.approve")
        notify_org(db, o.stockist_org_id, "payment_overdue", f"Order {o.order_no}: buyer's payment is due", None, channels=("in_app",),
                   link=order_link(o.id), perm="dispatch.manage")
        reminded += 1
    return {"cancelled_unpaid": cancelled, "overdue_reminders": reminded}


JOBS = {
    "stock_cutoff": ("Daily stock cutoff", stock_cutoff),
    "stock_reminder": ("Stock-update reminder before the cutoff", stock_reminder),
    "quote_expiry": ("Quote and requirement expiry", quote_expiry),
    "approver_reminders": ("Approver reminders and escalation", approver_reminders),
    "delivery_window_reminder": ("Delivery window ending reminder", delivery_window_reminder),
    "delivery_auto_accept": ("Delivery auto-accept", delivery_auto_accept),
    "self_payments": ("Pay-myself orders: unpaid cancel and due reminders", self_payments),
    "doc_expiry": ("Document expiry reminders", doc_expiry),
    "commission_accrue": ("Commission accrual", commission_accrue),
}

# How often each job runs on its own: minutes between runs, or a daily "HH:MM" (India time).
SCHEDULE: dict[str, int | str] = {
    "stock_cutoff": 15, "stock_reminder": 15, "quote_expiry": 15, "approver_reminders": 60,
    "delivery_window_reminder": 30, "delivery_auto_accept": 15, "self_payments": 30, "doc_expiry": "06:30", "commission_accrue": 60,
}
LOCK_KEY = 71300001  # PostgreSQL advisory lock: one --due pass at a time


def backoff(attempt: int) -> timedelta:
    """Wait before the next attempt: 5, 10, 20, 40 … minutes."""
    return timedelta(minutes=5 * 2 ** (attempt - 1))


def _due(job: str, last: JobRun | None, now: datetime) -> bool:
    every = SCHEDULE[job]
    if isinstance(every, int):
        return last is None or now - last.started_at >= timedelta(minutes=every)
    h, m = map(int, every.split(":"))
    ist = now.astimezone(IST)
    at = datetime(ist.year, ist.month, ist.day, h, m, tzinfo=IST)
    return ist >= at and (last is None or last.started_at < at)


def run_due(now: datetime | None = None) -> list[dict]:
    """One scheduler pass. Returns what it did (for the log)."""
    now = now or utcnow()
    done = []
    with SessionLocal() as lock:
        if not lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar():
            return [{"note": "another pass is running"}]
        try:
            max_attempts = int(get_setting(lock, "job_max_attempts"))
            for job in JOBS:
                last = lock.execute(select(JobRun).where(JobRun.job == job).order_by(JobRun.started_at.desc()).limit(1)).scalar()
                if last and last.status == "running" and now - last.started_at < timedelta(hours=1):
                    continue  # still going (or stuck for under an hour)
                if last and last.status == "failed":
                    if last.attempt < max_attempts:
                        if now - (last.finished_at or last.started_at) >= backoff(last.attempt):
                            r = run_job(job, "retry", retry_of=last.id, attempt=last.attempt + 1)
                            done.append({"job": job, "trigger": "retry", "attempt": r.attempt, "status": r.status})
                        continue
                    if not last.alerted:  # gave up: tell the Super admins once ("dead letter")
                        with SessionLocal() as db:
                            alert_supers(db, f"Background job failed {last.attempt} times: {JOBS[job][0]}",
                                         (last.error or "")[:300], "/admin/health", kind="job_failed")
                            db.get(JobRun, last.id).alerted = True
                            _audit(db, f"{job}.gave_up", {"attempts": last.attempt})
                            db.commit()
                        done.append({"job": job, "alerted": True})
                    if not _due(job, last, now):
                        continue
                elif not _due(job, last, now):
                    continue
                r = run_job(job, "schedule")
                done.append({"job": job, "trigger": "schedule", "status": r.status})
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
            lock.commit()
    return done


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
    if sys.argv[1:] == ["--due"]:
        for line in run_due():
            print(line)
        sys.exit(0)
    for job in (sys.argv[1:] or list(JOBS)):
        r = run_job(job, "manual")
        print(f"{job}: {r.status} {r.result or r.error}")

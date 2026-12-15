"""Scheduled background jobs (C08): schedule, retry with backoff, give-up alert, the new reminders, notification links."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app import jobs
from app.db import SessionLocal
from app.models import User
from app.models_admin import InboxItem, JobRun, Order, StockLine
from app.security import utcnow
from tests.test_stockist import set_setting

pytestmark = pytest.mark.usefixtures("demo")


def runs(job=None):
    with SessionLocal() as db:
        q = select(JobRun).order_by(JobRun.started_at)
        if job:
            q = q.where(JobRun.job == job)
        return db.execute(q).scalars().all()


def inbox(phone, kind):
    with SessionLocal() as db:
        u = db.execute(select(User).where(User.phone == phone)).scalar()
        return db.execute(select(InboxItem).where(InboxItem.user_id == u.id, InboxItem.kind == kind)).scalars().all()


def test_due_pass_runs_each_job_once_then_waits():
    first = jobs.run_due()
    interval_jobs = [j for j, every in jobs.SCHEDULE.items() if isinstance(every, int)]
    assert {d["job"] for d in first} >= set(interval_jobs)
    assert all(d["status"] == "succeeded" for d in first)
    assert jobs.run_due() == []  # nothing is due a minute later
    later = jobs.run_due(utcnow() + timedelta(minutes=16))
    assert {d["job"] for d in later} == {j for j, e in jobs.SCHEDULE.items() if isinstance(e, int) and e <= 15}


def test_daily_job_runs_once_after_its_time():
    ist = jobs.IST
    before = datetime(2026, 12, 15, 6, 0, tzinfo=ist)
    after = datetime(2026, 12, 15, 6, 31, tzinfo=ist)
    assert jobs._due("doc_expiry", None, after)
    assert not jobs._due("doc_expiry", None, before)

    class Last:
        started_at = after

    assert not jobs._due("doc_expiry", Last, after + timedelta(hours=5))
    assert jobs._due("doc_expiry", Last, after + timedelta(days=1))


def test_failed_job_retries_with_backoff_then_alerts_admins(monkeypatch):
    calls = []

    def boom(db):
        calls.append(1)
        raise RuntimeError("provider down")

    monkeypatch.setitem(jobs.JOBS, "quote_expiry", ("Quote and requirement expiry", boom))
    now = utcnow()
    jobs.run_due(now)
    assert runs("quote_expiry")[-1].status == "failed"
    jobs.run_due(now + timedelta(minutes=2))  # backoff 5 min not over
    assert len(calls) == 1
    jobs.run_due(now + timedelta(minutes=6))
    assert runs("quote_expiry")[-1].attempt == 2 and runs("quote_expiry")[-1].trigger == "retry"
    jobs.run_due(now + timedelta(minutes=30))
    assert runs("quote_expiry")[-1].attempt == 3
    out = jobs.run_due(now + timedelta(hours=2))  # 3 attempts used: alert, then a fresh scheduled try
    assert {"job": "quote_expiry", "alerted": True} in out
    assert runs("quote_expiry")[-2].alerted is True
    with SessionLocal() as db:
        assert db.execute(select(InboxItem).where(InboxItem.kind == "job_failed")).scalars().first()
    with SessionLocal() as db:
        told = len(db.execute(select(InboxItem).where(InboxItem.kind == "job_failed")).scalars().all())
    jobs.run_due(now + timedelta(hours=3))  # the fresh try failed once: retried later, no new alert yet
    with SessionLocal() as db:
        assert len(db.execute(select(InboxItem).where(InboxItem.kind == "job_failed")).scalars().all()) == told


def test_stock_reminder_once_a_day_to_people_who_update_stock():
    now = datetime.now(jobs.IST) + timedelta(minutes=30)
    set_setting("stock_cutoff_time", f"{now.hour:02d}:{now.minute:02d}")
    if now.date() != datetime.now(jobs.IST).date():
        pytest.skip("too close to midnight")
    with SessionLocal() as db:  # make a Mahalaxmi line stale
        s = db.execute(select(StockLine).where(StockLine.status == "live")).scalars().first()
        s.qty_confirmed_at = s.updated_at = utcnow() - timedelta(days=2)
        db.commit()
    with SessionLocal() as db:
        r = jobs.stock_reminder(db)
        db.commit()
    assert r["reminded"] >= 1
    with SessionLocal() as db:
        assert jobs.stock_reminder(db)["reminded"] == 0  # already told today
    items = [i for p in ("+919800000001", "+919800000002", "+919800000011") for i in inbox(p, "stock_reminder")]
    assert items and all(i.link == "/stockist/stock" for i in items)


def test_delivery_window_reminder_and_auto_accept_notify():
    with SessionLocal() as db:
        o = db.execute(select(Order).where(Order.order_no == "ORD-26-P203")).scalar()
        o.delivery_window_ends = utcnow() + timedelta(hours=3)
        oid = o.id
        db.commit()
    with SessionLocal() as db:
        assert jobs.delivery_window_reminder(db)["reminded"] >= 1  # other demo deliveries may be due too
        db.commit()
    with SessionLocal() as db:
        assert jobs.delivery_window_reminder(db)["reminded"] == 0
    owner = inbox("+919800000003", "delivery_window_ending")
    assert f"/buyer/orders?open={oid}" in [i.link for i in owner]
    assert not inbox("+919800000004", "delivery_window_ending")  # the Purchase manager can't accept, so isn't told
    with SessionLocal() as db:
        db.get(Order, oid).delivery_window_ends = utcnow() - timedelta(minutes=1)
        db.commit()
    with SessionLocal() as db:
        assert jobs.delivery_auto_accept(db)["auto_accepted"] >= 1
        db.commit()
    assert inbox("+919800000004", "delivery_auto_accepted")  # order.view: both buyer people
    assert inbox("+919800000011", "delivery_auto_accepted")  # stockist owner


def test_buyer_notifications_link_and_respect_permissions():
    from tests.test_buyer import BALAJI, company, one, post
    from app.models_admin import Deal

    d = one(Deal, deal_no="DEAL-P001")
    st = company(BALAJI)
    assert post(st, f"/api/v1/stockist/deals/{d.id}/approve").status_code == 200
    owner = inbox("+919800000003", "deal_approval")
    assert owner and owner[-1].link == "/buyer/deals"
    assert not [i for i in inbox("+919800000004", "deal_approval") if "approved by the stockist" in i.title]


# ---------------------------------------------------------------- stock movements (C10)

def test_every_quantity_change_is_a_movement_and_append_only():
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    from app.models_admin import StockMovement

    from sqlalchemy import func

    with SessionLocal() as db:  # every line has at least its first movement (opening balance or new line)
        assert db.scalar(select(func.count(func.distinct(StockMovement.stock_line_id)))) == db.scalar(select(func.count()).select_from(StockLine))
    with SessionLocal() as db:
        s = db.execute(select(StockLine).where(StockLine.status == "live")).scalars().first()
        sid, before = s.id, float(s.qty_mt)
        db.execute(text("SELECT set_config('steelx.move', 'test_adjust', true)"))
        s.qty_mt = before + 7
        db.commit()
    with SessionLocal() as db:
        mv = db.execute(select(StockMovement).where(StockMovement.stock_line_id == sid).order_by(StockMovement.at.desc())).scalars().first()
        assert mv.reason == "test_adjust" and float(mv.delta) == 7 and float(mv.new_qty) == before + 7
        with pytest.raises(DBAPIError):
            db.execute(text("UPDATE stock_movements SET delta = 0 WHERE id = :i"), {"i": mv.id})
            db.commit()


def test_dispatch_is_recorded_as_a_movement():
    from app.models_admin import StockMovement
    from tests.test_stockist import ADMIN, _files, company, csrf

    a = company(ADMIN)
    with SessionLocal() as db:
        o = db.execute(select(Order).where(Order.order_no == "ORD-26-M102")).scalar()
    r = a.post(f"/api/v1/stockist/orders/{o.id}/dispatch", data={"qty_mt": "5", "vehicle_no": "MH46AB1234"}, files=_files(), headers=csrf(a))
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        mv = db.execute(select(StockMovement).where(StockMovement.reason == "dispatch")).scalars().all()
    assert mv and mv[-1].ref == "ORD-26-M102" and float(mv[-1].delta) == -5 and mv[-1].actor is not None


# ---------------------------------------------------------------- row-level security (C06)

def test_rls_hides_other_companies_rows():
    from sqlalchemy import func, text

    from app.db import set_company_context
    from app.models import Organisation
    from app.models_admin import Deal, Enquiry

    with SessionLocal() as db:
        if db.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")).scalar():
            pytest.skip("superusers bypass RLS; run the suite as the app's own role (see README)")
        patel = db.execute(select(Organisation).where(Organisation.legal_name.ilike("Patel%"))).scalar()
        konkan = db.execute(select(Organisation).where(Organisation.legal_name.ilike("Konkan%"))).scalar()
        all_orders = db.scalar(select(func.count()).select_from(Order))
    with SessionLocal() as db:
        set_company_context(db, konkan.id, None)
        assert db.scalar(select(func.count()).select_from(Order).where(Order.buyer_org_id == patel.id)) == 0
        assert db.scalar(select(func.count()).select_from(Enquiry).where(Enquiry.buyer_org_id == patel.id)) == 0
        assert db.scalar(select(func.count()).select_from(Order)) < all_orders
        db.rollback()  # context survives a new transaction
        assert db.scalar(select(func.count()).select_from(Deal).where(Deal.buyer_org_id == patel.id)) == 0
        with pytest.raises(Exception):  # can't write a row for another company either
            db.add(Enquiry(enquiry_no="ENQ-HACK", buyer_org_id=patel.id, kind="post", status="draft", lines=[]))
            db.flush()
    with SessionLocal() as db:
        set_company_context(db, patel.id, None)
        assert db.scalar(select(func.count()).select_from(Order).where(Order.buyer_org_id == patel.id)) > 0

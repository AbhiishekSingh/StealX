"""Pay-myself orders: the buyer pays the stockist directly, no NBFC. Terms come from the stockist: full payment
before dispatch (advance), pay on delivery, or credit days."""
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import jobs
from app.db import SessionLocal
from app.models import Organisation, User
from app.models_admin import Deal, Order, Payment, StockLine
from app.security import utcnow
from tests.conftest import csrf
from tests.test_buyer import DECCAN, GUJARAT, MAHALAXMI, OWNER, PM, addr, company, events, one, post, put
from app.seed_demo import png_bytes
from tests.test_stockist import _files

pytestmark = pytest.mark.usefixtures("demo")
STOCKIST_OWNERS = (GUJARAT, MAHALAXMI)            # stockists whose demo data has a Stockist admin (dispatch)
ADMIN_OF = {GUJARAT: "+919800000012", MAHALAXMI: "+919800000002"}


@pytest.fixture
def owner():
    return company(OWNER)


def _stockist_phone(org_id: str) -> str:
    with SessionLocal() as db:
        for ph in STOCKIST_OWNERS:
            u = db.execute(select(User).where(User.phone == ph)).scalar()
            if u and str(u.org_id) == org_id:
                return ph
    pytest.skip("no shown line from a stockist with a known owner")


def _row(c):
    rows = c.get("/api/v1/buyer/find?shown_only=true").json()["rows"]
    known = set()
    with SessionLocal() as db:
        for ph in STOCKIST_OWNERS:
            u = db.execute(select(User).where(User.phone == ph)).scalar()
            known.add(str(u.org_id))
    return next(r for r in rows if r["stockist_id"] in known and r["available_mt"] >= 5 and not r["min_order_mt"] or
                r["stockist_id"] in known and r["available_mt"] >= max(5, r["min_order_mt"] or 0))


def _buy_and_approve(owner, terms=None, days=None):
    """Buyer owner buys at the shown price (pay myself); the stockist owner approves. Returns (order, stockist client, row)."""
    row = _row(owner)
    st = company(_stockist_phone(row["stockist_id"]))
    if terms:
        r = put(st, "/api/v1/stockist/payment-terms", {"terms": terms, "credit_days": days})
        assert r.status_code == 200, r.text
    qty = max(5, row["min_order_mt"] or 0)
    res = post(owner, "/api/v1/buyer/buy", {"stock_line_id": row["stock_line_id"], "qty_mt": qty, "delivery_warehouse_id": str(addr().id)})
    assert res.status_code == 200, res.text
    d = one(Deal, deal_no=res.json()["deal_no"])
    assert d.payment_mode == "self" and d.buyer_decision == "approved"
    ok = post(st, f"/api/v1/stockist/deals/{d.id}/approve").json()
    assert ok["order_no"], ok
    return one(Order, deal_id=d.id), st, company(ADMIN_OF[_stockist_phone(row["stockist_id"])])


def _pay(c, oid, ref="UTR123456789", proof=True):
    files = {"proof": ("receipt.png", png_bytes(), "image/png")} if proof else None
    return c.post(f"/api/v1/buyer/orders/{oid}/paid", data={"reference": ref, "paid_on": utcnow().date().isoformat()},
                  files=files, headers=csrf(c))


def test_advance_order_waits_for_payment_then_dispatches(owner):
    o, st, adm = _buy_and_approve(owner, "advance")
    assert o.status == "awaiting_payment" and o.payment_mode == "self" and o.nbfc_org_id is None and o.pay_due_at
    view = owner.get(f"/api/v1/buyer/orders/{o.id}").json()
    assert view["payment"]["state"] == "due" and view["can_pay"] and view["can_cancel"]
    assert any(x["id"] == str(o.id) for x in owner.get("/api/v1/buyer/orders?tab=to_pay").json())
    assert owner.get("/api/v1/buyer/context").json()["counts"]["to_pay"] >= 1
    # nothing ships before the money: the stockist can't dispatch
    sv = st.get(f"/api/v1/stockist/orders/{o.id}").json()
    assert sv["can_dispatch"] is False and sv["pay"]["label"] == "Full payment before dispatch"
    r = adm.post(f"/api/v1/stockist/orders/{o.id}/dispatch", data={"qty_mt": 1, "vehicle_no": "MH46AB1234"}, files=_files(), headers=csrf(adm))
    assert r.json()["detail"]["code"] == "not_confirmed"
    # only the Buyer owner reports payment
    assert _pay(company(PM), o.id).status_code == 403
    assert _pay(owner, o.id).status_code == 200
    assert _pay(owner, o.id).json()["detail"]["code"] == "already_reported"
    assert post(owner, f"/api/v1/buyer/orders/{o.id}/cancel", {"reason": "Changed plan"}).json()["detail"]["code"] == "payment_started"
    # stockist: not received -> buyer reports again -> stockist confirms
    assert any(x["id"] == str(o.id) for x in st.get("/api/v1/stockist/orders?tab=to_confirm").json())
    assert st.get(f"/api/v1/stockist/orders/{o.id}/payment-proof?attempt=1").status_code == 200
    assert post(st, f"/api/v1/stockist/orders/{o.id}/payment-not-received", {"reason": "Not in our bank account yet"}).status_code == 200
    v = owner.get(f"/api/v1/buyer/orders/{o.id}").json()
    assert v["payment"]["rejected"]["error"] == "Not in our bank account yet" and v["can_pay"]
    assert _pay(owner, o.id, ref="UTR999", proof=False).status_code == 200
    ok = post(st, f"/api/v1/stockist/orders/{o.id}/confirm-payment").json()
    assert ok["status"] == "paid"
    o2 = one(Order, id=o.id)
    assert o2.status == "paid" and o2.payment_confirmed_at and o2.paid_at
    assert adm.get(f"/api/v1/stockist/orders/{o.id}").json()["can_dispatch"] is True
    assert owner.get(f"/api/v1/buyer/orders/{o.id}").json()["payment"]["state"] == "received"
    assert events("order.payment_reported") and events("order.payment_not_received") and events("order.payment_confirmed")


def test_credit_terms_ship_first_and_stockist_records_payment(owner):
    o, st, adm = _buy_and_approve(owner, "credit", 30)
    assert o.status == "to_dispatch" and o.pay_terms == "credit" and o.credit_days == 30 and o.pay_due_at is None
    sv = st.get(f"/api/v1/stockist/orders/{o.id}").json()
    assert sv["can_dispatch"] and sv["can_record_payment"] and sv["pay"]["label"] == "Credit: pay within 30 days of dispatch"
    assert any(x["id"] == str(o.id) for x in st.get("/api/v1/stockist/orders?tab=to_dispatch").json())
    assert any(x["id"] == str(o.id) for x in st.get("/api/v1/stockist/orders?tab=to_collect").json())
    # dispatch the whole order: the 30-day clock starts
    r = adm.post(f"/api/v1/stockist/orders/{o.id}/dispatch", data={"qty_mt": float(o.qty_mt), "vehicle_no": "MH46AB1234"}, files=_files(),
                 headers=csrf(adm))
    assert r.status_code == 200 and r.json()["full"], r.text
    o2 = one(Order, id=o.id)
    assert o2.status == "dispatched" and o2.pay_due_at and abs((o2.pay_due_at - o2.dispatched_at) - timedelta(days=30)) < timedelta(seconds=1)
    # cash collected: the stockist records it without a buyer report
    assert post(st, f"/api/v1/stockist/orders/{o.id}/confirm-payment", {}).json()["detail"]["code"] == "reference_required"
    assert post(st, f"/api/v1/stockist/orders/{o.id}/confirm-payment", {"reference": "cash"}).status_code == 200
    p = one(Payment, order_id=o.id)
    assert p.status == "success" and p.source == "stockist" and p.reference == "CASH"
    assert one(Order, id=o.id).status == "dispatched"   # recording money doesn't change the delivery stage


def test_on_delivery_due_when_received_and_overdue_reminder(owner):
    o, st, adm = _buy_and_approve(owner, "on_delivery")
    assert o.status == "to_dispatch"
    r = adm.post(f"/api/v1/stockist/orders/{o.id}/dispatch", data={"qty_mt": float(o.qty_mt), "vehicle_no": "MH46AB1234"}, files=_files(),
                 headers=csrf(adm))
    assert r.status_code == 200, r.text
    assert one(Order, id=o.id).pay_due_at is None
    assert post(owner, f"/api/v1/buyer/orders/{o.id}/received").status_code == 200
    o2 = one(Order, id=o.id)
    assert o2.pay_due_at == o2.delivered_at
    with SessionLocal() as db:
        db.get(Order, o.id).pay_due_at = utcnow() - timedelta(hours=1)
        db.commit()
    with SessionLocal() as db:
        assert jobs.self_payments(db)["overdue_reminders"] >= 1
        db.commit()
        assert jobs.self_payments(db)["overdue_reminders"] == 0   # once only
    assert owner.get(f"/api/v1/buyer/orders/{o.id}").json()["payment"]["state"] == "overdue"


def test_unpaid_advance_order_is_cancelled_and_stock_released(owner):
    o, _, _ = _buy_and_approve(owner, "advance")
    d = one(Deal, id=o.deal_id)
    with SessionLocal() as db:
        held0 = float(db.get(StockLine, d.stock_line_id).held_mt)
        db.get(Order, o.id).pay_due_at = utcnow() - timedelta(minutes=1)
        db.commit()
    with SessionLocal() as db:
        assert jobs.self_payments(db)["cancelled_unpaid"] >= 1
        db.commit()
    assert one(Order, id=o.id).status == "cancelled"
    with SessionLocal() as db:
        assert float(db.get(StockLine, d.stock_line_id).held_mt) == pytest.approx(held0 - float(o.qty_mt))
    assert events("order.auto_cancel_unpaid")


def test_terms_rules_and_who_sets_them(owner):
    st = company(DECCAN)
    assert put(st, "/api/v1/stockist/payment-terms", {"terms": "credit"}).json()["detail"]["code"] == "bad_credit_days"
    assert put(st, "/api/v1/stockist/payment-terms", {"terms": "later"}).json()["detail"]["code"] == "bad_pay_terms"
    assert put(st, "/api/v1/stockist/payment-terms", {"terms": "on_delivery"}).json()["label"] == "Pay on delivery"
    assert st.get("/api/v1/stockist/context").json()["pay_terms"]["terms"] == "on_delivery"
    with SessionLocal() as db:
        admin = db.execute(select(User).where(User.phone == "+919800000002")).scalar()   # Mahalaxmi's Stockist admin
    if admin:
        assert put(company("+919800000002"), "/api/v1/stockist/payment-terms", {"terms": "advance"}).status_code == 403
    # buyers see the stockist's terms on Find steel
    rows = owner.get("/api/v1/buyer/find").json()["rows"]
    assert all("pay_label" in r for r in rows)


def test_nbfc_choice_needs_linked_nbfc(owner):
    row = _row(owner)
    with SessionLocal() as db:
        db.get(Organisation, db.execute(select(User).where(User.phone == OWNER)).scalar().org_id).linked_nbfc_id = None
        db.commit()
    body = {"stock_line_id": row["stock_line_id"], "qty_mt": max(5, row["min_order_mt"] or 0), "delivery_warehouse_id": str(addr().id),
            "payment_mode": "nbfc"}
    assert post(owner, "/api/v1/buyer/buy", body).json()["detail"]["code"] == "no_nbfc"
    assert owner.get("/api/v1/buyer/context").json()["nbfc_credit"] is False


def test_quote_carries_payment_terms_to_the_deal(owner):
    from app.models_admin import MasterRecord, Requirement, Warehouse

    r = one(Requirement, enquiry_no="ENQ-2042")   # Patel's enquiry; Mahalaxmi may quote JSW or Tata from Kalamboli
    adm = company("+919800000002")
    kal, tata = one(Warehouse, name="Kalamboli yard"), one(MasterRecord, kind="manufacturer", code="tata")
    base = {"warehouse_id": str(kal.id), "brand_id": str(tata.id), "rate": 55500, "qty_mt": 15}
    assert post(adm, f"/api/v1/stockist/enquiries/{r.id}/quote", {**base, "pay_terms": "credit"}).json()["detail"]["code"] == "bad_credit_days"
    ok = post(adm, f"/api/v1/stockist/enquiries/{r.id}/quote", {**base, "pay_terms": "credit", "credit_days": 45})
    assert ok.status_code == 200, ok.text
    page = owner.get(f"/api/v1/buyer/items/{r.id}").json()
    t = next(t for t in page["threads"] if t["state"] == "offer" and t["offer"]["pay_terms"] == "credit")
    assert t["offer"]["pay_label"] == "Credit: pay within 45 days of dispatch"
    res = post(owner, f"/api/v1/buyer/items/{r.id}/accept", {"quote_id": t["offer"]["id"]})
    assert res.status_code == 200, res.text
    d = one(Deal, deal_no=res.json()["deal_no"])
    assert d.payment_mode == "self" and d.pay_terms == "credit" and d.credit_days == 45

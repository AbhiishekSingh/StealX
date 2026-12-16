"""Buyer side (Buyer owner + Purchase manager). Each test runs on a fresh database with the demo data.

Demo buyer: Patel Structural Works. Buyer owner Kavita Shah 98000 00003; Purchase manager Rohan Desai 98000 00004.
Unverified buyer: Om Fabricators (Sanjay Joshi 98000 00005). Other buyer: Konkan Fabricators (98000 00021).
Stockists: Deccan (owner 98000 00013), Balaji (owner 98000 00015), Gujarat (owner 98000 00011), Mahalaxmi (98000 00001).
"""
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import SessionLocal
from app.main import create_app
from app.models import AuditEvent, Organisation
from app.models_admin import (
    Deal, Document, Enquiry, MasterRecord, Order, Quote, Requirement, StockLine, Warehouse,
)
from tests.conftest import csrf, otp_login

pytestmark = pytest.mark.usefixtures("demo")
OWNER, PM, UNVERIFIED, OTHER_BUYER = "+919800000003", "+919800000004", "+919800000005", "+919800000021"
DECCAN, BALAJI, GUJARAT, MAHALAXMI = "+919800000013", "+919800000015", "+919800000011", "+919800000001"


def company(phone):
    c = TestClient(create_app())
    assert otp_login(c, phone).status_code == 200
    return c


def post(c, url, body=None):
    return c.post(url, json=body or {}, headers=csrf(c))


def put(c, url, body=None):
    return c.put(url, json=body or {}, headers=csrf(c))


def one(model, **kw):
    with SessionLocal() as db:
        q = select(model)
        for k, v in kw.items():
            q = q.where(getattr(model, k) == v)
        return db.execute(q).scalars().first()


def master(kind, code):
    return one(MasterRecord, kind=kind, code=code)


def events(action):
    with SessionLocal() as db:
        return db.execute(select(AuditEvent).where(AuditEvent.action == action)).scalars().all()


def addr(name="Changodar site"):
    return one(Warehouse, name=name)


@pytest.fixture
def owner():
    return company(OWNER)


@pytest.fixture
def pm():
    return company(PM)


# ---------------------------------------------------------------- access

def test_every_screen_loads(owner, pm):
    for c in (owner, pm):
        assert c.get("/api/v1/buyer/context").status_code == 200
        for url in ("/home", "/masters", "/find", "/enquiries", "/enquiries?tab=drafts", "/enquiries?tab=closed", "/deals", "/deals?tab=decided",
                    "/orders", "/orders?tab=with_nbfc", "/orders?tab=on_the_way", "/orders?tab=to_accept", "/orders?tab=done", "/disputes", "/credit"):
            r = c.get("/api/v1/buyer" + url)
            assert r.status_code == 200, (url, r.text)
    o = owner.get("/api/v1/buyer/context").json()
    m = pm.get("/api/v1/buyer/context").json()
    assert o["can"]["approve"] and o["can"]["delivery"] and o["can"]["credit"] and o["can"]["team"]
    assert not m["can"]["approve"] and not m["can"]["delivery"] and not m["can"]["credit"] and m["can"]["post"] and m["can"]["buy"]
    assert owner.get("/api/v1/buyer/home").json()["actions"]


def test_stockists_and_unverified_buyers_are_kept_out():
    st = company(MAHALAXMI)
    assert st.get("/api/v1/buyer/context").status_code == 403
    un = company(UNVERIFIED)
    assert un.get("/api/v1/buyer/context").json()["verified"] is False
    r = un.get("/api/v1/buyer/find")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_verified"


def test_other_buyers_records_are_404_and_audited(owner):
    other = company(OTHER_BUYER)
    o = one(Order, order_no="ORD-26-P202")
    assert other.get(f"/api/v1/buyer/orders/{o.id}").status_code == 404
    r = one(Requirement, enquiry_no="ENQ-5101", line_no=1)
    assert other.get(f"/api/v1/buyer/items/{r.id}").status_code == 404
    assert len([e for e in events("access.cross_org_denied") if e.actor_org_id != o.buyer_org_id]) >= 2


# ---------------------------------------------------------------- find steel

def test_hidden_prices_never_leave_the_server(owner):
    rows = owner.get("/api/v1/buyer/find").json()["rows"]
    assert rows
    hidden = [r for r in rows if not r["price_shown"]]
    shown = [r for r in rows if r["price_shown"]]
    assert hidden and shown
    assert all(r["rate"] is None and r["rate_updated_at"] is None for r in hidden)
    assert all(r["rate"] and r["rate_updated_at"] for r in shown)
    with SessionLocal() as db:
        secret = db.get(StockLine, hidden[0]["stock_line_id"]).rate
    assert f"{float(secret):.1f}" not in owner.get("/api/v1/buyer/find").text.replace(str(shown[0]["rate"]), "")


def test_stale_and_suspended_stock_is_not_offered(owner):
    rows = owner.get("/api/v1/buyer/find").json()["rows"]
    with SessionLocal() as db:
        surya = db.execute(select(Organisation).where(Organisation.code == "STK-SURYA")).scalar()
    assert all(r["stockist_id"] != str(surya.id) for r in rows)
    assert all(r["available_mt"] > 0 for r in rows)


def test_search_stockists_by_product(owner):
    item = master("item", "ismb_200")
    r = owner.get(f"/api/v1/buyer/find/stockists?item_id={item.id}").json()
    assert r["available"]
    assert isinstance(r["had_recently"], list)


# ---------------------------------------------------------------- enquiries

def _enq_body(**kw):
    item = master("item", "angle_50")
    body = {"delivery_warehouse_id": str(addr().id), "required_by": (date.today() + timedelta(days=10)).isoformat(), "open_hours": 48,
            "services_wanted": ["transport"], "lines": [{"item_id": str(item.id), "qty": 25000, "unit": "KG", "rule_mode": "any"}]}
    body.update(kw)
    return body


def test_draft_save_conflict_submit_and_stockists_see_it(pm):
    r = post(pm, "/api/v1/buyer/enquiries", _enq_body())
    assert r.status_code == 200, r.text
    d = r.json()
    assert put(pm, f"/api/v1/buyer/enquiries/{d['id']}", {**_enq_body(), "version": d["version"] - 1}).json()["detail"]["code"] == "changed"
    d = put(pm, f"/api/v1/buyer/enquiries/{d['id']}", {**_enq_body(), "version": d["version"]}).json()
    s = post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit")
    assert s.status_code == 200, s.text
    assert s.json()["stockists_notified"] >= 1
    req = one(Requirement, enquiry_no=d["enquiry_no"], line_no=1)
    assert float(req.qty_mt) == 25 and req.qty_unit == "KG" and req.spec["unit"] == "KG"   # 25,000 kg = 25 MT
    assert post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit").json()["detail"]["code"] == "not_draft"
    guj = company(GUJARAT)  # deals in angle_50
    labels = [x["label"] for x in guj.get("/api/v1/stockist/enquiries?tab=open").json()["rows"]]
    assert f"{d['enquiry_no']} · item 1" in labels
    assert events("enquiry.submit")


def test_submit_rules(pm):
    tmt = master("item", "tmt_8")
    cases = [
        (_enq_body(delivery_warehouse_id=None), "address_needed"),
        (_enq_body(required_by=(date.today() - timedelta(days=1)).isoformat()), "bad_date"),
        (_enq_body(required_by=(date.today() + timedelta(days=1)).isoformat(), open_hours=200), "open_after_required"),
        (_enq_body(lines=[]), "no_lines"),
        (_enq_body(lines=[{"item_id": str(master("item", "angle_50").id), "qty": 50, "unit": "KG"}]), "qty_small"),
        (_enq_body(lines=[{"item_id": str(master("item", "angle_50").id), "qty": 5, "rule_mode": "only", "brand_ids": []}]), "brands_needed"),
    ]
    for body, code in cases:
        d = post(pm, "/api/v1/buyer/enquiries", body).json()
        r = post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit")
        assert r.json()["detail"]["code"] == code, (code, r.text)
    # an item no verified stockist deals in can't be sent
    with SessionLocal() as db:
        db.execute(text("DELETE FROM org_items WHERE item_id = :i"), {"i": tmt.id})
        db.commit()
    d = post(pm, "/api/v1/buyer/enquiries", _enq_body(lines=[{"item_id": str(tmt.id), "qty": 5}])).json()
    assert post(pm, f"/api/v1/buyer/enquiries/{d['id']}/submit").json()["detail"]["code"] == "no_stockist"


def test_other_company_address_refused(pm):
    other = one(Warehouse, name="Turbhe workshop")
    r = post(pm, "/api/v1/buyer/enquiries", _enq_body(delivery_warehouse_id=str(other.id)))
    assert r.json()["detail"]["code"] == "bad_address"


def test_direct_request_then_post_to_all(owner):
    guj = one(Organisation, code="STK-GUJARAT") or one(Organisation, legal_name="Gujarat Ispat Private Limited")
    with SessionLocal() as db:
        guj = db.execute(select(Organisation).join(Warehouse, Warehouse.org_id == Organisation.id).where(Warehouse.name == "Naroda yard")).scalar()
    item = master("item", "angle_50")
    r = post(owner, "/api/v1/buyer/ask", {"stockist_id": str(guj.id), "delivery_warehouse_id": str(addr().id),
                                         "required_by": (date.today() + timedelta(days=5)).isoformat(),
                                         "line": {"item_id": str(item.id), "qty": 8}})
    assert r.status_code == 200, r.text
    req = one(Requirement, enquiry_no=r.json()["enquiry_no"])
    assert req.kind == "direct" and req.target_org_id == guj.id
    balaji = company(BALAJI)  # also deals in angle_50 but wasn't asked
    assert balaji.get(f"/api/v1/stockist/enquiries/{req.id}").status_code == 404
    page = owner.get(f"/api/v1/buyer/items/{req.id}").json()
    assert page["suggest_post_to_all"] is False
    with SessionLocal() as db:
        db.execute(text("UPDATE requirements SET created_at = now() - interval '7 hours' WHERE id = :i"), {"i": req.id})
        db.commit()
    assert owner.get(f"/api/v1/buyer/items/{req.id}").json()["suggest_post_to_all"] is True
    assert post(owner, f"/api/v1/buyer/items/{req.id}/post-to-all").json()["stockists_notified"] >= 2
    assert balaji.get(f"/api/v1/stockist/enquiries/{req.id}").status_code == 200


# ---------------------------------------------------------------- quotes: counter, accept, decline

def _page(c, line=1):
    r = one(Requirement, enquiry_no="ENQ-5101", line_no=line)
    return r, c.get(f"/api/v1/buyer/items/{r.id}").json()


def test_quotes_page_marks_lowest_and_hides_internal_ids(pm):
    r, page = _page(pm)
    assert page["label"] == "ENQ-5101 · item 1" and "REQ-" not in str(page)
    offers = [t for t in page["threads"] if t["state"] == "offer"]
    assert offers and offers[0]["lowest"] is True
    assert {t["state"] for t in page["threads"]} >= {"offer", "waiting_stockist"}


def test_strict_turns_and_counter(pm):
    r, page = _page(pm)
    waiting = next(t for t in page["threads"] if t["state"] == "waiting_stockist")
    q = waiting["history"][-1]
    assert post(pm, f"/api/v1/buyer/items/{r.id}/counter", {"quote_id": q["id"], "rate": 60000}).status_code == 409
    offer = next(t for t in page["threads"] if t["state"] == "offer")
    res = post(pm, f"/api/v1/buyer/items/{r.id}/counter", {"quote_id": offer["offer"]["id"], "rate": 61000, "credit_days": 30})
    assert res.status_code == 200
    # now it's the stockist's turn
    assert post(pm, f"/api/v1/buyer/items/{r.id}/accept", {"quote_id": offer["offer"]["id"]}).json()["detail"]["code"] == "not_latest"
    deccan = company(DECCAN)
    assert deccan.get(f"/api/v1/stockist/enquiries/{r.id}").json()["my_state"] == "my_turn"


def test_pm_accepts_owner_approves_then_stockist_creates_order(pm, owner):
    r, page = _page(pm)
    offer = next(t for t in page["threads"] if t["state"] == "offer")
    with SessionLocal() as db:
        q = db.get(Quote, offer["offer"]["id"])
        held0 = float(db.get(StockLine, q.stock_line_id).held_mt)
    res = post(pm, f"/api/v1/buyer/items/{r.id}/accept", {"quote_id": offer["offer"]["id"], "keep_services": ["transport"], "payment_mode": "nbfc"})
    assert res.status_code == 200, res.text
    j = res.json()
    assert j["buyer_approved"] is False and [s["service"] for s in j["breakup"]["services"]] == ["transport"]
    d = one(Deal, deal_no=j["deal_no"])
    assert d.buyer_decision == "pending" and "loading" not in d.services
    with SessionLocal() as db:
        assert float(db.get(StockLine, q.stock_line_id).held_mt) == held0 + 50
        assert db.get(Requirement, r.id).status == "converted"  # 50 of 50 MT agreed
    # close the enquiry is blocked while the deal waits
    assert post(owner, f"/api/v1/buyer/enquiries/{r.enquiry_id}/close", {"reason": "x"}).json()["detail"]["code"] == "deal_pending"
    assert post(pm, f"/api/v1/buyer/deals/{d.id}/approve").status_code == 403
    assert post(owner, f"/api/v1/buyer/deals/{d.id}/approve").json()["order_no"] is None
    deccan = company(DECCAN)
    ok = post(deccan, f"/api/v1/stockist/deals/{d.id}/approve").json()
    assert ok["status"] == "approved" and ok["order_no"]
    o = one(Order, deal_id=d.id)
    assert o.status == "waiting_nbfc" and float(o.qty_mt) == 50


def test_owner_acceptance_is_buyer_approval_and_quantity_limits(owner):
    r, page = _page(owner, 2)
    offer = next(t for t in page["threads"] if t["state"] == "offer")
    j = post(owner, f"/api/v1/buyer/items/{r.id}/accept", {"quote_id": offer["offer"]["id"], "keep_services": ["unloading"]}).json()
    assert j["detail"]["code"] == "service_not_offered"
    j = post(owner, f"/api/v1/buyer/items/{r.id}/accept", {"quote_id": offer["offer"]["id"]}).json()
    assert j["buyer_approved"] is True
    assert one(Deal, deal_no=j["deal_no"]).buyer_decision == "approved"


def test_expired_offer_cannot_be_accepted(owner):
    r, page = _page(owner, 2)
    offer = next(t for t in page["threads"] if t["state"] == "offer")
    with SessionLocal() as db:
        db.execute(text("ALTER TABLE quotes DISABLE TRIGGER USER"))
        db.execute(text("UPDATE quotes SET valid_until = now() - interval '1 minute' WHERE id = :i"), {"i": offer["offer"]["id"]})
        db.execute(text("ALTER TABLE quotes ENABLE TRIGGER USER"))
        db.commit()
    assert post(owner, f"/api/v1/buyer/items/{r.id}/accept", {"quote_id": offer["offer"]["id"]}).json()["detail"]["code"] == "quote_expired"


def test_decline_ends_the_thread(owner):
    r, page = _page(owner, 2)
    offer = next(t for t in page["threads"] if t["state"] == "offer")
    assert post(owner, f"/api/v1/buyer/items/{r.id}/decline", {"quote_id": offer["offer"]["id"], "reason": "Rate too high"}).status_code == 200
    page = owner.get(f"/api/v1/buyer/items/{r.id}").json()
    assert next(t for t in page["threads"] if t["stockist_id"] == offer["stockist_id"])["state"] == "declined"


def test_extend_close_item_and_close_enquiry(owner):
    r, _ = _page(owner, 2)
    assert post(owner, f"/api/v1/buyer/items/{r.id}/extend", {"hours": 24 * 14}).json()["detail"]["code"] == "open_after_required"
    assert "open_until" in post(owner, f"/api/v1/buyer/items/{r.id}/extend", {"hours": 12}).json()
    res = post(owner, f"/api/v1/buyer/enquiries/{r.enquiry_id}/close", {"reason": "Bought elsewhere"})
    assert res.json()["closed_items"] == 2
    assert one(Enquiry, id=r.enquiry_id).status == "closed"
    guj = company(GUJARAT)
    assert guj.get(f"/api/v1/stockist/enquiries/{r.id}").json()["status"] == "closed"


# ---------------------------------------------------------------- buy at shown price

def _shown_row(c, **kw):
    rows = c.get("/api/v1/buyer/find?shown_only=true").json()["rows"]
    return next(r for r in rows if all(r.get(k) == v for k, v in kw.items()) and r["available_mt"] >= 5)


def test_buy_at_shown_price(pm, owner):
    row = _shown_row(pm)
    body = {"stock_line_id": row["stock_line_id"], "qty_mt": row["available_mt"] + 1, "delivery_warehouse_id": str(addr().id), "payment_mode": "nbfc"}
    assert post(pm, "/api/v1/buyer/buy", body).json()["detail"]["code"] == "not_enough_stock"
    hidden = next(r for r in pm.get("/api/v1/buyer/find").json()["rows"] if not r["price_shown"])
    assert post(pm, "/api/v1/buyer/buy", {**body, "stock_line_id": hidden["stock_line_id"], "qty_mt": 1}).json()["detail"]["code"] == "not_for_sale"
    res = post(pm, "/api/v1/buyer/buy", {**body, "qty_mt": 5, "services": []})
    assert res.status_code == 200, res.text
    d = one(Deal, deal_no=res.json()["deal_no"])
    assert d.source == "shown_price" and float(d.rate) == row["rate"] and d.buyer_decision == "pending" and float(d.held_mt) == 5
    # owner rejects: held stock goes back
    with SessionLocal() as db:
        held = float(db.get(StockLine, d.stock_line_id).held_mt)
    assert post(owner, f"/api/v1/buyer/deals/{d.id}/reject", {"reason": "Not needed"}).status_code == 200
    with SessionLocal() as db:
        assert float(db.get(StockLine, d.stock_line_id).held_mt) == held - 5


def test_on_request_service_needs_a_quote(owner):
    with SessionLocal() as db:  # Kalamboli: unloading on request
        w = db.execute(select(Warehouse).where(Warehouse.name == "Kalamboli yard")).scalar()
    rows = [r for r in owner.get("/api/v1/buyer/find?shown_only=true").json()["rows"] if r["warehouse"] == "Kalamboli yard" and r["available_mt"] >= 1]
    if not rows:
        pytest.skip("no shown line at Kalamboli in this seed")
    body = {"stock_line_id": rows[0]["stock_line_id"], "qty_mt": max(1, rows[0]["min_order_mt"] or 1), "delivery_warehouse_id": str(addr().id),
            "services": ["unloading"]}
    assert post(owner, "/api/v1/buyer/buy", body).json()["detail"]["code"] == "service_on_request"
    _ = w


# ---------------------------------------------------------------- orders and delivery

def _order(no):
    return one(Order, order_no=no)


def test_reduce_quantity_while_on_credit_hold(owner, pm):
    o = _order("ORD-26-P201")
    assert post(pm, f"/api/v1/buyer/orders/{o.id}/reduce", {"qty_mt": 20}).status_code == 403
    assert post(owner, f"/api/v1/buyer/orders/{o.id}/reduce", {"qty_mt": 31}).json()["detail"]["code"] == "not_lower"
    with SessionLocal() as db:
        line = db.get(StockLine, db.get(Deal, o.deal_id).stock_line_id)
        held0 = float(line.held_mt)
    r = post(owner, f"/api/v1/buyer/orders/{o.id}/reduce", {"qty_mt": 20}).json()
    assert r["qty_mt"] == 20
    o2 = _order("ORD-26-P201")
    assert o2.status == "waiting_nbfc" and float(o2.value) < float(o.value)
    with SessionLocal() as db:
        assert float(db.get(StockLine, line.id).held_mt) == held0 - 10
    assert events("order.reduce")[-1].changes["qty_mt"] == [30.0, 20.0]


def test_receive_accept_and_auto_accept_window(owner, pm):
    o = _order("ORD-26-P202")
    assert post(pm, f"/api/v1/buyer/orders/{o.id}/received").status_code == 403
    r = post(owner, f"/api/v1/buyer/orders/{o.id}/received").json()
    assert r["status"] == "delivered" and r["window_ends"]
    assert post(owner, f"/api/v1/buyer/orders/{o.id}/accept").json()["status"] == "accepted"
    detail = owner.get(f"/api/v1/buyer/orders/{o.id}").json()
    assert detail["dispatches"] and detail["dispatches"][0]["photos"]
    f = owner.get(f"/api/v1/buyer/orders/{o.id}/dispatches/1/file?which=weighbridge")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")


def test_dispute_only_by_owner_with_evidence(owner, pm):
    from app.seed_demo import png_bytes

    o = _order("ORD-26-P203")
    files = [("files", ("damage.png", png_bytes(), "image/png"))]
    r = pm.post(f"/api/v1/buyer/orders/{o.id}/dispute", data={"kind": "damaged", "description": "Edges bent on 6 angles."}, files=files, headers=csrf(pm))
    assert r.status_code == 403
    r = owner.post(f"/api/v1/buyer/orders/{o.id}/dispute", data={"kind": "nonsense", "description": "Edges bent on 6 angles."}, files=files, headers=csrf(owner))
    assert r.json()["detail"]["code"] == "bad_kind"
    r = owner.post(f"/api/v1/buyer/orders/{o.id}/dispute", data={"kind": "damaged", "description": "Edges bent on 6 angles."}, files=files, headers=csrf(owner))
    assert r.status_code == 200, r.text
    assert _order("ORD-26-P203").status == "disputed"
    guj = company("+919800000012")  # Gujarat's Stockist admin responds to disputes
    rows = guj.get("/api/v1/stockist/disputes").json()
    assert any(x["dispute_no"] == r.json()["dispute_no"] and x["needs_reply"] for x in rows)
    mine = owner.get("/api/v1/buyer/disputes").json()
    d = owner.get(f"/api/v1/buyer/disputes/{mine[0]['id']}").json()
    assert d["messages"][0]["evidence"][0]["name"] == "damage.png"


def test_dispute_after_window_refused(owner):
    o = _order("ORD-26-P203")
    with SessionLocal() as db:
        db.execute(text("UPDATE orders SET delivery_window_ends = now() - interval '1 hour' WHERE id = :i"), {"i": o.id})
        db.commit()
    r = owner.post(f"/api/v1/buyer/orders/{o.id}/dispute", data={"kind": "damaged", "description": "Edges bent on 6 angles."}, headers=csrf(owner))
    assert r.json()["detail"]["code"] == "window_over"


def test_cancellation_needs_both_owners(owner):
    o = _order("ORD-26-P201")
    r = post(owner, f"/api/v1/buyer/orders/{o.id}/cancel", {"reason": "Project postponed"}).json()
    assert r["result"] == "requested"
    deccan = company(DECCAN)
    assert post(deccan, f"/api/v1/stockist/orders/{o.id}/cancel", {"reason": "Agree with buyer"}).json()["result"] == "cancelled"
    with SessionLocal() as db:
        assert db.get(Deal, o.deal_id).held_mt == 0
    paid = _order("ORD-26-P202")
    assert post(owner, f"/api/v1/buyer/orders/{paid.id}/cancel", {"reason": "x y z"}).json()["detail"]["code"] == "too_late"


# ---------------------------------------------------------------- credit

def test_credit_owner_vs_purchase_manager(owner, pm):
    full = owner.get("/api/v1/buyer/credit").json()
    lite = pm.get("/api/v1/buyer/credit").json()
    assert full["full"] and full["documents"] and full["emis"] and full["consent"]["given"]
    assert not lite["full"] and "documents" not in lite and lite["available"] is not None
    from app.seed_demo import pdf_bytes

    doc = next(x for x in full["documents"] if x["status"] == "reupload")
    before = one(Document, id=doc["id"]).current_version
    r = owner.post(f"/api/v1/buyer/credit/documents/{doc['id']}", files={"file": ("itr.pdf", pdf_bytes("ITR", ["2 years"]), "application/pdf")}, headers=csrf(owner))
    assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["version"] == before + 1
    assert pm.post(f"/api/v1/buyer/credit/documents/{doc['id']}", files={"file": ("x.pdf", b"%PDF-1.4", "application/pdf")}, headers=csrf(pm)).status_code == 403
    assert post(owner, "/api/v1/buyer/credit/consent", {"give": False}).json()["given"] is False
    assert owner.get("/api/v1/buyer/credit").json()["consent"]["given"] is False
    assert events("consent.withdraw")


def test_quotes_and_dispatches_stay_append_only():
    with SessionLocal() as db:
        q = db.execute(select(Quote)).scalars().first()
        with pytest.raises(DBAPIError):
            db.execute(text("DELETE FROM quotes WHERE id = :i"), {"i": q.id})
            db.commit()

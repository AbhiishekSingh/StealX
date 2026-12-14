"""Stockist side (owner + admin). Each test runs on a fresh database with the demo data.

Demo stockist: Mahalaxmi Steels. Owner Dinesh Gupta 98000 00001; Stockist admin Neha Kulkarni 98000 00002,
assigned to Kalamboli yard and Taloja godown (not Vapi depot). Another stockist: Gujarat Ispat (98000 00011).
"""
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.db import SessionLocal
from app.main import create_app
from app.models import AuditEvent, Organisation, User
from app.models_admin import (
    Deal, Dispatch, Order, ProductChange, Quote, RateHistory, Requirement, StockLine, Warehouse, WarehouseUser,
)
from tests.conftest import csrf, otp_login

pytestmark = pytest.mark.usefixtures("demo")
OWNER, ADMIN, OTHER_OWNER, BUYER = "+919800000001", "+919800000002", "+919800000011", "+919800000003"


def company(phone: str) -> TestClient:
    c = TestClient(create_app())
    assert otp_login(c, phone).status_code == 200
    return c


def post(c, url, body=None):
    return c.post(url, json=body or {}, headers=csrf(c))


def put(c, url, body=None):
    return c.put(url, json=body or {}, headers=csrf(c))


def org(code):
    with SessionLocal() as db:
        return db.execute(select(Organisation).where(Organisation.code == code)).scalar()


def wh(name):
    with SessionLocal() as db:
        return db.execute(select(Warehouse).where(Warehouse.name == name)).scalar()


def lines_at(name):
    with SessionLocal() as db:
        w = db.execute(select(Warehouse).where(Warehouse.name == name)).scalar()
        return db.execute(select(StockLine).where(StockLine.warehouse_id == w.id).order_by(StockLine.id)).scalars().all()


def events(action):
    with SessionLocal() as db:
        return db.execute(select(AuditEvent).where(AuditEvent.action == action)).scalars().all()


def set_setting(key, value):
    from app.admin_common import set_setting as ss

    with SessionLocal() as db:
        ss(db, key, value, None, "test")
        db.commit()


def master(kind, code):
    from app.models_admin import MasterRecord

    with SessionLocal() as db:
        return db.execute(select(MasterRecord).where(MasterRecord.kind == kind, MasterRecord.code == code)).scalar()


@pytest.fixture
def owner():
    return company(OWNER)


@pytest.fixture
def admin():
    return company(ADMIN)


# ---------------------------------------------------------------- every screen loads

def test_every_screen_loads_for_owner_and_admin(owner, admin):
    for c in (owner, admin):
        ctx = c.get("/api/v1/stockist/context")
        assert ctx.status_code == 200, ctx.text
        for url in ("/home", "/masters", "/warehouses", "/stock", "/stock?view=stale", "/rates/history", "/approvals",
                    "/approvals?tab=mine", "/enquiries", "/enquiries?tab=direct", "/enquiries?tab=negotiating",
                    "/enquiries?tab=agreed", "/enquiries?tab=closed", "/deals", "/deals?tab=decided", "/orders",
                    "/orders?tab=to_confirm", "/orders?tab=with_nbfc", "/orders?tab=in_transit", "/orders?tab=done",
                    "/orders?tab=all", "/disputes", "/reports/summary"):
            r = c.get("/api/v1/stockist" + url)
            assert r.status_code in (200, 403), (url, r.status_code, r.text)
    o = owner.get("/api/v1/stockist/context").json()
    a = admin.get("/api/v1/stockist/context").json()
    assert o["can"]["approve"] and o["can"]["deals"] and o["all_warehouses"] and not o["needs_approval"]
    assert not a["can"]["approve"] and not a["can"]["deals"] and not a["all_warehouses"] and a["needs_approval"]
    assert {w["name"] for w in o["warehouses"]} == {"Kalamboli yard", "Taloja godown", "Vapi depot"}
    assert {w["name"] for w in a["warehouses"]} == {"Kalamboli yard", "Taloja godown"}
    home = owner.get("/api/v1/stockist/home").json()
    assert home["actions"] and home["figures"]["lines"] > 0
    assert owner.get("/api/v1/stockist/team").status_code == 200
    assert admin.get("/api/v1/stockist/team").status_code == 403


def test_buyers_and_staff_cannot_use_stockist_area():
    buyer = company(BUYER)
    assert buyer.get("/api/v1/stockist/context").status_code == 403
    assert buyer.get("/api/v1/stockist/stock").status_code == 403
    assert any(e.reason == "not a stockist" for e in events("access.denied"))


# ---------------------------------------------------------------- warehouses & scope

def test_admin_sees_only_assigned_warehouses(admin):
    vapi = wh("Vapi depot")
    rows = admin.get("/api/v1/stockist/stock").json()["lines"]
    assert rows and all(r["warehouse"] in ("Kalamboli yard", "Taloja godown") for r in rows)
    vline = lines_at("Vapi depot")[0]
    r = post(admin, "/api/v1/stockist/stock/save", {"lines": [{"id": str(vline.id), "version": vline.version, "qty_mt": 10}]})
    assert r.status_code == 403
    r = admin.get(f"/api/v1/stockist/rates?warehouse_id={vapi.id}")
    assert r.status_code == 403


def test_other_company_records_are_404_and_audited(owner):
    other = company(OTHER_OWNER)
    line = lines_at("Kalamboli yard")[0]
    r = post(other, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "qty_mt": 1}]})
    assert r.status_code == 404
    with SessionLocal() as db:
        o = db.execute(select(Order).where(Order.order_no == "ORD-26-M102")).scalar()
    assert other.get(f"/api/v1/stockist/orders/{o.id}").status_code == 404
    other_admin = company("+919800000012")  # Gujarat Ispat's Stockist admin (holds dispatch.manage)
    assert post(other_admin, f"/api/v1/stockist/orders/{o.id}/confirm-payment").status_code == 404
    assert len(events("access.cross_org_denied")) >= 3


def test_add_warehouse_checks_pan_and_duplicates(owner, admin):
    mahalaxmi = org("STK-MAHALAXMI")
    from app.security import decrypt

    pan = decrypt(mahalaxmi.pan_enc)
    good = f"29{pan}1Z5"
    r = post(owner, "/api/v1/stockist/warehouses/lookup", {"gstin": good})
    assert r.status_code == 200 and r.json()["state"] == "Karnataka" and r.json()["places"]
    assert post(owner, "/api/v1/stockist/warehouses/lookup", {"gstin": "29AAKFG7733B1Z5"}).json()["detail"]["code"] == "gstin_other_pan"
    assert post(admin, "/api/v1/stockist/warehouses/lookup", {"gstin": good}).status_code == 403
    neha = select(User.id).where(User.phone == ADMIN)
    with SessionLocal() as db:
        nid = db.execute(neha).scalar()
    r = post(owner, "/api/v1/stockist/warehouses", {"gstin": good, "name": "Peenya yard", "address": "Plot 4, Peenya, Bengaluru",
                                                    "city": "Bengaluru", "user_ids": [str(nid)]})
    assert r.status_code == 200, r.text
    assert post(owner, "/api/v1/stockist/warehouses", {"gstin": good, "name": "peenya YARD", "address": "x road 1",
                                                       "city": "Bengaluru"}).status_code == 409
    assert "Peenya yard" in {w["name"] for w in admin.get("/api/v1/stockist/context").json()["warehouses"]}
    assert events("warehouse.add")


def test_services_validation(owner):
    w = wh("Taloja godown")
    r = put(owner, f"/api/v1/stockist/warehouses/{w.id}/services", {"transport": {"mode": "per_mt", "rate": 0}})
    assert r.status_code == 422
    r = put(owner, f"/api/v1/stockist/warehouses/{w.id}/services", {"transport": {"mode": "free"}, "unloading": {"mode": "per_mt", "rate": 90}})
    assert r.status_code == 200 and r.json()["transport"]["mode"] == "free" and r.json()["unloading"]["rate"] == 90
    assert events("warehouse.services")


# ---------------------------------------------------------------- today's stock & approvals

def test_owner_update_goes_live_and_confirms_quantity(owner):
    line = next(s for s in lines_at("Kalamboli yard") if float(s.held_mt or 0) == 0 and s.status != "sold_out")
    r = post(owner, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "qty_mt": 77, "rate": 55555}]})
    assert r.status_code == 200 and r.json()["saved"] == 1
    with SessionLocal() as db:
        s = db.get(StockLine, line.id)
        assert float(s.qty_mt) == 77 and float(s.rate) == 55555 and s.version == line.version + 1
        assert s.qty_confirmed_at and s.rate_updated_at
        assert db.execute(select(RateHistory).where(RateHistory.stock_line_id == s.id).order_by(RateHistory.id.desc())).scalars().first().rate == 55555
    # stale version: nothing saved
    r = post(owner, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "qty_mt": 70}]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "save_refused"


def test_rate_required_and_quantity_not_below_held(owner):
    held = next(s for s in lines_at("Kalamboli yard") if float(s.held_mt or 0) > 0)
    r = post(owner, "/api/v1/stockist/stock/save", {"lines": [{"id": str(held.id), "version": held.version, "qty_mt": float(held.held_mt) - 1}]})
    assert r.status_code == 409 and "held" in r.json()["detail"]["rows"][0]["message"]
    r = post(owner, "/api/v1/stockist/stock/save", {"lines": [{"id": str(held.id), "version": held.version, "rate": 0}]})
    assert r.status_code == 409
    with SessionLocal() as db:  # the database refuses it too
        with pytest.raises(DBAPIError):
            db.execute(text("UPDATE stock_lines SET qty_mt = held_mt - 1 WHERE id = :i"), {"i": held.id})
            db.commit()


def test_admin_change_waits_for_owner_then_approved(owner, admin):
    line = next(s for s in lines_at("Taloja godown") if float(s.held_mt or 0) == 0 and s.status != "sold_out")
    r = post(admin, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "qty_mt": 61, "rate": 60001}]})
    assert r.status_code == 200 and r.json()["waiting_approval"] == 1
    with SessionLocal() as db:
        assert float(db.get(StockLine, line.id).rate) == float(line.rate)  # not live yet
    q = owner.get("/api/v1/stockist/approvals").json()
    pc = next(x for x in q if x["change"].get("rate") == [float(line.rate), 60001])
    assert post(admin, f"/api/v1/stockist/approvals/{pc['id']}/approve").status_code == 403
    assert post(owner, f"/api/v1/stockist/approvals/{pc['id']}/approve").status_code == 200
    with SessionLocal() as db:
        s = db.get(StockLine, line.id)
        assert float(s.rate) == 60001 and float(s.qty_mt) == 61
        h = db.execute(select(RateHistory).where(RateHistory.stock_line_id == s.id).order_by(RateHistory.id.desc())).scalars().first()
        assert h.how == "approval" and h.approved_by is not None
    assert post(owner, f"/api/v1/stockist/approvals/{pc['id']}/approve").json()["detail"]["code"] == "already_decided"
    mine = admin.get("/api/v1/stockist/approvals?tab=mine").json()
    assert any(x["id"] == pc["id"] and x["status"] == "approved" for x in mine)


def test_owner_rejects_with_reason_and_admin_is_told(owner, admin):
    line = next(s for s in lines_at("Kalamboli yard") if float(s.held_mt or 0) == 0 and s.status != "sold_out")
    post(admin, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "rate": 41000}]})
    pc = next(x for x in owner.get("/api/v1/stockist/approvals").json() if x["change"].get("rate", [0, 0])[1] == 41000)
    assert post(owner, f"/api/v1/stockist/approvals/{pc['id']}/reject", {"reason": ""}).status_code == 422
    assert post(owner, f"/api/v1/stockist/approvals/{pc['id']}/reject", {"reason": "Rate looks wrong"}).status_code == 200
    inbox = admin.get("/api/v1/inbox").json()["items"]
    assert any("rejected" in i["title"] for i in inbox)


def test_approval_refused_when_line_changed_since(owner, admin):
    line = next(s for s in lines_at("Kalamboli yard") if float(s.held_mt or 0) == 0 and s.status != "sold_out")
    post(admin, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "rate": 50500}]})
    post(owner, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "rate": 50700}]})
    pc = next(x for x in owner.get("/api/v1/stockist/approvals").json() if x["change"].get("rate", [0, 0])[1] == 50500)
    assert post(owner, f"/api/v1/stockist/approvals/{pc['id']}/approve").json()["detail"]["code"] == "line_changed"


def test_new_line_duplicate_brand_refused_and_new_item_waits(owner, admin):
    line = next(s for s in lines_at("Kalamboli yard"))
    body = {"warehouse_id": str(line.warehouse_id), "item_id": str(line.item_id), "brand_id": str(line.brand_id), "qty_mt": 5, "rate": 50000}
    assert post(owner, "/api/v1/stockist/stock/lines", body).json()["detail"]["code"] == "duplicate_line"
    tal = wh("Taloja godown")
    tmt = master("item", "tmt_16")
    r = post(admin, "/api/v1/stockist/stock/lines", {"warehouse_id": str(tal.id), "item_id": str(tmt.id),
                                                      "brand_id": str(master("manufacturer", "rinl").id), "qty_mt": 30, "rate": None})
    assert r.json()["detail"]["code"] == "rate_required"
    r = post(admin, "/api/v1/stockist/stock/lines", {"warehouse_id": str(tal.id), "item_id": str(tmt.id),
                                                      "brand_id": str(master("manufacturer", "rinl").id), "qty_mt": 30, "rate": 56500})
    assert r.json()["status"] == "waiting_approval"
    # the same item + brand again while it waits: refused
    r = post(admin, "/api/v1/stockist/stock/lines", {"warehouse_id": str(tal.id), "item_id": str(tmt.id),
                                                      "brand_id": str(master("manufacturer", "rinl").id), "qty_mt": 10, "rate": 56000})
    assert r.status_code == 409
    pc = next(x for x in owner.get("/api/v1/stockist/approvals").json() if x["kind"] == "new_line" and x["item"] == tmt.name)
    assert post(owner, f"/api/v1/stockist/approvals/{pc['id']}/approve").status_code == 200
    with SessionLocal() as db:
        from app.models_admin import OrgItem

        assert db.get(OrgItem, (org("STK-MAHALAXMI").id, tmt.id))  # now in "items I deal in"


def test_show_price_needs_owner_permission(owner, admin):
    with SessionLocal() as db:
        nid = db.execute(select(User.id).where(User.phone == ADMIN)).scalar()
    assert put(owner, f"/api/v1/stockist/team/{nid}/show-price", {"allowed": False}).json()["allowed"] is False
    a2 = admin  # same session: the change takes effect on the next request
    assert a2.get("/api/v1/stockist/context").json()["can"]["show_price"] is False
    line = next(s for s in lines_at("Taloja godown") if not s.show_price)
    r = post(a2, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "show_price": True}]})
    assert r.status_code == 409 and "allowed" in r.json()["detail"]["rows"][0]["message"]
    assert a2.get(f"/api/v1/stockist/rates?warehouse_id={line.warehouse_id}").status_code == 403
    assert put(owner, f"/api/v1/stockist/team/{nid}/show-price", {"allowed": True}).json()["allowed"] is True
    assert admin.get("/api/v1/stockist/context").json()["can"]["show_price"] is True
    with SessionLocal() as db:
        oid = db.execute(select(User.id).where(User.phone == OWNER)).scalar()
    assert put(owner, f"/api/v1/stockist/team/{oid}/show-price", {"allowed": False}).status_code == 409
    assert events("staff.show_price")


def test_team_warehouse_assignment(owner, admin):
    with SessionLocal() as db:
        nid = db.execute(select(User.id).where(User.phone == ADMIN)).scalar()
    vapi = wh("Vapi depot")
    r = put(owner, f"/api/v1/stockist/team/{nid}/warehouses", {"warehouse_ids": [str(vapi.id)]})
    assert r.status_code == 200
    a = admin.get("/api/v1/stockist/context").json()
    assert [w["name"] for w in a["warehouses"]] == ["Vapi depot"]
    other = wh("Naroda yard")
    assert put(owner, f"/api/v1/stockist/team/{nid}/warehouses", {"warehouse_ids": [str(other.id)]}).status_code == 422


def test_sold_out_keeps_held_quantity(owner):
    held = next(s for s in lines_at("Kalamboli yard") if float(s.held_mt or 0) > 0)
    assert post(owner, f"/api/v1/stockist/stock/{held.id}/sold-out").status_code == 200
    with SessionLocal() as db:
        s = db.get(StockLine, held.id)
        assert s.status == "sold_out" and float(s.qty_mt) == float(held.held_mt)


def test_confirm_unchanged_quantity_does_not_need_approval(admin):
    line = next(s for s in lines_at("Taloja godown") if s.status != "sold_out")
    r = post(admin, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "confirm": True}]})
    assert r.json() == {"saved": 1, "waiting_approval": 0, "batch": None}
    with SessionLocal() as db:
        assert db.get(StockLine, line.id).qty_confirmed_at > line.qty_confirmed_at


# ---------------------------------------------------------------- selling rates

def test_bulk_rates_batch_conflict_and_no_quantity_confirm(owner):
    w = wh("Kalamboli yard")
    rows = owner.get(f"/api/v1/stockist/rates?warehouse_id={w.id}").json()["rows"]
    assert len(rows) >= 2
    body = {"warehouse_id": str(w.id), "how": "bulk", "method": "+2%",
            "rows": [{"id": r["id"], "version": r["version"], "new_rate": round(r["rate"] * 1.02)} for r in rows[:2]]}
    before = {s.id: s.qty_confirmed_at for s in lines_at("Kalamboli yard")}
    r = post(owner, "/api/v1/stockist/rates", body)
    assert r.status_code == 200 and r.json()["saved"] == 2 and r.json()["batch"].startswith("BRU-")
    for s in lines_at("Kalamboli yard"):
        assert s.qty_confirmed_at == before[s.id]  # a rate-only change doesn't confirm quantity
    assert post(owner, "/api/v1/stockist/rates", body).json()["detail"]["code"] == "changed_since_opened"
    hist = owner.get(f"/api/v1/stockist/rates/history?warehouse_id={w.id}").json()
    assert any(h["batch"] == r.json()["batch"] and h["how"] == "bulk" for h in hist)
    bad = {"warehouse_id": str(w.id), "rows": [{"id": rows[0]["id"], "version": rows[0]["version"] + 1, "new_rate": -5}]}
    assert post(owner, "/api/v1/stockist/rates", bad).status_code in (409, 422)


# ---------------------------------------------------------------- enquiries & quotes

def _req(enq, line=1):
    with SessionLocal() as db:
        return db.execute(select(Requirement).where(Requirement.enquiry_no == enq, Requirement.line_no == line)).scalar()


def test_enquiry_lists_and_no_internal_ids(owner):
    open_ = owner.get("/api/v1/stockist/enquiries?tab=open").json()
    labels = {r["label"] for r in open_["rows"]}
    assert {"ENQ-2041 · item 1", "ENQ-2041 · item 2", "ENQ-2042 · item 1"} <= labels
    assert all("REQ-" not in str(r) for r in open_["rows"])
    direct = owner.get("/api/v1/stockist/enquiries?tab=direct").json()["rows"]
    assert any(r["label"] == "ENQ-2043 · item 1" for r in direct)
    neg = owner.get("/api/v1/stockist/enquiries?tab=negotiating").json()["rows"]
    assert neg[0]["my_state"] == "my_turn"
    other = company(OTHER_OWNER)  # Gujarat Ispat doesn't deal in HR coil: can't open it
    assert other.get(f"/api/v1/stockist/enquiries/{_req('ENQ-2041').id}").status_code == 404
    direct_req = _req("ENQ-2043")
    assert other.get(f"/api/v1/stockist/enquiries/{direct_req.id}").status_code == 404
    assert any(e.entity_id == str(direct_req.id) for e in events("access.cross_org_denied"))


def test_quote_rules(admin, owner):
    r = _req("ENQ-2042")  # only JSW or Tata
    d = owner.get(f"/api/v1/stockist/enquiries/{r.id}").json()
    kal = wh("Kalamboli yard")
    sail = master("manufacturer", "sail")
    tata = master("manufacturer", "tata")
    base = {"warehouse_id": str(kal.id), "rate": 55500, "qty_mt": 15}
    assert post(admin, f"/api/v1/stockist/enquiries/{r.id}/quote", {**base, "brand_id": str(sail.id)}).json()["detail"]["code"] == "brand_not_allowed"
    assert post(admin, f"/api/v1/stockist/enquiries/{r.id}/quote", {**base, "brand_id": str(tata.id), "qty_mt": 16}).json()["detail"]["code"] == "qty_over"
    vapi = wh("Vapi depot")
    assert post(admin, f"/api/v1/stockist/enquiries/{r.id}/quote", {**base, "warehouse_id": str(vapi.id), "brand_id": str(tata.id)}).status_code == 403
    ok = post(admin, f"/api/v1/stockist/enquiries/{r.id}/quote", {**base, "brand_id": str(tata.id), "rate": 65490, "rate_incl_gst": True,
                                                                  "services": {"loading": {"mode": "free"}}})
    assert ok.status_code == 200, ok.text
    assert ok.json()["rate"] == round(65490 / 1.18, 2) and ok.json()["breakup"]["gst_pct"] == 18
    # strict turns: our offer is with the buyer now
    assert post(owner, f"/api/v1/stockist/enquiries/{r.id}/quote", {**base, "brand_id": str(tata.id)}).json()["detail"]["code"] == "not_your_turn"
    assert d["can_quote"] is True
    with SessionLocal() as db:
        q = db.execute(select(Quote).where(Quote.requirement_id == r.id)).scalar()
        assert q.quoted_incl_gst == 65490 and q.created_by is not None
        with pytest.raises(DBAPIError):  # quotes are append-only
            db.execute(text("UPDATE quotes SET rate = 1 WHERE id = :i"), {"i": q.id})
            db.commit()


def test_counter_keeps_services_and_expired_quote_can_be_resent(owner):
    r = _req("ENQ-2038")
    kal = wh("Kalamboli yard")
    jsw = master("manufacturer", "jsw")
    res = post(owner, f"/api/v1/stockist/enquiries/{r.id}/quote", {"warehouse_id": str(kal.id), "brand_id": str(jsw.id), "rate": 53600,
                                                                    "qty_mt": 60, "services": {"transport": {"mode": "per_mt", "rate": 999}}})
    assert res.status_code == 200 and res.json()["action"] == "counter"
    with SessionLocal() as db:
        first = db.execute(select(Quote).where(Quote.requirement_id == r.id).order_by(Quote.created_at)).scalars().first()
        last = db.execute(select(Quote).where(Quote.requirement_id == r.id).order_by(Quote.created_at.desc())).scalars().first()
        assert last.services == first.services  # services stay as first priced
    expired = _req("ENQ-2031")
    tata = master("manufacturer", "tata")
    again = post(owner, f"/api/v1/stockist/enquiries/{expired.id}/quote", {"warehouse_id": str(kal.id), "brand_id": str(tata.id), "rate": 54400, "qty_mt": 25})
    assert again.status_code == 200 and again.json()["action"] == "quote"


def test_closed_enquiry_refuses_quotes(owner):
    r = _req("ENQ-2041")
    with SessionLocal() as db:
        db.execute(text("UPDATE requirements SET open_until = now() - interval '1 minute' WHERE id = :i"), {"i": r.id})
        db.commit()
    kal = wh("Kalamboli yard")
    res = post(owner, f"/api/v1/stockist/enquiries/{r.id}/quote", {"warehouse_id": str(kal.id), "brand_id": str(master("manufacturer", "jsw").id),
                                                                    "rate": 54000, "qty_mt": 40})
    assert res.json()["detail"]["code"] == "enquiry_closed"


# ---------------------------------------------------------------- deals

def _deal(no):
    with SessionLocal() as db:
        return db.execute(select(Deal).where(Deal.deal_no == no)).scalar()


def test_owner_approval_creates_order_when_buyer_already_approved(owner, admin):
    d = _deal("DEAL-M001")
    assert post(admin, f"/api/v1/stockist/deals/{d.id}/approve").status_code == 403
    r = post(owner, f"/api/v1/stockist/deals/{d.id}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["order_no"]
    with SessionLocal() as db:
        o = db.execute(select(Order).where(Order.deal_id == d.id)).scalar()
        assert o.status == "waiting_nbfc" and float(o.value) == round((35 * 53700 + 35 * 450) * 1.18, 2)
    assert post(owner, f"/api/v1/stockist/deals/{d.id}/approve").json()["detail"]["code"] == "already_decided"


def test_reject_deal_releases_held_stock(owner):
    d = _deal("DEAL-M002")
    with SessionLocal() as db:
        before = float(db.get(StockLine, d.stock_line_id).held_mt)
    assert post(owner, f"/api/v1/stockist/deals/{d.id}/reject", {"reason": " "}).status_code == 422
    assert post(owner, f"/api/v1/stockist/deals/{d.id}/reject", {"reason": "Price too low"}).status_code == 200
    with SessionLocal() as db:
        assert float(db.get(StockLine, d.stock_line_id).held_mt) == before - 12
        assert db.get(Deal, d.id).status == "rejected"


def test_cancellation_needs_both_owners_and_only_before_payment(owner):
    with SessionLocal() as db:
        o4 = db.execute(select(Order).where(Order.order_no == "ORD-26-M104")).scalar()
        o2 = db.execute(select(Order).where(Order.order_no == "ORD-26-M102")).scalar()
    assert post(owner, f"/api/v1/stockist/orders/{o2.id}/cancel", {"reason": "No longer"}).json()["detail"]["code"] == "too_late"
    r = post(owner, f"/api/v1/stockist/orders/{o4.id}/cancel", {"reason": "Agree with buyer"})
    assert r.json()["result"] == "cancelled"
    with SessionLocal() as db:
        d = db.get(Deal, db.get(Order, o4.id).deal_id)
        assert db.get(Order, o4.id).status == "cancelled" and float(d.held_mt) == 0


# ---------------------------------------------------------------- orders & dispatch

def _order(no):
    with SessionLocal() as db:
        return db.execute(select(Order).where(Order.order_no == no)).scalar()


def _files():
    from app.seed_demo import pdf_bytes, png_bytes

    return [("photos", ("loading.png", png_bytes(), "image/png")), ("weighbridge", ("wb.pdf", pdf_bytes("WB", ["10 MT"]), "application/pdf"))]


def test_dispatch_needs_confirmed_payment_then_partial_dispatch(owner, admin):
    o1 = _order("ORD-26-M101")
    r = admin.post(f"/api/v1/stockist/orders/{o1.id}/dispatch", data={"qty_mt": 5, "vehicle_no": "MH46AB1234"}, files=_files(), headers=csrf(admin))
    assert r.json()["detail"]["code"] == "not_confirmed"
    assert post(admin, f"/api/v1/stockist/orders/{o1.id}/confirm-payment").status_code == 200
    assert post(admin, f"/api/v1/stockist/orders/{o1.id}/confirm-payment").json()["detail"]["code"] == "already_confirmed"
    with SessionLocal() as db:
        d = db.get(Deal, o1.deal_id)
        line_before = db.get(StockLine, d.stock_line_id)
        q0, h0 = float(line_before.qty_mt), float(line_before.held_mt)
    r = admin.post(f"/api/v1/stockist/orders/{o1.id}/dispatch", data={"qty_mt": 31, "vehicle_no": "MH46AB1234"}, files=_files(), headers=csrf(admin))
    assert r.json()["detail"]["code"] == "bad_qty"
    r = admin.post(f"/api/v1/stockist/orders/{o1.id}/dispatch", data={"qty_mt": 10, "vehicle_no": "x"}, files=_files(), headers=csrf(admin))
    assert r.json()["detail"]["code"] == "bad_vehicle"
    bad_file = [("photos", ("a.png", b"not an image", "image/png")), _files()[1]]
    r = admin.post(f"/api/v1/stockist/orders/{o1.id}/dispatch", data={"qty_mt": 10, "vehicle_no": "MH46AB1234"}, files=bad_file, headers=csrf(admin))
    assert r.json()["detail"]["code"] == "bad_file"
    r = admin.post(f"/api/v1/stockist/orders/{o1.id}/dispatch", data={"qty_mt": 10, "vehicle_no": "MH 46 AB 1234", "lr_no": "LR1"}, files=_files(), headers=csrf(admin))
    assert r.status_code == 200 and r.json() == {"seq": 1, "full": False, "remaining_mt": 20}
    r = admin.post(f"/api/v1/stockist/orders/{o1.id}/dispatch", data={"qty_mt": 20, "vehicle_no": "MH46AB9999"}, files=_files(), headers=csrf(admin))
    assert r.json()["full"] is True
    with SessionLocal() as db:
        o = db.get(Order, o1.id)
        s = db.get(StockLine, db.get(Deal, o.deal_id).stock_line_id)
        assert o.status == "dispatched" and float(s.qty_mt) == q0 - 30 and float(s.held_mt) == h0 - 30
        x = db.execute(select(Dispatch).where(Dispatch.order_id == o.id, Dispatch.seq == 1)).scalar()
        with pytest.raises(DBAPIError):  # dispatch records are append-only
            db.execute(text("UPDATE dispatches SET qty_mt = 1 WHERE id = :i"), {"i": x.id})
            db.commit()
    detail = owner.get(f"/api/v1/stockist/orders/{o1.id}").json()
    assert len(detail["dispatches"]) == 2 and detail["dispatches"][0]["vehicle_no"] == "MH46AB1234"
    f = owner.get(f"/api/v1/stockist/orders/{o1.id}/dispatches/1/file?which=weighbridge")
    assert f.status_code == 200 and f.content.startswith(b"%PDF")
    assert events("file.download")


def test_admin_cannot_touch_orders_of_unassigned_warehouse(admin, owner):
    o5 = _order("ORD-26-M105")  # Vapi depot
    assert post(admin, f"/api/v1/stockist/orders/{o5.id}/confirm-payment").status_code == 403
    assert all(o["order_no"] != "ORD-26-M105" for o in admin.get("/api/v1/stockist/orders?tab=all").json())
    assert any(o["order_no"] == "ORD-26-M105" for o in owner.get("/api/v1/stockist/orders?tab=all").json())


def test_order_tabs(owner):
    to_confirm = {o["order_no"] for o in owner.get("/api/v1/stockist/orders?tab=to_confirm").json()}
    to_dispatch = {o["order_no"] for o in owner.get("/api/v1/stockist/orders?tab=to_dispatch").json()}
    assert "ORD-26-M101" in to_confirm and "ORD-26-M101" not in to_dispatch
    assert {"ORD-26-M102", "ORD-26-M103"} <= to_dispatch
    m103 = next(o for o in owner.get("/api/v1/stockist/orders?tab=to_dispatch").json() if o["order_no"] == "ORD-26-M103")
    assert m103["dispatched_mt"] == 20 and m103["remaining_mt"] == 30


# ---------------------------------------------------------------- disputes & reports

def test_dispute_response(admin, owner):
    rows = admin.get("/api/v1/stockist/disputes").json()
    x = next(r for r in rows if r["dispute_no"] == "DSP-M001")
    assert x["needs_reply"]
    from app.seed_demo import png_bytes

    r = admin.post(f"/api/v1/stockist/disputes/{x['id']}/respond", data={"body": "Loaded in good condition, see photo."},
                   files=[("files", ("load.png", png_bytes(), "image/png"))], headers=csrf(admin))
    assert r.status_code == 200
    d = owner.get(f"/api/v1/stockist/disputes/{x['id']}").json()
    assert d["messages"][-1]["side"] == "stockist" and d["messages"][-1]["evidence"][0]["name"] == "load.png"
    assert not d["can_respond"]  # owner has no dispute.respond
    assert not next(r for r in admin.get("/api/v1/stockist/disputes").json() if r["id"] == x["id"])["needs_reply"]


def test_reports(owner):
    s = owner.get("/api/v1/stockist/reports/summary?days=90").json()
    assert s["quotes_sent"] >= 1
    item = master("item", "hr_coil_2")
    ph = owner.get(f"/api/v1/stockist/reports/price-history?item_id={item.id}&days=30").json()
    assert ph["series"] and ph["series"][0]["points"]
    x = owner.get("/api/v1/stockist/reports/export?kind=rates&format=csv")
    assert x.status_code == 200 and "Rate" in x.text.splitlines()[0]
    assert events("export.download")


def test_everything_is_audited(owner, admin):
    line = next(s for s in lines_at("Kalamboli yard") if float(s.held_mt or 0) == 0 and s.status != "sold_out")
    post(owner, "/api/v1/stockist/stock/save", {"lines": [{"id": str(line.id), "version": line.version, "rate": 51000}]})
    e = events("stock.update")[-1]
    assert e.changes["rate"] == [float(line.rate), 51000.0] and e.actor_user_id is not None
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(ProductChange))
    assert n >= 1
    _ = (io, WarehouseUser)

"""Company self sign-up (D2) and the sign-up status page."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.main import create_app
from app.models import Organisation, User
from app.models_admin import ConsentRecord, OrgItem, SignupReview, Warehouse
from tests.conftest import csrf, otp_login
from tests.test_admin import post as apost, staff

pytestmark = pytest.mark.usefixtures("demo")
NEW = "9876501234"
GSTIN = "24AAKCS1234M1Z5"  # Gujarat; PAN AAKCS1234M


def verified(phone=NEW):
    c = TestClient(create_app())
    r = c.post("/api/v1/signup/otp/request", json={"phone": phone})
    assert r.status_code == 200, r.text
    v = c.post("/api/v1/signup/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": r.json()["dev_code"]})
    return c, v


def body(c, token, **kw):
    opts = c.get("/api/v1/signup/options", headers={"X-Signup-Token": token}).json()
    b = {"org_type": "buyer", "business_type": "Private limited", "legal_name": "Sabar Fabricators Private Limited", "trade_name": "Sabar Fab",
         "gstin": GSTIN, "registered_address": "Plot 4, GIDC Vatva, Ahmedabad", "city": "Ahmedabad", "state": "Gujarat", "pin": "382445",
         "owner_name": "Meera Patel", "owner_email": "meera@sabarfab.in",
         "places": [{"name": "Vatva works", "address": "Plot 4, GIDC Vatva", "city": "Ahmedabad", "state": "Gujarat"}],
         "items": [opts["items"][0]["id"], opts["items"][3]["id"]], "accept_terms": True}
    b.update(kw)
    return b


def test_full_self_signup_then_status_page():
    c, v = verified()
    assert v.status_code == 200, v.text
    tok = v.json()["signup_token"]
    h = {"X-Signup-Token": tok}
    assert c.get("/api/v1/signup/options").status_code == 401
    look = c.post("/api/v1/signup/lookup", json={"gstin": GSTIN, "legal_name": "Sabar Fabricators Private Limited"}, headers=h).json()
    assert look["gst"]["status"] == "Active" and look["pan_matches_gstin"] and look["places"][0]["principal"]
    assert c.post("/api/v1/signup/lookup", json={"gstin": "24AAKCS1234M1ZX"}, headers=h).json()["detail"]["code"] == "gst_inactive"
    assert c.post("/api/v1/signup/lookup", json={"gstin": "27AABCZ9999Q1Z5", "same_pan_as": GSTIN}, headers=h).json()["detail"]["code"] == "other_pan"
    assert c.post("/api/v1/signup/submit", json=body(c, tok, accept_terms=False), headers=h).json()["detail"]["code"] == "terms"
    sent = body(c, tok)
    r = c.post("/api/v1/signup/submit", json=sent, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending_verification" and r.json()["user"]["org"]["status"] == "pending_verification"
    with SessionLocal() as db:
        o = db.execute(select(Organisation).where(Organisation.legal_name == "Sabar Fabricators Private Limited")).scalar()
        assert o.source == "self" and o.gstin_last4 == GSTIN[-4:]
        u = db.execute(select(User).where(User.org_id == o.id)).scalar()
        assert u.status.value == "active" and u.phone.endswith(NEW)
        assert db.execute(select(Warehouse).where(Warehouse.org_id == o.id)).scalar().name == "Vatva works"
        assert len(db.execute(select(OrgItem).where(OrgItem.org_id == o.id)).scalars().all()) == 2
        assert {x.purpose for x in db.execute(select(ConsentRecord).where(ConsentRecord.org_id == o.id)).scalars()} == {"terms", "privacy_policy"}
        oid = o.id
    # signed in straight away: the status page and documents work, trading doesn't
    st = c.get("/api/v1/signup/status").json()
    assert st["status"] == "pending_verification" and st["asked"] is None and st["items"]
    assert c.get("/api/v1/company/profile").status_code == 200
    assert c.get("/api/v1/buyer/find").status_code == 403
    assert c.post("/api/v1/signup/submit", json=sent, headers=h).json()["detail"]["code"] == "signup_token"  # one use

    sa = staff("admin@steelx.dev", "super_admin")
    lst = sa.get("/api/v1/admin/signups").json()
    row = next(x for x in (lst["rows"] if isinstance(lst, dict) else lst) if x.get("id") == str(oid))
    assert row and row.get("source") == "self"
    assert apost(sa, f"/api/v1/admin/signups/{oid}/more-info", {"note": "Upload a clearer PAN card please"}).status_code == 200
    assert c.get("/api/v1/signup/status").json()["asked"]["note"] == "Upload a clearer PAN card please"
    assert c.post("/api/v1/signup/reply", json={"note": "Uploaded a new scan just now."}, headers=csrf(c)).status_code == 200
    assert c.get("/api/v1/signup/status").json()["asked"] is None
    assert c.post("/api/v1/signup/resubmit", json={"note": "x" * 6}, headers=csrf(c)).json()["detail"]["code"] == "not_rejected"
    assert apost(sa, f"/api/v1/admin/signups/{oid}/reject", {"reason": "Name doesn't match GST records"}).status_code == 200
    r = c.post("/api/v1/signup/resubmit", json={"note": "Corrected the legal name", "legal_name": "Sabar Fabricators Pvt Ltd", "pin": "382445"},
               headers=csrf(c))
    assert r.json()["status"] == "pending_verification"
    with SessionLocal() as db:
        acts = [x.action for x in db.execute(select(SignupReview).where(SignupReview.org_id == oid).order_by(SignupReview.at)).scalars()]
    assert acts == ["submitted", "more_info", "company_reply", "rejected", "resubmitted"]


def test_number_already_registered_and_login_codes_dont_mix():
    c, v = verified("9800000003")
    assert v.json()["detail"]["code"] == "already_registered"
    # a sign-up code can't be used to sign in
    c2 = TestClient(create_app())
    r = c2.post("/api/v1/signup/otp/request", json={"phone": "9811100001"}).json()
    assert c2.post("/api/v1/auth/otp/verify", json={"challenge_id": r["challenge_id"], "code": r["dev_code"]}).status_code == 400


def test_duplicate_gstin_refused():
    c, v = verified()
    tok = v.json()["signup_token"]
    assert c.post("/api/v1/signup/submit", json=body(c, tok), headers={"X-Signup-Token": tok}).status_code == 200
    c2, v2 = verified("9876509999")
    r = c2.post("/api/v1/signup/lookup", json={"gstin": GSTIN}, headers={"X-Signup-Token": v2.json()["signup_token"]})
    assert r.json()["detail"]["code"] == "gstin_registered"


def test_approved_company_has_no_status_page():
    c = TestClient(create_app())
    assert otp_login(c, "+919800000003").status_code == 200
    assert c.get("/api/v1/signup/status").status_code == 403

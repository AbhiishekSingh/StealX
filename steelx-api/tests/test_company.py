"""Every company user (§1): profile with documents, my activity, help & support, profile change requests via support."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Organisation
from app.models_admin import InboxItem, OrgItem
from tests.conftest import csrf
from tests.test_admin import post as apost, staff
from tests.test_buyer import OTHER_BUYER, OWNER, PM, UNVERIFIED, company, master, post

pytestmark = pytest.mark.usefixtures("demo")
ST_OWNER, ST_ADMIN = "+919800000001", "+919800000002"


def test_profile_for_every_company_user():
    o = company(OWNER).get("/api/v1/company/profile").json()
    assert o["company"]["legal_name"].startswith("Patel") and o["company"]["gstin"].startswith("•")
    assert o["addresses_label"] == "Delivery addresses" and o["can"]["manage"] is True
    assert any(d["mandatory"] for d in o["documents"]) and {d["status"] for d in o["documents"]} <= {"approved", "pending", "missing", "reupload", "rejected", "expired"}
    pm = company(PM).get("/api/v1/company/profile").json()
    assert pm["can"]["manage"] is False
    s = company(ST_ADMIN).get("/api/v1/company/profile").json()
    assert s["addresses_label"] == "Warehouses" and s["items"]
    assert company(UNVERIFIED).get("/api/v1/company/profile").status_code == 200  # pending companies see their sign-up details


def test_document_upload_rules():
    from app.seed_demo import pdf_bytes

    owner, adm = company(ST_OWNER), company(ST_ADMIN)
    f = {"file": ("lic.pdf", pdf_bytes("Trade licence", ["2027"]), "application/pdf")}
    r = owner.post("/api/v1/company/documents", data={"doc_type": "trade_licence"}, files=f, headers=csrf(owner))
    assert r.json()["detail"]["code"] == "expiry_needed"
    r = owner.post("/api/v1/company/documents", data={"doc_type": "trade_licence", "expiry_date": str(date.today() + timedelta(days=300))}, files=f, headers=csrf(owner))
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert owner.post("/api/v1/company/documents", data={"doc_type": "rbi_certificate"}, files=f, headers=csrf(owner)).json()["detail"]["code"] == "bad_doc_type"
    assert adm.post("/api/v1/company/documents", data={"doc_type": "pan_card"}, files=f, headers=csrf(adm)).status_code == 403
    doc = next(d for d in owner.get("/api/v1/company/profile").json()["documents"] if d["type"] == "trade_licence")
    assert owner.get(f"/api/v1/company/documents/{doc['id']}/file").content.startswith(b"%PDF")
    assert company(OWNER).get(f"/api/v1/company/documents/{doc['id']}/file").status_code == 404


def test_my_activity_is_only_mine():
    pm = company(PM)
    rows = pm.get("/api/v1/company/activity").json()["rows"]
    assert rows and all(r["action"] for r in rows)
    owner = company(OWNER)
    post(owner, "/api/v1/company/tickets", {"kind": "question", "subject": "How do EMIs work", "body": "Please explain the EMI schedule."})
    assert not any(r["action"] == "support.ticket" for r in pm.get("/api/v1/company/activity").json()["rows"])
    assert any(r["action"] == "support.ticket" for r in owner.get("/api/v1/company/activity").json()["rows"])


def test_support_ticket_and_profile_change_flow():
    owner, pm = company(OWNER), company(PM)
    t = post(pm, "/api/v1/company/tickets", {"kind": "problem", "subject": "Can't see a quote", "body": "The quote from Deccan doesn't open."}).json()
    assert t["ticket_no"].startswith("SUP-") and t["status"] == "open"
    beam, angle = master("item", "ismb_200"), master("item", "angle_50")
    assert post(pm, "/api/v1/company/tickets", {"kind": "profile_change", "subject": "Items", "body": "Add beams please.",
                                                 "change": {"items": [str(beam.id)]}}).status_code == 403
    ch = post(owner, "/api/v1/company/tickets", {"kind": "profile_change", "subject": "Update items and minimum order",
                                                  "body": "We now buy beams and angles only.", "change": {"items": [str(beam.id), str(angle.id)], "min_order_qty": 15}})
    assert ch.status_code == 200, ch.text
    assert post(owner, "/api/v1/company/tickets", {"kind": "profile_change", "subject": "Again", "body": "Another change", "change": {"min_order_qty": 5}}).json()["detail"]["code"] == "change_pending"
    other = company(OTHER_BUYER)
    assert other.get(f"/api/v1/company/tickets/{ch.json()['id']}").status_code == 404
    assert owner.get("/api/v1/company/profile").json()["pending_change"]["ticket_no"] == ch.json()["ticket_no"]

    sa = staff("admin@steelx.dev", "super_admin")
    lst = sa.get("/api/v1/admin/support/tickets").json()
    assert {x["ticket_no"] for x in lst} >= {t["ticket_no"], ch.json()["ticket_no"]}
    d = sa.get(f"/api/v1/admin/support/tickets/{ch.json()['id']}").json()
    assert d["change_text"] and d["current_text"] and d["can_manage"]
    r = apost(sa, f"/api/v1/admin/support/tickets/{t['id']}/reply", {"body": "Fixed, please try again.", "status": "resolved"})
    assert r.json()["status"] == "resolved"
    with SessionLocal() as db:
        note = db.execute(select(InboxItem).where(InboxItem.kind == "support_reply")).scalars().all()
    assert note and all(n.link == f"/buyer/support?open={t['id']}" for n in note)
    assert apost(sa, f"/api/v1/admin/support/tickets/{ch.json()['id']}/change", {"apply": True, "reason": "Checked with the owner"}).json()["change_status"] == "applied"
    with SessionLocal() as db:
        org = db.execute(select(Organisation).where(Organisation.legal_name.ilike("Patel%"))).scalar()
        items = {i for i in db.execute(select(OrgItem.item_id).where(OrgItem.org_id == org.id)).scalars()}
    assert items == {beam.id, angle.id} and float(org.min_order_qty) == 15
    assert apost(sa, f"/api/v1/admin/support/tickets/{ch.json()['id']}/change", {"apply": True, "reason": "again"}).status_code == 409
    officer = staff("officer@steelx.dev", "verification_officer")
    assert officer.get("/api/v1/admin/support/tickets").status_code == 200  # Companies: view
    assert apost(officer, f"/api/v1/admin/support/tickets/{t['id']}/close").status_code == 403
    assert post(pm, f"/api/v1/company/tickets/{t['id']}/reply", {"body": "Works now, thanks"}).json()["status"] == "open"
    assert post(pm, f"/api/v1/company/tickets/{t['id']}/close").json()["status"] == "closed"


def test_pending_company_can_ask_support():
    un = company(UNVERIFIED)
    r = post(un, "/api/v1/company/tickets", {"kind": "question", "subject": "When will we be approved", "body": "We uploaded everything yesterday."})
    assert r.status_code == 200

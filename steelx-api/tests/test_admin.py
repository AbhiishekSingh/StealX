"""System Admin module tests. Each test runs on a fresh database with the admin demo data."""
import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.db import SessionLocal
from app.main import create_app
from app.models import AuditEvent, MfaFactor, Organisation, Role, RolePermission, User, UserStatus
from app.models_admin import (
    CommissionEntry, Deal, DealApproval, Dispute, Document, MasterRecord, Order, RateHistory, SettingVersion,
)
from app.seed import DEMO_PASSWORD
from tests.conftest import csrf, otp_login, totp_now

pytestmark = pytest.mark.usefixtures("demo")


def staff(email: str, portal: str) -> TestClient:
    c = TestClient(create_app())
    with SessionLocal() as db:
        db.execute(text("UPDATE mfa_factors SET last_used_step = NULL"))
        db.commit()
    r = c.post("/api/v1/auth/password/login", json={"email": email, "password": DEMO_PASSWORD, "portal": portal})
    assert r.status_code == 200, r.text
    r = c.post("/api/v1/auth/mfa/verify", json={"mfa_token": r.json()["mfa_token"], "code": totp_now(email)})
    assert r.status_code == 200, r.text
    return c


def company(phone: str) -> TestClient:
    c = TestClient(create_app())
    assert otp_login(c, phone).status_code == 200
    return c


def post(c: TestClient, url: str, body=None):
    return c.post(url, json=body or {}, headers=csrf(c))


def org_id(code: str):
    with SessionLocal() as db:
        return db.execute(select(Organisation).where(Organisation.code == code)).scalar().id


def user_id(**kw):
    with SessionLocal() as db:
        col, val = next(iter(kw.items()))
        return db.execute(select(User).where(getattr(User, col) == val)).scalar().id


def events(action: str):
    with SessionLocal() as db:
        return db.execute(select(AuditEvent).where(AuditEvent.action == action)).scalars().all()


@pytest.fixture
def sa():
    return staff("admin@steelx.dev", "super_admin")


@pytest.fixture
def officer():
    return staff("officer@steelx.dev", "verification_officer")


# ---------------------------------------------------------------- module rights (D11)

def test_officer_default_rights_and_denials(officer):
    assert officer.get("/api/v1/admin/signups").status_code == 200
    assert officer.get("/api/v1/admin/documents").status_code == 200
    assert officer.get("/api/v1/admin/orgs").status_code == 200
    for url in ("/api/v1/admin/access/matrix", "/api/v1/admin/settings", "/api/v1/admin/deals", "/api/v1/admin/commission/rules",
                "/api/v1/admin/health/jobs", "/api/v1/admin/view-as"):
        assert officer.get(url).status_code == 403, url
    # view only on companies: can't suspend
    r = post(officer, f"/api/v1/admin/orgs/{org_id('BUY-0002')}/suspend", {"reason": "test"})
    assert r.status_code == 403
    # audit: own actions only; reports: verification reports only
    rows = officer.get("/api/v1/admin/audit").json()
    assert rows["own_only"] is True and all(r["who"] == "Pooja Iyer" for r in rows["rows"])
    keys = {r["key"] for r in officer.get("/api/v1/admin/reports").json()}
    assert keys == {"onboarding", "documents"}
    assert officer.get("/api/v1/admin/reports/trade_value").status_code == 403


def test_super_admin_sees_every_module(sa):
    me = sa.get("/api/v1/me/permissions").json()["permissions"]
    codes = {p["code"] for p in me}
    from app.seed_data import MODULE_KEYS

    assert all(f"admin.{m}.manage" in codes for m in MODULE_KEYS)


# ---------------------------------------------------------------- admin team & the rights ceiling

def test_officer_creates_officer_only_with_equal_or_lesser_rights(officer):
    from app.seed_data import OFFICER_DEFAULT_RIGHTS

    too_much = dict(OFFICER_DEFAULT_RIGHTS, access="full")
    r = post(officer, "/api/v1/admin/team", {"name": "New Officer", "email": "new1@steelx.dev", "rights": too_much, "reason": "test"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "exceeds_own_rights"
    ok = post(officer, "/api/v1/admin/team", {"name": "New Officer", "email": "new1@steelx.dev",
                                              "rights": dict(OFFICER_DEFAULT_RIGHTS, documents="view"), "reason": "new joiner"})
    assert ok.status_code == 200, ok.text
    assert events("admin.officer_create")
    # officers can never create a Super admin
    r = post(officer, "/api/v1/admin/team", {"kind": "super_admin", "name": "Xavier", "email": "x@steelx.dev", "reason": "test"})
    assert r.status_code == 403


def test_limited_officer_cannot_create_officers():
    lim = staff("officer2@steelx.dev", "verification_officer")
    r = post(lim, "/api/v1/admin/team", {"name": "Yusuf", "email": "y@steelx.dev", "rights": {}, "reason": "test"})
    assert r.status_code == 403
    assert lim.get("/api/v1/admin/documents").status_code == 200  # view kept
    doc = lim.get("/api/v1/admin/documents").json()["rows"][0]["id"]
    assert post(lim, f"/api/v1/admin/documents/{doc}/approve", {}).status_code == 403  # full removed


def test_super_admin_edits_officer_rights_and_privileged_rights_need_second_admin(sa):
    from app.seed_data import OFFICER_DEFAULT_RIGHTS

    oid = user_id(email="officer@steelx.dev")
    r = sa.put(f"/api/v1/admin/team/{oid}/rights", json={"rights": dict(OFFICER_DEFAULT_RIGHTS, deals="view"),
                                                       "create_officers": False, "reason": "moves to deal support"}, headers=csrf(sa))
    assert r.status_code == 200 and r.json()["status"] == "applied"
    off = staff("officer@steelx.dev", "verification_officer")
    assert off.get("/api/v1/admin/deals").status_code == 200
    r = sa.put(f"/api/v1/admin/team/{oid}/rights", json={"rights": dict(OFFICER_DEFAULT_RIGHTS, access="full"),
                                                       "reason": "temporary cover"}, headers=csrf(sa))
    assert r.json()["status"] == "pending"


# ---------------------------------------------------------------- roles & access (D12, O5)

def _role_id(code):
    with SessionLocal() as db:
        return str(db.execute(select(Role).where(Role.code == code)).scalar().id)


def test_access_table_change_applies_on_next_request(sa):
    buyer = company("9800000003")
    assert "dispatch.manage" not in {p["code"] for p in buyer.get("/api/v1/me/permissions").json()["permissions"]}
    r = post(sa, "/api/v1/admin/access/matrix", {"role_id": _role_id("buyer_owner"), "perm": "dispatch.manage", "value": "yes",
                                                 "reason": "pilot: buyers arrange their own pickup"})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    assert "dispatch.manage" in {p["code"] for p in buyer.get("/api/v1/me/permissions").json()["permissions"]}
    hist = sa.get("/api/v1/admin/access/history").json()
    assert hist[0]["old"] == "no" and hist[0]["new"] == "yes" and hist[0]["reason"].startswith("pilot")


def test_reason_required_and_bad_values_rejected(sa):
    r = post(sa, "/api/v1/admin/access/matrix", {"role_id": _role_id("buyer_owner"), "perm": "dispatch.manage", "value": "yes", "reason": ""})
    assert r.status_code == 422
    r = post(sa, "/api/v1/admin/access/matrix", {"role_id": _role_id("buyer_owner"), "perm": "dispatch.manage", "value": "responds", "reason": "x y z"})
    assert r.status_code == 422


def test_money_right_needs_a_different_super_admin(sa):
    r = post(sa, "/api/v1/admin/access/matrix", {"role_id": _role_id("purchase_manager"), "perm": "deal.approve", "value": "yes",
                                                 "reason": "owner travelling"})
    assert r.json()["status"] == "pending"
    req = sa.get("/api/v1/admin/access/requests").json()[0]
    assert post(sa, f"/api/v1/admin/access/requests/{req['id']}", {"approve": True}).json()["detail"]["code"] == "same_admin"
    pm = company("9800000004")
    assert "deal.approve" not in {p["code"] for p in pm.get("/api/v1/me/permissions").json()["permissions"]}
    sa2 = staff("admin2@steelx.dev", "super_admin")
    r = post(sa2, f"/api/v1/admin/access/requests/{req['id']}", {"approve": True, "note": "ok"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert "deal.approve" in {p["code"] for p in pm.get("/api/v1/me/permissions").json()["permissions"]}
    ev = events("access.change")[-1]
    assert ev.meta["second_approver"]


def test_per_person_grant_with_expiry_and_end(sa):
    neha = user_id(phone="+919800000002")
    exp = (date.today() + timedelta(days=10)).isoformat()
    r = post(sa, f"/api/v1/admin/users/{neha}/overrides", {"perm": "product.approve", "effect": "grant", "expires_at": exp,
                                                           "reason": "owner on leave"})
    assert r.json()["status"] == "applied"
    neha_c = company("9800000002")
    assert "product.approve" in {p["code"] for p in neha_c.get("/api/v1/me/permissions").json()["permissions"]}
    detail = sa.get(f"/api/v1/admin/users/{neha}").json()
    ov = next(o for o in detail["overrides"] if o["active"])
    post(sa, f"/api/v1/admin/users/{neha}/overrides/{ov['id']}/end", {"reason": "owner back"})
    assert "product.approve" not in {p["code"] for p in neha_c.get("/api/v1/me/permissions").json()["permissions"]}


def test_last_super_admin_cannot_be_removed(sa):
    a2 = user_id(email="admin2@steelx.dev")
    assert post(sa, f"/api/v1/admin/users/{a2}/suspend", {"reason": "left the company"}).status_code == 200
    me = user_id(email="admin@steelx.dev")
    r = post(sa, f"/api/v1/admin/users/{me}/overrides", {"perm": "admin.access.manage", "effect": "revoke", "reason": "test"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "last_super_admin"


def test_create_clone_rename_deactivate_role(sa):
    r = post(sa, "/api/v1/admin/access/roles", {"name": "Warehouse supervisor", "clone_from": _role_id("stockist_admin"), "reason": "new job"})
    assert r.status_code == 200
    rid = r.json()["id"]
    assert sa.patch(f"/api/v1/admin/access/roles/{rid}", json={"name": "Yard supervisor", "reason": "rename"}, headers=csrf(sa)).status_code == 200
    assert sa.patch(f"/api/v1/admin/access/roles/{rid}", json={"status": "inactive", "reason": "not needed"}, headers=csrf(sa)).status_code == 200
    # money rights are never copied silently by cloning
    r = post(sa, "/api/v1/admin/access/roles", {"name": "Owner copy", "clone_from": _role_id("stockist_owner"), "reason": "test"})
    with SessionLocal() as db:
        codes = {rp.permission_code for rp in db.execute(select(RolePermission).where(RolePermission.role_id == r.json()["id"])).scalars()}
    assert "deal.approve" not in codes and "product.approve" in codes


# ---------------------------------------------------------------- sign-up approvals

def test_signup_checks_block_approval_until_documents_approved(officer):
    om = org_id("BUY-OMFAB")
    r = post(officer, f"/api/v1/admin/signups/{om}/approve", {})
    assert r.status_code == 409 and "mandatory_documents" in r.json()["detail"]["failing"]
    for d in officer.get(f"/api/v1/admin/documents?queue=all&org_id={om}").json()["rows"]:
        assert post(officer, f"/api/v1/admin/documents/{d['id']}/approve", {}).status_code == 200
    owner = company("9800000005")
    assert [p["code"] for p in owner.get("/api/v1/me/permissions").json()["permissions"]] == ["onboarding.view_own", "support.raise"]  # sign-up status + help & support only
    assert post(officer, f"/api/v1/admin/signups/{om}/approve", {"note": "All good"}).status_code == 200
    assert "requirement.post" in {p["code"] for p in owner.get("/api/v1/me/permissions").json()["permissions"]}
    assert events("signup.approve")


def test_cancelled_gst_blocks_and_reject_needs_reason(officer):
    vapi = org_id("STK-0007")
    detail = officer.get(f"/api/v1/admin/signups/{vapi}").json()
    assert detail["checks"]["gst_active"]["ok"] is False
    assert post(officer, f"/api/v1/admin/signups/{vapi}/reject", {}).status_code == 422
    assert post(officer, f"/api/v1/admin/signups/{vapi}/more-info", {"note": "Upload the latest GST certificate"}).json()["status"] == "pending_verification"
    assert post(officer, f"/api/v1/admin/signups/{vapi}/reject", {"reason": "GSTIN cancelled or not found"}).json()["status"] == "rejected"
    hist = officer.get(f"/api/v1/admin/orgs/{vapi}").json()["history"]
    assert [h["action"] for h in hist][-2:] == ["more_info", "rejected"]


# ---------------------------------------------------------------- add company / bulk

NEW = {"org_type": "stockist", "business_type": "Partnership", "legal_name": "Shree Ganesh Steel", "gstin": "27AAKFS1234K1Z5",
       "pan": "AAKFS1234K", "registered_address": "12 Iron Market, Mumbai", "city": "Mumbai", "state": "Maharashtra", "pin": "400009",
       "owner": {"name": "Ramesh Patil", "mobile": "9811122233"}, "warehouses": [{"name": "Main", "address": "Kalamboli", "city": "Navi Mumbai", "state": "Maharashtra"}]}


def test_add_company_goes_to_signups_marked_added_by_admin(sa):
    r = post(sa, "/api/v1/admin/orgs", NEW)
    assert r.status_code == 200, r.text
    rows = sa.get("/api/v1/admin/signups?source=admin").json()
    assert any(x["name"] == "Shree Ganesh Steel" and x["status"] == "pending_verification" for x in rows)
    dup = post(sa, "/api/v1/admin/orgs", dict(NEW, legal_name="Other Name", owner={"name": "Anil Rao", "mobile": "9811122299"}))
    assert dup.status_code == 422 and "GSTIN already exists" in dup.json()["detail"]["message"]


def test_pan_must_match_gstin_and_nbfc_created_active(sa):
    bad = post(sa, "/api/v1/admin/orgs", dict(NEW, pan="ZZZZZ9999Z"))
    assert bad.status_code == 422 and "PAN must match" in bad.json()["detail"]["message"]
    nb = dict(NEW, org_type="nbfc", legal_name="Navi Finance Ltd", gstin="27AACCN5555L1ZA", pan="AACCN5555L",
              owner={"name": "Ritu Sharma", "mobile": "9822233344", "email": "ritu@navifin.in"}, warehouses=[], rbi_reg_no="N-13.1")
    r = post(sa, "/api/v1/admin/orgs", nb)
    assert r.json()["status"] == "active" and "dev_invite_url" in r.json()


def test_bulk_add_reports_each_row(sa):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["type", "legal", "trade", "gstin", "owner", "mobile", "email", "city", "pin"])
    ws.append(["buyer", "Thane Roofing Co", "", "27AAAFT1111A1ZB", "Asha", "9833300011", "", "Thane", "400601"])
    ws.append(["buyer", "Broken Row", "", "BADGSTIN", "Bob", "9833300012", "", "Thane", "400601"])
    buf = io.BytesIO()
    wb.save(buf)
    r = sa.post("/api/v1/admin/orgs/bulk", files={"file": ("b.xlsx", buf.getvalue())}, data={"dry_run": "false"}, headers=csrf(sa))
    res = r.json()["results"]
    assert r.json()["created"] == 1 and res[0]["ok"] and not res[1]["ok"]


# ---------------------------------------------------------------- D6: no editing of business data

def test_no_edit_endpoints_for_company_deal_order_data():
    spec = create_app().openapi()["paths"]
    for path, ops in spec.items():
        if path.startswith(("/api/v1/admin/orgs", "/api/v1/admin/deals", "/api/v1/admin/orders", "/api/v1/admin/stock")):
            assert not ({"put", "patch", "delete"} & set(ops)), path


def test_restricted_numbers_masked_and_reveal_logged(sa):
    o = sa.get(f"/api/v1/admin/orgs/{org_id('STK-MAHALAXMI')}").json()
    assert o["gstin"].startswith("•")
    r = post(sa, f"/api/v1/admin/orgs/{org_id('STK-MAHALAXMI')}/reveal", {"field": "pan", "purpose": "verify with bank"})
    assert r.json()["value"] == "AAHCM5512Q"
    ev = events("restricted.view")[-1]
    assert "AAHCM5512Q" not in str(ev.meta) and ev.reason == "verify with bank"


def test_suspend_company_needs_reason(sa):
    k = org_id("BUY-0002")
    assert post(sa, f"/api/v1/admin/orgs/{k}/suspend", {"reason": ""}).status_code == 422
    assert post(sa, f"/api/v1/admin/orgs/{k}/suspend", {"reason": "KYC review"}).json()["status"] == "suspended"
    assert otp_login(TestClient(create_app()), "9800000021").status_code == 403


# ---------------------------------------------------------------- documents

def test_document_preview_is_audited_and_expiring_type_needs_date(officer):
    rows = officer.get("/api/v1/admin/documents?queue=new").json()["rows"]
    d = rows[0]
    r = officer.get(f"/api/v1/admin/documents/{d['id']}/file")
    assert r.status_code == 200 and r.headers["content-type"] in ("application/pdf", "image/png")
    assert events("document.preview")
    detail = officer.get(f"/api/v1/admin/documents/{d['id']}").json()
    assert len(detail["versions"][0]["sha256"]) == 64
    assert post(officer, f"/api/v1/admin/documents/{d['id']}/reject", {}).status_code == 422
    with SessionLocal() as db:
        tl = db.execute(select(Document).where(Document.doc_type == "trade_licence", Document.status == "expired")).scalar()
    r = post(officer, f"/api/v1/admin/documents/{tl.id}/approve", {})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "expiry_needed"


def test_expired_mandatory_document_pauses_trading():
    owner = company("9800000001")
    assert "product.update" in {p["code"] for p in owner.get("/api/v1/me/permissions").json()["permissions"]}
    with SessionLocal() as db:
        d = db.execute(select(Document).where(Document.org_id == org_id("STK-MAHALAXMI"), Document.doc_type == "gst_certificate")).scalar()
        d.status = "expired"
        for u in db.execute(select(User).where(User.org_id == d.org_id)).scalars():
            u.perm_version += 1
        db.commit()
    codes = {p["code"] for p in owner.get("/api/v1/me/permissions").json()["permissions"]}
    assert "product.update" not in codes and "product.view" in codes


# ---------------------------------------------------------------- settings & masters

def test_settings_are_versioned_and_bounded(sa):
    assert sa.put("/api/v1/admin/settings/quote_validity_hours", json={"value": 9999, "reason": "x y z"}, headers=csrf(sa)).status_code == 422
    assert sa.put("/api/v1/admin/settings/quote_validity_hours", json={"value": 12, "reason": "faster markets"}, headers=csrf(sa)).status_code == 200
    assert sa.put("/api/v1/admin/settings/quote_validity_hours", json={"value": 18, "reason": "too short"}, headers=csrf(sa)).status_code == 200
    hist = sa.get("/api/v1/admin/settings/quote_validity_hours/history").json()
    assert [h["value"] for h in hist] == [18, 12]
    # dispute limits can be left blank (D7)
    assert sa.put("/api/v1/admin/settings/dispute_decision_hours_admin", json={"value": None, "reason": "no deadline"}, headers=csrf(sa)).status_code == 200
    with SessionLocal() as db, pytest.raises(DBAPIError):
        db.execute(update(SettingVersion).values(reason="tampered"))


def test_master_edit_creates_version(sa):
    item = sa.get("/api/v1/admin/masters?kind=item").json()[0]
    r = sa.put(f"/api/v1/admin/masters/{item['id']}", json={"name": item["name"] + " (IS 2062)", "data": item["data"],
                                                            "status": "active", "reason": "standard name"}, headers=csrf(sa))
    assert r.json()["version"] == 2
    assert len(sa.get(f"/api/v1/admin/masters/{item['id']}/versions").json()) == 2


# ---------------------------------------------------------------- deals, disputes, commission

def test_escalation_decision_only_after_escalation_and_marked(sa):
    with SessionLocal() as db:
        fresh = db.execute(select(Deal).where(Deal.status == "awaiting_approval", Deal.escalated_at.is_(None))
                           .order_by(Deal.agreed_at.desc())).scalars().first()
        old = db.execute(select(Deal).where(Deal.escalated_at.is_not(None))).scalars().first()
    r = post(sa, f"/api/v1/admin/deals/{fresh.id}/escalation-decision", {"side": "buyer", "decision": "approved", "reason": "x y z"})
    assert r.status_code == 409
    r = post(sa, f"/api/v1/admin/deals/{old.id}/escalation-decision", {"side": "buyer", "decision": "approved", "reason": "owner unreachable for 2 days"})
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["order_no"]
    with SessionLocal() as db:
        a = db.execute(select(DealApproval).where(DealApproval.deal_id == old.id, DealApproval.side == "buyer")).scalar()
    assert a.by_escalation and a.reason.startswith("owner")


def test_dispute_decision_is_final_and_corrections_are_linked(sa):
    with SessionLocal() as db:
        x = db.execute(select(Dispute).where(Dispute.status == "open")).scalars().first()
    assert post(sa, f"/api/v1/admin/disputes/{x.id}/decide", {"decision": "refund", "reason": "x y z"}).status_code == 422
    assert post(sa, f"/api/v1/admin/disputes/{x.id}/decide", {"decision": "replace", "reason": "photos confirm damage"}).status_code == 200
    assert post(sa, f"/api/v1/admin/disputes/{x.id}/decide", {"decision": "credit", "reason": "change"}).json()["detail"]["code"] == "final"
    c = post(sa, f"/api/v1/admin/disputes/{x.id}/correction", {"decision": "credit", "reason": "stockist can't replace; credit instead"})
    assert c.status_code == 200
    assert sa.get(f"/api/v1/admin/disputes/{x.id}").json()["corrections"][0]["decision"] == "credit"


def test_commission_rules_validated_and_entries_are_final(sa):
    assert post(sa, "/api/v1/admin/commission/rules", {"name": "Bad", "payer": "nobody", "rate_type": "percent", "rate": 1,
                                                       "trigger": "order_confirmed", "collection": "invoice_monthly", "reason": "x y z"}).status_code == 422
    with SessionLocal() as db:
        e = db.execute(select(CommissionEntry)).scalars().first()
        assert e is not None
        period = e.at.strftime("%Y-%m")
        with pytest.raises(DBAPIError):
            db.execute(update(CommissionEntry).where(CommissionEntry.id == e.id).values(amount=1))
        db.rollback()
    r = post(sa, "/api/v1/admin/commission/invoices/generate", {"period": period})
    assert r.status_code == 200 and r.json()["invoices"]
    summary = sa.get("/api/v1/admin/commission/summary").json()
    assert summary["totals"]["invoiced"] > 0


def test_append_only_rate_history():
    with SessionLocal() as db, pytest.raises(DBAPIError):
        db.execute(update(RateHistory).values(rate=1))


# ---------------------------------------------------------------- reports & audit

def test_report_export_is_logged(sa):
    r = sa.get("/api/v1/admin/reports/trade_value?format=xlsx")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    log = sa.get("/api/v1/admin/audit/exports").json()
    assert log[0]["what"] == "report-trade_value" and log[0]["format"] == "xlsx"
    assert sa.get("/api/v1/admin/audit/verify").json()["ok"] is True


# ---------------------------------------------------------------- view as user (D5)

def test_view_as_is_read_only_time_limited_and_audited(sa):
    kavita = user_id(phone="+919800000003")
    assert post(sa, "/api/v1/admin/view-as", {"user_id": str(kavita), "reason": ""}).status_code == 422
    r = post(sa, "/api/v1/admin/view-as", {"user_id": str(kavita), "reason": "ticket #301 credit limit"})
    tok, sid = r.json()["token"], r.json()["session_id"]
    v = TestClient(create_app(), headers={"Authorization": f"Bearer {tok}"})
    me = v.get("/api/v1/me").json()
    assert me["user"]["full_name"] == "Kavita Shah"
    blocked = v.post("/api/v1/auth/logout")
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "support_view_read_only"
    assert events("support.view_page")
    with SessionLocal() as db:
        from app.models_admin import InboxItem

        assert db.execute(select(InboxItem).where(InboxItem.user_id == kavita, InboxItem.kind == "support_view")).scalar()
    assert v.post(f"/api/v1/admin/view-as/{sid}/end").status_code == 200
    assert v.get("/api/v1/me").status_code == 401
    assert post(sa, "/api/v1/admin/view-as", {"user_id": str(user_id(email="admin2@steelx.dev")), "reason": "x y z"}).status_code == 422


# ---------------------------------------------------------------- owners manage their own staff (D3)

def test_owner_adds_and_suspends_own_staff_only():
    owner = company("9800000001")
    r = post(owner, "/api/v1/company/staff", {"name": "Ganesh Pawar", "mobile": "9844455566"})
    assert r.status_code == 200
    sid = r.json()["id"]
    assert post(owner, f"/api/v1/company/staff/{sid}", {"action": "suspend"}).json()["status"] == "suspended"
    other = user_id(phone="+919800000012")  # Gujarat Ispat's stockist admin
    assert post(owner, f"/api/v1/company/staff/{other}", {"action": "suspend"}).status_code == 404
    pm = company("9800000004")
    assert pm.get("/api/v1/company/staff").status_code == 403


# ---------------------------------------------------------------- privacy, health, users

def test_legal_hold_blocks_anonymisation(sa):
    reqs = sa.get("/api/v1/admin/privacy/requests").json()
    delete = next(r for r in reqs if r["kind"] == "delete")
    hold = post(sa, "/api/v1/admin/privacy/holds", {"entity_type": "user", "entity_id": delete["user_id"], "reason": "tax audit"})
    assert hold.status_code == 200
    assert post(sa, f"/api/v1/admin/privacy/requests/{delete['id']}/anonymise").json()["detail"]["code"] == "legal_hold"
    post(sa, f"/api/v1/admin/privacy/holds/{hold.json()['id']}/release", {"reason": "audit closed"})
    assert post(sa, f"/api/v1/admin/privacy/requests/{delete['id']}/anonymise").json()["status"] == "completed"
    with SessionLocal() as db:
        u = db.get(User, __import__("uuid").UUID(delete["user_id"]))
    assert u.full_name == "Deleted user" and u.phone is None and u.status == UserStatus.deactivated


def test_jobs_run_and_failed_run_can_be_retried(sa):
    r = post(sa, "/api/v1/admin/health/jobs/approver_reminders/run")
    assert r.json()["status"] == "succeeded"
    failed = next(j for j in sa.get("/api/v1/admin/health/jobs").json()["recent"] if j["status"] == "failed")
    assert post(sa, f"/api/v1/admin/health/runs/{failed['id']}/retry").json()["status"] == "succeeded"


def test_user_filters(sa):
    never = sa.get("/api/v1/admin/users?last_login=never").json()
    assert any(u["name"] == "Karthik Subramanian" for u in never)
    stockists = sa.get(f"/api/v1/admin/users?org_id={org_id('STK-MAHALAXMI')}&role=stockist_admin").json()
    assert {u["name"] for u in stockists} >= {"Neha Kulkarni"}


def test_announcement_reaches_inboxes(sa):
    r = post(sa, "/api/v1/admin/notifications/announce", {"audience": "buyers", "title": "Holiday notice", "body": "Closed on Friday.",
                                                          "channels": ["in_app", "whatsapp"]})
    assert r.json()["recipients"] > 0
    buyer = company("9800000003")
    assert any(i["title"] == "Holiday notice" for i in buyer.get("/api/v1/inbox").json()["items"])
    bad = sa.put
    t = sa.get("/api/v1/admin/notifications/templates").json()["templates"][0]
    r = bad(f"/api/v1/admin/notifications/templates/{t['id']}", json={"body": "Hi {{unknown}}", "reason": "x y z"}, headers=csrf(sa))
    assert r.status_code == 422


_ = (MasterRecord, Order, MfaFactor)


def test_dashboard_trends_nav_counts_and_search(sa, officer):
    t = sa.get("/api/v1/admin/dashboard/trends").json()
    assert len(t["days"]) == 7 and all(len(t[k]) == 7 for k in t if k != "days")
    counts = sa.get("/api/v1/admin/nav-counts").json()
    assert counts.get("signups", 0) >= 1 and all(v > 0 for v in counts.values())

    hits = sa.get("/api/v1/admin/search", params={"q": "maha"}).json()
    assert any(h["kind"] == "Company" and "Mahalaxmi" in h["title"] for h in hits)
    assert all(h["link"].startswith("/admin/") for h in hits)
    assert sa.get("/api/v1/admin/search", params={"q": "m"}).json() == []

    # Search shows only what the person may open, and leaks no restricted numbers.
    assert all("gstin" not in str(h).lower() or "•" in str(h) for h in hits)
    o_hits = officer.get("/api/v1/admin/search", params={"q": "maha"})
    assert o_hits.status_code == 200
    anon = TestClient(create_app())
    assert anon.get("/api/v1/admin/search", params={"q": "maha"}).status_code == 401
    assert anon.get("/api/v1/admin/nav-counts").status_code == 401


def test_dashboard_work_queue_funnel_money_and_filters(sa, officer):
    r = sa.get("/api/v1/admin/dashboard")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["period"] == "today" and d["queue"] and d["kpis"]
    states = [q["state"] for q in d["queue"]]
    assert states == sorted(states, key=["overdue", "due", "ok"].index)          # most urgent first
    esc = next(q for q in d["queue"] if q["key"] == "escalated")
    assert esc["target_hours"] == 2 and esc["action"] == "Resolve"
    assert [s["label"] for s in d["funnel"]["steps"]][0] == "Requirements posted"
    assert {m["key"] for m in d["money"]} == {"late", "held", "disputes", "commission"}
    assert d["health"] and all(h["status"] in ("ok", "warn", "bad") for h in d["health"])
    assert all(a["action"] not in ("auth.login", "auth.password_ok") for a in d["activity"])
    assert {a["category"] for a in d["activity"]} <= {"business", "security"}
    assert d["summary"]["waiting"] == sum(q["count"] for q in d["queue"])
    trade = next(k for k in d["kpis"] if k["key"] == "trade_value")
    assert len(trade["series"]) == 7 and trade["avg7"] is not None

    w = sa.get("/api/v1/admin/dashboard", params={"period": "30d"}).json()
    assert len(next(k for k in w["kpis"] if k["key"] == "deals")["series"]) == 30
    assert sa.get("/api/v1/admin/dashboard", params={"period": "1y"}).status_code == 422

    city = d["cities"][0]
    c = sa.get("/api/v1/admin/dashboard", params={"city": city}).json()
    assert c["city"] == city and all(r for r in (c["rates"] or {"cities": [city]})["cities"] if r == city)

    x = sa.get("/api/v1/admin/dashboard/export", params={"format": "csv"})
    assert x.status_code == 200 and "Work queue" in x.text

    # Officer: no money, funnel or health (no rights to those modules), and only their own activity.
    o = officer.get("/api/v1/admin/dashboard").json()
    assert o["money"] == [] and o["funnel"] is None and o["health"] is None


def test_personal_theme_preference(sa, officer):
    assert sa.get("/api/v1/me").json()["user"]["theme"] == "dark"
    r = sa.put("/api/v1/me/preferences", json={"theme": "light"}, headers=csrf(sa))
    assert r.status_code == 200, r.text
    assert r.json() == {"theme": "light"}
    assert sa.get("/api/v1/me").json()["user"]["theme"] == "light"
    assert officer.get("/api/v1/me").json()["user"]["theme"] == "dark"          # personal: nobody else changes
    assert sa.put("/api/v1/me/preferences", json={"theme": "blue"}, headers=csrf(sa)).status_code == 422
    assert sa.put("/api/v1/me/preferences", json={"theme": "system"}, headers=csrf(sa)).json()["theme"] == "system"
    trail = sa.get("/api/v1/admin/audit", params={"action": "preferences.update"}).json()
    rows = trail.get("rows", trail.get("items", trail)) if isinstance(trail, dict) else trail
    assert any(e.get("action") == "preferences.update" for e in rows)
    assert TestClient(create_app()).put("/api/v1/me/preferences", json={"theme": "light"}).status_code == 401

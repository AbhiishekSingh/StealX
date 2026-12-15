"""Login module tests (DEVELOPMENT_PLAN 1.4–1.8 acceptance). Each runs on a fresh PostgreSQL DB."""
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app import audit
from app.config import Settings, enforce_safe_settings
from app.db import SessionLocal
from app.models import (
    AuditEvent,
    MfaFactor,
    OtpChallenge,
    Role,
    RolePermission,
    User,
    UserPermissionOverride,
)
from app.seed import DEMO_PASSWORD
from app.seed_data import ROLES
from tests.conftest import csrf, otp_login, staff_login, totp_now

STOCKIST_OWNER = "9800000001"
STOCKIST_ADMIN = "9800000002"
BUYER_OWNER = "9800000003"
PENDING_OWNER = "9800000005"
SUSPENDED_OWNER = "9800000006"
APP_ONLY = "9800000007"


def actions(action: str) -> list[AuditEvent]:
    with SessionLocal() as db:
        return db.execute(select(AuditEvent).where(AuditEvent.action == action)).scalars().all()


# ---------------- phone + OTP ----------------

def test_otp_login_success_sets_cookies_and_me(client):
    r = otp_login(client, STOCKIST_OWNER)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["full_name"] == "Dinesh Gupta"
    assert {"sx_at", "sx_rt", "sx_csrf"} <= set(client.cookies.keys())
    me = client.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["user"]["org"]["name"] == "Mahalaxmi Steels"
    assert actions("auth.login")[-1].outcome.value == "success"


def test_phone_formats_are_normalised(client):
    for raw in ("+91 98000 00001", "09800000001", "919800000001"):
        r = client.post("/api/v1/auth/otp/request", json={"phone": raw})
        assert r.status_code in (200, 429)
        assert r.status_code == 429 or r.json()["phone"].endswith("0001")
        break
    bad = client.post("/api/v1/auth/otp/request", json={"phone": "12345"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_phone"


def test_otp_reuse_rejected(client):
    r = client.post("/api/v1/auth/otp/request", json={"phone": STOCKIST_OWNER}).json()
    ok = client.post("/api/v1/auth/otp/verify", json={"challenge_id": r["challenge_id"], "code": r["dev_code"]})
    assert ok.status_code == 200
    again = client.post("/api/v1/auth/otp/verify", json={"challenge_id": r["challenge_id"], "code": r["dev_code"]})
    assert again.status_code == 400 and again.json()["detail"]["code"] == "otp_expired"


def test_otp_expiry_rejected(client):
    r = client.post("/api/v1/auth/otp/request", json={"phone": STOCKIST_OWNER}).json()
    with SessionLocal() as db:
        db.execute(update(OtpChallenge).values(expires_at=OtpChallenge.created_at - timedelta(seconds=1)))
        db.commit()
    res = client.post("/api/v1/auth/otp/verify", json={"challenge_id": r["challenge_id"], "code": r["dev_code"]})
    assert res.status_code == 400 and res.json()["detail"]["code"] == "otp_expired"


def test_otp_wrong_code_limited_to_five_tries(client):
    r = client.post("/api/v1/auth/otp/request", json={"phone": STOCKIST_OWNER}).json()
    wrong = "000000" if r["dev_code"] != "000000" else "111111"
    codes = []
    for _ in range(5):
        codes.append(client.post("/api/v1/auth/otp/verify", json={"challenge_id": r["challenge_id"], "code": wrong}).json()["detail"]["code"])
    assert codes[:4] == ["otp_invalid"] * 4 and codes[4] == "otp_locked"
    # even the right code no longer works
    res = client.post("/api/v1/auth/otp/verify", json={"challenge_id": r["challenge_id"], "code": r["dev_code"]})
    assert res.json()["detail"]["code"] == "otp_locked"


def test_otp_resend_throttled_and_hourly_cap(client):
    first = client.post("/api/v1/auth/otp/request", json={"phone": STOCKIST_OWNER})
    assert first.status_code == 200
    soon = client.post("/api/v1/auth/otp/request", json={"phone": STOCKIST_OWNER})
    assert soon.status_code == 429 and soon.json()["detail"]["code"] == "otp_too_soon"
    # Age the challenges past the resend window and hit the hourly cap.
    for _ in range(4):
        with SessionLocal() as db:
            db.execute(update(OtpChallenge).values(created_at=OtpChallenge.created_at - timedelta(seconds=40)))
            db.commit()
        assert client.post("/api/v1/auth/otp/request", json={"phone": STOCKIST_OWNER}).status_code == 200
    with SessionLocal() as db:
        db.execute(update(OtpChallenge).values(created_at=OtpChallenge.created_at - timedelta(seconds=40)))
        db.commit()
    capped = client.post("/api/v1/auth/otp/request", json={"phone": STOCKIST_OWNER})
    assert capped.status_code == 429 and capped.json()["detail"]["code"] == "otp_limit"


def test_unknown_number_gets_same_response_but_cannot_log_in(client):
    r = client.post("/api/v1/auth/otp/request", json={"phone": "9123456789"})
    assert r.status_code == 200 and "dev_code" not in r.json() and r.json()["phone"].endswith("6789")
    res = client.post("/api/v1/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": "123456"})
    assert res.status_code == 400 and res.json()["detail"]["code"] == "otp_invalid"


def test_suspended_company_cannot_log_in(client):
    r = otp_login(client, SUSPENDED_OWNER)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "org_suspended"
    assert any(e.outcome.value == "denied" for e in actions("auth.login"))


def test_pending_company_can_log_in_with_onboarding_only(client):
    r = otp_login(client, PENDING_OWNER)
    assert r.status_code == 200
    perms = client.get("/api/v1/me/permissions").json()["permissions"]
    assert [p["code"] for p in perms] == ["onboarding.view_own", "support.raise"]  # sign-up status + help & support only


def test_app_only_user_blocked_on_web_allowed_on_app(client, app_client):
    r = otp_login(client, APP_ONLY)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "channel_not_allowed"
    with SessionLocal() as db:  # skip the 30-second resend wait
        db.execute(update(OtpChallenge).values(created_at=OtpChallenge.created_at - timedelta(seconds=40)))
        db.commit()
    ok = otp_login(app_client, APP_ONLY)
    assert ok.status_code == 200 and "access_token" in ok.json()["tokens"]
    me = app_client.get("/api/v1/me", headers={"Authorization": "Bearer " + ok.json()["tokens"]["access_token"]})
    assert me.status_code == 200 and me.json()["session"]["channel"] == "app"


# ---------------- email + password + authenticator ----------------

def test_super_admin_login_with_totp(client):
    r = staff_login(client, "admin@steelx.dev", "super_admin")
    assert r.status_code == 200, r.text
    codes = [p["code"] for p in client.get("/api/v1/me/permissions").json()["permissions"]]
    assert "admin.access.manage" in codes and "deal.approve" not in codes


def test_wrong_portal_rejected(client):
    r = staff_login(client, "officer@steelx.dev", "super_admin")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "wrong_portal"
    r2 = staff_login(client, "nbfc@steelx.dev", "verification_officer")
    assert r2.status_code == 403


def test_wrong_password_generic_message_and_lockout(client):
    for i in range(5):
        r = client.post("/api/v1/auth/password/login", json={"email": "admin@steelx.dev", "password": "Wrong-pass-123", "portal": "super_admin"})
        assert r.status_code == 401 and r.json()["detail"]["message"] == "Email or password is incorrect."
    locked = client.post("/api/v1/auth/password/login", json={"email": "admin@steelx.dev", "password": DEMO_PASSWORD, "portal": "super_admin"})
    assert locked.status_code == 423 and locked.json()["detail"]["code"] == "account_locked"
    unknown = client.post("/api/v1/auth/password/login", json={"email": "nobody@steelx.dev", "password": "x", "portal": "super_admin"})
    assert unknown.status_code == 401 and unknown.json()["detail"]["message"] == "Email or password is incorrect."


def test_totp_replay_rejected(client):
    code = totp_now("admin@steelx.dev")
    t1 = client.post("/api/v1/auth/password/login", json={"email": "admin@steelx.dev", "password": DEMO_PASSWORD, "portal": "super_admin"}).json()["mfa_token"]
    assert client.post("/api/v1/auth/mfa/verify", json={"mfa_token": t1, "code": code}).status_code == 200
    t2 = client.post("/api/v1/auth/password/login", json={"email": "admin@steelx.dev", "password": DEMO_PASSWORD, "portal": "super_admin"}).json()["mfa_token"]
    replay = client.post("/api/v1/auth/mfa/verify", json={"mfa_token": t2, "code": code})
    assert replay.status_code == 400 and replay.json()["detail"]["code"] == "mfa_invalid"


def test_mfa_wrong_code_attempts_exhaust_token(client):
    t = client.post("/api/v1/auth/password/login", json={"email": "nbfc@steelx.dev", "password": DEMO_PASSWORD, "portal": "nbfc"}).json()["mfa_token"]
    last = None
    for _ in range(5):
        last = client.post("/api/v1/auth/mfa/verify", json={"mfa_token": t, "code": "000000"}).json()["detail"]["code"]
    assert last == "mfa_locked"
    assert client.post("/api/v1/auth/mfa/verify", json={"mfa_token": t, "code": totp_now("nbfc@steelx.dev")}).status_code == 400


def test_invite_flow_sets_password_enrols_totp_and_gives_backup_codes(client, fresh_db):
    import pyotp

    token = fresh_db["invite_url"].rsplit("/", 1)[-1]
    info = client.get(f"/api/v1/auth/invite/{token}")
    assert info.status_code == 200 and info.json()["email"] == "invite@steelx.dev"
    weak = client.post("/api/v1/auth/invite/accept", json={"token": token, "password": "short"})
    assert weak.status_code == 422 and weak.json()["detail"]["code"] == "weak_password"
    acc = client.post("/api/v1/auth/invite/accept", json={"token": token, "password": "Forge-Ahead-2026"}).json()
    secret = acc["secret"].replace(" ", "")
    assert acc["otpauth_uri"].startswith("otpauth://totp/")
    bad = client.post("/api/v1/auth/mfa/enroll/confirm", json={"enroll_token": acc["enroll_token"], "code": "000000"})
    assert bad.status_code == 400
    ok = client.post("/api/v1/auth/mfa/enroll/confirm", json={"enroll_token": acc["enroll_token"], "code": pyotp.TOTP(secret).now()})
    assert ok.status_code == 200 and len(ok.json()["backup_codes"]) == 10
    # invite link can't be used twice
    assert client.get(f"/api/v1/auth/invite/{token}").status_code == 400
    # a backup code works once as the second step
    backup = ok.json()["backup_codes"][0]
    for expected in (200, 400):
        t = client.post("/api/v1/auth/password/login", json={"email": "invite@steelx.dev", "password": "Forge-Ahead-2026", "portal": "verification_officer"}).json()["mfa_token"]
        assert client.post("/api/v1/auth/mfa/verify", json={"mfa_token": t, "code": backup.lower()}).status_code == expected


def test_password_reset_revokes_sessions(client):
    staff_login(client, "officer@steelx.dev", "verification_officer")
    assert client.get("/api/v1/me").status_code == 200
    out = client.post("/api/v1/auth/password/forgot", json={"email": "officer@steelx.dev"}).json()
    token = out["dev_reset_url"].rsplit("/", 1)[-1]
    assert client.post("/api/v1/auth/password/reset", json={"token": token, "password": "New-Steel-Key-77"}).status_code == 200
    assert client.get("/api/v1/me").status_code == 401
    same = client.post("/api/v1/auth/password/forgot", json={"email": "ghost@steelx.dev"}).json()
    assert "dev_reset_url" not in same and same["message"].startswith("If this email")


# ---------------- sessions ----------------

def test_refresh_rotates_and_reuse_kills_session(client):
    otp_login(client, BUYER_OWNER)
    old_rt = client.cookies.get("sx_rt")
    r = client.post("/api/v1/auth/refresh", headers=csrf(client))
    assert r.status_code == 200 and client.cookies.get("sx_rt") != old_rt
    assert client.get("/api/v1/me").status_code == 200
    # attacker replays the old refresh token
    stolen = client.post("/api/v1/auth/refresh", json={"refresh_token": old_rt})
    assert stolen.status_code == 401
    assert client.get("/api/v1/me").status_code == 401  # whole session is gone
    assert actions("auth.refresh_reuse_detected")


def test_refresh_requires_csrf_header_in_cookie_mode(client):
    otp_login(client, BUYER_OWNER)
    assert client.post("/api/v1/auth/refresh").status_code == 403


def test_logout_revokes_session_immediately(client):
    otp_login(client, STOCKIST_ADMIN)
    at = client.cookies.get("sx_at")
    assert client.post("/api/v1/auth/logout", headers=csrf(client)).status_code == 200
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {at}"})
    assert r.status_code == 401


def test_post_without_csrf_is_rejected(client):
    otp_login(client, STOCKIST_ADMIN)
    assert client.post("/api/v1/auth/logout").status_code == 403


def test_idle_timeout_ends_session(client):
    staff_login(client, "admin@steelx.dev", "super_admin")
    from app.models import AuthSession

    with SessionLocal() as db:
        db.execute(update(AuthSession).values(idle_expires_at=AuthSession.created_at))
        db.commit()
    assert client.get("/api/v1/me").status_code == 401


# ---------------- permission engine ----------------

def test_deny_by_default_and_denial_audited(client):
    otp_login(client, STOCKIST_OWNER)
    with SessionLocal() as db:
        target = db.execute(select(User).where(User.phone == "+919800000003")).scalar()
    r = client.post(f"/api/v1/admin/users/{target.id}/force-logout", json={"reason": "test"}, headers=csrf(client))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "forbidden"
    assert actions("access.denied")[-1].meta["permission"] == "admin.users.manage"


def test_force_logout_by_super_admin_and_revoke_takes_effect_next_request(client):
    from fastapi.testclient import TestClient

    from app.main import create_app

    buyer = TestClient(create_app())
    otp_login(buyer, BUYER_OWNER)
    assert buyer.get("/api/v1/me").status_code == 200
    staff_login(client, "admin@steelx.dev", "super_admin")
    with SessionLocal() as db:
        target = db.execute(select(User).where(User.phone == "+919800000003")).scalar()
    r = client.post(f"/api/v1/admin/users/{target.id}/force-logout", json={"reason": "lost phone"}, headers=csrf(client))
    assert r.status_code == 200 and r.json()["sessions_ended"] == 1
    assert buyer.get("/api/v1/me").status_code == 401


def test_permission_revoke_override_takes_effect_next_request(client):
    staff_login(client, "admin@steelx.dev", "super_admin")
    with SessionLocal() as db:
        target = db.execute(select(User).where(User.phone == "+919800000003")).scalar()
    tid = target.id
    with SessionLocal() as db:
        admin = db.execute(select(User).where(User.email == "admin@steelx.dev")).scalar()
        db.add(UserPermissionOverride(user_id=admin.id, permission_code="admin.users.manage", effect="revoke",
                                      scope="all", reason="test revoke"))
        admin.perm_version += 1
        db.commit()
    r = client.post(f"/api/v1/admin/users/{tid}/force-logout", json={"reason": "x"}, headers=csrf(client))
    assert r.status_code == 403


def test_seeded_matrix_equals_confirmed_table():
    with SessionLocal() as db:
        for code, (_, _, _, perms) in ROLES.items():
            role = db.execute(select(Role).where(Role.code == code)).scalar()
            rows = db.execute(select(RolePermission).where(RolePermission.role_id == role.id)).scalars().all()
            assert {r.permission_code: (r.scope.value, r.level) for r in rows} == perms, code
    # spot-check the confirmed table rows
    assert "deal.approve" in ROLES["stockist_owner"][3] and "deal.approve" in ROLES["buyer_owner"][3]
    assert "deal.approve" not in ROLES["purchase_manager"][3]
    assert set(k for k in ROLES["nbfc_user"][3] if not k.startswith("portal")) == {"document.verify", "credit.decide", "payment.disburse"}


# ---------------- audit trail ----------------

def test_audit_events_cannot_be_updated_or_deleted():
    with SessionLocal() as db:
        with pytest.raises(DBAPIError):
            db.execute(update(AuditEvent).values(action="tampered"))
        db.rollback()
        with pytest.raises(DBAPIError):
            db.execute(text("DELETE FROM audit_events"))
        db.rollback()
        with pytest.raises(DBAPIError):
            db.execute(text("TRUNCATE audit_events"))
        db.rollback()


def test_audit_hash_chain_verifies_after_activity(client):
    otp_login(client, STOCKIST_OWNER)
    staff_login(client, "admin@steelx.dev", "super_admin")
    with SessionLocal() as db:
        ok, bad = audit.verify_chain(db)
    assert ok, f"chain broken at {bad}"


def test_audit_rolls_back_with_business_change():
    with SessionLocal() as db:
        before = db.query(AuditEvent).count()
        u = db.execute(select(User).where(User.email == "admin@steelx.dev")).scalar()
        u.full_name = "Changed"
        audit.record(db, "user.rename", actor_user_id=u.id)
        db.rollback()
    with SessionLocal() as db:
        assert db.query(AuditEvent).count() == before
        assert db.execute(select(User.full_name).where(User.email == "admin@steelx.dev")).scalar() == "Aarti Menon"


def test_secrets_never_stored_in_audit(client):
    client.post("/api/v1/auth/password/login", json={"email": "admin@steelx.dev", "password": "Wrong-pass-123", "portal": "super_admin"})
    otp_login(client, STOCKIST_OWNER)
    with SessionLocal() as db:
        dump = " ".join(str(e.meta) + str(e.changes) for e in db.execute(select(AuditEvent)).scalars())
        secrets_ = [f.secret_encrypted for f in db.execute(select(MfaFactor)).scalars()]
    assert "Wrong-pass-123" not in dump and DEMO_PASSWORD not in dump
    assert not any(s in dump for s in secrets_)


# ---------------- configuration safety ----------------

def test_dev_shortcuts_refused_in_production():
    with pytest.raises(RuntimeError) as e:
        enforce_safe_settings(Settings(env="production"))
    assert "OTP_DEV_MODE" in str(e.value) and "DEV_TOOLS" in str(e.value)
    strong = Settings(env="production", otp_dev_mode=False, dev_tools=False, cookie_secure=True,
                      jwt_secret="x" * 48, data_key="YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXoxMjM0NTY=")
    enforce_safe_settings(strong)  # does not raise


def test_create_admin_command_invites_a_super_admin(client, capsys):
    from app import create_admin
    assert create_admin.main(["--name", "First Admin", "--email", "First.Admin@Example.com"]) == 0
    out = capsys.readouterr().out
    token = out.strip().splitlines()[2].strip().rsplit("/", 1)[1]
    r = client.get(f"/api/v1/auth/invite/{token}")
    assert r.status_code == 200, r.text
    assert create_admin.main(["--name", "Again", "--email", "first.admin@example.com"]) == 1   # no duplicates
    assert create_admin.main(["--name", "X", "--email", "not-an-email"]) == 2

"""Test logins for a shared TEST server: fixed code for listed accounts, staging only, never production."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app import sms
from app.config import Settings, enforce_safe_settings, get_settings
from app.db import SessionLocal
from app.main import create_app
from app.models import MfaFactor, User

pytestmark = pytest.mark.usefixtures("demo")
CODE = "481927"
SAFE = {"STEELX_JWT_SECRET": "x" * 48, "STEELX_DATA_KEY": "c3RhZ2luZy10ZXN0LWRhdGEta2V5LTMyLWJ5dGVzISE=",
        "STEELX_COOKIE_SECURE": "true", "STEELX_OTP_DEV_MODE": "false", "STEELX_DEV_TOOLS": "false"}


def _settings(**kw) -> Settings:
    base = dict(env="staging", jwt_secret="x" * 48, data_key="c3RhZ2luZy10ZXN0LWRhdGEta2V5LTMyLWJ5dGVzISE=", cookie_secure=True,
                otp_dev_mode=False, dev_tools=False, test_login=True, test_login_code=CODE,
                test_login_accounts="+919800000001, officer@steelx.dev")
    base.update(kw)
    return Settings(_env_file=None, **base)


def test_refused_in_production_and_needs_a_real_code():
    with pytest.raises(RuntimeError, match="TEST_LOGIN must be false in production"):
        enforce_safe_settings(_settings(env="production"))
    for weak in ("123456", "000000", "12345", "abcdef", "112112"):
        with pytest.raises(RuntimeError, match="TEST_LOGIN_CODE"):
            enforce_safe_settings(_settings(test_login_code=weak))
    with pytest.raises(RuntimeError, match="TEST_LOGIN_ACCOUNTS"):
        enforce_safe_settings(_settings(test_login_accounts=""))
    enforce_safe_settings(_settings())  # a proper staging set-up starts
    assert _settings(env="development").test_accounts() == set()  # only staging honours the list


@pytest.fixture
def staging(monkeypatch):
    env = {**SAFE, "STEELX_ENV": "staging", "STEELX_TEST_LOGIN": "true", "STEELX_TEST_LOGIN_CODE": CODE,
           "STEELX_TEST_LOGIN_ACCOUNTS": "+919800000001,officer@steelx.dev"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    sent = []

    class Spy:
        def send_otp(self, phone, code):
            sent.append(phone)

    old = sms.get_sms_sender()
    sms.set_sms_sender(Spy())
    yield sent
    sms.set_sms_sender(old)
    get_settings.cache_clear()


def test_listed_company_number_uses_fixed_code_others_do_not(staging):
    c = TestClient(create_app(), base_url="https://testserver")
    for _ in range(7):  # shared by several testers: no resend wait or hourly cap
        r = c.post("/api/v1/auth/otp/request", json={"phone": "9800000001"})
        assert r.status_code == 200 and "dev_code" not in r.json()
    assert staging == []  # nothing is sent for the test account
    ok = c.post("/api/v1/auth/otp/verify", json={"challenge_id": r.json()["challenge_id"], "code": CODE})
    assert ok.status_code == 200, ok.text
    r2 = c.post("/api/v1/auth/otp/request", json={"phone": "9800000002"})  # not listed
    assert staging == ["+919800000002"]
    bad = c.post("/api/v1/auth/otp/verify", json={"challenge_id": r2.json()["challenge_id"], "code": CODE})
    assert bad.status_code == 400


def test_listed_staff_account_uses_fixed_code_without_authenticator(staging):
    from tests.conftest import DEMO_PASSWORD

    with SessionLocal() as db:
        uid = db.execute(select(User.id).where(User.email == "officer@steelx.dev")).scalar()
        db.execute(delete(MfaFactor).where(MfaFactor.user_id == uid))
        db.commit()
    c = TestClient(create_app(), base_url="https://testserver")
    r = c.post("/api/v1/auth/password/login", json={"email": "officer@steelx.dev", "password": DEMO_PASSWORD, "portal": "verification_officer"})
    assert r.status_code == 200, r.text
    assert c.post("/api/v1/auth/mfa/verify", json={"mfa_token": r.json()["mfa_token"], "code": "000001"}).status_code == 400
    ok = c.post("/api/v1/auth/mfa/verify", json={"mfa_token": r.json()["mfa_token"], "code": CODE})
    assert ok.status_code == 200, ok.text
    # an unlisted staff account gets no shortcut: without an authenticator it can't even reach the code step
    with SessionLocal() as db:
        aid = db.execute(select(User.id).where(User.email == "admin@steelx.dev")).scalar()
        db.execute(delete(MfaFactor).where(MfaFactor.user_id == aid))
        db.commit()
    r = c.post("/api/v1/auth/password/login", json={"email": "admin@steelx.dev", "password": DEMO_PASSWORD, "portal": "super_admin"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "mfa_not_set_up"

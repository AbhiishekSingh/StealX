import os

os.environ.setdefault("STEELX_ENV", "test")
os.environ.setdefault("STEELX_DATABASE_URL", "postgresql+psycopg://postgres@/steelx_test?host=/tmp/pg")

import pyotp  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app import permissions  # noqa: E402
from app.db import SessionLocal, get_engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import MfaFactor, MfaStatus, User  # noqa: E402
from app.security import decrypt  # noqa: E402
from app.seed import DEMO_PASSWORD, seed_demo, sync_catalogue  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(__file__))


@pytest.fixture(autouse=True)
def fresh_db():
    eng = get_engine()
    eng.dispose()  # drop pooled connections: their prepared statements refer to the old schema
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "alembic"))
    command.upgrade(cfg, "head")
    eng.dispose()
    with SessionLocal() as db:
        sync_catalogue(db)
        lines = seed_demo(db)
        db.commit()
    permissions.invalidate()
    yield {"invite_url": next(line for line in lines if "Invite link" in line).split()[-1]}


@pytest.fixture
def demo(fresh_db):
    """Adds the System Admin demo data (companies, trades, documents...) on top of the base seed."""
    from app.seed_demo import seed_demo_admin

    with SessionLocal() as db:
        seed_demo_admin(db)
        db.commit()
    permissions.invalidate()
    return fresh_db


@pytest.fixture
def client():
    return TestClient(create_app())


@pytest.fixture
def app_client():
    """A client that identifies as the mobile app."""
    return TestClient(create_app(), headers={"X-Client": "app"})


def csrf(c: TestClient) -> dict:
    return {"X-CSRF-Token": c.cookies.get("sx_csrf", "")}


def otp_login(c: TestClient, phone: str):
    r = c.post("/api/v1/auth/otp/request", json={"phone": phone})
    assert r.status_code == 200, r.text
    d = r.json()
    return c.post("/api/v1/auth/otp/verify", json={"challenge_id": d["challenge_id"], "code": d["dev_code"]})


def totp_now(email: str, offset_steps: int = 0) -> str:
    with SessionLocal() as db:
        u = db.execute(select(User).where(User.email == email)).scalar()
        f = db.execute(select(MfaFactor).where(MfaFactor.user_id == u.id, MfaFactor.status == MfaStatus.active)).scalar()
        secret = decrypt(f.secret_encrypted)
    import time

    return pyotp.TOTP(secret).at(time.time() + 30 * offset_steps)


def staff_login(c: TestClient, email: str, portal: str, password: str = DEMO_PASSWORD):
    r = c.post("/api/v1/auth/password/login", json={"email": email, "password": password, "portal": portal})
    if r.status_code != 200:
        return r
    return c.post("/api/v1/auth/mfa/verify", json={"mfa_token": r.json()["mfa_token"], "code": totp_now(email)})

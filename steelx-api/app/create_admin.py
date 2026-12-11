"""Create the first (or another) Super admin by invite. Safe in every environment, production included.

    python -m app.create_admin --name "Aarti Menon" --email aarti@q1ssl.com

Prints a one-time invite link (valid for STEELX_INVITE_HOURS, default 72 h). The person opens it, sets a
password and enrols their own authenticator app; no password or code is ever set or shown here.
After the first Super admin exists, add others from Admin team in the app instead (that path needs a
second Super admin's approval).
"""
import argparse
import re
import sys
from datetime import timedelta

from sqlalchemy import select

from app import audit
from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    ActionToken, ActorType, LoginChannel, LoginMethod, Organisation, OrgStatus, OrgType, Role, TokenPurpose, User,
    UserRole, UserStatus,
)
from app.security import new_token, sha256, utcnow
from app.seed import sync_catalogue

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Create a Super admin and print their invite link.")
    ap.add_argument("--name", required=True)
    ap.add_argument("--email", required=True)
    a = ap.parse_args(argv)
    email, name = a.email.strip().lower(), a.name.strip()
    if not EMAIL.match(email) or len(name) < 2:
        print("Give a full name and a valid work email.", file=sys.stderr)
        return 2

    s = get_settings()
    with SessionLocal() as db:
        sync_catalogue(db)  # roles must exist (safe to re-run)
        if db.execute(select(User).where(User.email == email)).scalar():
            print(f"A user with {email} already exists. Nothing changed.", file=sys.stderr)
            return 1
        platform = db.execute(select(Organisation).where(Organisation.org_type == OrgType.platform)).scalar()
        if platform is None:
            platform = Organisation(code="PLAT", legal_name="Q1 Software Solutions LLP", org_type=OrgType.platform,
                                    status=OrgStatus.active, city="Mumbai")
            db.add(platform)
            db.flush()
        role = db.execute(select(Role).where(Role.code == "super_admin")).scalar_one()
        user = User(org_id=platform.id, full_name=name, email=email, login_method=LoginMethod.password_mfa,
                    login_channel=LoginChannel.web, status=UserStatus.invited)
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id, reason="created by server command create_admin"))
        token = new_token()
        db.add(ActionToken(user_id=user.id, purpose=TokenPurpose.invite, token_hash=sha256(token),
                           expires_at=utcnow() + timedelta(hours=s.invite_hours)))
        audit.record(db, "admin.super_admin_created", actor_type=ActorType.system_job, entity_type="user",
                     entity_id=str(user.id), meta={"email": email, "via": "server command"})
        db.commit()

    print(f"Super admin created: {name} <{email}>")
    print(f"Invite link (valid {s.invite_hours} h, works once):")
    print(f"  {s.web_base_url.rstrip('/')}/invite/{token}")
    print("Send it to them directly. They set a password and add their authenticator app.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

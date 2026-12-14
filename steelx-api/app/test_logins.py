"""Test logins on a shared TEST server (STEELX_ENV=staging + STEELX_TEST_LOGIN=true).

    python -m app.test_logins                 # list the test accounts and whether they can sign in
    python -m app.test_logins --set-password  # set one shared password for the listed staff accounts

The password is typed at a hidden prompt (never on the command line, so it stays out of shell
history). Only accounts listed in STEELX_TEST_LOGIN_ACCOUNTS are touched. Refused in production.
"""
import argparse
import getpass
import sys

from sqlalchemy import select

from app import audit
from app.config import get_settings
from app.db import SessionLocal
from app.models import ActorType, LoginMethod, User
from app.security import hash_password


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--set-password", action="store_true", help="set one shared password for the listed staff accounts")
    args = ap.parse_args()
    s = get_settings()
    if s.env != "staging" or not s.test_login:
        sys.exit("Test logins are off. They work only with STEELX_ENV=staging and STEELX_TEST_LOGIN=true.")
    accounts = s.test_accounts()
    with SessionLocal() as db:
        users = db.execute(select(User).where((User.phone.in_(accounts)) | (User.email.in_(accounts)))).scalars().all()
        found = {(u.phone or "").lower() for u in users} | {(u.email or "").lower() for u in users}
        missing = sorted(a for a in accounts if a not in found)
        staff = [u for u in users if u.login_method == LoginMethod.password_mfa]

        if args.set_password:
            if not staff:
                sys.exit("No staff (email) accounts are listed. Company accounts need only the code.")
            pw = getpass.getpass("New shared password for the staff test accounts (min 12 characters): ")
            if len(pw) < s.password_min_length or getpass.getpass("Type it again: ") != pw:
                sys.exit("Passwords don't match or are too short. Nothing changed.")
            for u in staff:
                u.password_hash, u.failed_login_count, u.locked_until = hash_password(pw), 0, None
                audit.record(db, "admin.test_password_set", actor_type=ActorType.system_job, entity_type="user",
                             entity_id=str(u.id), meta={"email": u.email})
            db.commit()
            print(f"Password set for {len(staff)} staff test account(s).")

        print(f"\nTest logins: ON (code = STEELX_TEST_LOGIN_CODE in .env)\n")
        for u in sorted(users, key=lambda x: (x.login_method.value, x.phone or x.email or "")):
            who = u.phone if u.login_method == LoginMethod.otp else u.email
            how = "mobile + test code" if u.login_method == LoginMethod.otp else (
                "email + shared password + test code" if u.password_hash else "email: NO PASSWORD yet (run --set-password)")
            print(f"  {who:<26} {u.full_name:<22} {u.status.value:<10} {how}")
        for a in missing:
            print(f"  {a:<26} (no such account on this server)")


if __name__ == "__main__":
    main()

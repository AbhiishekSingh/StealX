"""Seed the permission catalogue + default roles (always), and demo accounts (--demo, dev only).

    python -m app.seed            # catalogue + roles only (safe to re-run)
    python -m app.seed --demo     # also demo companies and users
"""
import sys
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import SessionLocal
from app.models import (
    ActionToken,
    ActorType,
    LoginChannel,
    LoginMethod,
    MfaFactor,
    MfaStatus,
    Organisation,
    OrgStatus,
    OrgType,
    Permission,
    PermissionRisk,
    Role,
    RolePermission,
    Scope,
    TokenPurpose,
    User,
    UserRole,
    UserStatus,
)
from app.security import encrypt, hash_password, new_token, new_totp_secret, sha256, utcnow
from app.seed_data import PERMISSIONS, ROLES

DEMO_PASSWORD = "SteelX@Demo2026"


def sync_catalogue(db: Session) -> None:
    """Bring the permission catalogue and system roles up to date.

    New roles get their full default rights. Existing roles keep the admins' edits; they only
    receive the defaults for permission codes that are new in this release (nobody can have
    removed a right that didn't exist yet).
    """
    new_codes = set()
    for code, (desc, cat, risk) in PERMISSIONS.items():
        p = db.get(Permission, code)
        if p is None:
            p = Permission(code=code)
            new_codes.add(code)
        p.description, p.category, p.risk = desc, cat, PermissionRisk(risk)
        db.add(p)
    db.flush()
    for code, (name, org_type, channel, perms) in ROLES.items():
        role = db.execute(select(Role).where(Role.code == code)).scalar()
        if role is None:
            role = Role(code=code, name=name, org_type=OrgType(org_type), is_system=True, login_channel=channel)
            db.add(role)
            db.flush()
            grant = perms
        else:
            grant = {k: v for k, v in perms.items() if k in new_codes}
        for perm, (scope, level) in grant.items():
            db.add(RolePermission(role_id=role.id, permission_code=perm, scope=Scope(scope), level=level))
    audit.record(db, "system.seed_catalogue", actor_type=ActorType.system_job,
                 meta={"permissions": len(PERMISSIONS), "roles": len(ROLES)})


def _org(db, code, legal, otype, status, city):
    o = db.execute(select(Organisation).where(Organisation.code == code)).scalar()
    if not o:
        o = Organisation(code=code, legal_name=legal, org_type=otype, status=status, city=city)
        db.add(o)
        db.flush()
    return o


def _user(db, org, name, role_code, *, phone=None, email=None, status=UserStatus.active,
          channel=LoginChannel.web, totp=True):
    u = db.execute(select(User).where((User.phone == phone) if phone else (User.email == email))).scalar()
    if u:
        return u, None
    method = LoginMethod.otp if phone else LoginMethod.password_mfa
    u = User(org_id=org.id, full_name=name, phone=phone, email=email, login_method=method,
             login_channel=channel, status=status,
             password_hash=hash_password(DEMO_PASSWORD) if (email and status == UserStatus.active) else None)
    db.add(u)
    db.flush()
    role = db.execute(select(Role).where(Role.code == role_code)).scalar()
    db.add(UserRole(user_id=u.id, role_id=role.id, reason="demo seed"))
    if email and totp and status == UserStatus.active:
        db.add(MfaFactor(user_id=u.id, secret_encrypted=encrypt(new_totp_secret()),
                         status=MfaStatus.active, confirmed_at=utcnow()))
    invite = None
    if email and status == UserStatus.invited:
        invite = new_token()
        db.add(ActionToken(user_id=u.id, purpose=TokenPurpose.invite, token_hash=sha256(invite),
                           expires_at=utcnow() + timedelta(hours=get_settings().invite_hours)))
    return u, invite


def seed_demo(db: Session) -> list[str]:
    s = get_settings()
    if s.env in ("staging", "production"):
        raise SystemExit("Refusing to create demo accounts outside development/test.")
    platform = _org(db, "PLAT", "Q1 Software Solutions LLP", OrgType.platform, OrgStatus.active, "Mumbai")
    nbfc = _org(db, "NBFC-SHAKTI", "Shakti Finserv Pvt Ltd", OrgType.nbfc, OrgStatus.active, "Mumbai")
    stockist = _org(db, "STK-MAHALAXMI", "Mahalaxmi Steels", OrgType.stockist, OrgStatus.active, "Mumbai")
    buyer = _org(db, "BUY-PATEL", "Patel Structural Works", OrgType.buyer, OrgStatus.active, "Ahmedabad")
    pending = _org(db, "BUY-OMFAB", "Om Fabricators", OrgType.buyer, OrgStatus.pending_verification, "Pune")
    suspended = _org(db, "STK-SURYA", "Surya Metals", OrgType.stockist, OrgStatus.suspended, "Thane")

    _user(db, platform, "Aarti Menon", "super_admin", email="admin@steelx.dev")
    _user(db, platform, "Pooja Iyer", "verification_officer", email="officer@steelx.dev")
    _user(db, nbfc, "Farhan Shaikh", "nbfc_user", email="nbfc@steelx.dev")
    _, invite = _user(db, platform, "Rahul Verma", "verification_officer", email="invite@steelx.dev",
                      status=UserStatus.invited)
    _user(db, stockist, "Dinesh Gupta", "stockist_owner", phone="+919800000001", channel=LoginChannel.both)
    _user(db, stockist, "Neha Kulkarni", "stockist_admin", phone="+919800000002")
    _user(db, buyer, "Kavita Shah", "buyer_owner", phone="+919800000003", channel=LoginChannel.both)
    _user(db, buyer, "Rohan Desai", "purchase_manager", phone="+919800000004")
    _user(db, pending, "Sanjay Joshi", "buyer_owner", phone="+919800000005", channel=LoginChannel.both)
    _user(db, suspended, "Vikram Rao", "stockist_owner", phone="+919800000006")
    _user(db, stockist, "Amit Pawar", "stockist_admin", phone="+919800000007", channel=LoginChannel.app)

    lines = [
        "Demo accounts (development only)",
        f"  Staff password for all: {DEMO_PASSWORD}  · authenticator codes: GET /api/v1/dev/totp?email=…",
        "  Super admin ........ admin@steelx.dev",
        "  Verification officer officer@steelx.dev",
        "  NBFC ............... nbfc@steelx.dev",
        "  Stockist owner ..... 98000 00001   Stockist admin ... 98000 00002",
        "  Buyer owner ........ 98000 00003   Purchase manager . 98000 00004",
        "  Pending company .... 98000 00005   Suspended company  98000 00006",
        "  App-only user ...... 98000 00007",
    ]
    if invite:
        lines.append(f"  Invite link ........ {s.web_base_url}/invite/{invite}")
    return lines


def sync_item_specs(db: Session) -> int:
    """Release step: give items that have no specification template the defaults for their category
    (admins' own templates are never touched). Each change is a new master version."""
    from app.item_spec import defaults_for
    from app.models_admin import MasterRecord, MasterVersion

    n = 0
    for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "item")).scalars():
        if "spec" in (m.data or {}):
            continue
        m.data = {**(m.data or {}), **defaults_for((m.data or {}).get("category"), m.code)}
        m.version += 1
        db.add(MasterVersion(record_id=m.id, version=m.version, name=m.name, data=m.data, status=m.status, changed_by=None,
                             reason="Specification template and weight added (release)"))
        n += 1
    return n


def main() -> None:
    with SessionLocal() as db:
        sync_catalogue(db)
        sync_item_specs(db)
        lines = []
        if "--demo" in sys.argv:
            from app.seed_demo import seed_demo_admin

            lines = seed_demo(db)
            lines += seed_demo_admin(db)
        db.commit()
    print("Seeded permission catalogue and default roles.")
    for line in lines:
        print(line)


if __name__ == "__main__":
    main()

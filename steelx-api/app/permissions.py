"""Permission engine (SECURITY_AND_DATA_DESIGN §3).

effective(user) = union(role permissions) + active grants − active revokes (revoke wins).
Code checks permissions, never role names.

Cache: in-process, keyed by (user_id, perm_version). Any change to a user's roles or
overrides bumps users.perm_version, so the next request recomputes. (Sprint 2 moves this
to Redis with pub/sub invalidation so every API worker sees it instantly.)
"""
import uuid
from datetime import datetime
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    OrgStatus,
    OverrideEffect,
    RolePermission,
    Scope,
    User,
    UserPermissionOverride,
    UserRole,
)
from app.security import utcnow

# Scope strength, for merging when a permission arrives from several roles.
_RANK = {Scope.own: 0, Scope.own_org: 1, Scope.counterpart: 2, Scope.all: 3}

# While a company is waiting for approval (or fixing a rejected sign-up) its users may only
# see and correct their sign-up.
PENDING_ORG_PERMISSIONS = {"onboarding.view_own": Scope.own_org, "support.raise": Scope.own_org}

# Rights paused while a company's mandatory document has expired (spec §8).
TRADING_PREFIXES = ("product.", "price.", "requirement.", "deal.", "dispatch.", "delivery.", "credit.", "payment.")


def trading_paused(db: Session, user: User) -> bool:
    from app.models_admin import Document, MasterRecord

    if user.org.org_type.value not in ("stockist", "buyer", "nbfc"):
        return False
    expired = db.execute(select(Document.doc_type).where(Document.org_id == user.org_id, Document.status == "expired")).scalars().all()
    if not expired:
        return False
    mandatory = {m.code for m in db.execute(select(MasterRecord).where(MasterRecord.kind == "document_type",
                                                                       MasterRecord.code.in_(expired))).scalars()
                 if m.data.get("mandatory")}
    return bool(mandatory)


_cache: dict[tuple[uuid.UUID, int], tuple[dict[str, Scope], datetime | None]] = {}


@dataclass(frozen=True)
class Effective:
    perms: dict[str, Scope]

    def has(self, code: str) -> bool:
        return code in self.perms

    def scope(self, code: str) -> Scope | None:
        return self.perms.get(code)


def compute(db: Session, user: User) -> tuple[dict[str, Scope], datetime | None]:
    """Return (permissions, valid_until). valid_until = earliest override expiry, if any."""
    perms: dict[str, Scope] = {}
    rows = db.execute(
        select(RolePermission.permission_code, RolePermission.scope)
        .join(UserRole, UserRole.role_id == RolePermission.role_id)
        .where(UserRole.user_id == user.id)
    ).all()
    for code, scope in rows:
        if code not in perms or _RANK[scope] > _RANK[perms[code]]:
            perms[code] = scope

    now = utcnow()
    overrides = db.execute(
        select(UserPermissionOverride).where(
            UserPermissionOverride.user_id == user.id,
            or_(UserPermissionOverride.expires_at.is_(None), UserPermissionOverride.expires_at > now),
        )
    ).scalars().all()
    for o in overrides:
        if o.effect == OverrideEffect.grant:
            if o.permission_code not in perms or _RANK[o.scope] > _RANK[perms[o.permission_code]]:
                perms[o.permission_code] = o.scope
    for o in overrides:  # revokes applied last: revoke wins over grant
        if o.effect == OverrideEffect.revoke:
            perms.pop(o.permission_code, None)
    if trading_paused(db, user):
        perms = {c: s for c, s in perms.items() if c.endswith(".view") or not c.startswith(TRADING_PREFIXES)}
    expiries = [o.expires_at for o in overrides if o.expires_at is not None]
    return perms, (min(expiries) if expiries else None)


def effective(db: Session, user: User) -> Effective:
    if user.org.status in (OrgStatus.pending_verification, OrgStatus.rejected):
        return Effective(dict(PENDING_ORG_PERMISSIONS))
    key = (user.id, user.perm_version)
    hit = _cache.get(key)
    if hit is None or (hit[1] is not None and hit[1] <= utcnow()):
        if len(_cache) > 5000:
            _cache.clear()
        hit = _cache[key] = compute(db, user)
    return Effective(hit[0])


def invalidate(user_id: uuid.UUID | None = None) -> None:
    if user_id is None:
        _cache.clear()
        return
    for k in [k for k in _cache if k[0] == user_id]:
        _cache.pop(k, None)

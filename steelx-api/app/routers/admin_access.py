"""Users (§6, §2.5), Admin team (§6a, §2.13), Roles & access (§7, D12, D13), pending approvals (O5),
access history. Every change is audited with old → new and a reason; all Super admins are alerted."""
import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app import permissions, sessions
from app.admin_common import alert_supers, bad, get_setting, jsonable, level, manage, need_reason, notify, rec, view
from app.config import get_settings
from app.db import get_db
from app.deps import ClientCtx, Principal, client_ctx, require
from app.models import (
    ActionToken, AuditEvent, AuthSession, LoginChannel, LoginMethod, MfaFactor, MfaStatus, Organisation, OrgType,
    OverrideEffect, Permission, PermissionRisk, Role, RolePermission, Scope, SessionStatus, TokenPurpose, User,
    UserPermissionOverride, UserRole, UserStatus,
)
from app.models_admin import AccessChangeRequest, Warehouse, WarehouseUser
from app.security import new_token, normalise_phone, sha256, utcnow
from app.seed_data import (
    ADMIN_MODULES, MATRIX_COLUMNS, MATRIX_ROWS, MODULE_KEYS, MONEY_PERMISSIONS, OFFICER_DEFAULT_RIGHTS, OFFICER_OWN_SCOPE,
    PRIVILEGED_MODULES, ROLES,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin: users & access"])
LEVELS = {"none": 0, "view": 1, "full": 2}


# ================================================================ shared: applying access changes

def _bump_role(db: Session, role_id: uuid.UUID) -> None:
    for u in db.execute(select(User).join(UserRole, UserRole.user_id == User.id).where(UserRole.role_id == role_id)).scalars():
        u.perm_version += 1
    permissions.invalidate()


def _bump_user(db: Session, user: User) -> None:
    user.perm_version += 1
    permissions.invalidate(user.id)


def _default_scope(role: Role, perm: str) -> Scope:
    if role.org_type in (OrgType.platform, OrgType.nbfc) or perm == "product.view":
        return Scope.all
    return Scope.own_org


def cell_value(db: Session, role: Role, perm: str) -> str:
    rows = {rp.permission_code: rp for rp in db.execute(select(RolePermission).where(RolePermission.role_id == role.id)).scalars()}
    if perm == "dispute.resolve":
        if "dispute.resolve" in rows:
            return "yes"
        return "responds" if "dispute.respond" in rows else "no"
    rp = rows.get(perm)
    if not rp:
        return "no"
    return rp.level if rp.level in ("view", "approved_only") else "yes"


def active_super_admins(db: Session, excluding: uuid.UUID | None = None) -> int:
    """Super admins who can still manage access. Never allowed to reach zero (O5b)."""
    count = 0
    q = select(User).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id).where(
        Role.code == "super_admin", User.status == UserStatus.active)
    for u in db.execute(q).scalars():
        if u.id == excluding:
            continue
        if permissions.compute(db, u)[0].get("admin.access.manage"):
            count += 1
    return count


def _guard_last_super(db: Session, user: User) -> None:
    is_super = db.execute(select(UserRole).join(Role).where(UserRole.user_id == user.id, Role.code == "super_admin")).scalar()
    if is_super and active_super_admins(db, excluding=user.id) == 0:
        raise bad(409, "last_super_admin", "This is the last active Super admin. Add another Super admin first.")


def change_needs_second(db: Session, change: dict) -> bool:
    if not get_setting(db, "second_admin_for_money"):
        return False
    k = change["kind"]
    if k == "role_cell":
        return change["perm"] in MONEY_PERMISSIONS
    if k in ("user_override", "user_override_end"):
        perm = change.get("perm")
        risk = db.get(Permission, perm).risk if perm and db.get(Permission, perm) else None
        return perm in MONEY_PERMISSIONS or (risk == PermissionRisk.privileged and change.get("effect") == "grant")
    if k == "user_role":
        role = db.get(Role, uuid.UUID(change["role_id"]))
        return bool(role and (role.code == "super_admin" or any(
            rp.permission_code in MONEY_PERMISSIONS for rp in db.execute(select(RolePermission).where(RolePermission.role_id == role.id)).scalars())))
    if k == "officer_rights":
        return any(LEVELS[change["rights"].get(m, "none")] > 0 for m in PRIVILEGED_MODULES)
    if k == "add_super_admin":
        return True
    return False


def describe(db: Session, change: dict) -> str:
    k = change["kind"]
    if k == "role_cell":
        role = db.get(Role, uuid.UUID(change["role_id"]))
        label = next((r[1] for r in MATRIX_ROWS if r[0] == change["perm"]), change["perm"])
        return f"{role.name}: \"{label}\" → {change['value'].replace('_', ' ')}"
    if k == "role_channel":
        return f"{db.get(Role, uuid.UUID(change['role_id'])).name}: login → {change['channel']}"
    if k in ("user_override", "user_override_end", "user_channel", "officer_rights", "user_role"):
        u = db.get(User, uuid.UUID(change["user_id"]))
        if k == "user_override":
            exp = f" until {change['expires_at'][:10]}" if change.get("expires_at") else ""
            return f"{u.full_name}: {change['effect']} {change['perm']}{exp}"
        if k == "user_override_end":
            return f"{u.full_name}: remove personal change on {change.get('perm')}"
        if k == "user_channel":
            return f"{u.full_name}: login → {change['channel']}"
        if k == "user_role":
            return f"{u.full_name}: {change['action']} role {db.get(Role, uuid.UUID(change['role_id'])).name}"
        return f"{u.full_name}: Verification officer rights updated"
    if k == "add_super_admin":
        return f"Add Super admin {change['name']} ({change['email']})"
    return k


def apply_change(db: Session, change: dict, actor: User) -> dict:
    """Apply an approved access change. Returns {old, new} for the audit trail."""
    k = change["kind"]
    if k == "role_cell":
        role = db.get(Role, uuid.UUID(change["role_id"]))
        perm, value = change["perm"], change["value"]
        old = cell_value(db, role, perm)
        codes = ["dispute.resolve", "dispute.respond"] if perm == "dispute.resolve" else [perm]
        db.execute(delete(RolePermission).where(RolePermission.role_id == role.id, RolePermission.permission_code.in_(codes)))
        if value != "no":
            code = "dispute.respond" if value == "responds" else perm
            lvl = value if value in ("view", "approved_only", "responds") else "yes"
            db.add(RolePermission(role_id=role.id, permission_code=code, scope=_default_scope(role, code), level=lvl))
        role.version += 1
        db.flush()
        _bump_role(db, role.id)
        return {"old": old, "new": value}
    if k == "role_channel":
        role = db.get(Role, uuid.UUID(change["role_id"]))
        old, role.login_channel = role.login_channel, change["channel"]
        if change.get("apply_to_users"):
            for u in db.execute(select(User).join(UserRole).where(UserRole.role_id == role.id)).scalars():
                u.login_channel = LoginChannel(change["channel"])
        return {"old": old, "new": change["channel"]}
    if k == "user_override":
        u = db.get(User, uuid.UUID(change["user_id"]))
        exp = datetime.fromisoformat(change["expires_at"]) if change.get("expires_at") else None
        db.add(UserPermissionOverride(user_id=u.id, permission_code=change["perm"], effect=OverrideEffect(change["effect"]),
                                      scope=Scope(change.get("scope") or "all"), expires_at=exp, granted_by=actor.id,
                                      reason=change["reason"]))
        _bump_user(db, u)
        return {"old": None, "new": f"{change['effect']} {change['perm']}"}
    if k == "user_override_end":
        o = db.get(UserPermissionOverride, uuid.UUID(change["override_id"]))
        o.expires_at = utcnow()  # ended, never deleted
        _bump_user(db, db.get(User, o.user_id))
        return {"old": f"{o.effect.value} {o.permission_code}", "new": "ended"}
    if k == "user_channel":
        u = db.get(User, uuid.UUID(change["user_id"]))
        old, u.login_channel = u.login_channel.value, LoginChannel(change["channel"])
        return {"old": old, "new": change["channel"]}
    if k == "user_role":
        u = db.get(User, uuid.UUID(change["user_id"]))
        rid = uuid.UUID(change["role_id"])
        if change["action"] == "add":
            if not db.get(UserRole, (u.id, rid)):
                db.add(UserRole(user_id=u.id, role_id=rid, granted_by=actor.id, reason=change["reason"]))
        else:
            if db.get(Role, rid).code == "super_admin":
                _guard_last_super(db, u)
            db.execute(delete(UserRole).where(UserRole.user_id == u.id, UserRole.role_id == rid))
        _bump_user(db, u)
        return {"old": None, "new": f"{change['action']} {db.get(Role, rid).name}"}
    if k == "officer_rights":
        u = db.get(User, uuid.UUID(change["user_id"]))
        old = officer_rights(db, u)
        set_officer_rights(db, u, change["rights"], change.get("create_officers", True), actor, change["reason"])
        return {"old": old, "new": {"rights": change["rights"], "create_officers": change.get("create_officers", True)}}
    if k == "add_super_admin":
        u, invite = create_staff(db, change["name"], change["email"], change.get("mobile"), "super_admin", actor)
        change["created_user_id"] = str(u.id)
        change["_invite"] = invite
        return {"old": None, "new": f"Super admin {u.email}"}
    raise bad(422, "bad_change", "Unknown change.")


def submit_change(db: Session, p: Principal, ctx: ClientCtx, change: dict) -> dict:
    """Apply now, or queue for a second Super admin when the change touches money or privileged rights."""
    change["reason"] = need_reason(change.get("reason"))
    summary = describe(db, change)
    if change_needs_second(db, change):
        req = AccessChangeRequest(kind=change["kind"], summary=summary, change=change, reason=change["reason"],
                                  requested_by=p.user.id)
        db.add(req)
        db.flush()
        rec(db, p, ctx, "access.change_requested", entity_type="access_request", entity_id=req.id, reason=change["reason"],
            meta={"summary": summary})
        alert_supers(db, "Access change waiting for a second Super admin", f"{p.user.full_name}: {summary}",
                     "/admin/access?tab=pending", kind="access_pending")
        db.commit()
        return {"status": "pending", "request_id": str(req.id), "message": "Saved. A second Super admin must approve this change."}
    diff = apply_change(db, change, p.user)
    rec(db, p, ctx, "access.change", entity_type=change["kind"], entity_id=change.get("user_id") or change.get("role_id"),
        reason=change["reason"], changes={"value": [diff["old"], diff["new"]]}, meta={"summary": summary})
    alert_supers(db, "Access changed", f"{p.user.full_name}: {summary}. Reason: {change['reason']}", "/admin/access?tab=history")
    db.commit()
    out = {"status": "applied", "message": "Change applied. It takes effect on the next request."}
    if change.get("_invite") and get_settings().dev_tools:
        out["dev_invite_url"] = f"{get_settings().web_base_url}/invite/{change['_invite']}"
    return out


# ================================================================ roles & the access table

@router.get("/access/matrix")
def matrix(p: Principal = Depends(view("access")), db: Session = Depends(get_db)):
    roles = db.execute(select(Role).where(Role.status == "active")).scalars().all()
    order = {c: i for i, c in enumerate(MATRIX_COLUMNS)}
    cols = sorted([r for r in roles if r.code in order or (not r.is_system and r.org_type != OrgType.platform)],
                  key=lambda r: order.get(r.code, 99))
    label = {"super_admin": "System admin"}
    return {
        "columns": [{"id": str(r.id), "code": r.code, "name": label.get(r.code, r.name), "login": r.login_channel,
                     "custom": not r.is_system} for r in cols],
        "rows": [{"perm": perm, "label": lbl, "options": opts, "money": perm in MONEY_PERMISSIONS,
                  "cells": {str(r.id): cell_value(db, r, perm) for r in cols}} for perm, lbl, opts in MATRIX_ROWS],
    }


class CellIn(BaseModel):
    role_id: uuid.UUID
    perm: str
    value: str
    reason: str = Field(max_length=255)


@router.post("/access/matrix")
def set_cell(body: CellIn, p: Principal = Depends(manage("access")), db: Session = Depends(get_db),
             ctx: ClientCtx = Depends(client_ctx)):
    row = next((r for r in MATRIX_ROWS if r[0] == body.perm), None)
    role = db.get(Role, body.role_id)
    if not row or not role:
        raise bad(404, "not_found", "Unknown row or role.")
    if body.value not in row[2]:
        raise bad(422, "bad_value", f"Choose one of: {', '.join(row[2])}.")
    if cell_value(db, role, body.perm) == body.value:
        raise bad(409, "no_change", "That box already has this value.")
    return submit_change(db, p, ctx, {"kind": "role_cell", "role_id": str(role.id), "perm": body.perm,
                                      "value": body.value, "reason": body.reason})


class ChannelIn(BaseModel):
    channel: str
    reason: str = Field(max_length=255)
    apply_to_users: bool = False


@router.post("/access/roles/{role_id}/channel")
def role_channel(role_id: uuid.UUID, body: ChannelIn, p: Principal = Depends(manage("access")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    if body.channel not in ("web", "app", "both"):
        raise bad(422, "bad_channel", "Choose web, app or both.")
    if not db.get(Role, role_id):
        raise bad(404, "not_found", "Role not found.")
    return submit_change(db, p, ctx, {"kind": "role_channel", "role_id": str(role_id), "channel": body.channel,
                                      "apply_to_users": body.apply_to_users, "reason": body.reason})


@router.get("/access/roles")
def roles(p: Principal = Depends(view("access")), db: Session = Depends(get_db)):
    out = []
    for r in db.execute(select(Role).order_by(Role.org_type, Role.name)).scalars():
        users = db.execute(select(func.count()).select_from(UserRole).where(UserRole.role_id == r.id)).scalar()
        perms = db.execute(select(func.count()).select_from(RolePermission).where(RolePermission.role_id == r.id)).scalar()
        out.append({"id": str(r.id), "code": r.code, "name": r.name, "org_type": r.org_type.value, "system": r.is_system,
                    "status": r.status, "login": r.login_channel, "users": users, "permissions": perms,
                    "description": r.description})
    return out


class RoleIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    org_type: str | None = None
    clone_from: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=255)
    reason: str = Field(max_length=255)


@router.post("/access/roles")
def create_role(body: RoleIn, p: Principal = Depends(manage("access")), db: Session = Depends(get_db),
                ctx: ClientCtx = Depends(client_ctx)):
    reason = need_reason(body.reason, "creating a role")
    src = db.get(Role, body.clone_from) if body.clone_from else None
    org_type = src.org_type if src else OrgType(body.org_type or "stockist")
    if db.execute(select(Role).where(func.lower(Role.name) == body.name.strip().lower())).scalar():
        raise bad(409, "duplicate", "A role with this name already exists.")
    code = "custom_" + "".join(c if c.isalnum() else "_" for c in body.name.lower())[:36] + "_" + uuid.uuid4().hex[:4]
    role = Role(code=code, name=body.name.strip(), org_type=org_type, is_system=False,
                login_channel=src.login_channel if src else "web", description=body.description)
    db.add(role)
    db.flush()
    copied = 0
    if src:
        for rp in db.execute(select(RolePermission).where(RolePermission.role_id == src.id)).scalars().all():
            if rp.permission_code in MONEY_PERMISSIONS and get_setting(db, "second_admin_for_money"):
                continue  # money rights are never copied silently; grant them through an approved change
            db.add(RolePermission(role_id=role.id, permission_code=rp.permission_code, scope=rp.scope, level=rp.level))
            copied += 1
    rec(db, p, ctx, "access.role_create", entity_type="role", entity_id=role.id, reason=reason,
        meta={"name": role.name, "cloned_from": src.name if src else None, "permissions_copied": copied})
    alert_supers(db, "Role created", f"{p.user.full_name} created role {role.name}. Reason: {reason}", "/admin/access?tab=roles")
    db.commit()
    return {"id": str(role.id), "code": role.code}


class RenameIn(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    status: str | None = None
    reason: str = Field(max_length=255)


@router.patch("/access/roles/{role_id}")
def update_role(role_id: uuid.UUID, body: RenameIn, p: Principal = Depends(manage("access")),
                db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    role = db.get(Role, role_id)
    if not role:
        raise bad(404, "not_found", "Role not found.")
    reason = need_reason(body.reason)
    changes = {}
    if body.name and body.name.strip() != role.name:
        changes["name"] = [role.name, body.name.strip()]
        role.name = body.name.strip()
    if body.status in ("active", "inactive") and body.status != role.status:
        if body.status == "inactive":
            if role.code in ("super_admin",):
                raise bad(409, "protected", "The Super admin role can't be deactivated.")
            in_use = db.execute(select(func.count()).select_from(UserRole).where(UserRole.role_id == role.id)).scalar()
            if in_use:
                raise bad(409, "in_use", f"{in_use} user(s) still have this role. Move them to another role first.")
        changes["status"] = [role.status, body.status]
        role.status = body.status
    if not changes:
        raise bad(409, "no_change", "Nothing changed.")
    role.version += 1
    rec(db, p, ctx, "access.role_update", entity_type="role", entity_id=role.id, reason=reason, changes=changes)
    alert_supers(db, "Role changed", f"{p.user.full_name} changed role {role.name}. Reason: {reason}")
    db.commit()
    return {"message": "Role updated."}


@router.get("/access/roles/{role_id}/permissions")
def role_permissions(role_id: uuid.UUID, p: Principal = Depends(view("access")), db: Session = Depends(get_db)):
    return [{"code": rp.permission_code, "scope": rp.scope.value, "level": rp.level}
            for rp in db.execute(select(RolePermission).where(RolePermission.role_id == role_id)).scalars()]


@router.get("/access/requests")
def requests(status: str = "pending", p: Principal = Depends(view("access")), db: Session = Depends(get_db)):
    rows = db.execute(select(AccessChangeRequest).where(AccessChangeRequest.status == status if status != "all" else True)
                      .order_by(AccessChangeRequest.requested_at.desc())).scalars().all()
    names = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({r.requested_by for r in rows} | {r.decided_by for r in rows if r.decided_by}))).scalars()} if rows else {}
    return [{"id": str(r.id), "summary": r.summary, "reason": r.reason, "status": r.status, "kind": r.kind,
             "requested_by": names.get(r.requested_by), "requested_at": jsonable(r.requested_at),
             "decided_by": names.get(r.decided_by), "decided_at": jsonable(r.decided_at), "note": r.decision_note,
             "mine": r.requested_by == p.user.id} for r in rows]


class DecideIn(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=255)


@router.post("/access/requests/{req_id}")
def decide_request(req_id: uuid.UUID, body: DecideIn, p: Principal = Depends(manage("access")),
                   db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    req = db.get(AccessChangeRequest, req_id, with_for_update=True)
    if not req or req.status != "pending":
        raise bad(404, "not_found", "This request isn't waiting any more.")
    if req.requested_by == p.user.id:
        raise bad(403, "same_admin", "A different Super admin must approve your own change.")
    if not p.perms.has("portal.admin.super"):
        raise bad(403, "not_super", "Only a Super admin can approve access changes.")
    req.decided_by, req.decided_at, req.decision_note = p.user.id, utcnow(), body.note
    out = {}
    if body.approve:
        ch = dict(req.change)
        diff = apply_change(db, ch, db.get(User, req.requested_by))
        req.status = "approved"
        rec(db, p, ctx, "access.change", entity_type=req.kind, entity_id=req.change.get("user_id") or req.change.get("role_id"),
            reason=req.reason, changes={"value": [diff["old"], diff["new"]]},
            meta={"summary": req.summary, "requested_by": str(req.requested_by), "second_approver": str(p.user.id)})
        if ch.get("_invite") and get_settings().dev_tools:
            out["dev_invite_url"] = f"{get_settings().web_base_url}/invite/{ch['_invite']}"
    else:
        req.status = "rejected"
        rec(db, p, ctx, "access.change_rejected", entity_type="access_request", entity_id=req.id, reason=body.note)
    notify(db, [req.requested_by], "access_decided", f"Your access change was {req.status}", req.summary)
    alert_supers(db, f"Access change {req.status}", f"{p.user.full_name} {req.status} \"{req.summary}\"")
    db.commit()
    return {"status": req.status, **out}


@router.get("/access/history")
def access_history(user_id: uuid.UUID | None = None, p: Principal = Depends(view("access")), db: Session = Depends(get_db)):
    q = select(AuditEvent).where(AuditEvent.action.like("access.%"))
    if user_id:
        q = q.where(AuditEvent.entity_id == str(user_id))
    ev = db.execute(q.order_by(AuditEvent.seq.desc()).limit(300)).scalars().all()
    names = {u.id: u.full_name for u in db.execute(select(User).where(User.id.in_({e.actor_user_id for e in ev if e.actor_user_id}))).scalars()} if ev else {}
    return [{"at": jsonable(e.occurred_at), "by": names.get(e.actor_user_id), "action": e.action,
             "summary": (e.meta or {}).get("summary"), "old": ((e.changes or {}).get("value") or [None, None])[0],
             "new": ((e.changes or {}).get("value") or [None, None])[1], "reason": e.reason, "outcome": e.outcome.value} for e in ev]


# ================================================================ users

def _last_login_filter(q, last_login: str | None):
    now = utcnow()
    if last_login == "today":
        return q.where(User.last_login_at >= now.replace(hour=0, minute=0, second=0, microsecond=0))
    if last_login == "7d":
        return q.where(User.last_login_at >= now - timedelta(days=7))
    if last_login == "30d":
        return q.where(User.last_login_at >= now - timedelta(days=30))
    if last_login == "not30":
        return q.where(User.last_login_at < now - timedelta(days=30))
    if last_login == "never":
        return q.where(User.last_login_at.is_(None))
    return q


def _roles_of(db: Session, uid: uuid.UUID) -> list[Role]:
    return [ur.role for ur in db.execute(select(UserRole).where(UserRole.user_id == uid)).scalars()]


def _mfa(db: Session, uid: uuid.UUID) -> bool:
    return bool(db.execute(select(MfaFactor).where(MfaFactor.user_id == uid, MfaFactor.status == MfaStatus.active)).scalar())


@router.get("/users")
def users(org_id: uuid.UUID | None = None, role: str | None = None, status: str | None = None,
          last_login: str | None = None, q: str | None = None, staff: bool = False,
          p: Principal = Depends(view("users")), db: Session = Depends(get_db)):
    s = select(User).join(Organisation, Organisation.id == User.org_id)
    s = s.where(Organisation.org_type == OrgType.platform) if staff else s.where(Organisation.org_type != OrgType.platform)
    if org_id:
        s = s.where(User.org_id == org_id)
    if role:
        s = s.join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id).where(Role.code == role)
    if status:
        s = s.where(User.status == UserStatus(status))
    if q:
        like = f"%{q.strip()}%"
        s = s.where(or_(User.full_name.ilike(like), User.phone.ilike(like), User.email.ilike(like)))
    s = _last_login_filter(s, last_login)
    out = []
    for u in db.execute(s.order_by(User.full_name)).scalars().unique():
        out.append({"id": str(u.id), "name": u.full_name, "phone": u.phone, "email": u.email,
                    "org": {"id": str(u.org_id), "name": u.org.trade_name or u.org.legal_name, "type": u.org.org_type.value},
                    "roles": [r.name for r in _roles_of(db, u.id)], "status": u.status.value,
                    "login_channel": u.login_channel.value, "last_login_at": jsonable(u.last_login_at),
                    "mfa": _mfa(db, u.id) if u.login_method == LoginMethod.password_mfa else None})
    return out


@router.get("/users/{user_id}")
def user_detail(user_id: uuid.UUID, p: Principal = Depends(view("users")), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise bad(404, "not_found", "User not found.")
    roles_ = _roles_of(db, u.id)
    role_perms: dict[str, list[str]] = {}
    for r in roles_:
        for rp in db.execute(select(RolePermission).where(RolePermission.role_id == r.id)).scalars():
            role_perms.setdefault(rp.permission_code, []).append(r.name)
    eff = permissions.compute(db, u)[0]
    now = utcnow()
    overrides = db.execute(select(UserPermissionOverride).where(UserPermissionOverride.user_id == u.id)
                           .order_by(UserPermissionOverride.granted_at.desc())).scalars().all()
    descr = {pp.code: (pp.description, pp.category, pp.risk.value) for pp in db.execute(select(Permission)).scalars()}
    can = []
    for code in sorted(set(role_perms) | set(eff) | {o.permission_code for o in overrides if not o.expires_at or o.expires_at > now}):
        active = [o for o in overrides if o.permission_code == code and (not o.expires_at or o.expires_at > now)]
        can.append({"code": code, "label": descr.get(code, (code,))[0], "category": descr.get(code, ("", ""))[1],
                    "risk": descr.get(code, ("", "", "normal"))[2], "effective": code in eff,
                    "from_roles": role_perms.get(code, []),
                    "personal": [{"id": str(o.id), "effect": o.effect.value, "expires_at": jsonable(o.expires_at),
                                  "reason": o.reason} for o in active]})
    logins = db.execute(select(AuditEvent).where(AuditEvent.actor_user_id == u.id, AuditEvent.action.in_(
        ["auth.login", "auth.password_failed", "auth.otp_failed", "auth.mfa_failed", "auth.logout"]))
        .order_by(AuditEvent.seq.desc()).limit(25)).scalars().all()
    sess = db.execute(select(AuthSession).where(AuthSession.user_id == u.id, AuthSession.status == SessionStatus.active,
                                                AuthSession.absolute_expires_at > now)).scalars().all()
    whs = db.execute(select(Warehouse).join(WarehouseUser, WarehouseUser.warehouse_id == Warehouse.id)
                     .where(WarehouseUser.user_id == u.id)).scalars().all()
    granted_by = {x.id: x.full_name for x in db.execute(select(User).where(User.id.in_({o.granted_by for o in overrides if o.granted_by}))).scalars()} if overrides else {}
    return {
        "id": str(u.id), "name": u.full_name, "phone": u.phone, "email": u.email, "status": u.status.value,
        "login_method": u.login_method.value, "login_channel": u.login_channel.value, "mfa": _mfa(db, u.id),
        "last_login_at": jsonable(u.last_login_at), "created_at": jsonable(u.created_at),
        "locked_until": jsonable(u.locked_until),
        "org": {"id": str(u.org_id), "name": u.org.trade_name or u.org.legal_name, "type": u.org.org_type.value,
                "status": u.org.status.value},
        "roles": [{"id": str(r.id), "name": r.name, "code": r.code} for r in roles_],
        "warehouses": [{"id": str(w.id), "name": w.name, "city": w.city} for w in whs],
        "can": can,
        "overrides": [{"id": str(o.id), "perm": o.permission_code, "effect": o.effect.value, "reason": o.reason,
                       "granted_by": granted_by.get(o.granted_by), "granted_at": jsonable(o.granted_at),
                       "expires_at": jsonable(o.expires_at),
                       "active": not o.expires_at or o.expires_at > now} for o in overrides],
        "sign_ins": [{"at": jsonable(e.occurred_at), "action": e.action, "outcome": e.outcome.value, "ip": str(e.ip) if e.ip else None,
                      "channel": (e.meta or {}).get("channel"), "method": (e.meta or {}).get("method")} for e in logins],
        "sessions": [{"id": str(s.id), "channel": s.channel, "ip": str(s.ip) if s.ip else None, "user_agent": s.user_agent,
                      "created_at": jsonable(s.created_at), "last_seen_at": jsonable(s.last_seen_at)} for s in sess],
        "is_staff": u.org.org_type == OrgType.platform,
        "all_roles": [{"id": str(r.id), "name": r.name} for r in db.execute(select(Role).where(Role.org_type == u.org.org_type, Role.status == "active")).scalars()],
    }


class UserReasonIn(BaseModel):
    reason: str = Field(max_length=255)


def _user(db: Session, user_id: uuid.UUID) -> User:
    u = db.get(User, user_id)
    if not u:
        raise bad(404, "not_found", "User not found.")
    return u


def _guard_staff_target(p: Principal, u: User) -> None:
    """Changing platform staff accounts belongs to the Admin team module."""
    if u.org.org_type == OrgType.platform and not p.perms.has("admin.team.manage"):
        raise bad(403, "forbidden", "Only a Super admin can change admin staff accounts.")


@router.post("/users/{user_id}/suspend")
def suspend_user(user_id: uuid.UUID, body: UserReasonIn, p: Principal = Depends(manage("users")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u = _user(db, user_id)
    _guard_staff_target(p, u)
    if u.id == p.user.id:
        raise bad(409, "self", "You can't suspend your own account.")
    if u.status != UserStatus.active:
        raise bad(409, "not_active", "Only an active user can be suspended.")
    _guard_last_super(db, u)
    reason = need_reason(body.reason, "suspending")
    u.status = UserStatus.suspended
    ended = sessions.revoke_all(db, u.id, "user_suspended")
    rec(db, p, ctx, "user.suspend", entity_type="user", entity_id=u.id, reason=reason,
        changes={"status": ["active", "suspended"]}, meta={"sessions_ended": ended})
    notify(db, [u.id], "account", "Your Steel Exchange account was suspended", reason)
    db.commit()
    return {"status": "suspended", "sessions_ended": ended}


@router.post("/users/{user_id}/reactivate")
def reactivate_user(user_id: uuid.UUID, body: UserReasonIn, p: Principal = Depends(manage("users")),
                    db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u = _user(db, user_id)
    _guard_staff_target(p, u)
    if u.status not in (UserStatus.suspended, UserStatus.deactivated):
        raise bad(409, "not_suspended", "Only a suspended or deactivated user can be reactivated.")
    old = u.status.value
    u.status = UserStatus.active
    rec(db, p, ctx, "user.reactivate", entity_type="user", entity_id=u.id, reason=need_reason(body.reason),
        changes={"status": [old, "active"]})
    db.commit()
    return {"status": "active"}


@router.post("/users/{user_id}/deactivate")
def deactivate_user(user_id: uuid.UUID, body: UserReasonIn, p: Principal = Depends(manage("users")),
                    db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u = _user(db, user_id)
    _guard_staff_target(p, u)
    if u.id == p.user.id:
        raise bad(409, "self", "You can't deactivate your own account.")
    _guard_last_super(db, u)
    old = u.status.value
    u.status = UserStatus.deactivated
    ended = sessions.revoke_all(db, u.id, "user_deactivated")
    rec(db, p, ctx, "user.deactivate", entity_type="user", entity_id=u.id, reason=need_reason(body.reason),
        changes={"status": [old, "deactivated"]}, meta={"sessions_ended": ended})
    db.commit()
    return {"status": "deactivated"}


@router.post("/users/{user_id}/force-logout")
def force_logout(user_id: uuid.UUID, body: UserReasonIn, p: Principal = Depends(manage("users")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u = _user(db, user_id)
    ended = sessions.revoke_all(db, u.id, "forced_by_admin")
    rec(db, p, ctx, "auth.force_logout", entity_type="user", entity_id=u.id, reason=need_reason(body.reason),
        meta={"sessions_ended": ended})
    db.commit()
    return {"sessions_ended": ended}


@router.post("/users/{user_id}/reset-mfa")
def reset_mfa(user_id: uuid.UUID, body: UserReasonIn, p: Principal = Depends(manage("users")),
              db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u = _user(db, user_id)
    _guard_staff_target(p, u)
    if u.login_method != LoginMethod.password_mfa:
        raise bad(422, "no_mfa", "This user signs in with a mobile code and has no authenticator.")
    for f in db.execute(select(MfaFactor).where(MfaFactor.user_id == u.id, MfaFactor.status != MfaStatus.disabled)).scalars():
        f.status = MfaStatus.disabled
    sessions.revoke_all(db, u.id, "mfa_reset")
    invite = new_token()
    db.add(ActionToken(user_id=u.id, purpose=TokenPurpose.invite, token_hash=sha256(invite),
                       expires_at=utcnow() + timedelta(hours=72)))
    u.status = UserStatus.invited
    rec(db, p, ctx, "user.reset_mfa", entity_type="user", entity_id=u.id, reason=need_reason(body.reason))
    notify(db, [u.id], "account", "Your authenticator was reset", "Use the new set-up link to register it again.")
    db.commit()
    out = {"message": "Authenticator reset. A new set-up link was sent."}
    if get_settings().dev_tools:
        out["dev_invite_url"] = f"{get_settings().web_base_url}/invite/{invite}"
    return out


@router.post("/users/{user_id}/reset-sign-in")
def reset_sign_in(user_id: uuid.UUID, body: UserReasonIn, p: Principal = Depends(manage("users")),
                  db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """Password users: issue a reset link. OTP users: end all sessions and clear the code limits (new phone)."""
    u = _user(db, user_id)
    _guard_staff_target(p, u)
    reason = need_reason(body.reason)
    ended = sessions.revoke_all(db, u.id, "sign_in_reset")
    u.failed_login_count, u.locked_until = 0, None
    out = {"sessions_ended": ended}
    if u.login_method == LoginMethod.password_mfa:
        raw = new_token()
        db.add(ActionToken(user_id=u.id, purpose=TokenPurpose.password_reset, token_hash=sha256(raw),
                           expires_at=utcnow() + timedelta(minutes=get_settings().reset_minutes)))
        out["message"] = "Signed out everywhere and a password reset link was sent."
        if get_settings().dev_tools:
            out["dev_reset_url"] = f"{get_settings().web_base_url}/reset-password/{raw}"
    else:
        out["message"] = "Signed out everywhere. The user signs in again with a code to their mobile."
    rec(db, p, ctx, "user.reset_sign_in", entity_type="user", entity_id=u.id, reason=reason, meta={"sessions_ended": ended})
    db.commit()
    return out


@router.post("/users/{user_id}/resend-invite")
def resend_invite(user_id: uuid.UUID, p: Principal = Depends(manage("users")), db: Session = Depends(get_db),
                  ctx: ClientCtx = Depends(client_ctx)):
    u = _user(db, user_id)
    if u.status != UserStatus.invited:
        raise bad(409, "not_invited", "This user has already set up their account.")
    out = {"message": "Invite sent again."}
    if u.login_method == LoginMethod.password_mfa:
        raw = new_token()
        db.add(ActionToken(user_id=u.id, purpose=TokenPurpose.invite, token_hash=sha256(raw), expires_at=utcnow() + timedelta(hours=72)))
        if get_settings().dev_tools:
            out["dev_invite_url"] = f"{get_settings().web_base_url}/invite/{raw}"
    rec(db, p, ctx, "user.resend_invite", entity_type="user", entity_id=u.id)
    db.commit()
    return out


class OverrideIn(BaseModel):
    perm: str
    effect: str
    expires_at: str | None = None
    reason: str = Field(max_length=255)


@router.post("/users/{user_id}/overrides")
def add_override(user_id: uuid.UUID, body: OverrideIn, p: Principal = Depends(manage("access")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    """D13: change any right for this one person, with a reason and optional expiry."""
    u = _user(db, user_id)
    if not db.get(Permission, body.perm):
        raise bad(404, "not_found", "Unknown right.")
    if body.effect not in ("grant", "revoke"):
        raise bad(422, "bad_effect", "Choose give or remove.")
    if body.expires_at:
        try:
            exp = datetime.fromisoformat(body.expires_at)
            if exp.tzinfo is None:
                from datetime import UTC
                exp = exp.replace(tzinfo=UTC)
            if exp <= utcnow():
                raise ValueError
        except ValueError:
            raise bad(422, "bad_expiry", "The expiry date must be in the future.")
    if body.effect == "revoke" and body.perm in ("admin.access.manage", "portal.admin.super"):
        _guard_last_super(db, u)
    scope = "all" if u.org.org_type in (OrgType.platform, OrgType.nbfc) else "own_org"
    return submit_change(db, p, ctx, {"kind": "user_override", "user_id": str(u.id), "perm": body.perm, "effect": body.effect,
                                      "scope": scope, "expires_at": body.expires_at, "reason": body.reason})


@router.post("/users/{user_id}/overrides/{override_id}/end")
def end_override(user_id: uuid.UUID, override_id: uuid.UUID, body: UserReasonIn, p: Principal = Depends(manage("access")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    o = db.get(UserPermissionOverride, override_id)
    if not o or o.user_id != user_id or (o.expires_at and o.expires_at <= utcnow()):
        raise bad(404, "not_found", "That personal change isn't active.")
    return submit_change(db, p, ctx, {"kind": "user_override_end", "user_id": str(user_id), "override_id": str(o.id),
                                      "perm": o.permission_code, "effect": o.effect.value, "reason": body.reason})


@router.post("/users/{user_id}/channel")
def user_channel(user_id: uuid.UUID, body: ChannelIn, p: Principal = Depends(manage("access")),
                 db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    if body.channel not in ("web", "app", "both"):
        raise bad(422, "bad_channel", "Choose web, app or both.")
    _user(db, user_id)
    return submit_change(db, p, ctx, {"kind": "user_channel", "user_id": str(user_id), "channel": body.channel, "reason": body.reason})


class UserRoleIn(BaseModel):
    role_id: uuid.UUID
    action: str
    reason: str = Field(max_length=255)


@router.post("/users/{user_id}/roles")
def user_role(user_id: uuid.UUID, body: UserRoleIn, p: Principal = Depends(manage("access")),
              db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u, role = _user(db, user_id), db.get(Role, body.role_id)
    if not role or body.action not in ("add", "remove"):
        raise bad(422, "bad_role", "Choose a role and add or remove.")
    if role.org_type != u.org.org_type:
        raise bad(422, "wrong_side", f"{role.name} is a {role.org_type.value} role; this person is in a {u.org.org_type.value} company.")
    if role.code == "super_admin" and not p.perms.has("portal.admin.super"):
        raise bad(403, "forbidden", "Only a Super admin can give the Super admin role.")
    return submit_change(db, p, ctx, {"kind": "user_role", "user_id": str(u.id), "role_id": str(role.id),
                                      "action": body.action, "reason": body.reason})


# ================================================================ admin team (Super admin + officers)

def officer_rights(db: Session, u: User) -> dict:
    eff = permissions.compute(db, u)[0]
    out = {}
    for m in MODULE_KEYS:
        out[m] = "full" if f"admin.{m}.manage" in eff else "view" if f"admin.{m}.view" in eff else "none"
    return out


def creator_rights(p: Principal) -> dict:
    return {m: level(p, m) for m in MODULE_KEYS}


def set_officer_rights(db: Session, u: User, rights: dict, create_officers: bool, actor: User, reason: str) -> None:
    """Express the wanted module rights as personal grants/revokes on top of the officer role defaults."""
    role = db.execute(select(Role).where(Role.code == "verification_officer")).scalar()
    base = {rp.permission_code for rp in db.execute(select(RolePermission).where(RolePermission.role_id == role.id)).scalars()}
    want: dict[str, str] = {}
    for m in MODULE_KEYS:
        lvl = rights.get(m, "none")
        scope = "own" if m in OFFICER_OWN_SCOPE else "all"
        if lvl in ("view", "full"):
            want[f"admin.{m}.view"] = scope
        if lvl == "full":
            want[f"admin.{m}.manage"] = scope
    if create_officers:
        want["admin.officer.create"] = "all"
    now = utcnow()
    managed = {f"admin.{m}.{x}" for m in MODULE_KEYS for x in ("view", "manage")} | {"admin.officer.create"}
    for o in db.execute(select(UserPermissionOverride).where(UserPermissionOverride.user_id == u.id,
                                                             UserPermissionOverride.permission_code.in_(managed))).scalars():
        if not o.expires_at or o.expires_at > now:
            o.expires_at = now
    for code in managed:
        if code in want and code not in base:
            db.add(UserPermissionOverride(user_id=u.id, permission_code=code, effect=OverrideEffect.grant,
                                          scope=Scope(want[code]), granted_by=actor.id, reason=reason))
        elif code not in want and code in base:
            db.add(UserPermissionOverride(user_id=u.id, permission_code=code, effect=OverrideEffect.revoke,
                                          scope=Scope.all, granted_by=actor.id, reason=reason))
    db.flush()
    _bump_user(db, u)


def create_staff(db: Session, name: str, email: str, mobile: str | None, role_code: str, actor: User) -> tuple[User, str]:
    email = (email or "").strip().lower()
    if "@" not in email:
        raise bad(422, "bad_email", "Enter a work email.")
    if db.execute(select(User).where(User.email == email)).scalar():
        raise bad(409, "duplicate", "Someone already uses this email.")
    phone = normalise_phone(mobile) if mobile else None
    if mobile and not phone:
        raise bad(422, "bad_mobile", "Enter a 10-digit Indian mobile number.")
    if phone and db.execute(select(User).where(User.phone == phone)).scalar():
        raise bad(409, "duplicate", "Someone already uses this mobile number.")
    platform = db.execute(select(Organisation).where(Organisation.org_type == OrgType.platform)).scalar()
    u = User(org_id=platform.id, full_name=name.strip(), email=email, phone=phone, login_method=LoginMethod.password_mfa,
             login_channel=LoginChannel.web, status=UserStatus.invited, created_by=actor.id)
    db.add(u)
    db.flush()
    role = db.execute(select(Role).where(Role.code == role_code)).scalar()
    db.add(UserRole(user_id=u.id, role_id=role.id, granted_by=actor.id, reason="Admin team"))
    invite = new_token()
    db.add(ActionToken(user_id=u.id, purpose=TokenPurpose.invite, token_hash=sha256(invite),
                       expires_at=utcnow() + timedelta(hours=get_settings().invite_hours)))
    db.flush()
    return u, invite


@router.get("/team")
def team(p: Principal = Depends(require("admin.team.view")), db: Session = Depends(get_db)):
    platform_users = db.execute(select(User).join(Organisation).where(Organisation.org_type == OrgType.platform)
                                .order_by(User.full_name)).scalars().all()
    out = []
    for u in platform_users:
        roles_ = _roles_of(db, u.id)
        eff = permissions.compute(db, u)[0]
        rights = officer_rights(db, u)
        out.append({"id": str(u.id), "name": u.full_name, "email": u.email, "phone": u.phone,
                    "roles": [r.name for r in roles_], "super": any(r.code == "super_admin" for r in roles_),
                    "status": u.status.value, "last_login_at": jsonable(u.last_login_at), "mfa": _mfa(db, u.id),
                    "rights": rights, "full": sum(1 for v in rights.values() if v == "full"),
                    "view": sum(1 for v in rights.values() if v == "view"),
                    "create_officers": "admin.officer.create" in eff})
    return {"modules": [{"key": k, "label": lbl, "default": d} for k, lbl, d in ADMIN_MODULES], "staff": out,
            "my_rights": creator_rights(p), "can_create": p.perms.has("admin.officer.create") or p.perms.has("admin.team.manage"),
            "is_super": p.perms.has("portal.admin.super")}


class OfficerIn(BaseModel):
    kind: str = "officer"  # officer | super_admin
    name: str = Field(min_length=2, max_length=150)
    email: str = Field(max_length=254)
    mobile: str | None = Field(default=None, max_length=20)
    rights: dict[str, str] = Field(default_factory=lambda: dict(OFFICER_DEFAULT_RIGHTS))
    create_officers: bool = True
    reason: str = Field(default="New team member", max_length=255)


def _check_ceiling(p: Principal, rights: dict, create_officers: bool) -> None:
    """Officers may only give rights equal to or lesser than their own (9 Dec 2026 rule)."""
    if p.perms.has("admin.team.manage"):
        return
    mine = creator_rights(p)
    over = [m for m in MODULE_KEYS if LEVELS[rights.get(m, "none")] > LEVELS[mine[m]]]
    if create_officers and not p.perms.has("admin.officer.create"):
        over.append("create officers")
    if over:
        labels = {k: lbl for k, lbl, _ in ADMIN_MODULES}
        raise bad(403, "exceeds_own_rights", "You can't give more than you have: " + ", ".join(labels.get(m, m) for m in over) + ".",
                  modules=over)


@router.post("/team")
def add_team_member(body: OfficerIn, p: Principal = Depends(require("admin.officer.create")),
                    db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    for m, lvl in body.rights.items():
        if m not in MODULE_KEYS or lvl not in LEVELS:
            raise bad(422, "bad_rights", "Each module must be No access, View only or Full.")
    if body.kind == "super_admin":
        if not p.perms.has("portal.admin.super"):
            raise bad(403, "forbidden", "Only a Super admin can add another Super admin. Officers can never create one.")
        return submit_change(db, p, ctx, {"kind": "add_super_admin", "name": body.name, "email": body.email,
                                          "mobile": body.mobile, "reason": body.reason})
    _check_ceiling(p, body.rights, body.create_officers)
    u, invite = create_staff(db, body.name, body.email, body.mobile, "verification_officer", p.user)
    reason = need_reason(body.reason)
    privileged = change_needs_second(db, {"kind": "officer_rights", "rights": body.rights})
    if privileged:
        # The officer is created with default rights; the privileged part waits for a second Super admin.
        set_officer_rights(db, u, {m: (OFFICER_DEFAULT_RIGHTS[m] if m in PRIVILEGED_MODULES else body.rights.get(m, "none"))
                                   for m in MODULE_KEYS}, body.create_officers, p.user, reason)
        db.add(AccessChangeRequest(kind="officer_rights", summary=f"{u.full_name}: Verification officer rights updated",
                                   change={"kind": "officer_rights", "user_id": str(u.id), "rights": body.rights,
                                           "create_officers": body.create_officers, "reason": reason},
                                   reason=reason, requested_by=p.user.id))
    else:
        set_officer_rights(db, u, body.rights, body.create_officers, p.user, reason)
    rec(db, p, ctx, "admin.officer_create", entity_type="user", entity_id=u.id, reason=reason,
        meta={"email": u.email, "rights": body.rights, "create_officers": body.create_officers, "creator_is_super": p.perms.has("portal.admin.super")})
    alert_supers(db, "Verification officer added", f"{p.user.full_name} added {u.full_name} ({u.email}).", "/admin/team",
                 kind="officer_created")
    db.commit()
    out = {"id": str(u.id), "pending_privileged": privileged,
           "message": "Officer added. An invite asks them to set a password and an authenticator."}
    if get_settings().dev_tools:
        out["dev_invite_url"] = f"{get_settings().web_base_url}/invite/{invite}"
    return out


class RightsIn(BaseModel):
    rights: dict[str, str]
    create_officers: bool = True
    reason: str = Field(max_length=255)


@router.put("/team/{user_id}/rights")
def edit_rights(user_id: uuid.UUID, body: RightsIn, p: Principal = Depends(manage("team")),
                db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    u = _user(db, user_id)
    if any(r.code == "super_admin" for r in _roles_of(db, u.id)):
        raise bad(409, "super_full", "Super admins always have Full on every module.")
    if not any(r.code == "verification_officer" for r in _roles_of(db, u.id)):
        raise bad(422, "not_officer", "This person isn't a Verification officer.")
    for m, lvl in body.rights.items():
        if m not in MODULE_KEYS or lvl not in LEVELS:
            raise bad(422, "bad_rights", "Each module must be No access, View only or Full.")
    return submit_change(db, p, ctx, {"kind": "officer_rights", "user_id": str(u.id), "rights": body.rights,
                                      "create_officers": body.create_officers, "reason": body.reason})

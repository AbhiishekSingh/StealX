"""Shared helpers for the System Admin module: module rights, alerts, settings, masking, paging."""
import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.deps import ClientCtx, Principal, client_ctx, require
from app.models import Role, User, UserRole, UserStatus
from app.models_admin import InboxItem, NotificationLog, SettingVersion
from app.seed_data import SETTINGS
from app.security import utcnow


# ---------------------------------------------------------------- module rights

def view(module: str):
    return require(f"admin.{module}.view")


def manage(module: str):
    return require(f"admin.{module}.manage")


def level(p: Principal, module: str) -> str:
    if p.perms.has(f"admin.{module}.manage"):
        return "full"
    if p.perms.has(f"admin.{module}.view"):
        return "view"
    return "none"


def own_only(p: Principal, module: str) -> bool:
    s = p.perms.scope(f"admin.{module}.view")
    return s is not None and s.value == "own"


def bad(code: int, key: str, message: str, **extra) -> HTTPException:
    return HTTPException(code, detail={"code": key, "message": message, **extra})


def need_reason(reason: str | None, what: str = "this change") -> str:
    r = (reason or "").strip()
    if len(r) < 3:
        raise bad(422, "reason_required", f"Give a reason for {what}.")
    return r[:255]


def rec(db: Session, p: Principal, ctx: ClientCtx, action: str, **kw) -> None:
    """Audit an admin action in the current transaction."""
    audit.record(db, action, actor_user_id=p.user.id, actor_org_id=p.user.org_id,
                 ip=ctx.ip, user_agent=ctx.user_agent, **kw)


# ---------------------------------------------------------------- notifications to people

def super_admin_ids(db: Session) -> list[uuid.UUID]:
    return list(db.execute(
        select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
        .where(Role.code == "super_admin", User.status == UserStatus.active)
    ).scalars())


def notify(db: Session, user_ids, kind: str, title: str, body: str | None = None, link: str | None = None) -> None:
    for uid in set(user_ids):
        db.add(InboxItem(user_id=uid, kind=kind, title=title, body=body, link=link))
        db.add(NotificationLog(event=kind, channel="in_app", to_user=uid, status="delivered"))


def alert_supers(db: Session, title: str, body: str | None = None, link: str | None = None, kind: str = "access_change") -> None:
    notify(db, super_admin_ids(db), kind, title, body, link)


Side = str | dict[str, str] | None  # one value, or one per company type: {"buyer": ..., "stockist": ..., "nbfc": ...}


def _for_side(v: Side, org_type: str) -> str | None:
    return v.get(org_type) if isinstance(v, dict) else v


def notify_org(db: Session, org_id: uuid.UUID, kind: str, title: str, body: str | None = None,
               channels: tuple[str, ...] = ("in_app", "sms", "whatsapp"), link: Side = None, perm: Side = None) -> None:
    """Tell a company's people. `perm` limits it to holders of a permission (so a Purchase manager isn't told
    "this needs your approval"); `link` opens the right page. External channels are logged as not connected until N7."""
    from app import permissions
    from app.models import Organisation

    org = db.get(Organisation, org_id)
    if org is None:
        return
    otype = org.org_type.value
    need, href = _for_side(perm, otype), _for_side(link, otype)
    people = db.execute(select(User).where(User.org_id == org_id, User.status.in_([UserStatus.active, UserStatus.invited]))).scalars().all()
    for u in people:
        if need and not permissions.effective(db, u).has(need):
            continue
        if "in_app" in channels:
            db.add(InboxItem(user_id=u.id, kind=kind, title=title, body=body, link=href))
            db.add(NotificationLog(event=kind, channel="in_app", to_user=u.id, to_org=org_id, status="delivered"))
        for ch in channels:
            if ch != "in_app":
                db.add(NotificationLog(event=kind, channel=ch, to_user=u.id, to_org=org_id, status="failed",
                                       detail="Provider not connected yet (decision N7)"))


# Where each kind of company notification opens, and who should get it.
DEALS = {"buyer": "/buyer/deals", "stockist": "/stockist/deals"}
ORDERS = {"buyer": "/buyer/orders", "stockist": "/stockist/orders"}
PROFILE = {"buyer": "/buyer/profile", "stockist": "/stockist/profile"}


def order_link(oid) -> dict[str, str]:
    return {"buyer": f"/buyer/orders?open={oid}", "stockist": f"/stockist/orders?open={oid}"}


def dispute_link(did) -> dict[str, str]:
    return {"buyer": f"/buyer/disputes?open={did}", "stockist": f"/stockist/disputes?open={did}"}


# ---------------------------------------------------------------- settings (versioned)

def get_setting(db: Session, key: str) -> Any:
    row = db.execute(select(SettingVersion).where(SettingVersion.key == key)
                     .order_by(SettingVersion.version.desc()).limit(1)).scalar()
    return row.value["v"] if row else SETTINGS[key][1]


def validate_setting(key: str, value: Any) -> Any:
    if key not in SETTINGS:
        raise bad(404, "unknown_setting", "Unknown setting.")
    label, _, kind, _, bounds, _ = SETTINGS[key]
    if kind == "bool":
        if not isinstance(value, bool):
            raise bad(422, "invalid_value", f"{label}: choose on or off.")
        return value
    if kind == "time":
        try:
            h, m = str(value).split(":")
            assert 0 <= int(h) < 24 and 0 <= int(m) < 60
            return f"{int(h):02d}:{int(m):02d}"
        except Exception:
            raise bad(422, "invalid_value", f"{label}: use a time like 11:00.")
    if kind == "day_list":
        try:
            days = sorted({int(x) for x in value}, reverse=True)
        except Exception:
            raise bad(422, "invalid_value", f"{label}: list whole numbers of days.")
        if not days or any(d < bounds[0] or d > bounds[1] for d in days):
            raise bad(422, "invalid_value", f"{label}: each value must be {bounds[0]}–{bounds[1]} days.")
        return days
    if kind == "optional_number" and (value is None or value == ""):
        return None
    try:
        num = int(value)
    except Exception:
        raise bad(422, "invalid_value", f"{label}: enter a whole number.")
    if bounds and not (bounds[0] <= num <= bounds[1]):
        raise bad(422, "out_of_range", f"{label} must be between {bounds[0]} and {bounds[1]}.")
    return num


def set_setting(db: Session, key: str, value: Any, by: uuid.UUID | None, reason: str) -> SettingVersion:
    value = validate_setting(key, value)
    last = db.execute(select(SettingVersion).where(SettingVersion.key == key)
                      .order_by(SettingVersion.version.desc()).limit(1)).scalar()
    row = SettingVersion(key=key, value={"v": value}, version=(last.version + 1) if last else 1,
                         changed_by=by, reason=reason)
    db.add(row)
    db.flush()
    return row


# ---------------------------------------------------------------- formatting & export

def mask_tail(last4: str | None, total: int) -> str | None:
    return None if not last4 else "•" * (total - 4) + last4


def jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


def row(obj, *fields: str) -> dict:
    return {f: jsonable(getattr(obj, f)) for f in fields}


def period(frm: str | None, to: str | None, default_days: int = 30) -> tuple[datetime, datetime]:
    end = datetime.fromisoformat(to).replace(tzinfo=UTC) + timedelta(days=1) if to else utcnow()
    start = datetime.fromisoformat(frm).replace(tzinfo=UTC) if frm else end - timedelta(days=default_days)
    if start >= end:
        raise bad(422, "bad_period", "The start date must be before the end date.")
    return start, end


def export(db: Session, p: Principal, ctx: ClientCtx, name: str, columns: list[str], rows: list[list], fmt: str):
    """CSV or Excel download. Every export is audited (who, what, how many rows)."""
    rec(db, p, ctx, "export.download", entity_type="export", entity_id=name,
        meta={"format": fmt, "rows": len(rows), "columns": columns})
    db.commit()
    stamp = utcnow().strftime("%Y%m%d-%H%M")
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font

        wb = Workbook()
        ws = wb.active
        ws.title = name[:31]
        ws.append(columns)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([jsonable(v) for v in r])
        for i, col in enumerate(columns, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = max(12, min(40, len(col) + 4))
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                 headers={"Content-Disposition": f'attachment; filename="steelx-{name}-{stamp}.xlsx"'})
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(columns)
    for r in rows:
        w.writerow([jsonable(v) for v in r])
    return StreamingResponse(iter([out.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="steelx-{name}-{stamp}.csv"'})


__all__ = ["view", "manage", "level", "own_only", "bad", "need_reason", "rec", "notify", "notify_org",
           "alert_supers", "get_setting", "set_setting", "validate_setting", "mask_tail", "jsonable", "row",
           "period", "export", "client_ctx", "Depends", "Principal", "ClientCtx"]

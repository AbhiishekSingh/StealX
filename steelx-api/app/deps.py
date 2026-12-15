"""Request dependencies: client context, current user, CSRF and permission checks."""
import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app import audit, permissions
from app.db import SessionLocal, get_db
from app.models import AuditOutcome, AuthSession, OrgStatus, SessionStatus, User, UserStatus
from app.security import consteq, decode_access_token, utcnow

ACCESS_COOKIE = "sx_at"
REFRESH_COOKIE = "sx_rt"
CSRF_COOKIE = "sx_csrf"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class ClientCtx:
    ip: str | None
    user_agent: str | None
    channel: str  # web | app


def client_ctx(request: Request, x_client: str | None = Header(default=None)) -> ClientCtx:
    # Behind the AWS load balancer, uvicorn runs with --proxy-headers so client.host is the real IP.
    ip = request.client.host if request.client else None
    if ip and not _looks_like_ip(ip):
        ip = None
    channel = "app" if (x_client or "").lower() == "app" else "web"
    return ClientCtx(ip=ip, user_agent=request.headers.get("user-agent"), channel=channel)


def _looks_like_ip(v: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(v)
        return True
    except ValueError:
        return False


@dataclass
class Principal:
    user: User
    session: AuthSession
    perms: permissions.Effective
    via_cookie: bool
    view_as_id: uuid.UUID | None = None   # set during a read-only support view
    view_as_admin: uuid.UUID | None = None


VIEW_AS_WRITE_ALLOWED = ("/api/v1/admin/view-as/",)  # only "end support view" may be posted from inside it


def _view_as_principal(request: Request, db: Session, data: dict) -> "Principal":
    from app.models_admin import ViewAsSession

    va = db.get(ViewAsSession, uuid.UUID(data["sid"]))
    now = utcnow()
    if not va or va.ended_at or va.expires_at <= now or str(va.target_user_id) != data["sub"]:
        raise _unauthorised("This support view has ended.")
    if request.method not in SAFE_METHODS and not request.url.path.startswith(VIEW_AS_WRITE_ALLOWED):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={
            "code": "support_view_read_only", "message": "Support view is read only. Nothing can be changed."})
    user = db.get(User, va.target_user_id)
    if request.method in SAFE_METHODS:
        pages = list(va.pages or [])
        path = request.url.path
        if not pages or pages[-1]["path"] != path:
            pages.append({"path": path, "at": now.isoformat()})
            va.pages = pages[-500:]
            audit.record(db, "support.view_page", actor_user_id=va.admin_user_id, entity_type="user",
                         entity_id=user.id, meta={"session": str(va.id), "path": path})
            db.commit()
    fake = AuthSession(id=va.id, user_id=user.id, status=SessionStatus.active, channel="web",
                       idle_expires_at=va.expires_at, absolute_expires_at=va.expires_at)
    _company_context(db, user)
    return Principal(user=user, session=fake, perms=permissions.effective(db, user), via_cookie=False,
                     view_as_id=va.id, view_as_admin=va.admin_user_id)


def _unauthorised(msg: str = "Please sign in again.") -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail={"code": "not_signed_in", "message": msg})


def current_principal(request: Request, db: Session = Depends(get_db)) -> Principal:
    token, via_cookie = None, False
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    elif request.cookies.get(ACCESS_COOKIE):
        token, via_cookie = request.cookies[ACCESS_COOKIE], True
    if not token:
        raise _unauthorised()

    data = decode_access_token(token)
    if not data:
        raise _unauthorised("Your session has expired.")
    if data.get("va"):
        return _view_as_principal(request, db, data)

    # CSRF: cookie-authenticated, state-changing requests need the double-submit header.
    if via_cookie and request.method not in SAFE_METHODS:
        header = request.headers.get("x-csrf-token", "")
        cookie = request.cookies.get(CSRF_COOKIE, "")
        if not header or not cookie or not consteq(header, cookie):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail={"code": "csrf", "message": "Refresh the page and try again."})

    session = db.get(AuthSession, uuid.UUID(data["sid"]))
    now = utcnow()
    if (
        not session
        or str(session.user_id) != data["sub"]
        or session.status != SessionStatus.active
        or session.idle_expires_at <= now
        or session.absolute_expires_at <= now
    ):
        raise _unauthorised("Your session has ended. Please sign in again.")

    user = db.get(User, session.user_id)
    if not user or user.status != UserStatus.active or user.org.status in (
        OrgStatus.suspended, OrgStatus.deactivated
    ):
        raise _unauthorised("This account can't be used right now.")

    _company_context(db, user)
    return Principal(user=user, session=session, perms=permissions.effective(db, user), via_cookie=via_cookie)


def _company_context(db: Session, user: User, actor: User | None = None) -> None:
    """Company users only see their company's rows in RLS-protected tables (second layer, C06)."""
    from app.db import set_company_context
    from app.models import OrgType

    if user.org and user.org.org_type != OrgType.platform:
        set_company_context(db, user.org_id, (actor or user).id)


def require(code: str):
    """FastAPI dependency: deny by default unless the caller holds `code`. Denials are audited."""

    def checker(
        p: Principal = Depends(current_principal), ctx: ClientCtx = Depends(client_ctx)
    ) -> Principal:
        if not p.perms.has(code):
            # Written in its own transaction so the evidence survives the request failing.
            with SessionLocal() as s:
                audit.record(
                    s, "access.denied", outcome=AuditOutcome.denied,
                    actor_user_id=p.user.id, actor_org_id=p.user.org_id,
                    reason=f"missing permission {code}", meta={"permission": code},
                    ip=ctx.ip, user_agent=ctx.user_agent,
                )
                s.commit()
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail={"code": "forbidden", "message": "You don't have access to do this."},
            )
        return p

    return checker

"""Session lifecycle: start, rotate, revoke, and cookie handling."""
import uuid
from datetime import timedelta

from fastapi import HTTPException, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.deps import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE, ClientCtx
from app.models import (
    AuditOutcome,
    AuthSession,
    LoginChannel,
    LoginMethod,
    RefreshToken,
    SessionStatus,
    User,
)
from app.security import make_access_token, new_token, sha256, utcnow


def _policy(user: User, channel: str) -> tuple[timedelta, timedelta]:
    """(idle timeout, absolute lifetime) for this user and channel."""
    s = get_settings()
    if user.login_method == LoginMethod.password_mfa:
        return timedelta(minutes=s.staff_idle_minutes), timedelta(hours=s.staff_absolute_hours)
    days = s.company_app_days if channel == "app" else s.company_web_days
    return timedelta(days=days), timedelta(days=days)


def check_channel(user: User, ctx: ClientCtx) -> None:
    allowed = user.login_channel == LoginChannel.both or user.login_channel.value == ctx.channel
    if not allowed:
        where = "the Steel Exchange app" if user.login_channel == LoginChannel.app else "the website"
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "channel_not_allowed", "message": f"This account signs in on {where}."},
        )


class Issued:
    def __init__(self, session: AuthSession, access: str, refresh: str, csrf: str):
        self.session, self.access, self.refresh, self.csrf = session, access, refresh, csrf


def start(db: Session, user: User, ctx: ClientCtx, method: str) -> Issued:
    """Create a session for a fully authenticated user. Caller commits."""
    check_channel(user, ctx)
    idle, absolute = _policy(user, ctx.channel)
    now = utcnow()
    sess = AuthSession(
        id=uuid.uuid4(), user_id=user.id, status=SessionStatus.active, channel=ctx.channel,
        created_at=now, last_seen_at=now, idle_expires_at=now + min(idle, absolute),
        absolute_expires_at=now + absolute, ip=ctx.ip, user_agent=(ctx.user_agent or "")[:400] or None,
    )
    db.add(sess)
    refresh = new_token()
    db.add(RefreshToken(session_id=sess.id, token_hash=sha256(refresh)))
    user.last_login_at = now
    user.failed_login_count = 0
    user.locked_until = None
    db.flush()
    audit.record(
        db, "auth.login", actor_user_id=user.id, actor_org_id=user.org_id,
        entity_type="auth_session", entity_id=sess.id,
        meta={"method": method, "channel": ctx.channel}, ip=ctx.ip, user_agent=ctx.user_agent,
    )
    return Issued(sess, make_access_token(user.id, sess.id, user.perm_version), refresh, new_token())


def rotate(db: Session, raw_refresh: str, ctx: ClientCtx) -> Issued:
    """Exchange a refresh token for a new pair. Re-use of an old token kills the session."""
    unauth = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail={"code": "not_signed_in", "message": "Your session has ended. Please sign in again."},
    )
    rt = db.execute(select(RefreshToken).where(RefreshToken.token_hash == sha256(raw_refresh))).scalar()
    if not rt:
        raise unauth
    sess = db.get(AuthSession, rt.session_id)
    user = db.get(User, sess.user_id)
    now = utcnow()
    if rt.used_at is not None:
        if sess.status == SessionStatus.active:
            revoke_session(db, sess, "refresh_reuse")
            audit.record(
                db, "auth.refresh_reuse_detected", outcome=AuditOutcome.denied,
                actor_user_id=user.id, actor_org_id=user.org_id, entity_type="auth_session",
                entity_id=sess.id, reason="An old refresh token was used again; session revoked.",
                ip=ctx.ip, user_agent=ctx.user_agent,
            )
            db.commit()
        raise unauth
    if sess.status != SessionStatus.active or sess.idle_expires_at <= now or sess.absolute_expires_at <= now:
        raise unauth
    if user.status.value != "active":
        raise unauth

    rt.used_at = now
    refresh = new_token()
    db.add(RefreshToken(session_id=sess.id, token_hash=sha256(refresh)))
    idle, _ = _policy(user, sess.channel)
    sess.last_seen_at = now
    sess.idle_expires_at = min(now + idle, sess.absolute_expires_at)
    db.flush()
    return Issued(sess, make_access_token(user.id, sess.id, user.perm_version), refresh, new_token())


def revoke_session(db: Session, sess: AuthSession, reason: str) -> None:
    if sess.status == SessionStatus.active:
        sess.status = SessionStatus.revoked
        sess.revoked_at = utcnow()
        sess.revoked_reason = reason


def revoke_all(db: Session, user_id: uuid.UUID, reason: str) -> int:
    res = db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.status == SessionStatus.active)
        .values(status=SessionStatus.revoked, revoked_at=utcnow(), revoked_reason=reason)
    )
    return res.rowcount or 0


# ---------- cookies ----------

def set_cookies(resp: Response, issued: Issued) -> None:
    s = get_settings()
    common = dict(secure=s.cookie_secure, samesite="lax", domain=s.cookie_domain)
    resp.set_cookie(ACCESS_COOKIE, issued.access, max_age=s.access_token_minutes * 60,
                    httponly=True, path="/api", **common)
    ttl = int((issued.session.absolute_expires_at - utcnow()).total_seconds())
    resp.set_cookie(REFRESH_COOKIE, issued.refresh, max_age=ttl, httponly=True, path="/api/v1/auth", **common)
    resp.set_cookie(CSRF_COOKIE, issued.csrf, max_age=ttl, httponly=False, path="/", **common)


def clear_cookies(resp: Response) -> None:
    s = get_settings()
    resp.delete_cookie(ACCESS_COOKIE, path="/api", domain=s.cookie_domain)
    resp.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth", domain=s.cookie_domain)
    resp.delete_cookie(CSRF_COOKIE, path="/", domain=s.cookie_domain)

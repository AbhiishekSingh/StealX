"""Login module endpoints — /api/v1/auth/*"""
import hmac
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, permissions, sessions
from app.config import get_settings
from app.db import get_db
from app.deps import CSRF_COOKIE, REFRESH_COOKIE, ClientCtx, Principal, client_ctx, current_principal
from app.models import (
    ActionToken,
    AuditEvent,
    AuditOutcome,
    AuthSession,
    BackupCode,
    LoginMethod,
    MfaFactor,
    MfaStatus,
    OrgStatus,
    OtpChallenge,
    SessionStatus,
    TokenPurpose,
    User,
    UserStatus,
)
from app.security import (
    consteq,
    decrypt,
    encrypt,
    hash_password,
    keyed_hash,
    mask_phone,
    new_backup_codes,
    new_otp,
    new_token,
    new_totp_secret,
    normalise_backup_code,
    normalise_phone,
    password_problems,
    sha256,
    totp_match_step,
    totp_uri,
    utcnow,
    verify_password,
)
from app.sms import get_sms_sender

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

# Which permission lets an account use each password portal. Admins can rewire these.
PORTALS = {
    "super_admin": ("portal.admin.super", "Super admin"),
    "verification_officer": ("portal.admin.officer", "Verification officer"),
    "nbfc": ("portal.nbfc", "NBFC partner"),
}


def err(code: int, key: str, message: str, **extra) -> HTTPException:
    return HTTPException(code, detail={"code": key, "message": message, **extra})


def session_body(db: Session, user: User, issued: sessions.Issued, ctx: ClientCtx) -> dict:
    body = {
        "user": user_summary(db, user),
        "session": {
            "id": str(issued.session.id),
            "idle_expires_at": issued.session.idle_expires_at.isoformat(),
            "absolute_expires_at": issued.session.absolute_expires_at.isoformat(),
        },
    }
    if ctx.channel == "app":  # the mobile app keeps tokens in secure storage, not cookies
        body["tokens"] = {"access_token": issued.access, "refresh_token": issued.refresh}
    return body


def user_summary(db: Session, user: User) -> dict:
    from app.models import UserRole

    roles = db.execute(select(UserRole).where(UserRole.user_id == user.id)).scalars().all()
    return {
        "id": str(user.id),
        "full_name": user.full_name,
        "email": user.email,
        "phone": mask_phone(user.phone) if user.phone else None,
        "login_method": user.login_method.value,
        "theme": user.theme or "dark",
        "roles": [{"code": r.role.code, "name": r.role.name} for r in roles],
        "org": {
            "id": str(user.org.id),
            "name": user.org.trade_name or user.org.legal_name,
            "type": user.org.org_type.value,
            "status": user.org.status.value,
        },
    }


def _account_usable(user: User) -> None:
    if user.status in (UserStatus.suspended, UserStatus.deactivated):
        raise err(403, "account_suspended", "This account is suspended. Contact your company owner or Steel Exchange support.")
    if user.org.status in (OrgStatus.suspended, OrgStatus.deactivated):
        raise err(403, "org_suspended", "Your company's account is suspended. Contact Steel Exchange support.")


# ======================================================================
# Phone + OTP  (stockist and buyer users)
# ======================================================================

class OtpRequestIn(BaseModel):
    phone: str = Field(max_length=20)


class OtpVerifyIn(BaseModel):
    challenge_id: uuid.UUID
    code: str = Field(max_length=10)


def _test_account(key: str | None) -> bool:
    """A listed test account on a staging server (see Settings.test_login)."""
    return bool(key) and key.lower() in get_settings().test_accounts()


def otp_limits(db: Session, phone: str, ctx: ClientCtx, shared_test: bool = False) -> None:
    """Resend wait, per-number and per-network hourly limits (shared by sign-in and sign-up codes)."""
    s = get_settings()
    now = utcnow()
    hour_ago = now - timedelta(hours=1)
    last = db.execute(
        select(OtpChallenge.created_at).where(OtpChallenge.phone == phone)
        .order_by(OtpChallenge.created_at.desc()).limit(1)
    ).scalar()
    if last and not shared_test and (now - last).total_seconds() < s.otp_resend_seconds:
        wait = s.otp_resend_seconds - int((now - last).total_seconds())
        raise err(429, "otp_too_soon", f"Wait {wait} seconds before asking for a new code.", retry_after=wait)
    per_phone = db.execute(
        select(func.count()).select_from(OtpChallenge)
        .where(OtpChallenge.phone == phone, OtpChallenge.created_at > hour_ago)
    ).scalar()
    if per_phone >= s.otp_per_phone_per_hour and not shared_test:
        audit.record(db, "auth.otp_rate_limited", outcome=AuditOutcome.denied, meta={"phone": mask_phone(phone)}, ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
        raise err(429, "otp_limit", "Too many codes requested for this number. Try again in an hour.", retry_after=3600)
    if ctx.ip:
        per_ip = db.execute(
            select(func.count()).select_from(OtpChallenge)
            .where(OtpChallenge.ip == ctx.ip, OtpChallenge.created_at > hour_ago)
        ).scalar()
        if per_ip >= s.otp_per_ip_per_hour:
            audit.record(db, "auth.otp_rate_limited", outcome=AuditOutcome.denied, meta={"by": "ip"}, ip=ctx.ip, user_agent=ctx.user_agent)
            db.commit()
            raise err(429, "otp_limit", "Too many codes requested from this network. Try again later.", retry_after=3600)


@router.post("/otp/request")
def otp_request(body: OtpRequestIn, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    s = get_settings()
    phone = normalise_phone(body.phone)
    if not phone:
        raise err(422, "invalid_phone", "Enter a 10-digit Indian mobile number.")

    now = utcnow()
    shared_test = _test_account(phone)  # several testers share these logins: no per-number limits
    otp_limits(db, phone, ctx, shared_test)

    user = db.execute(
        select(User).where(User.phone == phone, User.login_method == LoginMethod.otp)
    ).scalar()
    test = bool(user) and shared_test
    code = s.test_login_code if test else new_otp()
    ch = OtpChallenge(
        phone=phone, user_id=user.id if user else None, code_hash=keyed_hash(code),
        expires_at=now + timedelta(seconds=s.otp_ttl_seconds), ip=ctx.ip,
    )
    db.add(ch)
    db.flush()
    # Same response whether or not the number is registered, so numbers can't be harvested.
    if user and not test:
        get_sms_sender().send_otp(phone, code)
    audit.record(
        db, "auth.otp_requested", actor_user_id=user.id if user else None,
        actor_org_id=user.org_id if user else None, entity_type="otp_challenge", entity_id=ch.id,
        meta={"phone": mask_phone(phone), "known": bool(user), **({"test_login": True} if test else {})},
        ip=ctx.ip, user_agent=ctx.user_agent,
    )
    db.commit()
    out = {
        "challenge_id": str(ch.id),
        "phone": mask_phone(phone),
        "expires_in": s.otp_ttl_seconds,
        "resend_in": s.otp_resend_seconds,
    }
    if s.otp_dev_mode and user:
        out["dev_code"] = code
    return out


@router.post("/otp/verify")
def otp_verify(body: OtpVerifyIn, response: Response, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    s = get_settings()
    now = utcnow()
    ch = db.get(OtpChallenge, body.challenge_id, with_for_update=True)
    if not ch or ch.consumed_at or ch.expires_at <= now:
        raise err(400, "otp_expired", "This code has expired. Ask for a new one.")
    if ch.attempts >= s.otp_max_attempts:
        raise err(400, "otp_locked", "Too many wrong codes. Ask for a new one.")

    ch.attempts += 1
    code = "".join(c for c in body.code if c.isdigit())
    ok = ch.user_id is not None and ch.purpose == "login" and consteq(keyed_hash(code), ch.code_hash)
    if not ok:
        left = s.otp_max_attempts - ch.attempts
        audit.record(db, "auth.otp_failed", outcome=AuditOutcome.failed, actor_user_id=ch.user_id,
                     entity_type="otp_challenge", entity_id=ch.id, meta={"attempts_left": left},
                     ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
        if left <= 0:
            raise err(400, "otp_locked", "Too many wrong codes. Ask for a new one.")
        raise err(400, "otp_invalid", f"That code isn't right. {left} {'try' if left == 1 else 'tries'} left.", attempts_left=left)

    ch.consumed_at = now
    user = db.get(User, ch.user_id)
    try:
        _account_usable(user)
    except HTTPException:
        audit.record(db, "auth.login", outcome=AuditOutcome.denied, actor_user_id=user.id,
                     actor_org_id=user.org_id, reason="account or company suspended", ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
        raise
    if user.status == UserStatus.invited:  # staff added by an owner: first OTP confirms the phone
        user.status = UserStatus.active
    issued = sessions.start(db, user, ctx, method="otp")
    db.commit()
    sessions.set_cookies(response, issued)
    return session_body(db, user, issued, ctx)


# ======================================================================
# Email + password + authenticator  (System admin, NBFC)
# ======================================================================

class PasswordLoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)
    portal: str


class MfaVerifyIn(BaseModel):
    mfa_token: str = Field(max_length=100)
    code: str = Field(max_length=20)


@router.post("/password/login")
def password_login(body: PasswordLoginIn, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    s = get_settings()
    if body.portal not in PORTALS:
        raise err(422, "invalid_portal", "Choose how you are signing in.")
    perm_code, portal_name = PORTALS[body.portal]
    now = utcnow()

    if ctx.ip:
        fails = db.execute(
            select(func.count()).select_from(AuditEvent).where(
                AuditEvent.action == "auth.password_failed", AuditEvent.ip == ctx.ip,
                AuditEvent.occurred_at > now - timedelta(hours=1),
            )
        ).scalar()
        if fails >= s.password_failures_per_ip_per_hour:
            raise err(429, "too_many_attempts", "Too many sign-in attempts from this network. Try again later.", retry_after=3600)

    email = body.email.strip().lower()
    user = db.execute(
        select(User).where(User.email == email, User.login_method == LoginMethod.password_mfa)
        .with_for_update(of=User)
    ).scalar()

    if user and user.locked_until and user.locked_until > now:
        wait = int((user.locked_until - now).total_seconds() // 60) + 1
        raise err(423, "account_locked", f"Too many wrong passwords. Try again in {wait} minutes or reset your password.", retry_after=wait * 60)

    if not verify_password(body.password, user.password_hash if user else None):
        meta = {"portal": body.portal}
        if user:
            user.failed_login_count += 1
            if user.failed_login_count >= s.password_max_failures:
                user.locked_until = now + timedelta(minutes=s.password_lock_minutes)
                user.failed_login_count = 0
                meta["locked"] = True
        audit.record(db, "auth.password_failed", outcome=AuditOutcome.failed,
                     actor_user_id=user.id if user else None, actor_org_id=user.org_id if user else None,
                     meta=meta, ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
        raise err(401, "invalid_credentials", "Email or password is incorrect.")

    if user.status == UserStatus.invited:
        raise err(403, "setup_incomplete", "Finish setting up your account from the invite email first.")
    _account_usable(user)

    if not permissions.effective(db, user).has(perm_code):
        audit.record(db, "auth.login", outcome=AuditOutcome.denied, actor_user_id=user.id,
                     actor_org_id=user.org_id, reason=f"no {perm_code}", meta={"portal": body.portal},
                     ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
        raise err(403, "wrong_portal", f"This account can't sign in as {portal_name}.")

    factor = db.execute(
        select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.status == MfaStatus.active)
    ).scalar()
    if not factor and not _test_account(user.email):
        raise err(403, "mfa_not_set_up", "Your authenticator isn't set up. Ask a Super admin to reset it.")

    user.failed_login_count = 0
    raw = new_token()
    db.add(ActionToken(user_id=user.id, purpose=TokenPurpose.mfa_challenge, token_hash=sha256(raw),
                       expires_at=now + timedelta(minutes=s.mfa_challenge_minutes), meta={"portal": body.portal}))
    audit.record(db, "auth.password_ok", actor_user_id=user.id, actor_org_id=user.org_id,
                 meta={"portal": body.portal}, ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    return {"mfa_token": raw, "method": "totp", "expires_in": s.mfa_challenge_minutes * 60}


def _load_token(db: Session, raw: str, purpose: TokenPurpose, expired_msg: str) -> ActionToken:
    t = db.execute(
        select(ActionToken).where(ActionToken.token_hash == sha256(raw or ""), ActionToken.purpose == purpose)
        .with_for_update()
    ).scalar()
    if not t or t.used_at or t.expires_at <= utcnow():
        raise err(400, "link_expired", expired_msg)
    return t


def _check_totp_or_backup(db: Session, user: User, factor: MfaFactor, code: str) -> str | None:
    """Return 'totp' / 'backup' if the code is valid, else None. Blocks TOTP replay."""
    digits = code.replace(" ", "")
    if digits.isdigit():
        step = totp_match_step(decrypt(factor.secret_encrypted), digits)
        if step is not None and (factor.last_used_step is None or step > factor.last_used_step):
            factor.last_used_step = step
            return "totp"
        return None
    norm = normalise_backup_code(code)
    if not norm:
        return None
    for bc in db.execute(select(BackupCode).where(BackupCode.user_id == user.id, BackupCode.used_at.is_(None))).scalars():
        if consteq(bc.code_hash, keyed_hash(norm)):
            bc.used_at = utcnow()
            return "backup"
    return None


@router.post("/mfa/verify")
def mfa_verify(body: MfaVerifyIn, response: Response, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    s = get_settings()
    t = _load_token(db, body.mfa_token, TokenPurpose.mfa_challenge, "This sign-in has timed out. Enter your password again.")
    if t.attempts >= s.mfa_max_attempts:
        raise err(400, "mfa_locked", "Too many wrong codes. Enter your password again.")
    t.attempts += 1
    user = db.get(User, t.user_id)
    factor = db.execute(select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.status == MfaStatus.active)).scalar()
    kind = _check_totp_or_backup(db, user, factor, body.code) if factor else None
    if not kind and _test_account(user.email) and hmac.compare_digest(body.code.replace(" ", ""), s.test_login_code):
        kind = "test"
    if not kind:
        left = s.mfa_max_attempts - t.attempts
        audit.record(db, "auth.mfa_failed", outcome=AuditOutcome.failed, actor_user_id=user.id,
                     actor_org_id=user.org_id, meta={"attempts_left": left}, ip=ctx.ip, user_agent=ctx.user_agent)
        if left <= 0:
            t.used_at = utcnow()
        db.commit()
        if left <= 0:
            raise err(400, "mfa_locked", "Too many wrong codes. Enter your password again.")
        raise err(400, "mfa_invalid", f"That code isn't right. {left} {'try' if left == 1 else 'tries'} left.", attempts_left=left)

    t.used_at = utcnow()
    _account_usable(user)
    issued = sessions.start(db, user, ctx, method=f"password+{kind}")
    remaining = None
    if kind == "backup":
        remaining = db.execute(select(func.count()).select_from(BackupCode).where(
            BackupCode.user_id == user.id, BackupCode.used_at.is_(None))).scalar()
    db.commit()
    sessions.set_cookies(response, issued)
    out = session_body(db, user, issued, ctx)
    if remaining is not None:
        out["backup_codes_left"] = remaining
    return out


# ---------- invite → set password → set up authenticator ----------

class InviteAcceptIn(BaseModel):
    token: str = Field(max_length=100)
    password: str = Field(max_length=128)


class EnrollConfirmIn(BaseModel):
    enroll_token: str = Field(max_length=100)
    code: str = Field(max_length=10)


@router.get("/invite/{token}")
def invite_info(token: str, db: Session = Depends(get_db)):
    t = _load_token(db, token, TokenPurpose.invite, "This invite link has expired. Ask a Super admin to send a new one.")
    user = db.get(User, t.user_id)
    return {"full_name": user.full_name, "email": user.email, **{"org": user_summary(db, user)["org"]},
            "roles": user_summary(db, user)["roles"]}


@router.post("/invite/accept")
def invite_accept(body: InviteAcceptIn, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    s = get_settings()
    t = _load_token(db, body.token, TokenPurpose.invite, "This invite link has expired. Ask a Super admin to send a new one.")
    user = db.get(User, t.user_id)
    problems = password_problems(body.password, user.email)
    if problems:
        raise err(422, "weak_password", " ".join(problems), problems=problems)
    user.password_hash = hash_password(body.password)
    for f in db.execute(select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.status == MfaStatus.pending)).scalars():
        f.status = MfaStatus.disabled
    secret = new_totp_secret()
    factor = MfaFactor(user_id=user.id, secret_encrypted=encrypt(secret), status=MfaStatus.pending)
    db.add(factor)
    db.flush()
    raw = new_token()
    db.add(ActionToken(user_id=user.id, purpose=TokenPurpose.mfa_enroll, token_hash=sha256(raw),
                       expires_at=utcnow() + timedelta(minutes=15),
                       meta={"invite_id": str(t.id), "factor_id": str(factor.id)}))
    audit.record(db, "auth.invite_password_set", actor_user_id=user.id, actor_org_id=user.org_id,
                 ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    return {
        "enroll_token": raw,
        "otpauth_uri": totp_uri(secret, user.email),
        "secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)),
        "account": user.email,
        "issuer": s.totp_issuer,
    }


@router.post("/mfa/enroll/confirm")
def enroll_confirm(body: EnrollConfirmIn, response: Response, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    t = _load_token(db, body.enroll_token, TokenPurpose.mfa_enroll, "Set-up timed out. Open your invite link again.")
    t.attempts += 1
    if t.attempts > get_settings().mfa_max_attempts:
        t.used_at = utcnow()
        db.commit()
        raise err(400, "mfa_locked", "Too many wrong codes. Open your invite link again.")
    user = db.get(User, t.user_id)
    factor = db.get(MfaFactor, uuid.UUID(t.meta["factor_id"]))
    step = totp_match_step(decrypt(factor.secret_encrypted), body.code.replace(" ", ""))
    if step is None:
        db.commit()
        raise err(400, "mfa_invalid", "That code isn't right. Check the time on your phone and try the newest code.")
    now = utcnow()
    for f in db.execute(select(MfaFactor).where(MfaFactor.user_id == user.id, MfaFactor.status == MfaStatus.active)).scalars():
        f.status = MfaStatus.disabled
    factor.status, factor.confirmed_at, factor.last_used_step = MfaStatus.active, now, step
    t.used_at = now
    invite = db.get(ActionToken, uuid.UUID(t.meta["invite_id"]))
    if invite and not invite.used_at:
        invite.used_at = now
    for bc in db.execute(select(BackupCode).where(BackupCode.user_id == user.id, BackupCode.used_at.is_(None))).scalars():
        bc.used_at = now  # retire any older set
    codes = new_backup_codes()
    for c in codes:
        db.add(BackupCode(user_id=user.id, code_hash=keyed_hash(c)))
    old_status = user.status.value
    user.status = UserStatus.active
    audit.record(db, "auth.mfa_enrolled", actor_user_id=user.id, actor_org_id=user.org_id,
                 entity_type="user", entity_id=user.id, changes={"status": [old_status, "active"]},
                 ip=ctx.ip, user_agent=ctx.user_agent)
    _account_usable(user)
    issued = sessions.start(db, user, ctx, method="invite+totp")
    db.commit()
    sessions.set_cookies(response, issued)
    return {**session_body(db, user, issued, ctx), "backup_codes": codes}


# ---------- forgot / reset password ----------

class ForgotIn(BaseModel):
    email: str = Field(max_length=254)


class ResetIn(BaseModel):
    token: str = Field(max_length=100)
    password: str = Field(max_length=128)


@router.post("/password/forgot")
def password_forgot(body: ForgotIn, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    s = get_settings()
    email = body.email.strip().lower()
    user = db.execute(select(User).where(User.email == email, User.login_method == LoginMethod.password_mfa)).scalar()
    out = {"message": "If this email belongs to an account, a reset link is on its way. It works for 30 minutes."}
    if user and user.status == UserStatus.active:
        raw = new_token()
        db.add(ActionToken(user_id=user.id, purpose=TokenPurpose.password_reset, token_hash=sha256(raw),
                           expires_at=utcnow() + timedelta(minutes=s.reset_minutes)))
        audit.record(db, "auth.password_reset_requested", actor_user_id=user.id, actor_org_id=user.org_id,
                     ip=ctx.ip, user_agent=ctx.user_agent)
        db.commit()
        # Email sending arrives with the notification service (Sprint 2).
        if s.dev_tools:
            out["dev_reset_url"] = f"{s.web_base_url}/reset-password/{raw}"
    return out


@router.get("/password/reset/{token}")
def password_reset_info(token: str, db: Session = Depends(get_db)):
    t = _load_token(db, token, TokenPurpose.password_reset, "This reset link has expired. Ask for a new one.")
    user = db.get(User, t.user_id)
    name, _, domain = (user.email or "").partition("@")
    return {"email": f"{name[:2]}{'•' * max(len(name) - 2, 1)}@{domain}"}


@router.post("/password/reset")
def password_reset(body: ResetIn, db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    t = _load_token(db, body.token, TokenPurpose.password_reset, "This reset link has expired. Ask for a new one.")
    user = db.get(User, t.user_id)
    problems = password_problems(body.password, user.email)
    if problems:
        raise err(422, "weak_password", " ".join(problems), problems=problems)
    user.password_hash = hash_password(body.password)
    user.failed_login_count, user.locked_until = 0, None
    t.used_at = utcnow()
    ended = sessions.revoke_all(db, user.id, "password_reset")
    audit.record(db, "auth.password_reset", actor_user_id=user.id, actor_org_id=user.org_id,
                 meta={"sessions_ended": ended}, ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    return {"message": "Password changed. Sign in with your new password."}


# ======================================================================
# Session: refresh, logout, list
# ======================================================================

class RefreshIn(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=100)


@router.post("/refresh")
def refresh(request: Request, response: Response, body: RefreshIn | None = None,
            db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    raw = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise err(401, "not_signed_in", "Please sign in.")
    if not (body and body.refresh_token):  # cookie mode → CSRF double-submit required
        h, c = request.headers.get("x-csrf-token", ""), request.cookies.get(CSRF_COOKIE, "")
        if not h or not c or not consteq(h, c):
            raise err(403, "csrf", "Refresh the page and try again.")
    issued = sessions.rotate(db, raw, ctx)
    user = db.get(User, issued.session.user_id)
    db.commit()
    sessions.set_cookies(response, issued)
    return session_body(db, user, issued, ctx)


@router.post("/logout")
def logout(response: Response, p: Principal = Depends(current_principal),
           db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    sess = db.get(AuthSession, p.session.id)
    sessions.revoke_session(db, sess, "logout")
    audit.record(db, "auth.logout", actor_user_id=p.user.id, actor_org_id=p.user.org_id,
                 entity_type="auth_session", entity_id=sess.id, ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    sessions.clear_cookies(response)
    return {"message": "Signed out."}


@router.get("/sessions")
def my_sessions(p: Principal = Depends(current_principal), db: Session = Depends(get_db)):
    rows = db.execute(
        select(AuthSession).where(AuthSession.user_id == p.user.id, AuthSession.status == SessionStatus.active,
                                  AuthSession.absolute_expires_at > utcnow())
        .order_by(AuthSession.last_seen_at.desc())
    ).scalars().all()
    return [{
        "id": str(r.id), "channel": r.channel, "ip": str(r.ip) if r.ip else None,
        "user_agent": r.user_agent, "created_at": r.created_at.isoformat(),
        "last_seen_at": r.last_seen_at.isoformat(), "current": r.id == p.session.id,
    } for r in rows]


@router.post("/sessions/{session_id}/revoke")
def revoke_my_session(session_id: uuid.UUID, p: Principal = Depends(current_principal),
                      db: Session = Depends(get_db), ctx: ClientCtx = Depends(client_ctx)):
    sess = db.get(AuthSession, session_id)
    if not sess or sess.user_id != p.user.id:  # never reveal other users' sessions
        raise err(404, "not_found", "Session not found.")
    sessions.revoke_session(db, sess, "user_revoked")
    audit.record(db, "auth.session_revoked", actor_user_id=p.user.id, actor_org_id=p.user.org_id,
                 entity_type="auth_session", entity_id=sess.id, ip=ctx.ip, user_agent=ctx.user_agent)
    db.commit()
    return {"message": "Signed out of that device."}

"""Login-module tables (Sprint 1 foundation subset of the full Steel Exchange schema).

Rules applied here (SECURITY_AND_DATA_DESIGN):
- UUID primary keys; human codes kept separate.
- created/updated timestamps are set by the server (UTC).
- No hard deletes: status columns instead.
- audit_events is append-only (DB trigger blocks UPDATE/DELETE/TRUNCATE).
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _enum(e: type[enum.Enum], name: str) -> Enum:
    return Enum(e, name=name, values_callable=lambda x: [m.value for m in x])


class OrgType(str, enum.Enum):
    platform = "platform"
    stockist = "stockist"
    buyer = "buyer"
    nbfc = "nbfc"


class OrgStatus(str, enum.Enum):
    pending_verification = "pending_verification"
    active = "active"
    suspended = "suspended"
    rejected = "rejected"
    deactivated = "deactivated"


class UserStatus(str, enum.Enum):
    invited = "invited"
    active = "active"
    suspended = "suspended"
    deactivated = "deactivated"


class LoginMethod(str, enum.Enum):
    otp = "otp"                    # phone + OTP (stockist / buyer users)
    password_mfa = "password_mfa"  # email + password + authenticator code (admin, NBFC)


class LoginChannel(str, enum.Enum):
    web = "web"
    app = "app"
    both = "both"


class PermissionRisk(str, enum.Enum):
    normal = "normal"
    money = "money"
    privileged = "privileged"


class Scope(str, enum.Enum):
    own = "own"
    own_org = "own_org"
    counterpart = "counterpart"
    all = "all"


class OverrideEffect(str, enum.Enum):
    grant = "grant"
    revoke = "revoke"


class SessionStatus(str, enum.Enum):
    active = "active"
    revoked = "revoked"


class TokenPurpose(str, enum.Enum):
    invite = "invite"
    password_reset = "password_reset"
    mfa_challenge = "mfa_challenge"
    mfa_enroll = "mfa_enroll"


class MfaStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    disabled = "disabled"


class AuditOutcome(str, enum.Enum):
    success = "success"
    denied = "denied"
    failed = "failed"


class ActorType(str, enum.Enum):
    human = "human"
    service = "service"
    system_job = "system_job"
    anonymous = "anonymous"


def _uuid() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _updated() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Organisation(Base):
    __tablename__ = "organisations"

    id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(32), unique=True)
    legal_name: Mapped[str] = mapped_column(String(200))
    trade_name: Mapped[str | None] = mapped_column(String(200))
    org_type: Mapped[OrgType] = mapped_column(_enum(OrgType, "org_type"))
    status: Mapped[OrgStatus] = mapped_column(
        _enum(OrgStatus, "org_status"), default=OrgStatus.pending_verification
    )
    city: Mapped[str | None] = mapped_column(String(100))
    # --- company details (sign-up / admin onboarding) ---
    business_type: Mapped[str | None] = mapped_column(String(40))   # proprietorship, partnership, llp, pvt_ltd, ...
    gstin_enc: Mapped[str | None] = mapped_column(Text)             # Restricted: AES-GCM encrypted
    gstin_hash: Mapped[str | None] = mapped_column(String(64), index=True)  # keyed hash for duplicate checks
    gstin_last4: Mapped[str | None] = mapped_column(String(4))
    pan_enc: Mapped[str | None] = mapped_column(Text)
    pan_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    pan_last4: Mapped[str | None] = mapped_column(String(4))
    registered_address: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str | None] = mapped_column(String(60))
    pin: Mapped[str | None] = mapped_column(String(6))
    gst_data: Mapped[dict | None] = mapped_column(JSONB)            # fetched from the GST provider
    pan_data: Mapped[dict | None] = mapped_column(JSONB)            # fetched from the PAN provider
    source: Mapped[str] = mapped_column(String(12), default="self")  # self | admin | bulk
    main_category: Mapped[str | None] = mapped_column(String(80))
    min_order_qty: Mapped[float | None] = mapped_column(Numeric(12, 3))
    linked_nbfc_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organisations.id"))
    default_pay_terms: Mapped[str] = mapped_column(String(12), default="advance", server_default="advance")  # stockist: for Buy at shown price
    default_credit_days: Mapped[int | None] = mapped_column(Integer)
    rbi_reg_no: Mapped[str | None] = mapped_column(String(40))
    nbfc_category: Mapped[str | None] = mapped_column(String(60))
    status_reason: Mapped[str | None] = mapped_column(String(255))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _created()
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = _updated()
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _uuid()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organisations.id"), index=True)
    full_name: Mapped[str] = mapped_column(String(150))
    phone: Mapped[str | None] = mapped_column(String(16), unique=True)  # E.164, e.g. +919800000001
    email: Mapped[str | None] = mapped_column(String(254), unique=True)  # stored lower-case
    password_hash: Mapped[str | None] = mapped_column(Text)
    login_method: Mapped[LoginMethod] = mapped_column(_enum(LoginMethod, "login_method"))
    login_channel: Mapped[LoginChannel] = mapped_column(
        _enum(LoginChannel, "login_channel"), default=LoginChannel.web
    )
    status: Mapped[UserStatus] = mapped_column(_enum(UserStatus, "user_status"), default=UserStatus.invited)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    perm_version: Mapped[int] = mapped_column(Integer, default=1)
    # Appearance chosen in Settings: dark | light | system (follow the device). Personal, not a permission.
    theme: Mapped[str] = mapped_column(String(8), default="dark", server_default="dark")
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _created()
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    updated_at: Mapped[datetime] = _updated()
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

    org: Mapped[Organisation] = relationship(lazy="joined", innerjoin=True)


class Permission(Base):
    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    description: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(40))
    risk: Mapped[PermissionRisk] = mapped_column(_enum(PermissionRisk, "permission_risk"))


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = _uuid()
    code: Mapped[str] = mapped_column(String(48), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    org_type: Mapped[OrgType] = mapped_column(_enum(OrgType, "org_type"))
    is_system: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="active")
    login_channel: Mapped[str] = mapped_column(String(8), default="web")  # default for new users of this role
    description: Mapped[str | None] = mapped_column(String(255))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = _updated()


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)
    permission_code: Mapped[str] = mapped_column(ForeignKey("permissions.code"), primary_key=True)
    scope: Mapped[Scope] = mapped_column(_enum(Scope, "permission_scope"))
    level: Mapped[str] = mapped_column(String(16), default="yes")  # yes | view | approved_only | responds | full


class UserRole(Base):
    __tablename__ = "user_roles"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id"), primary_key=True)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    granted_at: Mapped[datetime] = _created()
    reason: Mapped[str | None] = mapped_column(String(255))

    role: Mapped[Role] = relationship(lazy="joined")


class UserPermissionOverride(Base):
    __tablename__ = "user_permission_overrides"

    id: Mapped[uuid.UUID] = _uuid()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    permission_code: Mapped[str] = mapped_column(ForeignKey("permissions.code"))
    effect: Mapped[OverrideEffect] = mapped_column(_enum(OverrideEffect, "override_effect"))
    scope: Mapped[Scope] = mapped_column(_enum(Scope, "permission_scope"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    granted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    granted_at: Mapped[datetime] = _created()
    reason: Mapped[str] = mapped_column(String(255))


class AuthSession(Base):
    """One row per sign-in. Access tokens carry this id; revoking it ends the session at once."""

    __tablename__ = "auth_sessions"

    id: Mapped[uuid.UUID] = _uuid()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[SessionStatus] = mapped_column(
        _enum(SessionStatus, "session_status"), default=SessionStatus.active
    )
    channel: Mapped[str] = mapped_column(String(8))  # web | app
    created_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime] = _created()
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(400))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(80))


class RefreshToken(Base):
    """Rotating refresh tokens. Re-use of a 'used' token revokes the whole session."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = _uuid()
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("auth_sessions.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _created()
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OtpChallenge(Base):
    __tablename__ = "otp_challenges"
    __table_args__ = (
        Index("ix_otp_phone_created", "phone", "created_at"),
        Index("ix_otp_ip_created", "ip", "created_at"),
    )

    id: Mapped[uuid.UUID] = _uuid()
    phone: Mapped[str] = mapped_column(String(16))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(INET)
    purpose: Mapped[str] = mapped_column(String(12), default="login")  # login | signup
    signup_token_hash: Mapped[str | None] = mapped_column(String(64))
    signup_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class ActionToken(Base):
    """Single-use tokens for invites, password resets and MFA steps (stored hashed)."""

    __tablename__ = "action_tokens"

    id: Mapped[uuid.UUID] = _uuid()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    purpose: Mapped[TokenPurpose] = mapped_column(_enum(TokenPurpose, "token_purpose"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    meta: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created()


class MfaFactor(Base):
    __tablename__ = "mfa_factors"

    id: Mapped[uuid.UUID] = _uuid()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="totp")
    secret_encrypted: Mapped[str] = mapped_column(Text)
    status: Mapped[MfaStatus] = mapped_column(_enum(MfaStatus, "mfa_status"), default=MfaStatus.pending)
    last_used_step: Mapped[int | None] = mapped_column(BigInteger)  # blocks TOTP code replay
    created_at: Mapped[datetime] = _created()
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BackupCode(Base):
    __tablename__ = "mfa_backup_codes"

    id: Mapped[uuid.UUID] = _uuid()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class AuditEvent(Base):
    """Append-only, hash-chained evidence log. There is no API to edit or delete it."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_actor_time", "actor_user_id", "occurred_at"),
        Index("ix_audit_action_time", "action", "occurred_at"),
        Index("ix_audit_ip_time", "ip", "occurred_at"),
        UniqueConstraint("seq", name="uq_audit_seq"),
    )

    id: Mapped[uuid.UUID] = _uuid()
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor_type: Mapped[ActorType] = mapped_column(_enum(ActorType, "actor_type"))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_org_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str | None] = mapped_column(String(48))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[AuditOutcome] = mapped_column(_enum(AuditOutcome, "audit_outcome"))
    reason: Mapped[str | None] = mapped_column(String(255))
    changes: Mapped[dict | None] = mapped_column(JSONB)
    meta: Mapped[dict | None] = mapped_column(JSONB)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(400))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))

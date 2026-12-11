"""Audit service — one event per action, written in the caller's DB transaction.

Hash chain: hash = SHA-256(prev_hash + canonical JSON of the event). A transaction-scoped
advisory lock serialises writers so the chain has no forks. The table itself refuses
UPDATE / DELETE / TRUNCATE (trigger in the baseline migration).
"""
import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import ActorType, AuditEvent, AuditOutcome
from app.security import utcnow

GENESIS = "0" * 64
_LOCK_KEY = 4_242_001  # arbitrary constant for pg_advisory_xact_lock

# Keys that must never be stored in audit changes/meta.
_SECRET_KEYS = {"password", "password_hash", "otp", "code", "token", "secret", "refresh_token"}


def _redact(d: dict | None) -> dict | None:
    if d is None:
        return None
    out = {}
    for k, v in d.items():
        if k.lower() in _SECRET_KEYS:
            out[k] = "[redacted]"
        elif isinstance(v, dict):
            out[k] = _redact(v)
        else:
            out[k] = v
    return out


def _canonical(e: AuditEvent) -> str:
    body = {
        "id": str(e.id),
        "occurred_at": e.occurred_at.astimezone(UTC).isoformat(),
        "actor_type": e.actor_type.value,
        "actor_user_id": str(e.actor_user_id) if e.actor_user_id else None,
        "actor_org_id": str(e.actor_org_id) if e.actor_org_id else None,
        "action": e.action,
        "entity_type": e.entity_type,
        "entity_id": e.entity_id,
        "outcome": e.outcome.value,
        "reason": e.reason,
        "changes": e.changes,
        "meta": e.meta,
        "ip": str(e.ip) if e.ip else None,
    }
    return json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(prev_hash: str, e: AuditEvent) -> str:
    return hashlib.sha256((prev_hash + _canonical(e)).encode()).hexdigest()


def record(
    db: Session,
    action: str,
    *,
    outcome: AuditOutcome = AuditOutcome.success,
    actor_user_id: uuid.UUID | None = None,
    actor_org_id: uuid.UUID | None = None,
    actor_type: ActorType | None = None,
    entity_type: str | None = None,
    entity_id: Any = None,
    reason: str | None = None,
    changes: dict | None = None,
    meta: dict | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
    occurred_at: datetime | None = None,
) -> AuditEvent:
    """Add an audit event to the current transaction. The caller commits."""
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
    prev = db.execute(select(AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1)).scalar()
    e = AuditEvent(
        id=uuid.uuid4(),
        occurred_at=occurred_at or utcnow(),
        actor_type=actor_type or (ActorType.human if actor_user_id else ActorType.anonymous),
        actor_user_id=actor_user_id,
        actor_org_id=actor_org_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        outcome=outcome,
        reason=reason,
        changes=_redact(changes),
        meta=_redact(meta),
        ip=ip,
        user_agent=(user_agent or "")[:400] or None,
        prev_hash=prev or GENESIS,
    )
    e.hash = compute_hash(e.prev_hash, e)
    db.add(e)
    db.flush()
    return e


def verify_chain(db: Session) -> tuple[bool, int | None]:
    """Walk the whole chain. Returns (ok, first_bad_seq)."""
    prev = GENESIS
    for e in db.execute(select(AuditEvent).order_by(AuditEvent.seq)).scalars():
        if e.prev_hash != prev or compute_hash(prev, e) != e.hash:
            return False, e.seq
        prev = e.hash
    return True, None

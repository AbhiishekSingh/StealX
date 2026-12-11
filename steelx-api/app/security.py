"""Low-level security helpers: hashing, tokens, OTP, TOTP, field encryption."""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config import get_settings

_ph = PasswordHasher()  # Argon2id with library defaults
# A real hash of a random value, so unknown-user logins take the same time as real ones.
_DUMMY_HASH = _ph.hash(secrets.token_urlsafe(16))


def utcnow() -> datetime:
    return datetime.now(UTC)


# ---------- passwords ----------

def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _ph.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_problems(password: str, email: str | None = None) -> list[str]:
    s = get_settings()
    problems = []
    if len(password) < s.password_min_length:
        problems.append(f"Use at least {s.password_min_length} characters.")
    if len(password) > 128:
        problems.append("Use 128 characters or fewer.")
    if password.lower() == password or password.upper() == password:
        problems.append("Mix upper-case and lower-case letters.")
    if not re.search(r"\d", password):
        problems.append("Include at least one number.")
    if email and email.split("@")[0].lower() in password.lower():
        problems.append("Don't use your email name in the password.")
    return problems


# ---------- opaque tokens ----------

def new_token() -> str:
    return secrets.token_urlsafe(32)


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def keyed_hash(value: str) -> str:
    """HMAC for short secrets (OTPs, backup codes) so a DB leak can't brute-force them offline."""
    key = get_settings().jwt_secret.encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def consteq(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)


# ---------- OTP ----------

def new_otp() -> str:
    n = get_settings().otp_length
    return "".join(secrets.choice("0123456789") for _ in range(n))


_PHONE_RE = re.compile(r"^[6-9]\d{9}$")


def normalise_phone(raw: str) -> str | None:
    """Accept Indian mobile numbers as 10 digits, 0XXXXXXXXXX, 91XXXXXXXXXX or +91XXXXXXXXXX."""
    digits = re.sub(r"[\s\-()]", "", raw or "")
    if digits.startswith("+91"):
        digits = digits[3:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    return "+91" + digits if _PHONE_RE.match(digits) else None


def mask_phone(phone: str) -> str:
    return phone[:3] + " " + "•" * 6 + phone[-4:]


# ---------- JWT access tokens ----------

def make_access_token(user_id: uuid.UUID, session_id: uuid.UUID, perm_version: int) -> str:
    s = get_settings()
    now = utcnow()
    payload = {
        "sub": str(user_id),
        "sid": str(session_id),
        "pv": perm_version,
        "typ": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=s.access_token_minutes)).timestamp()),
        "iss": "steelx-api",
    }
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict | None:
    try:
        data = jwt.decode(
            token, get_settings().jwt_secret, algorithms=["HS256"], issuer="steelx-api",
            options={"require": ["exp", "sub", "sid", "typ"]},
        )
    except jwt.PyJWTError:
        return None
    return data if data.get("typ") == "access" else None


# ---------- field encryption (AES-256-GCM) ----------

def _aes() -> AESGCM:
    key = base64.urlsafe_b64decode(get_settings().data_key)
    if len(key) != 32:
        raise RuntimeError("STEELX_DATA_KEY must decode to 32 bytes")
    return AESGCM(key)


def encrypt(plain: str) -> str:
    nonce = os.urandom(12)
    return base64.urlsafe_b64encode(nonce + _aes().encrypt(nonce, plain.encode(), b"steelx")).decode()


def decrypt(blob: str) -> str:
    raw = base64.urlsafe_b64decode(blob)
    return _aes().decrypt(raw[:12], raw[12:], b"steelx").decode()


# ---------- TOTP ----------

def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, account: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=account, issuer_name=get_settings().totp_issuer)


def totp_match_step(secret: str, code: str, at: float | None = None) -> int | None:
    """Return the matching 30-second time step (±1 step drift) or None."""
    if not re.fullmatch(r"\d{6}", code or ""):
        return None
    t = pyotp.TOTP(secret)
    now = at if at is not None else time.time()
    for drift in (0, -1, 1):
        step = int(now // 30) + drift
        if consteq(t.at(step * 30), code):
            return step
    return None


def new_backup_codes(n: int = 10) -> list[str]:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return ["".join(secrets.choice(alphabet) for _ in range(4)) + "-" +
            "".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(n)]


def normalise_backup_code(code: str) -> str:
    c = re.sub(r"[\s\-]", "", (code or "").upper())
    return c[:4] + "-" + c[4:] if len(c) == 8 else ""

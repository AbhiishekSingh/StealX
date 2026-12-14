"""Application settings, read from environment variables (see .env.example).

In production these come from AWS Secrets Manager / task environment, never from a file
committed to the repo.
"""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="STEELX_", extra="ignore")

    env: str = "development"  # development | test | staging | production
    database_url: str = "postgresql+psycopg://postgres@/steelx?host=/tmp/pg"

    # Secrets — MUST be overridden outside development.
    jwt_secret: str = "dev-only-change-me-dev-only-change-me-0123456789"
    # 32-byte key, urlsafe base64. Encrypts TOTP secrets at rest.
    data_key: str = "ZGV2LW9ubHktZGF0YS1rZXktMzItYnl0ZXMtbG9uZyE="

    # Cookies
    cookie_secure: bool = False  # True behind HTTPS (staging/production)
    cookie_domain: str | None = None
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # Tokens & sessions
    access_token_minutes: int = 15
    staff_idle_minutes: int = 30          # System admin + NBFC (password + MFA logins)
    staff_absolute_hours: int = 12
    company_web_days: int = 7             # Stockist / buyer users on web
    company_app_days: int = 30            # Stockist / buyer users on the mobile app

    # OTP
    otp_length: int = 6
    otp_ttl_seconds: int = 300
    otp_max_attempts: int = 5
    otp_resend_seconds: int = 30
    otp_per_phone_per_hour: int = 5
    otp_per_ip_per_hour: int = 20

    # Passwords / MFA
    password_min_length: int = 12
    password_max_failures: int = 5
    password_lock_minutes: int = 15
    password_failures_per_ip_per_hour: int = 30
    mfa_challenge_minutes: int = 5
    mfa_max_attempts: int = 5
    invite_hours: int = 72
    reset_minutes: int = 30
    totp_issuer: str = "Steel Exchange"

    # Development helpers — refused in production (see enforce_safe_settings)
    otp_dev_mode: bool = True   # returns the OTP in the API response instead of sending SMS
    dev_tools: bool = True      # enables /api/v1/dev/* helpers

    web_base_url: str = "http://localhost:5173"

    # Test logins for a shared TEST server (STEELX_ENV=staging only; refused in production).
    # The listed accounts sign in with one fixed code instead of an SMS OTP or authenticator code.
    test_login: bool = False
    test_login_code: str = ""
    test_login_accounts: str = ""  # comma-separated: +919800000001,officer@steelx.dev,...

    def test_accounts(self) -> set[str]:
        if not (self.test_login and self.env == "staging"):
            return set()
        return {a.strip().lower() for a in self.test_login_accounts.split(",") if a.strip()}


WEAK_CODES = {"123456", "654321", "123123", "112233", "121212", "000000", "111111", "999999"}


def enforce_safe_settings(s: Settings) -> None:
    """Refuse to start with development shortcuts in staging/production."""
    if s.env in ("staging", "production"):
        problems = []
        if s.otp_dev_mode:
            problems.append("STEELX_OTP_DEV_MODE must be false")
        if s.dev_tools:
            problems.append("STEELX_DEV_TOOLS must be false")
        if "dev-only" in s.jwt_secret or len(s.jwt_secret) < 32:
            problems.append("STEELX_JWT_SECRET must be a strong secret")
        if s.data_key == Settings.model_fields["data_key"].default:
            problems.append("STEELX_DATA_KEY must be set")
        if not s.cookie_secure:
            problems.append("STEELX_COOKIE_SECURE must be true")
        if s.test_login and s.env == "production":
            problems.append("STEELX_TEST_LOGIN must be false in production")
        if s.test_login and s.env == "staging":
            code = s.test_login_code
            if not (code.isdigit() and len(code) == s.otp_length) or code in WEAK_CODES or len(set(code)) < 3:
                problems.append(f"STEELX_TEST_LOGIN_CODE must be {s.otp_length} digits and not an easy pattern")
            if not s.test_accounts():
                problems.append("STEELX_TEST_LOGIN_ACCOUNTS must list the test accounts")
        if problems:
            raise RuntimeError("Unsafe settings for %s: %s" % (s.env, "; ".join(problems)))


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    enforce_safe_settings(s)
    return s

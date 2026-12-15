from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    pass


_engine = None
_SessionLocal: sessionmaker | None = None


def get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True, future=True)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, autoflush=False)
    return _engine


def SessionLocal() -> Session:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal()


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------- company context for row-level security (C06)
# A request by a company user stores its company and person in session.info; every transaction the session
# opens sets them as transaction-local PostgreSQL settings, which the RLS policies (migration 0007) and the
# stock-movement trigger read. Staff, jobs and sign-in leave them empty.

_CTX_SQL = text("SELECT set_config('steelx.org_id', :o, true), set_config('steelx.actor', :a, true)")


@event.listens_for(Session, "after_begin")
def _apply_context(session: Session, transaction, connection) -> None:
    org, actor = session.info.get("org_id"), session.info.get("actor")
    if org or actor:
        connection.execute(_CTX_SQL, {"o": org or "", "a": actor or ""})


def set_company_context(db: Session, org_id, actor_id) -> None:
    """Narrow this session to one company (and name the person for stock movements)."""
    db.info["org_id"], db.info["actor"] = (str(org_id) if org_id else None), (str(actor_id) if actor_id else None)
    if db.in_transaction():
        db.execute(_CTX_SQL, {"o": db.info["org_id"] or "", "a": db.info["actor"] or ""})


def mark_stock_move(db: Session, reason: str, ref: str | None = None) -> None:
    """Label the stock-quantity changes in this transaction (read by the stock_lines trigger)."""
    db.execute(text("SELECT set_config('steelx.move', :r, true), set_config('steelx.move_ref', :f, true)"), {"r": reason, "f": ref or ""})

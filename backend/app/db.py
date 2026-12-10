from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .settings import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
is_sqlite = settings.database_url.startswith("sqlite")
connect_args = {"check_same_thread": False} if is_sqlite else {}
engine_kwargs: dict[str, object] = {"future": True, "pool_pre_ping": True}
if is_sqlite and ":memory:" in settings.database_url:
    engine_kwargs["poolclass"] = StaticPool
engine: Engine = create_engine(settings.database_url, connect_args=connect_args, **engine_kwargs)


if is_sqlite:
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection: object, _connection_record: object) -> None:
        """Make SQLite enforce the same foreign-key rules as PostgreSQL."""

        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def verify_database_connection() -> None:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


def init_db() -> None:
    """Create tables only for explicitly enabled local/test environments."""

    if not get_settings().auto_create_schema:
        return
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)

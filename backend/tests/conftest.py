import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("AUTO_CREATE_SCHEMA", "true")
os.environ.setdefault("FIXTURE_MODE", "true")

import pytest

from app import models  # noqa: F401
from app.db import Base, engine
from app.services import seed_db


@pytest.fixture(autouse=True)
def isolate_database() -> None:
    """Reset the in-memory database for every test.

    This prevents an aggregate suite from masking order-dependent integration
    behavior, especially source-shelf state before a fresh research run.
    """

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    # Load the same parent rows used by the local fixture application before
    # tests insert snapshots, observations, or research records. PostgreSQL
    # enforces these foreign keys strictly; seeding here keeps the test
    # database deterministic and prevents order-dependent failures.
    from app.db import SessionLocal

    with SessionLocal() as db:
        seed_db(db)

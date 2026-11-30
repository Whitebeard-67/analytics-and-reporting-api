"""SQLAlchemy engine, declarative base and request-scoped session.

Why SQLAlchemy here but not in `ingestion/`? The two layers have different jobs.
Ingestion moves ~1.4M rows with hand-written parameterized `INSERT ... ON
DUPLICATE KEY UPDATE` statements, where a raw driver is direct and predictable.
The API instead issues analytically-shaped reads and returns typed objects, where
an ORM/expression layer pays for itself: the compiler handles identifier quoting,
and the same query objects can run against MySQL in production and SQLite in
tests.

The engine is created once per process at import time. `create_engine` does not
open a connection, so importing the app never touches the database; the first
request that needs a session does.
"""

from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import Settings


class Base(DeclarativeBase):
    """Declarative base shared by every model.

    `Base.metadata` is what tests use to build a throwaway SQLite schema. The
    production path never calls `create_all`, so this cannot touch `projecthree`.
    """


def build_engine(settings: Settings) -> Engine:
    """Build a MySQL engine from settings, with a connection string built safely.

    `URL.create` escapes the password, so characters like `@`, `:` or `/` in a
    real credential cannot corrupt the URL. Never build this by f-string.
    """
    url = URL.create(
        "mysql+pymysql",
        username=settings.db_user,
        password=settings.db_password,
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
        query={"charset": "utf8mb4"},
    )
    return create_engine(
        url,
        pool_pre_ping=True,  # cheap liveness check before reusing a pooled connection
        pool_recycle=settings.db_pool_recycle,
        pool_size=settings.db_pool_size,
        future=True,
    )


engine = build_engine(Settings.from_env())

# `expire_on_commit=False` keeps attribute values readable after a commit, which
# matters when a service returns an ORM object it has just written/read.
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed.

    Tests replace this function with `app.dependency_overrides`, which is why the
    API code never imports `SessionLocal` directly.
    """
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()

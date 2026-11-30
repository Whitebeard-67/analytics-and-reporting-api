"""Shared pytest fixtures.

Test strategy: **SQLite in memory, never MySQL.**

Why this is safe and useful:
* The endpoint and repository code is ordinary SQLAlchemy expressions plus
  ANSI SQL aggregates (`SUM`, `COUNT`), not MySQL-specific syntax. If a query
  needed `ON DUPLICATE KEY UPDATE` or `JSON_EXTRACT`, this approach would hide a
  portability bug and we would test against a real MySQL instance instead.
* Tests must never write to the real `projecthree` database. An in-memory
  database exists only inside the test process and disappears when it exits.
* Schema comes from `Base.metadata.create_all`, i.e. from the models themselves,
  so a model/DDL mismatch is caught here rather than in production. This is the
  only place `create_all` is ever called.

`StaticPool` + `check_same_thread=False` keep one single in-memory database alive
across connections, which TestClient's threads require.
"""

from typing import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session
from app.main import app


@pytest.fixture()
def session_factory() -> Iterator[sessionmaker]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()


@pytest.fixture()
def session(session_factory: sessionmaker) -> Iterator[Session]:
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def client(session_factory: sessionmaker) -> Iterator[TestClient]:
    """A TestClient whose `get_session` dependency points at the test database."""

    def override_get_session() -> Iterator[Session]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_session] = override_get_session
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()

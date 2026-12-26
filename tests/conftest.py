"""Fixtures: every API test runs against both stores, in-memory and a real PostgreSQL."""

import os
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from testcontainers.community.postgres import PostgresContainer

# The API refuses to start without auth settings (decision 010). The module-level `app` in
# app.main is built on import, so this must be set before that import. Tests of authentication
# build their own Access (tests/test_access.py).
os.environ.setdefault("METALFORGE_AUTH_DISABLED", "true")

from app.db import make_engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.repository import InMemoryServerRepository, PostgresServerRepository, ServerRepository
from tests.images import pull

POSTGRES_IMAGE = "public.ecr.aws/docker/library/postgres:18-alpine"


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    """One throwaway PostgreSQL for the whole test run, built by our real migrations."""
    pull(POSTGRES_IMAGE)
    with PostgresContainer(POSTGRES_IMAGE, driver="psycopg") as pg:
        url = pg.get_connection_url()
        # Migrations read the same variable as the app (see migrations/env.py).
        previous = os.environ.get("METALFORGE_DATABASE_URL")
        os.environ["METALFORGE_DATABASE_URL"] = url
        try:
            command.upgrade(Config("alembic.ini"), "head")
            yield url
        finally:
            if previous is None:
                os.environ.pop("METALFORGE_DATABASE_URL", None)
            else:
                os.environ["METALFORGE_DATABASE_URL"] = previous


@pytest.fixture(scope="session")
def engine(postgres_url: str) -> Iterator[Engine]:
    eng = make_engine(postgres_url, pool_size=2)
    yield eng
    eng.dispose()


@pytest.fixture
def pg_repo(engine: Engine) -> PostgresServerRepository:
    # Empty table before each test, so tests never see each other's data.
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE servers"))
    return PostgresServerRepository(engine)


@pytest.fixture(params=["memory", "postgres"])
def repo(request: pytest.FixtureRequest) -> ServerRepository:
    if request.param == "memory":
        return InMemoryServerRepository()
    return request.getfixturevalue("pg_repo")


@pytest.fixture
def client(repo: ServerRepository) -> TestClient:
    return TestClient(create_app(repo))

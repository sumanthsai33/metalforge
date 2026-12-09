"""Behaviour that only a shared database can show."""

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text
from sqlalchemy.exc import IntegrityError

from app.db import make_engine
from app.main import create_app
from app.repository import PostgresServerRepository


def test_two_replicas_share_state(pg_repo: PostgresServerRepository, engine: Engine) -> None:
    # The Phase 3 ALB demo bug: with in-memory storage each replica answered 201 to the same
    # create. Two app instances on one database must behave like one inventory.
    replica_a = TestClient(create_app(pg_repo))
    replica_b = TestClient(create_app(PostgresServerRepository(engine)))

    assert replica_a.post("/servers", json={"name": "node-01", "cores": 4}).status_code == 201
    assert replica_b.post("/servers", json={"name": "node-01"}).status_code == 409
    assert replica_b.get("/servers/node-01").json()["cores"] == 4


def test_ready_is_503_when_database_is_down() -> None:
    # Port 1 on localhost refuses connections immediately: a stand-in for an unreachable RDS.
    dead = make_engine("postgresql+psycopg://nobody@127.0.0.1:1/none?connect_timeout=2")
    client = TestClient(create_app(PostgresServerRepository(dead)))

    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200  # liveness must not depend on the database


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("get", "/servers", None),
        ("get", "/servers/node-01", None),
        ("post", "/servers", {"name": "node-01"}),
        ("patch", "/servers/node-01", {"cores": 2}),
        ("delete", "/servers/node-01", None),
    ],
)
def test_api_answers_503_with_retry_after_when_database_is_down(
    method: str, path: str, body: dict[str, object] | None
) -> None:
    # The Phase 3 reboot test showed 500s until Kubernetes noticed. A database that cannot be
    # reached is temporary: clients must get 503 and Retry-After, on every route that uses it.
    dead = make_engine("postgresql+psycopg://nobody@127.0.0.1:1/none?connect_timeout=2")
    client = TestClient(create_app(PostgresServerRepository(dead)), raise_server_exceptions=False)

    response = getattr(client, method)(path, **({"json": body} if body else {}))

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert "retry" in response.json()["detail"]


def test_a_real_database_bug_is_still_500(postgres_url: str, engine: Engine) -> None:
    # A missing table is a bug (a migration was not run), not an outage: it must stay loud.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("DROP DATABASE IF EXISTS not_migrated WITH (FORCE)"))
        conn.execute(text("CREATE DATABASE not_migrated"))
    url = make_url(postgres_url).set(database="not_migrated").render_as_string(hide_password=False)
    empty = make_engine(url, pool_size=1)
    try:
        client = TestClient(
            create_app(PostgresServerRepository(empty)), raise_server_exceptions=False
        )
        response = client.get("/servers")
        assert response.status_code == 500
        assert "retry-after" not in response.headers
    finally:
        empty.dispose()


def test_ready_is_503_before_migrations_have_run(postgres_url: str, engine: Engine) -> None:
    # A database that answers but has no `servers` table yet: the API must not report ready.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("DROP DATABASE IF EXISTS not_migrated WITH (FORCE)"))
        conn.execute(text("CREATE DATABASE not_migrated"))
    url = make_url(postgres_url).set(database="not_migrated").render_as_string(hide_password=False)
    empty = make_engine(url, pool_size=1)
    try:
        client = TestClient(create_app(PostgresServerRepository(empty)))
        assert client.get("/ready").status_code == 503
    finally:
        empty.dispose()


@pytest.mark.parametrize(
    "column, value",
    [("status", "exploded"), ("power", "maybe"), ("cores", -1)],
)
def test_database_rejects_invalid_rows(
    pg_repo: PostgresServerRepository, engine: Engine, column: str, value: object
) -> None:
    # Bypasses the API on purpose: the CHECK constraints must hold even for a buggy writer.
    row = {
        "name": "node-01",
        "role": "x",
        "power": "on",
        "status": "new",
        "cores": 0,
        "memory_gib": 0,
        "storage_gb": 0,
    }
    row[column] = value
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO servers (name, role, power, status, cores, memory_gib, storage_gb)"
                " VALUES (:name, :role, :power, :status, :cores, :memory_gib, :storage_gb)"
            ),
            row,
        )


def test_migrations_match_the_code(postgres_url: str) -> None:
    # Fails if app/db.py changes without a matching migration file.
    command.check(Config("alembic.ini"))

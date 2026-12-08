"""The database roles: bootstrap, migrate as the migrator, run the API as the app user."""

from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text

from app.db import make_engine
from app.db_bootstrap import APP, MIGRATOR, OWNER, SCHEMA, bootstrap
from app.main import create_app
from app.repository import PostgresServerRepository

DB = "bootstrap_test"
# Test-only passwords: on RDS these roles log in with IAM tokens and have no password.
MIGRATOR_PW = "migrator-test-only"
APP_PW = "app-test-only"


@pytest.fixture(scope="module")
def admin_url(postgres_url: str, engine: Engine) -> Iterator[str]:
    """A separate database in the test PostgreSQL, so the other tests keep using `public`."""
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {DB}"))
    yield make_url(postgres_url).set(database=DB).render_as_string(hide_password=False)


def _psycopg_kwargs(url: str) -> dict[str, object]:
    u = make_url(url)
    return {"host": u.host, "port": u.port, "user": u.username, "password": u.password}


@pytest.fixture(scope="module")
def bootstrapped(admin_url: str) -> str:
    kwargs = _psycopg_kwargs(admin_url)
    # Twice: a second run must succeed and change nothing (the Job may be re-run).
    for _ in range(2):
        with psycopg.connect(dbname=DB, **kwargs) as conn:
            bootstrap(conn, DB, str(kwargs["user"]))
    with psycopg.connect(dbname=DB, **kwargs) as conn:
        conn.execute(f"ALTER ROLE {MIGRATOR} PASSWORD '{MIGRATOR_PW}'")
        conn.execute(f"ALTER ROLE {APP} PASSWORD '{APP_PW}'")
    return admin_url


def _url_as(admin_url: str, user: str, password: str | None = None) -> str:
    return (
        make_url(admin_url)
        .set(username=user, password=password)
        .render_as_string(hide_password=False)
    )


@pytest.fixture(scope="module")
def migrated(bootstrapped: str) -> str:
    # Migrations run as the migrator, exactly like the Job in the cluster.
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("METALFORGE_DATABASE_URL", _url_as(bootstrapped, MIGRATOR, MIGRATOR_PW))
        command.upgrade(Config("alembic.ini"), "head")
    return bootstrapped


@pytest.fixture
def app_engine(migrated: str) -> Iterator[Engine]:
    # No password in the URL: the token provider supplies it, as RDS IAM auth does in the cluster.
    eng = make_engine(_url_as(migrated, APP), pool_size=1, token_provider=lambda h, p, u: APP_PW)
    yield eng
    eng.dispose()


def test_tables_belong_to_the_owner_role(migrated: str) -> None:
    with psycopg.connect(dbname=DB, **_psycopg_kwargs(migrated)) as conn:
        owner = conn.execute(
            "SELECT tableowner FROM pg_tables WHERE schemaname = %s AND tablename = 'servers'",
            (SCHEMA,),
        ).fetchone()
    assert owner == (OWNER,)


def test_app_user_reads_and_writes_through_the_api(app_engine: Engine) -> None:
    client = TestClient(create_app(PostgresServerRepository(app_engine)))
    assert client.post("/servers", json={"name": "node-01", "cores": 2}).status_code == 201
    assert client.get("/servers/node-01").json()["cores"] == 2
    assert client.delete("/servers/node-01").status_code == 204
    assert client.get("/ready").status_code == 200


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE intruder (id int)",
        "DROP TABLE servers",
        "ALTER TABLE servers ADD COLUMN extra text",
        "CREATE ROLE intruder",
    ],
)
def test_app_user_cannot_change_the_schema(app_engine: Engine, statement: str) -> None:
    with pytest.raises(Exception, match="permission denied|must be owner"):  # noqa: B017
        with app_engine.begin() as conn:
            conn.execute(text(statement))


def test_public_cannot_connect(bootstrapped: str) -> None:
    # A role that exists but was never granted CONNECT on this database.
    with psycopg.connect(dbname=DB, **_psycopg_kwargs(bootstrapped)) as conn:
        conn.execute("DROP ROLE IF EXISTS stranger")
        conn.execute("CREATE ROLE stranger LOGIN PASSWORD 'stranger-test-only'")
    with pytest.raises(psycopg.OperationalError, match="permission denied"):
        psycopg.connect(
            dbname=DB,
            **{
                **_psycopg_kwargs(bootstrapped),
                "user": "stranger",
                "password": "stranger-test-only",
            },
        )

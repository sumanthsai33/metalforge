"""Database schema and engine. Alembic migrations are generated from this metadata."""

from collections.abc import Callable
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Engine,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    func,
)

from app.models import Power, Status

# Returns a password for (host, port, user). For RDS IAM auth: a signed token valid 15 minutes.
TokenProvider = Callable[[str, int, str], str]

# Fixed constraint names, so migrations always refer to the same name on every database.
metadata = MetaData(
    naming_convention={
        "pk": "pk_%(table_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
    }
)


def _one_of(column: str, values: type[Power] | type[Status]) -> str:
    allowed = ", ".join(f"'{v.value}'" for v in values)
    return f"{column} IN ({allowed})"


servers = Table(
    "servers",
    metadata,
    # The primary key is what makes a duplicate name impossible, even across replicas.
    Column("name", String(63), primary_key=True),
    Column("role", String(63), nullable=False),
    Column("power", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("cores", Integer, nullable=False),
    Column("memory_gib", Integer, nullable=False),
    Column("storage_gb", Integer, nullable=False),
    # One record per instance. Nullable, so records that are not instances stay valid, and so
    # this column could be added while the previous version of the API was still running.
    Column("instance_id", String(19), nullable=True, unique=True),
    # Not part of the API; kept for operations ("when did this change?").
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The API validates these too; the database is the last line of defence.
    # CHECK constraints instead of Postgres ENUM types: adding a value later is a simple migration.
    CheckConstraint(_one_of("power", Power), name="power"),
    CheckConstraint(_one_of("status", Status), name="status"),
    CheckConstraint("cores >= 0 AND memory_gib >= 0 AND storage_gb >= 0", name="non_negative"),
)


def make_engine(
    url: str, pool_size: int = 5, token_provider: TokenProvider | None = None
) -> Engine:
    engine = create_engine(
        url,
        pool_size=pool_size,
        max_overflow=0,  # never exceed pool_size, so the connection budget is predictable
        pool_pre_ping=True,  # test a pooled connection before use; survives an RDS restart
        pool_recycle=600,  # reopen connections after 10 min (IAM tokens and failovers)
    )
    if token_provider is not None:
        host, port, user = engine.url.host, engine.url.port or 5432, engine.url.username
        if host is None or user is None:
            raise ValueError("IAM auth needs a host and a user in the database URL")

        # Runs before every new physical connection, so each one gets a fresh token.
        # Connections already open are not affected when a token expires.
        @event.listens_for(engine, "do_connect")
        def _set_token(dialect: Any, conn_rec: Any, cargs: Any, cparams: dict[str, Any]) -> None:
            cparams["password"] = token_provider(host, port, user)

    return engine


def rds_iam_token_provider(region: str | None) -> TokenProvider:
    """Signs tokens locally with the pod's AWS credentials; no network call per token."""
    if not region:
        raise ValueError("METALFORGE_AWS_REGION must be set when METALFORGE_DB_IAM_AUTH is true")
    import boto3  # imported here so local runs without AWS never load it

    client = boto3.client("rds", region_name=region)

    def provide(host: str, port: int, user: str) -> str:
        return client.generate_db_auth_token(DBHostname=host, Port=port, DBUsername=user)

    return provide

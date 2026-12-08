"""Database schema and engine. Alembic migrations are generated from this metadata."""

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
    func,
)

from app.models import Power, Status

# Fixed constraint names, so migrations always refer to the same name on every database.
metadata = MetaData(
    naming_convention={
        "pk": "pk_%(table_name)s",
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
    # Not part of the API; kept for operations ("when did this change?").
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The API validates these too; the database is the last line of defence.
    # CHECK constraints instead of Postgres ENUM types: adding a value later is a simple migration.
    CheckConstraint(_one_of("power", Power), name="power"),
    CheckConstraint(_one_of("status", Status), name="status"),
    CheckConstraint("cores >= 0 AND memory_gib >= 0 AND storage_gb >= 0", name="non_negative"),
)


def make_engine(url: str, pool_size: int = 5) -> Engine:
    return create_engine(
        url,
        pool_size=pool_size,
        max_overflow=0,  # never exceed pool_size, so the connection budget is predictable
        pool_pre_ping=True,  # test a pooled connection before use; survives an RDS restart
        pool_recycle=600,  # reopen connections after 10 min (IAM tokens and failovers)
    )

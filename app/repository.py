"""Storage for servers. Routes depend on the interface, not on how data is kept."""

from threading import Lock
from typing import Any, Protocol

from psycopg import errors as pg_errors
from sqlalchemy import Engine, RowMapping, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.db import servers
from app.models import Server, ServerUpdate


class ServerExists(Exception):
    pass


class ServerNotFound(Exception):
    pass


class ServerRepository(Protocol):
    def add(self, server: Server) -> Server: ...
    def list(self) -> list[Server]: ...
    def get(self, name: str) -> Server: ...
    def update(self, name: str, changes: ServerUpdate) -> Server: ...
    def delete(self, name: str) -> None: ...
    def ping(self) -> None: ...


class InMemoryServerRepository:
    """Dict-backed store. Data is lost on restart and is not shared between processes."""

    def __init__(self) -> None:
        self._servers: dict[str, Server] = {}
        # FastAPI runs sync routes in a thread pool, so check-then-write needs a lock.
        self._lock = Lock()

    def add(self, server: Server) -> Server:
        with self._lock:
            if server.name in self._servers:
                raise ServerExists(server.name)
            self._servers[server.name] = server.model_copy()
        return server

    def list(self) -> list[Server]:
        with self._lock:
            return [self._servers[name].model_copy() for name in sorted(self._servers)]

    def get(self, name: str) -> Server:
        with self._lock:
            return self._find(name).model_copy()

    def update(self, name: str, changes: ServerUpdate) -> Server:
        with self._lock:
            updated = self._find(name).model_copy(update=changes.model_dump(exclude_unset=True))
            self._servers[name] = updated
            return updated.model_copy()

    def delete(self, name: str) -> None:
        with self._lock:
            self._find(name)
            del self._servers[name]

    def ping(self) -> None:
        """Always ready: memory cannot be unreachable."""

    def _find(self, name: str) -> Server:
        try:
            return self._servers[name]
        except KeyError:
            raise ServerNotFound(name) from None


# Columns the API exposes; created_at and updated_at stay inside the database.
_API_COLUMNS = [servers.c[f] for f in Server.model_fields]


class PostgresServerRepository:
    """PostgreSQL store, shared by every replica. Each method is one short transaction."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def add(self, server: Server) -> Server:
        try:
            # engine.begin() commits on success and rolls back on any exception.
            with self._engine.begin() as conn:
                conn.execute(insert(servers).values(**server.model_dump()))
        except IntegrityError as exc:
            # Insert and let the primary key reject a duplicate. A check-then-insert
            # would let two replicas both pass the check at the same moment.
            if isinstance(exc.orig, pg_errors.UniqueViolation):
                raise ServerExists(server.name) from None
            raise
        return server

    def list(self) -> list[Server]:
        with self._engine.connect() as conn:
            rows = conn.execute(select(*_API_COLUMNS).order_by(servers.c.name)).mappings()
            return [_to_server(row) for row in rows]

    def get(self, name: str) -> Server:
        with self._engine.connect() as conn:
            row = (
                conn.execute(select(*_API_COLUMNS).where(servers.c.name == name))
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise ServerNotFound(name)
        return _to_server(row)

    def update(self, name: str, changes: ServerUpdate) -> Server:
        values: dict[str, Any] = changes.model_dump(exclude_unset=True)
        if not values:
            return self.get(name)  # an empty PATCH changes nothing, but 404 still applies
        with self._engine.begin() as conn:
            # UPDATE ... RETURNING: change and read back in one round trip, no race.
            row = (
                conn.execute(
                    update(servers)
                    .where(servers.c.name == name)
                    .values(**values, updated_at=func.now())
                    .returning(*_API_COLUMNS)
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise ServerNotFound(name)
        return _to_server(row)

    def delete(self, name: str) -> None:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                delete(servers).where(servers.c.name == name).returning(servers.c.name)
            ).first()
        if deleted is None:
            raise ServerNotFound(name)

    def ping(self) -> None:
        """Raises unless this process can use the table; used by the /ready endpoint.

        Reading zero rows from `servers` proves three things at once: the database answers,
        the login works, and the migration has run. Pods started before the migration Job
        stay unready instead of serving errors.
        """
        with self._engine.connect() as conn:
            conn.execute(select(servers.c.name).limit(0))


def _to_server(row: RowMapping) -> Server:
    return Server.model_validate(dict(row))

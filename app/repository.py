"""Storage for servers. Routes depend on the interface, not on how data is kept."""

from threading import Lock
from typing import Protocol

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

    def _find(self, name: str) -> Server:
        try:
            return self._servers[name]
        except KeyError:
            raise ServerNotFound(name) from None

"""MetalForge inventory API."""

import logging
import time
from collections.abc import Awaitable, Callable

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.access import Access, access_from_settings
from app.db import make_engine, rds_iam_token_provider
from app.logs import configure_logging
from app.models import Server, ServerUpdate
from app.repository import (
    InMemoryServerRepository,
    NotOwner,
    PostgresServerRepository,
    ServerExists,
    ServerNotFound,
    ServerRepository,
)
from app.settings import Settings

logger = logging.getLogger("metalforge.api")


def repository_from_settings(settings: Settings) -> ServerRepository:
    """PostgreSQL when a database URL is configured, otherwise in-memory."""
    if settings.database_url:
        tokens = rds_iam_token_provider(settings.aws_region) if settings.db_iam_auth else None
        engine = make_engine(settings.database_url, settings.db_pool_size, tokens)
        return PostgresServerRepository(engine)
    logger.warning("METALFORGE_DATABASE_URL not set: using in-memory storage")
    return InMemoryServerRepository()


def create_app(repo: ServerRepository | None = None, access: Access | None = None) -> FastAPI:
    settings = Settings()
    repo = repo if repo is not None else repository_from_settings(settings)
    access = access if access is not None else access_from_settings(settings)
    read = Depends(access.require("read"))
    # Routes a server may use on its own record (decision 011).
    read_own = Depends(access.require("read", own=True))
    write_own = Depends(access.require("write", own=True))
    app = FastAPI(title="MetalForge Inventory API")

    # A registry per app, so each test starts with clean counters.
    registry = CollectorRegistry()
    requests = Counter(
        "http_requests", "HTTP requests", ["method", "route", "status"], registry=registry
    )
    latency = Histogram(
        "http_request_duration_seconds", "Request latency", ["method", "route"], registry=registry
    )

    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        start = time.perf_counter()
        code = 500  # stays 500 if the handler raises
        try:
            response = await call_next(request)
            code = response.status_code
            return response
        finally:
            elapsed = time.perf_counter() - start
            # Label by route template, not raw path, to keep metric cardinality bounded.
            route = getattr(request.scope.get("route"), "path", "unmatched")
            requests.labels(request.method, route, str(code)).inc()
            latency.labels(request.method, route).observe(elapsed)
            logger.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": code,
                    "duration_ms": round(elapsed * 1000, 2),
                    # Set by the access check; absent for open routes and rejected requests.
                    "caller": getattr(request.state, "caller", "-"),
                },
            )

    @app.exception_handler(ServerExists)
    def on_exists(request: Request, exc: ServerExists) -> JSONResponse:
        return JSONResponse({"detail": f"server '{exc}' already exists"}, status_code=409)

    @app.exception_handler(ServerNotFound)
    def on_not_found(request: Request, exc: ServerNotFound) -> JSONResponse:
        return JSONResponse({"detail": f"server '{exc}' not found"}, status_code=404)

    @app.exception_handler(NotOwner)
    def on_not_owner(request: Request, exc: NotOwner) -> JSONResponse:
        logger.warning("access denied", extra={"reason": f"record '{exc}' belongs to another"})
        return JSONResponse({"detail": "not allowed to do this"}, status_code=403)

    # The database cannot serve this request right now (unreachable, restarting, failing over, or
    # every pooled connection busy). That is temporary, so tell clients to retry rather than
    # answering 500, which means "the API has a bug". Other database errors, such as a missing
    # table (ProgrammingError), are bugs and stay 500.
    @app.exception_handler(OperationalError)
    @app.exception_handler(PoolTimeoutError)
    def on_database_unavailable(request: Request, exc: Exception) -> JSONResponse:
        logger.error("database unavailable", exc_info=exc)
        return JSONResponse(
            {"detail": "database unavailable, retry shortly"},
            status_code=503,
            headers={"Retry-After": "5"},
        )

    @app.post("/servers", status_code=status.HTTP_201_CREATED, dependencies=[write_own])
    def create_server(server: Server, request: Request) -> Server:
        owner = request.state.owner
        if owner is not None:
            # A server registers only itself: the ID comes from the signed identity, whatever
            # the body says.
            if server.instance_id not in (None, owner):
                raise HTTPException(status_code=403, detail="not allowed to do this")
            server = server.model_copy(update={"instance_id": owner})
        return repo.add(server)

    @app.get("/servers", dependencies=[read])
    def list_servers() -> list[Server]:
        return repo.list()

    @app.get("/servers/{name}", dependencies=[read_own])
    def get_server(name: str, request: Request) -> Server:
        return repo.get(name, request.state.owner)

    @app.patch("/servers/{name}", dependencies=[write_own])
    def update_server(name: str, changes: ServerUpdate, request: Request) -> Server:
        return repo.update(name, changes, request.state.owner)

    @app.delete("/servers/{name}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[write_own])
    def delete_server(name: str, request: Request) -> None:
        repo.delete(name, request.state.owner)

    # Liveness: is the process alive? Never checks dependencies, so a database
    # outage does not make Kubernetes restart every pod in a loop.
    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # Readiness: can this pod serve requests? If not, Kubernetes and the ALB
    # stop sending traffic to it until it recovers, without restarting it.
    @app.get("/ready")
    def ready() -> JSONResponse:
        try:
            repo.ping()
        except Exception:
            logger.exception("readiness check failed")
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    return app


configure_logging()
app = create_app()

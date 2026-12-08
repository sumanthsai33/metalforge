# 001: In-memory storage behind a repository interface

**Status:** accepted (2026-12-05)

**Context:** Phase 1 needs a working API. PostgreSQL on RDS arrives in Phase 3 and is billed hourly.

**Options**
1. Dict used directly in the routes: least code, but the database swap rewrites every route.
2. Repository interface with an in-memory implementation: a little more code, swap stays contained.
3. PostgreSQL now: durable, but needs a local database, schema and migrations before the API is settled.

**Decision:** Option 2. Routes depend on `ServerRepository`; `create_app(repo)` receives the implementation.

**Tradeoff accepted:** data is lost on restart and not shared between processes, so run one instance only.
The interface is only proven once a second implementation exists.

**Outcome (2026-12-08):** proven. `PostgresServerRepository` was added without changing a route;
the only change outside storage was the new `/ready` endpoint. The same 21 API tests pass on both
implementations. See [decision 008](008-database-access-and-migrations.md).

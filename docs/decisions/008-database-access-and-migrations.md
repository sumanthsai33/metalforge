# 008: Database access, migrations and readiness

**Status:** accepted (2026-12-08)

**Context:** The Phase 3 ALB demo showed two replicas answering `201` to the same create, because
each kept its own in-memory store. The API must use the RDS PostgreSQL instance, in the way
production teams run FastAPI on Kubernetes, and stay explainable line by line.

**Options considered**
- Driver: plain psycopg 3 with hand-written SQL, SQLAlchemy ORM, or SQLAlchemy Core.
- Schema changes: `CREATE TABLE IF NOT EXISTS` at startup, or versioned migrations (Alembic).
- When migrations run: at app startup, in an init container, or once in a separate Job.
- Sync or async database access.

**Decision**
- SQLAlchemy 2.1 **Core** with psycopg 3: typed, injection-safe SQL without a second set of model
  classes (the Pydantic models stay the only schema the API exposes).
- **Alembic** migrations in `migrations/`, generated from `app/db.py` and reviewed by hand.
  `alembic check` runs as a test, so the code and the migrations can never drift apart.
- Migrations run **once, as a separate Job** using the same image (`alembic upgrade head`), never at
  app startup or in an init container: several pods starting together would race on the same
  `ALTER TABLE`. With Argo CD (Phase 5) the Job becomes a PreSync hook.
- Future schema changes follow **expand-contract**: every migration must work with the code running
  before and after it, so a rollout never needs downtime.
- Duplicates are rejected by the primary key, not by a check-then-insert, so two replicas cannot
  both create the same server. CHECK constraints back up the API's validation.
- `/health` is liveness and never touches the database; `/ready` is readiness and returns 503 when
  the database is unreachable, so traffic stops without pods being restarted in a loop.
- Until a probe notices, a request that hits a dead database gets `503` with `Retry-After: 5`, not
  `500`: connection-class errors (`OperationalError`, pool timeout) mean "retry", while a missing
  table or bad query stays `500` because it is a bug. Found in the Phase 3 reboot test.
- Sync access with a fixed pool (5 per process, no overflow, pre-ping, 10-minute recycle).
- Configuration from `METALFORGE_*` environment variables; unset database URL means in-memory.
- Tests use a real PostgreSQL 18 from testcontainers, built by the real migrations; every API test
  runs against both stores.

**Tradeoff accepted**
- Image grows from 226 MB to 289 MB (psycopg's bundled libpq, SQLAlchemy, Alembic).
- Sync access holds a thread per in-flight query; async is the next step if concurrency demands it.
- Tests need Docker (available locally and on GitHub runners).
- At the time of this decision the app logged in with the RDS master password. Superseded by
  [decision 009](009-database-identities-and-iam-login.md): least-privilege roles and IAM tokens,
  so the app never holds a password.

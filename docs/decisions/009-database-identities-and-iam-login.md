# 009: Database identities and IAM login

**Status:** accepted (2026-12-08)

**Context:** Decision 008 put the API on PostgreSQL, but every component would still log in as the
RDS master user with a stored password. A leaked pod could then drop tables or read other
databases, and the password would have to be copied into Kubernetes and rotated by hand.

**Options considered**
- Login: master password in a Kubernetes Secret; per-app passwords synced from Secrets Manager
  (External Secrets Operator); or RDS IAM authentication with short-lived tokens.
- Roles: one shared user, or a separate role per job with least privilege.
- TLS: `sslmode=require` (encrypted, server not verified) or `verify-full` with the RDS CA bundle.

**Decision**
- **Three identities, one job each.** `inventory_owner` (NOLOGIN) owns the `inventory` schema and
  its tables. `inventory_migrator` logs in and switches to the owner role (`ALTER ROLE … SET role`),
  so tables created by migrations are owned by `inventory_owner`, not by a login. `inventory_app`
  gets only SELECT/INSERT/UPDATE/DELETE through default privileges: it cannot create, alter or drop
  anything. `REVOKE ALL ON DATABASE FROM PUBLIC` keeps every other role out.
- **The roles are created by code**: `app/db_bootstrap.py` runs once per database as a Job.
  It is idempotent and uses quoted identifiers. It is the only component that reads the master
  secret, and only through its own Pod Identity role.
- **No passwords for the API or migrations.** Each pod's IAM role (EKS Pod Identity) may call
  `rds-db:connect` only for its own database user. A SQLAlchemy `do_connect` hook asks for a token
  per new connection (valid 15 minutes; the pool recycles every 10). Nothing secret is stored in Git
  or in Kubernetes.
- **`verify-full` TLS** against the RDS CA bundle baked into the image, so a spoofed endpoint fails.
- **The region is passed explicitly** (`METALFORGE_AWS_REGION`), and the API fails at startup when
  IAM login is on without one: botocore ignores `AWS_REGION`, and a missing region otherwise
  surfaces only on the first query.
- **`/ready` selects from the table** (`LIMIT 0`), so a pod is ready only when the login works
  *and* the migration has run; a rollout before the migrate Job stays unready, not broken.
- **NetworkPolicies per bundle**: the API and Job pods may reach only the database subnets on 5432,
  DNS, and the Pod Identity agent; the bootstrap Job may also use HTTPS for Secrets Manager.

**Tradeoff accepted**
- Image grows from 289 MB to 347 MB (boto3, used only to sign tokens and read one secret).
- A token is generated per new connection, not per query; with the pool, this costs a local
  signature every few minutes, not a network call.
- RDS IAM login is limited to about 200 new connections per second per instance: enough here,
  where each pod keeps a pool of 5.
- The bootstrap Job still reads the master password once per database. Removing that would need
  a human to create the roles by hand, which does not repeat reliably.
- The Jobs run by hand (`kubectl apply -k jobs/`) until Argo CD runs them as PreSync hooks in Phase 5.

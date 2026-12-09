# Demo: the inventory API on EKS with PostgreSQL and IAM login

Commands and real output, captured 2026-12-08, image `0b2f8d6`. All data is invented. Home IP
and ALB hostname are left out. Design: [decision 008](decisions/008-database-access-and-migrations.md)
and [decision 009](decisions/009-database-identities-and-iam-login.md).

## Timings

| Step | Time |
|---|---|
| `network` apply (25 resources) | 74 s |
| `eks` apply (22 resources; interrupted, recovered: see below) | about 15 min |
| `data` apply (15 resources; RDS instance 11 min 14 s) | 11 min 24 s |
| `db-bootstrap` Job (roles, schema, grants) | 5 s |
| `migrate` Job (`alembic upgrade head`) | 10 s |
| Migration finished to both API pods ready, no restart | 1 s |
| Database reboot to API fully serving again, no human action | 29 s |

## Pods are not ready until the database is

`kubectl apply -k k8s/inventory-api` before any Job: pods run, `/ready` returns 503, 0 restarts.
The error changes as each step lands, which shows how far each layer works:

| After | `/ready` error | What it proves |
|---|---|---|
| API applied | `password authentication failed for user "inventory_app"` | DNS, NetworkPolicy, security group, TLS `verify-full` and the Pod Identity token all work; the role does not exist yet |
| `db-bootstrap` Job | `relation "servers" does not exist` | IAM login as `inventory_app` works; no table yet |
| `migrate` Job | `200` | Pods turned ready 1 s later, without a restart |

`kubectl apply -k k8s/inventory-api/jobs -l 'job!=migrate'` created the bootstrap Job and both
NetworkPolicies and held back the migrate Job.

## Two replicas share one database (the Phase 3 bug is gone)

The same create, sent 10 times through the ALB:

```console
201 409 409 409 409 409 409 409 409 409
pod/inventory-api-5b9b4984bd-sr77b:   1 201   4 409
pod/inventory-api-5b9b4984bd-wr92k:   5 409
```

In Phase 3, with in-memory storage, both replicas answered `201`.

## Least privilege, proved at three layers

**Database.** SQL run inside an API pod with the app's own IAM login:

```console
connected as: inventory_app | TLS: TLSv1.3
REFUSED   DROP TABLE servers -> must be owner of table servers
REFUSED   ALTER TABLE servers ADD COLUMN x int -> must be owner of table servers
REFUSED   CREATE TABLE evil (id int) -> permission denied for schema inventory
REFUSED   TRUNCATE servers -> permission denied for table servers
REFUSED   CREATE ROLE evil -> permission denied to create role
```

**IAM** (`aws iam simulate-principal-policy`):

| Role | GetSecretValue on master secret | connect as `inventory_app` | connect as `inventory_migrator` |
|---|---|---|---|
| `metalforge-iam-api` | implicitDeny | allowed | implicitDeny |
| `metalforge-iam-migrator` | implicitDeny | implicitDeny | allowed |
| `metalforge-iam-db-bootstrap` | allowed | implicitDeny | implicitDeny |

**Network.** From an API pod, a TCP connection to Secrets Manager on 443 is blocked by the
NetworkPolicy, so even a stolen role could not reach it from there.

**No stored password.** Secrets in the `inventory` namespace: 0. Env vars or ConfigMap keys
holding a password or token: 0.

## Failure: database reboot

`aws rds reboot-db-instance`, with `/ready` and `GET /servers/node-01` probed through the ALB every 2 s:

| Time | `/ready` | `GET` | Pods ready |
|---|---|---|---|
| t+0 s | 200 | 200 | 2/2 |
| t+4 s | 503 | **500** | 2/2 |
| t+17 s | 503 | 500 | 0/2 |
| t+20 s | timeout | 503 (ALB, no healthy target) | 2/2 |
| t+29 s | 200 | 200 | 2/2 |

Restarts: 0 (`/health` never checks the database). Data intact after the reboot.
**Gap found, then fixed:** for about 13 s, until three readiness probes failed, requests got `500`.
The API now answers `503` with `Retry-After: 5` on every route when the database cannot serve the
request (`OperationalError` or a pool timeout); 5 tests fail without the handler and pass with it.
A missing table (`ProgrammingError`) stays `500`, because that is a bug, not an outage. Re-proved
on EKS with authentication on: only 503 during the reboot, no 500
([demo-api-auth.md](demo-api-auth.md)).

## Failure: Terraform killed in the middle of `eks` apply

The session ended while the cluster was being created. AWS kept building the cluster; Terraform
had not recorded it, and its lock stayed in S3. A plain re-apply would have tried to create a
second cluster with the same name.

1. Waited for the cluster to be `ACTIVE`, checked that the lock's run was dead, then
   `terraform force-unlock <id>`.
2. `terraform import aws_eks_cluster.main metalforge-eks-main`.
3. The plan then wanted to **replace** the cluster: `bootstrap_self_managed_addons` and
   `bootstrap_cluster_creator_admin_permissions` are create-time settings the EKS API never
   returns, so import filled in the defaults (`true`). `list-access-entries` showed no creator
   entry, so the real values were `false`, as in the code.
4. `terraform state pull`, changed only those 2 fields and the serial (checked with a semantic
   diff), `terraform state push`. The plan became 8 to add, 0 to change, 0 to destroy.
5. After apply, `terraform plan -detailed-exitcode` returned 0: state and AWS agree.

Long applies now run in the foreground, so a closed session cannot cut one in half.

## Drift found by `kubectl diff`

The second apply reported `inventory-db-jobs configured` with no change in Git. The API server
drops an empty `ingress: []`, so every apply looked like a change, and Argo CD (Phase 5) would
show the policy as always OutOfSync. The line was redundant (`policyTypes: [Ingress]` with no
rules already denies all inbound) and was removed; `kubectl diff` on both bundles now returns 0.

# Results

Measured on the real stack in AWS `ap-south-1`, December 2026. All data is invented.

## Delivery and supply chain

| Measure | Result |
|---|---|
| CI pipeline, push to `main` | about 2 min: lint and 156 tests, image build, Trivy, Checkov, push to ECR |
| Fixable HIGH and CRITICAL vulnerabilities in the image | 12 before hardening, **0** after |
| Checkov over Terraform, Kubernetes, Kustomize output, Dockerfile | 0 failed; each accepted exception carries its reason in the code |
| Static AWS keys in GitHub or the repo | **0** (GitHub OIDC) |
| Container | runs as non-root `10001`, read-only root filesystem, no Linux capabilities |

## Building the stack

| Layer | Resources | Time |
|---|---|---|
| `network` | 28 | 85 s |
| `eks` | 22 | about 12 min (cluster 8 min 32 s) |
| `data` | 16 | about 11 min (almost all RDS) |
| Bootstrap Job, migrate Job, API pods ready | | 5 s, 10 s, 1 s |
| Running cost | | about 0.25 USD an hour, destroyed after each session |

## Replicas share one inventory

The same create, sent 10 times through the load balancer to two replicas:

```console
201 409 409 409 409 409 409 409 409 409
pod/inventory-api-...-sr77b:   1 × 201   4 × 409
pod/inventory-api-...-wr92k:             5 × 409
```

With in-memory storage, before the database existed, both replicas answered `201`.

## Pods are not ready until the database is

Applied before any database setup, the API pods ran but stayed unready, and the reason narrowed
as each step landed:

| After | Readiness error | What it proves |
|---|---|---|
| API deployed | `password authentication failed for user "inventory_app"` | Network, DNS, TLS verification and the IAM token all work; the user does not exist yet |
| Bootstrap Job | `relation "servers" does not exist` | IAM login works; the schema is not there yet |
| Migrate Job | ready, 1 s later | No restart was needed |

## Least privilege, tested at every layer

**API.** A real read-only IAM role, through the load balancer:

| Caller | Request | Result |
|---|---|---|
| none, or signed for another service | `GET /servers` | `401` |
| SSO administrator (`write`) | create, create again, list | `201`, `409`, `200` |
| `metalforge-iam-api-reader` (`read`) | list, read one | `200`, `200` |
| `metalforge-iam-api-reader` | create, update, delete | **`403`, `403`, `403`**, data unchanged |

**Database.** SQL run inside an API pod with the app's own login:

```console
connected as: inventory_app | TLS: TLSv1.3
REFUSED   DROP TABLE servers -> must be owner of table servers
REFUSED   ALTER TABLE servers ADD COLUMN x int -> must be owner of table servers
REFUSED   CREATE TABLE evil (id int) -> permission denied for schema inventory
REFUSED   TRUNCATE servers -> permission denied for table servers
REFUSED   CREATE ROLE evil -> permission denied to create role
```

**IAM.** Each pod role can do exactly one thing (`aws iam simulate-principal-policy`):

| Role | Read the master secret | Log in as `inventory_app` | Log in as `inventory_migrator` |
|---|---|---|---|
| API | denied | allowed | denied |
| Migrator | denied | denied | allowed |
| Bootstrap | allowed | denied | denied |

**Network.** From inside an API pod:

```console
sts.ap-south-1.amazonaws.com resolves to: ['10.20.200.96', '10.20.201.216']   (private)
443 to the STS endpoint                    CONNECTED
443 to the internet (1.1.1.1)              BLOCKED
443 to Secrets Manager                     BLOCKED
```

Secrets in the namespace: **0**. Passwords held by the API or the migrations: **0**.
Only `/servers` is published: `/metrics`, `/docs`, `/ready` and `/health` return `404` through the
load balancer.

## Cost of authentication

Measured inside a pod, so the network from a laptop is excluded:

| Request | p50 | p95 |
|---|---|---|
| Rejected, no header (no STS call) | 1.6 ms | 1.7 ms |
| Identified through STS, then refused | 25.4 ms | 27.6 ms |

About **24 ms per request**, all of it the STS round trip through the VPC endpoint.

## Failure tests

### Database reboot

`aws rds reboot-db-instance` while calling the API through the load balancer every 1.5 s:

| | Before the fix | After the fix |
|---|---|---|
| What callers got during the outage | `500` for about 13 s, then `503` | `503` with `Retry-After` only, **no `500`** |
| Serving again | 29 s after the reboot | about 20 s after the first `503` |
| Pod restarts | 0 | 0 |

The first run exposed the `500`s; the fix maps database connection failures to `503` while a
missing table stays `500`. The data survived both reboots.

### Recovering a Terraform apply killed halfway

The session ended while the EKS cluster was being created. AWS finished building it, but Terraform
had not recorded it and its lock stayed behind, so a plain re-apply would have tried to create a
second cluster.

1. Waited for the cluster to be `ACTIVE`, confirmed the run holding the lock was dead, unlocked.
2. Imported the cluster. The plan then wanted to **replace** it: two create-time settings are never
   returned by the EKS API, so the import filled in defaults. AWS showed the real values matched the code.
3. Corrected those two fields in the state (checked with a field-by-field diff of the state file).
   The plan became 8 to add, 0 to change, 0 to destroy, and the final drift check came back clean.

Long applies now run in the foreground, so a closed session cannot cut one in half.

### Drift found before it reached GitOps

`kubectl diff` showed a NetworkPolicy changing on every apply with no change in Git: the API
server drops an empty `ingress: []`, so each apply looked like an edit. Harmless today, but
Argo CD would have shown it as permanently out of sync. The redundant line was removed and both
bundles now diff clean.

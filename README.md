# MetalForge

Cloud-native bare-metal fleet manager on AWS, with a read-only AI operations agent.
Servers are declared as desired state, then provisioned, registered, health-checked and recreated.
A portfolio project that uses EC2 in place of physical hardware; all data is invented.

**Status:** Phases 1 to 3 complete. Every push to `main` is linted, tested, scanned and pushed to
ECR by CI. Terraform builds the VPC, an EKS cluster and a private PostgreSQL instance; the API runs
on EKS behind an ALB. The API now stores servers in PostgreSQL (SQLAlchemy Core, Alembic
migrations), so replicas share one inventory; deploying that version to EKS is the next step.
AWS resources are created per session and destroyed after.

| Phase 1 measure | Value |
|---|---|
| Tests | 21 passing, about 0.4 s |
| Container image | 226 MB (223 MB before security hardening), runs as non-root `10001:10001` |
| `docker run` to `healthy` | 1.7 s (31 s before tuning the HEALTHCHECK start interval) |

| Phase 2 measure | Value |
|---|---|
| Pipeline | lint and test 13 s, build and scan 1 m, push to ECR 25 s (about 1 m 25 s end to end) |
| Fixable HIGH/CRITICAL CVEs in the image (Trivy) | 12 before, 0 after |
| Static AWS keys in GitHub or the repo | 0 (OIDC) |

| Phase 3 measure | Value |
|---|---|
| Apply time | network 79 s, EKS 12 min 3 s, RDS 10 min 25 s |
| Ingress to ALB serving `200` | about 2 min 15 s |
| Running cost while up | about 0.23 USD/hour (2 Spot nodes instead of on-demand: about 0.06 USD/hour less) |
| Checkov | Terraform 0 failed, Kubernetes 0 failed; every skip has a written reason |

| PostgreSQL on EKS measure | Value |
|---|---|
| Same create sent 10 times across 2 replicas | 1 × `201`, 9 × `409` (Phase 3 in-memory: 2 × `201`) |
| Bootstrap Job / migrate Job / pods ready after migration | 5 s / 10 s / 1 s, 0 restarts |
| Database reboot to API fully serving again | 29 s, no human action, 0 restarts |
| Passwords stored for the API or migrations | 0 (IAM tokens through Pod Identity) |

| API authentication measure | Value |
|---|---|
| Callers identified by | their AWS IAM role (signed STS request); no stored secret, no API key |
| Read-only role writing to the API | 403 on `POST`, `PATCH` and `DELETE`, data unchanged |
| Cost of authentication | about 24 ms per request (STS over a VPC endpoint) |
| Database reboot, authenticated API | 503 only, no 500; serving again in about 20 s, 0 restarts |

Proof: [docs/demo-phase1.md](docs/demo-phase1.md), [docs/demo-phase2.md](docs/demo-phase2.md),
[docs/demo-phase3.md](docs/demo-phase3.md), [docs/demo-postgres-eks.md](docs/demo-postgres-eks.md)
and [docs/demo-api-auth.md](docs/demo-api-auth.md) have the commands, real output and failure modes.

## Run

Needs Python 3.14 with venv support (Debian/Ubuntu: `sudo apt install python3.14-venv`).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
export METALFORGE_AUTH_DISABLED=true   # local development only, see below
.venv/bin/uvicorn app.main:app --port 8000 --no-access-log
```

That runs with in-memory storage and **no authentication**. The API refuses to start unless it is
either configured to verify callers or told explicitly to accept anyone, so a missing variable can
never leave it open by accident ([decision 010](docs/decisions/010-api-authentication.md)). To use PostgreSQL, set `METALFORGE_DATABASE_URL` and apply the
migrations first (never at app startup: see [decision 008](docs/decisions/008-database-access-and-migrations.md)):

```bash
docker run -d --name mf-pg -e POSTGRES_USER=metalforge -e POSTGRES_PASSWORD=localdev \
  -e POSTGRES_DB=inventory -p 127.0.0.1:5432:5432 postgres:18-alpine
export METALFORGE_DATABASE_URL=postgresql+psycopg://metalforge:localdev@127.0.0.1:5432/inventory
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --port 8000 --no-access-log
```

In another terminal:

```bash
curl -H 'content-type: application/json' -d '{"name":"node-01","cores":4}' localhost:8000/servers
curl localhost:8000/servers
```

| Method and path | Purpose |
|---|---|
| `POST /servers` | create (201, 409 if it exists) |
| `GET /servers` | list |
| `GET /servers/{name}` | read one (404 if missing) |
| `PATCH /servers/{name}` | partial update |
| `DELETE /servers/{name}` | delete (204) |
| `GET /health` | liveness: the process is up (never checks the database) |
| `GET /ready` | readiness: 503 when the database is unreachable or not yet migrated |
| `GET /metrics` | Prometheus metrics |

Interactive API docs: http://localhost:8000/docs

### Calling an API that requires authentication

When the API runs with `METALFORGE_AUTH_AUDIENCE` and `METALFORGE_AUTH_ROLES` set, every `/servers`
call needs an `Authorization` header built from the AWS credentials you already have (your SSO
login, an instance profile or a pod's role). Nothing is stored; the header is valid for 60 seconds:

```bash
aws sso login --profile metalforge
curl -H "Authorization: $(.venv/bin/python -m app.signing --profile metalforge \
       --region ap-south-1 --audience metalforge-inventory-api)" https://<alb>/servers
```

`401` means the header is missing or the signature is not accepted, `403` means the role is
known but not allowed to do this ([decision 010](docs/decisions/010-api-authentication.md)).

## Test and lint

```bash
.venv/bin/pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

156 tests, about 7 s. Docker must be running: each API test runs against both in-memory storage and a
throwaway PostgreSQL 18 (testcontainers) that is built by the real Alembic migrations.

## Docker

```bash
docker build -t metalforge-api:dev .
docker run --rm -p 8000:8000 -e METALFORGE_AUTH_DISABLED=true metalforge-api:dev
```

## CI

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every push and pull request to `main`:

| Job | Does | Blocks the build? |
|---|---|---|
| `test` | ruff lint, ruff format check, pytest | yes |
| `scan` | builds the image, then Trivy (HIGH/CRITICAL CVEs that have a fix) and Checkov 3.4.14 from pip (Dockerfile, Terraform, Kubernetes, the rendered Kustomize bundles, workflows, secrets) | yes; accepted Checkov exceptions are `checkov:skip` comments with a reason ([decision 004](docs/decisions/004-scanner-policy-and-image-hardening.md)) |
| `push` | on `main` only: assumes an AWS role via OIDC, pushes the image to ECR tagged with the commit SHA | yes |

No AWS access keys exist anywhere: the push job trades a short-lived GitHub token for temporary
credentials ([decision 003](docs/decisions/003-github-oidc-for-ecr-push.md)). Actions are pinned
to commit SHAs.

## Infrastructure

Terraform lives in `infra/terraform/`, one directory per layer. Authenticate with IAM Identity Center
(`aws sso login --profile metalforge`); no access keys are used anywhere.

| Layer | What it creates | State |
|---|---|---|
| `bootstrap/` | S3 bucket for Terraform state (versioned, encrypted, TLS-only, native locking) | `s3://<bucket>/bootstrap/terraform.tfstate` |
| `ecr-oidc/` | ECR repository, GitHub OIDC provider, push-only IAM role for CI | `s3://<bucket>/ecr-oidc/terraform.tfstate` |
| `network/` | VPC over 2 AZs, public/private/database subnets, one NAT gateway, S3 endpoint, flow logs. **Billed hourly (NAT): destroy after use** | `s3://<bucket>/network/terraform.tfstate` |
| `eks/` | EKS 1.37, 2 Spot nodes, KMS-encrypted Secrets, access entries, Pod Identity role for the Load Balancer Controller. **Billed hourly: destroy after use** | `s3://<bucket>/eks/terraform.tfstate` |
| `data/` | PostgreSQL 18.7 on `db.t4g.micro`, private, TLS only, password generated into Secrets Manager, reachable from EKS only. **Billed hourly: destroy after use** | `s3://<bucket>/data/terraform.tfstate` |

```bash
cd infra/terraform/bootstrap
terraform init
terraform plan
```

Apply order is `network`, `eks`, `data`; destroy in reverse, after deleting any Ingress (its ALB
would block VPC deletion). The `eks` layer needs a git-ignored
`terraform.tfvars` with `public_access_cidrs = ["<your IP>/32"]`. After apply:

```bash
aws eks update-kubeconfig --name metalforge-eks-main --region ap-south-1 --profile metalforge
helm repo add eks https://aws.github.io/eks-charts
helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller --version 3.7.1 \
  -n kube-system --set clusterName=metalforge-eks-main --set region=ap-south-1 \
  --set vpcId=$(terraform -chdir=infra/terraform/eks output -raw vpc_id) \
  --set serviceAccount.name=aws-load-balancer-controller
```

## Deploy the API to EKS

The API logs in to PostgreSQL with short-lived IAM tokens through EKS Pod Identity, as a
least-privilege user; no password is stored anywhere ([decision 009](docs/decisions/009-database-identities-and-iam-login.md)).
After the `network` and `data` layers are applied (the network layer adds the STS endpoint the
API uses to verify callers):

```bash
# 1. Database settings for this environment (git-ignored; none of them is a secret)
cp k8s/inventory-api/db.env.example k8s/inventory-api/db.env   # then fill it as the file shows

# 1b. Which IAM roles may call the API (git-ignored; the commands are in auth.env.example)
cp k8s/inventory-api/auth.env.example k8s/inventory-api/auth.env   # then fill it as the file shows

# 2. Namespace, service accounts, API and NetworkPolicies. Pods stay unready (/ready = 503)
#    until steps 3 and 4 have run: there are no roles or tables yet.
kubectl apply -k k8s/inventory-api

# 3. Once per database: schema and roles (everything in jobs/ except the migrate Job)
kubectl apply -k k8s/inventory-api/jobs -l 'job!=migrate'
kubectl -n inventory wait --for=condition=complete job/db-bootstrap --timeout=180s

# 4. On every deploy: migrations, as inventory_migrator
kubectl apply -k k8s/inventory-api/jobs
kubectl -n inventory wait --for=condition=complete job/migrate --timeout=180s
kubectl -n inventory get pods            # API pods turn ready without a restart

# 5. Public entry point, open to your IP only
ALLOWED_CIDR="$(curl -s https://checkip.amazonaws.com)/32" \
  envsubst < k8s/inventory-api/ingress.yaml | kubectl apply -f -
```

Bootstrap must finish first: until it has run, the `inventory_migrator` login does not exist.
In Phase 5, Argo CD sync waves enforce this order. Jobs are immutable: to re-run one,
`kubectl -n inventory delete job migrate` and apply again.
The image is chosen in one place per bundle: `images:` in both `kustomization.yaml` files
(tag and digest from the CI push).

## Decisions

- [001: In-memory storage behind a repository interface](docs/decisions/001-repository-interface.md)
- [002: Terraform state bootstrap and locking](docs/decisions/002-terraform-state-bootstrap.md)
- [003: GitHub OIDC for pushing images to ECR](docs/decisions/003-github-oidc-for-ecr-push.md)
- [004: Scanner policy and image hardening](docs/decisions/004-scanner-policy-and-image-hardening.md)
- [005: Network layout](docs/decisions/005-network-layout.md)
- [006: EKS cluster design](docs/decisions/006-eks-cluster.md)
- [007: RDS PostgreSQL for the inventory](docs/decisions/007-rds-postgres.md)
- [008: Database access, migrations and readiness](docs/decisions/008-database-access-and-migrations.md)
- [009: Database identities and IAM login](docs/decisions/009-database-identities-and-iam-login.md)

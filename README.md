# MetalForge

**A self-healing server fleet on AWS, built and run the way production platforms are.**

Declare the servers you want; the platform provisions them, keeps an inventory, watches their
health and replaces the ones that die. EC2 stands in for bare-metal machines (the MaaS and
cloud-init model). All data is invented.

[![CI](https://github.com/sumanthsai33/metalforge/actions/workflows/ci.yml/badge.svg)](https://github.com/sumanthsai33/metalforge/actions/workflows/ci.yml)
![Terraform](https://img.shields.io/badge/Terraform-IaC-7B42BC?logo=terraform&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Amazon%20EKS-1.37-326CE5?logo=kubernetes&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-4169E1?logo=postgresql&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)

```mermaid
flowchart LR
  dev([Developer]) -->|git push| ci[GitHub Actions<br/>test · scan · build · sign]
  ci -->|OIDC, no keys| ecr[(ECR)]
  caller([Caller with an IAM role]) -->|signed request| alb[Load balancer]
  subgraph aws[AWS VPC · 2 availability zones]
    alb --> api[Inventory API on EKS<br/>2 replicas]
    op[Server operator on EKS] -->|launch · replace| ec2[Servers<br/>cloud-init agent]
    ec2 -->|register themselves| ialb[Internal load balancer] --> api
    api -->|IAM token · TLS| rds[(RDS PostgreSQL<br/>private)]
    api -->|who is calling?| sts[STS<br/>private endpoint]
  end
  ecr -.->|image by digest| api
```

## Production practices, each one proven

- **No secrets to steal.** CI pushes with GitHub OIDC, pods get AWS access through Pod Identity, the
  database login is a 15-minute IAM token, and API callers prove their IAM role. There are no access
  keys in GitHub and no passwords in the cluster.
- **Least privilege, enforced and tested.** A read-only role gets `403` on every write. The app's
  database user cannot drop, alter or create anything, and each pod's role can do exactly one thing.
- **Security gates on every push.** 244 tests against a real PostgreSQL, a Trivy image scan and
  Checkov over all infrastructure code. Any finding blocks the release. Images ship by digest.
- **A signed supply chain.** Every image is signed with keyless cosign and carries an SBOM and build
  provenance. The cluster refuses any image this pipeline did not sign. There is no signing key to leak.
- **GitOps.** Argo CD deploys from Git, 37 s from push to cluster, and reverts manual changes.
- **Locked-down network.** The database tier has no internet route, and namespaces deny all traffic
  by default. API pods can reach only the database, DNS and a private STS endpoint.
- **Dead servers are replaced.** A Kubernetes operator compares each declared `Server` with EC2: a
  terminated or stopped machine is noticed within 10 s, replaced, and its inventory record removed.
- **Failures stay contained, measured.** During a database reboot the API answers `503` (never `500`) and
  recovers in about 20 s with zero restarts. Liveness and readiness are separate, so an outage never
  causes a restart loop.
- **Servers that build themselves.** A launch template and cloud-init boot each machine, which
  reads its own cores, memory and disk and registers with its instance role in 51 s. A server can
  change only its own record: one asking for another's gets `403`.
- **Fails closed.** The API refuses to start without its auth settings, and schema migrations run
  as a separate Job, never at startup.
- **All infrastructure in code, cost-aware.** Terraform layers with remote state and locking. The
  whole stack builds in about 25 minutes and is destroyed after every session.

## Results

| Measure | Result |
|---|---|
| CI pipeline: test, scan, build, push, sign, verify | 2 min 39 s |
| Images signed, with SBOM and provenance | every push to `main`, verified in CI |
| Unsigned image deployed to the cluster | **refused** |
| Push to Git until the change is in the cluster | about 37 s, no `kubectl` |
| Fixable HIGH/CRITICAL vulnerabilities in the image | 12 → **0** |
| Static AWS keys / stored passwords | **0 / 0** |
| Same create sent 10 times across 2 replicas | 1 × `201`, 9 × `409` |
| Read-only role trying to write | `403`, data unchanged |
| New `Server` declared to registered and `Ready` | 66 s, with no manual step |
| Instance terminated: noticed → replaced | 10 s → 89 s |
| Machine hung but still "running": noticed → replaced | 7 min 19 s → 8 min 37 s |
| One server editing another's record | `403` on read, edit and delete |
| Database reboot | `503` only, serving again in about 20 s, 0 restarts |
| Cost of authentication | about 24 ms per request |
| Running cost | about 0.34 USD an hour, only while in use |

Full evidence in [docs/results.md](docs/results.md).

## Tech stack

**AWS** VPC · EC2 · EKS · RDS · ECR · ALB · STS · IAM Identity Center ·
**Infrastructure** Terraform · cloud-init · Kubernetes · Kustomize · Helm ·
**Delivery** GitHub Actions · Argo CD · Kyverno · Trivy · Checkov · zizmor · Sigstore cosign · SBOM and provenance ·
**Application** Python · FastAPI · Kopf (Kubernetes operator) · SQLAlchemy · Alembic · PostgreSQL · Prometheus metrics

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                                                 # needs Docker
METALFORGE_AUTH_DISABLED=true .venv/bin/uvicorn app.main:app --port 8000
```

Building it on AWS: [docs/deploy.md](docs/deploy.md).

## Repository

```
app/             inventory API: storage, IAM authentication, metrics, JSON logs
cloud-init/      what runs on each server at boot: first-boot template and registration agent
tests/           200 tests, run against in-memory storage and a real PostgreSQL
migrations/      Alembic schema migrations
infra/terraform/ bootstrap · ecr-oidc · network · eks · data · fleet · platform
k8s/             API bundle, database Jobs, NetworkPolicies, signature policy, Argo CD applications
.github/         CI pipeline
docs/            architecture · decisions · deploy · results
```

## Roadmap

- [x] Inventory API: containerised, non-root, metrics and structured logs
- [x] CI/CD with security scanning and keyless push to ECR
- [x] AWS foundation in Terraform: VPC, EKS, RDS
- [x] PostgreSQL with migrations, IAM database login, API authentication by IAM role
- [x] Servers from a launch template and cloud-init that register themselves with their own IAM role
- [x] GitOps with Argo CD, and a signed supply chain: keyless image signing, SBOMs, and a Kubernetes policy that refuses unsigned images
- [x] Server operator: a custom resource and reconciliation loop that replaces dead servers
- [ ] SLOs with burn-rate alerts (Prometheus, Grafana, Loki) and a game-day that proves each alert fires
- [ ] Read-only AI SRE agent: MCP tools, human-approved fixes, diagnosis accuracy graded in CI
- [ ] Private access only, and a 3-minute demo video

## Documentation

- [Architecture](docs/architecture.md): how the parts fit, and what happens when each one fails
- [Design decisions](docs/decisions.md): what was chosen, what it beat, and what it costs
- [Deploy](docs/deploy.md): run it locally or build it on AWS
- [Results](docs/results.md): measurements and failure tests

# MetalForge

**Machines die. MetalForge replaces them by itself, and when it can't, an AI agent diagnoses the
problem and a person approves the fix.**

I build and run this kind of server platform at work on AWS. MetalForge is a complete, public
version of it, so the whole thing can be seen working end to end; every name and address in it is
invented.

You declare the servers you want, in Git. A Kubernetes operator builds each one on AWS from a
launch template and cloud-init, the server registers itself in an inventory, and when a machine
dies, stops or hangs, the operator removes its record and brings up a replacement. When it cannot
fix something, it stops, an SLO alert pages, and a read-only AI agent proposes one fix for a person
to approve. Everything around it is built the way a production platform is: keyless,
least-privilege, signed, GitOps, and measured on real infrastructure.

[![CI](https://github.com/sumanthsai33/metalforge/actions/workflows/ci.yml/badge.svg)](https://github.com/sumanthsai33/metalforge/actions/workflows/ci.yml)
![AWS](https://img.shields.io/badge/AWS-EKS%20%C2%B7%20EC2%20%C2%B7%20RDS-FF9900)
![Terraform](https://img.shields.io/badge/Terraform-7B42BC?logo=terraform&logoColor=white)
![Kubernetes](https://img.shields.io/badge/Kubernetes-1.37-326CE5?logo=kubernetes&logoColor=white)
![Argo CD](https://img.shields.io/badge/Argo%20CD-GitOps-EF7B4D?logo=argo&logoColor=white)
![Kyverno](https://img.shields.io/badge/Kyverno-signed%20images%20only-1A73E8)
![Sigstore](https://img.shields.io/badge/cosign-keyless-2E2F66?logo=sigstore&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-SLOs-E6522C?logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana%20%C2%B7%20Loki-F46800?logo=grafana&logoColor=white)
![Ansible](https://img.shields.io/badge/Ansible-hardening-EE0000?logo=ansible&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-18-4169E1?logo=postgresql&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-read--only%20agent-111111)

## Watch it

Two minutes, recorded on the live AWS stack: a server keeps dying until the operator gives up, an
alert pages, the read-only agent proposes a fix, a person approves it, the operator brings the
server back, and an unsigned image is refused. The two long waits play at 4x speed, as labelled.

https://github.com/user-attachments/assets/5ddf0c52-717a-4d6a-b9bb-5264ad6e3e42

## See it heal

One server's instance is terminated from outside, and the operator takes over. Condensed from a
live run on AWS; times count from the terminate call, notes on the right are the operator's events.

```console
$ aws ec2 terminate-instances --instance-ids i-07c5c33dcf19b4514
$ kubectl -n fleet get server web-1 --watch
+1s    web-1   Ready          i-07c5c33dcf19b4514
+12s   web-1   Replacing                               the instance is shutting-down
+27s   web-1   Provisioning   i-010107b2d5b794cdb
+89s   web-1   Ready          i-010107b2d5b794cdb      registered itself in the inventory
```

The dead server's inventory record is gone, the new one is in, and the other server was untouched.

## See it diagnose

When something breaks that the operator cannot fix by itself, a read-only agent investigates and
proposes one fix from a fixed menu; a person approves it, and the operator carries it out. Replayed
here on a saved incident (the database is stopped), with the no-LLM baseline as the reasoner:

```console
$ python -m agent.run --incident database-stopped
{
  "cause": "The database is down and the API cannot answer",
  "evidence": ["alerts firing: InventoryApiErrors, InventoryApiUnreachable, InventoryApiReplicaDown"],
  "runbook": "database-down",
  "fix": "start_database",
  "target": null,
  "steps": 3,
  "tools_used": ["active_alerts", "search_runbooks", "search_runbooks", "search_runbooks",
                 "list_server_resources", "list_nodes"]
}
```

`fix` is a name from a menu of six, never a command. Nothing changes until a person approves it.

## Architecture

```mermaid
flowchart LR
  dev([Developer]) -->|git push| ci[GitHub Actions<br/>test · scan · build · sign]
  ci -->|OIDC, no keys| ecr[(ECR)]
  git[(Git: servers,<br/>apps, policies)] -->|Argo CD| eks
  subgraph aws[AWS VPC · 2 availability zones]
    subgraph eks[EKS]
      op[Server operator]
      api[Inventory API<br/>2 replicas]
      kyv[Kyverno: signed<br/>images only]
    end
    op -->|launch · replace| ec2[Servers<br/>cloud-init agent]
    ec2 -->|register with own IAM role| ialb[Internal ALB] --> api
    op -->|check · remove records| api
    api -->|IAM token · TLS| rds[(RDS PostgreSQL<br/>no internet route)]
  end
  ecr -.->|image by digest| eks
  agent[AI SRE agent<br/>12 read-only tools · runbooks] -.->|looks, never changes| aws
  agent -->|cause + one fix from a menu| human([Engineer])
  human -->|approves with one annotation| op
```

How the parts fit and what happens when each one fails: [docs/architecture.md](docs/architecture.md).

## Results

All measured on the running stack in AWS, not estimated. Evidence in [docs/results.md](docs/results.md).

| Measure | Result |
|---|---|
| Instance terminated: noticed → replacement `Ready` | **10 s → 89 s** |
| Instance stopped: noticed → replacement `Ready` | **5 s → 83 s** |
| Machine hung but still "running": noticed → replaced | 7 min 19 s → 8 min 37 s (EC2 reports the hang after 7 min) |
| New server declared in Git → registered and `Ready` | 66 s, no manual step |
| Unsigned image deployed to the cluster | **refused** |
| `git push` → change running in the cluster | about 37 s, no `kubectl` |
| Manual change made in the cluster | reverted by Argo CD in 2.5 s |
| Database rebooted under the API | `503` only (never `500`), serving again in about 20 s, 0 restarts |
| One operator, simulated fleet | on schedule up to about 400 servers; 1000 run with no restarts, checked every 38 s |
| Game day on AWS, run twice | the first run found 2 weaknesses; after the fixes the database outage pages at **124 s** and a lost node alerts at 205 s ([results](docs/results.md#game-day-the-platform-broken-on-purpose)) |
| AI agent on 20 saved incidents (no-LLM baseline; CI fails if it drops) | 12/20 = **60%** fix accuracy, 1 overreach |
| Write permissions held by the agent | **0**: tested live, every write to the API, EC2, RDS and Kubernetes refused |
| Agent on the live stack: healthy, database down, server given up | **3 of 3** right proposals, in 3 to 6 s |
| Server given up → agent proposes → person approves → server `Ready` | **108 s** after the approval |
| Registration agent's systemd exposure | 9.6 UNSAFE → **1.5 OK** (Lynis hardening index 68 → 75) |
| Static AWS keys / passwords in code, CI or Terraform state | **0 / 0** |
| Fixable HIGH/CRITICAL vulnerabilities in the image | 12 → **0** |
| CI: lint, 513 tests, scans, build, push, sign, verify | about 4 min (3 min 39 s to 4 min 48 s) |
| Running cost | about 0.34 USD an hour, built and destroyed every session |

## Engineering highlights

**Self-healing**
- **One owner for each server's life.** The operator launches, health-checks, replaces and cleans
  up. Its decision is a pure function with 30 tests, separate from the code that acts on AWS.
- **It knows when to stop.** Three replacements in 30 minutes marks a server `Failed` instead of
  looping, and it never replaces anything when it cannot see the inventory.
- **Blast radius in IAM, not in code.** The operator can launch only from one template and can
  terminate only what it launched: asked to terminate an EKS node, AWS answers `UnauthorizedOperation`.
- **A known limit.** A scale test with a fake EC2 shows one operator keeps its 15 s schedule up to
  about 400 servers; the bottleneck is its thread pool, not CPU.

**Security**
- **No secrets to leak.** CI uses GitHub OIDC, pods use Pod Identity, the database login is a
  15-minute IAM token, and API callers prove their IAM role with a signed STS request. The one
  password, RDS's master, is created and rotated by AWS in Secrets Manager and read by one Job.
- **Least privilege, tested.** A read-only role gets `403` on every write; a server can change only
  its own record; the app's database user cannot alter the schema.
- **A signed supply chain.** Keyless cosign signatures, an SBOM and build provenance on every image.
  The cluster refuses anything this pipeline did not sign; there is no signing key to leak.

**AI operations agent**
- **It can look, never touch.** Twelve read-only tools over alerts, pods, nodes, EC2, the inventory,
  metrics and logs, running under a role that gets `403` on every write.
- **A fix is a menu entry, not a command.** The agent picks one of six named fixes; a person
  approves exactly the proposal they read, with one annotation, and the operator checks the fix
  still fits the server before acting.
- **Graded, not trusted.** Twenty saved incidents with known answers; CI fails if accuracy falls
  below the committed floor.

**Delivery and operations**
- **SLOs, then a game day to check them.** Burn-rate alerts are tested against simulated failures on
  every push, then the live stack is broken on purpose. That showed what the simulations could not.
- **GitOps.** Adding a server, an app change or a policy is a merge; Argo CD reverts manual drift.
- **Gates that block.** Real-PostgreSQL tests, Trivy, Checkov and zizmor; any finding stops the release.
- **Fails safe.** Liveness and readiness are separate, so a database outage never causes a restart
  loop. The API refuses to start without its auth settings; migrations run as a Job, never at startup.
- **All infrastructure in code.** Seven Terraform layers with remote state and locking; the whole
  stack, 112 resources, builds in about an hour and is torn down after every session.

## Hard problems along the way

| Problem | How it showed up | What changed |
|---|---|---|
| A crashed server's record stayed in the inventory forever | After a crash: 3 records for 2 servers. Only a live machine could delete its own | The Auto Scaling group was replaced by the operator, which owns the whole lifecycle ([decision 015](docs/decisions.md#015--an-operator-owns-the-servers)) |
| The security scanner had never scanned the CI workflow | Checkov skips a file it cannot parse, silently | zizmor added; it found 3 places where the job token stayed on disk |
| Servers booted healthy but never registered | The OS's Python was 3.9; every test ran on 3.14 | cloud-init installs a pinned Python and `boto3` |
| The API error alert was blind to a total outage | A game day stopped the database: 2,314 `503`s from the load balancer, none counted by the API | A probe through the Service; on the rerun the outage paged at 124 s |
| One policy pod could block self-healing | Its node was lost; the API ran on one pod for about 11 min | 3 Kyverno admission replicas (the exact case is not yet repeated) |
| The sandboxed agent failed on the first hardened server | `ProcSubset=pid` hid `/proc/meminfo`; no container test could show it | Removed, proved on the live server, guarded by a test |
| An approved fix was never carried out | The tests passed, but the cluster ran an image from before the approval code: the pin in Git had not followed it | Pin moved; the retry then ran in 7 s and the server was `Ready` in 108 s. `make deploy` now refuses a pin older than the code, and `make pin` updates it |
| The agent crashed on its first live run | Its role could not list nodes, and one failing tool ended the investigation | Read access to nodes; a failed tool is reported, and a fix that needs its data becomes `escalate` |
| The operator crash-looped on its first real deploy | Wrong import path and no user name for uid 10001; the local test had supplied both | Fixed, and the real image now runs in a local cluster before any deploy |

## Read the code

Ten stops, in this order, cover the whole design:

| # | File | What to look for |
|---|---|---|
| 1 | [app/controller/reconcile.py](app/controller/reconcile.py) | Every operator decision as one pure function: launch, adopt, replace, give up |
| 2 | [app/controller/execute.py](app/controller/execute.py) | One pass: look at EC2 and the inventory, decide, act, record status |
| 3 | [app/controller/main.py](app/controller/main.py) | Kopf wiring: timer, finalizer, delete handler, metrics |
| 4 | [infra/terraform/platform/operator.tf](infra/terraform/platform/operator.tf) | The operator's IAM limits, written as conditions |
| 5 | [app/auth.py](app/auth.py) and [app/access.py](app/access.py) | IAM identity without stored secrets; `read`, `write` and `self` scopes |
| 6 | [cloud-init/node.yaml.tftpl](cloud-init/node.yaml.tftpl) | How a bare instance becomes a registered server |
| 7 | [.github/workflows/ci.yml](.github/workflows/ci.yml) | Gates, keyless push, signing, SBOM, provenance, verification |
| 8 | [k8s/policies/require-signed-images.yaml](k8s/policies/require-signed-images.yaml) | How the cluster tells this pipeline's images from any other |
| 9 | [agent/loop.py](agent/loop.py) and [agent/proposal.py](agent/proposal.py) | The agent's loop and the fixed menu a proposal must come from |
| 10 | [docs/decisions.md](docs/decisions.md) | Twenty decisions: what was chosen, what it beat, what it costs |

## Tech stack

| Area | Tools |
|---|---|
| **AWS** | VPC · EC2 · EKS (Spot nodes, Pod Identity, Capabilities) · RDS PostgreSQL · ECR · ALB · AWS Load Balancer Controller · NAT gateway · VPC endpoints · IAM · STS · KMS · SNS · S3 · CloudWatch Logs · VPC flow logs · Secrets Manager · IAM Identity Center · AWS CLI |
| **Infrastructure as code** | Terraform (AWS, Kubernetes, random and time providers) · S3 remote state with locking · cloud-init · Ansible · ansible-pull · ansible-lint |
| **Kubernetes** | Amazon EKS · a custom resource and operator (Kopf) · Kustomize · Helm · kubectl · Argo CD · Kyverno · k3s for local tests |
| **Supply chain and CI** | GitHub Actions · GitHub OIDC · Docker · Buildx · Trivy · Checkov · zizmor · Sigstore cosign (keyless) · Syft SBOM · GitHub build provenance attestations |
| **Observability and SLOs** | Prometheus · Prometheus Operator (kube-prometheus-stack) · kube-state-metrics · Alertmanager · Grafana · Loki · Alloy · blackbox exporter · Sloth · promtool · SNS alerts |
| **Server hardening** | systemd sandboxing · auditd · sysctl · sshd settings · dnf-automatic security updates · Lynis · systemd-analyze |
| **Application** | Python 3.14 · FastAPI · uvicorn · Pydantic · SQLAlchemy · psycopg · Alembic · boto3 · prometheus-client · structured JSON logs |
| **AI agent** | MCP (Model Context Protocol) · 12 read-only tools · BM25 runbook search · a rule-based reasoner · a graded eval of 20 incidents |
| **Testing and tooling** | pytest · Testcontainers · Ruff · httpx · GNU Make · Mermaid |

## Quick start

```bash
make setup && make test     # virtualenv, then 513 tests (needs Docker)
make run                    # the API locally on :8000
python -m agent.eval        # the agent graded on 20 saved incidents, no AWS needed
make up                     # the whole stack on AWS: billed by the hour, asks before every apply
make down                   # servers first, then everything else
```

Details: [docs/deploy.md](docs/deploy.md).

## Repository

```
app/               inventory API: storage, IAM authentication, metrics, JSON logs
app/controller/    the server operator: decide, act, Kopf wiring
agent/             AI SRE agent: read-only MCP tools, runbooks, loop, approval, eval, saved incidents
cloud-init/        what runs on each server at boot: template and registration agent
ansible/           the hardening role every server applies to itself at boot
tests/             513 tests, against in-memory storage and a real PostgreSQL
gameday/           breaks the running AWS stack on purpose and times each alert
scale/             scale test: the real operator against a fake EC2
certs/             the public RDS CA bundle the API verifies TLS against
migrations/        Alembic schema migrations
infra/terraform/   bootstrap · ecr-oidc · network · eks · data · fleet · platform
k8s/               API, operator, Server resources, SLOs, monitoring, policies, Argo CD applications
docs/              architecture · decisions · deploy · results
```

## Roadmap

- [x] Inventory API: containerised, non-root, metrics and structured logs
- [x] CI/CD with security gates and keyless push to ECR
- [x] AWS foundation in Terraform: VPC, EKS, RDS
- [x] PostgreSQL with migrations, IAM database login, API authentication by IAM role
- [x] Servers built from a launch template and cloud-init that register themselves
- [x] GitOps with Argo CD, and a signed supply chain enforced in the cluster
- [x] Server operator: a custom resource and reconciliation loop that replaces dead servers
- [x] SLOs with burn-rate alerts (Prometheus, Grafana, Loki), a game day that proves each alert fires, and a scale test
- [x] Hardened servers: an Ansible role every server applies at boot, measured before and after
- [x] Read-only AI SRE agent: tools, human-approved fixes, graded eval, proven on the live stack
- [x] A demo video recorded on the live stack, every step timed

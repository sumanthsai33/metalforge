# Architecture

```mermaid
flowchart LR
  dev([Developer]) -->|git push| ci[GitHub Actions<br/>test · scan · build]
  ci -->|OIDC, no keys| ecr[(Amazon ECR)]
  caller([Caller with an<br/>IAM role]) -->|signed request| alb[Application<br/>Load Balancer]

  subgraph vpc[VPC · 2 availability zones]
    subgraph public[Public subnets]
      alb
      ialb
      nat[NAT gateway]
    end
    subgraph private[Private subnets · EKS]
      api[Inventory API<br/>2 replicas]
      jobs[Bootstrap and<br/>migrate Jobs]
      op[Server operator]
    end
    subgraph fleet[Servers]
      ec2[One EC2 per Server<br/>cloud-init agent]
    end
    subgraph db[Database subnets · no internet route]
      rds[(RDS PostgreSQL)]
      sts[STS VPC endpoint]
    end
  end

  alb --> api
  op -->|launch · terminate| ec2
  op -->|check · remove records| api
  ec2 -->|register · own record only| ialb[Internal ALB]
  ialb --> api
  api -->|IAM token · TLS| rds
  jobs --> rds
  api -->|who is calling?| sts
  ecr -.->|image by digest| api
```

## Request path

1. A caller signs an STS `GetCallerIdentity` request with its own AWS credentials and sends it in
   the `Authorization` header ([decision 010](decisions.md#010--api-authentication-by-aws-iam-role)).
2. The ALB accepts traffic from an allowlisted IP only and routes `/servers` to the API pods.
   Nothing else is published.
3. The API checks the signed request, asks STS who signed it (privately, through the VPC endpoint),
   and looks the role up in its table: `read` for GETs, `write` for changes.
4. The API talks to PostgreSQL as `inventory_app`, a user that can read and write rows but never
   change the schema. It logs in with a 15-minute IAM token over verified TLS.

## Delivery path

1. Every push runs lint, 513 tests (against a real PostgreSQL), a Trivy image scan, Checkov and zizmor.
   Any finding blocks the build ([decision 004](decisions.md#004--security-scans-block-the-build)).
2. On `main`, CI assumes an AWS role through OIDC and pushes the image to ECR, tagged with the commit.
3. CI signs the digest with keyless cosign, attaches an SBOM and build provenance, and verifies them.
4. Kustomize pins the image by digest, so the cluster runs exactly the bytes CI scanned. `make pin`
   updates the pin; `make deploy` refuses one older than the code (decision 020).
5. A bootstrap Job sets up database roles (once), a migrate Job applies schema changes (every
   deploy), and API pods turn ready by themselves once the schema is in place.

## Server operator

A server is a Kubernetes resource (`kubectl -n fleet get servers`), kept in Git under `k8s/servers/`.
The operator looks at each one every 15 s and compares it with EC2 and the inventory:

| What it sees | What it does |
|---|---|
| No instance | Launches one from the launch template |
| Instance stopped or terminated | Removes the record and launches a replacement |
| Status checks failing for 2 min, or never registered within 5 min | Replaces it |
| 3 replacements in 30 min | Stops and marks the server `Failed`, until its spec is changed |
| API unreachable, or a registered record has gone | Reports it, replaces nothing |
| `Server` deleted | Terminates the instance and removes the record, then lets the resource go |

The decision is a pure function (`app/controller/reconcile.py`), separate from the code that acts.
Its IAM role can launch only from the fleet's template and can terminate only what it launched.
Why an operator and not an Auto Scaling group: [decision 015](decisions.md#015--an-operator-owns-the-servers).

## API

| Endpoint | Access | Purpose |
|---|---|---|
| `POST /servers` | write, or self | create (201, 409 if it exists). A server can create only its own record |
| `GET /servers` | read | list the fleet |
| `GET /servers/{name}` | read, or self | read one (404 if missing) |
| `PATCH /servers/{name}` | write, or self | partial update |
| `DELETE /servers/{name}` | write, or self | delete (204) |
| `GET /health` | open, in-cluster | liveness: the process answers; never checks the database |
| `GET /ready` | open, in-cluster | readiness: database reachable, login works, schema migrated |
| `GET /metrics` | open, in-cluster | Prometheus metrics |

Logs are one JSON object per line, and each request line names its caller (`role/session`).

## SLOs

| Promise, over 30 days | Counted from |
|---|---|
| 99.5% of inventory requests do not fail with a server error | the API's request counter, `/servers` only |
| 99.5% of the time the API answers | a probe every 15 s through the Service, because with no ready pod the load balancer rejects requests the API never counts ([results](results.md#game-day-the-platform-broken-on-purpose)) |
| 95% of dead servers are `Ready` again within 3 minutes | the operator judges each replacement once; one that never finishes counts as late |

Defined in [`k8s/slo/slos.yaml`](../k8s/slo/slos.yaml). Sloth generates multi-window burn-rate
alerts, a page for a fast burn and a ticket for a slow one. Four more cover what burn rates cannot
see: a lost API pod, a missing operator, a node not ready, and a server the operator gave up on.
`promtool` tests all of them against simulated failures on every push.

Prometheus scrapes the API and the operator, a blackbox exporter probes the API, Alloy ships pod logs to Loki, Grafana shows both, and
Alertmanager emails through SNS with its own IAM role. Everything is kept on the node and goes with
the cluster. A [game day](results.md#game-day-the-platform-broken-on-purpose) breaks the live stack
and times the alerts.

The 3 minutes start when the operator notices. A hung machine takes about 7 minutes to be noticed
([results](results.md#the-operator-replaces-dead-servers)), which this promise does not cover.

## Infrastructure layers

Terraform in `infra/terraform/`, one directory and one state file per layer:

| Layer | Creates | Lifetime |
|---|---|---|
| `bootstrap` | S3 bucket for Terraform state | permanent |
| `ecr-oidc` | ECR repository, GitHub OIDC provider, CI push role | permanent |
| `network` | VPC, subnets, NAT gateway, S3 and STS endpoints, flow logs | per session |
| `eks` | EKS cluster, Spot node group, add-ons, KMS key, controller role | per session |
| `data` | RDS PostgreSQL, Pod Identity roles for each workload, read-only caller role | per session |
| `fleet` | Launch template, instance role, security groups, internal ALB | per session |
| `platform` | Namespaces and ConfigMaps, Argo CD (EKS capability), the operator's and Kyverno's roles | per session |

A server (scope `self`) is tied to the EC2 instance ID in its signed identity: it may read, change
or delete only the record carrying that ID ([decision 011](decisions.md#011--a-server-may-change-only-its-own-record)).

Later layers read earlier ones through remote state, so no ID is ever copied by hand.

## Failure modes

| What breaks | What happens | Recovery |
|---|---|---|
| Monitoring starts before the API is ready (a brand-new stack) | The first probes fail, and a fresh Prometheus holds only those minutes, so the availability alert would page for about 25 min with nothing wrong | The SLO counts the probe only from the API's first answer on (a recording rule), so start-up failures are left out and later outages page as before; tested with promtool |
| The probe exporter is down | The availability probe has no data, so its alert stays silent; the replica alert still covers a lost API | Automatic restart |
| A monitoring pod or its node is lost | Metrics and logs kept on that node are gone; alerting stops until it restarts | Automatic restart. Production: persistent storage and a second Alertmanager |
| Database down or rebooting | Requests get `503`. Pods turn unready and the ALB stops sending to them. Nothing restarts. The replica alert fires, and the availability probe pages after about 2 min | Automatic: measured about 20 s for a reboot |
| One operator pass fails (an API `503`, an EC2 throttle) | The pass is retried at the next 15 s tick, not after Kopf's default 60 s; a retried launch reuses its client token | Automatic |
| One API pod dies | Readiness fails and the ALB routes around it; liveness restarts it | Automatic |
| A Spot node is reclaimed | Its pods move to the other nodes; the node group starts a replacement. Seen once during testing | Automatic (2 replicas across AZs) |
| STS unreachable | Authenticated requests get `503`; `/health` and `/ready` are unaffected | Automatic once STS answers |
| Auth settings missing | The API refuses to start, instead of running open | Set the role table, redeploy |
| A role not in the table | `403`, logged with the role name | Add one line to the role table |
| NAT gateway's AZ fails | Private subnets lose outbound internet (STS and S3 stay reachable through endpoints) | Production: one NAT per AZ |
| RDS AZ fails | Single-AZ: database down until restored from backup | Production: Multi-AZ standby |
| A fixable CVE appears in the base image | The build turns red and nothing is pushed | Bump the base image or the upgrade line |
| The pinned image is older than the code | The cluster runs the old code, and nothing in it fails | `make deploy` refuses it and CI warns on `main`; `make pin` and a small PR fix it |
| An unsigned or foreign image is deployed | Kyverno refuses the pod; the running version keeps serving | Fix the pin in Git so it names a signed digest |
| Kyverno is down | The policy fails closed: no new API pods are admitted; running pods are unaffected. It runs 3 replicas: with one, losing its node left the API on one pod for about 11 min | Automatic once a replica is back |
| Someone changes the cluster by hand | Argo CD reverts it (measured 2.5 s). The two ConfigMaps are the exception: Terraform owns them | Make the change in Git |
| A registry fails to serve a test image (seen: a `500`, then the anonymous data limit of public.ecr.aws) | Images are pinned by digest; each source is tried 3 times, 5 s and 15 s apart, then PostgreSQL falls back to Docker Hub, which serves the same digest | Automatic; if every source fails, one line names the image |
| Signing or verification fails (Sigstore or GitHub down) | The run turns red; the image is in ECR but unsigned, and is not pinned for deployment | Push again once the service is back. Tags are immutable, so use a new commit |
| CI role trust mismatch | The push step fails; no image reaches ECR | Compare token claims with the trust policy |
| Terraform killed mid-apply | Resources exist that state does not know about; the lock stays | Unlock, import, verify with a plan ([results](results.md#recovering-a-terraform-apply-killed-halfway)) |
| GitHub or the package mirror is unreachable when a server boots | The server registers and works, but stays unhardened; the failure is in the cloud-init log | Replace the server, or run the playbook again |
| The hardening playbook fails or the sandboxed agent cannot restart | The server stays registered; the playbook's last step restarts the agent, so a broken sandbox shows as a failed unit | Fix the role; new servers pick it up at boot |
| The AI agent proposes a wrong fix | A person reads the cause, evidence and fix and must answer `y`. The fix is one of six named options, never a command, and the agent's own credentials cannot change anything | Answer no; the runbook is the reference |
| A tool the agent calls fails (no permission, a timeout) | The investigation goes on; the evidence counts the failed calls, and a fix that needs the missing data becomes `escalate`. If it cannot see the alerts, it escalates instead of reporting all clear | Fix the tool or its role |
| Two page alerts fire, one caused by the other | "Server given up" outranks "replacement slow", which it explains | None needed |
| The platform changes between reading a proposal and approving it | A second investigation could propose something else than what the person read | `agent.approve --proposal` approves the saved proposal, never a new one; the operator still checks that it fits |
| An approval no longer fits the server (it healed meanwhile) | The operator ignores it, records an `ApprovalIgnored` event and removes the annotation, so a stale approval cannot fire later | None needed |
| An instance dies or fails its status checks | The operator removes the record and launches a replacement | Automatic |
| Replacements keep failing | After 3 in 30 min the server is marked `Failed` and left alone | Fix the cause, then change the `Server`'s spec |
| More servers than one operator can check in 15 s (about 400) | Checks and replacements slow down; nothing fails ([results](results.md#how-many-servers-one-operator-can-look-after)) | More threads, or one shared fleet listing |
| The operator is down | Servers keep running; nothing is launched or replaced | Kubernetes restarts it; it reads the current state again |
| EC2 API unreachable | The operator acts on nothing it could not see and tries again | Automatic |
| Cluster destroyed while `Server` resources exist | Their instances keep running, and billing | Delete the servers first ([tear down](deploy.md#tear-down)) |
| The API is down while a server boots | The agent retries with growing pauses for about 13 min, then exits and systemd restarts it | Automatic once the API is back |
| An instance role not in the role table | `403` on every call; the agent stops retrying | Add `<account>/metalforge-iam-node` as `self` |
| An Ingress left behind before destroy | Its ALB blocks VPC deletion | Delete Ingresses first, then destroy `data`, `eks`, `network` |

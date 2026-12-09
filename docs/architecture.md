# Architecture

```mermaid
flowchart LR
  dev([Developer]) -->|git push| ci[GitHub Actions<br/>test · scan · build]
  ci -->|OIDC, no keys| ecr[(Amazon ECR)]
  caller([Caller with an<br/>IAM role]) -->|signed request| alb[Application<br/>Load Balancer]

  subgraph vpc[VPC · 2 availability zones]
    subgraph public[Public subnets]
      alb
      nat[NAT gateway]
    end
    subgraph private[Private subnets · EKS]
      api[Inventory API<br/>2 replicas]
      jobs[Bootstrap and<br/>migrate Jobs]
    end
    subgraph db[Database subnets · no internet route]
      rds[(RDS PostgreSQL)]
      sts[STS VPC endpoint]
    end
  end

  alb --> api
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

1. Every push runs lint, 156 tests (against a real PostgreSQL), a Trivy image scan and Checkov.
   Any finding blocks the build ([decision 004](decisions.md#004--security-scans-block-the-build)).
2. On `main`, CI assumes an AWS role through OIDC and pushes the image to ECR, tagged with the commit.
3. Kustomize pins the image by digest, so the cluster runs exactly the bytes CI scanned.
4. A bootstrap Job sets up database roles (once), a migrate Job applies schema changes (every
   deploy), and API pods turn ready by themselves once the schema is in place.

## API

| Endpoint | Access | Purpose |
|---|---|---|
| `POST /servers` | write | create (201, 409 if it exists) |
| `GET /servers`, `GET /servers/{name}` | read | list, read one (404 if missing) |
| `PATCH /servers/{name}` | write | partial update |
| `DELETE /servers/{name}` | write | delete (204) |
| `GET /health` | open, in-cluster | liveness: the process answers; never checks the database |
| `GET /ready` | open, in-cluster | readiness: database reachable, login works, schema migrated |
| `GET /metrics` | open, in-cluster | Prometheus metrics |

Logs are one JSON object per line, and each request line names its caller (`role/session`).

## Infrastructure layers

Terraform in `infra/terraform/`, one directory and one state file per layer:

| Layer | Creates | Lifetime |
|---|---|---|
| `bootstrap` | S3 bucket for Terraform state | permanent |
| `ecr-oidc` | ECR repository, GitHub OIDC provider, CI push role | permanent |
| `network` | VPC, subnets, NAT gateway, S3 and STS endpoints, flow logs | per session |
| `eks` | EKS cluster, Spot node group, add-ons, KMS key, controller role | per session |
| `data` | RDS PostgreSQL, Pod Identity roles for each workload, read-only caller role | per session |

Later layers read earlier ones through remote state, so no ID is ever copied by hand.

## Failure modes

| What breaks | What happens | Recovery |
|---|---|---|
| Database down or rebooting | Requests get `503` with `Retry-After`. Pods turn unready and the ALB stops sending to them. Nothing restarts | Automatic: measured about 20 s for a reboot |
| One API pod dies | Readiness fails and the ALB routes around it; liveness restarts it | Automatic |
| A Spot node is reclaimed | Its pods move to the other node; the node group starts a replacement | Automatic (2 replicas across AZs) |
| STS unreachable | Authenticated requests get `503`; `/health` and `/ready` are unaffected | Automatic once STS answers |
| Auth settings missing | The API refuses to start, instead of running open | Set the role table, redeploy |
| A role not in the table | `403`, logged with the role name | Add one line to the role table |
| NAT gateway's AZ fails | Private subnets lose outbound internet (STS and S3 stay reachable through endpoints) | Production: one NAT per AZ |
| RDS AZ fails | Single-AZ: database down until restored from backup | Production: Multi-AZ standby |
| A fixable CVE appears in the base image | The build turns red and nothing is pushed | Bump the base image or the upgrade line |
| CI role trust mismatch | The push step fails; no image reaches ECR | Compare token claims with the trust policy |
| Terraform killed mid-apply | Resources exist that state does not know about; the lock stays | Unlock, import, verify with a plan ([results](results.md#recovering-a-terraform-apply-killed-halfway)) |
| An Ingress left behind before destroy | Its ALB blocks VPC deletion | Delete Ingresses first, then destroy `data`, `eks`, `network` |

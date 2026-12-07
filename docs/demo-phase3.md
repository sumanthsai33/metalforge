# Phase 3 demo: network, EKS, and the API behind an ALB

Commands and real output, captured 2026-12-07. All data is invented. Account ID and home IP masked
where they are not already public in the repo.

## Timings

| Step | Time |
|---|---|
| `network` apply (25 resources; NAT gateway alone 63 s) | 79 s |
| `eks` apply (22 resources; cluster 9 min 14 s, node group 2 min 9 s) | 12 min 3 s |
| `data` apply (6 resources; RDS instance) | 10 min 25 s |
| API rollout, 2 replicas, image pulled from ECR | under 10 s |
| Ingress applied to ALB hostname assigned | 6 s |
| Ingress applied to ALB serving `200` on `/health` | 135 s |
| Ingress deleted to ALB, security groups and target group gone | 61 s |

## Network (verified with the AWS CLI, not Terraform's word)

| Route table | Routes |
|---|---|
| public | local, `0.0.0.0/0` to internet gateway |
| private | local, `0.0.0.0/0` to NAT gateway, S3 prefix list to S3 gateway endpoint |
| database | local only |

Default security group: 0 inbound, 0 outbound rules. Flow log: `ACTIVE`, delivery `SUCCESS`.

## Cluster

```console
$ kubectl get nodes -L node.kubernetes.io/instance-type,eks.amazonaws.com/capacityType
NAME                                          STATUS   VERSION               INSTANCE-TYPE   CAPACITYTYPE
ip-10-20-12-6.ap-south-1.compute.internal     Ready    v1.37.1-eks-9adbfea   t3.medium       SPOT
ip-10-20-24-230.ap-south-1.compute.internal   Ready    v1.37.1-eks-9adbfea   t3.medium       SPOT
```

Both nodes are in private subnets (one per AZ) with no public IP. System pods (`aws-node`,
`kube-proxy`, `coredns`, `eks-pod-identity-agent`) all `Running`; pods get VPC addresses.

Security checks:

| Check | Result |
|---|---|
| Load Balancer Controller credentials | env has `AWS_CONTAINER_CREDENTIALS_FULL_URI`: Pod Identity, not the node role |
| IMDSv2 token request from a pod | `BLOCKED: TimeoutError` (hop limit 1) |
| API namespace | Pod Security `restricted` enforced; pods run as 10001, read-only root, no capabilities |
| Image | pinned as `tag@sha256:ce232bcd…`, the exact bytes CI scanned |
| NetworkPolicy: pod in another namespace to API pod :8000 | `BLOCKED (TimeoutError)`; same pod to `1.1.1.1:443` `CONNECTED` (control) |
| NetworkPolicy: API pod to `1.1.1.1:443` | `BLOCKED (TimeoutError)` (egress denied) |
| NetworkPolicy: ALB to API pods | both targets `healthy`, `/health` returns `{"status":"ok"}` (128 s from Ingress to serving) |
| Checkov, whole repo | Kubernetes 92/0 (2 skips), Dockerfile 48/0, Terraform 176/0 (13 skips) |
| `terraform plan` after apply, both layers | no changes |

## The API through the ALB

```console
$ curl http://<alb-hostname>/health
{"status":"ok"}
$ curl -H 'content-type: application/json' -d '{"name":"node-01","cores":4}' http://<alb-hostname>/servers
{"name":"node-01","role":"unassigned","power":"unknown","status":"new","cores":4,"memory_gib":0,"storage_gb":0}
$ curl -s -o /dev/null -w '%{http_code}\n' -H 'content-type: application/json' -d '{"name":"node-01","cores":4}' http://<alb-hostname>/servers
201
```

Target health: `10.20.3.215 ap-south-1a healthy`, `10.20.26.183 ap-south-1b healthy` (pod IPs,
`target-type: ip`). ALB security group allows port 80 from one `/32` only.

**Finding:** the second create returned `201`, not `409`. The ALB sent it to the other replica, and
each replica has its own in-memory store. With one instance (Phase 1) the answer was `409`. Shared
state needs a database: this is why the `data` layer (RDS) comes next.

## Database (RDS PostgreSQL)

Created in 10 min 25 s (6 resources). Tested from a client pod in the cluster; the password went
from Secrets Manager into a temporary Kubernetes Secret, deleted right after the test.

```console
$ psql "sslmode=require" -Atc "select version();" -c "select 'ssl=' || ssl || ' ' || version || ' ' || cipher from pg_stat_ssl where pid = pg_backend_pid();"
PostgreSQL 18.7 on aarch64-unknown-linux-gnu, compiled by aarch64-unknown-linux-gnu-gcc (GCC) 12.4.0, 64-bit
ssl=true TLSv1.3 TLS_AES_256_GCM_SHA384

$ psql "sslmode=disable" -Atc "select 1"
psql: error: connection to server at "<rds-endpoint>" (10.20.200.234), port 5432 failed: FATAL:  no pg_hba.conf entry for host "10.20.14.199", user "metalforge_admin", database "inventory", no encryption
```

| Check | Result |
|---|---|
| Endpoint address | `10.20.200.234`, in a database subnet (no internet route) |
| `PubliclyAccessible`, `StorageEncrypted` | `False`, `True` |
| Inbound rule | TCP 5432 from the EKS cluster security group only |
| TCP 5432 from the laptop | blocked |
| Password in Terraform code or state | none (`manage_master_user_password`) |

**Finding:** the first drift check after apply showed a change to `rds.force_ssl`. AWS records this
static parameter as `pending-reboot`, Terraform defaulted to `immediate`. The value was `1` on both
sides and the group was `in-sync`; declaring `apply_method = "pending-reboot"` removed the diff.

## Failure modes

| Component | If it breaks | Recovery |
|---|---|---|
| NAT gateway or its AZ | private subnets lose outbound internet (image pulls from ECR still work via the S3 endpoint for layers, but the ECR API call fails) | one NAT per AZ in production |
| A Spot node is reclaimed | its pods are rescheduled on the other node; the node group starts a replacement | 2 replicas spread over AZs; `ON_DEMAND` for demos |
| One API replica dies | readiness probe fails, the ALB stops sending to it, liveness restarts it | automatic |
| Home IP changes | `kubectl` and the ALB both refuse the new IP | update `terraform.tfvars`, apply, re-apply the Ingress |
| RDS instance or its AZ fails | single-AZ: the database is down until restored from the 1-day backups | Multi-AZ in production (standby in the other AZ) |
| Non-TLS client | refused by `rds.force_ssl` | connect with `sslmode=require` or stricter |
| Ingress left behind before `terraform destroy` | the ALB and its security groups block VPC deletion | delete Ingresses first, then `eks`, then `network` |

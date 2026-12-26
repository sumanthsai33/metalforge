# Results

Measured on the real stack in AWS `ap-south-1`, December 2026.

## Delivery and supply chain

| Measure | Result |
|---|---|
| CI pipeline, push to `main` | about 4 min (3 min 39 s to 4 min 48 s, last 3 runs on 2026-12-26): lint and 513 tests, image build, Trivy, Checkov, zizmor, push, sign, verify |
| Cost of the signed supply chain | about 68 s: SBOM 15 s, signing 11 s, provenance 5 s, verification 34 s, installing cosign 3 s |
| Fixable HIGH and CRITICAL vulnerabilities in the image | 12 before hardening, **0** after |
| Checkov over Terraform, Kubernetes, Kustomize output, Dockerfile | 0 failed; each accepted exception carries its reason in the code |
| Static AWS keys in GitHub or the repo | **0** (GitHub OIDC) |
| Container | runs as non-root `10001`, read-only root filesystem, no Linux capabilities |

### Every image on `main` is signed and verified

Each push signs the image digest with keyless cosign, attaches an SPDX SBOM and GitHub build
provenance, then verifies all three, accepting only `ci.yml` on `main` as the signer. No signing key
exists. The attestations are stored in ECR beside the image and do not count toward its
keep-10 lifecycle rule (14 entries in the repository, nothing due to expire).

Two gaps this work exposed:

| Gap | How it showed | Fix |
|---|---|---|
| Checkov had **never scanned the CI workflow**: it skips a file it cannot parse and says nothing | Its output had no workflow section at all | zizmor scans workflows. It found 3 places where the job token stayed on disk; all fixed |
| GitHub provenance is not available to a private personal repository | The provenance step failed on the first run | Repository made public, after scanning all history for secrets |

## Git is what changes the cluster, and only signed images run

Argo CD (an EKS capability) deploys from this repository; Kyverno checks every pod in the API's
namespace against the signature of `ci.yml` on `main`. Tried on the live cluster, with pods whose
security settings were otherwise valid:

| Pod image | Result |
|---|---|
| Signed by CI | **ran** |
| Unsigned image from the same ECR repository | **refused**: `the image is not signed by the CI workflow of this repository` |
| Public image from elsewhere | **refused**, same reason |

| Measure | Result |
|---|---|
| Kyverno installed by Argo CD | 87 s to healthy |
| API deployed by Argo CD: bootstrap Job, migrate Job, 2 pods | 55 s |
| `git push` to the change being in the cluster, no `kubectl` | about 37 s |
| Manual `kubectl scale` to 3 replicas | reverted to 2 in 2.5 s |

One thing only the live cluster showed: Kyverno's reports controller, which re-checks running pods,
was `OOMKilled` 4 times at the chart's 128 MiB limit. Blocking was not affected (a different
controller). At 384 MiB it stayed up.

## Building the stack

| Layer | Resources | Time |
|---|---|---|
| `network` | 28 | 85 s |
| `eks` | 22 | about 12 min (cluster 8 min 32 s) |
| `data` | 16 | about 11 min (almost all RDS) |
| `fleet` | 16 | under 1 min (the group and the load balancer; servers boot in the background) |
| Bootstrap Job, migrate Job, API pods ready | | 5 s, 10 s, 1 s |
| `platform` | 23 | about 10 min: the Argo CD capability takes 7 min 21 s, and now works first time after a 90 s wait (two earlier builds failed once while the role propagated) |
| Running cost | | about 0.34 USD an hour with the fleet and Argo CD, destroyed after each session |
| Rebuilt 2026-12-25 | 112 | about 67 min to every app synced and both servers `Ready`; 13 min to destroy |

## Servers build themselves

Two `t3.micro` servers from one launch template. cloud-init installs the agent, which reads the
machine's cores, memory and disk and registers it with its own instance role. Nobody types
anything into the inventory.

| Measure | Result |
|---|---|
| Instance launched to its record in the inventory | **51 s** (includes installing Python 3.12 and `boto3`) |
| Record created by | the instance's own role, through the internal load balancer |
| `instance_id` on the record | set by the API from the signed identity, not by the caller |

```console
node-07fc575965a7a1b6e   worker  on  deployed  cores=2  memory_gib=1  storage_gb=9  i-07fc575965a7a1b6e
```

### A server may change only its own record

Sent from inside server A, with its own instance role, against server B's record:

| Request | Result |
|---|---|
| read, edit its own record | `200`, `200` |
| list the fleet | `403` |
| read, edit, delete the other server's record | **`403`, `403`, `403`**, record unchanged |
| register a record claiming the other server's instance ID | `403` |

### Terminating a server

| Case | Record removed | Instance gone from the group | New server in service |
|---|---|---|---|
| Graceful: group scale-in, agent running | within 16 s | 39 s | at once (replacement launched when termination began) |
| Stuck agent: the lifecycle hook is never released | never | 120 s (hook timeout, then AWS proceeds) | at once |
| **Crash:** terminated from EC2, no chance to clean up | **never: record stays** | about 140 s (hook timeout) | under 16 s |

The last row was the gap: after a crash the inventory listed 3 records for 2 servers, because only
a live instance could delete its own. These are measurements of the Auto Scaling group that the
[operator has since replaced](#the-operator-replaces-dead-servers).

### A bug the tests could not see

The first two servers booted, joined the group and stayed healthy, but never registered. The agent
crashed on start: the image's own `python3` is 3.9 and the code needs 3.11 or newer
(`datetime.UTC`). Every unit test passed because they run on 3.14. The fix: cloud-init installs
Python 3.12 and the same `boto3` version the API runs. The two broken servers were replaced
through the group, which was also the first run of the stuck-agent case above.

## The operator replaces dead servers

Run on AWS on 2026-12-10 with two `Server` resources. Times start when the failure was caused.

| What was done | Noticed after | Replacement `Ready` after | Old record |
|---|---|---|---|
| Instance terminated from EC2 | 10 s | 89 s | removed |
| Instance stopped | 5 s | 83 s | removed |
| Network cut inside the instance (still "running") | 7 min 19 s | 8 min 37 s | removed |

| Other cases | Result |
|---|---|
| Two `Server` resources created | both `Ready` in 66 s |
| Operator pod deleted | same two instances afterwards, nothing new launched |
| Both `Server` resources deleted | instances and records gone in 12 s |
| Operator's role: terminate an EKS node (EC2 dry run) | `UnauthorizedOperation` |
| Operator's role: terminate its own server (EC2 dry run) | allowed |

**The hung machine is slow because EC2 is.** EC2 first reported the failed status check about
7 minutes after the network was cut, and the operator acted 4 s later. Its own 2-minute wait added
nothing, since EC2 dates the failure from when it began. Detecting this sooner needs a heartbeat
from the server itself.

**Two bugs only the cluster showed.** The operator crash-looped on first deploy: the `kopf` command
did not put the application on Python's import path, and Kopf needs a user name that uid 10001
does not have. The local test had supplied both by accident. It now runs the real image with the
real Deployment before a deploy.

## How many servers one operator can look after

`make scale-test`: the real operator image and manifest on a local Kubernetes cluster, with 2 CPUs'
worth of threads as on the EKS node. EC2 and the inventory API are fakes that answer after an
assumed 100 ms and 25 ms, so these are estimates for real AWS, not measurements of it.

| Servers | All `Ready` | Time between checks (target 15 s) | Memory | A tenth killed, all replaced |
|---|---|---|---|---|
| 50 | 18 s | 15.5 s | 79 MiB | 46 s |
| 250 | 25 s | 15.1 s | 86 MiB | 47 s |
| 500 | 32 s | 18.9 s | 94 MiB | 58 s |
| 1000 | 62 s | 37.7 s | 113 MiB | 115 s |

**One operator keeps its schedule up to about 400 servers.** Beyond that it slows down but does not
fail: no restarts at 1000. The limit is its 6 threads, each held about 0.23 s per check while it
waits on AWS and the API; CPU stayed at 0.05 of a core. Two ways past it: more threads, or one
shared listing of the fleet in place of per-server calls. Neither is done yet.

## Alerts, tested before deployment

`promtool` run against the generated rules with simulated metrics, one sample a minute.

| Simulated | Result |
|---|---|
| Every API request fails, after 2 healthy hours | page after 4 min |
| One request in a thousand fails, for 10 hours | no alert |
| `/ready` fails while `/servers` works | no alert |
| Every replacement within 3 minutes | no alert |
| One replacement runs over 3 minutes | page after 1 min |

The last row is a limit of burn-rate alerts on rare events: with so few replacements, one late one
is a 100% error rate. For a fleet this small that is acceptable, since someone should look.

## Game day: the platform broken on purpose

`make game-day` on AWS, with signed traffic running. Times start when the failure was caused; alert
times are when Alertmanager had the alert.

**First run, 2026-12-11.** 11 emails sent through SNS, none failed.

| Failure | Alerts | Recovered | As expected |
|---|---|---|---|
| API pod deleted | none, as intended | 7 s | yes |
| Server instance terminated | none, as intended | 88 s | yes |
| Server dies after every replacement | gave up 143 s, slow replacement 165 s | 238 s | yes |
| Node's kubelet stopped for 5 min | node not ready and replica down, 200 s | 363 s | yes |
| Database stopped for 20 min | replica down 164 s; **API error alert never** | about 5 min after the restart | **no** |

It found two weaknesses:

| Weakness | What happened | Fix |
|---|---|---|
| **The API error alert could not see a total outage** | With the database down both pods turn unready, so the load balancer answers `503` itself (2,314 of them, against 652 successes in that run) and the API never counts them. The availability SLO would record nothing. The `promtool` tests passed because they supplied error counts that this outage does not produce | A probe asks the API through its Service every 15 s, and a second availability promise counts failed probes |
| **One Kyverno pod could stop the API from healing** | It was on the stopped node. Its check fails closed, so no replacement pod could be created, and retries then backed off: the API ran on one pod for about 11 min | 3 admission replicas |

**Rerun after the fixes, 2026-12-16** (a fresh stack, 3 tests):

| Failure | Alerts | Recovered | As expected |
|---|---|---|---|
| Server instance terminated | none, as intended | 89 s | yes |
| Node's kubelet stopped for 5 min | node not ready, 205 s | 317 s | yes |
| Database stopped | **`InventoryApiUnreachable` page 124 s**, API error ticket 53 s, replica down 164 s | first back at 526 s (see below) | yes |

- **The availability alert now fires** at 124 s, ahead of the replica alert. Clients got 777 `503`s
  against 421 successes in that run; 7 emails sent, none failed.
- **The database came back twice.** RDS reported `started`, then shut down and restarted about 8 s
  later while it applied its monitoring settings, a second outage of about 2 min. Recovery to a
  stable database took nearer 10 min than the 526 s at which it first answered.
- **Not repeated:** the exact Kyverno case, an API pod to replace while a replica is down. The node
  stopped held a Kyverno replica but no API pod, and the API was unaffected. The first test above
  only shows 3 replicas running and one lost without effect.
- **A real Spot reclaim** replaced a node before these tests started; EKS launched a new one and
  Prometheus and Alertmanager restarted on it.

## The agent's diagnoses are graded

`python -m agent.eval` runs the agent loop on 20 saved incidents and compares each answer with the
expected fix and target. The incidents are hand-written from the game-day failures: five clean ones,
then harder ones (a symptom alert that hides the real cause, a red herring, two failures at once,
quiet cases, missing evidence). The no-LLM baseline reads the alerts, searches the runbooks and maps
the best runbook to a fix, with no judgment, so it is the floor a model has to beat.

| | Baseline |
|---|---|
| Right fix and target | **12 of 20 (60%)** |
| Right runbook | 14 of 20 |
| Changed something where the right answer was to leave it | 1 |
| On the five clean incidents | 5 of 5 |

It fails where reading the alert is not enough: the page alert names a symptom, not the cause
(the operator is down because its node was lost; a server gave up because the database was down),
a database that is only rebooting, and evidence it cannot weigh. CI fails the build if the baseline
drops below 60%. That gate tests the runbooks, search, tools and loop, not a model's judgment.

## The agent on the live stack

Run against the real platform with its own read-only role (2026-12-25).

**What it cannot do.** Every attempt made as the agent, with dry-runs or IAM simulation so nothing
could change even if a barrier were missing:

| Attempt | Result |
|---|---|
| Inventory API: `GET /servers` | `200` |
| Inventory API: `POST /servers`, `DELETE /servers/<id>` | **`403`, `403`** |
| EC2: terminate, stop, run an instance | **`UnauthorizedOperation`** (all three) |
| RDS: stop, reboot | **denied** |
| Kubernetes: approve a fix (annotate), delete a pod, scale the operator | **forbidden** |
| Kubernetes: read a secret, exec into a pod, anything at all | **no** |

**Three live diagnoses.**

| Incident | Proposal | Time | Note |
|---|---|---|---|
| Healthy stack | `none` | 4.3 s | 1 tool call |
| Database stopped (page after 82 s) | `start_database` | 6.2 s | right, but reached from the alert alone; it did not check `database_status` |
| Operator gave up on a server | `retry_server web-2` | 3.3 s | picked the right alert out of four firing |

The database outage: the API answered `503`, never `500`, and served again 210 s after the start call.

**The demo, end to end.** One server's machine killed on every replacement, timed by the demo script:

| Since start | |
|---|---|
| 115 s | the operator gives up after 3 replacements in 30 minutes |
| 142 s | `ServerGivenUp` pages; the agent proposes `retry_server web-1` |
| 147 s | a person approves |
| 254 s | web-1 `Ready` on a new machine, **108 s after the approval** |
| 264 s | an unsigned image is refused by Kyverno |

**Found only on the live stack.** None of these could show in the 494 offline tests:

| What happened | Cause | Fix |
|---|---|---|
| An approved fix was never carried out | the cluster ran an image from 11 Dec, older than the approval code (18 Dec): the image pin in Git had not followed the code | pin moved to the current signed image; the retry then ran in 7 s. `make pin-check`, replayed on that day's commit, names the 4 changed files the pinned image lacked, the approval code among them |
| Approving asked the agent again, and it answered differently | `agent.approve` ran its own investigation; a new page had fired since the proposal was read, so it proposed `escalate` and nothing was approved | `agent.run --save` keeps the proposal a person reads, and `agent.approve --proposal` approves exactly that one |
| The agent crashed on its first live run | its role could not list nodes, and one failing tool ended the whole investigation | read access to nodes; a failed tool is now reported and a fix that needs its data becomes `escalate` (3 tests) |
| The agent answered `escalate` for a server the operator gave up on | two pages fired, and list order picked "replacement slow" over "given up" | "given up" outranks the alert it causes (1 test) |
| A brand-new stack paged with nothing wrong | the probe ran 2 min before the API was ready: 3 of 52 failed, and a fresh Prometheus holds only those minutes, so the page would last about 25 min and the ticket about 2.5 h | fixed: the SLO counts the probe only from the API's first answer on; a promtool case replays the start-up and stays silent, and an outage right after it still pages |
| One replacement was noticed only after 76 s | a pass hit a `503` from the API while deleting a record, and Kopf waits 60 s after any error, four normal 15 s ticks | a failed pass is retried at the next 15 s tick (1 test) |
| The documented agent kube context replaced the admin one | both contexts shared one user entry | `--user-alias` in deploy.md |

## Servers harden themselves

An Ansible role applied at boot by each server after it registers
([decision 016](decisions.md#016--servers-harden-themselves-at-boot)). Measured on running servers:

| Measure | Before | After |
|---|---|---|
| Registration agent, `systemd-analyze security` exposure | 9.6 UNSAFE | **1.5 OK** |
| Lynis hardening index (3.1.7) | 68 | **75** |
| Lynis suggestions | 36 | 21 |
| Replacement, terminate → `Ready` | 88 s | 89 s |
| Role applied twice in an Amazon Linux 2023 container | 10 changes | 0 changes |

The Lynis gain is modest because Amazon Linux 2023 starts well configured. The baseline was a plain
instance of the same image, launched for the measurement and terminated.

**A bug only a real server showed.** The sandbox included `ProcSubset=pid`, which hides
`/proc/meminfo`; the agent reads it, so its restart failed. The server stayed registered because
registration runs before hardening, which is why that order was chosen. The line was removed, proved
on the live server (agent active, registered with `200`), and a test now guards it. A container
test could not have found it.

**The database password** lives in Secrets Manager, owned by RDS, with automatic rotation on
(every 7 days; checked, next rotation 2026-12-23). Only the bootstrap Job's role can read it.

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

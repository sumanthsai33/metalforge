# Running and deploying

## Local

Needs Python 3.14, `make` and Docker (the tests start a throwaway PostgreSQL). `make` on its own
lists every command.

```bash
make setup           # virtualenv and dependencies
make test            # 511 tests
make lint
make slo-rules       # regenerate alert rules after editing k8s/slo/slos.yaml
make run             # the API on :8000, in memory, without authentication
```

The AI agent runs locally on saved incidents, with no AWS needed:

```bash
.venv/bin/python -m agent.eval                              # accuracy over 20 incidents
.venv/bin/python -m agent.run --incident database-stopped   # the agent's proposal
.venv/bin/python -m agent.approve --incident server-gives-up   # a rehearsal of approving a fix
```

Run the API with in-memory storage. It refuses to start without auth settings, so local runs opt
out explicitly:

```bash
curl -H 'content-type: application/json' -d '{"name":"node-01","cores":4}' localhost:8000/servers
```

With PostgreSQL: start one, apply the migrations (never at app startup), then run as above.

```bash
docker run -d --name mf-pg -e POSTGRES_USER=metalforge -e POSTGRES_PASSWORD=localdev \
  -e POSTGRES_DB=inventory -p 127.0.0.1:5432:5432 postgres:18-alpine
export METALFORGE_DATABASE_URL=postgresql+psycopg://metalforge:localdev@127.0.0.1:5432/inventory
.venv/bin/alembic upgrade head
```

Container: `docker build -t metalforge-api:dev . && docker run --rm -p 8000:8000 -e METALFORGE_AUTH_DISABLED=true metalforge-api:dev`.
Interactive API docs at `http://localhost:8000/docs`.

## AWS

Sign in with IAM Identity Center; no access keys are used anywhere.

```bash
aws sso login --profile metalforge
```

`bootstrap` and `ecr-oidc` are applied once and stay. The other layers are built for a
session and destroyed after it: **they are billed by the hour** (about 0.34 USD an hour together).

The `eks` layer needs a git-ignored `infra/terraform/eks/terraform.tfvars`:

```hcl
public_access_cidrs = ["<your IP>/32"]
```

The `platform` layer needs one too (below). Then one command builds everything. Terraform shows
each layer's plan and waits for `yes` before changing anything.

```bash
make up
```

It applies `network`, `eks`, `data` and `fleet`, connects `kubectl`, installs the AWS Load Balancer
Controller, applies `platform` and hands the cluster to Argo CD (`make deploy`). From then on a merge
to `main` is the deployment.

The `platform` layer prepares what Git cannot hold (the namespaces and the ConfigMaps with the
database address and the role table), creates Argo CD and gives Kyverno and the server operator
their AWS roles. It needs a git-ignored `infra/terraform/platform/terraform.tfvars`:

```hcl
argocd_admin_user = "<your Identity Center user name>"
```

The image is pinned in `images:` in the `kustomization.yaml` of `k8s/inventory-api` and
`k8s/operator`. On each sync Argo CD runs the bootstrap Job, then the migration Job, then updates
the API.

After a change to code that goes into the image merges, and CI's push job on `main` is green:

```bash
make pin          # writes the tag and digest of the image CI built for the latest main commit
git switch -c pin-image && git commit -am "chore: pin the image built from main" && git push
```

`make deploy` runs `make pin-check` first and refuses a pin older than the code (decision 020).

## Servers

```bash
kubectl -n fleet get servers          # PHASE goes Provisioning -> Ready
```

To add or remove a machine, add or remove a file in `k8s/servers/` and merge.

## Monitoring

Alerts are published to an SNS topic in the permanent `ecr-oidc` layer. For email, put your address
in a git-ignored `infra/terraform/ecr-oidc/terraform.tfvars`, apply that layer once, then click the
confirmation link AWS sends:

```hcl
alert_email = "you@example.com"
```

`make deploy` installs Prometheus, Alertmanager, Grafana, Loki and Alloy through Argo CD. Nothing is
published to the internet; `make ui` opens them on localhost.

## Hardening

Every server hardens itself after it registers: cloud-init installs `ansible-core` and runs
`ansible-pull` against `ansible/hardening.yml` in this repository. `make lint` and `make test`
check the role, the latter by applying it twice inside an Amazon Linux 2023 container. Open a
session on a server through SSM Session Manager (there is no SSH):

```bash
aws ssm start-session --target <instance-id> --profile metalforge
```

## Game day

With the stack up, `make game-day` sends signed traffic, then deletes an API pod, terminates a
server, keeps terminating another, stops a node's kubelet and stops the database, and times which
alerts reach Alertmanager. It asks before it starts and undoes each failure itself.
`python -m gameday.run --only database` repeats a single failure.

## The agent on the real platform

With the stack up, the agent looks at it through its own read-only role, not yours. Once, add a
profile that assumes the role (replace `<account-id>`) and a kube context for it:

```ini
# ~/.aws/config
[profile metalforge-agent]
role_arn = arn:aws:iam::<account-id>:role/metalforge-iam-agent
source_profile = metalforge
region = ap-south-1
```

```bash
aws eks update-kubeconfig --name metalforge-eks-main --profile metalforge-agent --alias metalforge-agent \
  --user-alias metalforge-agent   # its own user: without it, your admin context is overwritten
.venv/bin/python -m agent.run --live --save proposal.json    # investigate, print and save a proposal
.venv/bin/python -m agent.approve --live --proposal proposal.json --context metalforge-eks-main
.venv/bin/python -m agent.record my-incident                  # save what it sees as an incident
.venv/bin/python -m agent.eval                                # accuracy over the saved incidents
```

`agent.approve` asks before it changes anything and uses your own context (the one `make up`
created), never the agent's. With `--proposal` it approves the proposal you read, without a second
investigation. It sets an annotation on the Server; the operator does the rest.

## Call the API

Every `/servers` call needs a header built from AWS credentials you already have. It is valid for
60 seconds and contains no secret:

```bash
ALB=$(kubectl -n inventory get ingress inventory-api -o jsonpath='{.status.loadBalancer.ingress[0].hostname}')
curl -H "Authorization: $(.venv/bin/python -m app.signing --profile metalforge \
       --region ap-south-1 --audience metalforge-inventory-api)" http://$ALB/servers
```

`401`: no header, or the signature is not accepted. `403`: the role is known but not allowed.

## Tear down

```bash
make down
```

**Servers go first**, because only the operator can remove their instances. `make down` deletes the
`servers` Argo CD application (so they are not recreated), deletes the `Server` resources, and stops
if EC2 still has a server instance or cannot be asked. Then it removes the other applications and
the Ingress, whose load balancer would block deleting the VPC, and destroys the five session layers,
each after its own `yes`.

Afterwards confirm in AWS, not only in Terraform, that no cluster, instance, NAT gateway, load
balancer, VPC endpoint or database is left.

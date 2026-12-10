# Running and deploying

## Local

Needs Python 3.14 and Docker (the tests start a throwaway PostgreSQL).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                                   # 244 tests, about 8 s
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Run the API with in-memory storage. It refuses to start without auth settings, so local runs opt
out explicitly:

```bash
METALFORGE_AUTH_DISABLED=true .venv/bin/uvicorn app.main:app --port 8000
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

Build in order, reviewing each plan before applying it:

```bash
for layer in network eks data fleet; do
  terraform -chdir=infra/terraform/$layer init
  terraform -chdir=infra/terraform/$layer plan -out=tfplan
  terraform -chdir=infra/terraform/$layer apply tfplan
done
```

Then connect `kubectl` and install the AWS Load Balancer Controller:

```bash
aws eks update-kubeconfig --name metalforge-eks-main --region ap-south-1 --profile metalforge
helm repo add eks https://aws.github.io/eks-charts
helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller --version 3.7.1 \
  -n kube-system --set clusterName=metalforge-eks-main --set region=ap-south-1 \
  --set vpcId=$(terraform -chdir=infra/terraform/eks output -raw vpc_id) \
  --set serviceAccount.name=aws-load-balancer-controller
```

## Deploy the API

Argo CD deploys from Git. The `platform` layer prepares what Git cannot hold (the namespace and the
ConfigMaps with the database address and the role table), creates Argo CD and gives Kyverno and the
server operator their AWS roles. It needs a git-ignored `infra/terraform/platform/terraform.tfvars`:

```hcl
argocd_admin_user = "<your Identity Center user name>"
```

```bash
terraform -chdir=infra/terraform/platform init
terraform -chdir=infra/terraform/platform plan -out=tfplan
terraform -chdir=infra/terraform/platform apply tfplan

# Once per cluster. After this, a merge to main is the deployment.
kubectl apply -f k8s/argocd/kyverno.yaml
kubectl apply -f k8s/argocd/policies.yaml
kubectl apply -f k8s/argocd/inventory-api.yaml

# Two objects whose values change on every rebuild, applied by hand.
TARGET_GROUP_ARN=$(terraform -chdir=infra/terraform/fleet output -raw target_group_arn) \
  envsubst < k8s/inventory-api/targetgroupbinding.yaml | kubectl apply -f -
ALLOWED_CIDR="$(curl -s https://checkip.amazonaws.com)/32" \
  envsubst < k8s/inventory-api/ingress.yaml | kubectl apply -f -
```

The image is pinned in one place, `images:` in `k8s/inventory-api/kustomization.yaml`. On each sync
Argo CD runs the bootstrap Job, then the migration Job, then updates the API.

## Servers

```bash
kubectl apply -f k8s/argocd/operator.yaml
kubectl apply -f k8s/argocd/servers.yaml
kubectl -n fleet get servers          # PHASE goes Provisioning -> Ready
```

To add or remove a machine, add or remove a file in `k8s/servers/` and merge.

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

**Servers first.** Only the operator can remove their instances, so this must finish while the
cluster and the API are still running. Deleting the Argo CD application first stops it from
recreating them.

```bash
kubectl -n argocd delete application servers
kubectl -n fleet delete servers --all --timeout=5m   # waits until the instances are terminated
aws ec2 describe-instances --profile metalforge --region ap-south-1 \
  --filters Name=tag-key,Values=metalforge-server-uid Name=instance-state-name,Values=pending,running,stopping,stopped \
  --query 'Reservations[].Instances[].InstanceId'      # must print []
```

Then the Ingress, whose load balancer would block deleting the VPC, and the layers:

```bash
kubectl -n argocd delete application operator inventory-api policies kyverno
kubectl -n inventory delete ingress/inventory-api targetgroupbinding/inventory-api-internal
terraform -chdir=infra/terraform/platform destroy
for layer in fleet data eks network; do
  terraform -chdir=infra/terraform/$layer plan -destroy -out=tfplan
  terraform -chdir=infra/terraform/$layer apply tfplan
done
```

Then confirm in AWS, not only in Terraform, that no cluster, instance, NAT gateway, load balancer,
VPC endpoint or database is left.

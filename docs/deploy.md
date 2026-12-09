# Running and deploying

## Local

Needs Python 3.14 and Docker (the tests start a throwaway PostgreSQL).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                                   # 200 tests, about 8 s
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
session and destroyed after it: **they are billed by the hour** (about 0.30 USD an hour together).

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

The image is chosen in one place per bundle: `images:` in both `kustomization.yaml` files (the tag
and digest CI pushed).

```bash
# 1. Per-environment settings (git-ignored, no secrets). Each .example file shows the commands.
cp k8s/inventory-api/db.env.example   k8s/inventory-api/db.env     # database host and name
cp k8s/inventory-api/auth.env.example k8s/inventory-api/auth.env   # which IAM roles may call

# 2. The API. Pods start but stay unready until steps 3 and 4 have run.
kubectl apply -k k8s/inventory-api

# 3. Once per database: roles and schema (everything in jobs/ except migrate).
kubectl apply -k k8s/inventory-api/jobs -l 'job!=migrate'
kubectl -n inventory wait --for=condition=complete job/db-bootstrap --timeout=180s

# 4. Every deploy: migrations. The API pods turn ready by themselves.
kubectl apply -k k8s/inventory-api/jobs
kubectl -n inventory wait --for=condition=complete job/migrate --timeout=180s

# 5. Let the load balancer controller fill the internal ALB's target group with the API pods
#    (apply the fleet layer first: it creates the target group).
TARGET_GROUP_ARN=$(terraform -chdir=infra/terraform/fleet output -raw target_group_arn) \
  envsubst < k8s/inventory-api/targetgroupbinding.yaml | kubectl apply -f -

# 6. Public entry point, open to your IP only.
ALLOWED_CIDR="$(curl -s https://checkip.amazonaws.com)/32" \
  envsubst < k8s/inventory-api/ingress.yaml | kubectl apply -f -
```

Jobs cannot be changed once created: to run one again, `kubectl -n inventory delete job migrate`
and apply again.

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

Delete the Ingress first: its load balancer would block deleting the VPC.

```bash
kubectl -n inventory delete ingress inventory-api targetgroupbinding inventory-api-internal
for layer in fleet data eks network; do
  terraform -chdir=infra/terraform/$layer plan -destroy -out=tfplan
  terraform -chdir=infra/terraform/$layer apply tfplan
done
```

Then confirm in AWS, not only in Terraform, that no cluster, instance, NAT gateway, load balancer,
VPC endpoint or database is left.

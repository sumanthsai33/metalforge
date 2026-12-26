# Design decisions

The choices an interviewer is likely to ask about: what was chosen, what it beat, and what it
costs. Code comments refer to these by number.

| # | Decision | Chosen over |
|---|---|---|
| [001](#001--storage-behind-an-interface) | Storage behind a repository interface | Database calls inside the routes |
| [002](#002--terraform-state-in-s3-with-native-locking) | Terraform state in S3, native locking | DynamoDB lock table, local state |
| [003](#003--keyless-ci-with-github-oidc) | CI pushes to ECR through GitHub OIDC | An IAM user's access key in GitHub secrets |
| [004](#004--security-scans-block-the-build) | Trivy and Checkov block the build | Reports nobody reads |
| [005](#005--network-three-subnet-tiers-one-nat) | Three subnet tiers, one NAT gateway | The community VPC module, NAT per AZ |
| [006](#006--eks-with-spot-nodes-access-entries-and-pod-identity) | EKS, Spot nodes, access entries, Pod Identity | Auto Mode, `aws-auth`, IRSA |
| [007](#007--rds-postgresql-single-small-instance) | RDS PostgreSQL, one small instance | Aurora Serverless, PostgreSQL in the cluster |
| [008](#008--migrations-as-a-job-readiness-that-checks-the-schema) | Migrations as a Job; readiness checks the schema | Migrations at startup or in an init container |
| [009](#009--database-roles-and-iam-login) | Three database roles, IAM token login | One shared user with a password |
| [010](#010--api-authentication-by-aws-iam-role) | API callers authenticated by their IAM role | API keys, mTLS |
| [011](#011--a-server-may-change-only-its-own-record) | A server may change only its own record | A shared write role for all servers |
| [012](#012--an-internal-load-balancer-for-the-servers) | An internal load balancer for the servers | Allowing the NAT's public IP |
| [013](#013--keyless-image-signing) | Keyless cosign signing in CI | A cosign key pair or a KMS key |
| [014](#014--terraform-owns-the-per-environment-settings-argo-cd-the-rest) | Terraform owns per-environment settings, Argo CD the rest | Committing the values to Git |
| [015](#015--an-operator-owns-the-servers) | A Kubernetes operator launches and replaces servers | An Auto Scaling group |
| [016](#016--servers-harden-themselves-at-boot) | Each server runs `ansible-pull` at boot | Pushing playbooks from a controller over SSM |
| [017](#017--the-agent-can-look-and-can-only-propose-from-a-menu) | The AI agent can only look, and proposes one of six named fixes | A shell or kubectl behind a prompt that says "ask first" |
| [018](#018--a-person-approves-and-the-operator-acts-through-one-annotation) | A person approves; the operator acts through one annotation | An approval queue in the API, or the agent acting after a yes |
| [019](#019--the-agent-is-graded-on-saved-incidents-and-ci-gates-on-a-baseline) | Saved incidents graded in CI against a no-LLM baseline | Calling a model on every pull request |
| [020](#020--a-stale-image-pin-is-caught-and-updated-by-one-command) | A stale image pin is caught, and updated by one command | A bot that opens the pin pull request |

---

## 001 · Storage behind an interface

**Problem:** the first API had to work before a database existed.
**Chosen:** routes depend on a `ServerRepository` interface; an in-memory store came first.
**Result:** PostgreSQL was added later without changing a single route, and every API test runs
against both stores.
**Cost:** a little more code up front.

## 002 · Terraform state in S3 with native locking

**Problem:** state must never live on a laptop, yet the bucket must exist before it can hold state.
**Chosen:** a `bootstrap` layer creates the bucket (versioned, encrypted, TLS-only), then moves its
own state into it. Locking uses S3's native lock file (`use_lockfile`), not a DynamoDB table.
**Cost:** state was local for about a minute during bootstrap. Backend blocks cannot use variables,
so the bucket name is written out. The bucket has `prevent_destroy`, so tearing it down is deliberate.

## 003 · Keyless CI with GitHub OIDC

**Problem:** CI must push images to ECR, and the project allows no static AWS keys.
**Chosen:** GitHub issues a short-lived token per run; AWS exchanges it for temporary credentials.
The role trusts only `main` of this exact repository (pinned by GitHub's numeric owner and repo IDs,
so a recreated repo with the same name cannot use it) and may push to one repository only.
**Over:** an access key in GitHub secrets, which never expires and must be rotated by hand.
**Cost:** the push cannot be tested from a feature branch. Images are tagged with the commit SHA and
tags are immutable, so a half-failed push cannot reuse its tag.

## 004 · Security scans block the build

**Problem:** the first image carried 12 HIGH vulnerabilities that all had fixes.
**Chosen:** Trivy fails the build on HIGH or CRITICAL findings that have a fix; Checkov scans
Terraform, Kubernetes (including the rendered Kustomize output) and the Dockerfile; zizmor scans
the CI workflow, which Checkov cannot parse and skips without saying so. pip was removed from the image, and six Debian packages are upgraded until the base image catches
up. Every accepted Checkov exception sits next to the code with its reason.
**Result:** fixable HIGH and CRITICAL findings went from 12 to 0.
**Cost:** a new fixable CVE in the base image turns unrelated builds red until it is handled.
Checkov is pinned by hand (the GitHub Action bundled an old version that reported false failures).

## 005 · Network: three subnet tiers, one NAT

**Problem:** EKS, RDS and a load balancer need a VPC that is cheap to build and destroy every session.
**Chosen:** hand-written Terraform (about 200 lines, all visible to reviewers and scanners). Two AZs,
each with a public `/24` (ALB, NAT), a private `/20` (nodes and pods: every pod takes a VPC IP) and a
database `/24` with no route to the internet. One NAT gateway, a free S3 endpoint so image layers
skip NAT charges, flow logs, and a default security group with no rules.
**Over:** the community VPC module, which is the usual production choice but far more code to explain.
**Cost:** if the NAT's AZ fails, the other AZ loses outbound internet too. Production runs one NAT per AZ.

## 006 · EKS with Spot nodes, access entries and Pod Identity

**Chosen:**
- Managed node group of 2 Spot `t3a.medium` nodes, about 0.03 USD an hour for both.
- Access entries only, with no implicit admin for whoever created the cluster.
- Pods get AWS credentials through Pod Identity. IMDSv2 with hop limit 1 stops them borrowing the
  node's role.
- Secrets encrypted with KMS, all control-plane logs on, and the public endpoint limited to one IP.
- NetworkPolicy enforced: namespaces are default-deny.
- Images deployed by digest. No CPU limits (they throttle), memory limits set.

**Over:** Auto Mode (a per-node fee, and it hides the parts worth knowing), `aws-auth` (deprecated in
practice), IRSA (an OIDC provider per cluster).
**Cost:** Spot nodes can be reclaimed with two minutes' notice. The public endpoint stays until
private access (Client VPN) is built. A changed home IP locks `kubectl` out until updated.

## 007 · RDS PostgreSQL, single small instance

**Problem:** two API replicas each kept their own memory: both answered `201` to the same create.
**Chosen:** RDS PostgreSQL 18 on `db.t4g.micro` (about 0.02 USD an hour), encrypted, in the
database subnets, TLS enforced, reachable only from the cluster. RDS generates the master password
into Secrets Manager, so it never appears in code or Terraform state.
**Over:** Aurora Serverless (dearer per unit, more moving parts), PostgreSQL inside the cluster
(backups and storage become our problem, and data dies with the cluster).
**Cost:** single-AZ, 1-day backups, no deletion protection: right for a database rebuilt each
session, wrong for real data. Production: Multi-AZ.

## 008 · Migrations as a Job, readiness that checks the schema

**Chosen:**
- SQLAlchemy Core with Alembic migrations. A test fails if the code and the migrations ever differ.
- Migrations run **once, as a Kubernetes Job**, never at app startup and never in an init container:
  pods starting together would race on the same `ALTER TABLE`. Future changes follow
  expand-contract, so no rollout needs downtime.
- Duplicates are stopped by the primary key, not by check-then-insert, so two replicas cannot both win.
- `/health` (liveness) never touches the database. `/ready` (readiness) does a query against the
  table, so a pod takes traffic only when the login works and the migration has run.
- While the database is down, requests get `503` with `Retry-After` (found in a reboot test, where
  they had been getting `500`). A missing table stays `500`, because that is a bug, not an outage.

**Cost:** synchronous access holds one thread per query; async is the next step if load demands it.

## 009 · Database roles and IAM login

**Problem:** with one shared user and a password, a compromised pod could drop every table, and the
password would have to be copied into the cluster and rotated by hand.
**Chosen:** three roles, each with one job.
- `inventory_owner` cannot log in and owns the schema.
- `inventory_migrator` changes the schema, acting as the owner.
- `inventory_app` can only read and write rows.

A bootstrap Job creates them, and it is the only component that ever reads the master password. The
API and the migrations log in with **15-minute IAM tokens** through Pod Identity, each role allowed
to connect as its own user only. TLS checks the server certificate (`verify-full`).
**Cost:** the image grew by about 58 MB (boto3). IAM login is rate-limited at about 200 new
connections a second, far above what a pool of 5 per pod needs.

## 010 · API authentication by AWS IAM role

**Problem:** servers, a controller and a read-only AI agent will call the API. The API must know
who is calling, and the agent must be unable to change anything, enforced by the API and not by a
prompt.
**Chosen:** callers sign an `sts:GetCallerIdentity` request with credentials they already have
(an SSO login, an instance profile, a pod's role) and send it as the token. The API checks every
field, forwards it to STS, and maps the answer to a role table of `read` or `write`.
- Nothing is stored anywhere: no API keys, no shared secrets.
- Signatures expire after 60 seconds and are bound to this API by a signed audience header.
- The API **refuses to start** without auth settings, so a missing variable cannot leave it open.
- STS is reached through a private VPC endpoint: the API pods may not use the internet at all.
- Only `/servers` is published on the load balancer; `/metrics` and `/docs` stay inside the cluster.

**Over:** API keys (static secrets to leak and rotate), mTLS (a private CA costs about 400 USD a month).
**Cost:** about 24 ms per request for the STS round trip. The STS endpoint adds about 0.026 USD an
hour. Callers need a small signing helper (`python -m app.signing`).

## 011 · A server may change only its own record

**Problem:** every server will call the API to register itself. If one could edit or delete another's
record, one compromised machine could corrupt the whole inventory.
**Chosen:** servers get a third role scope, `self`. The API takes the caller's EC2 instance ID from
the signed identity (the session name of an instance role, set by AWS) and stores it on the record
it creates. A `self` caller may read, change or delete only the record carrying its own ID.
- The ID never comes from the request body, and the field cannot be updated afterwards.
- The check is part of the SQL (`UPDATE … WHERE name = … AND instance_id = …`), so two requests
  cannot race past it. A record that is not yours is `403`, one that does not exist is `404`.
- A `self` role used by a person (a session name that is not an instance ID) gets nothing.
- Servers cannot list the fleet; only `read` and `write` roles can.

**Over:** one write role shared by all servers (a single stolen instance role could rewrite the
inventory), and an ID in the record's name (it would tie the name to AWS and block friendly names).
**Cost:** one more column (`instance_id`, added in an expand-only migration so the running API was
never affected) and a unique index. A crashed instance still leaves a stale record, because only a
live instance can delete its own; the operator closes that gap by comparing the inventory with EC2.

## 012 · An internal load balancer for the servers

**Problem:** servers must reach the inventory API, but the public ALB accepts only the developer's
IP, and the servers' NAT address changes on every rebuild, so an allowlist would break each time.
**Chosen:** a second, internal ALB that exists only inside the VPC, and only the servers' security
group may use it. Terraform owns it, so the launch template can hold its address; a
`TargetGroupBinding` lets the load balancer controller register the API pods.
- The API pods accept it through one extra security group rule, and the existing NetworkPolicy
  already allows the subnets it sits in.
- The public ALB stays for the developer until Client VPN replaces it.

**Over:** allowing the NAT's public IP on the public ALB (free, but the allowlist breaks every
rebuild and server traffic would leave the VPC and come back), and a Lambda or a controller that
looks the address up at boot (more parts for the same result).
**Cost:** about 0.025 USD an hour. The listener is plain HTTP: every request carries a signature
valid for 60 seconds for this API only, so a captured one cannot be replayed later, but the
content is unencrypted inside the VPC. TLS comes with Client VPN.

## 013 · Keyless image signing

**Problem:** a tag or a registry permission does not prove where an image came from. The cluster
needs a way to tell an image built by this pipeline from any other image in the repository.
**Chosen:** CI signs each image digest with cosign using its own GitHub OIDC identity, attaches an
SBOM and GitHub build provenance, and verifies all three before the run passes. Sigstore issues a
certificate that lives for minutes, so a verifier checks *who* signed (this repository's `ci.yml`
on `main`) instead of holding a public key.
- No signing key exists to store, rotate or leak.
- Everything refers to the digest, never to a tag.

**Over:** a cosign key pair or an AWS KMS key (a long-lived secret or about 1 USD a month, and
rotation to run), and provenance written by our own script (weaker evidence than GitHub's).
**Cost:** about 68 s per push. Publishing depends on Sigstore and GitHub being up. Each signature is
recorded in a public log that cannot be edited, with the repository name, commit and registry
address (which includes the AWS account ID). GitHub provenance required a public repository.

## 014 · Terraform owns the per-environment settings, Argo CD the rest

**Problem:** Argo CD deploys only what is in Git, but the database address, its secret's name and the
role table's account and role names exist only after Terraform runs, and some change on every rebuild.
**Chosen:** a `platform` Terraform layer creates the namespace and the two ConfigMaps from the other
layers' outputs, and installs Argo CD. Everything that does not depend on the environment (the API,
its Jobs, NetworkPolicies, Kyverno and its policy) comes from Git, and manual changes are reverted.
- The role table, who may call the API, is still reviewed in Git: it is Terraform code.
- No hand-written `.env` files, and no commit needed after a rebuild.

**Over:** committing the values to Git (a commit after every rebuild, and the database address in a
public repository), and a secrets operator (another component for values that are not secrets).
**Cost:** the two ConfigMaps are outside GitOps: Argo CD does not revert a manual edit to them; the
next `terraform apply` does. The Ingress and the TargetGroupBinding are still applied by hand.

## 015 · An operator owns the servers

**Problem:** the Auto Scaling group replaced a dead instance, but knew nothing about the inventory:
the dead server's record stayed, because only a live server could delete its own. And a group of
identical, interchangeable instances is not how a fleet of named machines behaves.
**Chosen:** each machine is a `Server` resource in Git, and an operator (Python, Kopf) compares it
with EC2 and the inventory, launching and replacing instances itself.
- One owner for the whole life of a server: launch, health, record removal, replacement.
- The decision is a pure function, tested without AWS or a cluster.
- It stops after 3 replacements in 30 minutes, and replaces nothing when it cannot see the API.

**Over:** keeping the group and adding a cleanup Lambda on its events (two sources of truth, and no
say in when to stop replacing), and Cluster API or Crossplane (they hide the reconciliation loop
this project is meant to show).
**Cost:** code to own that AWS ran before. Nothing replaces servers while the operator is down, and
it cannot run without the cluster. Tearing down means deleting the servers first.


---

## 016 · Servers harden themselves at boot

**Problem:** the operator replaces servers at any hour, so hardening that someone has to run
afterwards would leave every replacement unhardened until they did.
**Chosen:** cloud-init runs `ansible-pull` on the server, right after it registers, against
`ansible/hardening.yml` in this repository.
- No controller, no inventory and no SSH: a replacement hardens itself with the rest of its boot.
- It runs after registration, so it cannot slow the 3-minute replacement promise.
- Only `ansible.builtin` modules, since the Ansible that Amazon Linux ships has no collections.

**Over:** pushing the playbook from a laptop or CI over SSM Session Manager (replacements stay
unhardened until the next run, and the controller needs its own access to every server), and baking
the settings into a custom image (a pipeline to build and rotate images for twenty lines of config).
**Cost:** a server trusts whatever is on `main` when it boots, so `main` needs a passing CI run before
a merge, and `ansible_ref` can pin a commit. If GitHub or the package mirror is down at boot, the
server registers but stays unhardened. The first minutes after boot are unhardened too.

## 017 · The agent can look, and can only propose from a menu

**Problem:** an agent that diagnoses faults is only useful if nobody has to trust it with the power
to change things, and a prompt that says "do not" is not a control.
**Chosen:** four barriers, each tested on its own.
- Its own IAM role holds describe calls only, and the inventory API maps it to the `read` scope.
- In Kubernetes it gets the built-in view policy plus two narrow rules (GET on Prometheus and
  Alertmanager, read on `servers`).
- It has 12 tools, all marked read-only; kubectl inside them is limited to `get` and `logs`. A test
  fails if a tool is added that is not on the allowlist or not read-only.
- Its output is one of six named fixes with an optional target, never a command.

**Over:** giving it kubectl or a shell and relying on a prompt to ask first, and having it propose a
free-form command for a person to paste (one wrong paste runs whatever the model wrote).
**Cost:** it cannot propose anything outside the menu; for a fault the menu does not cover it must
answer `escalate`. Each new fix is code and a test, not a prompt change.

## 018 · A person approves, and the operator acts through one annotation

**Problem:** a proposed fix should happen only after a person says yes, and by something that already
has the right limits, not by the agent.
**Chosen:** `python -m agent.approve` shows the diagnosis and, on `y`, sets
`metalforge.dev/approved-fix` on the Server using the person's own credentials. The operator reads it
in the same loop and decision function as everything else, acts on `retry` or `replace` only when it
fits the server's state, applies its usual limit of three replacements in 30 minutes, and removes the
annotation after one use. The agent's role cannot patch a Server, so only a person can set it.

**Over:** an approval queue in the inventory API polled by the operator (a new store, a new API
surface and a new thing to authenticate), and the agent executing after a yes (it would need
credentials that change things, which is what decision 017 avoids).
**Cost:** only two fixes go through the operator. Starting the database and replacing a node are
printed as instructions for a person to run. The annotation does not record who approved; that is in
the cluster's audit log. An approval that does not fit is ignored, recorded as an event, and removed.

## 019 · The agent is graded on saved incidents, and CI gates on a baseline

**Problem:** a claim that the agent works needs a number, but a model call in CI costs money on every
run, gives different answers each time, and needs cloud credentials in the pipeline.
**Chosen:** 20 hand-written incidents, each with the expected fix and target. A baseline with fixed
rules and no model runs in CI against a committed floor (60%); the build fails below it. A model back
end plugs into the same command and is graded against the same incidents.

**Over:** calling a model on every pull request (a role and a cost in CI, and a build that fails at
random when the model varies), and having no eval at all, which would leave "AI agent" unmeasured.
**Cost:** the CI gate tests the system around the model (runbooks, search, tools, loop, proposal
rules), not the model's judgment. The incidents and the baseline are written by the same person, so a
score is a floor on this set, not a benchmark. The floor is raised by hand when the baseline improves.

## 020 · A stale image pin is caught, and updated by one command

**Problem:** the image that runs is pinned in Git by commit and digest, and the pin is a second step
after code merges (the image is built only then). On the live stack the pin was a week behind, and an
approved fix was silently ignored because the running operator predated the approval code.
**Chosen:** `make pin-check` compares the pinned commit with the current one, over the files the
Dockerfile copies. `make deploy` refuses a stale pin, CI warns on `main`, and `make pin` writes the
tag and digest of the image CI built for the latest `main` commit, for a small pull request.

**Over:** a workflow that opens the pin pull request itself. A pull request opened with GitHub's
built-in token does not trigger CI, so the required checks would never run; a GitHub App would fix
that, at the price of a private key to store and rotate.
**Cost:** a person still runs `make pin` and merges it. Until then `main` carries a warning, by design.

# 010: API authentication with AWS IAM identity

**Status:** accepted (2026-12-09); the verifier, the route checks and the signing
helper are built and verified against the real STS; the deployment follows; one open item,
marked below

**Context:** The inventory API has no authentication; only the ALB's IP allowlist limits who can
call it. From Phase 4, EC2 instances register themselves, from Phase 6 a controller writes to it,
and from Phase 9 an AI agent reads it. The API must know who is calling, and the agent must be
read-only because of a hard project rule, enforced by the API and not by the agent's prompt.

**Options considered**
- Static API keys per caller, kept in Secrets Manager.
- AWS IAM identity: the caller signs an `sts:GetCallerIdentity` request with its own temporary
  credentials; the API forwards it to STS and learns the caller's role (the scheme HashiCorp
  Vault calls IAM auth).
- A different proof per caller type: EC2 instance identity document, Kubernetes `TokenReview`,
  and something else for people.
- Rejected outright: mTLS with AWS Private CA (about 400 USD a month), and network-only protection
  such as Client VPN (it limits who can reach the API, not who they are).

**Decision:** IAM identity for every caller. Instances use their instance profile, pods use Pod
Identity, people use their SSO role; no secret is stored anywhere.
- The caller sends one header: its signed `GetCallerIdentity` request. The API accepts it only if
  - the URL is an STS endpoint on an allowlist (otherwise the API could be made to call any host),
  - the body is exactly `Action=GetCallerIdentity&Version=2011-06-15`,
  - the signature covers an audience header naming this API, so a request signed for another
    service cannot be replayed here,
  - the signing time is under 60 seconds old (STS itself would accept 15 minutes).
- STS answers with the caller's role. Authorization is a table in configuration, from account
  and role **name** to a scope, `read` or `write`. The name is used and not the full ARN because
  STS leaves the role's path out (SSO roles live under `aws-reserved/sso.amazonaws.com`). The
  agent's role gets `read`, so a request that changes anything is refused with 403 at the API.
- **Fail closed:** the API refuses to start unless `METALFORGE_AUTH_AUDIENCE` and
  `METALFORGE_AUTH_ROLES` are set, or `METALFORGE_AUTH_DISABLED=true` says so explicitly (local
  development and tests). Setting both is refused as a contradiction, and disabled mode logs a
  warning on startup. A forgotten variable therefore stops the pod instead of opening the API.
- Every request is logged with its caller (`role/session`), or `-` when it never got that far.
- `/health`, `/ready` and `/metrics` need no credentials, because the ALB, kubelet and Prometheus
  call them. The public Ingress routes **only `/servers`**, so the ALB answers 404 for `/metrics`,
  `/docs` and `/openapi.json`; they are reachable inside the cluster only. A second internal port
  would give the same result at the cost of two servers in one process. The weaker point: it
  rests on the Ingress, so a future `/` rule would expose them again.
- For instance roles the session name in the answer is the instance ID. Phase 4 can use it to let
  an instance change only its own server record; that rule is designed there, not here.
- A failed verification is `401`, a valid caller without the scope is `403`, and STS being
  unreachable is `503` with `Retry-After`, never a silent allow.

**How the API pods reach STS:** an STS interface VPC endpoint, with its network interfaces in the
database subnets (no internet route, and the pods may already reach them for PostgreSQL). Private
DNS makes `sts.<region>.amazonaws.com` resolve to them, and the NetworkPolicy allows 443 to those
two /24 ranges only. The alternative, 443 to any address through the NAT gateway, is free but lets
a compromised API pod send data anywhere on the internet. The endpoint costs about 0.026 USD an
hour for two AZs, only while the stack runs.

**Tradeoff accepted**
- About 100 more lines to review, and every request depends on STS. A short cache would remove
  the dependency at the price of accepting a signed request for the cache's lifetime.
- Callers need a signing step: a few lines with botocore for programs, a small script for people.
- A role in the table can do everything its scope allows; finer rules (an instance touching
  only its own record) come with Phase 4.

**Failure modes**
- STS unreachable or slow: authenticated requests get 503 and `Retry-After`; `/health` and
  `/ready` are unaffected, so nothing restarts.
- Clock skew over 60 seconds on a caller: its requests get 401; the log line says the signing
  time was outside the window.
- A role missing from the table: 403, logged with the role name, so a new caller is a one-line
  configuration change.

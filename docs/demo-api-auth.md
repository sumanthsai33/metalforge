# Demo: API authentication with AWS IAM identity on EKS

Commands and real output, captured 2026-12-09, image `0eb583a`. All data is invented. Design:
[decision 010](decisions/010-api-authentication.md). Account ID is already public in this repo;
the SSO user name is left out.

## Timings

| Step | Time |
|---|---|
| `network` apply (28 resources; STS endpoint 73 s, NAT gateway about 55 s) | 85 s |
| `eks` apply (22 resources; cluster 8 min 32 s, node group 1 min 18 s) | about 12 min |
| `data` apply (16 resources; RDS instance) | 10 min 53 s |
| API pods started with the auth settings, bootstrap and migrate Jobs, pods ready | under 2 min |

## What authentication costs per request

Measured inside an API pod, calling the API on `127.0.0.1` (the ALB and the network from a laptop
excluded: even the ALB's own 404 takes 272 ms from a laptop in another region):

| Request | p50 | p95 |
|---|---|---|
| No header: 401, no STS call | 1.6 ms | 1.7 ms |
| Valid identity, role not allowed: 403, one STS call | 25.4 ms | 27.6 ms |
| STS check alone (`IamVerifier.verify`, 30 runs) | 23 ms | 24 ms |

About 24 ms per request, all of it the round trip to STS through the VPC endpoint. A short cache
of verified tokens would remove most of it; it is not built, because 24 ms does not matter here
and a cache lengthens the time a stolen token stays useful.

## Callers, through the real ALB

| Caller | Request | Result |
|---|---|---|
| none | `GET /servers` | 401 |
| your SSO administrator, signed for another audience | `GET /servers` | 401 |
| SSO administrator (`write`) | `POST /servers`, again, `GET /servers` | 201, 409, 200 |
| `metalforge-iam-api-reader` (`read`) | `GET /servers`, `GET /servers/node-01` | 200, 200 |
| `metalforge-iam-api-reader` | `POST`, `PATCH`, `DELETE` | **403, 403, 403** |

After the three refused writes `node-01` still had `cores = 8`. The reader role has no AWS
permissions; its name in the API's role table is the only thing that gives it `read`.

Paths the public ALB does not route: `/metrics`, `/docs`, `/openapi.json`, `/ready` and `/health`
all answer 404 through it. The Ingress exposes only `/servers`; kubelet and the ALB health check
call the pods directly.

## Network, from inside an API pod

```console
sts.ap-south-1.amazonaws.com resolves to: ['10.20.200.96', '10.20.201.216']
443 to the STS endpoint (private address)            CONNECTED
443 to the internet (1.1.1.1)                        BLOCKED (TimeoutError)
443 to Secrets Manager (public endpoint)             BLOCKED (OSError)
```

STS resolves to addresses in the database subnets (private DNS on the endpoint), so verification
never leaves the VPC, and the pod's NetworkPolicy allows 443 to those two /24 ranges and nowhere else.

## What the log says

Every request line names its caller; refusals say why (a stolen log line cannot be replayed: it
holds no token):

```console
09:53:45 GET    200 metalforge-iam-api-reader/proof
09:53:45 POST   403 metalforge-iam-api-reader/proof
09:53:45 DELETE 403 metalforge-iam-api-reader/proof
09:53:45 GET    200 AWSReservedSSO_AdministratorAccess_4cea04ae2dbd47d5/<user>
1 authentication rejected - audience header missing or for another service
3 access denied - needs write, has read
```

## Failure: database reboot, now with authentication

`aws rds reboot-db-instance`; `GET /servers/node-01` through the ALB every 1.5 s, each with a
fresh signed header:

```console
t+  1.5s  GET /servers/node-01 -> 200
t+  4.9s  GET /servers/node-01 -> 503
t+ 25.3s  GET /servers/node-01 -> 200
```

Statuses seen during the outage: only 503, **no 500**. Both pods: 0 restarts. `node-01` survived.
The earlier test of the same reboot (before the fix) returned 500 for about 13 s; this proves the
fix on the real cluster.

## Failure modes

- STS unreachable or failing: authenticated requests get 503 and `Retry-After` (unit-tested, not
  induced here); `/health` and `/ready` are unaffected, so nothing restarts.
- A role missing from the table: 403 and a log line naming the role; a new caller is a one-line
  change in `auth.env`.
- No auth settings at all: the pod refuses to start (checked in the built image).

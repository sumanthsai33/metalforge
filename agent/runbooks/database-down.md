---
title: The database is down and the API cannot answer
alerts: [InventoryApiUnreachable, InventoryApiErrors, InventoryApiReplicaDown]
---

Every API pod turns unready when it cannot reach PostgreSQL, so the load balancer answers `503`
itself. The API counts none of those requests, which is why a probe, not the API's own error
counter, raises `InventoryApiUnreachable`. Nothing restarts: readiness is separate from liveness.

## Check (read only)
- RDS status: `stopped`, `stopping`, `rebooting`, `available`.
- RDS events from the last hour: a reboot, a failover, a stop.
- API pod readiness and the last lines of an API pod's log.
- Whether only the API is affected, or servers too (they register through the same API).

## Usual causes
- The instance was stopped or is rebooting. After a start from stopped, RDS can restart again
  about 10 seconds later, so a second short outage is normal.
- A credentials or network change, which shows as `password authentication failed` or timeouts.

## Proposed fix (needs a human)
If the instance is stopped, start it and wait for `available`; pods recover by themselves, about
a minute after the database answers. Do not restart the API pods: it changes nothing.

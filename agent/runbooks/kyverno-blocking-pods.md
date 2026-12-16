---
title: New pods are refused because Kyverno is unreachable
alerts: [InventoryApiReplicaDown]
---

The image policy fails closed: if Kyverno cannot be reached, no pod is admitted in the
`inventory` namespace. A replacement pod then cannot be created, so the API stays short of
replicas even though its node is healthy. Seen on a game day with a single Kyverno pod, which ran
the API on one pod for about 11 minutes. Three admission replicas are now run.

## Check (read only)
- Events on the ReplicaSet: `failed calling webhook ... no endpoints available for service kyverno-svc`.
- Kyverno admission pods in `kyverno`: how many are ready and on which nodes.
- Whether the same node lost both an API pod and a Kyverno pod.

## Usual causes
- Kyverno pods lost with their node and not yet rescheduled.
- Kyverno restarting after a chart or policy change.

## Proposed fix (needs a human)
Wait for Kyverno to be ready again; the ReplicaSet then retries, but its retries back off for
several minutes. Never set the policy to fail open to get past it: that lets unsigned images in.

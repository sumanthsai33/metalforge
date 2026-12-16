---
title: The inventory API has fewer than two ready pods
alerts: [InventoryApiReplicaDown]
---

The deployment wants 2 pods. One or both are not ready, so capacity is halved or gone.

## Check (read only)
- `kubectl get pods` in `inventory`: which pod is not ready, and on which node.
- That pod's events: `NodeNotReady`, `FailedCreate`, image pull errors, failing readiness probe.
- Whether a node is `NotReady` (see the node runbook) or the database is down (see its runbook).
- Whether pod creation is being refused, for example by the image policy (see its runbook).

## Usual causes
- A node was lost or its kubelet stopped: pods on it are replaced after about 5 minutes.
- The database is down, so every pod is unready.
- Kyverno could not be reached while the replacement pod was being admitted.

## Proposed fix (needs a human)
Fix the underlying cause. If a pod is stuck on a lost node, deleting that pod lets the deployment
create a new one sooner than the 5 minute wait.

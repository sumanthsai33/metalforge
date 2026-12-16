---
title: A Kubernetes node is not ready
alerts: [NodeNotReady]
---

A worker node stopped reporting as ready. Its pods are marked unready at once and replaced
after about 5 minutes if the node does not return.

## Check (read only)
- Which node, and for how long (`kubectl get nodes`).
- Node conditions and events: `KubeletNotReady`, `NodeStatusUnknown`.
- Whether the instance behind it still exists. The nodes are Spot instances, so AWS can reclaim
  one without warning; the node group then launches a replacement.
- What ran on it: API pods, Kyverno, monitoring.

## Usual causes
- Spot reclaim (the instance is gone, a new node appears within minutes).
- The kubelet stopped or the instance is impaired.

## Proposed fix (needs a human)
For a reclaimed node, none: wait for the new node. For a stopped kubelet on a live instance,
restart the kubelet through SSM, or terminate the instance so the node group replaces it.

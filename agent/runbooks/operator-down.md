---
title: The server operator is not running
alerts: [ServerOperatorDown]
---

No operator pod is being scraped. Servers keep running, but nothing is launched, checked or
replaced until it returns, so a server that dies now stays dead.

## Check (read only)
- The operator pod in `fleet`: `Running`, `CrashLoopBackOff`, `Pending`.
- Its last logs: a Python traceback, a permission error from AWS, or a failure reaching the API.
- Whether its AWS role still works (Pod Identity) and whether the cluster can schedule it.

## Usual causes
- A bad image or manifest after a deploy.
- A node loss that has not yet been healed.
- The inventory API unreachable at start; the operator replaces nothing it cannot see.

## Proposed fix (needs a human)
Restart the operator deployment once the cause is fixed. If the last deploy broke it, pin the
previous signed image in Git; Argo CD applies it.

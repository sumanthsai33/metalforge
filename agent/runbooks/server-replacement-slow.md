---
title: Dead servers are not replaced within 3 minutes
alerts: [ServerReplacementSlow]
---

At least one replacement took longer than 3 minutes from the moment the operator noticed. The
promise is that 95% of replacements finish in time.

## Check (read only)
- Which `Server` has `replacementLate: true`, and its `replacingSince` time.
- Whether the new instance exists and its state (`pending`, `running`).
- Whether it has registered in the inventory. A running instance that has not registered is
  usually waiting on package installs or on the API.
- The operator's own events for that server.

## Usual causes
- Slow package mirror or network at boot; installing Python and `boto3` is most of the time.
- The inventory API was unavailable, so registration retried.
- No capacity for the instance type, so launch itself was delayed.

## Proposed fix (needs a human)
Usually none: it resolves when the server registers. If the instance is stuck `pending` or never
registers, replace that server again. Repeated slow replacements point to the boot path, so
inspect the launch template and cloud-init output.

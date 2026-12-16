---
title: A server is hung but still shows as running
alerts: [ServerReplacementSlow, ServerGivenUp]
---

A machine whose network or operating system is stuck still reports `running`. EC2 only marks it
impaired after its status checks fail, which took about 7 minutes in testing, so the operator
notices late. Replacement after that takes about 80 seconds.

## Check (read only)
- The instance's status checks (`system` and `instance`) in EC2.
- Whether the server's inventory record is still being refreshed.
- Whether the operator already logged the failed status check for it.

## Usual causes
- Kernel hang, out of memory, or a network cut inside the instance.

## Proposed fix (needs a human)
Replace the server. Waiting does not help, because the machine will not recover on its own.
A heartbeat from the server would detect this sooner; that is not built yet.

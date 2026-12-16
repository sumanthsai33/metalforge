---
title: The operator gave up on a server
alerts: [ServerGivenUp]
---

The operator replaced the same server 3 times in 30 minutes and stopped, marking it `Failed`.
It will not try again until the `Server` spec changes. Nothing is wrong with the operator: something
about the new instances makes them die or never register.

## Check (read only)
- The `Server` status: `launches`, `replacedAt`, `phase`.
- Operator logs for the reason each instance was replaced (stopped, terminated, failed status
  check, or never registered).
- The instance's boot log: did cloud-init finish, did the agent register?
- Is the inventory API reachable from the servers? A server that cannot register looks dead.

## Usual causes
- The launch template or image changed and new instances fail to boot.
- The API or its load balancer was down while servers booted (the agent retries for about 13 minutes).
- Capacity or quota in the Availability Zone.
- A change to the role table, so the instance role gets `403` on registration.
- The registration agent crashes at start: `journalctl -u metalforge-register` shows a Python
  traceback. Seen twice: the OS's own Python was too old (3.9), and a systemd sandbox setting hid
  `/proc/meminfo`, which gave `FileNotFoundError` and a failed unit.

## Proposed fix (needs a human)
Fix the cause first. Then recreate the `Server` resource so the counter starts again. Replacing
it again before the cause is fixed only repeats the failure.

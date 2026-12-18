"""One pass for one `Server`: look, decide (reconcile.py), act, and return the new status."""

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from app.controller.cloud import Cloud, Found
from app.controller.inventory import Inventory
from app.controller.reconcile import (
    GIVE_UP_WINDOW,
    Action,
    Adopt,
    Cleanup,
    GiveUp,
    Launch,
    Observed,
    Reset,
    Retire,
    Status,
    Wait,
    decide,
)

# The replacement SLO (k8s/slo/slos.yaml): a dead server is back within this long of being noticed.
REPLACEMENT_TARGET = timedelta(minutes=3)


@dataclass(frozen=True)
class Result:
    status: Status
    action: Action
    phase: str
    outcome: str | None = None  # "in_time" or "late", set once per replacement
    seconds: float | None = None  # how long it took, set when the server is back


def run_once(
    uid: str,
    name: str,
    spec: dict[str, Any],
    status: Status,
    cloud: Cloud,
    inventory: Inventory,
    now: datetime,
    deleting: bool = False,
    approved: str | None = None,
) -> Result:
    return _score(_step(uid, name, spec, status, cloud, inventory, now, deleting, approved), now)


def _score(result: Result, now: datetime) -> Result:
    """Judge a replacement against the target. One that never finishes still counts, as late."""
    status = result.status
    since = status.replacing_since
    if since is None:
        return result
    back = result.phase == "Ready"
    gave_up = isinstance(result.action, GiveUp)
    overdue = now - since > REPLACEMENT_TARGET
    outcome = None
    if not status.replacement_late and (back or gave_up or overdue):
        outcome = "late" if gave_up or overdue else "in_time"
    if back or gave_up:
        status = replace(status, replacing_since=None, replacement_late=False)
    elif outcome:
        status = replace(status, replacement_late=True)
    seconds = (now - since).total_seconds() if back else None
    return replace(result, status=status, outcome=outcome, seconds=seconds)


def _step(
    uid: str,
    name: str,
    spec: dict[str, Any],
    status: Status,
    cloud: Cloud,
    inventory: Inventory,
    now: datetime,
    deleting: bool,
    approved: str | None,
) -> Result:
    found: Found | None = cloud.find(uid, status.instance_id)
    instance_id = status.instance_id or (found.instance.id if found else None)
    recorded = inventory.recorded(instance_id) if instance_id else False
    seen = Observed(now, found.instance if found else None, recorded, deleting, approved)
    if recorded and instance_id == status.instance_id:
        status = replace(status, registered=True)

    action = decide(uid, status, seen)

    match action:
        case Launch(token):
            new_id = cloud.launch(uid, name, token, spec.get("instanceType"))
            status = _tracking(status, new_id, now)
            return Result(status, action, "Provisioning")
        case Adopt(adopted):
            assert found is not None
            return Result(_tracking(status, adopted, found.launched_at), action, "Provisioning")
        case Retire(old, _):
            # Both must succeed before the instance is forgotten; if the API is down, the next
            # pass retries. A replacement could not register without the API anyway.
            cloud.terminate(old)
            inventory.delete(old)
            recent = tuple(at for at in status.replaced_at if now - at < GIVE_UP_WINDOW)
            status = replace(
                status,
                instance_id=None,
                launched_at=None,
                registered=False,
                replaced_at=(*recent, now),
                # Kept if the replacement dies too: the server has been missing since the first.
                replacing_since=status.replacing_since or now,
            )
            return Result(status, action, "Replacing")
        case GiveUp(reason):
            return Result(replace(status, failed=reason), action, "Failed")
        case Reset():
            return Result(replace(status, failed=None, replaced_at=()), action, "Provisioning")
        case Cleanup(old):
            cloud.terminate(old)
            inventory.delete(old)
            return Result(status, action, "Deleting")
        case Wait(phase):
            return Result(status, action, phase)
        case _:  # Finished
            return Result(status, action, "Deleting")


def _tracking(status: Status, instance_id: str, launched_at: datetime) -> Status:
    return replace(
        status,
        instance_id=instance_id,
        launched_at=launched_at,
        launches=status.launches + 1,
        registered=False,
    )


# The status as it is stored on the resource: camelCase keys, times as ISO 8601 text.


def to_resource(status: Status) -> dict[str, Any]:
    data = asdict(status)
    return {
        "instanceId": data["instance_id"],
        "launchedAt": data["launched_at"].isoformat() if data["launched_at"] else None,
        "launches": data["launches"],
        "replacedAt": [at.isoformat() for at in data["replaced_at"]],
        "registered": data["registered"],
        "failed": data["failed"],
        "replacingSince": data["replacing_since"].isoformat() if data["replacing_since"] else None,
        "replacementLate": data["replacement_late"],
    }


def from_resource(data: dict[str, Any]) -> Status:
    launched = data.get("launchedAt")
    replacing = data.get("replacingSince")
    return Status(
        instance_id=data.get("instanceId"),
        launched_at=datetime.fromisoformat(launched) if launched else None,
        launches=data.get("launches", 0),
        replaced_at=tuple(datetime.fromisoformat(at) for at in data.get("replacedAt") or []),
        registered=data.get("registered", False),
        failed=data.get("failed"),
        replacing_since=datetime.fromisoformat(replacing) if replacing else None,
        replacement_late=data.get("replacementLate", False),
    )

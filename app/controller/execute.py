"""One pass for one `Server`: look, decide (reconcile.py), act, and return the new status."""

from dataclasses import asdict, dataclass, replace
from datetime import datetime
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
    Retire,
    Status,
    Wait,
    decide,
)


@dataclass(frozen=True)
class Result:
    status: Status
    action: Action
    phase: str


def run_once(
    uid: str,
    name: str,
    spec: dict[str, Any],
    status: Status,
    cloud: Cloud,
    inventory: Inventory,
    now: datetime,
    deleting: bool = False,
) -> Result:
    found: Found | None = cloud.find(uid, status.instance_id)
    instance_id = status.instance_id or (found.instance.id if found else None)
    recorded = inventory.recorded(instance_id) if instance_id else False
    seen = Observed(now, found.instance if found else None, recorded, deleting)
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
            )
            return Result(status, action, "Replacing")
        case GiveUp(reason):
            return Result(replace(status, failed=reason), action, "Failed")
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
    }


def from_resource(data: dict[str, Any]) -> Status:
    launched = data.get("launchedAt")
    return Status(
        instance_id=data.get("instanceId"),
        launched_at=datetime.fromisoformat(launched) if launched else None,
        launches=data.get("launches", 0),
        replaced_at=tuple(datetime.fromisoformat(at) for at in data.get("replacedAt") or []),
        registered=data.get("registered", False),
        failed=data.get("failed"),
    )

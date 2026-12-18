"""What should happen to one `Server` next?

An operator repeats one loop: look at what was declared, look at what really exists, take a single
step that closes the gap. This module is only the middle part, the decision. It calls neither AWS
nor Kubernetes and reads no clock, so every case can be tested, and the same inputs always give the
same action.

One action per pass, on purpose: if the operator dies halfway, the next pass looks again and
carries on, with nothing to remember but the status.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

LAUNCH_GRACE = timedelta(seconds=60)  # EC2 may not list a new instance for a few seconds
UNHEALTHY_AFTER = timedelta(minutes=2)  # failing status checks: shorter blips recover by themselves
REGISTER_TIMEOUT = timedelta(minutes=5)  # boot to inventory record; a good boot takes under 1 min
GIVE_UP_WINDOW = timedelta(minutes=30)
MAX_REPLACEMENTS = 3  # within the window; a broken template must not launch machines all night

_GONE = ("shutting-down", "terminated", "stopping", "stopped")

# A person approves a fix the AI agent proposed by setting this annotation on the Server (decision
# 018). Only
# these two values mean anything; the operator acts on one, then removes the annotation.
APPROVAL_ANNOTATION = "metalforge.dev/approved-fix"
APPROVALS = ("retry", "replace")
APPROVED = "approved by a person"


@dataclass(frozen=True)
class Instance:
    """What EC2 says about the machine behind a Server."""

    id: str
    state: str  # pending, running, shutting-down, terminated, stopping or stopped
    impaired_since: datetime | None = None  # when its status checks started failing


@dataclass(frozen=True)
class Status:
    """What the operator remembers about a Server, stored on the resource itself."""

    instance_id: str | None = None
    launched_at: datetime | None = None
    launches: int = 0  # ever; makes each launch request unique and repeatable
    replaced_at: tuple[datetime, ...] = ()
    registered: bool = False  # has this instance ever appeared in the inventory?
    failed: str | None = None  # why the operator gave up; cleared by changing the spec
    replacing_since: datetime | None = None  # a dead server was noticed and is not yet back
    replacement_late: bool = False  # already counted against the SLO


@dataclass(frozen=True)
class Observed:
    """The facts for one pass."""

    now: datetime
    instance: Instance | None  # found by its ID, or by the Server's tag if the ID was never saved
    recorded: bool | None  # is there an inventory record? None: the API could not say
    deleting: bool = False  # the Server resource is being deleted
    approved: str | None = None  # the value of the approval annotation, if one is set


# The actions. The executor carries one out and updates the status.


@dataclass(frozen=True)
class Launch:
    token: str  # EC2 client token: the same token can never create a second instance


@dataclass(frozen=True)
class Adopt:
    instance_id: str  # launched, but the status was not saved


@dataclass(frozen=True)
class Retire:
    """Terminate the instance if it still exists, delete its record, forget it."""

    instance_id: str
    reason: str


@dataclass(frozen=True)
class GiveUp:
    reason: str


@dataclass(frozen=True)
class Reset:
    """A person approved a retry: forget the failure, so the next pass launches again."""

    reason: str


@dataclass(frozen=True)
class Cleanup:
    """The Server is being deleted: terminate its instance and delete its record."""

    instance_id: str


@dataclass(frozen=True)
class Finished:
    """Nothing is left of a deleted Server; Kubernetes may remove the resource."""


@dataclass(frozen=True)
class Wait:
    phase: str  # shown to the user: Provisioning, Ready, Unhealthy, Unregistered or Failed


Action = Launch | Adopt | Retire | GiveUp | Reset | Cleanup | Finished | Wait


def decide(uid: str, status: Status, seen: Observed) -> Action:
    if seen.deleting:
        return _delete(status, seen)
    if seen.approved:
        chosen = _approved(status, seen)
        if chosen is not None:
            return chosen
    if status.failed:
        return Wait("Failed")
    if status.instance_id is None:
        if seen.instance is not None and seen.instance.state not in _GONE:
            return Adopt(seen.instance.id)
        return Launch(token=f"{uid}-{status.launches}")

    instance = seen.instance
    if instance is None:
        if status.launched_at and seen.now - status.launched_at < LAUNCH_GRACE:
            return Wait("Provisioning")
        return _replace(status, seen.now, status.instance_id, "the instance no longer exists")
    if instance.state in _GONE:
        return _replace(status, seen.now, instance.id, f"the instance is {instance.state}")
    if instance.impaired_since is not None:
        if seen.now - instance.impaired_since >= UNHEALTHY_AFTER:
            return _replace(status, seen.now, instance.id, "status checks keep failing")
        return Wait("Unhealthy")

    if instance.state == "running" and seen.recorded:
        return Wait("Ready")
    if status.registered:
        # It worked before. A missing record, or an API that cannot be asked, is no reason to
        # destroy a healthy machine.
        return Wait("Ready" if seen.recorded is None else "Unregistered")
    if seen.recorded is None:
        return Wait("Provisioning")  # never act on an answer we did not get
    if status.launched_at and seen.now - status.launched_at >= REGISTER_TIMEOUT:
        return _replace(status, seen.now, instance.id, "it never registered in the inventory")
    return Wait("Provisioning")


def _approved(status: Status, seen: Observed) -> Action | None:
    """An approval counts only when it fits the Server's state; anything else is ignored."""
    if seen.approved == "retry" and status.failed:
        return Reset(APPROVED)
    if seen.approved == "replace" and status.instance_id and not status.failed:
        # Through the same limit as any replacement: a person cannot make it launch all night.
        return _replace(status, seen.now, status.instance_id, APPROVED)
    return None


def _replace(status: Status, now: datetime, instance_id: str, reason: str) -> Action:
    recent = [at for at in status.replaced_at if now - at < GIVE_UP_WINDOW]
    if len(recent) >= MAX_REPLACEMENTS:
        # The broken instance is left as it is, to be looked at.
        return GiveUp(f"replaced {len(recent)} times in 30 minutes, last problem: {reason}")
    return Retire(instance_id, reason)


def _delete(status: Status, seen: Observed) -> Action:
    instance_id = status.instance_id or (seen.instance.id if seen.instance else None)
    if instance_id is None:
        return Finished()
    running = seen.instance is not None and seen.instance.state not in (
        "shutting-down",
        "terminated",
    )
    if running or seen.recorded is not False:
        return Cleanup(instance_id)
    return Finished()

"""Whole lives of a Server through run_once, with a fake EC2 and a fake inventory."""

from datetime import UTC, datetime, timedelta

import pytest

from app.controller.cloud import Found
from app.controller.execute import Result, from_resource, run_once, to_resource
from app.controller.inventory import InventoryUnavailable
from app.controller.reconcile import Instance, Status

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


class FakeCloud:
    def __init__(self) -> None:
        self.instances: dict[str, tuple[str, str, datetime]] = {}  # id -> uid, state, launched
        self.tokens: dict[str, str] = {}
        self.now = T0

    def find(self, uid: str, instance_id: str | None) -> Found | None:
        for iid, (owner, state, launched) in self.instances.items():
            if iid == instance_id or (instance_id is None and owner == uid and state == "running"):
                return Found(Instance(iid, state), launched)
        return None

    def launch(self, uid: str, name: str, token: str, instance_type: str | None) -> str:
        if token not in self.tokens:  # EC2 returns the same instance for a repeated token
            iid = f"i-{len(self.tokens) + 1:017x}"
            self.tokens[token] = iid
            self.instances[iid] = (uid, "running", self.now)
        return self.tokens[token]

    def terminate(self, instance_id: str) -> None:
        uid, _, launched = self.instances[instance_id]
        self.instances[instance_id] = (uid, "terminated", launched)

    def running(self) -> list[str]:
        return [i for i, (_, state, _) in self.instances.items() if state == "running"]


class FakeInventory:
    def __init__(self) -> None:
        self.records: set[str] = set()
        self.up = True

    def recorded(self, instance_id: str) -> bool | None:
        return instance_id in self.records if self.up else None

    def delete(self, instance_id: str) -> None:
        if not self.up:
            raise InventoryUnavailable("down")
        self.records.discard(instance_id)


class World:
    def __init__(self) -> None:
        self.cloud, self.inventory, self.status = FakeCloud(), FakeInventory(), Status()

    def look(
        self, minutes: float = 0, deleting: bool = False, approved: str | None = None
    ) -> Result:
        now = T0 + timedelta(minutes=minutes)
        self.cloud.now = now
        result = run_once(
            "uid-1", "web-1", {}, self.status, self.cloud, self.inventory, now, deleting, approved
        )
        # Through the stored form every time, as it would be on the resource.
        self.status = from_resource(to_resource(result.status))
        return result

    def ready(self) -> str:
        """Launch and let the server register itself."""
        self.look()
        assert self.status.instance_id
        self.inventory.records.add(self.status.instance_id)
        assert self.look(1).phase == "Ready"
        return self.status.instance_id


@pytest.fixture
def world() -> World:
    return World()


def test_a_declared_server_becomes_a_registered_instance(world: World) -> None:
    first = world.ready()

    assert world.cloud.running() == [first]
    assert world.status.registered


def test_a_killed_instance_is_replaced_and_its_record_removed(world: World) -> None:
    first = world.ready()
    world.cloud.terminate(first)

    assert world.look(2).phase == "Replacing"
    assert first not in world.inventory.records  # the stale record of Phase 4's crash test
    assert world.look(2.25).phase == "Provisioning"
    assert world.cloud.running() == [world.status.instance_id]
    assert world.status.instance_id != first


def test_a_lost_status_does_not_launch_a_second_machine(world: World) -> None:
    world.look()
    world.status = Status()  # the operator died before saving

    world.look(0.5)

    assert len(world.cloud.running()) == 1
    assert world.status.instance_id == world.cloud.running()[0]


def test_with_the_api_down_a_dead_server_is_retried_and_counted_once(world: World) -> None:
    first = world.ready()
    world.cloud.terminate(first)
    world.inventory.up = False

    with pytest.raises(InventoryUnavailable):
        world.look(2)
    assert world.status.instance_id == first  # not forgotten
    world.inventory.up = True
    world.look(3)

    assert len(world.status.replaced_at) == 1
    assert first not in world.inventory.records


def test_a_template_that_never_registers_stops_after_three_replacements(world: World) -> None:
    for step in range(60):  # 60 looks, 1 minute apart: an hour of a broken image
        world.look(step)

    assert world.status.failed
    assert len(world.cloud.tokens) == 4  # the first and three replacements, never more
    assert len(world.cloud.running()) == 1  # the last one, kept to be looked at


def test_deleting_a_server_removes_the_instance_and_the_record(world: World) -> None:
    first = world.ready()

    assert world.look(2, deleting=True).phase == "Deleting"
    world.look(2.5, deleting=True)

    assert world.cloud.running() == []
    assert first not in world.inventory.records


def replaced_after(minutes: float) -> tuple[World, Result]:
    """A server dies and its replacement registers this long after the death was noticed."""
    world = World()
    world.ready()
    world.cloud.terminate(world.cloud.running()[0])
    world.look(2)  # noticed
    new = world.look(2.25)  # replacement launched
    world.inventory.records.add(new.status.instance_id)
    return world, world.look(2 + minutes)


def test_a_replacement_within_the_target_counts_once_as_in_time() -> None:
    world, result = replaced_after(1.5)
    assert (result.phase, result.outcome, result.seconds) == ("Ready", "in_time", 90)
    assert world.look(10).outcome is None


def test_a_slow_replacement_counts_as_late() -> None:
    _, result = replaced_after(4)
    assert (result.outcome, result.seconds) == ("late", 240)


def test_a_replacement_that_never_finishes_counts_as_late_once() -> None:
    world = World()
    world.ready()
    world.cloud.terminate(world.cloud.running()[0])
    world.look(2)
    world.look(2.25)  # launched, never registers
    assert world.look(4).outcome is None
    assert world.look(5.5).outcome == "late"
    assert world.look(6).outcome is None
    world.inventory.records.add(world.status.instance_id)
    back = world.look(6.5)
    assert (back.outcome, back.seconds) == (None, 270)


def test_a_first_launch_is_not_a_replacement() -> None:
    world = World()
    world.ready()
    result = world.look(1)
    assert (result.outcome, result.seconds) == (None, None)


# --- approved fixes -----------------------------------------------------------------------------


def test_an_approved_replace_terminates_a_healthy_server_and_the_loop_launches_another(
    world: World,
) -> None:
    first = world.ready()

    assert world.look(2, approved="replace").phase == "Replacing"
    assert world.cloud.instances[first][1] == "terminated"
    assert first not in world.inventory.records
    assert world.look(2.25).phase == "Provisioning"
    assert world.status.instance_id != first


def test_an_approved_retry_makes_a_server_the_operator_gave_up_on_launch_again(
    world: World,
) -> None:
    for step in range(60):
        world.look(step)
    assert world.status.failed
    launched = len(world.cloud.tokens)

    assert world.look(61, approved="retry").phase == "Provisioning"
    assert world.status.failed is None
    assert world.status.replaced_at == ()
    # The broken instance kept for inspection goes first, then one new machine is launched.
    assert world.look(62).phase == "Replacing"
    assert world.look(62.25).phase == "Provisioning"
    assert len(world.cloud.tokens) == launched + 1  # one new machine, because a person said so


def test_an_approval_that_does_not_fit_leaves_a_healthy_server_alone(world: World) -> None:
    first = world.ready()

    assert world.look(2, approved="retry").phase == "Ready"
    assert world.look(3, approved="shutdown").phase == "Ready"
    assert world.cloud.running() == [first]

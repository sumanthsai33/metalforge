"""The operator's decisions (app/controller/reconcile.py). Pure: no AWS, no cluster, no clock."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from app.controller.reconcile import (
    APPROVED,
    Adopt,
    Cleanup,
    Finished,
    GiveUp,
    Instance,
    Launch,
    Observed,
    Reset,
    Retire,
    Status,
    Wait,
    decide,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
ID = "i-0a1b2c3d4e5f60001"
RUNNING = Instance(ID, "running")


def ago(**duration: float) -> datetime:
    return NOW - timedelta(**duration)


def healthy(**changes: object) -> Status:
    base = Status(instance_id=ID, launched_at=ago(hours=1), launches=1, registered=True)
    return replace(base, **changes)  # type: ignore[arg-type]


def seen(instance: Instance | None = RUNNING, recorded: bool | None = True) -> Observed:
    return Observed(now=NOW, instance=instance, recorded=recorded)


def deleting(instance: Instance | None, recorded: bool | None) -> Observed:
    return Observed(now=NOW, instance=instance, recorded=recorded, deleting=True)


def test_a_new_server_launches_one_instance() -> None:
    assert decide("uid-1", Status(), seen(None, False)) == Launch(token="uid-1-0")


def test_repeating_the_decision_repeats_the_token_so_nothing_is_launched_twice() -> None:
    first = decide("uid-1", Status(), seen(None, False))

    assert decide("uid-1", Status(), seen(None, False)) == first


def test_a_replacement_gets_a_new_token() -> None:
    assert decide("uid-1", Status(launches=2), seen(None, False)) == Launch(token="uid-1-2")


def test_an_instance_whose_id_was_never_saved_is_adopted() -> None:
    assert decide("u", Status(), seen(RUNNING, False)) == Adopt(ID)


def test_a_terminated_leftover_is_not_adopted() -> None:
    assert isinstance(decide("u", Status(), seen(Instance(ID, "terminated"))), Launch)


def test_a_healthy_registered_server_is_left_alone() -> None:
    assert decide("u", healthy(), seen()) == Wait("Ready")


@pytest.mark.parametrize("state", ["shutting-down", "terminated", "stopping", "stopped"])
def test_a_dead_instance_is_retired(state: str) -> None:
    action = decide("u", healthy(), seen(Instance(ID, state)))

    assert action == Retire(ID, f"the instance is {state}")


def test_an_instance_that_vanished_is_retired() -> None:
    assert isinstance(decide("u", healthy(), seen(None)), Retire)


def test_a_just_launched_instance_may_not_be_listed_yet() -> None:
    status = healthy(launched_at=ago(seconds=30), registered=False)

    assert decide("u", status, seen(None, False)) == Wait("Provisioning")


@pytest.mark.parametrize(
    "minutes, expected",
    [(1.9, Wait("Unhealthy")), (2, Retire(ID, "status checks keep failing"))],
)
def test_failing_status_checks_are_given_two_minutes(minutes: float, expected: object) -> None:
    sick = Instance(ID, "running", impaired_since=ago(minutes=minutes))

    assert decide("u", healthy(), seen(sick)) == expected


@pytest.mark.parametrize("minutes, retired", [(4.9, False), (5, True)])
def test_a_server_that_never_registers_is_replaced_after_five_minutes(
    minutes: float, retired: bool
) -> None:
    status = healthy(launched_at=ago(minutes=minutes), registered=False)

    assert isinstance(decide("u", status, seen(recorded=False)), Retire) is retired


def test_a_deleted_record_does_not_destroy_a_machine_that_once_registered() -> None:
    assert decide("u", healthy(), seen(recorded=False)) == Wait("Unregistered")


@pytest.mark.parametrize("registered", [True, False])
def test_an_unreachable_api_never_causes_a_replacement(registered: bool) -> None:
    status = healthy(registered=registered, launched_at=ago(hours=2))

    assert isinstance(decide("u", status, seen(recorded=None)), Wait)


def test_after_three_replacements_in_the_window_it_gives_up() -> None:
    status = healthy(replaced_at=(ago(minutes=20), ago(minutes=10), ago(minutes=1)))

    action = decide("u", status, seen(Instance(ID, "terminated")))

    assert isinstance(action, GiveUp)
    assert "3 times" in action.reason


def test_old_replacements_do_not_count() -> None:
    status = healthy(replaced_at=(ago(minutes=40), ago(minutes=31), ago(minutes=1)))

    assert isinstance(decide("u", status, seen(Instance(ID, "terminated"))), Retire)


def test_a_failed_server_is_not_touched() -> None:
    status = Status(failed="gave up", launches=3)

    assert decide("u", status, seen(None, False)) == Wait("Failed")


@pytest.mark.parametrize(
    "instance, recorded",
    [(RUNNING, True), (RUNNING, False), (None, True), (None, None)],
    ids=["all there", "no record yet", "only the record", "API cannot say"],
)
def test_deleting_cleans_up_until_both_are_gone(
    instance: Instance | None, recorded: bool | None
) -> None:
    assert decide("u", healthy(), deleting(instance, recorded)) == Cleanup(ID)


@pytest.mark.parametrize("instance", [None, Instance(ID, "terminated")])
def test_deleting_finishes_when_nothing_is_left(instance: Instance | None) -> None:
    assert decide("u", healthy(), deleting(instance, False)) == Finished()


def test_a_failed_server_can_still_be_deleted() -> None:
    assert decide("u", healthy(failed="gave up"), deleting(RUNNING, True)) == Cleanup(ID)


def test_deleting_a_server_that_never_launched_is_immediate() -> None:
    assert decide("u", Status(), deleting(None, False)) == Finished()


# --- a person approved a fix the agent proposed --------------------------------------------------


def approving(value: str | None, instance: Instance | None = RUNNING) -> Observed:
    return Observed(now=NOW, instance=instance, recorded=True, approved=value)


def test_an_approved_retry_resets_a_server_the_operator_gave_up_on() -> None:
    failed = healthy(instance_id=None, failed="replaced 3 times")

    assert decide("u", failed, approving("retry", None)) == Reset(APPROVED)


def test_an_approved_replace_retires_a_running_server_through_the_usual_path() -> None:
    assert decide("u", healthy(), approving("replace")) == Retire(ID, APPROVED)


def test_an_approved_replace_still_respects_the_limit_of_three_replacements() -> None:
    busy = healthy(replaced_at=(ago(minutes=5), ago(minutes=10), ago(minutes=20)))

    assert isinstance(decide("u", busy, approving("replace")), GiveUp)


@pytest.mark.parametrize(
    ("status", "value"),
    [
        (healthy(), "retry"),  # retry fits only a Failed server
        (healthy(instance_id=None, failed="x"), "replace"),  # nothing to replace
        (healthy(), "delete"),  # not a known fix
        (healthy(), ""),
    ],
)
def test_an_approval_that_does_not_fit_changes_nothing(status: Status, value: str) -> None:
    assert decide("u", status, approving(value, None)) == decide("u", status, approving(None, None))


def test_an_approval_never_beats_a_delete_in_progress() -> None:
    gone = Observed(now=NOW, instance=None, recorded=False, deleting=True, approved="replace")

    assert decide("u", healthy(), gone) == Finished()

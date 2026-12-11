"""The game day must not report success it did not see, and must always undo what it broke."""

import pytest

from gameday.run import Result, Scenario, report, run_scenario


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def run(scenario: Scenario, alerts_at: dict[str, float]) -> Result:
    """Each alert in `alerts_at` is active from that many seconds on."""
    clock = Clock()
    alerts = lambda: {name for name, at in alerts_at.items() if clock.now >= at}  # noqa: E731
    return run_scenario(scenario, alerts, lambda: clock.now, clock.sleep)


def scenario(**kwargs: object) -> Scenario:
    defaults: dict[str, object] = {
        "name": "x",
        "inject": lambda: None,
        "recovered": lambda: True,
        "limit": 60,
        "settle": 30,
    }
    return Scenario(**{**defaults, **kwargs})  # type: ignore[arg-type]


def test_it_times_the_expected_alert() -> None:
    result = run(scenario(expect=("Down/page",)), {"Down/page": 20})
    assert (result.fired, result.passed) == ({"Down/page": 20}, True)


def test_a_missing_alert_fails_the_scenario() -> None:
    result = run(scenario(expect=("Down/page",)), {"Down/ticket": 10})
    assert not result.passed


def test_an_alert_that_was_already_firing_proves_nothing() -> None:
    result = run(scenario(expect=("Down",)), {"Down/page": 0})
    assert (result.fired, result.passed) == ({}, False)


def test_a_failure_that_should_heal_quietly_fails_if_it_pages() -> None:
    assert run(scenario(), {}).passed
    assert not run(scenario(), {"Down/page": 15}).passed


def test_not_recovering_fails_the_scenario() -> None:
    result = run(scenario(recovered=lambda: False), {})
    assert (result.recovered_seconds, result.passed) == (None, False)


def test_what_was_broken_is_restored_even_if_the_scenario_crashes() -> None:
    restored: list[bool] = []

    def explode() -> None:
        raise RuntimeError("half broken")

    with pytest.raises(RuntimeError):
        run(scenario(inject=explode, restore=lambda: restored.append(True)), {})
    assert restored == [True]


def test_the_report_says_no_when_something_did_not_happen() -> None:
    assert report([Result("db stops")]).endswith("| db stops | none | not recovered | NO |")

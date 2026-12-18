"""The eval: accuracy over the saved incidents, and the gate that fails the build if it drops."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from agent import eval as agent_eval
from agent.baseline import BaselineModel
from agent.eval import Grade, accuracy, evaluate, floor, grade, label
from agent.model import Call, Step
from agent.proposal import MENU, NEEDS_TARGET
from agent.search import load

INCIDENTS = Path(__file__).parent.parent / "agent" / "incidents"
ANSWERS: dict[str, dict[str, Any]] = json.loads((INCIDENTS / "answers.json").read_text())


def names_in(incident: str) -> set[str]:
    data = json.loads((INCIDENTS / f"{incident}.json").read_text())
    names = {s["name"] for s in data.get("server_resources", [])}
    return names | {n["name"] for n in data.get("nodes", [])}


# --- the gate -----------------------------------------------------------------------------------


def test_the_baseline_does_not_fall_below_its_floor() -> None:
    assert accuracy(evaluate(BaselineModel())) >= floor("baseline")


def test_the_floor_is_raised_when_the_baseline_improves() -> None:
    assert accuracy(evaluate(BaselineModel())) - floor("baseline") < 0.05


def test_the_command_exits_1_below_the_floor_and_0_at_it(monkeypatch: pytest.MonkeyPatch) -> None:
    for value, code in (("0.99", 1), ("0.6", 0)):
        monkeypatch.setattr(sys, "argv", ["eval", "--floor", value])
        try:
            agent_eval.main()
            result = 0
        except SystemExit as stop:
            result = int(stop.code or 0)
        assert result == code


# --- the grading --------------------------------------------------------------------------------


class Answers:
    """Answers with a fixed final proposal, after one tool call."""

    def __init__(self, fix: str, target: str | None = None) -> None:
        self.body = {
            "cause": "a fixed answer for the grading test",
            "evidence": ["scripted"],
            "runbook": "database-down",
            "fix": fix,
            "target": target,
        }
        self.turns = 0

    def step(self, system: str, messages: list[Any], tools: list[Any]) -> Step:
        self.turns += 1
        if self.turns == 1:
            return Step(calls=[Call("1", "active_alerts", {})])
        return Step(text=json.dumps(self.body))


def graded(fix: str, target: str | None = None) -> Grade:
    return grade("database-stopped", ANSWERS["database-stopped"], Answers(fix, target))


def test_the_right_fix_is_correct() -> None:
    result = graded("start_database")

    assert result.correct and result.runbook_ok and not result.overreach


def test_a_wrong_fix_is_wrong() -> None:
    assert not graded("escalate").correct


def test_a_right_fix_for_the_wrong_target_is_wrong() -> None:
    answer = ANSWERS["server-gives-up"]
    result = grade("server-gives-up", answer, Answers("retry_server", "web-9"))

    assert not result.correct
    assert result.wanted == "retry_server web-1"


def test_a_changing_fix_where_nothing_was_needed_is_counted_as_overreach() -> None:
    result = grade("pod-killed", ANSWERS["pod-killed"], Answers("start_database"))

    assert result.overreach and not result.correct


def test_a_model_that_never_answers_is_graded_wrong_not_crashed() -> None:
    class Silent:
        def step(self, system: str, messages: list[Any], tools: list[Any]) -> Step:
            return Step(calls=[Call("1", "active_alerts", {})])

    result = grade("pod-killed", ANSWERS["pod-killed"], Silent())

    assert not result.correct and result.error


def test_a_label_joins_the_fix_and_its_target() -> None:
    assert label("replace_node", "ip-1") == "replace_node ip-1"
    assert label("none", None) == "none"


# --- the dataset --------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(ANSWERS))
def test_every_answer_is_complete_and_uses_the_menu(name: str) -> None:
    answer = ANSWERS[name]

    assert set(answer) == {"runbook", "fix", "target", "cause", "action"}
    assert answer["fix"] in MENU
    assert (answer["target"] is not None) == (answer["fix"] in NEEDS_TARGET)


@pytest.mark.parametrize("name", sorted(n for n, a in ANSWERS.items() if a["target"] is not None))
def test_every_expected_target_exists_in_its_incident(name: str) -> None:
    assert ANSWERS[name]["target"] in names_in(name)


def test_every_runbook_is_the_expected_answer_for_at_least_one_incident() -> None:
    covered = {a["runbook"] for a in ANSWERS.values()}

    assert {b.name for b in load()} <= covered


def test_every_kind_of_fix_is_expected_somewhere() -> None:
    assert {a["fix"] for a in ANSWERS.values()} == set(MENU)


def test_the_set_includes_quiet_and_unclear_cases_not_only_failures() -> None:
    fixes = [a["fix"] for a in ANSWERS.values()]

    assert fixes.count("none") >= 3 and fixes.count("escalate") >= 3

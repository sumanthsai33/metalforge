"""One approval is one action: the operator records it, then removes the annotation."""

from typing import Any

import kopf
import pytest

from app.controller import main
from app.controller.reconcile import APPROVAL_ANNOTATION, APPROVED, Reset, Retire, Wait


class Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def info(self, body: Any, *, reason: str, message: str) -> None:
        self.events.append((reason, message))

    warn = info


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    recorder = Recorder()
    monkeypatch.setattr(kopf, "info", recorder.info)
    monkeypatch.setattr(kopf, "warn", recorder.warn)
    return recorder


class Logger:
    def info(self, *_: Any) -> None:
        pass


def consume(value: str, action: Any) -> kopf.Patch:
    patch = kopf.Patch()
    main.consume_approval(value, action, {}, patch, Logger())
    return patch


@pytest.mark.parametrize(
    ("value", "action"),
    [("retry", Reset(APPROVED)), ("replace", Retire("i-0abc", APPROVED))],
)
def test_an_applied_approval_is_recorded_and_the_annotation_removed(
    value: str, action: Any, events: Recorder
) -> None:
    patch = consume(value, action)

    assert patch["metadata"]["annotations"] == {APPROVAL_ANNOTATION: None}
    assert events.events[0][0] == "ApprovedFix"


@pytest.mark.parametrize("value", ["retry", "replace", "delete-everything"])
def test_an_approval_that_did_nothing_is_reported_and_still_removed(
    value: str, events: Recorder
) -> None:
    patch = consume(value, Wait("Ready"))

    assert patch["metadata"]["annotations"] == {APPROVAL_ANNOTATION: None}
    assert events.events[0][0] == "ApprovalIgnored"


def test_a_normal_replacement_is_not_mistaken_for_an_approved_one(events: Recorder) -> None:
    consume("replace", Retire("i-0abc", "the instance is terminated"))

    assert events.events[0][0] == "ApprovalIgnored"

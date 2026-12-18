"""A recording replays like the hand-written incidents, and leaves nothing private in it."""

import json
from pathlib import Path
from typing import Any

from agent.record import capture, scrub
from agent.sources import RecordedSource

INCIDENTS = Path(__file__).parent.parent / "agent" / "incidents"


def test_capturing_a_recording_gives_the_same_recording_back() -> None:
    original = json.loads((INCIDENTS / "database-stopped-red-herring.json").read_text())
    again = capture(RecordedSource(original))

    for key in ("alerts", "nodes", "database", "server_resources"):
        assert again[key] == original[key]
    assert again["pods"] == {n: original["pods"].get(n, []) for n in again["pods"]}
    assert again["logs"]["inventory/inventory-api"] == original["logs"]["inventory/inventory-api"]


def test_a_look_that_fails_is_missing_from_the_recording() -> None:
    class Broken(RecordedSource):
        def database(self) -> dict[str, Any]:
            raise RuntimeError("rds unreachable")

        def pods(self, namespace: str) -> list[dict[str, Any]]:
            raise RuntimeError("no access")

    data = capture(Broken({"alerts": []}))

    assert "database" not in data and "pods" not in data
    assert data["alerts"] == []


def test_a_captured_file_can_be_replayed_through_the_tools(tmp_path: Path) -> None:
    from agent.tools import Tools

    original = json.loads((INCIDENTS / "node-stopped.json").read_text())
    file = tmp_path / "x.json"
    file.write_text(json.dumps(capture(RecordedSource(original))))

    assert Tools(RecordedSource.from_file(file)).list_nodes()["total"] == 3


def test_account_numbers_and_aws_host_names_are_replaced() -> None:
    text = "role arn:aws:iam::532041935241:role/x on k8s-abc.ap-south-1.elb.amazonaws.com"

    assert "532041935241" not in scrub(text)
    assert "amazonaws.com" not in scrub(text)

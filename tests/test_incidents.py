"""The saved incidents replay through every tool, name only real alerts, and find their runbook."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.search import load, search
from agent.sources import NAMESPACES, RecordedSource
from agent.tools import Tools

ROOT = Path(__file__).parent.parent
INCIDENTS = ROOT / "agent" / "incidents"
FILES = sorted(p for p in INCIDENTS.glob("*.json") if p.name != "answers.json")
ANSWERS: dict[str, Any] = json.loads((INCIDENTS / "answers.json").read_text())
RUNBOOKS = {b.name: b for b in load()}


def real_alerts() -> set[str]:
    names: set[str] = set()
    for file in (ROOT / "k8s" / "monitoring" / "alerts.yaml", ROOT / "k8s" / "slo" / "rules.yaml"):
        for doc in yaml.safe_load_all(file.read_text()):
            for group in (doc or {}).get("spec", {}).get("groups", []):
                names |= {r["alert"] for r in group["rules"] if "alert" in r}
    return names


def test_there_is_one_answer_per_incident_and_twenty_incidents() -> None:
    assert {p.stem for p in FILES} == set(ANSWERS)
    assert len(FILES) == 20


@pytest.mark.parametrize("file", FILES, ids=lambda p: p.stem)
def test_every_tool_replays_the_incident(file: Path) -> None:
    tools = Tools(RecordedSource.from_file(file))
    tools.active_alerts()
    tools.list_server_resources()
    tools.list_inventory()
    tools.list_instances()
    tools.list_nodes()
    tools.database_status()
    for namespace in NAMESPACES:
        tools.list_pods(namespace)
        tools.get_events(namespace)
    assert tools.query_metrics("no such query")["items"] == []


@pytest.mark.parametrize("file", FILES, ids=lambda p: p.stem)
def test_incident_alerts_are_real_alerts(file: Path) -> None:
    alerts = RecordedSource.from_file(file).alerts()
    assert {a["alert"] for a in alerts} <= real_alerts()


@pytest.mark.parametrize("name", sorted(ANSWERS))
def test_the_answer_matches_the_incident(name: str) -> None:
    answer = ANSWERS[name]
    alerts = {a["alert"] for a in RecordedSource.from_file(INCIDENTS / f"{name}.json").alerts()}
    if answer["runbook"] is None:
        assert not alerts, "an incident with alerts needs a runbook"
        assert answer["fix"] == "none"
    elif RUNBOOKS[answer["runbook"]].alerts:
        assert alerts & set(RUNBOOKS[answer["runbook"]].alerts)
    else:
        assert not alerts, "a runbook with no alert is for an incident with none"


@pytest.mark.parametrize(
    "name", sorted(n for n, a in ANSWERS.items() if a["runbook"] and RUNBOOKS[a["runbook"]].alerts)
)
def test_the_right_runbook_is_in_the_top_three_for_one_of_the_alerts(name: str) -> None:
    # One search per alert, as the agent does: two alert texts joined drown each other (the node
    # alert is lost under the replica alert), so a joined query is not what the agent will send.
    alerts = RecordedSource.from_file(INCIDENTS / f"{name}.json").alerts()
    found = {h.runbook.name for a in alerts for h in search(f"{a['alert']}: {a['summary']}", 3)}
    assert ANSWERS[name]["runbook"] in found, (name, found)


def test_incident_files_hold_no_real_looking_addresses() -> None:
    text = " ".join(p.read_text() for p in INCIDENTS.glob("*.json"))
    assert "amazonaws.com" not in text
    assert "532041935241" not in text

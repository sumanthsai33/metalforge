"""The agent loop, driven by scripted models so every path is deterministic."""

import json
from pathlib import Path
from typing import Any

import pytest

from agent.baseline import BaselineModel
from agent.loop import SYSTEM, AgentError, McpToolBox, investigate
from agent.model import BedrockModel, Call, Step
from agent.proposal import MENU, Proposal, ProposalError, parse
from agent.server import make_server
from agent.sources import RecordedSource

INCIDENTS = Path(__file__).parent.parent / "agent" / "incidents"
ANSWERS = json.loads((INCIDENTS / "answers.json").read_text())
EXPECTED_FIX = {
    "pod-killed": ("none", None),
    "instance-terminated": ("none", None),
    "server-gives-up": ("retry_server", "web-1"),
    "node-stopped": ("replace_node", "ip-10-20-27-71"),
    "database-stopped": ("start_database", None),
}
GOOD = json.dumps(
    {
        "cause": "the database is stopped so the API cannot answer",
        "evidence": ["database_status says stopped"],
        "runbook": "database-down",
        "fix": "start_database",
    }
)


class Scripted:
    """Plays back fixed steps and remembers what it was sent."""

    def __init__(self, steps: list[Step]) -> None:
        self.steps, self.seen = list(steps), []

    def step(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Step:
        self.seen.append(json.loads(json.dumps(messages)))
        return self.steps.pop(0) if self.steps else Step(calls=[Call("x", "active_alerts", {})])


def box(name: str = "database-stopped") -> McpToolBox:
    return McpToolBox(make_server(RecordedSource.from_file(INCIDENTS / f"{name}.json")))


def last_result(model: Scripted) -> dict[str, Any]:
    return model.seen[-1][-1]["content"][0]["toolResult"]


# --- the loop -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(EXPECTED_FIX))
def test_the_baseline_reaches_the_expected_answer_on_the_five_clean_incidents(name: str) -> None:
    result = investigate(BaselineModel(), box(name))
    assert result.proposal.runbook == ANSWERS[name]["runbook"]
    assert (result.proposal.fix, result.proposal.target) == EXPECTED_FIX[name]


class NodesForbidden(RecordedSource):
    """What the live stack first did: the agent's role could not list nodes."""

    def nodes(self) -> list[dict[str, Any]]:
        raise RuntimeError('nodes is forbidden: cannot list resource "nodes"')


class AlertsDown(RecordedSource):
    def alerts(self) -> list[dict[str, Any]]:
        raise RuntimeError("alertmanager unreachable")


def broken_box(source: type[RecordedSource], name: str) -> McpToolBox:
    return McpToolBox(make_server(source.from_file(INCIDENTS / f"{name}.json")))


def test_the_baseline_survives_a_failing_tool_and_still_finds_the_database() -> None:
    result = investigate(BaselineModel(), broken_box(NodesForbidden, "database-stopped"))
    assert result.proposal.fix == "start_database"
    assert "1 tool call(s) failed" in result.proposal.evidence[0]


def test_the_baseline_escalates_when_the_tool_it_needs_has_failed() -> None:
    # A lost node needs a node name to replace; without the node list it must not guess.
    result = investigate(BaselineModel(), broken_box(NodesForbidden, "node-stopped"))
    assert (result.proposal.fix, result.proposal.target) == ("escalate", None)


def test_the_baseline_does_not_report_all_clear_when_it_cannot_see_the_alerts() -> None:
    result = investigate(BaselineModel(), broken_box(AlertsDown, "database-stopped"))
    assert result.proposal.fix == "escalate"
    assert "active_alerts failed" in result.proposal.evidence[0]


def test_a_given_up_server_outranks_the_slow_replacement_it_causes() -> None:
    # As on the live stack: both page, and the slow-replacement alert comes first in the list.
    data = json.loads((INCIDENTS / "server-gives-up.json").read_text())
    slow, given_up = data["alerts"][1], data["alerts"][0]
    data["alerts"] = [{**slow, "severity": "page"}, given_up]
    result = investigate(BaselineModel(), McpToolBox(make_server(RecordedSource(data))))
    assert (result.proposal.fix, result.proposal.target) == ("retry_server", "web-1")


def test_a_scripted_model_finishes_with_a_proposal() -> None:
    model = Scripted([Step(calls=[Call("1", "active_alerts", {})]), Step(text=GOOD)])
    result = investigate(model, box())
    assert result.proposal.fix == "start_database"
    assert result.steps == 2
    assert result.tool_calls == ["active_alerts"]


def test_the_model_is_sent_only_the_read_only_tools() -> None:
    seen: list[str] = []

    class Spy(Scripted):
        def step(self, system: str, messages: list[Any], tools: list[dict[str, Any]]) -> Step:
            seen.extend(t["name"] for t in tools)
            return Step(text=GOOD)

    investigate(Spy([]), box())
    assert len(seen) == 12
    assert "delete_server" not in seen


def test_a_tool_outside_the_list_is_refused_and_the_model_is_told() -> None:
    model = Scripted([Step(calls=[Call("1", "delete_server", {"name": "web-1"})]), Step(text=GOOD)])
    investigate(model, box())
    result = model.seen[1][-1]["content"][0]["toolResult"]
    assert result["status"] == "error"
    assert "not an available tool" in result["content"][0]["text"]


def test_a_failing_tool_is_reported_to_the_model_not_raised() -> None:
    bad = Call("1", "list_pods", {"namespace": "kube-system"})
    model = Scripted([Step(calls=[bad]), Step(text=GOOD)])
    investigate(model, box())
    assert model.seen[1][-1]["content"][0]["toolResult"]["status"] == "error"


def test_a_model_that_never_finishes_is_stopped_at_eight_steps() -> None:
    model = Scripted([Step(calls=[Call(str(i), "active_alerts", {})]) for i in range(20)])
    with pytest.raises(AgentError, match="8 steps"):
        investigate(model, box())
    assert len(model.seen) == 8


def test_a_fix_outside_the_menu_is_sent_back_once_and_can_be_corrected() -> None:
    wrong = json.dumps({**json.loads(GOOD), "fix": "reboot_everything"})
    model = Scripted([Step(text=wrong), Step(text=GOOD)])
    result = investigate(model, box())
    assert result.proposal.fix == "start_database"
    retry = model.seen[1][-1]["content"][0]["text"]
    assert "not a valid proposal" in retry


def test_a_model_that_keeps_giving_invalid_answers_ends_in_an_error() -> None:
    model = Scripted([Step(text="I think the database is down.") for _ in range(10)])
    with pytest.raises(AgentError):
        investigate(model, box())


def test_the_system_prompt_names_every_fix_and_says_one_search_per_alert() -> None:
    assert all(name in SYSTEM for name in MENU)
    assert "once per alert" in SYSTEM


# --- the proposal -------------------------------------------------------------------------------


def make(**changes: Any) -> dict[str, Any]:
    return {**json.loads(GOOD), **changes}


def test_a_valid_proposal_parses_even_with_text_around_it() -> None:
    assert parse(f"Here is my answer:\n{GOOD}\nThanks").fix == "start_database"


@pytest.mark.parametrize(
    "changes",
    [
        {"fix": "terminate_everything"},
        {"fix": "retry_server"},  # needs a target
        {"fix": "start_database", "target": "web-1"},  # takes none
        {"runbook": "no-such-runbook"},
        {"evidence": []},
        {"cause": "short"},
        {"command": "kubectl delete pods --all"},  # extra field
    ],
)
def test_an_invalid_proposal_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ProposalError):
        parse(json.dumps(make(**changes)))


def test_the_menu_has_no_free_form_command() -> None:
    assert set(MENU) == {
        "none", "start_database", "retry_server", "replace_server", "replace_node", "escalate",
    }  # fmt: skip
    assert "command" not in Proposal.model_fields


# --- Bedrock back end, with a fake client -------------------------------------------------------


class FakeClient:
    def __init__(self, content: list[dict[str, Any]]) -> None:
        self.content, self.sent = content, {}

    def converse(self, **kwargs: Any) -> dict[str, Any]:
        self.sent = kwargs
        return {"output": {"message": {"role": "assistant", "content": self.content}}}


TOOLS = [{"name": "active_alerts", "description": "d", "input_schema": {"type": "object"}}]


def test_bedrock_model_reads_tool_requests() -> None:
    client = FakeClient([{"toolUse": {"toolUseId": "t1", "name": "active_alerts", "input": {}}}])
    step = BedrockModel(client, "model-x").step("sys", [], TOOLS)
    assert step.calls == [Call("t1", "active_alerts", {})]


def test_bedrock_model_reads_the_final_text_and_sends_the_tools() -> None:
    client = FakeClient([{"text": GOOD}])
    step = BedrockModel(client, "model-x").step("sys", [], TOOLS)
    assert step.text == GOOD and not step.calls
    sent = client.sent
    assert sent["modelId"] == "model-x"
    assert sent["inferenceConfig"]["temperature"] == 0
    assert sent["toolConfig"]["tools"][0]["toolSpec"]["inputSchema"] == {"json": {"type": "object"}}

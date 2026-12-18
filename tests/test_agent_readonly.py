"""The agent can look and cannot touch. Each barrier is tested on its own."""

import asyncio
import inspect
import json
import re
from pathlib import Path
from typing import Any

import pytest

from agent import sources
from agent.server import make_server
from agent.sources import LiveSource, RecordedSource, Source, run_kubectl
from agent.tools import MAX_ITEMS, Tools

ROOT = Path(__file__).resolve().parent.parent
WRITE_WORDS = re.compile(
    r"(?<![a-z])(delete|create|update|put|patch|apply|remove|terminate|reboot|stop|start|scale|restart"
    r"|exec|approve|execute|run|modify|set|write)(?![a-z])",
    re.IGNORECASE,
)
ALLOWED_TOOLS = {
    "active_alerts",
    "list_server_resources",
    "list_inventory",
    "get_inventory_record",
    "list_instances",
    "list_pods",
    "list_nodes",
    "get_events",
    "get_pod_logs",
    "query_metrics",
    "database_status",
    "search_runbooks",
}


# --- barrier 1: kubectl verbs -------------------------------------------------------------------


@pytest.mark.parametrize(
    "verb",
    ["delete", "apply", "create", "patch", "edit", "exec", "scale", "replace", "drain", "cordon"],
)
def test_kubectl_refuses_every_changing_verb(verb: str) -> None:
    with pytest.raises(PermissionError):
        run_kubectl("ctx", [verb, "pods"])


def test_kubectl_refuses_a_verb_hidden_behind_a_flag() -> None:
    with pytest.raises(PermissionError):
        run_kubectl("ctx", ["-n", "fleet", "delete", "pods"])
    with pytest.raises(PermissionError):
        run_kubectl("ctx", [])


def test_only_get_and_logs_are_allowed() -> None:
    assert sources.READ_ONLY_KUBECTL == {"get", "logs"}


# --- barrier 2: every method of the live source, with fake clients -------------------------------


class FakeKubectl:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, context: str, args: list[str]) -> str:
        self.calls.append(args)
        run_kubectl_guard(args)
        if "--raw" in args:
            if "alertmanager" in args[-1]:
                return "[]"
            return json.dumps({"data": {"result": []}})
        if "ingress" in args:
            return json.dumps({"status": {"loadBalancer": {"ingress": [{"hostname": "lb.test"}]}}})
        if args[0] == "logs":
            return "line one\nline two\n"
        return json.dumps({"items": []})


def run_kubectl_guard(args: list[str]) -> None:
    """The real guard, without starting a process."""
    if args[0] not in sources.READ_ONLY_KUBECTL:
        raise PermissionError(args)


class FakeBoto:
    """Any method that is not a describe call fails the test."""

    def __init__(self) -> None:
        self.called: list[str] = []

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("describe_"):
            raise AssertionError(f"the agent called {name}")

        def call(**_: Any) -> dict[str, Any]:
            self.called.append(name)
            return {
                "Reservations": [],
                "DBInstances": [{"DBInstanceStatus": "available"}],
                "Events": [],
            }

        return call


def live() -> tuple[LiveSource, FakeKubectl, FakeBoto, list[tuple[str, dict[str, str]]]]:
    kube, boto, gets = FakeKubectl(), FakeBoto(), []

    def get(url: str, headers: dict[str, str]) -> str:
        gets.append((url, headers))
        return "[]"

    return (
        LiveSource("ctx", boto, boto, lambda: "Bearer x", kubectl=kube, get=get),
        kube,
        boto,
        gets,
    )


def protocol_methods() -> set[str]:
    return {n for n, _ in inspect.getmembers(Source, inspect.isfunction) if not n.startswith("_")}


CALLS = {
    "inventory": (),
    "inventory_record": ("i-0abc",),
    "server_resources": (),
    "pods": ("fleet",),
    "nodes": (),
    "events": ("fleet",),
    "pod_logs": ("fleet", "operator", 50),
    "alerts": (),
    "query": ("up",),
    "database": (),
    "instances": (),
}


def test_the_table_covers_every_method_of_the_source() -> None:
    assert set(CALLS) == protocol_methods()


@pytest.mark.parametrize("method", sorted(CALLS))
def test_live_source_only_reads(method: str) -> None:
    source, kube, _, gets = live()
    getattr(source, method)(*CALLS[method])
    assert all(call[0] in {"get", "logs"} for call in kube.calls)
    assert all(url.startswith("http://lb.test/") for url, _ in gets)


def test_live_source_cannot_reach_a_namespace_outside_the_list() -> None:
    source, kube, _, _ = live()
    for method in ("pods", "events"):
        with pytest.raises(ValueError):
            getattr(source, method)("kube-system")
    with pytest.raises(ValueError):
        source.pod_logs("kube-system", "x", 10)
    assert kube.calls == []


def test_log_requests_are_capped() -> None:
    source, kube, _, _ = live()
    source.pod_logs("fleet", "operator", 100000)
    assert kube.calls[-1][-1] == str(sources.LOG_LINES)


def test_http_get_uses_the_get_method() -> None:
    assert 'method="GET"' in inspect.getsource(sources.http_get)


# --- barrier 3: the tools the model sees --------------------------------------------------------


def listed_tools() -> list[Any]:
    return asyncio.run(make_server(RecordedSource({})).list_tools())


def test_the_tool_list_is_exactly_the_allowlist() -> None:
    assert {t.name for t in listed_tools()} == ALLOWED_TOOLS


def test_every_tool_is_marked_read_only() -> None:
    for tool in listed_tools():
        assert tool.annotations is not None, tool.name
        assert tool.annotations.read_only_hint is True, tool.name
        assert tool.annotations.destructive_hint is False, tool.name
        assert tool.annotations.open_world_hint is False, tool.name


def test_no_tool_name_or_parameter_sounds_like_a_change() -> None:
    for tool in listed_tools():
        assert not WRITE_WORDS.search(tool.name), tool.name
        for parameter in tool.input_schema.get("properties", {}):
            assert not WRITE_WORDS.search(parameter), (tool.name, parameter)


def test_tools_class_has_no_public_method_outside_the_allowlist() -> None:
    public = {n for n, _ in inspect.getmembers(Tools, inspect.isfunction) if not n.startswith("_")}
    assert public - {"read_only_tools"} == ALLOWED_TOOLS


def test_long_lists_are_cut() -> None:
    many = [{"id": i} for i in range(MAX_ITEMS + 20)]
    result = Tools(RecordedSource({"inventory": many})).list_inventory()
    assert len(result["items"]) == MAX_ITEMS
    assert result["total"] == MAX_ITEMS + 20


def test_a_recorded_incident_answers_the_tools() -> None:
    source = RecordedSource({"alerts": [{"name": "ServerGivenUp", "severity": "page"}]})
    assert Tools(source).active_alerts()["items"][0]["name"] == "ServerGivenUp"


# --- barrier 4: the AWS and Kubernetes permissions in Terraform ----------------------------------

AGENT_TF = (ROOT / "infra/terraform/platform/agent.tf").read_text()


def test_agent_policy_has_only_describe_actions() -> None:
    block = AGENT_TF.split('data "aws_iam_policy_document" "agent" {')[1].split("\n}\n")[0]
    actions = re.findall(r'"((?:ec2|rds|eks|iam|s3|sts|ssm)[a-z0-9]*:[A-Za-z*]+)"', block)
    assert actions, "no actions found"
    assert all(a.split(":")[1].startswith("Describe") for a in actions), actions


def test_agent_kubernetes_rules_only_read() -> None:
    verbs = re.findall(r"verbs\s*=\s*\[([^\]]*)\]", AGENT_TF)
    assert verbs
    for group in verbs:
        assert set(re.findall(r'"(\w+)"', group)) <= {"get", "list", "watch"}, group


def test_agent_uses_the_read_only_cluster_policy() -> None:
    assert "AmazonEKSViewPolicy" in AGENT_TF
    assert "Admin" not in AGENT_TF.replace("administrator", "").replace("Administrator", "")


def test_agent_role_maps_to_the_read_scope_only() -> None:
    config = (ROOT / "infra/terraform/platform/config.tf").read_text()
    line = next(x for x in config.splitlines() if "aws_iam_role.agent.name" in x)
    assert '"read"' in line


def test_agent_may_call_one_model_and_nothing_else_in_bedrock() -> None:
    block = AGENT_TF.split('data "aws_iam_policy_document" "agent_model" {')[1].split("\n}\n")[0]
    lists = re.findall(r"actions\s*=\s*\[([^\]]*)\]", block)
    actions = re.findall(r'"(bedrock:[A-Za-z*]+)"', " ".join(lists))
    resources = re.findall(r'"(arn:aws:bedrock:[^"]+)"', block)

    assert set(actions) == {"bedrock:InvokeModel"}
    assert resources and all("*" not in r.split("::")[-1] for r in resources)
    assert "bedrock:InferenceProfileArn" in block  # the model ARN works only through the profile


def test_agent_describe_policy_has_no_bedrock_action() -> None:
    block = AGENT_TF.split('data "aws_iam_policy_document" "agent" {')[1].split("\n}\n")[0]

    assert "bedrock" not in block

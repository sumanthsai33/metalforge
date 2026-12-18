"""A person approves, or nothing happens. The agent has no path to a changing command."""

import ast
from pathlib import Path

import pytest

from agent.approve import annotate_command, approve
from agent.proposal import Proposal

ROOT = Path(__file__).parent.parent


def proposal(fix: str, target: str | None = None) -> Proposal:
    return Proposal(
        cause="the operator gave up on a server",
        evidence=["ServerGivenUp is firing"],
        runbook="server-given-up",
        fix=fix,  # type: ignore[arg-type]
        target=target,
    )


class Spy:
    def __init__(self, answer: str = "y") -> None:
        self.answer, self.asked, self.ran = answer, [], []

    def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        return self.answer

    def run(self, command: list[str]) -> str:
        self.ran.append(command)
        return ""


def go(fix: str, target: str | None, spy: Spy, apply: bool = True) -> str:
    return approve(proposal(fix, target), "me", apply, spy.ask, spy.run)


def test_yes_sets_one_annotation_on_the_named_server() -> None:
    spy = Spy("y")
    said = go("retry_server", "web-1", spy)

    assert spy.ran == [annotate_command("me", "web-1", "retry")]
    command = spy.ran[0]
    assert command[command.index("annotate") :][:3] == [
        "annotate",
        "servers.metalforge.dev",
        "web-1",
    ]
    assert "metalforge.dev/approved-fix=retry" in command
    assert command[command.index("-n") + 1] == "fleet"
    assert "approved" in said


def test_replace_asks_for_the_replace_value() -> None:
    spy = Spy("y")
    go("replace_server", "web-2", spy)

    assert "metalforge.dev/approved-fix=replace" in spy.ran[0]


@pytest.mark.parametrize("answer", ["n", "", "yes please", "Y2", "no"])
def test_anything_but_a_plain_y_changes_nothing(answer: str) -> None:
    spy = Spy(answer)

    assert "nothing changed" in go("retry_server", "web-1", spy)
    assert spy.ran == []


def test_a_rehearsal_asks_nothing_and_changes_nothing() -> None:
    spy = Spy("y")

    assert "rehearsal" in go("retry_server", "web-1", spy, apply=False)
    assert spy.asked == [] and spy.ran == []


@pytest.mark.parametrize("fix", ["none", "start_database", "replace_node", "escalate"])
def test_fixes_the_operator_cannot_carry_out_are_instructions_only(fix: str) -> None:
    spy = Spy("y")
    target = "ip-10-20-27-71" if fix == "replace_node" else None

    assert go(fix, target, spy)
    assert spy.asked == [] and spy.ran == []


@pytest.mark.parametrize("target", ["--all", "web-1; rm -rf /", "Web 1", "-n", "a" * 70])
def test_a_target_that_is_not_a_server_name_is_refused_before_anything_runs(target: str) -> None:
    spy = Spy("y")

    with pytest.raises(ValueError):
        go("replace_server", target, spy)
    assert spy.asked == [] and spy.ran == []


# --- the agent cannot reach any of this --------------------------------------------------------


def imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found |= {f"{node.module}.{a.name}" for a in node.names}
    return found


def test_nothing_in_the_agent_imports_the_approve_module() -> None:
    for path in (ROOT / "agent").glob("*.py"):
        if path.name != "approve.py":
            assert "agent.approve" not in imports(path), path.name


def test_only_the_approve_module_and_the_read_only_guard_start_processes() -> None:
    users = {p.name for p in (ROOT / "agent").glob("*.py") if "subprocess" in imports(p)}

    assert users == {"approve.py", "sources.py"}


def test_the_operator_may_patch_servers_so_it_can_remove_the_annotation() -> None:
    rbac = (ROOT / "k8s" / "operator" / "rbac.yaml").read_text()

    assert "resources: [servers, servers/status]" in rbac
    assert "verbs: [get, list, watch, patch]" in rbac

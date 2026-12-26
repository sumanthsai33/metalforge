"""A person approves, or nothing happens. The agent has no path to a changing command."""

import ast
import json
from pathlib import Path

import pytest

import agent.approve as approve_module
from agent.approve import annotate_command, approve, load_proposal
from agent.loop import Investigation, dump
from agent.proposal import Proposal, ProposalError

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


# The fix a person approves is the one they read, saved by agent.run --save.


def saved(tmp_path: Path, **change: object) -> Path:
    found = Investigation(proposal("retry_server", "web-2"), steps=3, tool_calls=["active_alerts"])
    text = json.loads(dump(found))
    text.update(change)
    path = tmp_path / "proposal.json"
    path.write_text(json.dumps(text))
    return path


def test_a_saved_proposal_loads_as_exactly_what_was_shown(tmp_path: Path) -> None:
    assert load_proposal(saved(tmp_path)) == proposal("retry_server", "web-2")


@pytest.mark.parametrize(
    "change",
    [{"fix": "delete_everything"}, {"command": "kubectl delete ns fleet"}, {"target": None}],
)
def test_an_edited_proposal_is_refused(tmp_path: Path, change: dict[str, object]) -> None:
    with pytest.raises(ProposalError):
        load_proposal(saved(tmp_path, **change))


def test_a_file_that_is_not_a_proposal_is_refused(tmp_path: Path) -> None:
    for text in ("not json", "[1, 2]"):
        (tmp_path / "p.json").write_text(text)
        with pytest.raises(ProposalError):
            load_proposal(tmp_path / "p.json")
    with pytest.raises(ProposalError):
        load_proposal(tmp_path / "missing.json")


def test_approving_a_saved_proposal_does_not_investigate_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_second_look(*_: object) -> None:
        raise AssertionError("investigated again")

    monkeypatch.setattr(approve_module, "investigate", no_second_look)
    monkeypatch.setattr(approve_module, "build", no_second_look)
    path = saved(tmp_path)
    monkeypatch.setattr("sys.argv", ["approve", "--incident", "x", "--proposal", str(path)])
    approve_module.main()

    out = capsys.readouterr().out
    assert "Fix:      retry_server web-2" in out
    assert "rehearsal, nothing changed" in out


def test_what_agent_run_shows_is_what_it_saves_and_approve_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import agent.run

    path = tmp_path / "proposal.json"
    monkeypatch.setattr("sys.argv", ["run", "--incident", "server-gives-up", "--save", str(path)])
    agent.run.main()

    assert path.read_text() in capsys.readouterr().out  # the file holds what was printed
    loaded = load_proposal(path)
    assert (loaded.fix, loaded.target) == ("retry_server", "web-1")

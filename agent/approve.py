"""Show the agent's proposal and, if a person approves, hand the fix to the operator.

    python -m agent.approve --incident server-gives-up     # a rehearsal: nothing is changed
    python -m agent.approve --live --context <yours>       # your credentials, not the agent's
    python -m agent.run --live --save proposal.json        # read it, then approve exactly that:
    python -m agent.approve --live --proposal proposal.json --context <yours>

The agent only proposes. Approving sets one annotation on the Server resource; the operator
then carries out the fix and removes it. Fixes the operator cannot carry out (the database, a
node) are printed as an instruction for a person to follow. This module is never imported by
the agent's tools, and a test fails if it is: the agent has no path to a changing command.

With --proposal, the fix approved is the one the person read, not a fresh investigation: on the
live stack a second look between reading and approving found a new alert and proposed something
else. The operator still checks that an approved fix fits the Server before acting on it.
"""

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from agent.loop import McpToolBox, investigate
from agent.proposal import MENU, Proposal, ProposalError
from agent.run import add_arguments, build
from agent.server import make_server
from app.controller.reconcile import APPROVAL_ANNOTATION
from app.logs import configure_logging
from app.models import NAME_PATTERN

# The fixes the operator can carry out, and the annotation value that asks for each.
OPERATOR_FIXES = {"retry_server": "retry", "replace_server": "replace"}
INSTRUCTIONS = {
    "start_database": "start the stopped database by hand: aws rds start-db-instance "
    "--db-instance-identifier metalforge-rds-inventory --profile metalforge --region ap-south-1",
    "replace_node": "replace the node by hand: cordon and drain it, then let the node group do it",
    "escalate": "no safe fix in the menu: investigate by hand, starting with the runbook",
    "none": "nothing to do: the platform already healed itself",
}


def load_proposal(path: Path) -> Proposal:
    """The proposal agent.run saved. Anything else in the file, or a bad fix, is refused."""
    try:
        saved = json.loads(path.read_text())
        if not isinstance(saved, dict):
            raise ProposalError("not a JSON object")
        # agent.run adds how it got there; that is not part of what is approved.
        saved.pop("steps", None)
        saved.pop("tools_used", None)
        return Proposal.model_validate(saved)
    except (OSError, json.JSONDecodeError, ValidationError) as error:
        raise ProposalError(f"{path}: {error}") from error


def annotate_command(context: str, target: str, value: str) -> list[str]:
    if not re.fullmatch(NAME_PATTERN, target):
        raise ValueError(f"{target!r} is not a valid server name")
    return [
        "kubectl", "--context", context, "-n", "fleet", "annotate", "servers.metalforge.dev",
        target, f"{APPROVAL_ANNOTATION}={value}", "--overwrite",
    ]  # fmt: skip


def run_command(command: list[str]) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode:
        raise RuntimeError(done.stderr.strip()[:500])
    return done.stdout.strip()


def approve(
    proposal: Proposal,
    context: str,
    apply: bool,
    ask: Callable[[str], str] = input,
    run: Callable[[list[str]], str] = run_command,
) -> str:
    """Returns what happened, in words. Nothing changes unless a person answers y."""
    value = OPERATOR_FIXES.get(proposal.fix)
    if value is None:
        return INSTRUCTIONS[proposal.fix]
    assert proposal.target is not None  # the proposal's own check guarantees it for these fixes
    command = annotate_command(context or "<your-context>", proposal.target, value)
    if not apply:
        return f"rehearsal, nothing changed. On approval this would run: {' '.join(command)}"
    answer = ask(f"Approve '{proposal.fix}' for {proposal.target}? [y/N] ")
    if answer.strip().lower() != "y":
        return "not approved, nothing changed"
    run(command)
    return f"approved: the operator will {MENU[proposal.fix]}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    parser.add_argument("--context", default=None, help="your kubectl context (not the agent's)")
    parser.add_argument("--proposal", type=Path, help="a proposal agent.run --save wrote")
    args = parser.parse_args()
    configure_logging()
    if args.proposal:
        try:
            p = load_proposal(args.proposal)
        except ProposalError as error:
            sys.exit(f"refused, nothing changed: {error}")
    else:
        source, model = build(args)
        p = investigate(model, McpToolBox(make_server(source))).proposal
    sys.stdout.write(
        f"Cause:    {p.cause}\nRunbook:  {p.runbook}\nFix:      {p.fix} {p.target or ''}\n"
        + "".join(f"Evidence: {e}\n" for e in p.evidence)
    )
    # A saved incident has no cluster behind it, so it can only be rehearsed.
    sys.stdout.write(approve(p, args.context or "", apply=args.live and bool(args.context)) + "\n")


if __name__ == "__main__":
    main()

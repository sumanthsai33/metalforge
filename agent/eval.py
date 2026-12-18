"""Grade the agent on the saved incidents: accuracy over N incidents.

    python -m agent.eval                              # the no-LLM baseline: free, deterministic
    python -m agent.eval --model bedrock              # real Claude on Bedrock: costs a little

An answer is correct when its fix and its target match the expected ones. The runbook is graded
separately. `--floor` makes the command exit 1 below that accuracy; CI runs the baseline against
the floor in agent/eval_floor.json. That gate tests everything around the model (runbooks, search,
tools, loop, proposal rules), not the model's judgment: the Bedrock score is a recorded result
(decision 019).
"""

import argparse
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.baseline import BaselineModel
from agent.loop import AgentError, McpToolBox, investigate
from agent.model import Model
from agent.run import DEFAULT_MODEL_ID, INCIDENTS
from agent.server import make_server
from agent.sources import RecordedSource

FLOOR_FILE = Path(__file__).parent / "eval_floor.json"
CHANGING = {"start_database", "retry_server", "replace_server", "replace_node"}


@dataclass(frozen=True)
class Grade:
    incident: str
    fix_ok: bool
    runbook_ok: bool
    overreach: bool  # proposed a changing fix where the right answer was to do nothing or escalate
    steps: int
    tool_calls: int
    got: str
    wanted: str
    error: str = ""

    @property
    def correct(self) -> bool:
        return self.fix_ok


def label(fix: str, target: str | None) -> str:
    return f"{fix} {target}" if target else fix


def grade(name: str, answer: dict[str, Any], model: Model) -> Grade:
    wanted = label(answer["fix"], answer["target"])
    source = RecordedSource.from_file(INCIDENTS / f"{name}.json")
    try:
        found = investigate(model, McpToolBox(make_server(source)))
    except AgentError as error:
        return Grade(name, False, False, False, 0, 0, "no valid proposal", wanted, str(error))
    p = found.proposal
    got = label(p.fix, p.target)
    return Grade(
        name,
        got == wanted,
        p.runbook == answer["runbook"],
        p.fix in CHANGING and answer["fix"] not in CHANGING,
        found.steps,
        len(found.tool_calls),
        got,
        wanted,
    )


def evaluate(model: Model, only: list[str] | None = None) -> list[Grade]:
    answers: dict[str, dict[str, Any]] = json.loads((INCIDENTS / "answers.json").read_text())
    return [grade(n, a, model) for n, a in sorted(answers.items()) if not only or n in only]


def accuracy(grades: list[Grade]) -> float:
    return sum(g.correct for g in grades) / len(grades)


def table(grades: list[Grade]) -> str:
    rows = [f"{'incident':34} {'ok':3} {'runbook':7} {'got':28} wanted"]
    for g in grades:
        mark = "yes" if g.correct else "NO"
        book = "yes" if g.runbook_ok else "no"
        rows.append(f"{g.incident:34} {mark:3} {book:7} {g.got:28} {g.wanted}")
    n = len(grades)
    rows.append(
        f"\nfix accuracy {sum(g.correct for g in grades)}/{n} = {accuracy(grades):.0%}; "
        f"runbook {sum(g.runbook_ok for g in grades)}/{n}; "
        f"overreach {sum(g.overreach for g in grades)}; "
        f"mean steps {sum(g.steps for g in grades) / n:.1f}; "
        f"mean tool calls {sum(g.tool_calls for g in grades) / n:.1f}"
    )
    return "\n".join(rows)


def floor(model: str) -> float:
    return float(json.loads(FLOOR_FILE.read_text())[model])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=["baseline", "bedrock"], default="baseline")
    parser.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    parser.add_argument("--profile", default="metalforge-agent")
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--only", nargs="*", help="grade only these incidents")
    parser.add_argument("--floor", type=float, help="exit 1 below this accuracy")
    parser.add_argument("--json", type=Path, help="also write the grades to this file")
    args = parser.parse_args()
    logging.getLogger().setLevel(logging.ERROR)  # one line per tool call would bury the table
    logging.getLogger("agent").setLevel(logging.ERROR)

    model: Model
    if args.model == "bedrock":
        import boto3

        from agent.model import BedrockModel

        session = boto3.Session(profile_name=args.profile, region_name=args.region)
        model = BedrockModel(session.client("bedrock-runtime"), args.model_id)
    else:
        model = BaselineModel()
    grades = evaluate(model, args.only)
    sys.stdout.write(table(grades) + "\n")
    if args.json:
        args.json.write_text(json.dumps([g.__dict__ for g in grades], indent=2) + "\n")
    if args.floor is not None and accuracy(grades) < args.floor:
        sys.stderr.write(f"accuracy {accuracy(grades):.0%} is below the floor {args.floor:.0%}\n")
        sys.exit(1)


if __name__ == "__main__":
    main()

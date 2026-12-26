"""Investigate a saved incident (or the live platform) and print the agent's proposal.

    python -m agent.run --incident database-stopped
    python -m agent.run --live --save proposal.json

`python -m agent.approve` runs the same investigation and then asks a person to approve the fix.
"""

import argparse
import sys
from pathlib import Path

from agent.baseline import BaselineModel
from agent.loop import McpToolBox, dump, investigate
from agent.model import Model
from agent.server import live_source, make_server
from agent.sources import RecordedSource, Source
from app.logs import configure_logging

INCIDENTS = Path(__file__).parent / "incidents"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--incident", help="name of a saved incident in agent/incidents")
    where.add_argument("--live", action="store_true", help="look at the real platform")
    parser.add_argument("--profile", default="metalforge-agent", help="AWS profile of the agent")
    parser.add_argument("--region", default="ap-south-1")


def build(args: argparse.Namespace) -> tuple[Source, Model]:
    source: Source = (
        live_source(args.profile, "metalforge-agent", args.region, "metalforge-inventory-api")
        if args.live
        else RecordedSource.from_file(INCIDENTS / f"{args.incident}.json")
    )
    model: Model = BaselineModel()
    return source, model


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_arguments(parser)
    parser.add_argument("--save", type=Path, help="also write the proposal to this file")
    args = parser.parse_args()
    configure_logging()
    source, model = build(args)
    found = dump(investigate(model, McpToolBox(make_server(source))))
    sys.stdout.write(found + "\n")
    # Logs share stdout, so the proposal a person approves is saved on its own.
    if args.save:
        args.save.write_text(found + "\n")


if __name__ == "__main__":
    main()

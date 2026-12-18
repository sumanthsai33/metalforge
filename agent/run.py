"""Investigate a saved incident (or the live platform) and print the agent's proposal.

python -m agent.run --incident database-stopped              # no model needed
python -m agent.run --incident database-stopped --model bedrock
"""

import argparse
import sys
from pathlib import Path

import boto3

from agent.baseline import BaselineModel
from agent.loop import McpToolBox, dump, investigate
from agent.model import BedrockModel, Model
from agent.server import live_source, make_server
from agent.sources import RecordedSource, Source
from app.logs import configure_logging

INCIDENTS = Path(__file__).parent / "incidents"
DEFAULT_MODEL_ID = "in.anthropic.claude-haiku-4-5-20251001-v1:0"  # stays inside India


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--incident", help="name of a saved incident in agent/incidents")
    where.add_argument("--live", action="store_true", help="look at the real platform")
    parser.add_argument("--model", choices=["baseline", "bedrock"], default="baseline")
    parser.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    parser.add_argument("--profile", default="metalforge-agent")
    parser.add_argument("--region", default="ap-south-1")
    args = parser.parse_args()

    configure_logging()
    source: Source = (
        live_source(args.profile, "metalforge-agent", args.region, "metalforge-inventory-api")
        if args.live
        else RecordedSource.from_file(INCIDENTS / f"{args.incident}.json")
    )
    model: Model = (
        BedrockModel(
            boto3.Session(profile_name=args.profile, region_name=args.region).client(
                "bedrock-runtime"
            ),
            args.model_id,
        )
        if args.model == "bedrock"
        else BaselineModel()
    )
    sys.stdout.write(dump(investigate(model, McpToolBox(make_server(source)))) + "\n")


if __name__ == "__main__":
    main()

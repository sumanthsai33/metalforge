"""The MCP server: the agent's tools, offered over the Model Context Protocol.

`python -m agent.server` serves the live platform; `--recorded FILE` serves a saved incident.
Every tool is marked read-only, and the tests fail if one is not.
"""

import argparse
from pathlib import Path

import boto3
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from agent.sources import LiveSource, RecordedSource, Source
from agent.tools import Tools
from app.signing import authorization_header

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def make_server(source: Source) -> MCPServer:
    server = MCPServer("metalforge-readonly")
    for tool in Tools(source).read_only_tools():
        server.tool(annotations=READ_ONLY)(tool)
    return server


def live_source(profile: str, context: str, region: str, audience: str) -> LiveSource:
    session = boto3.Session(profile_name=profile, region_name=region)
    return LiveSource(
        context=context,
        ec2=session.client("ec2"),
        rds=session.client("rds"),
        auth_header=lambda: authorization_header(region, audience, profile),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recorded", type=Path, help="serve a saved incident instead")
    parser.add_argument(
        "--profile", default="metalforge-agent", help="AWS profile of the agent role"
    )
    parser.add_argument(
        "--context", default="metalforge-agent", help="kubectl context of the agent"
    )
    parser.add_argument("--region", default="ap-south-1")
    parser.add_argument("--audience", default="metalforge-inventory-api")
    args = parser.parse_args()
    source: Source = (
        RecordedSource.from_file(args.recorded)
        if args.recorded
        else live_source(args.profile, args.context, args.region, args.audience)
    )
    make_server(source).run(transport="stdio")


if __name__ == "__main__":
    main()

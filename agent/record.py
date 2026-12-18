"""Save what the agent's tools can see right now as an incident file.

    python -m agent.record my-incident            # writes agent/incidents/my-incident.json

Run it while a real failure is in progress. The file has the same layout as the hand-written
incidents, so `python -m agent.run --incident my-incident` replays it. A look that fails is left
out of the file, as it would be missing for the agent. Account numbers and AWS host names are
replaced, because the repository is public. Add the expected answer to answers.json by hand.
"""

import argparse
import json
import re
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from agent.server import live_source
from agent.sources import NAMESPACES, Source

INCIDENTS = Path(__file__).parent / "incidents"
LOG_APPS = {"inventory": "inventory-api", "fleet": "server-operator"}  # pods labelled app=<name>
QUERIES = ("probe_success", 'kube_node_status_condition{condition="Ready",status="true"}')


def scrub(text: str) -> str:
    text = re.sub(r"\b\d{12}\b", "000000000000", text)
    return re.sub(r"[A-Za-z0-9.-]+\.amazonaws\.com", "aws.example", text)


def attempt(look: Callable[[], Any]) -> tuple[bool, Any]:
    try:
        return True, look()
    except Exception:  # a look that fails is simply missing from the recording
        return False, None


def capture(source: Source) -> dict[str, Any]:
    data: dict[str, Any] = {}
    plain: dict[str, Callable[[], Any]] = {
        "alerts": source.alerts,
        "server_resources": source.server_resources,
        "inventory": source.inventory,
        "instances": source.instances,
        "nodes": source.nodes,
        "database": source.database,
    }
    for key, look in plain.items():
        ok, value = attempt(look)
        if ok:
            data[key] = value

    per_namespace: dict[str, Callable[[str], Any]] = {"pods": source.pods, "events": source.events}
    for key, look_in in per_namespace.items():
        for namespace in NAMESPACES:
            ok, value = attempt(partial(look_in, namespace))
            if ok:
                data.setdefault(key, {})[namespace] = value

    for namespace, app in LOG_APPS.items():
        ok, text = attempt(partial(source.pod_logs, namespace, app, 100))
        if ok:
            data.setdefault("logs", {})[f"{namespace}/{app}"] = text

    for promql in QUERIES:
        ok, series = attempt(partial(source.query, promql))
        if ok:
            data.setdefault("queries", {})[promql] = series
    return dict(json.loads(scrub(json.dumps(data))))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="file name, without .json")
    parser.add_argument("--profile", default="metalforge-agent")
    parser.add_argument("--region", default="ap-south-1")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9-]+", args.name):
        parser.error("the name may hold only lowercase letters, digits and hyphens")
    source = live_source(args.profile, "metalforge-agent", args.region, "metalforge-inventory-api")
    target = INCIDENTS / f"{args.name}.json"
    target.write_text(json.dumps(capture(source), indent=2) + "\n")


if __name__ == "__main__":
    main()

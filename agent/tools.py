"""The tools the agent may call. Each one reads and returns facts; none changes anything.

A tool's name and docstring are what the AI model reads to decide when to use it, so they say
what the tool shows and when it helps.
"""

from typing import Any

from agent.search import search
from agent.sources import Source

MAX_ITEMS = 50  # a list longer than this is cut, so one tool call cannot flood the model


def cut(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"items": items[:MAX_ITEMS], "total": len(items), "truncated": len(items) > MAX_ITEMS}


class Tools:
    def __init__(self, source: Source) -> None:
        self.source = source

    def active_alerts(self) -> dict[str, Any]:
        """Alerts firing right now, with severity, start time and a one-line summary. Start here."""
        return cut(self.source.alerts())

    def list_server_resources(self) -> dict[str, Any]:
        """The Server resources the operator manages: phase, instance ID, launches, whether late."""
        return cut(self.source.server_resources())

    def list_inventory(self) -> dict[str, Any]:
        """The inventory's records of registered servers (what the servers say about themselves)."""
        return cut(self.source.inventory())

    def get_inventory_record(self, instance_id: str) -> dict[str, Any]:
        """One inventory record by EC2 instance ID."""
        return self.source.inventory_record(instance_id)

    def list_instances(self) -> dict[str, Any]:
        """The EC2 instances behind the servers: ID, state, launch time."""
        return cut(self.source.instances())

    def list_pods(self, namespace: str) -> dict[str, Any]:
        """Pods in a namespace (inventory, fleet, monitoring or kyverno): ready, restarts, node."""
        return cut(self.source.pods(namespace))

    def list_nodes(self) -> dict[str, Any]:
        """Kubernetes nodes and whether each is Ready."""
        return cut(self.source.nodes())

    def get_events(self, namespace: str) -> dict[str, Any]:
        """The latest Kubernetes events in a namespace: why a pod is not ready or not created."""
        return cut(self.source.events(namespace))

    def get_pod_logs(self, namespace: str, app: str, lines: int = 100) -> dict[str, Any]:
        """The last lines (at most 200) of the logs of the pods labelled app=<app>."""
        return {"logs": self.source.pod_logs(namespace, app, lines)}

    def query_metrics(self, promql: str) -> dict[str, Any]:
        """Run one instant PromQL query against Prometheus and return the result series."""
        return cut(self.source.query(promql))

    def database_status(self) -> dict[str, Any]:
        """The RDS database's status (available, stopped, rebooting) and its recent events."""
        return self.source.database()

    def search_runbooks(self, query: str) -> dict[str, Any]:
        """The runbooks most relevant to an alert text or an error line, best first."""
        return {
            "hits": [
                {"runbook": h.runbook.name, "title": h.runbook.title, "score": h.score,
                 "text": h.runbook.body}
                for h in search(query)
            ]
        }  # fmt: skip

    def read_only_tools(self) -> list[Any]:
        names = [n for n in dir(self) if not n.startswith("_") and n != "read_only_tools"]
        return [getattr(self, n) for n in names if callable(getattr(self, n))]

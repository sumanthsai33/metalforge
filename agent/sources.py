"""Where the agent's tools get their data. Every method here only reads.

`LiveSource` talks to the real platform with the agent's own identity, which can only read (see
infra/terraform/platform/agent.tf). `RecordedSource` replays saved incidents, so the same tools
can be tested and graded without a cluster. Two barriers sit under the tools: the credentials
refuse any change, and `run_kubectl` refuses any verb but the ones listed here.
"""

import json
import subprocess
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

READ_ONLY_KUBECTL = frozenset({"get", "logs"})
NAMESPACES = ("inventory", "fleet", "monitoring", "kyverno")  # what the agent may look inside
LOG_LINES = 200  # the most lines of one pod's log the agent gets back
PROMETHEUS = "monitoring-prometheus:9090"
ALERTMANAGER = "monitoring-alertmanager:9093"


class Source(Protocol):
    """What the agent can look at. Adding a method here needs a line in the read-only test."""

    def inventory(self) -> list[dict[str, Any]]: ...
    def inventory_record(self, instance_id: str) -> dict[str, Any]: ...
    def server_resources(self) -> list[dict[str, Any]]: ...
    def pods(self, namespace: str) -> list[dict[str, Any]]: ...
    def nodes(self) -> list[dict[str, Any]]: ...
    def events(self, namespace: str) -> list[dict[str, Any]]: ...
    def pod_logs(self, namespace: str, app: str, lines: int) -> str: ...
    def alerts(self) -> list[dict[str, Any]]: ...
    def query(self, promql: str) -> list[dict[str, Any]]: ...
    def database(self) -> dict[str, Any]: ...
    def instances(self) -> list[dict[str, Any]]: ...


def check_namespace(namespace: str) -> str:
    if namespace not in NAMESPACES:
        raise ValueError(f"namespace must be one of {NAMESPACES}")
    return namespace


def run_kubectl(context: str, args: list[str]) -> str:
    if not args or args[0] not in READ_ONLY_KUBECTL:
        raise PermissionError(f"kubectl {args[:1]} is not a read-only verb")
    done = subprocess.run(
        ["kubectl", "--context", context, *args], capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise RuntimeError(done.stderr.strip()[:500])
    return done.stdout


def http_get(url: str, headers: dict[str, str]) -> str:
    request = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
        return str(response.read().decode())


class LiveSource:
    def __init__(
        self,
        context: str,
        ec2: Any,
        rds: Any,
        auth_header: Callable[[], str],
        kubectl: Callable[[str, list[str]], str] = run_kubectl,
        get: Callable[[str, dict[str, str]], str] = http_get,
        database_id: str = "metalforge-rds-inventory",
    ) -> None:
        self.context, self.ec2, self.rds = context, ec2, rds
        self.auth_header, self.kubectl, self.get = auth_header, kubectl, get
        self.database_id = database_id

    def _kube(self, *args: str) -> Any:
        return json.loads(self.kubectl(self.context, [*args, "-o", "json"]))

    def _proxy(self, service: str, path: str) -> Any:
        raw = f"/api/v1/namespaces/monitoring/services/{service}/proxy{path}"
        return json.loads(self.kubectl(self.context, ["get", "--raw", raw]))

    def _api(self, path: str) -> Any:
        host = self._kube("get", "ingress", "inventory-api", "-n", "inventory")
        name = host["status"]["loadBalancer"]["ingress"][0]["hostname"]
        return json.loads(self.get(f"http://{name}{path}", {"Authorization": self.auth_header()}))

    def inventory(self) -> list[dict[str, Any]]:
        return list(self._api("/servers"))

    def inventory_record(self, instance_id: str) -> dict[str, Any]:
        return dict(self._api(f"/servers/{urllib.parse.quote(instance_id)}"))

    def server_resources(self) -> list[dict[str, Any]]:
        return [summary_server(i) for i in self._kube("get", "servers", "-n", "fleet")["items"]]

    def pods(self, namespace: str) -> list[dict[str, Any]]:
        items = self._kube("get", "pods", "-n", check_namespace(namespace))["items"]
        return [summary_pod(i) for i in items]

    def nodes(self) -> list[dict[str, Any]]:
        return [summary_node(i) for i in self._kube("get", "nodes")["items"]]

    def events(self, namespace: str) -> list[dict[str, Any]]:
        items = self._kube("get", "events", "-n", check_namespace(namespace))["items"]
        return [summary_event(i) for i in items][-30:]

    def pod_logs(self, namespace: str, app: str, lines: int) -> str:
        selector = f"app={app}"
        count = str(min(lines, LOG_LINES))
        return self.kubectl(
            self.context,
            ["logs", "-n", check_namespace(namespace), "-l", selector, "--tail", count],
        )

    def alerts(self) -> list[dict[str, Any]]:
        found = self._proxy(ALERTMANAGER, "/api/v2/alerts?active=true")
        return [summary_alert(a) for a in found]

    def query(self, promql: str) -> list[dict[str, Any]]:
        path = "/api/v1/query?query=" + urllib.parse.quote(promql)
        return list(self._proxy(PROMETHEUS, path)["data"]["result"])

    def database(self) -> dict[str, Any]:
        db = self.rds.describe_db_instances(DBInstanceIdentifier=self.database_id)["DBInstances"][0]
        events = self.rds.describe_events(
            SourceIdentifier=self.database_id, SourceType="db-instance", Duration=120
        )["Events"]
        return {
            "status": db["DBInstanceStatus"],
            "recent_events": [f"{e['Date']}: {e['Message']}" for e in events][-8:],
        }

    def instances(self) -> list[dict[str, Any]]:
        found = self.ec2.describe_instances(
            Filters=[{"Name": "tag-key", "Values": ["metalforge-server-uid"]}]
        )["Reservations"]
        return [
            {"id": i["InstanceId"], "state": i["State"]["Name"], "launched": str(i["LaunchTime"])}
            for r in found
            for i in r["Instances"]
        ]


class RecordedSource:
    """Replays a saved incident: a JSON file with one entry per method (see agent/incidents)."""

    def __init__(self, recording: dict[str, Any]) -> None:
        self.data = recording

    @classmethod
    def from_file(cls, path: Path) -> RecordedSource:
        return cls(json.loads(path.read_text()))

    def inventory(self) -> list[dict[str, Any]]:
        return list(self.data.get("inventory", []))

    def inventory_record(self, instance_id: str) -> dict[str, Any]:
        for record in self.data.get("inventory", []):
            if record.get("instance_id") == instance_id:
                return dict(record)
        raise KeyError(instance_id)

    def server_resources(self) -> list[dict[str, Any]]:
        return list(self.data.get("server_resources", []))

    def pods(self, namespace: str) -> list[dict[str, Any]]:
        return list(self.data.get("pods", {}).get(check_namespace(namespace), []))

    def nodes(self) -> list[dict[str, Any]]:
        return list(self.data.get("nodes", []))

    def events(self, namespace: str) -> list[dict[str, Any]]:
        return list(self.data.get("events", {}).get(check_namespace(namespace), []))

    def pod_logs(self, namespace: str, app: str, lines: int) -> str:
        text = self.data.get("logs", {}).get(f"{check_namespace(namespace)}/{app}", "")
        return "\n".join(str(text).splitlines()[-min(lines, LOG_LINES) :])

    def alerts(self) -> list[dict[str, Any]]:
        return list(self.data.get("alerts", []))

    def query(self, promql: str) -> list[dict[str, Any]]:
        return list(self.data.get("queries", {}).get(promql, []))

    def database(self) -> dict[str, Any]:
        return dict(self.data.get("database", {}))

    def instances(self) -> list[dict[str, Any]]:
        return list(self.data.get("instances", []))


# Short views of Kubernetes objects: the agent needs the facts, not 200 lines of YAML.


def summary_server(item: dict[str, Any]) -> dict[str, Any]:
    status = item.get("status", {})
    keys = ("phase", "instanceId", "launches", "replacedAt", "replacementLate", "replacingSince")
    return {"name": item["metadata"]["name"], **{k: status.get(k) for k in keys}}


def summary_pod(item: dict[str, Any]) -> dict[str, Any]:
    statuses = item.get("status", {}).get("containerStatuses", [])
    return {
        "name": item["metadata"]["name"],
        "phase": item.get("status", {}).get("phase"),
        "ready": f"{sum(1 for s in statuses if s.get('ready'))}/{len(statuses)}",
        "restarts": sum(s.get("restartCount", 0) for s in statuses),
        "node": item.get("spec", {}).get("nodeName"),
    }


def summary_node(item: dict[str, Any]) -> dict[str, Any]:
    ready = next(
        (c["status"] for c in item["status"]["conditions"] if c["type"] == "Ready"), "Unknown"
    )
    return {"name": item["metadata"]["name"], "ready": ready}


def summary_event(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": item.get("type"),
        "reason": item.get("reason"),
        "object": f"{item['involvedObject']['kind']}/{item['involvedObject']['name']}",
        "message": str(item.get("message", ""))[:300],
    }


def summary_alert(item: dict[str, Any]) -> dict[str, Any]:
    labels = item["labels"]
    return {
        "alert": labels["alertname"],
        "severity": labels.get("severity"),
        "since": item["startsAt"],
        "summary": item.get("annotations", {}).get("summary", ""),
    }

"""The real operator with EC2 and the inventory API replaced by slow, counted fakes.

Only the network is faked: `Cloud`, `Inventory`, the decision logic and the Kopf handlers are the
ones that run in production. Loaded with `kopf run -m fakes` (scale/run.py).
"""

import os
import threading
import time
import urllib.error
import zlib
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from prometheus_client import Counter

from app.controller import main
from app.controller.cloud import UID_TAG, Cloud
from app.controller.inventory import Inventory

EC2_SECONDS = float(os.environ.get("SCALE_EC2_SECONDS", "0.1"))
API_SECONDS = float(os.environ.get("SCALE_API_SECONDS", "0.025"))
KILL_FILE = Path("/tmp/kill")  # instance IDs to terminate "from outside", one per line

CALLS = Counter("scale_calls", "Calls the operator made", ["target", "operation"])


class FakeEc2:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._instances: dict[str, dict[str, Any]] = {}
        self._tokens: dict[str, str] = {}

    def _call(self, operation: str) -> None:
        CALLS.labels("ec2", operation).inc()
        time.sleep(EC2_SECONDS)
        if KILL_FILE.exists():
            with self._lock:
                for instance_id in KILL_FILE.read_text().split():
                    if instance_id in self._instances:
                        self._instances[instance_id]["State"] = {"Name": "terminated"}

    def describe_instances(self, InstanceIds: Any = None, Filters: Any = None) -> dict[str, Any]:
        self._call("DescribeInstances" if InstanceIds else "DescribeInstancesByTag")
        with self._lock:
            if InstanceIds:
                found = [self._instances[i] for i in InstanceIds if i in self._instances]
            else:
                uid = Filters[0]["Values"][0]
                found = [
                    i
                    for i in self._instances.values()
                    if i["Uid"] == uid and i["State"]["Name"] == "running"
                ]
        return {"Reservations": [{"Instances": found}]}

    def describe_instance_status(self, InstanceIds: list[str]) -> dict[str, Any]:
        self._call("DescribeInstanceStatus")
        return {"InstanceStatuses": []}

    def run_instances(self, **request: Any) -> dict[str, Any]:
        self._call("RunInstances")
        token = request["ClientToken"]
        tags = request["TagSpecifications"][0]["Tags"]
        with self._lock:
            if token not in self._tokens:
                instance_id = f"i-{zlib.crc32(token.encode()):08x}{len(self._tokens):09x}"
                self._tokens[token] = instance_id
                self._instances[instance_id] = {
                    "InstanceId": instance_id,
                    "State": {"Name": "running"},
                    "LaunchTime": datetime.now(UTC),
                    "Uid": next(t["Value"] for t in tags if t["Key"] == UID_TAG),
                }
            return {"Instances": [{"InstanceId": self._tokens[token]}]}

    def terminate_instances(self, InstanceIds: list[str]) -> None:
        self._call("TerminateInstances")
        with self._lock:
            for instance_id in InstanceIds:
                self._instances[instance_id]["State"] = {"Name": "terminated"}


deleted: set[str] = set()


def open_url(request: Any, timeout: float) -> Any:
    """Every launched server counts as registered until the operator deletes its record."""
    method, name = request.get_method(), request.full_url.rsplit("/", 1)[-1]
    CALLS.labels("inventory", method).inc()
    time.sleep(API_SECONDS)
    if method == "DELETE":
        deleted.add(name)
        return nullcontext(SimpleNamespace(status=204))
    if name in deleted:
        raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, None)  # type: ignore[arg-type]
    return nullcontext(SimpleNamespace(status=200))


_clients = (
    Cloud(FakeEc2(), "scale-test", ["subnet-a", "subnet-b"]),
    Inventory("http://fake", "none", "none", sign=lambda *_: "fake", open_url=open_url),
)
main.clients = lambda: _clients  # type: ignore[assignment]

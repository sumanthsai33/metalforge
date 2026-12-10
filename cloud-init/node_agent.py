"""What runs on every server: register with the inventory API on boot.

cloud-init installs it as a systemd service. Removing the record is the operator's job
(app/controller): a server that has crashed cannot clean up after itself.

The API identifies the caller from the instance role's signed identity, so nothing here is a
secret, and the record's owner is this instance whatever name it picks.
"""

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from app.logs import JsonFormatter
from app.signing import authorization_header

logger = logging.getLogger("metalforge.node")

IMDS = "http://169.254.169.254/latest"
# (method, path, body) -> (status code, parsed body): the one function that talks to the API.
Send = Callable[[str, str, dict[str, Any] | None], tuple[int, Any]]


def imds(path: str) -> str:
    """Read instance metadata with IMDSv2: a session token first, which the template requires."""
    token_request = urllib.request.Request(
        f"{IMDS}/api/token", method="PUT", headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}
    )
    with urllib.request.urlopen(token_request, timeout=3) as response:  # noqa: S310
        token = response.read().decode()
    request = urllib.request.Request(
        f"{IMDS}/meta-data/{path}", headers={"X-aws-ec2-metadata-token": token}
    )
    with urllib.request.urlopen(request, timeout=3) as response:  # noqa: S310
        return response.read().decode()


def record_name(instance_id: str) -> str:
    """Derived from the instance ID, so the operator finds the record without storing anything."""
    return f"node-{instance_id.removeprefix('i-')}"


def machine_facts(meminfo: str = "/proc/meminfo", root: str = "/") -> dict[str, int]:
    """What this machine has: what an operator would otherwise type into an inventory by hand."""
    with open(meminfo) as handle:
        kib = next(int(line.split()[1]) for line in handle if line.startswith("MemTotal:"))
    stat = os.statvfs(root)
    return {
        "cores": os.cpu_count() or 0,
        # MemTotal is a little under the nominal size, so round to the nearest GiB.
        "memory_gib": round(kib / 1024 / 1024),
        "storage_gb": round(stat.f_blocks * stat.f_frsize / 10**9),
    }


def make_sender(api_url: str, region: str, audience: str) -> Send:
    def send(method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        # A fresh signature per call: it is valid for 60 seconds only.
        headers = {"Authorization": authorization_header(region, audience)}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(api_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode(errors="replace")[:200]

    return send


def register(
    send: Send,
    instance_id: str,
    facts: dict[str, int],
    *,
    attempts: int = 30,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Create the record; if it already exists (a restart of this service) refresh it instead.

    The API or its database may be briefly unavailable while the fleet and the platform come up
    together, so a 5xx or a refused connection is retried, with a growing pause. Anything else
    (401, 403, 422) is a configuration error that retrying cannot fix.
    """
    name = record_name(instance_id)
    body = {"name": name, "role": "worker", "power": "on", "status": "deployed", **facts}
    for attempt in range(1, attempts + 1):
        try:
            code, _ = send("POST", "/servers", body)
            if code == 409:
                update = {k: v for k, v in body.items() if k != "name"}
                code, _ = send("PATCH", f"/servers/{name}", update)
        except (urllib.error.URLError, OSError) as error:
            code = 0
            logger.warning("API unreachable", extra={"reason": str(error)})
        if code in (200, 201):
            logger.info("registered", extra={"caller": instance_id, "status_code": code})
            return
        if code and code < 500:
            raise SystemExit(f"registration refused with {code}; not retrying")
        logger.warning(
            "registration failed", extra={"status_code": code, "reason": f"try {attempt}"}
        )
        sleep(min(5 * attempt, 30))
    raise SystemExit("could not register: the API stayed unavailable")


def main() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)

    # Written by cloud-init from the Terraform outputs; see cloud-init/node.yaml.tftpl.
    region, audience = os.environ["REGION"], os.environ["AUDIENCE"]
    send = make_sender(os.environ["API_URL"], region, audience)
    register(send, imds("instance-id"), machine_facts())


if __name__ == "__main__":
    main()

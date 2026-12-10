"""How many servers can one operator look after? Run with `make scale-test`.

Starts a throwaway k3s cluster in Docker and deploys the operator with its real manifest and image,
with fake EC2 and inventory (fakes.py). For each fleet size it measures the time to Ready, the load
once settled, the time to replace a tenth of the fleet, and the time to delete it.
"""

import argparse
import json
import logging
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
K3S = "rancher/k3s:v1.34.2-k3s1"
NAME = "metalforge-scale"
IMAGE = "docker.io/library/metalforge-scale:latest"
NODE_CPUS = "2"  # the EKS node: Python sizes its thread pool from this

log = logging.getLogger("scale")


def sh(*command: str, stdin: str | None = None, data: bytes | None = None) -> str:
    done = subprocess.run(
        command,
        input=data if data is not None else (stdin or "").encode(),
        capture_output=True,
        check=False,
    )
    if done.returncode:
        raise RuntimeError(f"{' '.join(command)}: {done.stderr.decode()[-500:]}")
    return done.stdout.decode()


def kubectl(*args: str, stdin: str | None = None) -> str:
    return sh("docker", "exec", "-i", NAME, "kubectl", *args, stdin=stdin)


def deployment() -> str:
    """The real Deployment, with the fakes mounted in and the EKS node's CPU count."""
    manifest = yaml.safe_load((ROOT / "k8s/operator/deployment.yaml").read_text())
    pod = manifest["spec"]["template"]["spec"]
    container = pod["containers"][0]
    container["image"], container["imagePullPolicy"] = IMAGE, "Never"
    container["command"][-1] = "fakes"  # was app.controller.main, which fakes.py imports
    container["env"] += [
        {"name": "PYTHONPATH", "value": "/srv:/fakes"},
        {"name": "PYTHON_CPU_COUNT", "value": NODE_CPUS},
    ]
    container["volumeMounts"] = [{"name": "fakes", "mountPath": "/fakes"}]
    container["volumeMounts"].append({"name": "tmp", "mountPath": "/tmp"})
    pod["volumes"] = [
        {"name": "fakes", "configMap": {"name": "fakes"}},
        {"name": "tmp", "emptyDir": {}},
    ]
    return yaml.safe_dump(manifest)


def start_cluster() -> None:
    log.info("starting k3s and building the image")
    sh("docker", "build", "-q", "-t", IMAGE, str(ROOT))
    sh("docker", "run", "-d", "--rm", "--privileged", "--name", NAME, K3S, "server",
       "--disable", "traefik", "--disable", "metrics-server")  # fmt: skip
    for _ in range(60):
        try:
            if " Ready" in kubectl("get", "nodes"):
                break
        except RuntimeError:
            pass
        time.sleep(3)
    with tempfile.NamedTemporaryFile() as archive:
        sh("docker", "save", "-o", archive.name, IMAGE)
        sh("docker", "exec", "-i", NAME, "ctr", "-n", "k8s.io", "images", "import", "-",
           data=Path(archive.name).read_bytes())  # fmt: skip
    kubectl("create", "namespace", "fleet")
    fakes = (ROOT / "scale/fakes.py").read_text()
    config = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "fakes", "namespace": "fleet"},
        "data": {"fakes.py": fakes},
    }
    kubectl("apply", "-f", "-", stdin=json.dumps(config))
    kubectl("-n", "fleet", "create", "configmap", "server-operator",
            "--from-literal=METALFORGE_API_URL=http://fake",
            "--from-literal=METALFORGE_LAUNCH_TEMPLATE=scale-test",
            '--from-literal=METALFORGE_SUBNET_IDS=["subnet-a","subnet-b"]')  # fmt: skip
    for name in ("crd.yaml", "rbac.yaml"):
        kubectl("apply", "-f", "-", stdin=(ROOT / "k8s/operator" / name).read_text())


def start_operator() -> None:
    kubectl("apply", "-f", "-", stdin=deployment())
    kubectl("-n", "fleet", "rollout", "restart", "deploy/server-operator")
    kubectl("-n", "fleet", "rollout", "status", "deploy/server-operator", "--timeout=120s")


def servers() -> list[tuple[str, str]]:
    """(phase, instance ID) of every Server."""
    template = '{range .items[*]}{.status.phase},{.status.instanceId}{"\\n"}{end}'
    out = kubectl("-n", "fleet", "get", "servers", "-o", f"jsonpath={template}")
    return [tuple(line.split(",", 1)) for line in out.splitlines()]  # type: ignore[misc]


def wait(condition: Any, limit: float) -> float | None:
    """Seconds until the condition held, or None if it never did within the limit."""
    started = time.monotonic()
    while time.monotonic() - started < limit:
        if condition():
            return round(time.monotonic() - started, 1)
        time.sleep(2)
    return None


def metrics() -> dict[str, float]:
    code = "import urllib.request as u; print(u.urlopen('http://127.0.0.1:9000').read().decode())"
    text = kubectl("-n", "fleet", "exec", "deploy/server-operator", "--",
                   "/venv/bin/python", "-c", code)  # fmt: skip
    values = {}
    for line in text.splitlines():
        if match := re.match(r'scale_calls_total\{operation="(\w+)",target="\w+"\} (\S+)', line):
            values[match[1]] = float(match[2])
        elif line.startswith(("process_cpu_seconds_total ", "process_resident_memory_bytes ")):
            values[line.split()[0]] = float(line.split()[1])
    return values


def restarts() -> int:
    path = "jsonpath={.items[*].status.containerStatuses[0].restartCount}"
    return sum(map(int, kubectl("-n", "fleet", "get", "pods", "-o", path).split()))


def measure(count: int, window: int) -> dict[str, Any]:
    start_operator()  # fresh counters and an empty fake fleet
    fleet = "".join(
        f"---\napiVersion: metalforge.dev/v1alpha1\nkind: Server\n"
        f"metadata: {{name: s{n:04d}, namespace: fleet}}\nspec: {{}}\n"
        for n in range(count)
    )
    kubectl("apply", "-f", "-", stdin=fleet)
    all_ready = lambda: sum(phase == "Ready" for phase, _ in servers()) == count  # noqa: E731
    result: dict[str, Any] = {"servers": count, "ready_seconds": wait(all_ready, 900)}

    time.sleep(30)  # let the start-up burst pass
    before, began = metrics(), time.monotonic()
    time.sleep(window)
    after, seconds = metrics(), time.monotonic() - began
    delta = {key: after[key] - before.get(key, 0) for key in after}
    result["seconds_between_checks"] = round(seconds * count / delta["DescribeInstances"], 1)
    result["ec2_calls_per_second"] = round(
        (delta["DescribeInstances"] + delta["DescribeInstanceStatus"]) / seconds, 1
    )
    result["api_calls_per_second"] = round(delta.get("GET", 0) / seconds, 1)
    result["cpu_cores"] = round(delta["process_cpu_seconds_total"] / seconds, 2)
    result["memory_mib"] = round(after["process_resident_memory_bytes"] / 2**20)

    victims = {instance for _, instance in servers()[::10]}
    kubectl("-n", "fleet", "exec", "-i", "deploy/server-operator", "--",
            "sh", "-c", "cat > /tmp/kill", stdin="\n".join(victims))  # fmt: skip
    replaced = lambda: all(p == "Ready" and i not in victims for p, i in servers())  # noqa: E731
    result["killed"], result["replaced_seconds"] = len(victims), wait(replaced, 900)

    started = time.monotonic()
    # --wait=false: kubectl confirms deletions one by one, long after they have happened.
    kubectl("-n", "fleet", "delete", "servers", "--all", "--wait=false")
    wait(lambda: not servers(), 900)
    result["delete_seconds"] = round(time.monotonic() - started, 1)
    result["operator_restarts"] = restarts()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--servers", type=int, nargs="+", default=[50, 250, 500])
    parser.add_argument("--window", type=int, default=90, help="seconds of steady-state load")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        start_cluster()
        for count in args.servers:
            log.info("%s", json.dumps(measure(count, args.window)))
    finally:
        subprocess.run(["docker", "rm", "-f", NAME], capture_output=True, check=False)


if __name__ == "__main__":
    main()

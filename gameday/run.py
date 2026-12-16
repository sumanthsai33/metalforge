"""Game day: break the running platform on purpose and time what happens. Run with `make game-day`.

Needs the full stack on AWS (`make up`). Each scenario says which alerts must reach Alertmanager.
Two must raise none: one lost pod or one dead server heals by itself and should wake nobody.
Alertmanager emails about 30 s after an alert reaches it (its group_wait).
"""

import argparse
import json
import logging
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import boto3

from app.signing import authorization_header

CONTEXT = "metalforge-eks-main"
REGION = "ap-south-1"
DATABASE = "metalforge-rds-inventory"
AUDIENCE = "metalforge-inventory-api"
ALERTMANAGER = "http://127.0.0.1:19093"
POLL_SECONDS = 5
RESTART_LATER_THEN_STOP = (
    "systemd-run --on-active=300 systemctl start kubelet; systemctl stop kubelet"
)

log = logging.getLogger("gameday")


@dataclass(frozen=True)
class Scenario:
    name: str
    inject: Callable[[], None]
    recovered: Callable[[], bool]
    expect: tuple[str, ...] = ()  # alert names, with severity where there are two: "Name/page"
    limit: float = 600  # seconds for the expected alerts, and again for recovery
    settle: float = 180  # with nothing expected: how long after recovery to keep listening
    tick: Callable[[], None] = lambda: None  # called on every poll while waiting for alerts
    restore: Callable[[], None] = lambda: None  # always runs, also when something goes wrong


@dataclass
class Result:
    name: str
    fired: dict[str, float] = field(default_factory=dict)  # alert -> seconds after the failure
    recovered_seconds: float | None = None
    passed: bool = False


def matches(alert: str, expected: str) -> bool:
    """An expected name matches every severity of that alert; "Name/page" only that one."""
    return expected in (alert, alert.split("/")[0])


def still_active(expected: tuple[str, ...], active: set[str]) -> set[str]:
    return {a for a in active if any(matches(a, e) for e in expected)}


def run_scenario(
    scenario: Scenario,
    alerts: Callable[[], set[str]],
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Result:
    result = Result(scenario.name)
    # An expected alert left over from the failure before would be ignored below as already
    # firing, so wait for it to clear before breaking anything.
    deadline = clock() + scenario.limit
    while left := still_active(scenario.expect, alerts()):
        if clock() >= deadline:
            raise RuntimeError(f"not injected, these never cleared: {sorted(left)}")
        sleep(POLL_SECONDS)
    before = alerts()  # an alert that was already firing proves nothing
    started = clock()

    def listen() -> None:
        for alert in alerts() - before:
            result.fired.setdefault(alert, round(clock() - started))

    def seen(expected: str) -> bool:
        return any(matches(alert, expected) for alert in result.fired)

    def recovered() -> None:
        if result.recovered_seconds is None and scenario.recovered():
            result.recovered_seconds = round(clock() - started)

    try:
        scenario.inject()
        sleep(POLL_SECONDS)  # give the failure a moment, or "recovered" is still the old state
        if scenario.expect:
            while clock() - started < scenario.limit and not all(map(seen, scenario.expect)):
                scenario.tick()
                listen()
                sleep(POLL_SECONDS)
        else:
            while clock() - started < scenario.limit and result.recovered_seconds is None:
                listen()
                recovered()
                sleep(POLL_SECONDS)
            quiet_until = clock() + scenario.settle
            while clock() < quiet_until:
                listen()
                sleep(POLL_SECONDS)
    finally:
        scenario.restore()

    deadline = clock() + scenario.limit
    while result.recovered_seconds is None and clock() < deadline:
        recovered()
        sleep(POLL_SECONDS)

    as_expected = all(map(seen, scenario.expect)) if scenario.expect else not result.fired
    result.passed = as_expected and result.recovered_seconds is not None
    return result


# --- the real platform ------------------------------------------------------------------------


def kubectl(*args: str) -> str:
    done = subprocess.run(
        ["kubectl", "--context", CONTEXT, *args], capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise RuntimeError(f"kubectl {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def get(url: str, headers: dict[str, str] | None = None) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(
            urllib.request.Request(url, headers=headers or {}), timeout=10
        ) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, ""
    except urllib.error.URLError, OSError:
        return 0, ""


def active_alerts() -> set[str]:
    code, body = get(f"{ALERTMANAGER}/api/v2/alerts?active=true")
    if code != 200:
        return set()
    return {
        "/".join(filter(None, (a["labels"]["alertname"], a["labels"].get("severity"))))
        for a in json.loads(body)
    }


class Traffic(threading.Thread):
    """Signed requests to the API, so that its error budget has something to count."""

    def __init__(self, url: str, profile: str) -> None:
        super().__init__(daemon=True)
        self.url, self.profile = url, profile
        self.codes: Counter[int] = Counter()

    def run(self) -> None:
        header, signed_at = "", 0.0
        while True:
            if time.monotonic() - signed_at > 30:  # a signature is valid for 60 s
                header = authorization_header(REGION, AUDIENCE, self.profile)
                signed_at = time.monotonic()
            self.codes[get(self.url, {"Authorization": header})[0]] += 1
            time.sleep(0.5)


class Platform:
    def __init__(self, profile: str) -> None:
        session = boto3.Session(profile_name=profile, region_name=REGION)
        self.ec2, self.rds = session.client("ec2"), session.client("rds")
        self.terminated: set[str] = set()

    def api_ready(self) -> bool:
        out = kubectl("-n", "inventory", "get", "deploy", "inventory-api",
                      "-o", "jsonpath={.status.availableReplicas}")  # fmt: skip
        return out == "2"

    def server(self, name: str) -> tuple[str, str]:
        out = kubectl("-n", "fleet", "get", "server", name, "--ignore-not-found",
                      "-o", "jsonpath={.status.phase},{.status.instanceId}")  # fmt: skip
        phase, _, instance = out.partition(",")
        return phase, instance

    def nodes_ready(self) -> bool:
        path = '{range .items[*]}{.status.conditions[?(@.type=="Ready")].status} {end}'
        return set(kubectl("get", "nodes", "-o", f"jsonpath={path}").split()) == {"True"}

    def terminate(self, name: str) -> None:
        """Terminate the instance behind a Server, if it has one we have not terminated yet."""
        instance = self.server(name)[1]
        if instance and instance not in self.terminated:
            self.terminated.add(instance)
            self.ec2.terminate_instances(InstanceIds=[instance])

    def delete_api_pod(self) -> None:
        pods = kubectl("-n", "inventory", "get", "pods", "-l", "app=inventory-api", "-o", "name")
        kubectl("-n", "inventory", "delete", pods.split()[0], "--wait=false")

    def stop_kubelet(self) -> None:
        """On a node away from what raises and sends the alert, or none could arrive."""
        path = '{range .items[*]}{.metadata.name} {.spec.nodeName}{"\\n"}{end}'
        out = kubectl("-n", "monitoring", "get", "pods", "-o", f"jsonpath={path}")
        hosts = {line.split()[0]: line.split()[1] for line in out.splitlines()}
        needed = {
            node
            for pod, node in hosts.items()
            if pod.startswith(("prometheus-", "alertmanager-", "monitoring-kube-state-metrics"))
        }
        nodes = kubectl("get", "nodes", "-o", "jsonpath={.items[*].metadata.name}").split()
        spare = [n for n in nodes if n not in needed]
        if not spare:
            raise RuntimeError(f"every node runs part of the alerting path: {sorted(needed)}")
        log.info("stopping the kubelet on %s for 5 minutes", spare[0])
        # The node restarts its own kubelet: nothing outside it could, once the kubelet is down.
        kubectl("debug", f"node/{spare[0]}", "--profile=sysadmin",
                "--image=public.ecr.aws/amazonlinux/amazonlinux:2023", "--", "chroot", "/host",
                "sh", "-c",
                RESTART_LATER_THEN_STOP)  # fmt: skip

    def delete_debug_pods(self) -> None:
        for pod in kubectl("get", "pods", "-n", "default", "-o", "name").split():
            if "node-debugger-" in pod:
                kubectl("-n", "default", "delete", pod, "--force", "--grace-period=0")

    def database_status(self) -> str:
        db = self.rds.describe_db_instances(DBInstanceIdentifier=DATABASE)["DBInstances"][0]
        return db["DBInstanceStatus"]

    def start_database(self) -> None:
        """A stopping database refuses to start, so wait until it has stopped."""
        while (status := self.database_status()) == "stopping":
            time.sleep(15)
        if status == "stopped":
            self.rds.start_db_instance(DBInstanceIdentifier=DATABASE)


def scenarios(p: Platform) -> list[Scenario]:
    first: dict[str, str] = {}

    def kill_web1() -> None:
        first["web-1"] = p.server("web-1")[1]
        p.terminate("web-1")

    def web1_replaced() -> bool:
        phase, instance = p.server("web-1")
        return phase == "Ready" and instance != first["web-1"]

    def delete_web2() -> None:  # Argo CD creates it again, with a clean history
        kubectl("-n", "fleet", "delete", "server", "web-2", "--wait=false")

    return [
        Scenario("an API pod is deleted", p.delete_api_pod, p.api_ready),
        Scenario("a server's instance is terminated", kill_web1, web1_replaced, settle=120),
        Scenario(
            "a server dies every time it is replaced",
            lambda: p.terminate("web-2"),
            lambda: p.server("web-2")[0] == "Ready",
            expect=("ServerReplacementSlow/page", "ServerGivenUp"),
            tick=lambda: p.terminate("web-2"),
            restore=delete_web2,
            limit=900,
        ),
        Scenario(
            "a node's kubelet stops",
            p.stop_kubelet,
            p.nodes_ready,
            expect=("NodeNotReady",),
            restore=p.delete_debug_pods,
        ),
        # Last: it takes the longest, and the API's error budget then has the most history.
        Scenario(
            "the database is stopped",
            lambda: void(p.rds.stop_db_instance(DBInstanceIdentifier=DATABASE)),
            lambda: p.database_status() == "available" and p.api_ready(),
            expect=("InventoryApiUnreachable/page", "InventoryApiReplicaDown"),
            restore=p.start_database,
            limit=1200,
        ),
    ]


def void(_: Any) -> None:
    pass


def notifications() -> dict[str, float]:
    """How many emails Alertmanager handed to SNS, and how many it could not."""
    totals = {"sent": 0.0, "failed": 0.0}
    for line in get(f"{ALERTMANAGER}/metrics")[1].splitlines():
        if 'integration="sns"' not in line:
            continue
        if line.startswith("alertmanager_notifications_total"):
            totals["sent"] += float(line.split()[-1])
        elif line.startswith("alertmanager_notifications_failed_total"):
            totals["failed"] += float(line.split()[-1])
    return totals


def preflight(p: Platform, traffic: Traffic, selected: list[Scenario]) -> None:
    problems = []
    if not p.api_ready():
        problems.append("the API does not have 2 ready pods")
    if not p.nodes_ready():
        problems.append("a node is not ready")
    for name in ("web-1", "web-2"):
        if p.server(name)[0] != "Ready":
            problems.append(f"server {name} is not Ready")
    if get(f"{ALERTMANAGER}/-/ready")[0] != 200:
        problems.append("Alertmanager cannot be reached")
    else:
        expected = tuple(name for s in selected for name in s.expect)
        if active := still_active(expected, active_alerts()):
            problems.append(f"alerts this run waits for are already firing: {sorted(active)}")
    time.sleep(10)
    if not traffic.codes[200] or set(traffic.codes) != {200}:
        problems.append(f"test traffic is not all succeeding: {dict(traffic.codes)}")
    if problems:
        raise SystemExit("not starting: " + "; ".join(problems))


def report(results: list[Result]) -> str:
    rows = ["| Failure | Alerts, seconds after it | Recovered after | As expected |"]
    rows.append("|---|---|---|---|")
    for r in results:
        fired = ", ".join(f"{a} {s}" for a, s in sorted(r.fired.items(), key=lambda x: x[1]))
        took = "not recovered" if r.recovered_seconds is None else f"{r.recovered_seconds} s"
        rows.append(f"| {r.name} | {fired or 'none'} | {took} | {'yes' if r.passed else 'NO'} |")
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="metalforge")
    parser.add_argument("--warmup", type=int, default=15, help="minutes of healthy traffic first")
    parser.add_argument("--only", default="", help="run only the failures whose name contains this")
    parser.add_argument("--yes", action="store_true", help="do not ask before breaking things")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    question = f"This breaks the stack in cluster {CONTEXT} on purpose. Type yes to go on: "
    if not args.yes and input(question) != "yes":
        raise SystemExit("nothing was done")

    forward = subprocess.Popen(
        ["kubectl", "--context", CONTEXT, "-n", "monitoring", "port-forward",
         "svc/monitoring-alertmanager", "19093:9093"],
        stdout=subprocess.DEVNULL,
    )  # fmt: skip
    results: list[Result] = []
    try:
        host = kubectl("-n", "inventory", "get", "ingress", "inventory-api", "-o",
                       "jsonpath={.status.loadBalancer.ingress[0].hostname}")  # fmt: skip
        traffic = Traffic(f"http://{host}/servers", args.profile)
        traffic.start()
        time.sleep(5)
        platform = Platform(args.profile)
        selected = [s for s in scenarios(platform) if args.only in s.name]
        if not selected:
            raise SystemExit(f"no failure has {args.only!r} in its name")
        preflight(platform, traffic, selected)
        log.info("healthy; sending traffic for %d minutes before the first failure", args.warmup)
        time.sleep(args.warmup * 60)
        for scenario in selected:
            log.info("--- %s", scenario.name)
            try:
                results.append(run_scenario(scenario, active_alerts))
            except Exception:  # it restored itself; the others are still worth running
                log.exception("%s could not be run", scenario.name)
                results.append(Result(scenario.name))
            log.info("%s", json.dumps(vars(results[-1])))
        log.info("emails to SNS: %s; API responses: %s", notifications(), dict(traffic.codes))
    finally:
        forward.terminate()
        if results:
            log.info("results:\n%s", report(results))


if __name__ == "__main__":
    main()

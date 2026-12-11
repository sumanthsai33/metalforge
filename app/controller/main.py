"""The Kopf layer: Kubernetes calls these functions, and they run one pass (execute.py).

    kopf run -m app.controller.main --namespace fleet --log-format json

Kopf watches the `Server` resources, calls `tick` for each on a timer and `delete` when one is
removed, and holds a finalizer so a resource cannot disappear while its instance still exists.
"""

from datetime import UTC, datetime
from functools import cache
from typing import Any

import boto3
import kopf
from prometheus_client import Counter, Histogram, start_http_server
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.controller.cloud import Cloud
from app.controller.execute import from_resource, run_once, to_resource
from app.controller.inventory import Inventory
from app.controller.reconcile import Finished, GiveUp, Launch, Retire

RESOURCE = ("metalforge.dev", "v1alpha1", "servers")
INTERVAL = 15.0  # seconds between looks at each Server
METRICS_PORT = 9000

LAUNCHES = Counter("metalforge_server_launches", "Instances launched")
REPLACEMENTS = Counter("metalforge_server_replacements", "Instances replaced")
GIVEN_UP = Counter("metalforge_server_given_up", "Servers marked Failed")
# The replacement SLI. Both series exist from the start, so the first "late" shows as an increase.
OUTCOMES = Counter(
    "metalforge_server_replacement_results", "Replacements judged against the target", ["result"]
)
for _result in ("in_time", "late"):
    OUTCOMES.labels(_result)
REPLACEMENT_SECONDS = Histogram(
    "metalforge_server_replacement_seconds",
    "From noticing a dead server to its replacement being Ready",
    buckets=(30, 60, 90, 120, 180, 300, 600, 1800),
)


class OperatorSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="METALFORGE_")

    aws_region: str = "ap-south-1"
    api_url: str
    auth_audience: str = "metalforge-inventory-api"
    launch_template: str
    subnet_ids: list[str]


@cache
def clients() -> tuple[Cloud, Inventory]:
    """Built on first use, so importing this module needs no AWS and no settings."""
    settings = OperatorSettings()  # type: ignore[call-arg]
    ec2 = boto3.client("ec2", region_name=settings.aws_region)
    return (
        Cloud(ec2, settings.launch_template, settings.subnet_ids),
        Inventory(settings.api_url, settings.aws_region, settings.auth_audience),
    )


@kopf.on.startup()
def configure(settings: kopf.OperatorSettings, **_: Any) -> None:
    settings.persistence.finalizer = "metalforge.dev/instance"
    # Kopf's own bookkeeping goes in annotations; .status holds only what is documented in the CRD.
    settings.persistence.progress_storage = kopf.AnnotationsProgressStorage()
    settings.persistence.diffbase_storage = kopf.AnnotationsDiffBaseStorage()
    start_http_server(METRICS_PORT)  # /metrics; liveness is Kopf's own /healthz


@kopf.timer(*RESOURCE, interval=INTERVAL)
def tick(
    uid: str,
    name: str,
    spec: dict[str, Any],
    status: dict[str, Any],
    body: dict[str, Any],
    patch: Any,
    logger: Any,
    **_: Any,
) -> None:
    cloud, inventory = clients()
    result = run_once(
        uid, name, dict(spec), from_resource(dict(status)), cloud, inventory, datetime.now(UTC)
    )
    match result.action:
        case Launch():
            LAUNCHES.inc()
            kopf.info(body, reason="Launched", message=f"launched {result.status.instance_id}")
        case Retire(instance_id, reason):
            REPLACEMENTS.inc()
            kopf.warn(body, reason="Replacing", message=f"{instance_id}: {reason}")
        case GiveUp(reason):
            GIVEN_UP.inc()
            kopf.warn(body, reason="Failed", message=reason)
        case _:
            logger.debug("%s", result.action)
    if result.outcome:
        OUTCOMES.labels(result.outcome).inc()
    if result.seconds is not None:
        REPLACEMENT_SECONDS.observe(result.seconds)
    patch.status.update(to_resource(result.status))
    patch.status["phase"] = result.phase


@kopf.on.delete(*RESOURCE)
def delete(
    uid: str, name: str, spec: dict[str, Any], status: dict[str, Any], patch: Any, **_: Any
) -> None:
    cloud, inventory = clients()
    result = run_once(
        uid,
        name,
        dict(spec),
        from_resource(dict(status)),
        cloud,
        inventory,
        datetime.now(UTC),
        deleting=True,
    )
    patch.status["phase"] = result.phase
    if not isinstance(result.action, Finished):
        raise kopf.TemporaryError("waiting for the instance and its record to go", delay=10)


@kopf.on.update(*RESOURCE, field="spec")
def spec_changed(patch: Any, **_: Any) -> None:
    """Changing the spec is how a person says "try again" after the operator gave up."""
    patch.status["failed"] = None
    patch.status["replacedAt"] = []

"""The container images the tests run: pinned by digest, pulled with retries and a fallback.

CI went red twice on one registry: a 500 from public.ecr.aws, then its anonymous "Data limit
exceeded" (GitHub's runners share addresses). Each image is pinned by digest, so any source must
serve the same bytes or Docker refuses it. A source is tried three times, 5 s and 15 s apart,
then the next one. Only PostgreSQL has a second official source with the same digest.
"""

import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

WAITS = (5.0, 15.0)  # seconds before the second and the third try of one source


@dataclass(frozen=True)
class Image:
    tag: str  # what the digest was read from, for people
    digest: str
    sources: tuple[str, ...]  # repositories that serve this digest, tried in order


POSTGRES = Image(
    "postgres:18-alpine",
    "sha256:8b91ad9fee480dd9c050dd82285299bd6922db2a7cf19afb00fdb936ec561ce5",
    ("public.ecr.aws/docker/library/postgres", "docker.io/library/postgres"),
)
AMAZON_LINUX = Image(  # what the servers run
    "amazonlinux:2023",
    "sha256:9e9af0f7601231ecd771b27e649d6a6e857f3b527d269950c648cc5eaf4cfa1f",
    ("public.ecr.aws/amazonlinux/amazonlinux",),
)
SLOTH = Image(
    "sloth:v0.16.0",
    "sha256:f0f0075b0d45c1cf684e92947508cc1d5bf573925f785f803a439b2306c8b9a5",
    ("ghcr.io/slok/sloth",),
)
PROMETHEUS = Image(
    "prometheus:v3.16.0",
    "sha256:e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06",
    ("docker.io/prom/prometheus",),
)


class RegistryUnavailable(RuntimeError):
    """An image could not be pulled from any source."""


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def pull(
    image: Image,
    waits: Sequence[float] = WAITS,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] = run,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Returns a reference to the image that is now on this machine."""
    refs = [f"{source}@{image.digest}" for source in image.sources]
    for ref in refs:
        if runner(["docker", "image", "inspect", ref]).returncode == 0:
            return ref  # already here
    last = "no output"
    for ref in refs:
        for wait in (*waits, None):
            done = runner(["docker", "pull", "-q", ref])
            if done.returncode == 0:
                return ref
            last = (done.stderr.strip().splitlines() or ["no output"])[-1]
            if wait is not None:
                sleep(wait)
    tries = len(refs) * (len(waits) + 1)
    raise RegistryUnavailable(f"could not pull {image.tag} in {tries} tries: {last}")

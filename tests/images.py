"""Pull the container images the tests run, retrying a registry's brief failure.

Once CI went red because public.ecr.aws answered one pull with a 500. A pull 5 s later would
have worked, so each image gets three tries before the test fails with one clear line.
"""

import subprocess
import time
from collections.abc import Callable, Sequence

WAITS = (5.0, 15.0)  # seconds before the second and the third try


class RegistryUnavailable(RuntimeError):
    """An image could not be pulled after every try."""


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def pull(
    image: str,
    waits: Sequence[float] = WAITS,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] = run,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    if runner(["docker", "image", "inspect", image]).returncode == 0:
        return  # already on this machine
    for wait in (*waits, None):
        done = runner(["docker", "pull", "-q", image])
        if done.returncode == 0:
            return
        if wait is None:
            last = (done.stderr.strip().splitlines() or ["no output"])[-1]
            raise RegistryUnavailable(f"could not pull {image} in {len(waits) + 1} tries: {last}")
        sleep(wait)

"""`make down` must never destroy the cluster while server instances still exist."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def make_down(tmp_path: Path, instances: str, aws_exit: int = 0) -> tuple[int, list[str]]:
    """Run `make down` with every cloud tool replaced by a stub that records its arguments.

    HOME is empty too, so even a real tool would find no credentials and no cluster.
    """
    log = tmp_path / "calls"
    for tool in ("aws", "kubectl", "terraform", "helm"):
        then = f'echo "{instances}"\nexit {aws_exit}' if tool == "aws" else "exit 0"
        stub = tmp_path / tool
        stub.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{log}"\n{then}\n')
        stub.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    done = subprocess.run(
        ["make", "down"],
        cwd=ROOT,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    return done.returncode, log.read_text().splitlines()


def destroyed(calls: list[str]) -> list[str]:
    return [c.split()[1].rsplit("/", 1)[-1] for c in calls if c.endswith(" destroy")]


def test_down_destroys_the_layers_in_order_once_the_servers_are_gone(tmp_path: Path) -> None:
    code, calls = make_down(tmp_path, instances="")
    assert code == 0
    assert destroyed(calls) == ["platform", "fleet", "data", "eks", "network"]


@pytest.mark.parametrize(("instances", "aws_exit"), [("i-0123", 0), ("", 255)])
def test_down_stops_if_a_server_is_left_or_aws_cannot_say(
    tmp_path: Path, instances: str, aws_exit: int
) -> None:
    code, calls = make_down(tmp_path, instances, aws_exit)
    assert code != 0
    assert destroyed(calls) == []

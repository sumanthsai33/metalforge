"""The alert rules fire when they should, and only then (needs Docker)."""

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import yaml

from tests.images import PROMETHEUS, SLOTH, pull

ROOT = Path(__file__).parent.parent
SLO = ROOT / "k8s" / "slo"


def docker(*args: str) -> str:
    done = subprocess.run(
        ["docker", "run", "--rm", *args], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def documents(text: str) -> list[dict[str, Any]]:
    return [d for d in yaml.safe_load_all(text) if d]


def test_the_committed_rules_are_what_sloth_generates_from_the_slos() -> None:
    generated = docker("-v", f"{SLO}:/slo:ro", pull(SLOTH), "generate", "-i", "/slo/slos.yaml")
    assert documents(generated) == documents((SLO / "rules.yaml").read_text())


def test_alerts(tmp_path: Path) -> None:
    # promtool wants a plain rules file, not the Kubernetes objects Prometheus Operator reads.
    files = (SLO / "rules.yaml", ROOT / "k8s" / "monitoring" / "alerts.yaml")
    groups = [g for f in files for d in documents(f.read_text()) for g in d["spec"]["groups"]]
    (tmp_path / "rules.yaml").write_text(yaml.safe_dump({"groups": groups}))
    shutil.copy(ROOT / "tests" / "slo" / "cases.yaml", tmp_path)
    docker(
        "--user", str(os.getuid()), "-v", f"{tmp_path}:/slo:ro", "-w", "/slo",
        "--entrypoint", "promtool", pull(PROMETHEUS), "test", "rules", "cases.yaml",
    )  # fmt: skip

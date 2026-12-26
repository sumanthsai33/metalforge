"""`make pin-check` catches an image pin older than the code (decision 020).

On the live stack the cluster ran an image from before the approval code, and nothing said so.
Each test builds a throwaway Git repository with the real Makefile, Dockerfile and pins.
"""

import re
import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
PINS = ("k8s/inventory-api/kustomization.yaml", "k8s/operator/kustomization.yaml")


def sh(repo: Path, *command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False)


def commit(repo: Path, path: str, text: str) -> str:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text)
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-q", "-m", f"change {path}")
    return sh(repo, "git", "rev-parse", "HEAD").stdout.strip()


def repo_pinned_to_its_first_commit(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    sh(repo, "git", "init", "-q")
    sh(repo, "git", "config", "user.email", "test@example.com")
    sh(repo, "git", "config", "user.name", "test")
    for name in ("Makefile", "Dockerfile", *PINS):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, repo / name)
    built = commit(repo, "app/main.py", "v1\n")
    for name in PINS:  # pin the image "CI built" from that commit
        path = repo / name
        path.write_text(re.sub(r"newTag: \S+", f"newTag: {built}", path.read_text()))
    commit(repo, "docs/pin.md", "pinned\n")
    return repo


def test_both_apps_run_the_same_pinned_image() -> None:
    images = [yaml.safe_load((ROOT / p).read_text())["images"] for p in PINS]
    assert images[0] == images[1]
    assert re.fullmatch(r"[0-9a-f]{40}", images[0][0]["newTag"])  # a commit, never "latest"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", images[0][0]["digest"])


def test_a_pin_passes_while_only_files_outside_the_image_change(tmp_path: Path) -> None:
    repo = repo_pinned_to_its_first_commit(tmp_path)
    commit(repo, "tests/test_more.py", "x\n")
    commit(repo, "agent/run.py", "x\n")  # the agent runs on a laptop, not from the image

    done = sh(repo, "make", "-s", "pin-check")
    assert done.returncode == 0, done.stdout + done.stderr


def test_code_that_goes_into_the_image_makes_the_pin_stale(tmp_path: Path) -> None:
    repo = repo_pinned_to_its_first_commit(tmp_path)
    commit(repo, "app/main.py", "v2\n")

    done = sh(repo, "make", "-s", "pin-check")
    assert done.returncode != 0
    assert "make pin" in done.stdout and "app/main.py" in done.stdout


def test_a_dockerfile_change_makes_the_pin_stale(tmp_path: Path) -> None:
    repo = repo_pinned_to_its_first_commit(tmp_path)
    commit(repo, "Dockerfile", (ROOT / "Dockerfile").read_text() + "# changed\n")

    assert sh(repo, "make", "-s", "pin-check").returncode != 0


def test_deploy_runs_the_check_first() -> None:
    makefile = (ROOT / "Makefile").read_text()
    assert re.search(r"^deploy: pin-check\b", makefile, re.MULTILINE)

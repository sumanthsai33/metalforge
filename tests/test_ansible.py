"""The hardening role is clean, applies on Amazon Linux 2023 and changes nothing the second time."""

import re
import subprocess
import sys
from pathlib import Path

from tests.images import pull

ROOT = Path(__file__).parent.parent
ANSIBLE = ROOT / "ansible"
IMAGE = "public.ecr.aws/amazonlinux/amazonlinux:2023"  # what the servers run

# The container has no systemd or writable kernel settings, so the role skips those tasks there.
SCRIPT = """
set -e
dnf install -y ansible-core >/dev/null 2>&1
cd /ansible
ansible-playbook -i localhost, hardening.yml | grep 'localhost *:' | sed 's/^/first: /'
ansible-playbook -i localhost, hardening.yml | grep 'localhost *:' | sed 's/^/second: /'
grep -q 'kernel.kptr_restrict = 2' /etc/sysctl.d/90-metalforge.conf
grep -q 'DynamicUser=yes' /etc/systemd/system/metalforge-register.service.d/10-sandbox.conf
grep -q 'upgrade_type = security' /etc/dnf/automatic.conf
"""


def test_ansible_lint_passes_the_production_profile() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "ansiblelint", str(ANSIBLE)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_role_applies_and_a_second_run_changes_nothing() -> None:
    pull(IMAGE)
    done = subprocess.run(
        ["docker", "run", "--rm", "-v", f"{ANSIBLE}:/ansible:ro", IMAGE, "sh", "-c", SCRIPT],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    recap = {
        run: dict(re.findall(r"(\w+)=(\d+)", line))
        for line in done.stdout.splitlines()
        for run in ("first", "second")
        if line.startswith(f"{run}:")
    }
    assert recap["first"]["failed"] == "0" and int(recap["first"]["changed"]) > 0
    assert recap["second"]["failed"] == "0" and recap["second"]["changed"] == "0"


def test_the_agent_sandbox_leaves_proc_readable() -> None:
    # The first real server showed it: ProcSubset=pid hid /proc/meminfo, which the agent reads.
    sandbox = (ANSIBLE / "roles/hardening/files/agent-sandbox.conf").read_text()
    assert "ProcSubset" not in sandbox.replace("# Not ProcSubset=pid", "")
    assert "/proc/meminfo" in (ROOT / "cloud-init" / "node_agent.py").read_text()

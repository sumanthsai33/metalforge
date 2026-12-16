"""Every alert has a runbook, and every runbook is about a real alert and has the same shape."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parent.parent
RUNBOOKS = sorted((ROOT / "agent" / "runbooks").glob("*.md"))
SECTIONS = ("## Check (read only)", "## Usual causes", "## Proposed fix (needs a human)")


def front_matter(path: Path) -> dict[str, Any]:
    _, header, _ = path.read_text().split("---\n", 2)
    return yaml.safe_load(header)


def real_alerts() -> set[str]:
    names: set[str] = set()
    for file in (ROOT / "k8s" / "monitoring" / "alerts.yaml", ROOT / "k8s" / "slo" / "rules.yaml"):
        for doc in yaml.safe_load_all(file.read_text()):
            for group in (doc or {}).get("spec", {}).get("groups", []):
                names |= {rule["alert"] for rule in group["rules"] if "alert" in rule}
    return names


def test_every_alert_has_a_runbook() -> None:
    covered = {a for path in RUNBOOKS for a in front_matter(path)["alerts"]}
    assert real_alerts() - covered == set()


def test_runbooks_name_only_alerts_that_exist() -> None:
    for path in RUNBOOKS:
        assert set(front_matter(path)["alerts"]) <= real_alerts(), path.name


def test_every_runbook_has_a_title_and_the_same_sections() -> None:
    assert len(RUNBOOKS) >= 8
    for path in RUNBOOKS:
        assert front_matter(path)["title"], path.name
        text = path.read_text()
        assert all(section in text for section in SECTIONS), path.name

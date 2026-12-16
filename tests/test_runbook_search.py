"""The right runbook is found from what an alert or a log line actually says."""

from pathlib import Path

import yaml

from agent.search import Index, load, search, tokens

ROOT = Path(__file__).parent.parent

# Lines the platform really produces, and the runbook that explains each.
LOG_LINES = {
    "failed calling webhook: no endpoints available for kyverno-svc": "kyverno-blocking-pods",
    "the image is not signed by the CI workflow of this repository": "unsigned-image-refused",
    "Node ip-10-20-27-54 is not ready": "node-not-ready",
    "instance status check failed but the instance is still running": "server-hung",
    "password authentication failed for user inventory_app": "database-down",
    "metalforge-register.service failed: FileNotFoundError /proc/meminfo": "server-given-up",
}


def alert_summaries() -> dict[str, str]:
    summaries: dict[str, str] = {}
    for file in (ROOT / "k8s" / "monitoring" / "alerts.yaml", ROOT / "k8s" / "slo" / "rules.yaml"):
        for doc in yaml.safe_load_all(file.read_text()):
            for group in (doc or {}).get("spec", {}).get("groups", []):
                for rule in group["rules"]:
                    if "alert" in rule:
                        summaries[rule["alert"]] = rule["annotations"]["summary"]
    return summaries


def test_camel_case_alert_names_become_words() -> None:
    assert tokens("ServerGivenUp") == tokens("server given up")


def test_the_runbook_for_each_alert_is_in_the_top_three_from_its_own_summary() -> None:
    books = load()
    index = Index(books)
    for alert, summary in alert_summaries().items():
        wanted = {b.name for b in books if alert in b.alerts}
        found = {hit.runbook.name for hit in index.search(f"{alert}: {summary}", 3)}
        assert wanted & found, f"{alert}: wanted one of {wanted}, got {found}"


def test_the_first_hit_is_right_for_most_alerts() -> None:
    books = load()
    index = Index(books)
    summaries = alert_summaries()
    right = sum(
        index.search(f"{alert}: {text}", 1)[0].runbook.name
        in {b.name for b in books if alert in b.alerts}
        for alert, text in summaries.items()
    )
    assert right / len(summaries) >= 0.85


def test_the_runbook_for_a_log_line_is_in_the_top_two() -> None:
    for line, expected in LOG_LINES.items():
        assert expected in [h.runbook.name for h in search(line, 2)], line


def test_a_query_that_matches_nothing_returns_nothing() -> None:
    assert search("zzzz qqqq") == []


def test_the_same_query_always_ranks_the_same() -> None:
    assert search("server keeps failing") == search("server keeps failing")

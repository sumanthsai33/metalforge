"""The agent's reasoner: fixed rules, no language model, so every answer can be explained.

It reads the alerts, searches the runbooks once per alert, takes the best hit for the most
severe alert, and maps that runbook to a fix. Its accuracy on the saved incidents is the floor
CI holds it to (decision 019); a model back end would plug into the same interface and be graded
against the same incidents.
"""

import json
from typing import Any

from agent.model import Call, Step

FIX_FOR = {
    "server-given-up": "retry_server",
    "server-hung": "replace_server",
    "database-down": "start_database",
    "node-not-ready": "replace_node",
}


# A server the operator gave up on is the reason its replacement is slow, not a second problem.
EXPLAINS = {"ServerGivenUp": {"ServerReplacementSlow"}}


def results(messages: list[dict[str, Any]]) -> list[Any]:
    """The tool results in the latest user message, in the order they were asked.

    A tool that failed comes back as plain error text, not JSON. It is kept as {"error": text},
    so one broken tool (on the live stack: nodes the role could not list) cannot end the
    investigation.
    """
    found = []
    for block in messages[-1]["content"]:
        if "toolResult" not in block:
            continue
        result = block["toolResult"]
        text = result["content"][0]["text"]
        try:
            value = json.loads(text) if result.get("status") != "error" else None
        except json.JSONDecodeError:
            value = None
        found.append(value if isinstance(value, dict) else {"error": text[:200]})
    return found


class BaselineModel:
    def step(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Step:
        turn = sum(1 for m in messages if m["role"] == "assistant")
        if turn == 0:
            return Step(calls=[Call("b0", "active_alerts", {})])
        if turn == 1:
            first = results(messages)[0]
            if "error" in first:  # blind to the alerts: say so rather than report all clear
                evidence = f"active_alerts failed: {first['error']}"
                return Step(text=self.answer(None, evidence, None, "escalate", None))
            alerts = first["items"]
            if not alerts:
                return Step(text=self.answer(None, "no alert is firing", None, "none", None))
            calls = [
                Call(f"s{i}", "search_runbooks", {"query": f"{a['alert']}: {a['summary']}"})
                for i, a in enumerate(alerts)
            ]
            calls += [Call("r", "list_server_resources", {}), Call("n", "list_nodes", {})]
            return Step(calls=calls)
        return Step(text=self.conclude(messages))

    def conclude(self, messages: list[dict[str, Any]]) -> str:
        alerts = self.alerts_seen(messages)
        found = results(messages)
        hits = [h.get("hits", []) for h in found[:-2]]
        servers, nodes = found[-2].get("items", []), found[-1].get("items", [])
        # Most severe alert first: a page outranks a ticket. Between equals, an alert that another
        # one explains goes last: on the live stack both paged, and list order picked "escalate".
        explained = {x for a in alerts for x in EXPLAINS.get(a["alert"], ())}
        order = sorted(
            range(len(alerts)),
            key=lambda i: (alerts[i]["severity"] != "page", alerts[i]["alert"] in explained),
        )
        top = next((hits[i] for i in order if hits[i]), [])
        runbook = top[0]["runbook"] if top else None
        fix = FIX_FOR.get(runbook or "", "escalate")
        target = None
        if fix in {"retry_server", "replace_server"}:
            bad = [s["name"] for s in servers if s["phase"] != "Ready"]
            target = bad[0] if bad else None
        if fix == "replace_node":
            bad = [n["name"] for n in nodes if n["ready"] != "True"]
            target = bad[0] if bad else None
        if fix in FIX_FOR.values() and target is None and fix != "start_database":
            fix = "escalate"
        evidence = f"alerts firing: {', '.join(a['alert'] for a in alerts)}"
        failed = sum(1 for f in found if "error" in f)
        if failed:
            evidence += f"; {failed} tool call(s) failed"
        return self.answer(runbook, evidence, top[0]["title"] if top else None, fix, target)

    def alerts_seen(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        first = messages[2]["content"][0]["toolResult"]["content"][0]["text"]
        return list(json.loads(first)["items"])

    def answer(
        self, runbook: str | None, evidence: str, title: str | None, fix: str, target: str | None
    ) -> str:
        cause = title or "the platform shows nothing wrong that needs a person"
        body = {
            "cause": cause,
            "evidence": [evidence],
            "runbook": runbook,
            "fix": fix,
            "target": target,
        }
        return json.dumps(body)

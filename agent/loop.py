"""The agent loop: ask the model, run the tools it asks for, repeat until it gives a proposal.

The loop is the only thing between the model and the tools, so it is where the limits live:
a tool outside the offered list is refused, the number of model turns is capped, and the final
answer must be a valid proposal from the fixed menu.
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol

from agent.model import Call, Model
from agent.proposal import MENU, Proposal, ProposalError, parse

log = logging.getLogger("agent")
MAX_STEPS = 8
SYSTEM = f"""You are an SRE assistant for MetalForge, a self-healing server fleet on AWS.
You can only look: every tool is read-only, and you cannot change anything. A human decides
whether your proposal is carried out.

How to work:
1. Call active_alerts first. If nothing is firing, check list_server_resources and list_pods
   once to confirm the platform is healthy, then answer with fix "none".
2. Search the runbooks once per alert, using the text "<alert name>: <summary>". Do not join
   several alerts into one search: they drown each other.
3. Check the facts the runbook names with the other tools before you decide. Use only what the
   tools returned. If the evidence does not support a cause, say so and choose "escalate".
4. Finish with ONE JSON object and nothing else:
   {{"cause": "...", "evidence": ["one fact the tools showed", "..."],
    "runbook": "<runbook name or null>", "fix": "<one name from the menu>",
    "target": "<server or node name, only for fixes that need one>"}}

The menu of fixes (you may not invent another):
{chr(10).join(f"- {name}: {text}" for name, text in MENU.items())}
"""


class ToolBox(Protocol):
    def specs(self) -> list[dict[str, Any]]: ...
    def call(self, name: str, arguments: dict[str, Any]) -> str: ...


class McpToolBox:
    """The read-only MCP server, used in the same process."""

    def __init__(self, server: Any) -> None:
        self.server = server

    def specs(self) -> list[dict[str, Any]]:
        tools = asyncio.run(self.server.list_tools())
        return [
            {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
            for t in tools
        ]

    def call(self, name: str, arguments: dict[str, Any]) -> str:
        result = asyncio.run(self.server.call_tool(name, arguments))
        return "\n".join(c.text for c in result.content if hasattr(c, "text"))


class AgentError(RuntimeError):
    """The agent did not reach a valid proposal."""


@dataclass
class Investigation:
    proposal: Proposal
    steps: int
    tool_calls: list[str] = field(default_factory=list)


def run_tool(box: ToolBox, allowed: set[str], call: Call) -> dict[str, Any]:
    if call.name not in allowed:
        text, status = f"{call.name} is not an available tool. Tools: {sorted(allowed)}", "error"
    else:
        try:
            text, status = box.call(call.name, call.arguments), "success"
        except Exception as error:  # a failed look is information for the model, not a crash
            text, status = f"{call.name} failed: {error}", "error"
    log.info("tool call", extra={"reason": f"{call.name} {status}"})
    return {"toolResult": {"toolUseId": call.id, "content": [{"text": text}], "status": status}}


def investigate(model: Model, box: ToolBox, max_steps: int = MAX_STEPS) -> Investigation:
    tools = box.specs()
    allowed = {t["name"] for t in tools}
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": [{"text": "Investigate the platform now."}]}
    ]
    used: list[str] = []
    for number in range(1, max_steps + 1):
        step = model.step(SYSTEM, messages, tools)
        messages.append(step.message())
        if step.calls:
            used += [c.name for c in step.calls]
            results = [run_tool(box, allowed, c) for c in step.calls]
            messages.append({"role": "user", "content": results})
            continue
        try:
            return Investigation(parse(step.text), number, used)
        except ProposalError as error:
            log.warning("invalid proposal", extra={"reason": str(error)[:200]})
            retry = f"That is not a valid proposal ({error}). Reply with the JSON object only."
            messages.append({"role": "user", "content": [{"text": retry}]})
    raise AgentError(f"no valid proposal within {max_steps} steps")


def dump(investigation: Investigation) -> str:
    return json.dumps(
        {
            **investigation.proposal.model_dump(),
            "steps": investigation.steps,
            "tools_used": investigation.tool_calls,
        },
        indent=2,
    )

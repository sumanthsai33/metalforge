"""The model behind the agent. The loop talks to this interface and never knows which it has.

Messages are a role and a list of content blocks (text, a tool request, a tool result), the layout
tool-calling model APIs use, so a model back end can plug in without changing the loop.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Step:
    """What the model did this turn: asked for tools, or gave text (its final answer)."""

    calls: list[Call] = field(default_factory=list)
    text: str = ""

    def message(self) -> dict[str, Any]:
        blocks: list[dict[str, Any]] = [{"text": self.text}] if self.text else []
        blocks += [
            {"toolUse": {"toolUseId": c.id, "name": c.name, "input": c.arguments}}
            for c in self.calls
        ]
        return {"role": "assistant", "content": blocks}


class Model(Protocol):
    def step(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Step: ...

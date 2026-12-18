"""The model behind the agent. The loop talks to this interface and never knows which it has.

Messages use the Bedrock Converse layout (a role and a list of content blocks), because it is
what the real back end needs; the scripted and baseline models read and write the same layout.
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


class BedrockModel:
    """Claude on Amazon Bedrock through the Converse API."""

    def __init__(self, client: Any, model_id: str, max_tokens: int = 1024) -> None:
        self.client, self.model_id, self.max_tokens = client, model_id, max_tokens

    def step(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> Step:
        specs = [
            {
                "toolSpec": {
                    "name": t["name"],
                    "description": t["description"],
                    "inputSchema": {"json": t["input_schema"]},
                }
            }
            for t in tools
        ]
        reply = self.client.converse(
            modelId=self.model_id,
            system=[{"text": system}],
            messages=messages,
            toolConfig={"tools": specs},
            inferenceConfig={"maxTokens": self.max_tokens, "temperature": 0},
        )
        blocks = reply["output"]["message"]["content"]
        return Step(
            calls=[
                Call(b["toolUse"]["toolUseId"], b["toolUse"]["name"], b["toolUse"]["input"])
                for b in blocks
                if "toolUse" in b
            ],
            text="".join(b["text"] for b in blocks if "text" in b),
        )

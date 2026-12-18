"""What the agent hands to a human: a diagnosis and one fix from a short fixed menu.

The agent cannot write a command. It can only pick one of these names, and a person decides
whether anything happens (decisions 017 and 018).
"""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agent.search import load

Fix = Literal[
    "none", "start_database", "retry_server", "replace_server", "replace_node", "escalate"
]
NEEDS_TARGET = {"retry_server", "replace_server", "replace_node"}
MENU = {
    "none": "nothing to do: the platform already healed itself",
    "start_database": "start the stopped RDS database",
    "retry_server": "change a failed Server's spec so the operator tries again",
    "replace_server": "terminate a hung server's instance so the operator replaces it",
    "replace_node": "replace a Kubernetes node that is not ready",
    "escalate": "no safe fix in this menu: a person must investigate",
}


class ProposalError(ValueError):
    """The model's answer is not a valid proposal."""


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cause: str = Field(min_length=10)
    evidence: list[str] = Field(min_length=1)  # what the tools showed, one fact per line
    runbook: str | None
    fix: Fix
    target: str | None = None  # the server or node the fix is for

    @model_validator(mode="after")
    def check(self) -> Proposal:
        if self.runbook is not None and self.runbook not in {b.name for b in load()}:
            raise ValueError(f"runbook {self.runbook!r} does not exist")
        if self.fix in NEEDS_TARGET and not self.target:
            raise ValueError(f"fix {self.fix!r} needs a target")
        if self.fix not in NEEDS_TARGET and self.target:
            raise ValueError(f"fix {self.fix!r} takes no target")
        return self


def parse(text: str) -> Proposal:
    """Read the JSON object in the model's final message."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ProposalError("no JSON object found")
    try:
        return Proposal.model_validate(json.loads(text[start : end + 1]))
    except (json.JSONDecodeError, ValidationError) as error:
        raise ProposalError(str(error)) from error

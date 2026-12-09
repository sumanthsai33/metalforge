"""API schemas for the server inventory."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

# Same shape as a hostname label: lowercase letters, digits, inner hyphens.
NAME_PATTERN = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"
# An EC2 instance ID. It is also the session name of an instance's role, so it is what the API
# compares against to decide whose record is whose (decision 011).
INSTANCE_ID_PATTERN = r"^i-[0-9a-f]{8,17}$"


class Power(StrEnum):
    ON = "on"
    OFF = "off"
    UNKNOWN = "unknown"


class Status(StrEnum):
    NEW = "new"
    PROVISIONING = "provisioning"
    DEPLOYED = "deployed"
    RETIRED = "retired"


class Server(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=NAME_PATTERN)
    role: str = "unassigned"
    power: Power = Power.UNKNOWN
    status: Status = Status.NEW
    cores: int = Field(default=0, ge=0)
    memory_gib: int = Field(default=0, ge=0)
    storage_gb: int = Field(default=0, ge=0)
    # The EC2 instance behind this record; None for a server that is not an instance.
    instance_id: str | None = Field(default=None, pattern=INSTANCE_ID_PATTERN)


class ServerUpdate(BaseModel):
    """Partial update. Omitted fields stay as they are; name cannot change."""

    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    power: Power | None = None
    status: Status | None = None
    cores: int | None = Field(default=None, ge=0)
    memory_gib: int | None = Field(default=None, ge=0)
    storage_gb: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def reject_explicit_null(self) -> Self:
        nulls = sorted(f for f in self.model_fields_set if getattr(self, f) is None)
        if nulls:
            raise ValueError(f"fields cannot be null: {', '.join(nulls)}")
        return self

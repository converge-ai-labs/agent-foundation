"""Explicit operation groups and effects for internal platform tools."""

from dataclasses import dataclass
from importlib.resources import files
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

type PlatformGroup = Literal[
    "agents",
    "models",
    "connections",
    "skills",
    "environment_templates",
    "environments",
    "providers",
    "execution",
    "execution_control",
    "schedules",
    "usage",
    "subscriptions",
    "egress_credentials",
]

PLATFORM_GROUPS: tuple[PlatformGroup, ...] = (
    "agents",
    "models",
    "connections",
    "skills",
    "environment_templates",
    "environments",
    "providers",
    "execution",
    "execution_control",
    "schedules",
    "usage",
    "subscriptions",
    "egress_credentials",
)
PLATFORM_METADATA = "x-a13n-platform"


@dataclass(frozen=True, slots=True)
class PlatformAccess:
    """Selected operations and execution origin carried by an authenticated credential."""

    groups: frozenset[PlatformGroup]
    run_id: str
    attempt_id: str


class PlatformOperation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    group: PlatformGroup
    effect: Literal["read", "write"]


class PlatformTool(PlatformOperation):
    """An admitted operation as an agent tool, keyed by its MCP tool name."""

    key: str
    summary: str


# Generated from explicitly owned platform tool definitions; independent of OpenAPI admission.
PLATFORM_TOOLS = TypeAdapter(tuple[PlatformTool, ...]).validate_json(
    files("a13n_service.infra").joinpath("platform_tools.json").read_bytes()
)

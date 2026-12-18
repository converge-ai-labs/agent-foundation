"""Native accessibility reference identity shared with environment validation."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

type AccessibilityBackend = Literal["ax", "uia", "atspi"]
type NativeHandle = Annotated[str, Field(min_length=1, max_length=128)]


class AccessibilityModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AccessibilityNodeReference(AccessibilityModel):
    execution_id: str
    observed_generation: str
    backend: AccessibilityBackend
    backend_epoch: NativeHandle
    node_handle: NativeHandle

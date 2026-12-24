"""Harness-owned mounts, aggregate readiness and path correlation."""

from __future__ import annotations

import math
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from a13n_harness.environment.models import (
    EnvironmentAvailability,
    EnvironmentDescriptor,
    EnvironmentOperationFamily,
    EnvironmentPermissionSet,
    _require_identifier,
)
from a13n_harness.mount_names import MOUNT_NAME_PATTERN, valid_mount_name


def _positive_finite(value: float, name: str) -> float:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive and finite")
    return value


def _require_mount_name(value: str) -> str:
    if not valid_mount_name(value):
        raise ValueError(f"mount name must match {MOUNT_NAME_PATTERN}")
    return value


class EnvironmentMountInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    provider_type: str
    descriptor: EnvironmentDescriptor
    permission_ceiling: EnvironmentPermissionSet
    default_working_directory: str | None

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        return _require_mount_name(value)

    @field_validator("provider_type")
    @classmethod
    def _valid_provider_type(cls, value: str) -> str:
        return _require_identifier(value, "provider_type")


class EnvironmentMountObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    mount: EnvironmentMountInfo
    availability: EnvironmentAvailability


class EnvironmentSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    mounts: tuple[EnvironmentMountInfo, ...]
    default_mount: str | None

    @field_validator("default_mount")
    @classmethod
    def _valid_default_mount(cls, value: str | None) -> str | None:
        return None if value is None else _require_mount_name(value)


class EnvironmentReadinessRequirement(BaseModel):
    model_config = ConfigDict(frozen=True)

    operations: frozenset[EnvironmentOperationFamily]
    mounts: frozenset[str] | None = None
    timeout_seconds: float | None = None

    @model_validator(mode="after")
    def _non_empty(self) -> EnvironmentReadinessRequirement:
        if not self.operations:
            raise ValueError("operations must not be empty")
        if self.mounts is not None and not self.mounts:
            raise ValueError("mounts must not be empty")
        if self.timeout_seconds is not None:
            _positive_finite(self.timeout_seconds, "timeout_seconds")
        return self


class EnvironmentFileRef(BaseModel):
    """A model-facing address in a named Environment."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    alias: str
    path: str = Field(min_length=1)

    _valid_alias = field_validator("alias")(_require_mount_name)


class EnvironmentPath(BaseModel):
    model_config = ConfigDict(frozen=True)

    mount_id: str
    execution_id: str
    path: str

    @field_validator("mount_id", "execution_id")
    @classmethod
    def _valid_execution_id(cls, value: str) -> str:
        return _require_identifier(value, "execution_id")


class EnvironmentChange(BaseModel):
    model_config = ConfigDict(frozen=True)

    sequence: Annotated[int, Field(gt=0)]
    kind: Literal["mounted", "replaced", "refreshed", "unmounted", "default_changed", "availability_changed"]
    status: Literal["unavailable", "session_replaced"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    name: str | None = None
    previous_default: str | None = None
    current_default: str | None = None

    @field_validator("name", "previous_default", "current_default")
    @classmethod
    def _valid_mount_name(cls, value: str | None) -> str | None:
        return None if value is None else _require_mount_name(value)

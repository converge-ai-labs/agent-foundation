from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from a13n_harness.environment.envd_settings import EnvdSettings
from a13n_harness.environment.variables import EnvironmentVariables

_MIB = 1024 * 1024
_GIB = 1024 * _MIB


class DirectLocalRootConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: Path

    @field_validator("path")
    @classmethod
    def _absolute_path(cls, value: Path) -> Path:
        expanded = value.expanduser()
        if "\x00" in str(expanded):
            raise ValueError("Direct Local root path must not contain NUL")
        if not expanded.is_absolute():
            raise ValueError("Direct Local root path must be absolute")
        return expanded


class DirectLocalShellProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_id: Annotated[str, Field(min_length=1, max_length=128)]
    executable: Path
    fixed_arguments: tuple[Annotated[str, Field(max_length=4096)], ...] = ()
    dialect: Literal["posix", "powershell"] = "posix"
    allow_login: bool = False

    @model_validator(mode="after")
    def _login_dialect(self) -> Self:
        if self.dialect == "powershell" and self.allow_login:
            raise ValueError("PowerShell profiles do not support login mode")
        return self

    @field_validator("profile_id")
    @classmethod
    def _trimmed_profile_id(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("shell profile ID must not contain surrounding whitespace")
        return value

    @field_validator("executable")
    @classmethod
    def _absolute_executable(cls, value: Path) -> Path:
        expanded = value.expanduser()
        if "\x00" in str(expanded):
            raise ValueError("shell profile executable must not contain NUL")
        if not expanded.is_absolute():
            raise ValueError("shell profile executable must be absolute")
        return expanded

    @field_validator("fixed_arguments")
    @classmethod
    def _valid_fixed_arguments(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any("\x00" in argument for argument in value):
            raise ValueError("shell profile fixed arguments must not contain NUL")
        return value


class DirectLocalEnvironmentConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", json_schema_extra={"x-primary-fields": ["root"]})

    root: DirectLocalRootConfiguration
    filesystem_scope: Literal["directory", "host"] = Field(
        default="directory", exclude_if=lambda value: value == "directory"
    )
    private_package: bool = Field(default=False, exclude_if=lambda value: not value)
    shell_profiles: tuple[DirectLocalShellProfile, ...] = ()
    allowed_executables: frozenset[Path] | None = frozenset()
    environment: EnvironmentVariables = Field(default_factory=dict)
    envd: EnvdSettings = Field(default_factory=EnvdSettings, exclude_if=lambda value: not value.overrides())
    inherit_environment: bool = False
    allowed_environment_keys: frozenset[Annotated[str, Field(min_length=1, max_length=128)]] | None = frozenset()
    allowed_ports: frozenset[Annotated[int, Field(ge=1, le=65535)]] = frozenset()
    max_value_bytes: Annotated[int, Field(gt=0)] = 64 * _MIB
    max_concurrent_processes: Annotated[int, Field(gt=0)] = 128
    max_wall_time_seconds: float = 24 * 60 * 60
    terminate_grace_seconds: float = 5.0
    max_buffer_bytes: Annotated[int, Field(gt=0)] = _MIB
    max_spool_bytes: Annotated[int, Field(gt=0)] = 64 * _GIB

    @classmethod
    def _trimmed_environment_id(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("environment_id must not contain surrounding whitespace")
        return value

    @field_validator("allowed_environment_keys")
    @classmethod
    def _trimmed_environment_keys(cls, value: frozenset[str] | None) -> frozenset[str] | None:
        if value is None:
            return None
        if any(key != key.strip() for key in value):
            raise ValueError("allowed environment keys must not contain surrounding whitespace")
        if any("\x00" in key for key in value):
            raise ValueError("allowed environment keys must not contain NUL")
        return value

    @field_validator("allowed_executables")
    @classmethod
    def _absolute_allowed_executables(cls, value: frozenset[Path] | None) -> frozenset[Path] | None:
        if value is None:
            return None
        expanded = frozenset(path.expanduser() for path in value)
        if any("\x00" in str(path) for path in expanded):
            raise ValueError("allowed executables must not contain NUL")
        if any(not path.is_absolute() for path in expanded):
            raise ValueError("allowed executables must be absolute paths")
        return expanded

    @model_validator(mode="after")
    def _consistent_configuration(self) -> Self:
        if self.private_package and (
            self.filesystem_scope != "directory"
            or self.allowed_executables != frozenset()
            or self.shell_profiles
            or self.allowed_ports
        ):
            raise ValueError("Private packages only support read-only files")
        if self.allowed_environment_keys is not None:
            allowed = {key.upper() if os.name == "nt" else key for key in self.allowed_environment_keys}
            keys = {key.upper() if os.name == "nt" else key for key in self.environment}
            if not keys <= allowed:
                raise ValueError("Environment defaults must respect allowed_environment_keys")
        profile_ids = tuple(profile.profile_id for profile in self.shell_profiles)
        if len(profile_ids) != len(set(profile_ids)):
            raise ValueError("shell profile IDs must be unique")
        for name, value in (
            ("max_wall_time_seconds", self.max_wall_time_seconds),
            ("terminate_grace_seconds", self.terminate_grace_seconds),
        ):
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be positive and finite")
        return self

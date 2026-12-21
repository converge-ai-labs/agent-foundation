"""Device working-directory selections shared by configuration and Run captures."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Self

from a13n_envd_client.eip.v1.models import AbsoluteEIPPath
from a13n_harness.environment.envd_policy import EnvdBoundaryRequirement, EnvdSessionConfiguration
from a13n_harness.environment.models import FILE_EXECUTION_ACTIONS, EnvironmentPermissionSet
from a13n_harness.mount_names import MOUNT_NAME_PATTERN
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from a13n_harness_ui.directory_aliases import (
    default_local_root as default_local_root,
)
from a13n_harness_ui.directory_aliases import (
    directory_name as directory_name,
)
from a13n_harness_ui.directory_aliases import (
    is_reserved_directory_alias,
)
from a13n_harness_ui.directory_aliases import (
    local_root_aliases as local_root_aliases,
)
from a13n_harness_ui.directory_aliases import (
    local_root_index as local_root_index,
)
from a13n_harness_ui.directory_aliases import (
    resolve_default_environment as resolve_default_environment,
)
from a13n_harness_ui.directory_aliases import (
    suggest_directory_alias as suggest_directory_alias,
)


def validate_local_roots(roots: tuple[str, ...]) -> tuple[str, ...]:
    """Validate saved path references without consulting the filesystem."""
    if len(roots) != len(set(roots)):
        raise ValueError("Local roots must be unique and ordered")
    if any(not root or len(root) > 4096 or "\x00" in root or not Path(root).is_absolute() for root in roots):
        raise ValueError("Local roots must be absolute, NUL-free paths of at most 4096 characters")
    return roots


type LocalRoots = Annotated[tuple[str, ...], Field(max_length=64), AfterValidator(validate_local_roots)]


DEFAULT_BROWSER_BINDINGS = ("host",)


def _unique_browser_bindings(keys: tuple[str, ...]) -> tuple[str, ...]:
    if len(keys) != len(set(keys)):
        raise ValueError("Browser bindings must be unique and ordered")
    return keys


type BrowserBindingKey = Annotated[str, Field(max_length=128, pattern=r"^(host|device-[a-z0-9]+(?:-[a-z0-9]+)*)$")]
type BrowserBindingKeys = Annotated[
    tuple[BrowserBindingKey, ...],
    Field(max_length=64),
    BeforeValidator(lambda value: tuple(value) if isinstance(value, list) else value),
    AfterValidator(_unique_browser_bindings),
]


class EnvironmentBindingSelection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    device_id: str = Field(min_length=3, max_length=128, pattern=r"^device-[a-z0-9]+(?:-[a-z0-9]+)*$")
    working_directory: AbsoluteEIPPath
    session: EnvdSessionConfiguration = Field(default_factory=EnvdSessionConfiguration)
    expected_boundary: EnvdBoundaryRequirement | None = None
    alias: str = Field(min_length=1, max_length=63, pattern=MOUNT_NAME_PATTERN)
    permission_ceiling: EnvironmentPermissionSet = Field(
        default_factory=lambda: EnvironmentPermissionSet(operations=FILE_EXECUTION_ACTIONS)
    )

    @field_validator("session", mode="before")
    @classmethod
    def _read_session_json(cls, value: object) -> object:
        # Run capture normalizers enter Python mode before nested validation.
        # Preserve strict JSON decoding for the serialized Session policy.
        if isinstance(value, dict):
            return EnvdSessionConfiguration.model_validate_json(json.dumps(value), strict=True)
        return value

    @field_validator("permission_ceiling", mode="before")
    @classmethod
    def _permission_ceiling(cls, value: object) -> object:
        # Parent configuration normalizers enter Python mode before nested
        # validation; retain the native JSON semantics of the action frozenset.
        if isinstance(value, dict) and isinstance(value.get("operations"), list):
            return EnvironmentPermissionSet.model_validate_json(json.dumps(value), strict=True)
        return value

    @field_validator("alias")
    @classmethod
    def _not_host_alias(cls, value: str) -> str:
        if is_reserved_directory_alias(value):
            raise ValueError("Environment alias is reserved for Host mounts")
        return value


class EnvironmentSelectionPatch(BaseModel):
    """Run-only choices; omitted fields retain the Thread selection."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    local_roots: LocalRoots | None = None
    environment_profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    environment_bindings: tuple[EnvironmentBindingSelection, ...] | None = Field(default=None, max_length=64)
    default_environment: str | None = Field(default=None, min_length=1, max_length=63)
    browser_bindings: BrowserBindingKeys | None = None

    @model_validator(mode="after")
    def _non_null_selections(self) -> Self:
        for name, value in self.model_dump(exclude_unset=True).items():
            if name != "default_environment" and value is None:
                raise ValueError(f"{name} cannot be null when supplied")
        validate_environment_bindings(self.environment_bindings or ())
        return self


def validate_environment_bindings(bindings: Sequence[EnvironmentBindingSelection]) -> None:
    aliases = {binding.alias for binding in bindings}
    if len(aliases) != len(bindings):
        raise ValueError("Environment binding aliases must be unique")
    policies = {}
    for binding in bindings:
        policy = (binding.session, binding.expected_boundary)
        if policies.setdefault(binding.device_id, policy) != policy:
            raise ValueError(
                "Directory views of one Device must select the same Session configuration and expected boundary"
            )


def validate_environment_selection(
    bindings: Sequence[EnvironmentBindingSelection], default: str | None, *, local_roots: Sequence[str]
) -> None:
    """Validate the selected working mounts without consulting either filesystem."""
    validate_environment_bindings(bindings)
    local_aliases = local_root_aliases(local_roots, reserved=(binding.alias for binding in bindings))
    if bindings and default is None:
        raise ValueError("Added Environment bindings require an explicit default_environment")
    selected = resolve_default_environment(local_aliases, default)
    if (
        selected not in local_aliases
        and selected != "thread-files"
        and not any(selected == binding.alias for binding in bindings)
    ):
        raise ValueError("default_environment must select an available working mount alias")

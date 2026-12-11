"""Shared Skill frontmatter and Agent policy values."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

_MAX_TRIGGERS = 16
_SHELL_WRAPPERS = {
    "sh",
    "bash",
    "zsh",
    "dash",
    "ash",
    "fish",
    "ksh",
    "csh",
    "tcsh",
    "cmd",
    "cmd.exe",
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "env",
    "command",
    "sudo",
    "npx",
    "uv",
}
_SHELL_TOKEN = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_TOOL_ID = re.compile(r"[A-Za-z0-9_%:/.-]{1,1024}")


class _PolicyValue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ShellCommandTrigger(_PolicyValue):
    """Match the executable basename and an optional literal argument prefix."""

    kind: Literal["shell_command"]
    executable: str
    subcommands: tuple[str, ...] = Field(default=(), max_length=4)

    @field_validator("executable")
    @classmethod
    def _validate_executable(cls, value: str) -> str:
        if not _SHELL_TOKEN.fullmatch(value) or value.startswith(("-", ".")) or value.lower() in _SHELL_WRAPPERS:
            raise ValueError("Use a literal executable basename, not a shell or command wrapper")
        return value

    @field_validator("subcommands")
    @classmethod
    def _validate_subcommands(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not _SHELL_TOKEN.fullmatch(part) for part in value):
            raise ValueError("Use literal shell subcommand tokens")
        return value


class FilePathTrigger(_PolicyValue):
    """Match a logical path or a glob anchored by a literal component."""

    kind: Literal["file_path"]
    path: str = Field(min_length=1, max_length=1024)

    @field_validator("path")
    @classmethod
    def _validate_path(cls, value: str) -> str:
        unc = value.startswith("//")
        relative = value[2:] if unc else value.removeprefix("/").removeprefix("./")
        parts = relative.split("/")
        if (
            value != value.strip()
            or "\\" in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or any(part in {"", ".", ".."} or ("**" in part and part != "**") for part in parts)
            or any(char in part for part in parts[: 2 if unc else 1] for char in "*?[")
            or (unc and len(parts) < 2)
        ):
            raise ValueError("Use a concrete logical path or a glob anchored by a literal path component")
        return value


class ToolTrigger(_PolicyValue):
    """Match an exact stable tool ID or an explicit namespace prefix."""

    kind: Literal["tool"]
    tool_id: str

    @field_validator("tool_id")
    @classmethod
    def _validate_tool_id(cls, value: str) -> str:
        prefix = value[:-2] if value.endswith((".*", "/*")) else value
        if (
            not _TOOL_ID.fullmatch(prefix)
            or not any(char.isalnum() for char in prefix)
            or (value.endswith("/*") and (prefix in {"mcp", "tool"} or prefix.endswith("/")))
        ):
            raise ValueError("Use a concrete tool ID or a non-empty namespace ending in .* or /*")
        return value


type SkillTrigger = Annotated[ShellCommandTrigger | FilePathTrigger | ToolTrigger, Field(discriminator="kind")]


class SkillTriggerOverride(_PolicyValue):
    """Inherit, clear, replace, or append to a skill's declared triggers."""

    mode: Literal["inherit", "none", "replace", "append"] = "inherit"
    rules: tuple[SkillTrigger, ...] = Field(default=(), max_length=_MAX_TRIGGERS)

    @model_validator(mode="after")
    def _validate_rules(self) -> SkillTriggerOverride:
        if bool(self.rules) != (self.mode in {"replace", "append"}):
            raise ValueError("replace and append require rules; inherit and none forbid rules")
        return self

    def apply(self, declared: tuple[SkillTrigger, ...]) -> tuple[SkillTrigger, ...]:
        match self.mode:
            case "inherit":
                rules = declared
            case "none":
                return ()
            case "replace":
                rules = self.rules
            case "append":
                rules = (*declared, *self.rules)
        merged = tuple(dict.fromkeys(rules))
        if len(merged) > _MAX_TRIGGERS:
            raise ValueError(f"Skill triggers exceed the merged limit of {_MAX_TRIGGERS}")
        return merged


class SkillOverride(_PolicyValue):
    expose_in_instructions: StrictBool | None = Field(default=None, exclude_if=lambda value: value is None)
    trigger_override: SkillTriggerOverride | None = Field(default=None, exclude_if=lambda value: value is None)


class SkillCatalogExposure(_PolicyValue):
    mode: Literal["all", "none", "untriggered", "selected"] | None = None
    names: frozenset[str] = frozenset()

    @model_validator(mode="after")
    def _validate_names(self) -> SkillCatalogExposure:
        if self.names and self.mode != "selected":
            raise ValueError("Skill catalog names are only supported in selected mode")
        return self

    def exposes(self, name: str, declared: bool | None, triggered: bool) -> bool:
        match self.mode:
            case "all":
                return True
            case "none":
                return False
            case "untriggered":
                return not triggered
            case "selected":
                return name in self.names
            case None:
                return declared is not False


class SkillGatePolicy(_PolicyValue):
    delivery: Literal["off", "reject", "reject_and_inline"] = "reject"
    max_inline_bytes: int = Field(default=8 * 1024, strict=True, gt=0, le=20_000)
    max_blocks_per_skill: int = Field(default=4, strict=True, gt=0)


class _SkillFrontmatterPolicy(_PolicyValue):
    expose_in_instructions: StrictBool | None = Field(default=None, exclude_if=lambda value: value is None)
    triggers: tuple[SkillTrigger, ...] = Field(default=(), max_length=_MAX_TRIGGERS, exclude_if=lambda value: not value)


def parse_skill_frontmatter_policy(frontmatter: Mapping[Any, object]) -> _SkillFrontmatterPolicy:
    """Parse the optional policy fields from a decoded SKILL.md frontmatter mapping.

    Source owners handle YAML, name/description validation, and their own error translation.
    """
    exposed = frontmatter.get("expose-in-instructions")
    if "expose-in-instructions" in frontmatter and not isinstance(exposed, bool):
        raise ValueError("expose-in-instructions must be a boolean")
    raw = frontmatter.get("triggers", [])
    if not isinstance(raw, list) or len(raw) > _MAX_TRIGGERS:
        raise ValueError(f"triggers must be a list of at most {_MAX_TRIGGERS} entries")
    rules: list[SkillTrigger] = []
    for rule in raw:
        if not isinstance(rule, dict) or len(rule) != 1:
            raise ValueError("Each skill trigger must contain exactly one shell, path, or tool entry")
        kind, value = next(iter(rule.items()))
        if kind == "shell":
            if isinstance(value, str) and len(value) <= 324:
                tokens = value.split() if not any(char in value for char in "\r\n") else []
            elif isinstance(value, list):
                tokens = value
            else:
                tokens = []
            if not 1 <= len(tokens) <= 5 or not all(isinstance(token, str) for token in tokens):
                raise ValueError("Use an executable and up to four literal shell subcommand tokens")
            rules.append(ShellCommandTrigger(kind="shell_command", executable=tokens[0], subcommands=tuple(tokens[1:])))
        elif kind == "path" and isinstance(value, str):
            rules.append(FilePathTrigger(kind="file_path", path=value))
        elif kind == "tool" and isinstance(value, str):
            rules.append(ToolTrigger(kind="tool", tool_id=value))
        else:
            raise ValueError("A skill trigger requires shell tokens, a path, or a tool ID")
    return _SkillFrontmatterPolicy(
        expose_in_instructions=exposed if isinstance(exposed, bool) else None, triggers=tuple(dict.fromkeys(rules))
    )

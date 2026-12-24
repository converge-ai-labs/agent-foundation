"""Shared Skill frontmatter and Agent policy values."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

from a13n_harness.tools.tool_search import valid_group_name

MAX_SKILL_TRIGGERS = 128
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


def _require_kind(schema: dict[str, Any]) -> None:
    # Python construction has a default; serialized discriminated unions require the tag.
    schema["required"] = ["kind", *schema.get("required", [])]
    schema["properties"]["kind"].pop("default", None)


class _TriggerValue(_PolicyValue):
    model_config = ConfigDict(json_schema_extra=_require_kind)


class ShellCommandTrigger(_TriggerValue):
    """Match the executable basename and an optional literal argument prefix."""

    kind: Literal["shell_command"] = "shell_command"
    executable: str
    subcommands: tuple[str, ...] = Field(default=(), max_length=4)

    @classmethod
    def command(cls, text: str) -> Self:
        """Construct a trigger from space-separated literal command tokens."""
        return cls._from_tokens(text.split() if len(text) <= 324 and not any(c in text for c in "\r\n") else [])

    @classmethod
    def _from_tokens(cls, tokens: list[Any]) -> Self:
        if not 1 <= len(tokens) <= 5 or not all(isinstance(token, str) for token in tokens):
            raise ValueError("Use an executable and up to four literal shell subcommand tokens")
        return cls(executable=tokens[0], subcommands=tuple(tokens[1:]))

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


class FilePathTrigger(_TriggerValue):
    """Match a logical path or a glob anchored by a literal component."""

    kind: Literal["file_path"] = "file_path"
    alias: str | None = Field(default=None, min_length=1, exclude_if=lambda value: value is None)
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


class ToolTrigger(_TriggerValue):
    """Match an exact stable tool ID or an explicit namespace prefix."""

    kind: Literal["tool"] = "tool"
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


class ToolGroupTrigger(_TriggerValue):
    """Match a prepared tool's ToolSearch group membership."""

    kind: Literal["tool_group"] = "tool_group"
    group: str

    @field_validator("group")
    @classmethod
    def _validate_group(cls, value: str) -> str:
        if not valid_group_name(value):
            raise ValueError(
                "ToolSearch group must start with a letter and contain 1-32 letters, digits, underscores, or hyphens, without '__'."
            )
        return value


type SkillTrigger = Annotated[
    ShellCommandTrigger | FilePathTrigger | ToolTrigger | ToolGroupTrigger, Field(discriminator="kind")
]


class SkillTriggerOverride(_PolicyValue):
    """Inherit, clear, replace, or append to a skill's declared triggers."""

    mode: Literal["inherit", "none", "replace", "append"] = "inherit"
    rules: tuple[SkillTrigger, ...] = Field(default=(), max_length=MAX_SKILL_TRIGGERS)

    @model_validator(mode="after")
    def _validate_rules(self) -> SkillTriggerOverride:
        if bool(self.rules) != (self.mode in {"replace", "append"}):
            raise ValueError("replace and append require rules; inherit and none forbid rules")
        return self

    @classmethod
    def replace(cls, *rules: SkillTrigger) -> Self:
        return cls(mode="replace", rules=rules)

    @classmethod
    def append(cls, *rules: SkillTrigger) -> Self:
        return cls(mode="append", rules=rules)

    @classmethod
    def none(cls) -> Self:
        return cls(mode="none")

    @classmethod
    def inherit(cls) -> Self:
        return cls(mode="inherit")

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
        if len(merged) > MAX_SKILL_TRIGGERS:
            raise ValueError(f"Skill triggers exceed the merged limit of {MAX_SKILL_TRIGGERS}")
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
    max_skills_per_checkpoint: int = Field(default=8, strict=True, gt=0, le=32)


class _SkillFrontmatterPolicy(_PolicyValue):
    expose_in_instructions: StrictBool | None = Field(default=None, exclude_if=lambda value: value is None)
    triggers: tuple[SkillTrigger, ...] = Field(
        default=(), max_length=MAX_SKILL_TRIGGERS, exclude_if=lambda value: not value
    )


def parse_skill_frontmatter_policy(frontmatter: Mapping[Any, object]) -> _SkillFrontmatterPolicy:
    """Parse the optional policy fields from a decoded SKILL.md frontmatter mapping.

    Source owners handle YAML, name/description validation, and their own error translation.
    """
    exposed = frontmatter.get("expose-in-instructions")
    if "expose-in-instructions" in frontmatter and not isinstance(exposed, bool):
        raise ValueError("expose-in-instructions must be a boolean")
    raw = frontmatter.get("triggers", [])
    if not isinstance(raw, list) or len(raw) > MAX_SKILL_TRIGGERS:
        raise ValueError(f"triggers must be a list of at most {MAX_SKILL_TRIGGERS} entries")
    rules: list[SkillTrigger] = []
    for rule in raw:
        if isinstance(rule, dict) and rule.keys() == {"alias", "path"}:
            rules.append(FilePathTrigger.model_validate(rule))
            continue
        if not isinstance(rule, dict) or len(rule) != 1:
            raise ValueError("Each skill trigger must contain exactly one shell, path, tool, or tool_group entry")
        kind, value = next(iter(rule.items()))
        if kind == "shell" and isinstance(value, str):
            rules.append(ShellCommandTrigger.command(value))
        elif kind == "shell" and isinstance(value, list):
            rules.append(ShellCommandTrigger._from_tokens(value))
        elif kind == "path" and isinstance(value, str):
            rules.append(FilePathTrigger(path=value))
        elif kind == "tool" and isinstance(value, str):
            rules.append(ToolTrigger(tool_id=value))
        elif kind == "tool_group" and isinstance(value, str):
            rules.append(ToolGroupTrigger(group=value))
        else:
            raise ValueError("A skill trigger requires shell tokens, a path, a tool ID, or a ToolSearch group name")
    return _SkillFrontmatterPolicy(
        expose_in_instructions=exposed if isinstance(exposed, bool) else None, triggers=tuple(dict.fromkeys(rules))
    )

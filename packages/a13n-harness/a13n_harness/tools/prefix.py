"""Stable external tool prefixes and bounded model-visible names."""

from __future__ import annotations

import re
from collections.abc import Set
from dataclasses import dataclass, replace
from hashlib import blake2s
from typing import Annotated, Any, Protocol, cast, runtime_checkable

from pydantic import StringConstraints, TypeAdapter
from pydantic_ai import RunContext
from pydantic_ai.exceptions import UserError
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset

MAX_TOOL_PREFIX_LENGTH = 20
MAX_FLAT_TOOL_NAME_LENGTH = 64
MAX_ACP_EXPORT_TOOL_NAME_LENGTH = 45

ToolPrefix = Annotated[
    str,
    StringConstraints(
        strict=True, min_length=1, max_length=MAX_TOOL_PREFIX_LENGTH, pattern=r"^[a-z][a-z0-9]*(?:[_-][a-z0-9]+)*$"
    ),
]
_TOOL_PREFIX_ADAPTER = TypeAdapter(ToolPrefix)
RESERVED_TOOL_PREFIXES = frozenset({"files", "shell", "computer", "browser", "web", "memory", "assets", "platform"})


def normalize_prefix_key(prefix: str) -> str:
    """Compare prefixes in the namespace shared by model tools and CodeAct."""
    return prefix.replace("-", "_")


def _slug(label: str) -> str:
    return "_".join(re.findall(r"[a-z0-9]+", label, flags=re.ASCII | re.IGNORECASE)).lower()


def derive_tool_prefix(
    raw_label: str, *, stable_key: str, fallback_kind: str = "mcp", reserved: Set[str] = RESERVED_TOOL_PREFIXES
) -> str:
    """Derive a readable prefix with a stable suffix when a label needs a fallback or shortening."""
    kind = _slug(fallback_kind)[:10].rstrip("_")
    if not kind or not kind[0].isalpha():
        kind = "mcp"
    slug = _slug(raw_label)
    if not slug:
        return f"{kind}_{blake2s(stable_key.encode(), digest_size=4).hexdigest()}"
    if slug[0].isdigit() or slug in reserved:
        slug = f"{kind}_{slug}"
    if len(slug) > MAX_TOOL_PREFIX_LENGTH:
        stem = slug[: MAX_TOOL_PREFIX_LENGTH - 7].rstrip("_") or kind
        return f"{stem}_{blake2s(stable_key.encode(), digest_size=3).hexdigest()}"
    return slug


def compact_tool_name(name: str, *, max_length: int = MAX_FLAT_TOOL_NAME_LENGTH, hash_key: str | None = None) -> str:
    """Keep valid names intact and add a stable suffix when a name needs rewriting."""
    if len(name) <= max_length and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name):
        return name
    stem_budget = max_length - 9
    if stem_budget < 1:
        raise ValueError("Compacted tool names require at least 10 characters")
    sanitized = re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_-]", "_", name))
    if sanitized and not re.match(r"[A-Za-z_]", sanitized):
        sanitized = f"t_{sanitized}"
    stem = sanitized[:stem_budget].rstrip("_-") or "tool"[:stem_budget]
    return f"{stem}_{blake2s((hash_key or name).encode(), digest_size=4).hexdigest()}"


def prefixed_tool_name(prefix: str, native_name: str, *, max_length: int = MAX_FLAT_TOOL_NAME_LENGTH) -> str:
    """Project a source-local name exactly as BoundedPrefixToolset does."""
    return compact_tool_name(f"{prefix}_{native_name}", max_length=max_length, hash_key=f"{prefix}\0{native_name}")


@runtime_checkable
class PreparedSourceTool(Protocol):
    """A prepared tool carrying the original tool for a transparent wrapper."""

    source_tool: ToolsetTool[Any]


@dataclass(kw_only=True)
class _PrefixedTool[DepsT](ToolsetTool[DepsT]):
    source_tool: ToolsetTool[DepsT]


@dataclass
class BoundedPrefixToolset[DepsT](WrapperToolset[DepsT]):
    """Give external tools bounded names while retaining the original prepared tool for dispatch."""

    prefix: str
    max_length: int = MAX_FLAT_TOOL_NAME_LENGTH

    def __init__(
        self, wrapped: AbstractToolset[DepsT], prefix: str, *, max_length: int = MAX_FLAT_TOOL_NAME_LENGTH
    ) -> None:
        super().__init__(wrapped)
        self.prefix = _TOOL_PREFIX_ADAPTER.validate_python(prefix)
        self.max_length = max_length

    @property
    def tool_name_conflict_hint(self) -> str:
        return "Change the tool prefix or restrict the source's selected tools."

    async def get_tools(self, ctx: RunContext[DepsT]) -> dict[str, ToolsetTool[DepsT]]:
        result: dict[str, ToolsetTool[DepsT]] = {}
        for name, tool in (await self.wrapped.get_tools(ctx)).items():
            exposed = prefixed_tool_name(self.prefix, name, max_length=self.max_length)
            if exposed in result:
                raise UserError(f"{self.label} has conflicting projected tool name {exposed!r}.")
            result[exposed] = _PrefixedTool(
                toolset=self,
                tool_def=replace(tool.tool_def, name=exposed),
                max_retries=tool.max_retries,
                args_validator=tool.args_validator,
                args_validator_func=tool.args_validator_func,
                source_tool=tool,
            )
        return result

    @staticmethod
    def source_tool(tool: ToolsetTool[DepsT]) -> ToolsetTool[DepsT]:
        current = tool
        # Combined and retained toolsets carry the original prepared tool while
        # keeping the same owner on their outer record.
        while not isinstance(current, _PrefixedTool):
            if not isinstance(current, PreparedSourceTool):
                raise TypeError("BoundedPrefixToolset received a tool it does not own")
            current = cast(ToolsetTool[DepsT], current.source_tool)
        return current.source_tool

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[DepsT], tool: ToolsetTool[DepsT]
    ) -> Any:
        source = self.source_tool(tool)
        native_name = source.tool_def.name
        inner = replace(source, tool_def=replace(tool.tool_def, name=native_name))
        return await self.wrapped.call_tool(native_name, tool_args, replace(ctx, tool_name=native_name), inner)

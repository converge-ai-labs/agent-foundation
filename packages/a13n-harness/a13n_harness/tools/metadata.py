"""Optional metadata for Harness-managed Pydantic AI function tools."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from types import MethodType
from typing import Any, Literal, cast, overload
from weakref import WeakKeyDictionary, ref

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_ai import _function_schema
from pydantic_ai.tools import GenerateToolJsonSchema, Tool, ToolFuncEither

from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.tools.schema import HarnessToolJsonSchema

HARNESS_TOOL_METADATA_KEY = "a13n.harness.tool"
RECOVERY_RETRY_SAFE_METADATA_KEY = "a13n.harness.recovery_retry_safe"
MAX_TOOL_ID_LENGTH = 256
MAX_OUTPUT_BYTES = 512 * 1024 * 1024
MAX_INLINE_BYTES = 256 * 1024

type OutputOverflow = Literal["fail", "truncate", "spill"]


@overload
def recovery_retryable[DepsT](tool: Tool[DepsT]) -> Tool[DepsT]: ...


@overload
def recovery_retryable[DepsT](tool: ToolFuncEither[DepsT, ...]) -> Tool[DepsT]: ...


def recovery_retryable[DepsT](tool: Tool[DepsT] | ToolFuncEither[DepsT, ...]) -> Tool[DepsT]:
    """Declare that a tool may run again after an unknown outcome, without wrapping execution.

    Use as ``@recovery_retryable`` or ``recovery_retryable(function_or_tool)``.
    Existing native Tool settings and metadata are preserved on a detached copy.
    """
    marked = copy(tool) if isinstance(tool, Tool) else Tool(tool)
    marked.metadata = {**(marked.metadata or {}), RECOVERY_RETRY_SAFE_METADATA_KEY: True}
    return marked


class ToolOutputPolicy(BaseModel):
    """Finite model-visible output limits for one managed tool."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_inline_bytes: int = Field(ge=512, le=MAX_INLINE_BYTES)
    max_output_bytes: int = Field(gt=0, le=MAX_OUTPUT_BYTES)
    overflow: OutputOverflow = "spill"
    redact: bool = True

    @field_validator("max_output_bytes")
    @classmethod
    def _validate_total_limit(cls, value: int, info: Any) -> int:
        inline = info.data.get("max_inline_bytes")
        if isinstance(inline, int) and value < inline:
            raise ValueError("max_output_bytes must be greater than or equal to max_inline_bytes")
        return value


UNMANAGED_OUTPUT_POLICY = ToolOutputPolicy(
    max_inline_bytes=256 * 1024,
    max_output_bytes=4 * 1024 * 1024,
    overflow="truncate",
    redact=True,
)


@dataclass(frozen=True, slots=True)
class HarnessToolMetadata:
    """Trusted semantics that opt one native function tool into managed dispatch."""

    tool_id: str
    output_policy: ToolOutputPolicy
    superseded_by_tool_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.tool_id, str)
            or not self.tool_id.strip()
            or len(self.tool_id.strip()) > MAX_TOOL_ID_LENGTH
        ):
            raise DefinitionError("Managed tool_id is invalid.", code="tool_metadata_invalid")
        tool_id = self.tool_id.strip()
        object.__setattr__(self, "tool_id", tool_id)
        object.__setattr__(
            self, "superseded_by_tool_ids", _normalize_supersession(tool_id, self.superseded_by_tool_ids)
        )
        try:
            policy = (
                self.output_policy.model_copy(deep=True)
                if isinstance(self.output_policy, ToolOutputPolicy)
                else ToolOutputPolicy.model_validate(self.output_policy, strict=True)
            )
        except (TypeError, ValueError) as exc:
            raise DefinitionError("Managed output policy is invalid.", code="tool_metadata_invalid") from exc
        object.__setattr__(self, "output_policy", policy)


_METHOD_FUNCTION_SCHEMAS: WeakKeyDictionary[
    Callable[..., Any], dict[tuple[Any, ...], _function_schema.FunctionSchema]
] = WeakKeyDictionary()


def _placeholder_tool_function() -> None:
    pass


def _cached_method_function_schema(
    function: MethodType,
    kwargs: Mapping[str, Any],
) -> _function_schema.FunctionSchema:
    unbound = function.__func__
    self_obj = function.__self__
    owner_cls = self_obj if isinstance(self_obj, type) else type(self_obj)
    owner_ref = ref(owner_cls)
    tool_name = kwargs.get("name") or function.__name__
    takes_ctx = kwargs.get("takes_ctx")
    docstring_format = kwargs.get("docstring_format", "auto")
    require_parameter_descriptions = kwargs.get("require_parameter_descriptions", False)
    schema_generator = kwargs.get("schema_generator", GenerateToolJsonSchema)
    key = (owner_ref, tool_name, takes_ctx, docstring_format, require_parameter_descriptions, schema_generator)
    by_key = _METHOD_FUNCTION_SCHEMAS.get(unbound)
    if by_key is None:
        by_key = {}
        _METHOD_FUNCTION_SCHEMAS[unbound] = by_key
    template = by_key.get(key)
    if template is None:
        built = _function_schema.function_schema(
            function,
            schema_generator,
            tool_name=tool_name,
            takes_ctx=takes_ctx,
            docstring_format=docstring_format,
            require_parameter_descriptions=require_parameter_descriptions,
        )
        template = replace(built, function=_placeholder_tool_function)
        by_key[key] = template
    return replace(
        template,
        function=function,
        json_schema=deepcopy(template.json_schema),
        return_schema=deepcopy(template.return_schema),
    )


class HarnessTool(Tool[AgentContext]):
    """Thin native Tool helper that attaches complete managed metadata."""

    def __init__(
        self,
        function: ToolFuncEither[AgentContext, ...],
        *,
        harness_metadata: HarnessToolMetadata,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        if not isinstance(harness_metadata, HarnessToolMetadata):
            raise DefinitionError("harness_metadata must be HarnessToolMetadata.", code="tool_metadata_invalid")
        combined = dict(metadata or {})
        if HARNESS_TOOL_METADATA_KEY in combined:
            raise DefinitionError(
                "The reserved Harness tool metadata key cannot be supplied twice.",
                code="tool_metadata_reserved",
            )
        combined[HARNESS_TOOL_METADATA_KEY] = harness_metadata
        kwargs.setdefault("schema_generator", HarnessToolJsonSchema)
        if isinstance(function, MethodType) and "function_schema" not in kwargs:
            kwargs["function_schema"] = _cached_method_function_schema(function, kwargs)
        super().__init__(function, metadata=combined, **kwargs)


def normalize_harness_tool_metadata(value: object) -> HarnessToolMetadata:
    """Validate and detach metadata read from a prepared ToolDefinition."""
    if type(value) is HarnessToolMetadata and type(value.output_policy) is ToolOutputPolicy:
        return value
    try:
        if isinstance(value, HarnessToolMetadata):
            policy = value.output_policy
            return HarnessToolMetadata(
                tool_id=value.tool_id,
                output_policy=ToolOutputPolicy.model_validate(policy.model_dump(), strict=True)
                if isinstance(policy, ToolOutputPolicy)
                else policy,
                superseded_by_tool_ids=value.superseded_by_tool_ids,
            )
        if not isinstance(value, Mapping):
            raise TypeError("metadata must be HarnessToolMetadata or a mapping")
        return HarnessToolMetadata(**dict(value))
    except (KeyError, TypeError, ValueError) as exc:
        raise DefinitionError("Harness tool metadata is invalid.", code="tool_metadata_invalid") from exc


def _normalize_supersession(tool_id: str, superseded_by_tool_ids: object) -> frozenset[str]:
    if isinstance(superseded_by_tool_ids, (str, bytes)):
        raise DefinitionError("Managed supersession targets must be a collection.", code="tool_metadata_invalid")
    try:
        raw_supersession_targets = tuple(cast(Iterable[object], superseded_by_tool_ids))
    except TypeError as exc:
        raise DefinitionError(
            "Managed supersession targets must be a collection.", code="tool_metadata_invalid"
        ) from exc
    if not all(
        isinstance(item, str) and item.strip() and len(item.strip()) <= MAX_TOOL_ID_LENGTH
        for item in raw_supersession_targets
    ):
        raise DefinitionError("Managed supersession targets are invalid.", code="tool_metadata_invalid")
    normalized_targets = tuple(item.strip() for item in cast(tuple[str, ...], raw_supersession_targets))
    if len(set(normalized_targets)) != len(normalized_targets):
        raise DefinitionError("Managed supersession targets are invalid.", code="tool_metadata_invalid")
    if tool_id in normalized_targets:
        raise DefinitionError(
            "Managed tools cannot supersede themselves.",
            code="tool_supersession_self_reference",
            details={"tool_id": tool_id},
        )
    return frozenset(normalized_targets)

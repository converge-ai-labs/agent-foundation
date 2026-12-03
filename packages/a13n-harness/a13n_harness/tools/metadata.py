"""Optional metadata for Harness-managed Pydantic AI function tools."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from types import MethodType
from typing import Any, Literal, Protocol, cast, overload, runtime_checkable
from weakref import WeakKeyDictionary, ref

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_ai import _function_schema
from pydantic_ai.tools import GenerateToolJsonSchema, Tool, ToolFuncEither

from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError

HARNESS_TOOL_METADATA_KEY = "a13n.harness.tool"
RECOVERY_RETRY_SAFE_METADATA_KEY = "a13n.harness.recovery_retry_safe"
MAX_TOOL_ID_LENGTH = 256
MAX_CREDENTIAL_AUDIENCES = 16
MAX_OUTPUT_BYTES = 512 * 1024 * 1024
MAX_INLINE_BYTES = 256 * 1024

type ToolEffect = Literal["read", "write", "delete", "execute", "external_communication"]
type IdempotencySemantics = Literal["none", "read_only", "provider_key"]
type OutputOverflow = Literal["fail", "truncate", "spill"]

_VALID_EFFECTS = frozenset({"read", "write", "delete", "execute", "external_communication"})
_VALID_IDEMPOTENCY = frozenset({"none", "read_only", "provider_key"})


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


class CanonicalResource(BaseModel):
    """One provider-resolved policy resource identity."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    namespace: str = Field(min_length=1, max_length=256)
    kind: str = Field(min_length=1, max_length=256)
    identifier: str = Field(min_length=1, max_length=2048)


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


@runtime_checkable
class ToolResourceResolver(Protocol):
    """Resolve typed tool arguments into policy resource identities."""

    async def __call__(
        self,
        arguments: Mapping[str, object],
        *,
        context: AgentContext,
    ) -> tuple[CanonicalResource, ...]: ...


@dataclass(frozen=True, slots=True)
class HarnessToolMetadata:
    """Trusted semantics that opt one native function tool into managed dispatch."""

    tool_id: str
    effects: frozenset[ToolEffect]
    credential_audiences: tuple[str, ...]
    idempotency: IdempotencySemantics
    output_policy: ToolOutputPolicy
    resource_resolver: ToolResourceResolver | None = None
    superseded_by_tool_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        normalized = _normalize_metadata_fields(
            tool_id=self.tool_id,
            effects=self.effects,
            credential_audiences=self.credential_audiences,
            idempotency=self.idempotency,
            output_policy=self.output_policy,
            resource_resolver=self.resource_resolver,
            superseded_by_tool_ids=self.superseded_by_tool_ids,
        )
        object.__setattr__(self, "tool_id", normalized["tool_id"])
        object.__setattr__(self, "effects", normalized["effects"])
        object.__setattr__(self, "credential_audiences", normalized["credential_audiences"])
        object.__setattr__(self, "idempotency", normalized["idempotency"])
        object.__setattr__(self, "output_policy", normalized["output_policy"])
        object.__setattr__(self, "resource_resolver", normalized["resource_resolver"])
        object.__setattr__(self, "superseded_by_tool_ids", normalized["superseded_by_tool_ids"])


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
        if isinstance(function, MethodType) and "function_schema" not in kwargs:
            kwargs["function_schema"] = _cached_method_function_schema(function, kwargs)
        super().__init__(function, metadata=combined, **kwargs)


def normalize_harness_tool_metadata(value: object) -> HarnessToolMetadata:
    """Validate and detach metadata read from a prepared ToolDefinition."""
    try:
        if isinstance(value, HarnessToolMetadata):
            return HarnessToolMetadata(
                tool_id=value.tool_id,
                effects=value.effects,
                credential_audiences=value.credential_audiences,
                idempotency=value.idempotency,
                output_policy=value.output_policy,
                resource_resolver=value.resource_resolver,
                superseded_by_tool_ids=value.superseded_by_tool_ids,
            )
        if not isinstance(value, Mapping):
            raise TypeError("metadata must be HarnessToolMetadata or a mapping")
        expected = {
            "tool_id",
            "effects",
            "credential_audiences",
            "idempotency",
            "output_policy",
            "resource_resolver",
            "superseded_by_tool_ids",
        }
        extra = set(value) - expected
        required = expected - {"resource_resolver", "superseded_by_tool_ids"}
        missing = required - set(value)
        if extra or missing:
            raise ValueError("metadata fields do not match the managed contract")
        # Construction owns normalization and detachment for either input shape.
        return HarnessToolMetadata(**dict(value))
    except DefinitionError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise DefinitionError("Harness tool metadata is invalid.", code="tool_metadata_invalid") from exc


def _normalize_metadata_fields(
    *,
    tool_id: object,
    effects: object,
    credential_audiences: object,
    idempotency: object,
    output_policy: object,
    resource_resolver: object,
    superseded_by_tool_ids: object,
) -> dict[str, Any]:
    if not isinstance(tool_id, str) or not tool_id.strip() or len(tool_id.strip()) > MAX_TOOL_ID_LENGTH:
        raise DefinitionError("Managed tool_id is invalid.", code="tool_metadata_invalid")
    if isinstance(effects, (str, bytes)):
        raise DefinitionError("Managed effects must be a collection.", code="tool_metadata_invalid")
    try:
        # Let the constructor accept the Python iteration protocol and classify its TypeError.
        normalized_effects = frozenset(cast(Iterable[object], effects))
    except TypeError as exc:
        raise DefinitionError("Managed effects must be a collection.", code="tool_metadata_invalid") from exc
    if not normalized_effects or not normalized_effects <= _VALID_EFFECTS:
        raise DefinitionError("Managed effects are invalid.", code="tool_metadata_invalid")

    if isinstance(credential_audiences, (str, bytes)):
        raise DefinitionError("Credential audiences must be a collection.", code="tool_metadata_invalid")
    try:
        audiences = tuple(cast(Iterable[object], credential_audiences))
    except TypeError as exc:
        raise DefinitionError("Credential audiences must be a collection.", code="tool_metadata_invalid") from exc
    if len(audiences) > MAX_CREDENTIAL_AUDIENCES or not all(
        isinstance(item, str) and item.strip() and len(item.strip()) <= 256 for item in audiences
    ):
        raise DefinitionError("Credential audiences are invalid.", code="tool_metadata_invalid")
    normalized_audiences = tuple(item.strip() for item in cast(tuple[str, ...], audiences))
    if len(set(normalized_audiences)) != len(normalized_audiences):
        raise DefinitionError("Credential audiences are invalid.", code="tool_metadata_invalid")

    if not isinstance(idempotency, str) or idempotency not in _VALID_IDEMPOTENCY:
        raise DefinitionError("Managed idempotency semantics are invalid.", code="tool_metadata_invalid")
    try:
        policy = (
            output_policy.model_copy(deep=True)
            if isinstance(output_policy, ToolOutputPolicy)
            else ToolOutputPolicy.model_validate(output_policy, strict=True)
        )
    except (TypeError, ValueError) as exc:
        raise DefinitionError("Managed output policy is invalid.", code="tool_metadata_invalid") from exc
    if resource_resolver is not None and not callable(resource_resolver):
        raise DefinitionError("Managed resource_resolver must be callable.", code="tool_metadata_invalid")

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
    normalized_tool_id = tool_id.strip()
    if normalized_tool_id in normalized_targets:
        raise DefinitionError(
            "Managed tools cannot supersede themselves.",
            code="tool_supersession_self_reference",
            details={"tool_id": normalized_tool_id},
        )

    return {
        "tool_id": normalized_tool_id,
        "effects": normalized_effects,
        "credential_audiences": normalized_audiences,
        "idempotency": idempotency,
        "output_policy": policy,
        "resource_resolver": resource_resolver,
        "superseded_by_tool_ids": frozenset(normalized_targets),
    }

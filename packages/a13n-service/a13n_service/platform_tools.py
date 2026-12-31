"""Explicit platform tool contracts and their authenticated internal MCP boundary.

Feature contributions own names, schemas, effects and calls. OpenAPI admission never
adds an internal capability. Transport serialization supplies no authorization.
"""

import inspect
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from types import FunctionType
from typing import Annotated, Any, Literal, cast, get_args, get_origin, get_type_hints

from a13n_harness.tools.diagnostics import INVALID_ARGUMENT, system_error
from fastapi import FastAPI, Request
from fastmcp.server.dependencies import get_http_request
from fastmcp.tools import Tool, ToolResult
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError, create_model, model_validator

from a13n_service.infra.errors import PublicInputError, ServiceError, input_issues
from a13n_service.infra.http import request_id
from a13n_service.infra.platform import PLATFORM_METADATA, PlatformGroup
from a13n_service.infra.reads import tool_response
from a13n_service.tenancy.authorize import Principal
from a13n_service.tenancy.requests import cached_credential, current_workspace


@dataclass(frozen=True)
class ToolContext[RuntimeT]:
    runtime: RuntimeT
    actor: Principal
    workspace_id: str
    request: Request
    origin: str | None


@dataclass(frozen=True)
class Definition:
    name: str
    group: PlatformGroup
    effect: Literal["read", "write"]
    description: str
    inputs: type[BaseModel]
    handler: Callable[..., Awaitable[object]]
    containers: dict[str, type[BaseModel]]
    version_when: str | None = None

    def parse_arguments(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Parse public inputs without invoking the operation or resolving resources."""
        parsed = self.inputs.model_validate(arguments, context={"platform_input": True})
        kwargs = {name: getattr(parsed, name) for name in parsed.model_fields_set}
        if isinstance(version := kwargs.get("expected_version"), str):
            kwargs["expected_version"] = version if version.startswith('"') else f'"{version}"'
        for name, model in self.containers.items():
            kwargs[name] = model.model_validate({key: kwargs.pop(key) for key in model.model_fields if key in kwargs})
        return kwargs


# Only built-in diagnostics with static text or schema-owned bounds are public.
_SAFE_MESSAGES = {
    "missing",
    "extra_forbidden",
    "bool_type",
    "bool_parsing",
    "string_type",
    "int_type",
    "int_parsing",
    "list_type",
    "dict_type",
    "greater_than",
    "greater_than_equal",
    "less_than",
    "less_than_equal",
    "string_too_short",
    "string_too_long",
    "literal_error",
    "enum",
}


def argument_error(error: ValidationError) -> dict[str, Any]:
    """Hide union branch names, submitted values and arbitrary validator exception text."""
    fields = []
    for location, item in input_issues(error.errors(include_input=False, include_url=False)):
        kind = item["type"]
        path = [
            part
            for part in location
            if not isinstance(part, str) or not part.startswith(("function-", "union[", "literal[", "constrained-"))
        ]
        cause = item.get("ctx", {}).get("error")
        if isinstance(cause, PublicInputError):
            path.extend(cause.path)
            message = str(cause)
        elif kind in _SAFE_MESSAGES:
            message = item["msg"]
        else:
            message = "Check the value against the field definition."
        fields.append(
            {
                "path": [part[:64] if isinstance(part, str) else part for part in path[:8]],
                "type": kind[:64],
                "message": message[:256],
            }
        )
        if len(fields) == 8:
            break
    return {
        **system_error(
            INVALID_ARGUMENT,
            "Tool arguments do not match the tool schema.",
            hint="Correct the indicated fields using the current tool schema.",
        ),
        "fields": fields,
    }


def definition(
    handler: Callable[..., Awaitable[object]],
    *,
    group: PlatformGroup,
    effect: Literal["read", "write"],
    version_when: str | None = None,
) -> Definition:
    """Compile an explicitly contributed typed callable, expanding its input record.

    The original record validates again before invocation, preserving model validators
    and the distinction between omitted fields and explicit nulls.
    """
    hints = get_type_hints(handler, include_extras=True)
    # Contributions are named functions; Callable only describes how they are invoked.
    named_handler = cast(FunctionType, handler)
    fields: dict[str, Any] = {}
    containers = {}
    for name, parameter in inspect.signature(handler).parameters.items():
        if name == "ctx":
            continue
        annotation = hints[name]
        underlying = get_args(annotation)[0] if get_origin(annotation) is Annotated else annotation
        if name in {"body", "filters"} and isinstance(underlying, type) and issubclass(underlying, BaseModel):
            containers[name] = underlying
            for field_name, field in underlying.model_fields.items():
                if field_name in fields:
                    raise ValueError(f"Conflicting platform input: {named_handler.__name__}.{field_name}")
                fields[field_name] = (field.annotation, field)
        else:
            if name in fields:
                raise ValueError(f"Conflicting platform input: {named_handler.__name__}.{name}")
            fields[name] = (annotation, ... if parameter.default is inspect.Parameter.empty else parameter.default)

    @model_validator(mode="after")
    def require_version(value: Any) -> Any:
        if version_when is not None:
            required = getattr(value, version_when)
            if (required and value.expected_version is None) or (
                not required and "expected_version" in value.model_fields_set
            ):
                raise PublicInputError(
                    f"expected_version must be supplied exactly when {version_when} is true", "expected_version"
                )
        return value

    validators: dict[str, Any] = {"require_version": require_version} if version_when is not None else {}
    inputs = create_model(
        named_handler.__name__ + "Input",
        __config__=ConfigDict(extra="forbid"),
        __validators__=validators,
        **fields,
    )
    return Definition(
        named_handler.__name__,
        group,
        effect,
        inspect.getdoc(handler) or named_handler.__name__.replace("_", " ").capitalize(),
        inputs,
        handler,
        containers,
        version_when,
    )


def validate_catalog(definitions: Sequence[Definition]) -> None:
    names: set[str] = set()
    for contract in definitions:
        if contract.name in names:
            raise ValueError(f"Duplicate platform tool: {contract.name}")
        names.add(contract.name)
        if "request_body" in contract.inputs.model_fields:
            raise ValueError(f"Platform tool cannot expose an HTTP body: {contract.name}")
        version = contract.inputs.model_fields.get("expected_version")
        if contract.version_when is not None:
            condition = contract.inputs.model_fields.get(contract.version_when)
            if contract.effect != "write" or version is None or condition is None or condition.annotation is not bool:
                raise ValueError(f"Invalid conditional platform precondition: {contract.name}")
        elif version is not None and not version.is_required():
            raise ValueError(f"Platform precondition must be required: {contract.name}")


_JSON_RESULT_ADAPTER = TypeAdapter(Any)


class PlatformTool(Tool):
    def __init__(self, contract: Definition, app: FastAPI):
        super().__init__(
            name=contract.name,
            description=contract.description
            + (
                " Never automatically retry a write after an unknown outcome; read the resource to reconcile it."
                if contract.effect == "write"
                else ""
            ),
            parameters=contract.inputs.model_json_schema(),
            annotations=ToolAnnotations(
                read_only_hint=contract.effect == "read",
                destructive_hint=contract.effect == "write",
                idempotent_hint=False,
                open_world_hint=True,
            ),
            meta={PLATFORM_METADATA: {"group": contract.group, "effect": contract.effect}},
        )
        self._contract = contract
        self._app = app

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        incoming = get_http_request()
        # Parent state owns the runtime, catalog and import budgets, never FastMCP's child app.
        request = Request({**incoming.scope, "app": self._app})
        credential = cached_credential(request)
        contract = self._contract
        identity = request_id(request.scope)
        if credential is None or credential.platform is None or contract.group not in credential.platform.groups:
            return ToolResult(
                structured_content={
                    "error": system_error("forbidden", "Platform tool is not admitted."),
                    "request_id": identity,
                },
                is_error=True,
            )
        try:
            kwargs = contract.parse_arguments(arguments)
        except ValidationError as error:
            return ToolResult(
                structured_content={"error": argument_error(error), "request_id": identity},
                is_error=True,
            )
        try:
            context = ToolContext(
                self._app.state.runtime,
                credential.principal,
                await current_workspace(credential.principal, request.headers.get("x-workspace-id")),
                request,
                credential.platform.run_id,
            )
            token = tool_response.set(True)
            try:
                result = await contract.handler(context, **kwargs)
            finally:
                tool_response.reset(token)
            value = _JSON_RESULT_ADAPTER.dump_python(result, mode="json")
            output = value if isinstance(value, dict) else {"result": value}
            return ToolResult(structured_content={**output, "request_id": identity})
        except ValidationError:
            # The public input passed. A validation error raised by the handler can
            # describe private stored data; never project it as a caller correction.
            return ToolResult(
                structured_content={
                    "error": {"code": "tool_validation_failed", "message": "The tool could not validate its data."},
                    "request_id": identity,
                },
                is_error=True,
            )
        except ServiceError as error:
            return ToolResult(
                structured_content={
                    "error": {"code": error.code, "message": error.message, "details": error.details},
                    "request_id": identity,
                },
                is_error=True,
            )

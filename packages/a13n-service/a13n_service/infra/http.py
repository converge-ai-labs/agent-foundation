"""Request IDs and the request log, the HTTP error envelope, strong resource preconditions, request idempotency keys
and the headers stored content is served with."""

import asyncio
import time
from typing import Annotated, Any, Literal, Protocol
from urllib.parse import quote

from a13n_logging import exception_details, get_logger, log_context
from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, JsonValue, StringConstraints
from redis.exceptions import RedisError
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from a13n_service.infra.errors import RETRY_AFTER, ErrorCode, ServiceError, invalid, not_found
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.telemetry import meter

logger = get_logger(__name__)

REQUEST_ID_HEADER = "X-Request-Id"
RETRY_AFTER_HEADER = "Retry-After"

LOGIN_SESSION_ONLY_KEY = "x-a13n-login-session-only"
LOGIN_SESSION_ONLY = {LOGIN_SESSION_ONLY_KEY: True}
DEVICE_CREDENTIAL_HEADER = "X-A13n-Device-Credential"
DEVICE_CREDENTIAL_SECURITY = {"security": [{"deviceCredential": []}]}
NO_SAFE_READ_RETRY = {"x-a13n-retry": "none"}
MCP_EFFECT = "x-a13n-mcp-effect"


def mcp_operation(effect: Literal["read", "write"]) -> dict[str, Any]:
    """Admit an operation to external MCP and declare its effect."""
    return {"x-a13n-mcp": True, MCP_EFFECT: effect}


def etag_responses(
    status: int = 200, *, responses: dict[int | str, dict[str, Any]] | None = None, configuration_only: bool = False
) -> dict:
    """Document version headers without replacing existing success bodies or alternate responses."""
    result = dict(responses or {})
    result.setdefault(status, {})
    description = (
        "Configuration version for If-Match; not a validator of the complete response."
        if configuration_only
        else "Strong entity tag for the resource version."
    )
    headers = {"ETag": {"description": description, "schema": {"type": "string"}}}
    if configuration_only:
        headers["Cache-Control"] = {"description": "No storage or reuse by HTTP caches.", "schema": {"type": "string"}}
    return {
        code: {**value, "headers": {**value.get("headers", {}), **headers}} if str(code).startswith("2") else value
        for code, value in result.items()
    }


REQUEST_DURATION = meter.create_histogram(
    "http.server.request.duration",
    unit="s",
    description="Time from receiving an HTTP request until its response ends, streams included",
    explicit_bucket_boundaries_advisory=(0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10),
)
RESPONSE_START = meter.create_histogram(
    "a13n.http.response_start.duration",
    unit="s",
    description="Request to response headers; not first model token",
    explicit_bucket_boundaries_advisory=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
STREAM_ACTIVE = meter.create_up_down_counter(
    "a13n.stream.active", unit="{connection}", description="Open SSE responses"
)
STREAM_DURATION = meter.create_histogram(
    "a13n.stream.duration",
    unit="s",
    description="SSE response lifetime by close outcome",
    explicit_bucket_boundaries_advisory=(1, 5, 15, 30, 60, 300, 900, 3600, 14400, 86400),
)
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "DELETE", "CONNECT", "OPTIONS", "TRACE", "PATCH"})
# Probes answer every few seconds and say nothing about a business request; measured separately, never logged.
_UNLOGGED_ROUTES = frozenset({"/healthz", "/readyz"})

_STATUS: dict[ErrorCode, int] = {
    "invalid_argument": 400,
    "invalid_skill_policy": 422,
    "invalid_cursor": 400,
    "unauthenticated": 401,
    "forbidden": 403,
    "not_found": 404,
    "already_exists": 409,
    "conflict": 409,
    "precondition_failed": 412,
    "precondition_required": 428,
    "payload_too_large": 413,
    "request_timeout": 408,
    "disabled": 422,
    "unavailable": 503,
    "rate_limited": 429,
    "internal": 500,
}


class RequestIds:
    """Give every HTTP request an ID, returned as `X-Request-Id` and in error bodies to match reports to logs, and
    add the headers its handling asked every answer to carry (`answer_headers`).

    Every record logged while the request is handled carries its ID, and its end is logged and measured by route
    template, never by URL: paths and query strings can carry identifiers and authorization codes.

    The ID grants nothing and is never taken from the caller. A defect's response is sent outside this middleware
    (Starlette's `ServerErrorMiddleware`), so `error_response` sets the ID too; either way it appears once, and
    a request whose response never started here ends as that 500.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = new_object_id("req")
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        started, status = time.perf_counter(), 500
        streaming, disconnected, outcome = False, False, "completed"

        async def receive_observed() -> Message:
            nonlocal disconnected
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
            return message

        async def send_with_id(message: Message) -> None:
            nonlocal status, streaming
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                streaming = headers.get("content-type", "").split(";", 1)[0] == "text/event-stream"
                if streaming:
                    RESPONSE_START.record(
                        time.perf_counter() - started, _request_attributes(scope, status, streaming=True)
                    )
                    STREAM_ACTIVE.add(1)
                headers[REQUEST_ID_HEADER] = request_id
                answer: Response | None = state.get(_ANSWER)
                if answer is not None:
                    own = {name for name, _ in headers.raw}
                    # Ahead of the response's own headers, which win: one it sets is kept, and a cookie it sets
                    # comes after one of the same name set here (cookies are never combined, so each is added).
                    headers.raw[:0] = [
                        (name, value) for name, value in answer.headers.raw if name == b"set-cookie" or name not in own
                    ]
            await send(message)

        with log_context(request_id=request_id):
            try:
                await self.app(scope, receive_observed, send_with_id)
            except asyncio.CancelledError:
                outcome = "cancelled"
                raise
            except Exception:
                outcome = "failed"
                raise
            finally:
                seconds = time.perf_counter() - started
                if streaming:
                    STREAM_ACTIVE.add(-1)
                    STREAM_DURATION.record(
                        seconds, {"result": "disconnected" if disconnected and outcome == "completed" else outcome}
                    )
                _finished(scope, status, seconds, streaming=streaming)


def _request_attributes(scope: Scope, status: int, *, streaming: bool) -> dict[str, str | int]:
    route = scope.get("route")
    template = route.path if route is not None else "unmatched"
    # Console fallback and MCP mounts have no route template. Use the namespace only
    # to classify them; the raw path is never exported as a label.
    path = route.path if route is not None else scope["path"]
    kind = (
        "probe"
        if template in _UNLOGGED_ROUTES
        else "stream"
        if streaming
        else "api"
        if path == "/api" or path.startswith("/api/")
        else "static"
    )
    return {
        "http.request.method": scope["method"] if scope["method"] in _METHODS else "_OTHER",
        "http.route": template,
        "http.response.status_code": status,
        "a13n.request.kind": kind,
    }


def _finished(scope: Scope, status: int, seconds: float, *, streaming: bool = False) -> None:
    attributes = _request_attributes(scope, status, streaming=streaming)
    template = attributes["http.route"]
    REQUEST_DURATION.record(seconds, attributes)
    if template not in _UNLOGGED_ROUTES:
        logger.info(
            "Request finished",
            extra={
                "method": scope["method"],
                "route": template,
                "status": status,
                "duration_ms": round(seconds * 1000),
            },
        )


def request_id(scope: Scope) -> str | None:
    return scope.get("state", {}).get("request_id")


_ANSWER = "answer_headers"


def answer_headers(request: Request) -> Response:
    """Headers every response to `request` carries, whatever answers it: a serialized result, the route's own
    `Response` or an error (FastAPI merges an injected `Response` into the first only)."""
    state = request.scope.setdefault("state", {})
    answer = state.get(_ANSWER)
    if answer is None:
        answer = state[_ANSWER] = Response()
        del answer.headers["content-length"]
    return answer


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    details: dict[str, JsonValue]
    # The response's `X-Request-Id`, to match a report to the Service's logs.
    request_id: str | None


class ErrorEnvelope(BaseModel):
    """How every failure answers, whatever its status."""

    error: ErrorBody


def error_response(error: ServiceError, request_id: str | None) -> JSONResponse:
    headers = {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}
    if request_id is not None:
        headers[REQUEST_ID_HEADER] = request_id
    if error.code == "rate_limited":
        headers[RETRY_AFTER_HEADER] = str(error.details.get(RETRY_AFTER, 1))
    if error.code in {"payload_too_large", "request_timeout"}:
        headers["Connection"] = "close"  # the rest of the body is never read
    body = {"code": error.code, "message": error.message, "details": error.details, "request_id": request_id}
    return JSONResponse({"error": body}, status_code=_STATUS[error.code], headers=headers)


async def service_error_response(request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ServiceError):
        raise error
    return error_response(error, request_id(request.scope))


async def validation_error_response(request: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise error
    # Pydantic input and custom messages can contain secrets; expose only locations and codes.
    # A PATCH's MISSING branch adds a diagnostic and a synthetic union label, neither names an input field.
    issues = error.errors()
    optional_paths = {tuple(item["loc"][:-1]) for item in issues if item["type"] == "missing_sentinel_error"}
    fields: list[JsonValue] = []
    seen: set[tuple[str, str]] = set()
    for item in issues:
        if item["type"] == "missing_sentinel_error":
            continue
        location = tuple(item["loc"])
        field = ".".join(str(part) for index, part in enumerate(location) if location[:index] not in optional_paths)
        issue = (field, str(item["type"]))
        if issue not in seen:
            seen.add(issue)
            fields.append({"field": issue[0], "reason": issue[1]})
        if len(fields) == 20:
            break
    failure = ServiceError("invalid_argument", "Request validation failed", {"fields": fields})
    return error_response(failure, request_id(request.scope))


async def routing_error_response(request: Request, error: Exception) -> JSONResponse:
    """Refusals raised before a route runs: no route answers the method and path (404 and 405 alike), or the body
    could not be parsed (400)."""
    if not isinstance(error, HTTPException):
        raise error
    if error.status_code == 400:
        failure = invalid("body", "unparsable")
    else:
        failure = not_found("route", f"{request.method} {request.url.path}")
    return error_response(failure, request_id(request.scope))


# Failures that mean a dependency is unreachable or too slow, not that the request or the code is wrong.
DEPENDENCY_ERRORS: dict[type[Exception], str] = {
    OperationalError: "database",
    InterfaceError: "database",
    PoolTimeout: "database",
    RedisError: "redis",
}


async def dependency_error_response(request: Request, error: Exception) -> JSONResponse:
    dependency = next(name for kind, name in DEPENDENCY_ERRORS.items() if isinstance(error, kind))
    logger.warning(
        "Dependency unavailable",
        extra={
            "dependency": dependency,
            "error_type": type(error).__name__,
            "exception_details": exception_details(error),
        },
    )
    failure = ServiceError("unavailable", f"The {dependency} is unavailable", {"dependency": dependency})
    return error_response(failure, request_id(request.scope))


async def internal_error_response(request: Request, error: Exception) -> JSONResponse:
    """The envelope for a defect, logged with safe exception details and the request's ID. It answers outside
    `RequestIds`, whose log context has ended, so the ID is passed explicitly."""
    identity = request_id(request.scope)
    logger.error(
        "Unhandled error",
        extra={
            "error_type": type(error).__name__,
            "exception_details": exception_details(error),
            "request_id": identity,
        },
    )
    return error_response(ServiceError("internal", "Internal error"), identity)


def install_error_envelope(app: FastAPI) -> None:
    """Every failure a route lets escape answers in the one error envelope, with the request's ID.

    Install after other middleware, so the request ID wraps them all.
    """
    app.add_middleware(RequestIds)
    app.add_exception_handler(ServiceError, service_error_response)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    app.add_exception_handler(HTTPException, routing_error_response)
    for kind in DEPENDENCY_ERRORS:
        app.add_exception_handler(kind, dependency_error_response)
    app.add_exception_handler(Exception, internal_error_response)


def document_errors(openapi: dict[str, Any]) -> None:
    """Describe failures in an OpenAPI document as the Service sends them: every API operation answers a failure
    in `ErrorEnvelope`, and request validation is `400 invalid_argument`, never FastAPI's default 422."""
    components = openapi.setdefault("components", {})
    schemas = components.setdefault("schemas", {})
    for unused in ("HTTPValidationError", "ValidationError"):
        schemas.pop(unused, None)
    envelope = ErrorEnvelope.model_json_schema(ref_template="#/components/schemas/{model}")
    schemas.update(envelope.pop("$defs"))
    schemas[ErrorEnvelope.__name__] = envelope
    shared = components.setdefault("responses", {})
    shared["Error"] = {
        "description": "The failure, in the one error envelope",
        "headers": {REQUEST_ID_HEADER: {"schema": {"type": "string"}}},
        "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{ErrorEnvelope.__name__}"}}},
    }
    shared["RateLimited"] = {
        **shared["Error"],
        "description": "Rate limit or available capacity exceeded",
        "headers": {
            **shared["Error"]["headers"],
            RETRY_AFTER_HEADER: {
                "description": "Delay in whole seconds before retrying",
                "schema": {"type": "integer", "minimum": 0},
            },
        },
    }
    error = {"$ref": "#/components/responses/Error"}
    unseen = _RATE_LIMITED.copy()
    for path, operations in openapi["paths"].items():
        if not path.startswith("/api/"):
            continue
        for operation in operations.values():
            operation_id = operation["operationId"]
            unseen.discard(operation_id)
            responses = operation["responses"]
            if responses.pop("422", None) is not None:
                responses["400"] = error
            responses["default"] = error
            if "429" in responses or operation_id in _RATE_LIMITED:
                responses["429"] = {"$ref": "#/components/responses/RateLimited"}
    if unseen:
        raise ValueError(f"Unknown operation IDs in _RATE_LIMITED: {', '.join(sorted(unseen))}")


# The operation guards and use cases can return 429 before or during work.
_RATE_LIMITED = {
    "accept",
    "bootstrap_administrator",
    "change_password",
    "complete_authorization",
    "confirm_email_change",
    "confirm_password_reset",
    "create_client_pairing",
    "create_schedule",
    "create_skill",
    "create_skill_revision",
    "create_upload",
    "disable_account",
    "duplicate_schedule",
    "edit_entry",
    "fork_run",
    "password_login",
    "query_device_metrics",
    "query_environment_metrics",
    "query_metrics_data_source",
    "receive_connector_webhook",
    "register_with_invite_link",
    "request_password_reset",
    "resume_run",
    "submit_message",
    "update_profile",
    "validate_skill",
}

# Non-keyed POSTs whose unchanged repeat is a query or targets the same durable effect.
_SAFE_REPEAT_POSTS = {
    "create_asset",  # One asset per upload; a different name conflicts.
    "create_finding",  # One submission per workspace, producer and source key.
    "cancel_tool_execution",  # One stop intent on an immutable execution ID.
    "respond_to_tool_execution",  # Replays the same settlement for the same response key.
    "cancel_run",  # One stop intent on an immutable Run ID.
    "preview_schedule",
    "query_device_metrics",
    "query_environment_metrics",
    "query_metrics_data_source",
    "search_records",
    "validate_agent",
    "validate_skill",
    "vercel_provider_options",
}


def _etag_owner(path: str) -> str:
    collection, _, suffix = path.removeprefix("/api/v1/").partition("/")
    child = suffix.partition("/")[2].partition("/")[0]
    match collection, child:
        case "memories", "files" | "revisions":
            return "memory_file"
        case "memories", "organization":
            return "memory_organization"
        case "memories", _:
            return "memory"
        case "organizations" | "workspaces", "invitations":
            return "invitation"
        case "organizations" | "workspaces", "invite-links":
            return "invite_link"
        case "users" | "workspaces", "keys":
            return "api_key"
        case "workspaces", "service-accounts":
            return "service_account"
        case "media-understanding-defaults", _:
            return "workspace"
        case "environments", "desktop-control":
            return "desktop_control"
        case "client-environments", _:
            return "environment"
        case _:
            return collection.removesuffix("s").replace("-", "_")


def document_operation_metadata(openapi: dict[str, Any]) -> None:
    """Derive the SDK-facing guarantees from declared HTTP headers and operation semantics."""
    unseen = _SAFE_REPEAT_POSTS.copy()
    for path, methods in openapi["paths"].items():
        for method, operation in methods.items():
            headers = {
                parameter["name"].lower(): parameter
                for parameter in operation.get("parameters", ())
                if parameter["in"] == "header"
            }
            if precondition := headers.get("if-match"):
                schema = precondition["schema"]
                operation.setdefault(
                    "x-a13n-if-match",
                    {"owner": _etag_owner(path), "required": schema.pop(_IF_MATCH_REQUIRED, True)},
                )
            if method != "post":
                continue
            if "idempotency-key" in headers:
                responses = operation["responses"]
                # Creation and acceptance replay the same representation with 200.
                for status in ("201", "202"):
                    if status in responses:
                        responses.setdefault("200", {**responses[status], "description": "Replayed request"})
                        break
                operation["x-a13n-safe-repeat"] = True
            elif operation["operationId"] in _SAFE_REPEAT_POSTS:
                unseen.discard(operation["operationId"])
                operation["x-a13n-safe-repeat"] = True
    if unseen:
        raise ValueError(f"Unknown unkeyed POST operation IDs in _SAFE_REPEAT_POSTS: {', '.join(sorted(unseen))}")


class Versioned(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def version(self) -> int: ...


class KeyVersioned(Protocol):
    """A view of a kind identified by key: a model."""

    @property
    def key(self) -> str: ...

    @property
    def version(self) -> int: ...


def etag(identifier: str, version: int) -> str:
    return f'"{identifier}:{version}"'


def tagged[V: Versioned](response: Response, resource: V, *, configuration_only: bool = False) -> V:
    """Set the version tag, retaining its v1 wire format on uncacheable combined configuration views."""
    response.headers["ETag"] = etag(resource.id, resource.version)
    if configuration_only:
        response.headers["Cache-Control"] = "no-store"
    return resource


def key_tagged[V: KeyVersioned](response: Response, resource: V) -> V:
    """`tagged` for a kind identified by key."""
    response.headers["ETag"] = etag(resource.key, resource.version)
    return resource


def require_match(value: str | None, identifier: str, version: int) -> None:
    """`identifier` is the resource's ID, or its key for a kind identified by key."""
    current = etag(identifier, version)
    if value is None:
        raise ServiceError("precondition_required", "If-Match is required", {"header": "If-Match"})
    if value != current:
        raise ServiceError("precondition_failed", "Resource changed", {"current_etag": current})


# Stored tenant bytes are never interpreted in the Service's origin: no type sniffing, no active content, no caching.
STORED_CONTENT_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "Cache-Control": "private, no-store",
}


def download_headers(filename: str | None) -> dict[str, str]:
    """Headers for stored bytes served as a file to save, never to render."""
    disposition = "attachment" if filename is None else f"attachment; filename*=UTF-8''{quote(filename, safe='')}"
    return {**STORED_CONTENT_HEADERS, "Content-Disposition": disposition}


# Names the MCP argument that carries an entity tag without its HTTP quoting; the generated tool quotes it.
MCP_ENTITY_TAG = "x-a13n-mcp-entity-tag"
_IF_MATCH_REQUIRED = "x-a13n-if-match-required"


# The ETag a client read, presented to change that resource; `require_match` decides whether it is current. The
# tag is the view's `"{id}:{version}"`, or `"{key}:{version}"` for a kind identified by key, so a list row gives
# it without another read. MCP tools take it as `expected_version`.
def _if_match_header(*, required: bool):
    return Header(
        alias="If-Match",
        max_length=512,
        description='The resource\'s ETag: `"{id}:{version}"` of its current view, `"{key}:{version}"` for a model',
        json_schema_extra={MCP_ENTITY_TAG: "expected_version", _IF_MATCH_REQUIRED: required},
    )


IfMatch = Annotated[str | None, _if_match_header(required=True)]
IfMatchWhenPresent = Annotated[str | None, _if_match_header(required=False)]

# The page size of a cursor-paged list.
PageLimit = Annotated[int, Query(ge=1, le=100)]

# Commands that create work take a caller-chosen key; a retry with the same key and body replays the result.
IdempotencyValue = Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r"^[!-~]+$")]
IdempotencyKey = Annotated[IdempotencyValue, Header(alias="Idempotency-Key")]

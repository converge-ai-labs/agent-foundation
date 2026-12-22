"""One detached error contract shared by Service operations and HTTP."""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, Literal

from pydantic import JsonValue

IDEMPOTENCY_KEY_REUSED = "idempotency_key_reused"

type ErrorCode = Literal[
    "invalid_argument",
    "invalid_skill_policy",
    "invalid_cursor",
    "unauthenticated",
    "forbidden",
    "not_found",
    "already_exists",
    "conflict",
    "precondition_failed",
    "precondition_required",
    "payload_too_large",
    "request_timeout",
    "disabled",
    "unavailable",
    "rate_limited",
    "internal",
]


class PublicInputError(ValueError):
    """A validator's explicit correction, safe to show without its input or exception context."""

    def __init__(self, message: str, *path: str):
        super().__init__(message)
        self.path = path


def input_issues(
    issues: Sequence[Mapping[str, Any]],
) -> Iterator[tuple[tuple[str | int, ...], Mapping[str, Any]]]:
    """An omitted-field union contributes both a MISSING error and a synthetic branch label."""
    optional_paths = {tuple(item["loc"][:-1]) for item in issues if item["type"] == "missing_sentinel_error"}
    for item in issues:
        if item["type"] == "missing_sentinel_error":
            continue
        location = tuple(item["loc"])
        yield tuple(part for index, part in enumerate(location) if location[:index] not in optional_paths), item


class ServiceError(Exception):
    def __init__(self, code: ErrorCode, message: str, details: Mapping[str, JsonValue] | None = None):
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message
        self.details = dict(details or {})


def not_found(kind: str, resource_id: str) -> ServiceError:
    return ServiceError("not_found", f"{kind} {resource_id} not found", {"kind": kind, "id": resource_id})


def conflict(kind: str, resource_id: str, reason: str, **details: JsonValue) -> ServiceError:
    """A state rule refused the operation; `reason` is a stable machine-readable word, `details` what it bounds."""
    message = f"{kind} {resource_id}: {reason.replace('_', ' ')}"
    return ServiceError("conflict", message, {"kind": kind, "id": resource_id, "reason": reason, **details})


def disabled(kind: str, resource_id: str) -> ServiceError:
    return ServiceError("disabled", f"{kind} {resource_id} is disabled", {"kind": kind, "id": resource_id})


def invalid(
    field: str, reason: str, *, message: str | None = None, details: Mapping[str, JsonValue] | None = None
) -> ServiceError:
    return ServiceError(
        "invalid_argument",
        message or f"{field}: {reason}",
        {**(details or {}), "fields": [{"field": field, "reason": reason}]},
    )


def field_issue(error: ServiceError) -> dict[str, JsonValue]:
    """The first field error, for callers that recover a specific invalid reference."""
    fields = error.details.get("fields")
    if isinstance(fields, list) and fields and isinstance(fields[0], dict):
        return fields[0]
    return {}


# The `rate_limited` detail HTTP also sends as `Retry-After`.
RETRY_AFTER = "retry_after_seconds"


def rate_limited(
    message: str, retry_after_seconds: int, details: Mapping[str, JsonValue] | None = None
) -> ServiceError:
    return ServiceError("rate_limited", message, {RETRY_AFTER: retry_after_seconds, **(details or {})})


@contextmanager
def at_field(path: str) -> Iterator[None]:
    """A referenced resource that is missing, disabled or unusable makes the field at `path` invalid.

    The details keep the resource's kind and ID, or a model's key; a refused permission stays `forbidden`.
    """
    try:
        yield
    except ServiceError as error:
        if error.code == "forbidden" or (error.code == "disabled" and "app_id" in error.details):
            raise ServiceError(error.code, error.message, {**error.details, "field": path}) from None
        reason = field_issue(error).get("reason") or error.details.get("reason")
        details = {key: value for key, value in error.details.items() if key not in {"field", "fields", "reason"}}
        raise invalid(path, reason if isinstance(reason, str) else error.code, details=details) from None

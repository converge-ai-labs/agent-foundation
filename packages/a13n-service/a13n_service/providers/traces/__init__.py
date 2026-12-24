"""The trace backend contract: where Harness spans are exported, and a read-only span query against them.

Backends report spans as they stored them; nothing they return is trusted for tenancy, so callers check every
span's correlation attributes themselves. Every read is bounded by a deadline and a response size. A response
over that size is `payload_too_large`; any other backend failure is the one `unavailable` error naming the backend.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, ClassVar, Literal, Protocol

import anyio
import httpx2
from a13n_harness.observation import redact_json
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_logging import exception_details, get_logger
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from a13n_service.infra.errors import ServiceError
from a13n_service.infra.outbound import open_http

if TYPE_CHECKING:
    from a13n_service.providers.traces.search import SearchQuery, TraceSearchPage

logger = get_logger(__name__)

# One page of spans; the Harness bounds each span's recorded input and output to 8 KiB.
MAX_RESPONSE_BYTES = 8388608
MAX_PAGES = 500


TraceBackendType = Literal["langfuse", "logfire"]


class SpanEvent(BaseModel):
    """Something the span recorded at one moment, such as an exception."""

    model_config = ConfigDict(frozen=True)

    name: str
    timestamp: datetime
    attributes: dict[str, JsonValue]


class SpanLink(BaseModel):
    """Another span this one relates to, in its own trace or another."""

    model_config = ConfigDict(frozen=True)

    trace_id: str
    span_id: str
    attributes: dict[str, JsonValue]


class InstrumentationScope(BaseModel):
    """The instrumentation library that recorded the span."""

    model_config = ConfigDict(frozen=True)

    name: str
    version: str | None


class Span(BaseModel):
    """One span as the backend stored it; `attributes` are its OpenTelemetry attributes.

    Fields a backend does not keep are null or empty.
    """

    model_config = ConfigDict(frozen=True)

    trace_id: str
    id: str
    parent_id: str | None
    name: str
    # The observation kind the Harness assigns: agent, generation, tool, or span for anything else.
    kind: str
    started_at: datetime
    ended_at: datetime | None
    status: Literal["ok", "error"]
    status_message: str | None
    # The backend's severity name in lower case, such as Langfuse `default` or `error`, or Logfire `info`.
    level: str | None
    model: str | None
    usage: dict[str, int]
    cost_usd: Decimal | None
    input: JsonValue
    output: JsonValue
    attributes: dict[str, JsonValue]
    # The attributes of the process that exported the span, such as `service.name`.
    resource_attributes: dict[str, JsonValue]
    scope: InstrumentationScope | None
    events: list[SpanEvent]
    links: list[SpanLink]
    source_url: str | None
    session_url: str | None = None
    environment: str | None = None
    version: str | None = None
    release: str | None = None
    trace_name: str | None = None
    session_id: str | None = None
    user_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    time_to_first_token_seconds: float | None = None
    cost_details: dict[str, Decimal] = Field(default_factory=dict)
    model_parameters: dict[str, JsonValue] = Field(default_factory=dict)

    def redacted_context(self) -> dict[str, JsonValue]:
        """Keep promoted context as safe as its copies in span and resource attributes."""
        session = redact_json(self.session_id)
        return {
            "status_message": redact_json(self.status_message),
            "environment": redact_json(self.environment),
            "version": redact_json(self.version),
            "release": redact_json(self.release),
            "trace_name": redact_json(self.trace_name),
            "session_id": session,
            "session_url": self.session_url if session == self.session_id else None,
            "user_id": redact_json(self.user_id),
            "tags": [redact_json(tag) for tag in self.tags],
        }


class SpanPage(BaseModel):
    items: list[Span]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class SpanQuery:
    """Spans started in [started_after, started_before) that carry every one of `attributes` exactly."""

    attributes: Mapping[str, str]
    started_after: datetime
    started_before: datetime
    limit: int
    trace_id: str | None = None
    # Only trace roots: one per attempt, since every attempt's Harness run starts its own trace.
    roots: bool = False
    cursor: str | None = None
    span_id: str | None = None
    # Overview reads still need full correlation attributes for independent tenancy checks.
    include_content: bool = True
    # Request a smaller projection where supported; callers must still strip payloads from summaries.
    metrics_only: bool = False
    # Exact members of bounded root Skill telemetry arrays; never aggregate-input scope.
    skills: Mapping[str, str] = field(default_factory=dict)


MAX_RECORDED_SKILLS = 16


def matches_skills(span: Span, query: SpanQuery) -> bool:
    for key, name in query.skills.items():
        values = span.attributes.get(key)
        if not isinstance(values, list) or name not in values[:MAX_RECORDED_SKILLS]:
            return False
    return True


class TraceProvider(Protocol):
    """One configured trace backend: its OTLP/HTTP export target and its span query."""

    type: ClassVar[TraceBackendType]

    @property
    def otlp_endpoint(self) -> str: ...

    @property
    def otlp_headers(self) -> dict[str, str]: ...

    @property
    def query_identity(self) -> str: ...

    async def query(self, query: SpanQuery) -> SpanPage: ...

    async def search_traces(self, query: "SearchQuery", owner: str) -> "TraceSearchPage": ...


def unavailable(provider: str) -> ServiceError:
    return ServiceError("unavailable", "The trace backend is unavailable", {"dependency": f"trace:{provider}"})


def too_large(provider: str) -> ServiceError:
    """The backend answered with more than one response may hold: a size failure, not a backend outage."""
    return ServiceError(
        "payload_too_large",
        f"The trace backend response exceeds its {MAX_RESPONSE_BYTES} byte limit",
        {"dependency": f"trace:{provider}", "limit": MAX_RESPONSE_BYTES},
    )


async def read_json(
    provider: str,
    method: Literal["GET", "POST"],
    url: str,
    *,
    timeout: float,
    headers: Mapping[str, str],
    params: Mapping[str, str] | None = None,
    body: JsonValue = None,
) -> JsonValue:
    """Send one read under a deadline and the response bound, returning the decoded JSON body."""
    policy = EndpointPolicy()
    try:
        with anyio.fail_after(timeout):
            async with open_http(policy, timeout=timeout, max_bytes=MAX_RESPONSE_BYTES) as client:
                response = await client.request(method, url, headers=headers, params=params, json=body)
    except (httpx2.HTTPError, ServiceError, TimeoutError, ValueError) as error:
        if isinstance(error, ServiceError) and error.code == "payload_too_large":
            logger.warning("Trace backend response exceeded its byte limit", extra={"limit": MAX_RESPONSE_BYTES})
            raise too_large(provider) from error
        logger.warning(
            "Trace backend query failed",
            extra={"error_type": type(error).__name__, "exception_details": exception_details(error)},
        )
        raise unavailable(provider) from error
    if response.status_code != 200:
        logger.warning("Trace backend refused a query", extra={"status": response.status_code})
        raise unavailable(provider)
    try:
        return json.loads(response.content)
    except (ValueError, RecursionError) as error:
        raise unavailable(provider) from error


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_json_text(value: JsonValue) -> JsonValue:
    """JSON text as structure, any other value as it is: the Harness and Pydantic AI record span content,
    and backends may return attribute maps, as JSON text."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (ValueError, RecursionError):
            return value
    return value


def parse_json_map(value: JsonValue) -> dict[str, JsonValue]:
    """An attribute map, sent as an object or as JSON text; anything else is empty."""
    decoded = parse_json_text(value)
    return dict(decoded) if isinstance(decoded, dict) else {}

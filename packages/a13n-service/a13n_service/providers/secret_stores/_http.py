"""Origin-pinned HTTP and short-lived login state shared by secret adapters."""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from time import monotonic
from typing import Annotated, Any
from urllib.parse import quote

import httpx2
from a13n_harness.providers.endpoint_policy import EndpointPolicy, EndpointPolicyError
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr

from a13n_service.infra.errors import ServiceError
from a13n_service.infra.outbound import fetch_private, open_http
from a13n_service.infra.ttl_cache import TTLCache
from a13n_service.providers.secret_stores.definition import BackendContext, SecretStoreError, normalize_origin

MAX_BYTES = 256 * 1024


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


Origin = Annotated[str, Field(max_length=2048), AfterValidator(normalize_origin)]


def _visible(value: SecretStr) -> SecretStr:
    if not is_token(value.get_secret_value()):
        raise ValueError("Expected an ASCII token without whitespace")
    return value


Token = Annotated[SecretStr, AfterValidator(_visible)]


def is_token(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 16 * 1024 and all("!" <= char <= "~" for char in value)


def bearer(value: Any) -> str:
    if not isinstance(value, str) or not is_token(value):
        raise SecretStoreError("secret_format_invalid")
    return value


def allow_custom(origin: str | None, context: BackendContext, *, https: bool = False) -> None:
    if origin is not None and (
        not context.trusts_origin(origin, configured=True) or (https and not origin.startswith("https://"))
    ):
        raise SecretStoreError("secret_store_endpoint_denied")


def path_segment(value: str | int) -> str:
    return quote(str(value), safe="")


class Stateless:
    async def aclose(self) -> None:
        pass


async def request(
    context: BackendContext,
    origin: str,
    method: str,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, str] | None = None,
    content: bytes | None = None,
    data: Mapping[str, str] | None = None,
    json_body: Mapping[str, Any] | None = None,
    read_statuses: frozenset[int] = frozenset(),
    sign: Callable[[httpx2.Request], None] | None = None,
    metadata_ip: str | None = None,
    configured: bool = False,
) -> httpx2.Response:
    policy = (
        context.endpoint_policy(origin, configured=configured)
        if metadata_ip is None
        else EndpointPolicy.from_http_origins(require_https=True, http_origins=(origin,))
    )
    try:
        async with open_http(
            policy,
            timeout=context.operation_seconds,
            max_bytes=MAX_BYTES,
            origin=origin,
            direct_only=True,
            metadata_ip=metadata_ip,
        ) as client:
            outbound = client.build_request(
                method, origin + path, headers=headers, params=params, content=content, data=data, json=json_body
            )
            if sign is not None:
                sign(outbound)
            response = await fetch_private(client, outbound, read_statuses=read_statuses)
    except EndpointPolicyError:
        raise SecretStoreError("secret_store_endpoint_denied") from None
    except (httpx2.TimeoutException, TimeoutError):
        raise SecretStoreError("secret_store_timeout", retryable=True) from None
    except ServiceError:
        raise SecretStoreError("secret_format_invalid") from None
    except httpx2.HTTPError:
        raise SecretStoreError("secret_store_unavailable", retryable=True) from None
    status = response.status_code
    if 300 <= status < 400:
        raise SecretStoreError("secret_store_endpoint_denied")
    if status >= 500 or status in {408, 429}:
        raise SecretStoreError("secret_store_unavailable", retryable=True)
    return response


def check(response: httpx2.Response, *, lookup: bool = False) -> None:
    if response.status_code == 404 and lookup:
        raise SecretStoreError("secret_not_found")
    if not response.is_success:
        raise SecretStoreError("secret_access_denied")


def object_json(value: bytes | str) -> dict[str, Any]:
    try:
        obj = json.loads(value)
    except (ValueError, RecursionError):
        raise SecretStoreError("secret_format_invalid") from None
    if not isinstance(obj, dict):
        raise SecretStoreError("secret_format_invalid")
    return obj


def error_object(response: httpx2.Response) -> dict[str, Any]:
    """Unreadable provider error bodies do not override their HTTP status."""
    try:
        return object_json(response.content)
    except (httpx2.ResponseNotRead, SecretStoreError):
        return {}


def object_field(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise SecretStoreError("secret_format_invalid")
    return obj


def text_field(value: Any) -> str:
    if not isinstance(value, str):
        raise SecretStoreError("secret_format_invalid")
    return value


def select_value(value: Any, field: str | None) -> SecretStr:
    decoded = text_field(value)
    if field is None:
        return SecretStr(decoded)
    fields = object_json(decoded)
    if field not in fields:
        raise SecretStoreError("secret_field_missing")
    return SecretStr(text_field(fields[field]))


def token_duration(value: Any) -> float:
    if isinstance(value, int | float | str) and not isinstance(value, bool):
        try:
            return min(float(value), 60.0)
        except (OverflowError, ValueError):
            pass
    return 0.0


class LoginCache[T]:
    """One short login per resource generation and authority; no token goes to disk."""

    def __init__(self) -> None:
        self.values: TTLCache[tuple[str, int], T] = TTLCache(maxsize=256, ttl=60)
        self.locks = tuple(asyncio.Lock() for _ in range(32))

    @staticmethod
    def _key(context: BackendContext) -> tuple[str, int]:
        return context.store_id, context.store_version

    async def get(self, context: BackendContext, login: Callable[[], Awaitable[tuple[T, float]]]) -> T:
        key = self._key(context)
        async with self.locks[hash(key) % len(self.locks)]:
            if (value := self.values.get(key)) is not None:
                return value
            start = monotonic()
            value, duration = await login()
            if duration > 0:
                self.values.put(key, value, ttl=min(60, duration) - 1 - (monotonic() - start))
            return value

    def invalidate(self, context: BackendContext, value: T) -> None:
        key = self._key(context)
        if self.values.get(key) == value:
            self.values.discard(key)

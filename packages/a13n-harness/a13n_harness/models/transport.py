"""Caller-owned HTTP transport construction for native Model providers."""

from __future__ import annotations

import math
import os
import re
import ssl
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from functools import lru_cache
from types import TracebackType
from typing import Any, Self

import httpx2
from pydantic_ai._run_context import set_current_run_context
from pydantic_ai.retries import AsyncHTTPX2TenacityTransport, RetryConfig, wait_retry_after
from tenacity import retry_if_exception, stop_after_attempt, wait_exponential

from a13n_harness.configuration import RunConfiguration
from a13n_harness.http import MODEL_OWNS_RETRY, outbound_tls_verify
from a13n_harness.providers.http_transport import GuardedHTTPTransport

_CA_HASH_ENTRY = re.compile(r"[0-9a-f]{8}\.[0-9]+", re.IGNORECASE)
type _CAIdentity = tuple[int, int, int, int, int]
type _CADirectoryRevision = tuple[_CAIdentity, tuple[tuple[str, _CAIdentity], ...]]


def _ca_identity(info: os.stat_result) -> _CAIdentity:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _ca_directory_revision(capath: str) -> _CADirectoryRevision:
    # OpenSSL retains roots after looking them up in a hash directory. Reuse
    # the context only while those entries and their symlink targets are stable.
    directory_identity = _ca_identity(os.stat(capath))
    entries = []
    with os.scandir(capath) as directory:
        for entry in directory:
            if _CA_HASH_ENTRY.fullmatch(entry.name):
                try:
                    entries.append((entry.name, _ca_identity(entry.stat())))
                except FileNotFoundError:
                    continue
    return directory_identity, tuple(sorted(entries))


def _new_cafile_ssl_context(cafile: str, capath: str | None) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=cafile, capath=capath)
    context.set_alpn_protocols(["http/1.1"])
    return context


@lru_cache(maxsize=8)
def _cached_cafile_ssl_context(
    cafile: str, revision: _CAIdentity, capath: str | None, directory: _CADirectoryRevision | None
) -> ssl.SSLContext:
    del revision, directory
    return _new_cafile_ssl_context(cafile, capath)


def cafile_ssl_context(cafile: str, *, capath: str | None = None) -> ssl.SSLContext:
    """Share read-only HTTP/1.1 trust while the CA bundle and optional hash directory are unchanged."""
    try:
        revision = _ca_identity(os.stat(cafile))
        directory = _ca_directory_revision(capath) if capath else None
    except OSError:
        return _new_cafile_ssl_context(cafile, capath)
    return _cached_cafile_ssl_context(cafile, revision, capath, directory)


def _resolved_tls_verify() -> ssl.SSLContext | bool:
    if not outbound_tls_verify():
        return False
    cafile = os.environ.get("SSL_CERT_FILE")
    if cafile:
        return cafile_ssl_context(cafile)
    # SSL_CERT_DIR uses OpenSSL's lazy hash-directory lookup and OS stores use
    # per-client truststore contexts, so keep httpx2's per-client construction.
    return True


_DEFAULT_LIMITS = httpx2.Limits()
DEFAULT_MODEL_HTTP_RETRY_STATUS_CODES = frozenset({429, 502, 503, 504})
_MAX_RETRY_ERROR_BODY_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class ModelHttpRetryConfig:
    """Bounded retry policy for transient model-provider HTTP failures."""

    attempts: int = 5
    backoff_multiplier: float = 1.0
    max_wait_seconds: float = 30.0
    retry_after_max_wait_seconds: float = 300.0
    status_codes: frozenset[int] = DEFAULT_MODEL_HTTP_RETRY_STATUS_CODES

    def __post_init__(self) -> None:
        if not isinstance(self.attempts, int) or isinstance(self.attempts, bool) or self.attempts <= 0:
            raise ValueError("attempts must be a positive integer")
        for name in ("backoff_multiplier", "max_wait_seconds", "retry_after_max_wait_seconds"):
            value = getattr(self, name)
            if not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be a finite non-negative number")
        status_codes = frozenset(self.status_codes)
        if any(
            not isinstance(status, int) or isinstance(status, bool) or not 100 <= status <= 599
            for status in status_codes
        ):
            raise ValueError("status_codes must contain valid HTTP status integers")
        object.__setattr__(self, "status_codes", status_codes)


DEFAULT_MODEL_HTTP_RETRY_CONFIG = ModelHttpRetryConfig()


def create_model_http_client(
    *,
    # Model requests stream for minutes; connection setup does not.
    timeout: int = 600,
    connect: int = 5,
    transport: httpx2.AsyncBaseTransport | None = None,
    retry: ModelHttpRetryConfig | None = DEFAULT_MODEL_HTTP_RETRY_CONFIG,
    configuration: RunConfiguration | None = None,
) -> httpx2.AsyncClient:
    """Create a caller-owned provider client with transport retries and timeouts.

    The default retry policy follows Pydantic AI's HTTP retry guidance: retry
    transient transport errors and selected rate-limit/gateway statuses, respect
    ``Retry-After``, and fall back to bounded exponential backoff. Pass
    ``retry=None`` to disable automatic retries.

    Without an explicit transport, proxy routing follows httpx2's standard
    environment variables, including ``NO_PROXY``. Retries apply to both direct
    and proxied requests. An explicit transport retains control of routing.

    Request headers remain native ``ModelSettings.extra_headers``. The caller
    passes this client to a compatible provider and owns its lifecycle.
    """

    for name, value in (("timeout", timeout), ("connect", connect)):
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")

    return _ModelHttpClient(
        timeout=httpx2.Timeout(timeout=timeout, connect=connect),
        transport=transport,
        retry=retry,
        configuration=configuration or RunConfiguration(),
    )


class _ModelHttpClient(httpx2.AsyncClient):
    """Let httpx2 own proxy selection, then wrap every selected transport."""

    def __init__(
        self,
        *,
        timeout: httpx2.Timeout,
        transport: httpx2.AsyncBaseTransport | None,
        retry: ModelHttpRetryConfig | None,
        configuration: RunConfiguration,
    ) -> None:
        self._model_retry = retry
        self._private_network_access = configuration.private_network_access

        # Passing a retry wrapper here would disable httpx2's environment proxies.
        async def authorize(request: httpx2.Request) -> None:
            configuration.authorize_url(str(request.url))

        super().__init__(
            verify=_resolved_tls_verify(), timeout=timeout, transport=transport, event_hooks={"request": [authorize]}
        )

    # Keep the dependency's private construction hooks localized here. Delegating
    # all arguments preserves its TLS, proxy and pool defaults without copying
    # its environment parsing, NO_PROXY matching or transport lifecycle.
    def _init_transport(
        self,
        verify: ssl.SSLContext | str | bool = True,
        cert: Any = None,
        trust_env: bool = True,
        http1: bool = True,
        http2: bool = False,
        limits: httpx2.Limits = _DEFAULT_LIMITS,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> httpx2.AsyncBaseTransport:
        return self._wrap_transport(
            transport
            if transport is not None
            else GuardedHTTPTransport(
                self._private_network_access,
                verify=verify,
                trust_env=trust_env,
                http1=http1,
                http2=http2,
                limits=limits,
            )
        )

    def _init_proxy_transport(self, *args: Any, **kwargs: Any) -> httpx2.AsyncBaseTransport:
        return self._wrap_transport(super()._init_proxy_transport(*args, **kwargs))

    def _wrap_transport(self, transport: httpx2.AsyncBaseTransport) -> httpx2.AsyncBaseTransport:
        return ContextFreeHTTPTransport(self._with_retry(transport))

    def _with_retry(self, transport: httpx2.AsyncBaseTransport) -> httpx2.AsyncBaseTransport:
        retry = self._model_retry
        if retry is None:
            return transport
        return _ModelRetryTransport(
            config=RetryConfig(
                retry=retry_if_exception(lambda error: _is_retryable_http_error(error, retry)),
                wait=wait_retry_after(
                    fallback_strategy=wait_exponential(
                        multiplier=retry.backoff_multiplier,
                        max=retry.max_wait_seconds,
                    ),
                    max_wait=retry.retry_after_max_wait_seconds,
                ),
                stop=stop_after_attempt(retry.attempts),
                reraise=True,
            ),
            wrapped=_RetryErrorBodyTransport(transport, retry.status_codes),
            validate_response=lambda response: _validate_retry_response(response, retry),
        )


class ContextFreeHTTPTransport(httpx2.AsyncBaseTransport):
    """Keep the Run out of HTTP transport callbacks and network timers."""

    def __init__(self, transport: httpx2.AsyncBaseTransport) -> None:
        self._transport = transport

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        # Leave tracing and task-affine cancellation intact: only the Pydantic
        # AI RunContext is removed from the AnyIO timers scheduled by I/O.
        with set_current_run_context(None):
            response = await self._transport.handle_async_request(request)
        if isinstance(response.stream, httpx2.AsyncByteStream):
            response.stream = _ContextFreeHTTPStream(response.stream)
        return response

    async def __aenter__(self) -> Self:
        with set_current_run_context(None):
            await self._transport.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None = None,
        exc_value: BaseException | None = None,
        traceback: TracebackType | None = None,
    ) -> None:
        with set_current_run_context(None):
            await self._transport.__aexit__(exc_type, exc_value, traceback)

    async def aclose(self) -> None:
        with set_current_run_context(None):
            await self._transport.aclose()


class _ContextFreeHTTPStream(httpx2.AsyncByteStream):
    def __init__(self, stream: httpx2.AsyncByteStream) -> None:
        self._stream = stream

    async def __aiter__(self) -> AsyncGenerator[bytes]:
        with set_current_run_context(None):
            iterator = aiter(self._stream)
        try:
            while True:
                try:
                    with set_current_run_context(None):
                        chunk = await anext(iterator)
                except StopAsyncIteration:
                    return
                # Restore the Run before returning control to an SSE consumer.
                yield chunk
        finally:
            if isinstance(iterator, AsyncGenerator):
                with set_current_run_context(None):
                    await iterator.aclose()

    async def aclose(self) -> None:
        with set_current_run_context(None):
            await self._stream.aclose()


class _ModelRetryTransport(AsyncHTTPX2TenacityTransport):
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if request.extensions.get(MODEL_OWNS_RETRY):
            assert isinstance(self.wrapped, _RetryErrorBodyTransport)
            return await self.wrapped.wrapped.handle_async_request(request)
        return await super().handle_async_request(request)


class _RetryErrorBodyTransport(httpx2.AsyncBaseTransport):
    """Retain error bodies before the retry validator closes streamed responses."""

    def __init__(self, wrapped: httpx2.AsyncBaseTransport, status_codes: frozenset[int]) -> None:
        self.wrapped = wrapped
        self.status_codes = status_codes

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await self.wrapped.handle_async_request(request)
        if response.status_code not in self.status_codes:
            return response
        content = bytearray()
        try:
            async for chunk in response.aiter_bytes():
                content.extend(chunk[: _MAX_RETRY_ERROR_BODY_BYTES - len(content)])
                if len(content) >= _MAX_RETRY_ERROR_BODY_BYTES:
                    break
        finally:
            await response.aclose()
        # The retained prefix is decoded and may be shorter than the wire body.
        headers = response.headers.copy()
        headers.pop("content-encoding", None)
        headers.pop("content-length", None)
        return httpx2.Response(
            response.status_code,
            headers=headers,
            content=bytes(content),
            request=request,
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        await self.wrapped.aclose()


def _is_retryable_http_error(error: BaseException, config: ModelHttpRetryConfig) -> bool:
    if isinstance(error, httpx2.HTTPStatusError):
        return error.response.status_code in config.status_codes
    return isinstance(error, httpx2.TimeoutException | httpx2.ConnectError | httpx2.ReadError)


def _validate_retry_response(response: httpx2.Response, config: ModelHttpRetryConfig) -> None:
    if response.status_code in config.status_codes:
        response.raise_for_status()


__all__ = [
    "DEFAULT_MODEL_HTTP_RETRY_CONFIG",
    "DEFAULT_MODEL_HTTP_RETRY_STATUS_CODES",
    "ModelHttpRetryConfig",
    "create_model_http_client",
]

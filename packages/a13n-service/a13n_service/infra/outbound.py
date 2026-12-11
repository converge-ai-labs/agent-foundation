"""Host-owned async HTTP clients with endpoint and response bounds.

The endpoint policy checks declared URL hosts, including redirected requests, without DNS prechecks or
address pinning. Native transports and operator-configured proxies own resolution and routing.
The URL and TLS identity are never rewritten.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import partial
from urllib.parse import urlsplit

import anyio
import httpx2
from a13n_harness.capabilities.browser.discovery import (
    CdpEndpoint as CdpEndpoint,
)
from a13n_harness.capabilities.browser.discovery import (
    discovery_url,
    fetch_cdp_discovery,
    parse_cdp_url,
)
from a13n_harness.http import outbound_tls_verify
from a13n_harness.providers.endpoint_policy import EndpointPolicy, EndpointPolicyError
from a13n_harness.providers.http_transport import EnvironmentProxyClient

from a13n_service.infra.errors import ServiceError

_LIMITS = httpx2.Limits(max_connections=4, max_keepalive_connections=2)


async def validate_ws_endpoint(policy: EndpointPolicy, endpoint: str, *, allow_query: bool = False) -> None:
    """Apply outbound policy to a WebSocket URL; `allow_query` skips its sensitive-query check."""
    try:
        if "#" in endpoint or any(
            character.isspace() or ord(character) < 32 or character == "\x7f" for character in endpoint
        ):
            raise ValueError
        parsed = urlsplit(endpoint)
        if parsed.scheme not in {"ws", "wss"} or not parsed.hostname or parsed.username is not None:
            raise ValueError
    except ValueError:
        raise EndpointPolicyError("WebSocket destination is not a valid URL") from None
    destination = parsed._replace(
        scheme="https" if parsed.scheme == "wss" else "http", query="" if allow_query else parsed.query
    ).geturl()
    await replace(policy, require_https=True).validate(destination)


async def validate_cdp_endpoint(policy: EndpointPolicy, endpoint: str) -> str:
    """Authorize a direct CDP URL or normalize an HTTP(S) discovery URL, with encrypted queries."""
    try:
        parsed = parse_cdp_url(endpoint)
        if parsed.scheme in {"ws", "wss"}:
            await validate_ws_endpoint(policy, endpoint, allow_query=True)
            return endpoint
        discovery = discovery_url(parsed)
        await replace(policy, require_https=True).validate(discovery._replace(query="").geturl())
        return discovery.geturl()
    except ValueError:
        raise EndpointPolicyError("CDP destination is not permitted") from None


async def discover_cdp_endpoint(
    policy: EndpointPolicy, registered: str, headers: Mapping[str, str], *, timeout: float
) -> CdpEndpoint:
    endpoint = await validate_cdp_endpoint(policy, registered)
    origin = urlsplit(endpoint)
    if origin.scheme in {"ws", "wss"}:
        return CdpEndpoint(endpoint)
    try:
        with anyio.fail_after(timeout):
            async with _http_client(timeout=timeout) as client:
                discovered = await fetch_cdp_discovery(
                    client, origin, headers, authorize=partial(validate_cdp_endpoint, policy)
                )
        await validate_cdp_endpoint(policy, discovered.url)
        return discovered
    except Exception:
        raise EndpointPolicyError("CDP discovery did not return a usable browser endpoint") from None


class BoundedBody(httpx2.AsyncByteStream):
    """A response body read only uncompressed and never beyond `max_bytes`; a caller may leave it unread."""

    def __init__(self, stream: httpx2.AsyncByteStream, max_bytes: int, *, encoding: str):
        self.stream, self.max_bytes, self.encoding = stream, max_bytes, encoding

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self.encoding != "identity":
            # A transport failure, which each caller classifies as it does its other ones.
            raise httpx2.DecodingError(f"Response used unsupported compression {self.encoding}")
        size = 0
        async for chunk in self.stream:
            size += len(chunk)
            if size > self.max_bytes:
                raise ServiceError(
                    "payload_too_large", "Provider response exceeds its byte limit", {"limit": self.max_bytes}
                )
            yield chunk

    async def aclose(self) -> None:
        await self.stream.aclose()


def bound_response(response: httpx2.Response, max_bytes: int) -> None:
    """Apply the shared uncompressed response bound before the body is read."""
    assert isinstance(response.stream, httpx2.AsyncByteStream), "an async client streams asynchronously"
    response.stream = BoundedBody(
        response.stream, max_bytes, encoding=response.headers.get("content-encoding", "identity")
    )


@asynccontextmanager
async def open_http(
    policy: EndpointPolicy,
    *,
    timeout: float,
    max_bytes: int,
    before_request: Callable[[httpx2.Request], Awaitable[None]] | None = None,
    after_response: Callable[[httpx2.Response], Awaitable[None]] | None = None,
) -> AsyncGenerator[httpx2.AsyncClient]:
    async def check_request(request: httpx2.Request) -> None:
        await policy.validate(str(request.url))
        if before_request is not None:
            await before_request(request)

    async def check_response(response: httpx2.Response) -> None:
        if after_response is not None:
            await after_response(response)
        bound_response(response, max_bytes)

    async with _http_client(
        timeout=timeout, event_hooks={"request": [check_request], "response": [check_response]}
    ) as client:
        yield client


@asynccontextmanager
async def _http_client(
    *,
    timeout: float,
    event_hooks: Mapping[str, list[Callable]] | None = None,
) -> AsyncIterator[EnvironmentProxyClient]:
    # Native MCP owns entry/exit; model clients start lazily on first send.
    # The outer owner also closes clients that never reached native setup.
    verify = httpx2.create_ssl_context(verify=outbound_tls_verify(), trust_env=False)
    direct_transport = httpx2.AsyncHTTPTransport(verify=verify, trust_env=False, limits=_LIMITS)
    client = EnvironmentProxyClient(
        direct_transport,
        verify=verify,
        limits=_LIMITS,
        timeout=timeout,
        follow_redirects=False,
        headers={"accept-encoding": "identity"},
        event_hooks=event_hooks,
    )
    try:
        yield client
    finally:
        if not client.is_closed:
            with anyio.fail_after(5, shield=True):
                await client.aclose()

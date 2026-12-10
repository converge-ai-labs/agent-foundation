"""Host-owned async HTTP clients with endpoint and response bounds.

The endpoint policy checks declared URL hosts, including redirected requests, without DNS prechecks or
address pinning. Native transports and operator-configured proxies own resolution and routing.
The URL and TLS identity are never rewritten.
"""

import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from hashlib import sha256
from urllib.parse import SplitResult, unquote, urlsplit

import anyio
import httpx2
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


def _cdp_url(endpoint: str) -> SplitResult:
    if (
        len(endpoint) > 16384
        or "#" in endpoint
        or "\\" in endpoint
        or any(character.isspace() or ord(character) < 32 or character == "\x7f" for character in endpoint)
    ):
        raise ValueError
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"http", "https", "ws", "wss"} or not parsed.hostname or parsed.username is not None:
        raise ValueError
    if "/devtools/page/" in unquote(parsed.path) + "/":
        raise ValueError
    return parsed


async def validate_cdp_endpoint(policy: EndpointPolicy, endpoint: str) -> str:
    """Authorize a direct CDP URL or normalize an HTTP(S) discovery URL, with encrypted queries."""
    try:
        parsed = _cdp_url(endpoint)
        if parsed.scheme in {"ws", "wss"}:
            await validate_ws_endpoint(policy, endpoint, allow_query=True)
            return endpoint
        path = parsed.path.rstrip("/")
        if not path.endswith("/json/version"):
            path += "/json/version"
        discovery = parsed._replace(path=path)
        await replace(policy, require_https=True).validate(discovery._replace(query="").geturl())
        return discovery.geturl()
    except ValueError:
        raise EndpointPolicyError("CDP destination is not permitted") from None


@dataclass(frozen=True, slots=True)
class CdpEndpoint:
    url: str = field(repr=False)
    runtime_id: str | None = None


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
                discovery_headers = {key: value for key, value in headers.items() if key.lower() != "accept-encoding"}
                discovery_headers["accept-encoding"] = "identity"
                request = client.build_request("GET", endpoint, headers=discovery_headers)
                # Verify the transport's parsed destination too. Neither the query nor auth headers are logged.
                await validate_cdp_endpoint(policy, str(request.url))
                response = await client.send_private(request)
                try:
                    if not 200 <= response.status_code < 300:
                        raise ValueError
                    bound_response(response, 64 * 1024)
                    await response.aread()
                    advertised = response.json()["webSocketDebuggerUrl"]
                finally:
                    await response.aclose()
        if not isinstance(advertised, str):
            raise ValueError
        address = _cdp_url(advertised)
        path = unquote(address.path)
        match = re.fullmatch(r"(?:/[^/]+)*/devtools/browser(?:/([A-Za-z0-9_-]+))?", path)
        if address.scheme not in {"ws", "wss"} or match is None or any(part in {".", ".."} for part in path.split("/")):
            raise ValueError
        prefix = origin.path.removesuffix("/json/version")
        ws_path = address.path
        if prefix and not ws_path.startswith(f"{prefix}/devtools/browser"):
            ws_path = prefix + ws_path
        endpoint = origin._replace(
            scheme="wss" if origin.scheme == "https" else "ws", path=ws_path, query=address.query
        ).geturl()
        await validate_cdp_endpoint(policy, endpoint)
        guid = match[1]
        return CdpEndpoint(endpoint, f"cdp:{sha256(guid.encode()).hexdigest()}" if guid else None)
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

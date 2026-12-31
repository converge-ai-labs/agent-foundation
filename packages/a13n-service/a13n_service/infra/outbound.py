"""Host-owned async HTTP clients with endpoint and response bounds.

The endpoint policy checks declared URL hosts, including redirected requests. Direct connections
validate their destination addresses at connect time; operator-configured proxies own proxied routing.
The URL and TLS identity are never rewritten.
"""

import asyncio
import os
import ssl
import sys
from collections import OrderedDict
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from functools import partial
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any
from urllib.parse import urlsplit

import anyio
import httpcore2
import httpx2
from a13n_harness._timeouts import context_free_timeout
from a13n_harness.capabilities.browser.discovery import (
    CdpEndpoint as CdpEndpoint,
)
from a13n_harness.capabilities.browser.discovery import (
    discovery_url,
    fetch_cdp_discovery,
    parse_cdp_url,
)
from a13n_harness.configuration import PrivateNetworkAccess
from a13n_harness.http import outbound_tls_verify
from a13n_harness.models.transport import ContextFreeHTTPTransport, cafile_ssl_context
from a13n_harness.providers.endpoint_policy import EndpointPolicy, EndpointPolicyError
from a13n_harness.providers.http_transport import EnvironmentProxyClient, GuardedHTTPTransport
from pydantic_ai._run_context import set_current_run_context

from a13n_service.infra.errors import ServiceError

_LIMITS = httpx2.Limits(max_connections=4, max_keepalive_connections=2)
# Cover the ordinary 30 s OTLP cadence instead of discarding that connection between samples.
_FIXED_LIMITS = httpx2.Limits(max_connections=4, max_keepalive_connections=2, keepalive_expiry=60)
_METADATA_IPS = frozenset({"169.254.169.254", "169.254.170.2", "169.254.170.23", "fd00:ec2::23"})


class _PinnedMetadataBackend(httpcore2.AutoBackend):
    def __init__(self, metadata_ip: str) -> None:
        if metadata_ip not in _METADATA_IPS:
            raise ValueError("Expected a known metadata address")
        self._metadata_ip = metadata_ip

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        if host != self._metadata_ip or port != 80:
            raise EndpointPolicyError("Connection left the pinned identity endpoint")
        # Only the exact numeric address reaches the backend; no DNS lookup is needed.
        return await super().connect_tcp(host, port, timeout, local_address, socket_options)


class _PinnedMetadataTransport(httpx2.AsyncHTTPTransport):
    """Direct metadata transport used only for the Service's cloud identity probes."""

    def __init__(self, metadata_ip: str, *, verify: ssl.SSLContext, limits: httpx2.Limits) -> None:
        self._pool = httpcore2.AsyncConnectionPool(
            ssl_context=verify,
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            network_backend=_PinnedMetadataBackend(metadata_ip),
        )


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
        async with context_free_timeout(timeout):
            async with _http_client(policy, timeout=timeout) as client:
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


def _request_hooks(
    policy: EndpointPolicy,
    max_bytes: int,
    *,
    before_request: Callable[[httpx2.Request], Awaitable[None]] | None = None,
    after_response: Callable[[httpx2.Response], Awaitable[None]] | None = None,
    origin: httpx2.URL | None = None,
) -> dict[str, list[Callable]]:
    async def check_request(request: httpx2.Request) -> None:
        await policy.validate(str(request.url))
        if origin is not None and (request.url.scheme, request.url.host, request.url.port) != (
            origin.scheme,
            origin.host,
            origin.port,
        ):
            raise EndpointPolicyError("Request left its configured origin")
        if before_request is not None:
            await before_request(request)

    async def check_response(response: httpx2.Response) -> None:
        if after_response is not None:
            await after_response(response)
        bound_response(response, max_bytes)

    return {"request": [check_request], "response": [check_response]}


@asynccontextmanager
async def open_http(
    policy: EndpointPolicy,
    *,
    timeout: float,
    max_bytes: int,
    origin: str | None = None,
    direct_only: bool = False,
    before_request: Callable[[httpx2.Request], Awaitable[None]] | None = None,
    after_response: Callable[[httpx2.Response], Awaitable[None]] | None = None,
    metadata_ip: str | None = None,
) -> AsyncGenerator[EnvironmentProxyClient]:
    pinned_origin = httpx2.URL(origin) if origin is not None else None
    if metadata_ip is not None and (
        not direct_only
        or pinned_origin is None
        or pinned_origin.scheme != "http"
        or pinned_origin.host != metadata_ip
        or pinned_origin.port not in (None, 80)
    ):
        raise ValueError("An identity endpoint requires its pinned HTTP origin and direct transport")
    async with _http_client(
        policy,
        timeout=timeout,
        direct_only=direct_only,
        metadata_ip=metadata_ip,
        event_hooks=_request_hooks(
            policy,
            max_bytes,
            before_request=before_request,
            after_response=after_response,
            origin=pinned_origin,
        ),
    ) as client:
        yield client


async def fetch_private(
    client: EnvironmentProxyClient, request: httpx2.Request, *, read_statuses: frozenset[int] = frozenset()
) -> httpx2.Response:
    """Apply the client's guards without logging a sensitive URL or opening a redirect target."""
    for hook in client.event_hooks["request"]:
        await hook(request)
    response = await client.send_private(request)
    response.request = request
    try:
        for hook in client.event_hooks["response"]:
            await hook(response)
        if response.is_success:
            await response.aread()
        elif response.status_code in read_statuses:
            try:
                await response.aread()
            except httpx2.DecodingError:
                pass  # Preserve the status when an optional error body cannot be decoded.
            except ServiceError as error:
                if error.code != "payload_too_large":
                    raise
        return response
    finally:
        await response.aclose()


@dataclass(slots=True)
class _FixedClient:
    client: EnvironmentProxyClient
    policy: EndpointPolicy
    users: int = 0


class FixedHTTP:
    """Bounded, origin-pinned keep-alive for previously authorized, stored Metrics Data Sources.

    Each workspace/source/endpoint owns its own small pool. A request without a source, a policy
    change, or a burst with all slots occupied can use a short-lived client instead. Headers stay
    per request and cookies never carry from one request to the next.
    """

    def __init__(self, *, timeout: float, max_bytes: int, capacity: int = 8):
        self.timeout, self.max_bytes, self.capacity = timeout, max_bytes, capacity
        self.clients: OrderedDict[tuple[str, str, str], _FixedClient] = OrderedDict()
        self.lock = asyncio.Lock()
        self.closed = False

    @asynccontextmanager
    async def client(
        self, policy: EndpointPolicy, endpoint: str, source: tuple[str, str] | None
    ) -> AsyncGenerator[httpx2.AsyncClient]:
        entry = None
        if source is not None:
            key = (*source, endpoint)
            async with self.lock:
                if self.closed:
                    raise RuntimeError("Fixed HTTP destination owner is closed")
                entry = self.clients.get(key)
                if entry is not None and entry.policy != policy:
                    if entry.users == 0:
                        await _close_client(self.clients.pop(key).client)
                    entry = None
                if entry is None and key not in self.clients:
                    if len(self.clients) >= self.capacity:
                        idle = next((key for key, item in self.clients.items() if item.users == 0), None)
                        if idle is not None:
                            await _close_client(self.clients.pop(idle).client)
                    if len(self.clients) < self.capacity:
                        client = _new_http_client(
                            private_network_access=policy.effective_private_network_access,
                            timeout=self.timeout,
                            event_hooks=_request_hooks(policy, self.max_bytes, origin=httpx2.URL(endpoint)),
                            cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=())),
                            limits=_FIXED_LIMITS,
                        )
                        entry = self.clients[key] = _FixedClient(client, policy)
                if entry is not None:
                    self.clients.move_to_end(key)
                    entry.users += 1
        if entry is None:
            async with open_http(policy, timeout=self.timeout, max_bytes=self.max_bytes) as temporary:
                yield temporary
        else:
            try:
                yield entry.client
            finally:
                entry.users -= 1

    async def close(self) -> None:
        with anyio.CancelScope(shield=True):
            async with self.lock:
                self.closed = True
                clients = list(self.clients.values())
                self.clients.clear()
            await asyncio.gather(*(_close_client(entry.client) for entry in clients))


@asynccontextmanager
async def _http_client(
    policy: EndpointPolicy,
    *,
    timeout: float,
    direct_only: bool = False,
    event_hooks: Mapping[str, list[Callable]] | None = None,
    metadata_ip: str | None = None,
) -> AsyncIterator[EnvironmentProxyClient]:
    client = _new_http_client(
        private_network_access=policy.effective_private_network_access,
        timeout=timeout,
        event_hooks=event_hooks,
        direct_only=direct_only,
        metadata_ip=metadata_ip,
    )
    try:
        yield client
    finally:
        await _close_client(client)


async def _close_client(client: EnvironmentProxyClient) -> None:
    if not client.is_closed:
        with set_current_run_context(None), anyio.fail_after(5, shield=True):
            await client.aclose()


class _OutboundClient(EnvironmentProxyClient):
    def _init_proxy_transport(self, *args: Any, **kwargs: Any) -> httpx2.AsyncBaseTransport:
        return ContextFreeHTTPTransport(super()._init_proxy_transport(*args, **kwargs))


def outbound_ssl_context(*, verify: bool | None = None) -> ssl.SSLContext:
    """Use the operator TLS setting unless the caller requires verification."""
    if verify is None:
        verify = outbound_tls_verify()
    if verify and sys.platform not in {"darwin", "win32"}:
        # Service trusts the compiled-in OS roots, not SSL_CERT_* overrides.
        # Retain the hash directory for lazily loaded local CA additions.
        paths = ssl.get_default_verify_paths()
        if paths.openssl_cafile and os.path.isfile(paths.openssl_cafile):
            capath = paths.openssl_capath if paths.openssl_capath and os.path.isdir(paths.openssl_capath) else None
            return cafile_ssl_context(paths.openssl_cafile, capath=capath)
    return httpx2.create_ssl_context(verify=verify, trust_env=False)


def _new_http_client(
    *,
    private_network_access: PrivateNetworkAccess,
    timeout: float,
    direct_only: bool = False,
    event_hooks: Mapping[str, list[Callable]] | None = None,
    cookies: CookieJar | None = None,
    limits: httpx2.Limits = _LIMITS,
    metadata_ip: str | None = None,
) -> EnvironmentProxyClient:
    # Native MCP owns entry/exit; model clients start lazily on first send.
    # The outer owner also closes clients that never reached native setup.
    verify = outbound_ssl_context()
    if metadata_ip is None:
        direct_transport = GuardedHTTPTransport(private_network_access, verify=verify, trust_env=False, limits=limits)
    else:
        direct_transport = _PinnedMetadataTransport(metadata_ip, verify=verify, limits=limits)
    return _OutboundClient(
        ContextFreeHTTPTransport(direct_transport),
        verify=verify,
        limits=limits,
        timeout=timeout,
        follow_redirects=False,
        trust_env=metadata_ip is None and not direct_only,
        headers={"accept-encoding": "identity"},
        event_hooks=event_hooks,
        cookies=cookies,
    )

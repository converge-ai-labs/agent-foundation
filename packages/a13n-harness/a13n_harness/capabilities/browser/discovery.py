"""Bounded discovery for operator-configured browser-level CDP endpoints."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from hashlib import sha256
from urllib.parse import SplitResult, unquote, urlsplit

import httpx2

from a13n_harness.http import outbound_tls_verify
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.http_transport import EnvironmentProxyClient, GuardedHTTPTransport

from . import BrowserError

_DEFAULT_ENDPOINT_POLICY = EndpointPolicy()
_TRANSPORT_HEADERS = frozenset(
    {
        "host",
        "connection",
        "upgrade",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "content-length",
        "expect",
    }
)
_HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", re.ASCII)


def validate_cdp_header(name: str) -> str:
    key = name.lower()
    if not _HEADER.fullmatch(name) or key in _TRANSPORT_HEADERS or key.startswith("sec-websocket-"):
        raise ValueError("CDP headers must use valid names and cannot override the transport")
    return key


def parse_cdp_url(endpoint: str) -> SplitResult:
    if (
        len(endpoint) > 16384
        or "#" in endpoint
        or "\\" in endpoint
        or any(c.isspace() or ord(c) < 32 or c == "\x7f" for c in endpoint)
    ):
        raise ValueError("Invalid browser endpoint")
    parsed = urlsplit(endpoint)
    path = unquote(parsed.path)
    if (
        parsed.scheme not in {"http", "https", "ws", "wss"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.port == 0
        or "/devtools/page/" in path + "/"
        or any(part in {".", ".."} for part in path.split("/"))
        or "\\" in path
    ):
        raise ValueError("Invalid browser endpoint")
    return parsed


def discovery_url(parsed: SplitResult) -> SplitResult:
    path = parsed.path.rstrip("/")
    return parsed._replace(path=path if path.endswith("/json/version") else path + "/json/version")


@dataclass(frozen=True, slots=True)
class CdpEndpoint:
    url: str = field(repr=False)
    runtime_id: str | None = None


def pin_discovered_endpoint(origin: SplitResult, advertised: str) -> CdpEndpoint:
    address = parse_cdp_url(advertised)
    path = unquote(address.path)
    match = re.fullmatch(r"(?:/[^/]+)*/devtools/browser(?:/([A-Za-z0-9_-]+))?", path)
    if address.scheme not in {"ws", "wss"} or match is None:
        raise ValueError("Not a browser-level debugger URL")
    prefix = origin.path.removesuffix("/json/version")
    ws_path = address.path
    if prefix and not (ws_path == f"{prefix}/devtools/browser" or ws_path.startswith(f"{prefix}/devtools/browser/")):
        ws_path = prefix + ws_path
    endpoint = origin._replace(scheme="wss" if origin.scheme == "https" else "ws", path=ws_path, query=address.query)
    guid = match[1]
    return CdpEndpoint(endpoint.geturl(), f"cdp:{sha256(guid.encode()).hexdigest()}" if guid else None)


async def read_cdp_discovery(response: httpx2.Response) -> str:
    if (
        not 200 <= response.status_code < 300
        or response.headers.get("content-encoding", "identity").lower() != "identity"
    ):
        raise ValueError("Unusable CDP discovery response")
    if response.is_stream_consumed:
        if len(response.content) > 64 * 1024:
            raise ValueError("CDP discovery is too large")
        data: bytes | bytearray = response.content
    else:
        data = bytearray()
        async for chunk in response.aiter_raw():
            if len(data) + len(chunk) > 64 * 1024:
                raise ValueError("CDP discovery is too large")
            data.extend(chunk)
    document = json.loads(data)
    if not isinstance(document, dict) or not isinstance(advertised := document.get("webSocketDebuggerUrl"), str):
        raise ValueError("No browser debugger URL")
    return advertised


async def fetch_cdp_discovery(
    client: EnvironmentProxyClient,
    origin: SplitResult,
    headers: Mapping[str, str],
    *,
    authorize: Callable[[str], Awaitable[object]] | None = None,
) -> CdpEndpoint:
    forwarded = {key: value for key, value in headers.items() if validate_cdp_header(key) != "accept-encoding"}
    forwarded["Accept-Encoding"] = "identity"
    request = client.build_request("GET", origin.geturl(), headers=forwarded)
    if authorize is not None:
        await authorize(str(request.url))
    response = await client.send_private(request)
    try:
        return pin_discovered_endpoint(origin, await read_cdp_discovery(response))
    finally:
        await response.aclose()


async def authorize_cdp_url(policy: EndpointPolicy, url: str) -> None:
    parsed = parse_cdp_url(url)
    scheme = {"ws": "http", "wss": "https"}.get(parsed.scheme, parsed.scheme)
    # CDP descriptors may carry a credential query, which is sent only to their authorized origin.
    await policy.validate(parsed._replace(scheme=scheme, query="").geturl())


async def discover_cdp(
    endpoint: str,
    headers: Mapping[str, str] | None = None,
    *,
    timeout: float = 5,
    endpoint_policy: EndpointPolicy | None = _DEFAULT_ENDPOINT_POLICY,
) -> CdpEndpoint:
    try:
        parsed = parse_cdp_url(endpoint)
    except ValueError:
        raise BrowserError("Use an HTTP(S) CDP base URL or a WS(S) debugger URL.") from None
    try:
        for name in headers or {}:
            validate_cdp_header(name)
        if parsed.scheme in {"ws", "wss"}:
            if endpoint_policy is not None:
                await authorize_cdp_url(endpoint_policy, endpoint)
            return CdpEndpoint(endpoint)
        verify = outbound_tls_verify()
        transport = (
            httpx2.AsyncHTTPTransport(verify=verify, trust_env=False)
            if endpoint_policy is None
            else GuardedHTTPTransport(endpoint_policy.effective_private_network_access, verify=verify, trust_env=False)
        )
        async with (
            asyncio.timeout(timeout),
            EnvironmentProxyClient(transport, timeout=timeout, verify=verify) as client,
        ):
            discovered = await fetch_cdp_discovery(
                client,
                discovery_url(parsed),
                headers or {},
                authorize=partial(authorize_cdp_url, endpoint_policy) if endpoint_policy is not None else None,
            )
            if endpoint_policy is not None:
                await authorize_cdp_url(endpoint_policy, discovered.url)
            return discovered
    except (ValueError, TypeError, OSError, TimeoutError, httpx2.HTTPError):
        raise BrowserError("Cannot discover the browser CDP endpoint.") from None

"""Compose a host's direct transport with native environment proxy routing."""

import ssl
from typing import Any

import httpcore2
import httpx2

from a13n_harness.configuration import PrivateNetworkAccess

from .ssrf import SSRFGuardNetworkBackend

_DEFAULT_LIMITS = httpx2.Limits(max_connections=100, max_keepalive_connections=20)


class GuardedHTTPTransport(httpx2.AsyncHTTPTransport):
    """Direct HTTP transport with connect-time address enforcement."""

    def __init__(
        self,
        private_network_access: PrivateNetworkAccess,
        *,
        verify: ssl.SSLContext | str | bool = True,
        trust_env: bool = True,
        limits: httpx2.Limits = _DEFAULT_LIMITS,
        http1: bool = True,
        http2: bool = False,
        metadata_ip: str | None = None,
    ) -> None:
        self._pool = httpcore2.AsyncConnectionPool(
            ssl_context=httpx2.create_ssl_context(verify=verify, trust_env=trust_env),
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            http1=http1,
            http2=http2,
            network_backend=SSRFGuardNetworkBackend(private_network_access, metadata_ip=metadata_ip),
        )


class EnvironmentProxyClient(httpx2.AsyncClient):
    """Use the host transport for direct/NO_PROXY routes, native transports for proxies.

    Operator-configured proxies own final DNS and destination network policy.
    httpx2 owns environment parsing, bypass matching, proxy TLS and lifecycle.
    """

    def __init__(self, direct_transport: httpx2.AsyncBaseTransport, **kwargs: Any) -> None:
        self._direct_transport = direct_transport
        # Passing transport= disables httpx2 environment proxy discovery.
        # Supply only its direct transport through the construction hook instead.
        super().__init__(**kwargs)

    def _init_transport(self, *args: Any, **kwargs: Any) -> httpx2.AsyncBaseTransport:
        return self._direct_transport

    async def send_private(self, request: httpx2.Request) -> httpx2.Response:
        """Send one built request through the selected transport without URL logging or redirects."""
        return await self._transport_for_url(request.url).handle_async_request(request)

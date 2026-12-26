"""Classify direct destinations before opening a connection to a numeric address."""

from __future__ import annotations

import socket
from collections.abc import Iterable
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network

import anyio
import httpcore2

from a13n_harness.configuration import PrivateNetworkAccess

from .endpoint_policy import EndpointPolicyError


class PrivateNetworkError(EndpointPolicyError):
    """A direct connection's resolved addresses exceed the endpoint policy."""


type Address = IPv4Address | IPv6Address

_METADATA = frozenset(
    ip_address(value)
    for value in (
        "169.254.169.254",
        "169.254.170.2",
        "169.254.170.23",
        "168.63.129.16",
        "100.100.100.200",
        "192.0.0.192",
        "169.254.42.42",
        "169.254.0.23",
        "fd00:ec2::254",
        "fd00:ec2::23",
        "fd20:ce::254",
        "fd00:42::42",
    )
)
_NAT64 = ip_network("64:ff9b::/96")
_LOCAL_NAT64 = ip_network("64:ff9b:1::/48")


def _embedded_ipv4(address: IPv6Address) -> tuple[IPv4Address, ...]:
    packed = address.packed
    if (mapped := address.ipv4_mapped) is not None:
        return (mapped,)
    if (six_to_four := address.sixtofour) is not None:
        return (six_to_four,)
    if (teredo := address.teredo) is not None:
        return teredo
    if address in _LOCAL_NAT64:
        # RFC 6052 places a reserved octet at offset 8 for prefixes shorter than /96.
        return tuple(
            IPv4Address(value)
            for value in (packed[6:8] + packed[9:11], packed[7:8] + packed[9:12], packed[9:13], packed[12:])
        )
    if address in _NAT64 or not any(packed[:12]) or packed[8:12] in (b"\0\0\x5e\xfe", b"\x02\0\x5e\xfe"):
        return (IPv4Address(packed[12:]),)
    return ()


def _validate(address: Address, access: PrivateNetworkAccess) -> None:
    addresses = (address, *_embedded_ipv4(address)) if isinstance(address, IPv6Address) else (address,)
    if any(value in _METADATA for value in addresses):
        raise PrivateNetworkError("Direct connections to cloud metadata are not permitted")
    if access == "deny" and any(not value.is_global or value.is_multicast for value in addresses):
        raise PrivateNetworkError("Direct connections to non-public addresses are not permitted")


async def resolve_and_validate_ips(
    host: str, *, private_network_access: PrivateNetworkAccess, timeout: float | None
) -> tuple[str, ...]:
    """Check every address in one DNS answer and return the authorized numeric destinations."""
    try:
        literal = ip_address(host.partition("%")[0])
    except ValueError:
        with anyio.fail_after(timeout):
            results = await anyio.getaddrinfo(host, None, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM)
        ips = tuple(dict.fromkeys(str(result[4][0]) for result in results))
        if not ips:
            raise OSError("No addresses for destination") from None
    else:
        _validate(literal, private_network_access)
        return (host,) if "%" in host else (str(literal),)
    for ip in ips:
        _validate(ip_address(ip.partition("%")[0]), private_network_access)
    return ips


class SSRFGuardNetworkBackend(httpcore2.AutoBackend):
    def __init__(self, private_network_access: PrivateNetworkAccess, *, metadata_ip: str | None = None) -> None:
        self.private_network_access = private_network_access
        if metadata_ip is not None and ip_address(metadata_ip) not in _METADATA:
            raise ValueError("Expected a known metadata address")
        self.metadata_ip = metadata_ip

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        if self.metadata_ip is not None:
            # An internal identity client owns exactly this numeric address and port. It never resolves DNS.
            if host != self.metadata_ip or port != 80:
                raise PrivateNetworkError("Connection left the pinned identity endpoint")
            return await super().connect_tcp(host, port, timeout, local_address, socket_options)
        deadline = None if timeout is None else anyio.current_time() + timeout
        try:
            ips = await resolve_and_validate_ips(
                host, private_network_access=self.private_network_access, timeout=timeout
            )
        except TimeoutError as error:
            raise httpcore2.ConnectTimeout from error
        except OSError as error:
            raise httpcore2.ConnectError from error
        for index, ip in enumerate(ips):
            remaining = None if deadline is None else deadline - anyio.current_time()
            if remaining is not None and remaining <= 0:
                raise httpcore2.ConnectTimeout
            try:
                candidates_left = len(ips) - index
                attempt_timeout = None if remaining is None else remaining / candidates_left
                return await super().connect_tcp(ip, port, attempt_timeout, local_address, socket_options)
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout):
                if index == len(ips) - 1:
                    raise
        raise AssertionError("Address resolution returned no destinations")

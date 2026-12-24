"""Behavior of the direct network policy before a connection is attempted."""

import socket

import anyio
import pytest
from a13n_harness.models.transport import create_model_http_client
from a13n_harness.providers.ssrf import PrivateNetworkError, resolve_and_validate_ips

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "192.168.2.3",
        "169.254.0.1",
        "239.1.2.3",
        "ff02::1",
        "fe80::1%eth0",
        "::ffff:127.0.0.1",
        "::192.168.0.2",
        "64:ff9b::a00:1",
        "64:ff9b:1:a00:0:100::",
        "2002:c0a8:102::",
        "2001:1:2:3:0:5efe:c0a8:102",
        "2001:0:808:808:0:0:80ff:fffe",
    ],
)
async def test_non_public_addresses_are_denied(address):
    with pytest.raises(PrivateNetworkError, match="non-public"):
        await resolve_and_validate_ips(address, private_network_access="deny", timeout=1)


@pytest.mark.parametrize("access", ["deny", "allow_local"])
@pytest.mark.parametrize(
    "address",
    ["169.254.169.254", "168.63.129.16", "fd00:ec2::254", "::ffff:169.254.170.23", "64:ff9b:1::169.254.169.254"],
)
async def test_metadata_is_denied_even_with_local_access(address, access):
    with pytest.raises(PrivateNetworkError, match="cloud metadata"):
        await resolve_and_validate_ips(address, private_network_access=access, timeout=1)


@pytest.mark.parametrize("address", ["127.0.0.1", "192.168.2.3", "fe80::1%fixture"])
async def test_local_access_allows_non_metadata_addresses(address):
    assert await resolve_and_validate_ips(address, private_network_access="allow_local", timeout=1) == (address,)


async def test_mixed_dns_answer_is_denied_without_model_retry(monkeypatch):
    calls = []

    async def resolve(host, *args, **kwargs):
        calls.append(host)
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("8.8.8.8", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 0)),
        ]

    monkeypatch.setattr(anyio, "getaddrinfo", resolve)
    monkeypatch.setenv("NO_PROXY", "public.test")
    async with create_model_http_client() as client:
        with pytest.raises(PrivateNetworkError, match="non-public"):
            await client.get("https://public.test/")
    assert calls == ["public.test"]

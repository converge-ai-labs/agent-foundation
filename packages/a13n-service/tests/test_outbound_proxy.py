"""Service endpoint and body policy applies on environment-selected proxy routes."""

import asyncio
import os
import ssl
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import httpcore2
import httpx2
import pytest
from a13n_harness import RunConfiguration
from a13n_harness.models.transport import ContextFreeHTTPTransport
from a13n_harness.providers.endpoint_policy import EndpointPolicy, EndpointPolicyError
from a13n_service.infra import outbound
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.outbound import open_http

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def isolated_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in tuple(os.environ):
        if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "request_method"}:
            monkeypatch.delenv(key)


async def test_ordinary_client_accepts_published_guarded_transport_signature(monkeypatch):
    def guarded_transport(private_network_access, *, verify, trust_env, limits):
        assert private_network_access == "deny"
        assert isinstance(verify, ssl.SSLContext)
        assert trust_env is False
        assert isinstance(limits, httpx2.Limits)
        return httpx2.MockTransport(lambda request: httpx2.Response(204))

    monkeypatch.setattr(outbound, "GuardedHTTPTransport", guarded_transport)
    async with outbound._new_http_client(private_network_access="deny", timeout=2) as client:
        assert (await client.get("https://example.test")).status_code == 204


@pytest.mark.parametrize("ip", ["127.0.0.1", "169.254.169.253", "metadata.example.test"])
def test_pinned_metadata_transport_rejects_other_addresses(ip):
    with pytest.raises(ValueError, match="known metadata address"):
        outbound._PinnedMetadataTransport(ip, verify=ssl.create_default_context(), limits=httpx2.Limits())


@pytest.mark.parametrize("url", ["http://169.254.169.254:81", "http://169.254.170.2", "http://metadata.example.test"])
async def test_pinned_metadata_transport_rejects_other_hosts_and_ports(monkeypatch, url):
    connect = AsyncMock()
    monkeypatch.setattr(httpcore2.AutoBackend, "connect_tcp", connect)
    async with httpx2.AsyncClient(
        transport=outbound._PinnedMetadataTransport(
            "169.254.169.254", verify=ssl.create_default_context(), limits=httpx2.Limits()
        )
    ) as client:
        with pytest.raises(EndpointPolicyError, match="pinned identity endpoint"):
            await client.get(url)
    connect.assert_not_awaited()


@pytest.mark.parametrize(
    "origin,direct_only",
    [(None, True), ("http://169.254.170.2", True), ("http://169.254.169.254", False)],
)
async def test_metadata_client_requires_its_origin_and_direct_transport(origin, direct_only):
    with pytest.raises(ValueError, match="pinned HTTP origin and direct transport"):
        async with open_http(
            EndpointPolicy(),
            timeout=2,
            max_bytes=4,
            origin=origin,
            direct_only=direct_only,
            metadata_ip="169.254.169.254",
        ):
            pytest.fail("An unpinned metadata client must not open")


@pytest.mark.parametrize("ip", ["169.254.169.254", "169.254.170.2", "169.254.170.23", "fd00:ec2::23"])
async def test_metadata_client_routes_the_pinned_numeric_origin_directly(monkeypatch, ip):
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example.test")
    connect = AsyncMock(side_effect=httpcore2.ConnectError("stop before dialing"))
    monkeypatch.setattr(httpcore2.AutoBackend, "connect_tcp", connect)
    origin = f"http://[{ip}]" if ":" in ip else f"http://{ip}"
    policy = EndpointPolicy.from_http_origins(require_https=True, http_origins=(origin,))
    async with open_http(policy, timeout=2, max_bytes=4, origin=origin, direct_only=True, metadata_ip=ip) as client:
        with pytest.raises(httpx2.ConnectError, match="stop before dialing"):
            await client.get(origin)
    connect.assert_awaited_once_with(ip, 80, 2, None, None)


@asynccontextmanager
async def proxy_server(*, status: int = 200, encoding: str = "identity") -> AsyncGenerator[tuple[str, list[bytes]]]:
    requests: list[bytes] = []
    tasks: set[asyncio.Task[None]] = set()

    async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(3):
                requests.append(await reader.readuntil(b"\r\n\r\n"))
                writer.write(
                    f"HTTP/1.1 {status} Test\r\nContent-Length: 4\r\nContent-Encoding: {encoding}\r\n"
                    "Location: http://127.0.0.1/private\r\nConnection: close\r\n\r\nbody".encode()
                )
                await writer.drain()
        finally:
            writer.close()

    def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        tasks.add(asyncio.create_task(respond(reader, writer)))

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    async with server:
        try:
            yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", requests
        finally:
            if tasks:
                await asyncio.gather(*tasks)


@pytest.mark.parametrize("status", [200, 302])
async def test_service_proxy_keeps_host_hooks_and_redirect_policy(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    calls = []

    async def before(request: httpx2.Request) -> None:
        calls.append(str(request.url))
        request.headers["authorization"] = "Bearer origin-token"

    async with proxy_server(status=status) as (proxy, requests):
        monkeypatch.setenv("HTTP_PROXY", proxy)
        async with open_http(EndpointPolicy(), timeout=2, max_bytes=4, before_request=before) as client:
            response = await client.get("http://target.test/read")
            assert response.status_code == status
            assert response.text == "body"
        assert client.is_closed
    assert calls == ["http://target.test/read"]
    assert len(requests) == 1
    assert requests[0].startswith(b"GET http://target.test/read HTTP/1.1")
    assert b"Host: target.test\r\n" in requests[0]
    assert b"accept-encoding: identity\r\n" in requests[0]
    assert b"Bearer origin-token" in requests[0]


@pytest.mark.parametrize("bypass", [False, True])
async def test_service_authorizes_hosts_before_direct_or_proxy_routing(monkeypatch, bypass):
    monkeypatch.setenv("NO_PROXY", "target.test" if bypass else "")
    async with proxy_server() as (proxy, requests):
        monkeypatch.setenv("ALL_PROXY", proxy)
        policy = EndpointPolicy(configuration=RunConfiguration(allowed_hosts={"other.test"}))
        async with open_http(policy, timeout=2, max_bytes=10) as client:
            with pytest.raises(EndpointPolicyError):
                await client.get("http://target.test/read")
    assert not requests


@pytest.mark.parametrize("encoding,max_bytes", [("gzip", 10), ("identity", 3)])
async def test_service_proxy_keeps_response_bounds(
    monkeypatch: pytest.MonkeyPatch, encoding: str, max_bytes: int
) -> None:
    async with proxy_server(encoding=encoding) as (proxy, requests):
        monkeypatch.setenv("ALL_PROXY", proxy)
        async with open_http(EndpointPolicy(), timeout=2, max_bytes=max_bytes) as client:
            with pytest.raises(httpx2.DecodingError if encoding == "gzip" else ServiceError):
                await client.get("http://target.test/read")
    assert len(requests) == 1


async def test_service_proxy_keeps_run_literal_host_restrictions(monkeypatch: pytest.MonkeyPatch) -> None:
    async with proxy_server() as (proxy, requests):
        monkeypatch.setenv("ALL_PROXY", proxy)
        async with open_http(
            EndpointPolicy(configuration=RunConfiguration(allowed_hosts={"target.test"})), timeout=2, max_bytes=10
        ) as client:
            with pytest.raises(EndpointPolicyError):
                await client.get("http://169.254.169.254/metadata")
    assert not requests


@pytest.mark.parametrize("proxied", [False, True])
async def test_service_routes_to_native_proxy_or_guarded_direct_transport(
    monkeypatch: pytest.MonkeyPatch, clean_environment: None, proxied: bool
) -> None:
    from a13n_service.settings import load_settings

    monkeypatch.setenv("A13N_PROVIDERS__REQUIRE_HTTPS", "false")
    if not proxied:
        monkeypatch.setenv("A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS", "allow_local")
    policy = load_settings().providers.endpoint_policy

    async with proxy_server() as (server, requests):
        if proxied:
            monkeypatch.setenv("HTTP_PROXY", server)
            url = "http://proxy-only.test/read"
        else:
            url = server + "/read"
        async with open_http(policy, timeout=2, max_bytes=4) as client:
            response = await client.get(url)
            assert response.text == "body"
    assert len(requests) == 1
    if proxied:
        assert requests[0].startswith(b"GET http://proxy-only.test/read HTTP/1.1")


async def test_service_direct_transport_keeps_response_bounds(clean_environment: None) -> None:
    policy = EndpointPolicy(configuration=RunConfiguration(private_network_access="allow_local"))
    async with proxy_server() as (server, requests):
        async with open_http(policy, timeout=2, max_bytes=3) as client:
            with pytest.raises(ServiceError) as error:
                await client.get(server + "/read")
    assert error.value.code == "payload_too_large"
    assert len(requests) == 1


@pytest.mark.parametrize(
    "value,verify_mode", [(None, "CERT_REQUIRED"), ("true", "CERT_REQUIRED"), ("false", "CERT_NONE")]
)
async def test_service_applies_operator_tls_to_both_direct_and_proxy_pools(
    monkeypatch: pytest.MonkeyPatch, value: str | None, verify_mode: str
) -> None:
    import ssl

    monkeypatch.delenv("A13N_OUTBOUND_TLS_VERIFY", raising=False)
    if value is not None:
        monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", value)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:8080")
    # Service deliberately ignores ambient CA bundle paths.
    monkeypatch.setenv("SSL_CERT_FILE", "/missing/ambient-ca.pem")
    async with open_http(EndpointPolicy(), timeout=2, max_bytes=10) as client:
        direct = client._transport_for_url(httpx2.URL("http://direct.test"))
        proxy = client._transport_for_url(httpx2.URL("https://target.test"))
        assert direct is not proxy
        for transport in (direct, proxy):
            assert isinstance(transport, ContextFreeHTTPTransport)
            context = transport._transport._pool._ssl_context
            assert context.verify_mode == getattr(ssl, verify_mode)
            assert context.check_hostname is (verify_mode == "CERT_REQUIRED")


async def test_external_envd_verification_uses_guarded_transport(clean_environment):
    from a13n_harness.environment.errors import EnvironmentProviderError
    from a13n_service.providers.envd import verify

    async with proxy_server() as (server, requests):
        with pytest.raises(EnvironmentProviderError) as refused:
            await verify(server, "test-credential", EndpointPolicy(), device_id=None)
    assert refused.value.code == "provider_endpoint_denied"
    assert requests == []


@pytest.mark.parametrize("proxied", [False, True])
async def test_open_http_releases_run_context_before_cancelled_timers_expire(monkeypatch, proxied):
    import gc
    from weakref import ref

    from pydantic_ai import RunContext
    from pydantic_ai._run_context import get_current_run_context, set_current_run_context
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    # Cancelled timeouts stay in asyncio's heap behind one live handle.
    earlier = asyncio.get_running_loop().call_later(60, lambda: None)
    try:
        async with proxy_server() as (origin, _):
            target = origin
            if proxied:
                monkeypatch.setenv("HTTP_PROXY", origin)
                target = "http://target.test"
            run = RunContext(deps=None, model=TestModel(), usage=RunUsage())
            run_ref = ref(run)
            policy = EndpointPolicy(configuration=RunConfiguration(private_network_access="allow_local"))
            with set_current_run_context(run):
                async with open_http(policy, timeout=300, max_bytes=4) as client:
                    assert (await client.get(target)).content == b"body"
                    assert get_current_run_context() is run
            del run
            gc.collect()
            assert run_ref() is None
    finally:
        earlier.cancel()


def test_outbound_reuses_os_ca_file_context_and_reloads_when_changed(tmp_path, monkeypatch):
    import certifi

    cafile = tmp_path / "certs.pem"
    cafile.write_bytes(Path(certifi.where()).read_bytes())
    monkeypatch.setattr(outbound.sys, "platform", "linux")
    monkeypatch.setattr(outbound, "outbound_tls_verify", lambda: True)
    paths = ssl.get_default_verify_paths()._replace(openssl_cafile=str(cafile), openssl_capath=None)
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ignored.pem"))

    first = outbound.outbound_ssl_context()
    assert first.check_hostname and first.verify_mode == ssl.CERT_REQUIRED
    assert first is outbound.outbound_ssl_context()
    stamp = cafile.stat().st_mtime_ns
    os.utime(cafile, ns=(stamp, stamp + 1_000_000_000))
    assert first is not outbound.outbound_ssl_context()


def test_cached_os_roots_refresh_when_a_hash_directory_entry_changes(tmp_path, monkeypatch):
    import certifi

    cafile = tmp_path / "roots.pem"
    cafile.write_bytes(Path(certifi.where()).read_bytes())
    capath = tmp_path / "certs"
    capath.mkdir()
    root = capath / "abcdef12.0"
    monkeypatch.setattr(outbound.sys, "platform", "linux")
    paths = ssl.get_default_verify_paths()._replace(openssl_cafile=str(cafile), openssl_capath=str(capath))
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: paths)

    empty = outbound.outbound_ssl_context(verify=True)
    root.write_bytes(b"original")  # OpenSSL loads hash entries lazily on connection.
    before = outbound.outbound_ssl_context(verify=True)
    assert before is not empty and before is outbound.outbound_ssl_context(verify=True)
    root.write_bytes(b"replacement")
    changed = outbound.outbound_ssl_context(verify=True)
    assert changed is not before
    root.unlink()
    reloaded = outbound.outbound_ssl_context(verify=True)
    assert reloaded is not changed and reloaded is not empty

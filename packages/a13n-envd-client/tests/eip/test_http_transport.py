from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from a13n_envd_client import (
    ControlFrame,
    EIPConnectionError,
    EIPMethodError,
    EIPProtocolError,
    EIPRequestTimeoutError,
    EIPTransportError,
    HttpTransport,
    RequestCoordinator,
)
from a13n_envd_client.eip.v1 import EIPCallContext, EIPClient, EIPLimits, ErrorType, OutputReference, ProcessWaitParams
from a13n_envd_client.output import EIPOutputReader


def session_requester(device):
    limits = EIPLimits(
        max_request_bytes=65536,
        max_response_bytes=65536,
        max_concurrent_operations=4,
        max_processes=1,
        max_operation_duration_ms=1000,
        max_output_preview_bytes=1,
        max_output_bytes_per_stream=1,
        max_transfer_frame_bytes=128 * 1024,
        max_concurrent_file_transfers=2,
        max_file_transfer_bytes=65536,
        max_file_bytes=65536,
    )
    return device.session("ses-test", limits=limits)


@asynccontextmanager
async def control_server(*, delay=0, status=200, disconnect=False, proxy_token=None):
    tasks = set()
    received = []

    async def handle(reader, writer):
        tasks.add(asyncio.current_task())
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            if proxy_token is not None:
                assert f"X-Proxy-Token: {proxy_token}".encode().lower() in headers.lower()
                assert b"authorization: bearer envd-token" in headers.lower()
            length = next(
                int(line.split(b":", 1)[1])
                for line in headers.split(b"\r\n")
                if line.lower().startswith(b"content-length:")
            )
            request = json.loads(await reader.readexactly(length))
            received.append(request)
            if disconnect:
                return
            await asyncio.sleep(delay)
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "eip_session": request.get("eip_session"),
                    "error": {
                        "code": -32040,
                        "message": "process wait expired",
                        "data": {
                            "error_type": "timeout",
                            "retry_hint": "never",
                            "dispatch_stage": "pre_dispatch",
                        },
                    },
                }
            ).encode()
            writer.write(
                f"HTTP/1.1 {status} Test\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
            tasks.discard(asyncio.current_task())

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", received
    finally:
        server.close()
        await server.wait_closed()
        if tasks:
            await asyncio.gather(*tasks)


@pytest.mark.parametrize(
    ("operation_ms", "allowance", "delay"),
    [(20, 0.12, 0.04), (60, 0.08, 0.09)],
)
def test_http_process_wait_receives_remote_timeout_with_response_allowance(operation_ms, allowance, delay):
    async def scenario():
        async with control_server(delay=delay) as (endpoint, received):
            device = RequestCoordinator(
                HttpTransport(endpoint, "test-token", request_timeout=allowance), request_timeout=allowance
            )
            requester = session_requester(device)
            try:
                with pytest.raises(EIPMethodError) as captured:
                    await EIPClient(requester).process_wait(
                        ProcessWaitParams(
                            context=EIPCallContext(operation_id="op-wait", timeout_ms=operation_ms),
                            handle="proc-test",
                            condition="initial_terminal",
                        )
                    )
                assert captured.value.error.data.error_type == ErrorType.TIMEOUT
                assert received[0]["params"]["context"]["timeout_ms"] == operation_ms
                assert len(received) == 1
            finally:
                await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("wait_ms", "max_wait_ms", "operation_ms", "read_seconds"),
    [
        (0, 60_000, None, 30.0),
        (45_000, 60_000, 46_000, 76.0),
        (60_000, 60_000, 61_000, 91.0),
        (60_000, 45_000, 46_000, 76.0),
    ],
)
def test_http_output_long_poll_budgets_only_the_read_timeout(wait_ms, max_wait_ms, operation_ms, read_seconds):
    async def scenario():
        async with control_server() as (endpoint, received):
            transport = HttpTransport(endpoint, "test-token")
            timeouts = []

            async def record_timeout(request):
                timeouts.append(request.extensions["timeout"])

            transport._client.event_hooks["request"].append(record_timeout)
            device = RequestCoordinator(transport)
            requester = session_requester(device)
            reader = EIPOutputReader(
                requester, EIPClient(requester), OutputReference("out-test"), max_wait_ms=max_wait_ms
            )
            try:
                with pytest.raises(EIPMethodError):
                    await reader.read_page(wait_ms=wait_ms)
                assert len(received) == 1
                params = received[0]["params"]
                assert params.get("wait_ms", 0) == min(wait_ms, max_wait_ms)
                assert "operation_id" in params["context"]
                if operation_ms is None:
                    assert "timeout_ms" not in params["context"]
                else:
                    assert params["context"]["timeout_ms"] == operation_ms
                assert timeouts == [{"connect": 30.0, "read": read_seconds, "write": 30.0, "pool": 30.0}]
            finally:
                await device.close()

    asyncio.run(scenario())


def test_http_unresponsive_wait_still_has_a_finite_client_deadline():
    async def scenario():
        async with control_server(delay=0.1) as (endpoint, received):
            device = RequestCoordinator(
                HttpTransport(endpoint, "test-token", request_timeout=0.02), request_timeout=0.02
            )
            requester = session_requester(device)
            try:
                with pytest.raises(EIPRequestTimeoutError) as captured:
                    await EIPClient(requester).process_wait(
                        ProcessWaitParams(
                            context=EIPCallContext(operation_id="op-wait", timeout_ms=20),
                            handle="proc-test",
                            condition="initial_terminal",
                        )
                    )
                assert captured.value.dispatched
                assert len(received) == 1
            finally:
                await device.close()

    asyncio.run(scenario())


def test_http_explicit_control_limits_are_not_widened_by_negotiation():
    async def scenario():
        async with control_server() as (endpoint, received):
            request = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'
            transport = HttpTransport(endpoint, "test-token", max_request_bytes=len(request), max_response_bytes=32)
            try:
                transport.set_limits(
                    max_request_bytes=16 * 1024 * 1024,
                    max_response_bytes=16 * 1024 * 1024,
                    max_transfer_frame_bytes=4 * 1024 * 1024,
                )
                with pytest.raises(EIPTransportError, match="request exceeds"):
                    await transport.send(ControlFrame(request + b" "))
                assert not received
                with pytest.raises(EIPProtocolError, match="response exceeds"):
                    await transport.send(ControlFrame(request))
                assert received == [json.loads(request)]
            finally:
                await transport.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("status,disconnect", [(401, False), (200, True)])
def test_http_distinguishes_connection_loss_from_authentication_failure(status, disconnect):
    async def scenario():
        async with control_server(status=status, disconnect=disconnect) as (endpoint, received):
            transport = HttpTransport(endpoint, "test-token")
            try:
                with pytest.raises(EIPTransportError) as captured:
                    await transport.send(ControlFrame(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'))
                assert isinstance(captured.value, EIPConnectionError) is disconnect
                assert len(received) == 1
            finally:
                await transport.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("direction", ["read", "write"])
@pytest.mark.parametrize("failure", ["response", "connection"])
def test_failed_http_transfer_preserves_control_and_other_transfers(direction, failure):
    import httpx2
    from a13n_envd_client.eip.v1 import DataFrame, DataFrameKind
    from a13n_envd_client.errors import EIPTransferError

    async def scenario():
        async def respond(request):
            if request.url.path == "/eip/transfer":
                if failure == "connection":
                    raise httpx2.ReadError("Injected transfer connection loss")
                return httpx2.Response(500, headers={"Content-Type": "application/octet-stream"})
            message = json.loads(request.content)
            return httpx2.Response(
                200,
                headers={"Content-Type": "application/json"},
                json={
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "eip_session": message.get("eip_session"),
                    "error": {
                        "code": -32040,
                        "message": "process wait expired",
                        "data": {"error_type": "timeout", "retry_hint": "never", "dispatch_stage": "pre_dispatch"},
                    },
                },
            )

        transport = HttpTransport("http://127.0.0.1", "test-token")
        await transport._client.aclose()
        transport._client = httpx2.AsyncClient(transport=httpx2.MockTransport(respond))
        device = RequestCoordinator(transport)
        requester = session_requester(device)
        failed = requester.register_transfer("writer-failed", direction=direction)
        unrelated = requester.register_transfer("reader-unrelated")
        try:
            await requester.send_data_frame(
                failed, DataFrame(session_id="ses-test", kind=DataFrameKind.ATTACH, handle=failed.handle)
            )
            if direction == "write":
                assert (await failed.receive()).kind is DataFrameKind.ATTACHED
                try:
                    await requester.send_data_frame(
                        failed, DataFrame(session_id="ses-test", kind=DataFrameKind.END, handle=failed.handle)
                    )
                except EIPTransferError:
                    # The HTTP response may win the race with accepting END.
                    pass
            with pytest.raises(EIPTransferError) as captured:
                await asyncio.wait_for(failed.receive(), 1)
            assert captured.value.offset is None, "HTTP failure must not fabricate an acknowledged offset"
            if direction == "write":
                with pytest.raises(EIPTransferError):
                    await requester.send_data_frame(
                        failed, DataFrame(session_id="ses-test", kind=DataFrameKind.END, handle=failed.handle)
                    )
            with pytest.raises(EIPMethodError) as captured:
                await EIPClient(requester).process_wait(
                    ProcessWaitParams(
                        context=EIPCallContext(operation_id="op-after-transfer"),
                        handle="proc-test",
                        condition="initial_terminal",
                    )
                )
            assert captured.value.error.data.error_type == ErrorType.TIMEOUT
            await transport._received.put(
                DataFrame(session_id="ses-test", kind=DataFrameKind.ATTACHED, handle=unrelated.handle)
            )
            assert (await asyncio.wait_for(unrelated.receive(), 1)).kind is DataFrameKind.ATTACHED
        finally:
            await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("secure", [False, True])
def test_http_transport_proxy_routing_preserves_plaintext_private_link(monkeypatch, secure):
    import os

    for key in tuple(os.environ):
        if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "request_method"}:
            monkeypatch.delenv(key)
    # Proxy discovery must not also import environment TLS trust settings.
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent/envd-test-ca.pem")

    async def scenario():
        seen = []
        finished = asyncio.Event()

        async def reject(reader, writer):
            try:
                seen.append(await reader.readuntil(b"\r\n\r\n"))
                writer.write(b"HTTP/1.1 502 Rejected\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
            finally:
                writer.close()
                finished.set()

        proxy = await asyncio.start_server(reject, "127.0.0.1", 0)
        async with proxy, control_server() as (origin, received):
            monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{proxy.sockets[0].getsockname()[1]}")
            transport = HttpTransport("https://envd.test" if secure else origin, "origin-token", request_timeout=2)
            try:
                frame = ControlFrame(json.dumps({"jsonrpc": "2.0", "id": "1", "method": "test", "params": {}}).encode())
                if secure:
                    with pytest.raises(EIPTransportError):
                        await transport.send(frame)
                    await asyncio.wait_for(finished.wait(), 2)
                    assert len(seen) == 1
                    assert seen[0].startswith(b"CONNECT envd.test:443 HTTP/1.1")
                    assert b"origin-token" not in seen[0]
                    assert not received
                else:
                    await transport.send(frame)
                    assert len(received) == 1
                    assert not seen
            finally:
                await transport.close()

    asyncio.run(scenario())


@pytest.mark.anyio
@pytest.mark.parametrize("verify", [True, False])
async def test_explicit_tls_verification_choice_keeps_https_and_redirect_policy(monkeypatch, verify):
    import ssl

    # The low-level package does not read Harness process settings itself.
    monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", "false")
    transport = HttpTransport("https://example.test", "test-credential", verify=verify)
    try:
        context = transport._client._transport._pool._ssl_context
        assert context.verify_mode == (ssl.CERT_REQUIRED if verify else ssl.CERT_NONE)
        assert context.check_hostname is verify
        assert transport._client.follow_redirects is False
        with pytest.raises(ValueError):
            HttpTransport("http://example.test", "test-credential", verify=verify)
    finally:
        await transport.close()


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "other"},
        {"EIP-Session": "other"},
        {"Host": "other"},
        {"X-Proxy": "bad\r\nheader"},
        {"X-Proxy": "x" * 4097},
    ],
)
def test_proxy_headers_cannot_override_eip_or_http_framing(headers):
    with pytest.raises(ValueError, match="Proxy authentication"):
        HttpTransport("https://fixture.example", "envd-token", extra_headers=headers)


def test_proxy_and_envd_authentication_are_sent_together():
    async def scenario():
        async with control_server(proxy_token="proxy-token") as (endpoint, received):
            transport = HttpTransport(endpoint, "envd-token", extra_headers={"X-Proxy-Token": "proxy-token"})
            try:
                await transport.send(ControlFrame(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}'))
                assert isinstance(await transport.receive(), ControlFrame)
                assert len(received) == 1
            finally:
                await transport.close()

    asyncio.run(scenario())


@pytest.mark.anyio
@pytest.mark.parametrize("endpoint,trust_env", [("http://127.0.0.1", False), ("https://envd.test", True)])
async def test_http_transport_owns_client_from_factory(endpoint, trust_env):
    import ssl

    import httpx2

    created = []

    def handle(request):
        assert request.url.host in {"127.0.0.1", "envd.test"}
        assert request.content == b"{}"
        return httpx2.Response(200, json={})

    def factory(*, verify, timeout, follow_redirects, trust_env):
        assert isinstance(verify, ssl.SSLContext)
        assert timeout == 12 and follow_redirects is False
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(handle))
        created.append((client, trust_env))
        return client

    transport = HttpTransport(endpoint, "test-credential", request_timeout=12, client_factory=factory)
    try:
        await transport.send(ControlFrame(b"{}"))
        assert (await transport.receive()) == ControlFrame(b"{}")
    finally:
        await transport.close()
    [(client, actual_trust_env)] = created
    assert actual_trust_env is trust_env and client.is_closed

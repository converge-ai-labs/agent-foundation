import asyncio

import a13n_envd_client.browser as browser
import pytest
from a13n_envd_client import CdpMessageDecoder, CdpTunnelError, CdpTunnelTransport, encode_cdp_message
from a13n_envd_client.browser import CDP_MAX_FRAME_BYTES, CDP_MAX_MESSAGE_BYTES
from a13n_envd_client.eip.v1 import BrowserOpenCdpParams, BrowserOpenResumableCdpParams, JsonRpcRequest
from a13n_envd_client.transport import ControlFrame
from pydantic import ValidationError


@pytest.mark.parametrize("frame", [b"", b"\x01", b"\x00x", b"\x80x", "text", b"\x01" * (CDP_MAX_FRAME_BYTES + 1)])
def test_invalid_chunk_is_a_protocol_error(frame: bytes | str) -> None:
    with pytest.raises(CdpTunnelError) as error:
        CdpMessageDecoder().feed(frame)
    assert error.value.close_code == 1002


def test_logical_limit_applies_across_chunks() -> None:
    decoder = CdpMessageDecoder()
    chunk = bytes(CDP_MAX_FRAME_BYTES)
    chunks, remaining = divmod(CDP_MAX_MESSAGE_BYTES, CDP_MAX_FRAME_BYTES - 1)
    for _ in range(chunks):
        assert decoder.feed(chunk) is None
    with pytest.raises(CdpTunnelError) as error:
        decoder.feed(b"\x01" + bytes(remaining + 1))
    assert error.value.close_code == 1009


def test_browser_tunnel_token_is_redacted_in_generated_debug_output() -> None:
    token = "synthetic-test-token"
    params = BrowserOpenCdpParams(
        expected_device_id="device", expected_generation=1, expected_slot="bs-id", tunnel_token=token
    )
    request = JsonRpcRequest(jsonrpc="2.0", id=1, method="browser.open_cdp", params=params.model_dump())
    frame = ControlFrame(request.model_dump_json().encode())
    for model in (params, request, frame):
        assert token not in repr(model)
    assert token.encode() in frame.payload

    with pytest.raises(ValidationError, match="expected_slot") as missing_slot:
        BrowserOpenCdpParams.model_validate(params.model_dump(exclude={"expected_slot"}))
    with pytest.raises(ValidationError, match="id") as missing_id:
        JsonRpcRequest.model_validate(request.model_dump(exclude={"id"}))
    for result in (missing_slot, missing_id):
        assert token not in str(result.value)
        assert token not in repr(result.value)


def test_adapter_round_trips_message_larger_than_one_mib() -> None:
    async def scenario() -> None:
        wire: asyncio.Queue[bytes | str | None] = asyncio.Queue()
        codes: list[int] = []

        async def close(code: int) -> None:
            codes.append(code)

        transport = CdpTunnelTransport(receive=wire.get, send_bytes=wire.put, close_socket=close)
        message = '{"id":1,"result":"' + "🧭" * 300_000 + '"}'
        await transport.send(message)
        assert wire.qsize() > 4
        assert await transport.recv() == message
        await transport.close()
        assert not transport.connected
        assert transport.close_code == 1000
        assert codes == [1000]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("frames", "expected", "sent"),
    [(["invalid"], 1002, 1002), ([b"\x01\xff"], 1007, 1007), ([bytes(CDP_MAX_FRAME_BYTES), None], 1006, 1000)],
)
def test_adapter_failure_is_terminal(frames: list[bytes | str | None], expected: int, sent: int) -> None:
    async def scenario() -> None:
        wire: asyncio.Queue[bytes | str | None] = asyncio.Queue()
        codes: list[int] = []
        for frame in frames:
            await wire.put(frame)

        async def close(code: int) -> None:
            codes.append(code)

        transport = CdpTunnelTransport(receive=wire.get, send_bytes=wire.put, close_socket=close)
        with pytest.raises(CdpTunnelError) as failure:
            await transport.recv()
        assert failure.value.close_code == expected == transport.close_code
        assert codes == [sent]
        with pytest.raises(CdpTunnelError):
            await transport.send("{}")

    asyncio.run(scenario())


def test_close_wakes_blocked_receive_and_is_idempotent() -> None:
    async def scenario() -> None:
        waiting = asyncio.Event()
        codes: list[int] = []

        async def receive() -> bytes:
            waiting.set()
            return await asyncio.Future()

        async def send(_frame: bytes) -> None:
            pytest.fail("send was not called by this test")

        async def close(code: int) -> None:
            codes.append(code)

        transport = CdpTunnelTransport(receive=receive, send_bytes=send, close_socket=close)
        reader = asyncio.create_task(transport.recv())
        await waiting.wait()
        await asyncio.gather(transport.close(), transport.close())
        with pytest.raises(CdpTunnelError) as failure:
            await reader
        assert failure.value.close_code == 1000
        assert codes == [1000]

    asyncio.run(scenario())


def test_close_cancels_and_settles_a_hanging_socket_before_returning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "_CLOSE_TIMEOUT", 0.02)

    async def scenario() -> None:
        async def close(code: int) -> None:
            assert code == 1000
            try:
                await asyncio.Future()
            finally:
                settled.set()

        def abort() -> None:
            assert settled.is_set()
            aborted.set()

        settled = asyncio.Event()
        aborted = asyncio.Event()
        wire: asyncio.Queue[bytes | str | None] = asyncio.Queue()
        transport = CdpTunnelTransport(receive=wire.get, send_bytes=wire.put, close_socket=close, abort_socket=abort)
        await asyncio.wait_for(transport.close(), 0.5)
        assert settled.is_set()
        assert aborted.is_set()
        assert not transport.connected

    asyncio.run(scenario())


def test_send_expires_the_logical_message_before_individual_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "_ASSEMBLY_TIMEOUT", 0.05)
    monkeypatch.setattr(browser, "_WRITE_TIMEOUT", 0.5)

    async def scenario() -> None:
        delivered: list[int] = []
        closed: list[int] = []
        wire: asyncio.Queue[bytes | str | None] = asyncio.Queue()

        async def send(frame: bytes) -> None:
            if delivered:
                await asyncio.sleep(0.02)
            delivered.append(frame[0])

        async def close(code: int) -> None:
            closed.append(code)

        transport = CdpTunnelTransport(receive=wire.get, send_bytes=send, close_socket=close)
        with pytest.raises(CdpTunnelError) as failure:
            await asyncio.wait_for(transport.send("x" * (5 * CDP_MAX_FRAME_BYTES)), 1)
        assert failure.value.close_code == 1011
        assert delivered and all(flag == 0 for flag in delivered)
        assert closed == [1011]

    asyncio.run(scenario())


def test_utf8_is_checked_after_sequence_reassembly() -> None:
    message = "x" * (CDP_MAX_FRAME_BYTES - 2) + "🧭"
    first, last = encode_cdp_message(message)
    decoder = CdpMessageDecoder()
    assert decoder.feed(first) is None
    assert decoder.feed(last) == message


def test_resumable_browser_secrets_are_redacted() -> None:
    params = BrowserOpenResumableCdpParams(
        expected_device_id="device",
        expected_generation=1,
        expected_slot="bs-id",
        tunnel_token="test-token",
        continuity_key="test-key",
    )
    request = JsonRpcRequest(jsonrpc="2.0", id=1, method="browser.open_resumable_cdp", params=params.model_dump())
    for secret in (params.tunnel_token, params.continuity_key):
        assert secret not in repr(params) and secret not in repr(request)
        assert secret in request.model_dump_json()


@pytest.mark.parametrize("code", [1008, 1013])
def test_adapter_preserves_peer_close_code(code: int) -> None:
    async def scenario() -> None:
        wire: asyncio.Queue[bytes] = asyncio.Queue()

        async def receive() -> bytes:
            raise CdpTunnelError(code, "peer closed")

        async def close(sent: int) -> None:
            assert sent == code

        transport = CdpTunnelTransport(receive=receive, send_bytes=wire.put, close_socket=close)
        with pytest.raises(CdpTunnelError) as failure:
            await transport.recv()
        assert failure.value.close_code == transport.close_code == code

    asyncio.run(scenario())


def test_cancelled_queued_send_never_touches_the_tunnel() -> None:
    async def scenario() -> None:
        entered, release, queued = asyncio.Event(), asyncio.Event(), asyncio.Event()
        sent: list[bytes] = []
        closed: list[int] = []

        async def send(frame: bytes) -> None:
            if not sent:
                entered.set()
                await release.wait()
            sent.append(frame)

        async def close(code: int) -> None:
            closed.append(code)

        transport = CdpTunnelTransport(receive=asyncio.Queue().get, send_bytes=send, close_socket=close)

        async def waiting() -> None:
            queued.set()
            await transport.send("cancelled")

        first = asyncio.create_task(transport.send("first"))
        await entered.wait()
        second = asyncio.create_task(waiting())
        await queued.wait()
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
        release.set()
        await first
        await transport.send("third")
        assert sent == [b"\x01first", b"\x01third"]
        assert transport.connected and not closed
        await transport.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("stuck", [False, True])
def test_cancelled_in_flight_send_stays_ordered_or_fails_on_its_write_deadline(monkeypatch, stuck) -> None:
    monkeypatch.setattr(browser, "_WRITE_TIMEOUT", 0.05 if stuck else 2)

    async def scenario() -> None:
        writing_tail, release = asyncio.Event(), asyncio.Event()
        sent: list[bytes] = []
        closed: list[int] = []

        async def send(frame: bytes) -> None:
            if len(sent) == 1:
                writing_tail.set()
                await release.wait()
            sent.append(frame)

        async def close(code: int) -> None:
            closed.append(code)

        transport = CdpTunnelTransport(receive=asyncio.Queue().get, send_bytes=send, close_socket=close)
        message = "x" * CDP_MAX_FRAME_BYTES
        caller = asyncio.create_task(transport.send(message))
        await writing_tail.wait()
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert transport.connected
        if stuck:
            with pytest.raises(CdpTunnelError) as error:
                await transport.send("following")
            assert error.value.close_code == 1011
            assert transport.timeout_kind == "write" and closed == [1011]
            assert len(sent) == 1 and sent[0][0] == 0
        else:
            release.set()
            await transport.send("following")
            decoder = CdpMessageDecoder()
            assert [decoder.feed(frame) for frame in sent] == [None, message, "following"]
            assert transport.connected and not closed
            await transport.close()

    asyncio.run(scenario())


def test_cancelled_frame_writer_closes_the_partial_message_stream() -> None:
    async def scenario() -> None:
        sent: list[int] = []
        closed: list[int] = []

        async def send(frame: bytes) -> None:
            if frame[0] == 1:
                raise asyncio.CancelledError
            sent.append(frame[0])

        async def close(code: int) -> None:
            closed.append(code)

        transport = CdpTunnelTransport(receive=asyncio.Queue().get, send_bytes=send, close_socket=close)
        with pytest.raises(asyncio.CancelledError):
            await transport.send("x" * CDP_MAX_FRAME_BYTES)
        assert sent == [0] and closed == [1011] and not transport.connected
        with pytest.raises(CdpTunnelError):
            await transport.send("following")

    asyncio.run(scenario())


def test_cancelled_send_before_writer_runs_sends_no_frame() -> None:
    async def scenario() -> None:
        wire: asyncio.Queue[bytes | str | None] = asyncio.Queue()
        closed: list[int] = []

        async def close(code: int) -> None:
            closed.append(code)

        transport = CdpTunnelTransport(receive=wire.get, send_bytes=wire.put, close_socket=close)
        caller = asyncio.create_task(transport.send("cancelled before its writer runs"))
        asyncio.get_running_loop().call_soon(caller.cancel)
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert wire.empty() and transport.connected and not closed
        await asyncio.wait_for(transport.send("following"), timeout=1)
        assert wire.get_nowait() == b"\x01following"
        assert wire.empty()
        await transport.close()

    asyncio.run(scenario())

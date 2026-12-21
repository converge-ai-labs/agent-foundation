import asyncio

import pytest
from a13n_envd_client import CdpMessageDecoder, CdpTunnelError, CdpTunnelTransport, encode_cdp_message
from a13n_envd_client.browser import CDP_MAX_FRAME_BYTES, CDP_MAX_MESSAGE_BYTES
from a13n_envd_client.eip.v1 import BrowserOpenCdpParams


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
    params = BrowserOpenCdpParams(
        expected_device_id="device", expected_generation=1, expected_slot="bs-id", tunnel_token="synthetic-test-token"
    )
    assert "synthetic-test-token" not in repr(params)
    assert params.model_dump()["tunnel_token"] == "synthetic-test-token"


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


def test_utf8_is_checked_after_sequence_reassembly() -> None:
    message = "x" * (CDP_MAX_FRAME_BYTES - 2) + "🧭"
    first, last = encode_cdp_message(message)
    decoder = CdpMessageDecoder()
    assert decoder.feed(first) is None
    assert decoder.feed(last) == message

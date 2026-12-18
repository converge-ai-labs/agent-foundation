from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from struct import pack

import pytest
from a13n_envd_client import (
    AcceptedWebSocketTransport,
    EIPClientError,
    EIPDeviceConnection,
    EIPMethodError,
    EIPProtocolError,
    EIPRequestTimeoutError,
    HttpTransport,
    ScreenFrame,
    StdioTransport,
)
from a13n_envd_client._transfer_window import TransferWindow
from a13n_envd_client.eip.v1 import (
    ComputerButton,
    ComputerClickParams,
    ComputerCloseScreenStreamParams,
    ComputerEffect,
    ComputerOpenScreenStreamParams,
    ComputerOpenScreenStreamResult,
    ComputerPoint,
    ComputerRegion,
    DataFrameKind,
    EIPCallContext,
    ErrorType,
)
from a13n_envd_client.screen_stream import _FrameDecoder
from a13n_envd_client.transport import ControlFrame, EIPTransportFrame

from .test_http_e2e import reserve_port, wait_until_listening
from .test_reverse_websocket_e2e import open_listener
from .test_stdio_e2e import a13n_envd_binary


def _record(sequence: int, jpeg: bytes) -> bytes:
    return pack("!4sQqIII", b"ESF1", sequence, 123, 640, 480, len(jpeg)) + jpeg


def test_screen_records_split_headers_and_coalesced_frames() -> None:
    decoder = _FrameDecoder()
    data = _record(1, b"first") + _record(2, b"second")
    decoder.buffer.extend(data[:11])
    assert decoder.pop() is None
    decoder.buffer.extend(data[11:34])
    assert decoder.pop() is None
    decoder.buffer.extend(data[34:])
    assert decoder.pop() == ScreenFrame(1, 123, 640, 480, b"first")
    assert decoder.pop() == ScreenFrame(2, 123, 640, 480, b"second")
    assert decoder.pop() is None


def test_screen_decoder_rejects_excessive_jpeg_length_before_buffering_payload() -> None:
    decoder = _FrameDecoder()
    decoder.buffer.extend(pack("!4sQqIII", b"ESF1", 1, 123, 640, 480, 2**31))
    with pytest.raises(EIPProtocolError, match="header"):
        decoder.pop()


@asynccontextmanager
async def _virtual_display() -> AsyncIterator[str]:
    binary = shutil.which("Xvfb")
    if sys.platform != "linux" or binary is None:
        pytest.skip("native screen stream tests use a private Xvfb display on Linux")
    process = await asyncio.create_subprocess_exec(
        binary,
        "-displayfd",
        "1",
        "-screen",
        "0",
        "320x240x24",
        "-nolisten",
        "tcp",
        "-noreset",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        assert process.stdout is not None
        display_number = (await asyncio.wait_for(process.stdout.readline(), timeout=5)).decode().strip()
        assert display_number.isdecimal(), "Xvfb did not report its allocated display"
        yield f":{display_number}"
    finally:
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.communicate(), timeout=5)


@asynccontextmanager
async def _screen_device(
    binary: Path, tmp_path: Path, display: str, carrier: str, *, http_timeout: float = 10
) -> AsyncIterator[EIPDeviceConnection]:
    async with AsyncExitStack() as stack:
        token = "screen-e2e-token"
        runtime = tmp_path / "runtime"
        runtime.mkdir()
        credential = tmp_path / "credential"
        credential.write_text(f"{token}\n")
        config = tmp_path / "a13n-envd.json"
        config.write_text(
            json.dumps(
                {
                    "computer_use": True,
                    "default_working_directory": str(tmp_path),
                    "limits": {"max_transfer_frame_bytes": 128 * 1024},
                }
            )
        )
        environment = {
            "A13N_ENVD_DEVICE_ID": "screen-e2e",
            "A13N_ENVD_RUNTIME_DIR": str(runtime),
            "A13N_ENVD_TRANSPORT": carrier,
            "DISPLAY": display,
            "XDG_SESSION_TYPE": "x11",
        }
        if carrier == "http":
            port = reserve_port()
            environment.update(
                A13N_ENVD_HTTP_BIND=f"127.0.0.1:{port}",
                A13N_ENVD_HTTP_CREDENTIAL_FILE=str(credential),
                A13N_ENVD_HTTP_PLAINTEXT_SCOPE="loopback",
            )
        elif carrier == "reverse_websocket":
            server, accepted, endpoint = await open_listener(tls=False, authorize=lambda *_: None)
            stack.push_async_callback(server.wait_closed)
            stack.callback(server.close)
            environment.update(
                A13N_ENVD_REVERSE_WS_URL=endpoint,
                A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE=str(credential),
            )
        process = await asyncio.create_subprocess_exec(
            str(binary),
            "--config",
            str(config),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
        )
        try:
            if carrier == "http":
                await wait_until_listening(port)
                transport = HttpTransport(f"http://127.0.0.1:{port}", token, request_timeout=http_timeout)
            elif carrier == "reverse_websocket":
                connection = await asyncio.wait_for(accepted.get(), timeout=5)
                transport = AcceptedWebSocketTransport(connection)
            else:
                assert process.stdout is not None and process.stdin is not None
                transport = StdioTransport(process.stdout, process.stdin)
            device = await EIPDeviceConnection.initialize(transport, expected_device_id="screen-e2e", request_timeout=5)
            async with device:
                yield device
        finally:
            if process.returncode is None:
                process.terminate()
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
            assert process.returncode == 0, stderr.decode(errors="replace")


@pytest.mark.parametrize("carrier", ["stdio", "http", "reverse_websocket"])
def test_live_screen_stream_preserves_control_and_tears_down(carrier: str, tmp_path: Path) -> None:
    binary = a13n_envd_binary()

    async def scenario() -> None:
        async with _virtual_display() as display, _screen_device(binary, tmp_path, display, carrier) as device:
            session = await device.open_session(required_methods=("computer.open_screen_stream", "computer.click"))
            async with session.open_screen_stream(max_dimension=256, min_interval_ms=100) as stream:
                first = await asyncio.wait_for(anext(stream), timeout=3)
                assert (stream.opened.display_width, stream.opened.display_height) == (320, 240)
                assert stream.opened.mime_type == "image/jpeg"
                assert (first.sequence, first.width, first.height) == (1, 256, 192)
                assert first.jpeg.startswith(b"\xff\xd8") and first.jpeg.endswith(b"\xff\xd9")
                with pytest.raises(EIPMethodError) as full:
                    async with session.open_screen_stream():
                        pytest.fail("a Session admitted a second live screen stream")
                assert full.value.error.data.error_type is ErrorType.BUSY

                next_frame = asyncio.create_task(anext(stream))
                try:
                    done, _ = await asyncio.wait({next_frame}, timeout=0.35)
                    assert not done, "static desktop emitted before the refresh interval"
                    observations = []
                    for _ in range(16):
                        async with session.observe_computer(max_dimension=256) as reader:
                            async for _ in reader:
                                pass
                            observations.append(reader.opened.observation.observation_id)
                    clicked = await session.client.computer_click(
                        ComputerClickParams(
                            context=EIPCallContext(operation_id="screen-test-click"),
                            observation_id=observations[0],
                            point=ComputerPoint(x=64, y=64),
                            button=ComputerButton.LEFT,
                        )
                    )
                    assert clicked.effect is ComputerEffect.EXECUTED
                    second = await asyncio.wait_for(next_frame, timeout=8)
                    assert second.sequence == 2 and second.jpeg == first.jpeg
                    assert second.captured_at_ms - first.captured_at_ms >= 4900
                    # The refresh must not evict even the oldest of the 16 bases.
                    async with session.zoom_computer(
                        observation_id=observations[0], region=ComputerRegion(left=0, top=0, right=64, bottom=64)
                    ) as detail:
                        assert [chunk async for chunk in detail]
                finally:
                    if not next_frame.done():
                        next_frame.cancel()
                        await asyncio.gather(next_frame, return_exceptions=True)

            # Exiting a stream context RESETs it; the sole stream slot is reusable immediately.
            async with session.open_screen_stream(max_dimension=256, min_interval_ms=100, diff_skip=False) as stream:
                assert (await asyncio.wait_for(anext(stream), timeout=3)).sequence == 1
                await asyncio.sleep(0.4)
                resumed_at_ms = time.time_ns() // 1_000_000
                newest = await asyncio.wait_for(anext(stream), timeout=3)
                assert newest.sequence == 2
                if carrier != "http":
                    # No new native frame was queued while the last chunk's CREDIT was withheld.
                    assert newest.captured_at_ms >= resumed_at_ms
                result = await session.client.computer_close_screen_stream(
                    ComputerCloseScreenStreamParams(
                        context=EIPCallContext(operation_id="screen-test-close"),
                        reader=stream.opened.reader,
                    )
                )
                assert result.closed
                with pytest.raises(EIPClientError):
                    while True:
                        await asyncio.wait_for(anext(stream), timeout=3)

            first_received = asyncio.Event()

            async def watch_until_cancelled() -> None:
                async with session.open_screen_stream() as stream:
                    await anext(stream)
                    first_received.set()
                    await anext(stream)

            watching = asyncio.create_task(watch_until_cancelled())
            try:
                await asyncio.wait_for(first_received.wait(), timeout=3)
            finally:
                watching.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await watching

            async with session.open_screen_stream() as stream:
                assert (await asyncio.wait_for(anext(stream), timeout=3)).sequence == 1
                await session.detach()
                with pytest.raises(EIPClientError):
                    await asyncio.wait_for(anext(stream), timeout=2)
            attached = await device.attach_session(session.descriptor)
            async with attached.open_screen_stream() as stream:
                assert (await asyncio.wait_for(anext(stream), timeout=3)).sequence == 1

    asyncio.run(scenario())


def test_closing_unattached_screen_reader_keeps_stdio_session_alive(tmp_path: Path) -> None:
    binary = a13n_envd_binary()

    async def scenario() -> None:
        async with _virtual_display() as display, _screen_device(binary, tmp_path, display, "stdio") as device:
            session = await device.open_session(required_methods=("computer.open_screen_stream",))
            opened = await session.client.computer_open_screen_stream(
                ComputerOpenScreenStreamParams(context=EIPCallContext(operation_id="screen-test-unattached-open"))
            )
            closed = await session.client.computer_close_screen_stream(
                ComputerCloseScreenStreamParams(
                    context=EIPCallContext(operation_id="screen-test-unattached-close"), reader=opened.reader
                )
            )
            assert closed.closed
            async with session.open_screen_stream() as stream:
                assert (await asyncio.wait_for(anext(stream), timeout=3)).sequence == 1

    asyncio.run(scenario())


def test_cancelling_screen_open_before_reply_keeps_stdio_session_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = a13n_envd_binary()

    async def scenario() -> None:
        async with _virtual_display() as display, _screen_device(binary, tmp_path, display, "stdio") as device:
            session = await device.open_session(required_methods=("computer.open_screen_stream",))
            original_open = session.client.computer_open_screen_stream
            admitted = asyncio.Event()
            deliver_reply = asyncio.Event()

            async def delay_reply(params: ComputerOpenScreenStreamParams) -> ComputerOpenScreenStreamResult:
                opened = await original_open(params)
                # The daemon has allocated a reader, but the context has not received its handle.
                admitted.set()
                await deliver_reply.wait()
                return opened

            async def watch() -> None:
                async with session.open_screen_stream():
                    pytest.fail("cancelled screen context must not attach")

            with monkeypatch.context() as patch:
                patch.setattr(session.client, "computer_open_screen_stream", delay_reply)
                task = asyncio.create_task(watch())
                try:
                    await asyncio.wait_for(admitted.wait(), timeout=3)
                finally:
                    task.cancel()
                    deliver_reply.set()
                    with pytest.raises(asyncio.CancelledError):
                        await asyncio.wait_for(task, timeout=3)

            async with session.open_screen_stream() as stream:
                assert (await asyncio.wait_for(anext(stream), timeout=3)).sequence == 1

    asyncio.run(scenario())


def test_screen_open_timeout_retires_late_reply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binary = a13n_envd_binary()

    async def scenario() -> None:
        receive = StdioTransport.receive
        reply_received = asyncio.Event()
        deliver_reply = asyncio.Event()
        reset_received = asyncio.Event()
        close_received = asyncio.Event()

        async def delay_reply(transport: StdioTransport) -> EIPTransportFrame:
            frame = await receive(transport)
            if isinstance(frame, ControlFrame):
                result = json.loads(frame.payload).get("result", {})
                if "reader" in result and not reply_received.is_set():
                    reply_received.set()
                    await deliver_reply.wait()
                elif result.get("closed") is True:
                    assert reset_received.is_set()
                    close_received.set()
            elif frame.kind is DataFrameKind.RESET:
                reset_received.set()
            return frame

        monkeypatch.setattr(StdioTransport, "receive", delay_reply)
        async with _virtual_display() as display, _screen_device(binary, tmp_path, display, "stdio") as device:
            session = await device.open_session(required_methods=("computer.open_screen_stream",))
            try:
                with monkeypatch.context() as patch:
                    patch.setattr(device._requester, "_request_timeout", 0.25)
                    with pytest.raises(EIPRequestTimeoutError):
                        async with session.open_screen_stream():
                            pytest.fail("timed out screen context must not attach")
            finally:
                deliver_reply.set()
            await asyncio.wait_for(reply_received.wait(), timeout=3)
            await asyncio.wait_for(close_received.wait(), timeout=3)

            async with session.open_screen_stream() as stream:
                assert (await asyncio.wait_for(anext(stream), timeout=3)).sequence == 1

    asyncio.run(scenario())


def test_http_screen_refresh_survives_short_control_timeout(tmp_path: Path) -> None:
    binary = a13n_envd_binary()

    async def scenario() -> None:
        async with (
            _virtual_display() as display,
            _screen_device(binary, tmp_path, display, "http", http_timeout=1.5) as device,
        ):
            session = await device.open_session(required_methods=("computer.open_screen_stream",))
            async with session.open_screen_stream(max_dimension=256, min_interval_ms=100, diff_skip=True) as stream:
                first = await asyncio.wait_for(anext(stream), timeout=3)
                refreshed = await asyncio.wait_for(anext(stream), timeout=8)
                assert refreshed.sequence == 2 and refreshed.jpeg == first.jpeg
                assert refreshed.captured_at_ms - first.captured_at_ms >= 4900

    asyncio.run(scenario())


def test_http_screen_credit_survives_a_slow_consumer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binary = a13n_envd_binary()
    xsetroot = shutil.which("xsetroot")
    if xsetroot is None:
        pytest.skip("changing the Xvfb desktop background requires xsetroot")

    async def scenario() -> None:
        waiting_for_credit = asyncio.Event()
        first_received = False
        wait = TransferWindow.wait

        async def track_credit_wait(window: TransferWindow, *, drained: bool = False) -> None:
            if first_received and drained and window.pending:
                waiting_for_credit.set()
            await wait(window, drained=drained)

        monkeypatch.setattr(TransferWindow, "wait", track_credit_wait)
        async with (
            _virtual_display() as display,
            _screen_device(binary, tmp_path, display, "http", http_timeout=1.5) as device,
        ):
            session = await device.open_session(required_methods=("computer.open_screen_stream",))
            async with session.open_screen_stream(max_dimension=256, min_interval_ms=100) as stream:
                first = await asyncio.wait_for(anext(stream), timeout=3)
                first_received = True
                change = await asyncio.create_subprocess_exec(xsetroot, "-display", display, "-solid", "red")
                assert await asyncio.wait_for(change.wait(), timeout=3) == 0
                # The next HTTP payload is waiting on the credit held by the consumer.
                await asyncio.wait_for(waiting_for_credit.wait(), timeout=3)
                await asyncio.sleep(2.2)
                second = await asyncio.wait_for(anext(stream), timeout=3)
                assert second.sequence == first.sequence + 1 and second.jpeg != first.jpeg

    asyncio.run(scenario())

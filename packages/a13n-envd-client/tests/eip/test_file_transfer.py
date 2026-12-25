from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any

import pytest
from a13n_envd_client import ControlFrame, EIPDeviceConnection, EIPTransportFrame, RequestCoordinator
from a13n_envd_client.eip.v1 import (
    ContentDigest,
    DataFrame,
    DataFrameKind,
    DataResetStatus,
    DeviceDescriptor,
    EIPLimits,
    EIPPath,
    ExecutionBoundary,
    ExecutionFeatures,
    FileByteRange,
    FileInfo,
    FileKind,
    FileReadCompletion,
    FileReaderCloseParams,
    FileReaderCloseResult,
    FileReaderHandle,
    FileReaderOpenResult,
    FileWriteMode,
    FileWriterAbortParams,
    FileWriterAbortResult,
    FileWriterAbortStatus,
    FileWriterCommitParams,
    FileWriterCommitResult,
    FileWriterHandle,
    FileWriterOpenResult,
    JsonRpcRequest,
    JsonRpcSuccessResponse,
    OperatingSystem,
    OperationReceipt,
    PathStyle,
    ReceiptOutcome,
    ReceiptStage,
    SessionDescriptor,
    SessionLifecyclePolicy,
    SystemInfo,
    decode_model,
    encode_model,
)
from a13n_envd_client.errors import EIPProtocolError, EIPSessionStateError, EIPTransportClosedError
from pydantic import BaseModel

BOUNDARY = ExecutionBoundary.model_validate(
    {
        "sandbox": {"mode": "disabled"},
        "egress": "inherit",
        "privilege_gain_blocked": False,
        "backend": "native",
        "policy_digest": "a" * 64,
    }
)


class FakeTypedTransport:
    max_response_bytes = 2**20
    max_transfer_frame_bytes = 2**20

    def __init__(self) -> None:
        self.outbound: asyncio.Queue[EIPTransportFrame] = asyncio.Queue()
        self.inbound: asyncio.Queue[EIPTransportFrame] = asyncio.Queue()
        self.closed = False

    async def send(self, frame: EIPTransportFrame) -> None:
        if isinstance(frame, ControlFrame):
            request = decode_model(frame.payload, JsonRpcRequest)
            if request.method == "session.close":
                await self.inbound.put(
                    ControlFrame(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": request.id,
                                "eip_session": request.eip_session,
                                "result": {"closed": True},
                            }
                        ).encode()
                    )
                )
                return
        await self.outbound.put(frame)

    async def receive(self) -> EIPTransportFrame:
        return await self.inbound.get()

    async def close(self) -> None:
        self.closed = True

    def set_limits(
        self,
        *,
        max_request_bytes: int,
        max_response_bytes: int,
        max_transfer_frame_bytes: int,
    ) -> None:
        return None


async def next_control(transport: FakeTypedTransport, method: str) -> JsonRpcRequest:
    frame = await transport.outbound.get()
    assert isinstance(frame, ControlFrame)
    request = decode_model(frame.payload, JsonRpcRequest)
    assert request.method == method
    return request


async def respond(
    transport: FakeTypedTransport,
    request: JsonRpcRequest,
    result: BaseModel,
) -> None:
    await transport.inbound.put(
        ControlFrame(
            encode_model(
                JsonRpcSuccessResponse(
                    jsonrpc="2.0",
                    id=request.id,
                    eip_session=request.eip_session,
                    result=json.loads(encode_model(result)),
                )
            )
        )
    )


def decode_params(request: JsonRpcRequest, model_type: type[BaseModel]) -> Any:
    return decode_model(json.dumps(request.params).encode(), model_type)


def descriptor() -> SessionDescriptor:
    return SessionDescriptor(
        boundary=BOUNDARY,
        device_id="device-transfer",
        session_id="ses-transfer",
        generation=1,
        working_directory="/",
        path_style=PathStyle.POSIX,
        system_info=SystemInfo(os=OperatingSystem.LINUX),
        owner_epoch=1,
        lifecycle=SessionLifecyclePolicy(idle_timeout_ms=30_000),
        available_methods=(
            "file.open_reader",
            "file.close_reader",
            "file.open_writer",
            "file.commit_writer",
            "file.abort_writer",
        ),
        limits=EIPLimits(
            max_request_bytes=1024 * 1024,
            max_response_bytes=1024 * 1024,
            max_concurrent_operations=4,
            max_processes=1,
            max_operation_duration_ms=1000,
            max_output_preview_bytes=1,
            max_output_bytes_per_stream=1,
            max_transfer_frame_bytes=128 * 1024,
            max_concurrent_file_transfers=2,
            max_file_transfer_bytes=1024,
            max_file_bytes=1024,
        ),
        execution_features=ExecutionFeatures(
            process_count_limit=False,
            memory_bytes_limit=False,
            cpu_time_limit=False,
            signal_interrupt=False,
            signal_terminate=False,
        ),
    )


def info(path: EIPPath, size: int) -> FileInfo:
    return FileInfo(
        path=path,
        kind=FileKind.FILE,
        size_bytes=size,
        executable=False,
    )


def receipt(operation_id: str) -> OperationReceipt:
    return OperationReceipt(
        operation_id=operation_id,
        method="file.commit_writer",
        device_id="device-transfer",
        session_id="ses-transfer",
        generation=1,
        request_digest="0" * 64,
        stage=ReceiptStage.COMPLETED,
        outcome=ReceiptOutcome.SUCCEEDED,
        observed_at="2026-08-21T00:00:00Z",
    )


def test_high_level_reader_withholds_ack_until_iteration_drains_and_verifies() -> None:
    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        path = EIPPath(path="/source.bin")
        content = b"first-second"

        async def peer() -> None:
            opened = await next_control(transport, "file.open_reader")
            await respond(
                transport,
                opened,
                FileReaderOpenResult(
                    reader=FileReaderHandle("reader-one"),
                    info=info(path, len(content)),
                    expires_at="2026-08-21T01:00:00Z",
                ),
            )
            attach = await transport.outbound.get()
            assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.ATTACHED, handle="reader-one")
            )
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.CHUNK, handle="reader-one", payload=b"first-")
            )
            await transport.inbound.put(
                DataFrame(
                    session_id="ses-transfer",
                    kind=DataFrameKind.CHUNK,
                    handle="reader-one",
                    offset=6,
                    payload=b"second",
                )
            )
            for offset in (6, len(content)):
                credit = await transport.outbound.get()
                assert isinstance(credit, DataFrame) and credit.kind is DataFrameKind.CREDIT
                assert credit.offset == offset
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.END, handle="reader-one", offset=len(content))
            )
            closed = await next_control(transport, "file.close_reader")
            close_params = decode_params(closed, FileReaderCloseParams)
            assert isinstance(close_params, FileReaderCloseParams)
            await respond(
                transport,
                closed,
                FileReaderCloseResult(
                    completion=FileReadCompletion(
                        produced_bytes=len(content),
                        digest=ContentDigest(
                            algorithm="sha256",
                            value=hashlib.sha256(content).hexdigest(),
                        ),
                    )
                ),
            )

        peer_task = asyncio.create_task(peer())
        async with session.open_reader(path) as reader:
            chunks = [chunk async for chunk in reader]
            assert b"".join(chunks) == content
            assert reader.completion.digest.algorithm == "sha256"
        await peer_task
        await session.abort()
        await device.close()

    asyncio.run(scenario())


def test_high_level_reader_rejects_unverified_completion_and_closes_only_session() -> None:
    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        path = EIPPath(path="/source.bin")
        content = b"content"

        async def peer() -> None:
            opened = await next_control(transport, "file.open_reader")
            await respond(
                transport,
                opened,
                FileReaderOpenResult(
                    reader=FileReaderHandle("reader-invalid-completion"),
                    info=info(path, len(content)),
                    expires_at="2026-08-21T01:00:00Z",
                ),
            )
            attach = await transport.outbound.get()
            assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.ATTACHED, handle="reader-invalid-completion")
            )
            await transport.inbound.put(
                DataFrame(
                    session_id="ses-transfer",
                    kind=DataFrameKind.CHUNK,
                    handle="reader-invalid-completion",
                    payload=content,
                )
            )
            credit = await transport.outbound.get()
            assert isinstance(credit, DataFrame) and credit.kind is DataFrameKind.CREDIT
            assert credit.offset == len(content)
            await transport.inbound.put(
                DataFrame(
                    session_id="ses-transfer",
                    kind=DataFrameKind.END,
                    handle="reader-invalid-completion",
                    offset=len(content),
                )
            )
            closed = await next_control(transport, "file.close_reader")
            await respond(
                transport,
                closed,
                FileReaderCloseResult(
                    completion=FileReadCompletion(
                        produced_bytes=len(content),
                        digest=ContentDigest(algorithm="sha256", value="0" * 64),
                    )
                ),
            )

        reader = session.open_reader(path)
        peer_task = asyncio.create_task(peer())
        with pytest.raises(EIPProtocolError, match="digest differs"):
            async with reader:
                _ = [chunk async for chunk in reader]
        await peer_task
        with pytest.raises(EIPSessionStateError, match="not completed successfully"):
            _ = reader.completion
        assert transport.closed is False
        assert session._requester._error is not None
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("byte_range", "reported_size", "payload"),
    [
        (FileByteRange(offset=0, length=0), 1, b"x"),
        (FileByteRange(offset=0, length=3), 4, b"four"),
        (None, 0, b"x"),
    ],
)
def test_high_level_reader_rejects_bytes_beyond_requested_maximum(
    byte_range: FileByteRange | None,
    reported_size: int,
    payload: bytes,
) -> None:
    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        path = EIPPath(path="/source.bin")

        async def peer() -> None:
            opened = await next_control(transport, "file.open_reader")
            await respond(
                transport,
                opened,
                FileReaderOpenResult(
                    reader=FileReaderHandle("reader-excess"),
                    info=info(path, reported_size),
                    expires_at="2026-08-21T01:00:00Z",
                ),
            )
            attach = await transport.outbound.get()
            assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.ATTACHED, handle="reader-excess")
            )
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.CHUNK, handle="reader-excess", payload=payload)
            )

            protocol_reset = await transport.outbound.get()
            assert isinstance(protocol_reset, DataFrame)
            assert protocol_reset.kind is DataFrameKind.RESET
            assert protocol_reset.reset_status is DataResetStatus.PROTOCOL
            await transport.inbound.put(
                DataFrame(
                    session_id="ses-transfer",
                    kind=DataFrameKind.RESET,
                    handle="reader-excess",
                    offset=protocol_reset.offset,
                    reset_status=protocol_reset.reset_status,
                )
            )

        peer_task = asyncio.create_task(peer())
        with pytest.raises(EIPProtocolError, match="requested maximum"):
            async with session.open_reader(path, byte_range=byte_range) as reader:
                await anext(reader)
        await peer_task
        await session.abort()
        await device.close()

    asyncio.run(scenario())


def test_repeated_writer_abandonment_consumes_reset_acknowledgements() -> None:
    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        path = EIPPath(path="/abandoned.bin")

        async def peer() -> None:
            for index in range(6):
                opened = await next_control(transport, "file.open_writer")
                handle = f"writer-{index}"
                await respond(
                    transport,
                    opened,
                    FileWriterOpenResult(
                        writer=FileWriterHandle(handle),
                        max_transfer_bytes=1024,
                        expires_at="2026-08-21T01:00:00Z",
                    ),
                )
                attach = await transport.outbound.get()
                assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
                await transport.inbound.put(
                    DataFrame(session_id="ses-transfer", kind=DataFrameKind.ATTACHED, handle=handle)
                )
                reset = await transport.outbound.get()
                assert isinstance(reset, DataFrame) and reset.kind is DataFrameKind.RESET
                await transport.inbound.put(
                    DataFrame(
                        session_id="ses-transfer",
                        kind=DataFrameKind.RESET,
                        handle=handle,
                        offset=reset.offset,
                        reset_status=reset.reset_status,
                    )
                )
                aborted = await next_control(transport, "file.abort_writer")
                params = decode_params(aborted, FileWriterAbortParams)
                assert isinstance(params, FileWriterAbortParams)
                await respond(
                    transport,
                    aborted,
                    FileWriterAbortResult(status=FileWriterAbortStatus.ABORTED),
                )

        peer_task = asyncio.create_task(peer())
        for _ in range(6):
            async with session.open_writer(path, mode=FileWriteMode.CREATE):
                pass
        await peer_task
        assert not session._requester._retired
        await session.abort()
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("exit_mode", "error"),
    [
        ("normal", None),
        ("cancel", None),
        ("cancel", GeneratorExit()),
        ("cancel", ValueError("consumer failed")),
        ("closed-session", None),
        ("closed-device", None),
    ],
)
def test_reader_abandonment_joins_retirement_or_reports_closed_owner(
    exit_mode: str, error: BaseException | None
) -> None:
    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        session._requester._max_transfers = 1
        path = EIPPath(path="/abandoned.bin")
        for index in range(3):
            reader = session.open_reader(path)
            entered = asyncio.create_task(reader.__aenter__())
            opened = await next_control(transport, "file.open_reader")
            handle = f"reader-{index}"
            await respond(
                transport,
                opened,
                FileReaderOpenResult(
                    reader=FileReaderHandle(handle),
                    info=info(path, 0),
                    expires_at="2026-08-21T01:00:00Z",
                ),
            )
            attach = await transport.outbound.get()
            assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
            await transport.inbound.put(
                DataFrame(
                    session_id="ses-transfer",
                    kind=DataFrameKind.ATTACHED,
                    handle=handle,
                )
            )
            await entered
            if exit_mode.startswith("closed-"):
                if exit_mode == "closed-session":
                    await session.close()
                else:
                    await device.close()
                cleanup = asyncio.create_task(reader.__aexit__(None, None, None))
                # Do not use wait_for: cancellation deliberately shields shared cleanup.
                done, _ = await asyncio.wait({cleanup}, timeout=2)
                assert done, "reader teardown must fail promptly after its owner finished"
                with pytest.raises((EIPSessionStateError, EIPTransportClosedError)):
                    await cleanup
                assert not session._requester._retired
                assert transport.outbound.empty()
                break
            cleanup = asyncio.create_task(reader.__aexit__(type(error) if error is not None else None, error, None))
            reset = await transport.outbound.get()
            assert isinstance(reset, DataFrame) and reset.kind is DataFrameKind.RESET
            if exit_mode == "cancel":
                cleanup.cancel()
                await asyncio.sleep(0)
                cleanup.cancel()
            await asyncio.sleep(0)  # Let teardown reach its retirement wait, not a timed grace period.
            assert not cleanup.done()
            assert handle in session._requester._retired
            assert transport.outbound.empty()
            await transport.inbound.put(reset)
            if exit_mode == "cancel":
                with pytest.raises(asyncio.CancelledError):
                    await cleanup
            else:
                await cleanup
            assert not session._requester._retired
            with pytest.raises(EIPSessionStateError, match="not completed"):
                _ = reader.completion
        await session.abort()
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", [asyncio.CancelledError, OSError])
def test_cleanup_failure_does_not_replace_the_consumer_error(failure: type[BaseException]) -> None:
    from a13n_envd_client.file_transfer import _ignore_cleanup_failure

    async def cleanup() -> None:
        raise failure

    async def scenario() -> None:
        try:
            raise ValueError("consumer failed")
        finally:
            await _ignore_cleanup_failure(cleanup())

    with pytest.raises(ValueError, match="consumer failed"):
        asyncio.run(scenario())


def test_queued_peer_reader_reset_does_not_consume_retired_capacity() -> None:
    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        path = EIPPath(path="/reset.bin")
        reset_delivered = [asyncio.Event() for _ in range(6)]

        async def peer() -> None:
            for index, delivered in enumerate(reset_delivered):
                opened = await next_control(transport, "file.open_reader")
                handle = f"reader-reset-{index}"
                await respond(
                    transport,
                    opened,
                    FileReaderOpenResult(
                        reader=FileReaderHandle(handle),
                        info=info(path, 0),
                        expires_at="2026-08-21T01:00:00Z",
                    ),
                )
                attach = await transport.outbound.get()
                assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
                await transport.inbound.put(
                    DataFrame(session_id="ses-transfer", kind=DataFrameKind.ATTACHED, handle=handle)
                )
                await transport.inbound.put(
                    DataFrame(
                        session_id="ses-transfer",
                        kind=DataFrameKind.RESET,
                        handle=handle,
                        reset_status=DataResetStatus.SOURCE,
                    )
                )
                while not session._requester._transfers[handle].peer_reset_received:
                    await asyncio.sleep(0)
                delivered.set()

        peer_task = asyncio.create_task(peer())
        for delivered in reset_delivered:
            async with session.open_reader(path):
                await delivered.wait()
        await peer_task
        assert not session._requester._retired
        await session.abort()
        await device.close()

    asyncio.run(scenario())


def test_high_level_writer_frames_chunks_and_commits_local_digest() -> None:
    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        path = EIPPath(path="/target.bin")
        content = b"uploaded-content"

        async def peer() -> None:
            opened = await next_control(transport, "file.open_writer")
            await respond(
                transport,
                opened,
                FileWriterOpenResult(
                    writer=FileWriterHandle("writer-one"),
                    max_transfer_bytes=1024,
                    expires_at="2026-08-21T01:00:00Z",
                ),
            )
            attach = await transport.outbound.get()
            assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.ATTACHED, handle="writer-one")
            )

            received = bytearray()
            while True:
                frame = await transport.outbound.get()
                assert isinstance(frame, DataFrame)
                if frame.kind is DataFrameKind.END:
                    assert frame.offset == len(received)
                    await transport.inbound.put(
                        DataFrame(
                            session_id="ses-transfer",
                            kind=DataFrameKind.END_ACK,
                            handle="writer-one",
                            offset=len(received),
                        )
                    )
                    break
                assert frame.kind is DataFrameKind.CHUNK
                assert frame.offset == len(received)
                received.extend(frame.payload)
                await transport.inbound.put(
                    DataFrame(
                        session_id="ses-transfer", kind=DataFrameKind.CREDIT, handle="writer-one", offset=len(received)
                    )
                )
            assert bytes(received) == content

            committed = await next_control(transport, "file.commit_writer")
            params = decode_params(committed, FileWriterCommitParams)
            assert isinstance(params, FileWriterCommitParams)
            assert params.transferred_bytes == len(content)
            assert params.transfer_digest.value == hashlib.sha256(content).hexdigest()
            await respond(
                transport,
                committed,
                FileWriterCommitResult(
                    info=info(path, len(content)),
                    transferred_bytes=len(content),
                    transfer_digest=params.transfer_digest,
                    receipt=receipt(params.context.operation_id),
                ),
            )

        peer_task = asyncio.create_task(peer())
        async with session.open_writer(path, mode=FileWriteMode.CREATE) as writer:
            await writer.write(content)
            result = await writer.commit()
            assert result.transferred_bytes == len(content)
        await peer_task
        await session.abort()
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("method", ["computer.observe", "computer.zoom"])
@pytest.mark.parametrize("size_delta", [0, 1])
def test_computer_observation_uses_verified_raw_transfer(size_delta: int, method: str) -> None:
    from a13n_envd_client.eip.v1 import (
        ComputerObservation,
        ComputerObserveResult,
        ComputerRegion,
        ComputerZoomImage,
        ComputerZoomResult,
    )

    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        description = descriptor().model_copy(update={"available_methods": (method, "computer.close_observation")})
        session = connection._bind(description)
        session._ready = True
        content = b"immutable-image"

        region = ComputerRegion(left=100, top=100, right=400, bottom=300)

        def open_image():
            return (
                session.observe_computer()
                if method == "computer.observe"
                else session.zoom_computer(observation_id="obs-one", region=region)
            )

        async def peer() -> None:
            opened = await next_control(transport, method)
            await respond(
                transport,
                opened,
                ComputerObserveResult(
                    reader=FileReaderHandle("screen-one"),
                    size_bytes=len(content) + size_delta,
                    observation=ComputerObservation(
                        observation_id="obs-one",
                        target_id="display-1",
                        width=800,
                        height=600,
                        mime_type="image/jpeg",
                        captured_at="2026-08-21T00:00:00Z",
                    ),
                    expires_at="2026-08-21T01:00:00Z",
                )
                if method == "computer.observe"
                else ComputerZoomResult(
                    reader=FileReaderHandle("screen-one"),
                    size_bytes=len(content) + size_delta,
                    image=ComputerZoomImage(
                        source_observation_id="obs-one",
                        target_id="display-1",
                        source_width=800,
                        source_height=600,
                        region=region,
                        image_width=900,
                        image_height=600,
                        mime_type="image/jpeg",
                        captured_at="2026-08-21T00:00:00Z",
                    ),
                    expires_at="2026-08-21T01:00:00Z",
                ),
            )
            attach = await transport.outbound.get()
            assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
            for kind, payload in ((DataFrameKind.ATTACHED, b""), (DataFrameKind.CHUNK, content)):
                await transport.inbound.put(
                    DataFrame(session_id="ses-transfer", kind=kind, handle="screen-one", payload=payload)
                )
            credit = await transport.outbound.get()
            assert isinstance(credit, DataFrame) and credit.kind is DataFrameKind.CREDIT
            assert credit.offset == len(content)
            await transport.inbound.put(
                DataFrame(session_id="ses-transfer", kind=DataFrameKind.END, handle="screen-one", offset=len(content))
            )
            closed = await next_control(transport, "computer.close_observation")
            assert closed.params["reader"] == "screen-one"
            await respond(
                transport,
                closed,
                FileReaderCloseResult(
                    completion=FileReadCompletion(
                        produced_bytes=len(content),
                        digest=ContentDigest(algorithm="sha256", value=hashlib.sha256(content).hexdigest()),
                    )
                ),
            )

        peer_task = asyncio.create_task(peer())
        try:
            if size_delta:
                with pytest.raises(EIPProtocolError, match="immutable size"):
                    async with open_image() as reader:
                        _ = [chunk async for chunk in reader]
            else:
                async with open_image() as reader:
                    assert b"".join([chunk async for chunk in reader]) == content
                    if method == "computer.observe":
                        assert reader.opened.observation.observation_id == "obs-one"
                    else:
                        assert reader.opened.image.source_observation_id == "obs-one"
                    assert reader.completion.produced_bytes == len(content)
            await peer_task
        finally:
            await session.abort()
            await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("method", ["file.open_reader", "computer.observe", "computer.zoom"])
def test_reader_cancel_during_acquisition_retires_late_handle(method: str) -> None:
    from a13n_envd_client.eip.v1 import (
        ComputerObservation,
        ComputerObserveResult,
        ComputerRegion,
        ComputerZoomImage,
        ComputerZoomResult,
    )

    async def scenario() -> None:
        transport = FakeTypedTransport()
        device = RequestCoordinator(transport, request_timeout=1)
        connection = EIPDeviceConnection(
            device,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        description = descriptor().model_copy(update={"available_methods": (method, "computer.close_observation")})
        session = connection._bind(description)
        session._ready = True
        session._requester._max_transfers = 1
        region = ComputerRegion(left=0, top=0, right=100, bottom=50)
        path = EIPPath(path="/cancelled.bin")
        try:
            for index in range(3):
                if method == "computer.zoom":
                    reader = session.zoom_computer(observation_id="obs-one", region=region)
                elif method == "computer.observe":
                    reader = session.observe_computer()
                else:
                    reader = session.open_reader(path)
                entering = asyncio.create_task(reader.__aenter__())
                request = await next_control(transport, method)
                entering.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(entering, 1)
                handle = f"late-reader-{index}"
                common = {"reader": FileReaderHandle(handle), "expires_at": "2026-08-21T01:00:00Z"}
                if method == "computer.zoom":
                    opened = ComputerZoomResult(
                        **common,
                        size_bytes=1,
                        image=ComputerZoomImage(
                            source_observation_id="obs-one",
                            target_id="display-1",
                            source_width=800,
                            source_height=600,
                            region=region,
                            image_width=200,
                            image_height=100,
                            mime_type="image/jpeg",
                            captured_at="2026-08-21T00:00:00Z",
                        ),
                    )
                elif method == "computer.observe":
                    opened = ComputerObserveResult(
                        **common,
                        size_bytes=1,
                        observation=ComputerObservation(
                            observation_id="obs-one",
                            target_id="display-1",
                            width=800,
                            height=600,
                            mime_type="image/jpeg",
                            captured_at="2026-08-21T00:00:00Z",
                        ),
                    )
                else:
                    opened = FileReaderOpenResult(**common, info=info(path, 1))
                await respond(transport, request, opened)
                reset = await asyncio.wait_for(transport.outbound.get(), 2)
                assert isinstance(reset, DataFrame) and reset.kind is DataFrameKind.RESET
                assert reset.handle == handle and reset.reset_status is DataResetStatus.CANCELLED
                await transport.inbound.put(reset)
                if method == "file.open_reader":
                    close = await asyncio.wait_for(next_control(transport, "file.close_reader"), 1)
                    assert close.params["reader"] == handle
                    # RESET, not close_reader, settles a reader that has not delivered END.
                    await transport.inbound.put(
                        ControlFrame(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": close.id,
                                    "eip_session": close.eip_session,
                                    "error": {
                                        "code": -32603,
                                        "message": "reader was reset",
                                        "data": {
                                            "error_type": "internal_error",
                                            "retry_hint": "never",
                                            "dispatch_stage": "unknown",
                                        },
                                    },
                                }
                            ).encode()
                        )
                    )
                async with asyncio.timeout(1):
                    while session._requester._retired:
                        await asyncio.sleep(0)
                assert not transport.closed
                assert transport.outbound.empty()
        finally:
            await session.abort()
            await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("writing", [False, True])
@pytest.mark.parametrize("claimed", [False, True])
def test_transfer_open_cancellation_does_not_wait_for_a_missing_reply(writing, claimed, monkeypatch):
    from a13n_envd_client import requester

    monkeypatch.setattr(requester, "TRANSFER_TEARDOWN_TIMEOUT", 0.1)

    async def scenario():
        transport = FakeTypedTransport()
        coordinator = RequestCoordinator(transport, request_timeout=None)
        connection = EIPDeviceConnection(
            coordinator,
            DeviceDescriptor(
                boundary=BOUNDARY,
                device_id="device-transfer",
                generation=1,
                path_style="posix",
                default_working_directory="/",
                directory_discovery=True,
                limits=descriptor().limits,
                lifecycle=descriptor().lifecycle,
            ),
            max_in_flight=4,
        )
        session = connection._bind(descriptor())
        session._ready = True
        path = EIPPath(path="/missing-reply")
        transfer = session.open_writer(path, mode=FileWriteMode.CREATE) if writing else session.open_reader(path)
        entry = asyncio.create_task(transfer.__aenter__())
        try:
            opened = await asyncio.wait_for(
                next_control(transport, "file.open_writer" if writing else "file.open_reader"), 1
            )
            if claimed:
                handle = "claimed-transfer"
                result = (
                    FileWriterOpenResult(
                        writer=FileWriterHandle(handle),
                        max_transfer_bytes=1024,
                        expires_at="2026-08-21T01:00:00Z",
                    )
                    if writing
                    else FileReaderOpenResult(
                        reader=FileReaderHandle(handle), info=info(path, 0), expires_at="2026-08-21T01:00:00Z"
                    )
                )
                await respond(transport, opened, result)
                attach = await asyncio.wait_for(transport.outbound.get(), 1)
                assert isinstance(attach, DataFrame) and attach.kind is DataFrameKind.ATTACH
            entry.cancel()
            if claimed:
                reset = await asyncio.wait_for(transport.outbound.get(), 1)
                assert isinstance(reset, DataFrame) and reset.kind is DataFrameKind.RESET
                await transport.inbound.put(reset)
                if writing:
                    # The body is retired, but the control acknowledgement never arrives.
                    await asyncio.wait_for(next_control(transport, "file.abort_writer"), 1)
            done, _ = await asyncio.wait({entry}, timeout=1)
            assert entry in done
            with pytest.raises(asyncio.CancelledError):
                await entry
            assert not session._requester._transfers
            assert not session._requester._retired
            assert transport.outbound.empty() and not transport.closed
        finally:
            # Resolve the coordinator first so the fixture cleans up even if entry is stuck.
            await coordinator.close()
            await asyncio.gather(entry, return_exceptions=True)

    asyncio.run(scenario())

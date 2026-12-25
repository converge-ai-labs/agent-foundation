"""Adapter failures remain Environment errors before native transfer dispatch."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from a13n_envd_client import AcceptedWebSocketTransport, EIPDeviceConnection, EIPSession, RequestCoordinator
from a13n_envd_client.eip import v1 as eip
from a13n_envd_client.errors import EIPRequestTimeoutError, EIPSessionStateError
from a13n_envd_client.websocket import WebSocketConnection
from a13n_harness.environment._streams import read_bounded_bytes
from a13n_harness.environment.files import FileWriteResult
from a13n_harness.environment.models import EnvironmentError, EnvironmentOperationReceipt
from a13n_harness.providers.environment.eip.files import EIPFileOperator

pytestmark = pytest.mark.anyio


def operator(*, methods=(), failure=None):
    session = SimpleNamespace(
        descriptor=SimpleNamespace(
            path_style=eip.PathStyle.POSIX,
            working_directory="/",
            available_methods=methods,
        ),
        max_request_bytes=16 * 1024 * 1024,
        open_reader=Mock(side_effect=failure),
        open_writer=Mock(side_effect=failure),
    )
    return EIPFileOperator(session=session, environment_id="env", execution_id="workspace", generation="1"), session


def test_invalid_wire_paths_become_environment_errors():
    files, _ = operator()
    for path in ("/../outside", "/a/../../outside", "/a//b", "/a/./b", "/a/"):
        with pytest.raises(EnvironmentError) as error:
            files.to_eip_path(path)
        assert error.value.code == "environment_request_invalid"


async def forbidden_upload():
    raise AssertionError("Rejected transfer consumed input")
    yield b"never"


async def invoke_transfer(files, action):
    if action == "read":
        return await files.read_bytes("/file")
    if action == "read-stream":
        return [chunk async for chunk in files.read_bytes_stream("/file")]
    return await files.write_bytes_stream("/file", forbidden_upload(), mode="create")


async def test_unadvertised_transfers_fail_before_native_dispatch():
    files, session = operator()
    for action in ("read", "read-stream", "write"):
        with pytest.raises(EnvironmentError) as error:
            await invoke_transfer(files, action)
        assert error.value.code == "environment_unsupported"
    session.open_reader.assert_not_called()
    session.open_writer.assert_not_called()


async def test_closed_and_cancelled_transfer_setup_preserve_semantics():
    for action in ("read", "read-stream", "write"):
        closed_files, _ = operator(
            methods=("file.open_reader", "file.open_writer"), failure=EIPSessionStateError("closed")
        )
        with pytest.raises(EnvironmentError) as error:
            await invoke_transfer(closed_files, action)
        assert error.value.code == "environment_unavailable"

        cancelled_files, _ = operator(
            methods=("file.open_reader", "file.open_writer"), failure=asyncio.CancelledError()
        )
        with pytest.raises(asyncio.CancelledError):
            await invoke_transfer(cancelled_files, action)


async def test_bounded_overflow_closes_eip_reader_without_masking_the_result():
    files, session = operator(methods=("file.open_reader",))
    reader = MagicMock()
    reader.__aiter__.return_value = [b"ab", b"cd"]
    session.open_reader.return_value = reader
    assert await read_bounded_bytes(files, "/file", 3) is None
    reader.__aexit__.assert_awaited_once()


async def test_large_text_append_uses_daemon_text_validation_not_binary_append():
    files, session = operator(methods=("file.write_text", "file.open_writer"))
    rejected = EnvironmentError("Invalid text prefix", code="environment_unsupported")
    session.client = SimpleNamespace(file_write_text=AsyncMock(side_effect=rejected))
    with pytest.raises(EnvironmentError) as caught:
        await files.write_text("/file", "x" * (1024 * 1024), mode="append")
    assert caught.value is rejected
    session.client.file_write_text.assert_awaited_once()
    session.open_writer.assert_not_called()


async def test_text_read_budget_validation_and_forwarding():
    files, session = operator()
    session.client = SimpleNamespace(file_read_text=AsyncMock())
    for maximum in (0, -1):
        with pytest.raises(EnvironmentError) as error:
            await files.read_text("/file", max_bytes=maximum)
        assert error.value.code == "environment_request_invalid"
    session.client.file_read_text.assert_not_called()

    observed = SimpleNamespace(
        info=SimpleNamespace(path=eip.EIPPath(path="/file")),
        text="中文\n",
        line_offset=2,
        lines_read=1,
        has_more=True,
        truncated_lines=(3,),
    )
    for maximum in (None, 512):
        session.client = SimpleNamespace(file_read_text=AsyncMock(return_value=observed))
        result = await files.read_text("/file", line_offset=2, line_limit=1000, max_bytes=maximum)
        params = session.client.file_read_text.call_args.args[0]
        assert params.text_byte_limit == maximum
        assert params.line_offset == 2 and params.line_limit == 1000
        assert result.text == observed.text
        assert result.lines_read == 1 and result.has_more
        assert result.truncated_lines == (3,)


async def test_closed_session_control_setup_is_converted():
    class ClosedSession:
        descriptor = SimpleNamespace(path_style=eip.PathStyle.POSIX, working_directory="/", available_methods=())

        @property
        def client(self):
            raise EIPSessionStateError("closed")

    files = EIPFileOperator(session=ClosedSession(), environment_id="env", execution_id="workspace", generation="1")
    for op in (
        lambda: files.read_text("/file"),
        lambda: files.stat("/file"),
        lambda: files.write_text("/file", "replacement", mode="replace"),
    ):
        with pytest.raises(EnvironmentError) as error:
            await op()
        assert error.value.code == "environment_unavailable"


@pytest.mark.parametrize(
    ("unit", "count", "request_limit", "mode"),
    [
        ("x", 2 * 1024 * 1024 + 1, 16 * 1024 * 1024, "replace"),
        ('"\\\n\x01', 400, 8192, "replace"),
        ("中", 1400, 8192, "create"),
        ("x", 16 * 1024 * 1024, 16 * 1024 * 1024, "create"),
        pytest.param("x", 128 * 1024, 65_536, "replace", id="accepted-websocket"),
    ],
)
async def test_large_text_writes_select_streaming_before_dispatch(monkeypatch, unit, count, request_limit, mode):
    methods = ("file.write_text", "file.open_writer")
    if request_limit == 65_536:
        # Leave daemon limits large: the real client must discover the carrier's smaller local ceiling.
        carrier = Mock(spec=WebSocketConnection, subprotocol="eip.v1")
        transport = AcceptedWebSocketTransport(carrier, max_request_bytes=request_limit)
        coordinator = RequestCoordinator(transport)
        limits = eip.EIPLimits.model_construct(
            max_request_bytes=16 * 1024 * 1024,
            max_response_bytes=16 * 1024 * 1024,
            max_transfer_frame_bytes=1024 * 1024,
        )
        coordinator.configure_limits(limits)
        device = EIPDeviceConnection(coordinator, eip.DeviceDescriptor.model_construct(limits=limits), max_in_flight=1)
        descriptor = eip.SessionDescriptor.model_construct(
            limits=limits, available_methods=methods, path_style=eip.PathStyle.POSIX, working_directory="/"
        )
        session = EIPSession(device, Mock(effective_limits=coordinator.effective_limits), descriptor)
        assert session.max_request_bytes == 65_536
        files = EIPFileOperator(session=session, environment_id="env", execution_id="workspace", generation="1")
        no_inline = carrier.send
    else:
        files, session = operator(methods=methods)
        session.max_request_bytes = request_limit
        session.client = SimpleNamespace(file_write_text=AsyncMock())
        no_inline = session.client.file_write_text
    text = unit * count
    expected = text.encode()

    async def upload(path, stream, *, mode):
        chunks = [chunk async for chunk in stream]
        assert all(len(chunk) <= 65_536 for chunk in chunks)
        assert b"".join(chunks) == expected
        return FileWriteResult(
            path=path,
            bytes_written=len(expected),
            receipt=EnvironmentOperationReceipt(
                execution_id="workspace",
                observed_generation="1",
                operation_id="write",
                stage="completed",
                outcome="succeeded",
            ),
        )

    writer = AsyncMock(side_effect=upload)
    monkeypatch.setattr(files, "write_bytes_stream", writer)
    result = await files.write_text("/file", text, mode=mode)
    assert result.bytes_written == len(expected)
    writer.assert_awaited_once()
    assert writer.call_args.kwargs == {"mode": mode}
    no_inline.assert_not_called()


async def test_inline_text_timeout_does_not_retry_as_a_stream():
    files, session = operator(methods=("file.write_text", "file.open_writer"))
    session.client = SimpleNamespace(
        file_write_text=AsyncMock(side_effect=EIPRequestTimeoutError("uncertain", dispatched=True)),
    )
    with pytest.raises(EnvironmentError):
        await files.write_text("/file", "small replacement", mode="replace")
    session.client.file_write_text.assert_awaited_once()
    session.open_writer.assert_not_called()


def discovery_fragment(text="中文\n", *, part=None, offset=0, path="/skills/a/SKILL.md"):
    import hashlib

    return eip.FileDocumentText(
        kind="text",
        prefix=eip.FileReadTextResult(
            info=eip.FileInfo(path=eip.EIPPath(path=path), kind=eip.FileKind.FILE, size_bytes=len(text.encode())),
            text=text if part is None else part,
            line_offset=0,
            lines_read=1,
            has_more=False,
        ),
        text_byte_offset=offset,
        prefix_byte_length=len(text.encode()),
        prefix_digest=eip.ContentDigest(algorithm="sha256", value=hashlib.sha256(text.encode()).hexdigest()),
    )


def discovery_operator(pages):
    files, session = operator(methods=("file.discover_documents",))
    session.max_response_bytes = 8192
    session.descriptor.limits = SimpleNamespace(max_response_bytes=16384)
    session.client = SimpleNamespace(file_discover_documents=AsyncMock(side_effect=pages))
    return files, session


async def test_document_discovery_assembles_contiguous_utf8_prefix_without_extra_calls():
    from a13n_harness.environment.files import FileDocumentRequest, FileDocumentText

    position = eip.FileDiscoveryPosition(candidate_offset=1, text_byte_offset=3)
    pages = [
        eip.FileDiscoverDocumentsResult(
            documents=(discovery_fragment(part="中"),),
            next_position=position,
            entries_exceeded=False,
            omitted_unrepresentable_entries=0,
        ),
        eip.FileDiscoverDocumentsResult(
            documents=(discovery_fragment(part="文\n", offset=3),),
            entries_exceeded=False,
            omitted_unrepresentable_entries=0,
        ),
    ]
    files, session = discovery_operator(pages)
    session.max_response_bytes = 4096
    values = [item async for item in files.discover_documents(FileDocumentRequest(root="/skills", basename="SKILL.md"))]
    assert len(values) == 1 and isinstance(values[0], FileDocumentText)
    assert values[0].prefix.text == "中文\n" and values[0].info.kind == "file"
    calls = session.client.file_discover_documents.call_args_list
    assert len(calls) == 2 and calls[1].args[0].position == position
    assert all(call.args[0].result_byte_limit == 3072 for call in calls)


async def test_document_discovery_rejects_inconsistent_fragments():
    from a13n_harness.environment.files import FileDocumentRequest

    for damage in ("offset", "digest", "metadata", "unfinished", "nonprogress", "outside", "empty"):
        first = discovery_fragment(part="中")
        second = discovery_fragment(part="文\n", offset=3)
        position = eip.FileDiscoveryPosition(candidate_offset=1, text_byte_offset=3)
        if damage == "offset":
            second = second.model_copy(update={"text_byte_offset": 2})
        elif damage == "digest":
            second = second.model_copy(update={"prefix_digest": eip.ContentDigest(algorithm="sha256", value="0" * 64)})
        elif damage == "metadata":
            second = second.model_copy(update={"prefix": second.prefix.model_copy(update={"has_more": True})})
        elif damage == "nonprogress":
            position = eip.FileDiscoveryPosition(candidate_offset=0, text_byte_offset=0)
        elif damage == "outside":
            first = discovery_fragment(path="/elsewhere/a/SKILL.md")
        elif damage == "empty":
            first = discovery_fragment(part="")
        pages = [
            eip.FileDiscoverDocumentsResult(
                documents=(first,),
                next_position=position if damage != "unfinished" else None,
                entries_exceeded=False,
                omitted_unrepresentable_entries=0,
            ),
            eip.FileDiscoverDocumentsResult(
                documents=(second,), entries_exceeded=False, omitted_unrepresentable_entries=0
            ),
        ]
        files, _ = discovery_operator(pages)
        with pytest.raises(EnvironmentError) as error:
            _ = [
                item
                async for item in files.discover_documents(FileDocumentRequest(root="/skills", basename="SKILL.md"))
            ]
        assert error.value.code in {"environment_provider_failure", "environment_conflict"}


async def test_document_discovery_incomplete_roots_raise():
    from a13n_harness.environment.files import FileDocumentRequest

    for exceeded, omitted, code in ((True, 0, "environment_too_large"), (False, 1, "environment_unsupported")):
        files, _ = discovery_operator(
            [eip.FileDiscoverDocumentsResult(entries_exceeded=exceeded, omitted_unrepresentable_entries=omitted)]
        )
        with pytest.raises(EnvironmentError) as error:
            _ = [
                item
                async for item in files.discover_documents(FileDocumentRequest(root="/skills", basename="SKILL.md"))
            ]
        assert error.value.code == code

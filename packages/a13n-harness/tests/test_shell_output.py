"""Final Shell output is paged before release and saved only as Run temporary text."""

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest
from a13n_harness import RunBindings
from a13n_harness.environment.commands import ProcessStreamRead
from a13n_harness.environment.retention import (
    EnvironmentOutputCapture,
    EnvironmentOutputSegment,
)
from a13n_harness.tool_execution import ToolExecutionRuntime
from a13n_harness.toolsets import shell_output
from a13n_harness.toolsets.process_manager import _ProcessController
from a13n_harness.toolsets.shell_output import _RedactedText, offload_stream

from .test_runtime_shell import bindings, executable, source

pytestmark = pytest.mark.anyio


def test_streamed_utf8_and_bearer_redaction_at_every_boundary():
    text = "你好\nBearer abc.def-~+/=\nXBearer visible\nBearer \tsecret! end Bearer"
    data = text.encode()
    expected = "你好\nBearer [REDACTED]\nXBearer visible\nBearer \t[REDACTED]! end Bearer".encode()
    for size in range(1, len(data) + 1):
        redactor = _RedactedText()
        chunks = [redactor.feed(data[start : start + size]) for start in range(0, len(data), size)]
        chunks.append(redactor.feed(b"", final=True))
        assert b"".join(chunks) == expected, size
    redactor = _RedactedText()
    assert redactor.feed(b"Bearer " + b"x" * 65536) == b"Bearer [REDACTED]"
    assert redactor.feed(b"x" * 65536) == b""
    assert redactor.feed(b"!", final=True) == b"!"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell fixture")
@pytest.mark.parametrize("padding", [80000])
async def test_shell_redacts_bearer_in_inline_preview_and_saved_text(tmp_path, monkeypatch, padding):
    original = _ProcessController._retire
    expected = b"Bearer [REDACTED]!" + b"x" * padding

    async def retire(controller, entry):
        files = list(tmp_path.rglob("tool-result-*.txt"))
        if padding:
            assert len(files) == 1
            assert files[0].read_bytes() == expected
        else:
            assert files == []
        await original(controller, entry)

    monkeypatch.setattr(_ProcessController, "_retire", retire)
    command = f"printf 'Bearer abc.def-~+/=!'; LC_ALL=C head -c {padding} /dev/zero | LC_ALL=C tr '\\0' x"
    results = []
    await executable([("shell_exec", {"command": command})], results, mode="inline", wait_seconds=15).run(
        "capture", environment=source(tmp_path), bindings=bindings(None)
    )
    assert results[0]["stdout"]["text"].startswith("Bearer [REDACTED]!")
    assert "abc.def" not in json.dumps(results)
    assert not list(tmp_path.rglob("tool-result-*.txt"))


def page(data, offset, total, *, complete=True):
    return ProcessStreamRead(
        chunks=(EnvironmentOutputSegment(start_offset=offset, data=data),) if data else (),
        next_cursor=None,
        capture=EnvironmentOutputCapture(
            kind="inline",
            inline=data,
            captured_bytes=total,
            available_end=total,
            producer_complete=True,
            content_complete=complete,
        ),
    )


@pytest.mark.parametrize("outcome", ["complete", "limit", "cancel"])
async def test_stream_offload_reports_actual_coverage(monkeypatch, outcome):
    monkeypatch.setattr(shell_output, "SHELL_OUTPUT_BYTES", 24 if outcome == "limit" else 100)
    data = b"a" * 20 + b"TAIL"
    written = bytearray()
    offsets = []

    async def write(chunks):
        async for chunk in chunks:
            written.extend(chunk)
            if outcome == "write":
                return None
        return "/tmp/log.txt"

    async def read(offset):
        offsets.append(offset)
        if outcome == "read":
            raise OSError("read unavailable")
        if outcome == "cancel":
            raise asyncio.CancelledError
        return page(
            b"" if outcome == "empty" else data[offset : offset + 10],
            offset,
            len(data) + (1 if outcome == "limit" else 0),
            complete=outcome != "provider",
        )

    initial = page(data[:10], 0, len(data) + (1 if outcome == "limit" else 0))
    context = None if outcome == "absent" else SimpleNamespace(_spill_shell_output=write)
    if outcome == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await offload_stream(context, initial, read)
        return
    saved = await offload_stream(context, initial, read)
    expected = {
        "complete": None,
        "limit": "output_limit",
        "provider": "provider_incomplete",
        "read": "read_failed",
        "empty": "source_gap",
        "write": "write_unavailable",
        "absent": "write_unavailable",
    }
    assert saved["reason"] == expected[outcome]
    assert saved["content_complete"] is (outcome == "complete")
    if outcome in {"write", "absent"}:
        assert saved["path"] is None and saved["bytes"] == 0
        if outcome == "absent":
            assert written == b"" and offsets == []
    else:
        assert saved["path"] == "/tmp/log.txt"
        assert saved["bytes"] == len(written)
        assert written == (data[:10] if outcome in {"read", "empty"} else data)
    assert offsets == sorted(set(offsets))


@pytest.mark.parametrize("complete", [False])
async def test_offload_at_provider_clamped_limit(monkeypatch, complete):
    monkeypatch.setattr(shell_output, "SHELL_OUTPUT_BYTES", 24)
    written = bytearray()

    async def write(chunks):
        async for chunk in chunks:
            written.extend(chunk)
        return "/tmp/clamped.txt"

    async def read(offset):
        pytest.fail(f"Unexpected read past closed capture: {offset}")

    saved = await offload_stream(
        SimpleNamespace(_spill_shell_output=write), page(b"x" * 24, 0, 24, complete=complete), read
    )
    assert saved["content_complete"] is complete
    assert saved["reason"] == (None if complete else "output_limit")
    assert saved["bytes"] == len(written) == 24


def test_shell_output_directory_requires_canonical_path():
    for directory in ("relative", "/tmp/../logs", "/tmp/"):
        with pytest.raises(ValueError, match="shell_output_directory"):
            RunBindings.embedded(shell_output_directory=directory)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell fixture")
@pytest.mark.parametrize(("owned", "sink"), [(True, "explicit")])
async def test_large_shell_saves_both_tails_before_release_and_run_cleanup(tmp_path, monkeypatch, owned, sink):
    original = _ProcessController._retire
    observed = []
    size = 1_050_000

    async def retire(controller, entry):
        files = sorted(tmp_path.rglob("tool-result-*.txt"))
        if sink == "unavailable":
            assert files == []
        else:
            assert len(files) == 2
            contents = [path.read_bytes() for path in files]
            assert contents == [b"o" * size + b"OUT-TAIL", b"e" * size + b"ERR-TAIL"]
        observed.append(True)
        await original(controller, entry)

    monkeypatch.setattr(_ProcessController, "_retire", retire)
    command = (
        f"LC_ALL=C head -c {size} /dev/zero | LC_ALL=C tr '\\0' o; printf OUT-TAIL; "
        f"(LC_ALL=C head -c {size} /dev/zero | LC_ALL=C tr '\\0' e; printf ERR-TAIL) >&2"
    )
    runtime = ToolExecutionRuntime() if owned else None
    results = []
    options = (
        {}
        if sink == "default"
        else {"shell_output_directory": "/environment/workspace/logs" if sink == "explicit" else "/missing/logs"}
    )
    try:
        run = await executable([("shell_exec", {"command": command})], results, mode="inline", wait_seconds=15).run(
            "capture", environment=source(tmp_path), bindings=bindings(runtime, **options)
        )
        result = results[0]
        assert result["status"]["exit_code"] == 0, result
        assert observed
        assert len(json.dumps(result)) < 20000
        for name in ("stdout", "stderr"):
            stream = result[name]
            assert not stream["content_complete"]
            saved = stream["offload"]
            if sink == "unavailable":
                assert saved["path"] is None
                assert saved["reason"] == "write_unavailable"
            else:
                assert saved["content_complete"], saved
                assert saved["bytes"] == size + 8
                assert saved["path"].startswith(
                    "/environment/workspace/" + ("logs/" if sink == "explicit" else ".a13n/tmp/tool-results/")
                )
        assert not list(tmp_path.rglob("tool-result-*.txt"))
        if runtime is not None:
            records = await runtime.summarize(run.thread_id)
            stored = await runtime.wait(run.thread_id, records[0].execution_id)
            assert stored.artifacts == ()
    finally:
        if runtime is not None:
            await runtime.close()

"""Count E2B dispatches through the real adapter and helper with a local SDK double."""

import asyncio
import json
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.providers.environment._guest_files import GuestFiles
from a13n_harness.providers.environment.e2b.commands import GuestCommands
from a13n_harness.providers.environment.e2b.configuration import E2BEnvironmentConfiguration

from ._guest_worker import run_guest_helper

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform == "win32", reason="Guest helpers execute on POSIX sandboxes"),
]


class Reader:
    def __init__(self, path, chunk_size=65536):
        self.path = path
        self.chunk_size = chunk_size
        self.closed = False
        self.consumed = 0
        self.started = asyncio.Event()
        self.block = False
        self.failure = None

    async def __aenter__(self):
        self.source = self.path.open("rb")
        return self

    async def __aexit__(self, *args):
        self.source.close()
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.consumed:
            if self.failure:
                raise self.failure
            if self.block:
                self.started.set()
                await asyncio.Event().wait()
        chunk = self.source.read(self.chunk_size)
        if not chunk:
            raise StopAsyncIteration
        self.consumed += len(chunk)
        return chunk


@pytest.fixture
def guest(tmp_path):
    actions = []
    reader = Reader(tmp_path / "file")

    async def run(command, **kwargs):
        argv = shlex.split(command)
        actions.append(json.loads(argv[-1])["action"])
        stdout = await run_guest_helper(argv, kwargs.get("timeout", 30))
        return SimpleNamespace(stdout=stdout)

    async def read(path, **kwargs):
        assert Path(path) == reader.path
        assert kwargs["format"] == "stream"
        return reader

    async def write(path, source, **kwargs):
        Path(path).write_bytes(source.read())

    sandbox = SimpleNamespace(
        commands=SimpleNamespace(run=AsyncMock(side_effect=run)),
        files=SimpleNamespace(read=AsyncMock(side_effect=read), write=AsyncMock(side_effect=write)),
    )
    configuration = E2BEnvironmentConfiguration(root=str(tmp_path), python=sys.executable)
    commands = GuestCommands(sandbox, configuration)
    return SimpleNamespace(
        files=GuestFiles(commands), commands=commands, sandbox=sandbox, reader=reader, actions=actions
    )


@pytest.mark.parametrize("size", [0, 65537])
async def test_complete_read_uses_one_resolution_and_one_native_download(guest, size):
    payload = (bytes(range(256)) * ((size + 255) // 256))[:size]
    guest.reader.path.write_bytes(payload)
    assert await guest.files.read_bytes("/file") == payload
    assert guest.actions == ["resolve"]
    guest.sandbox.files.read.assert_awaited_once()
    assert guest.reader.closed


async def test_default_limit_rejects_above_100_mib_and_closes_reader(guest):
    guest.reader.chunk_size = 1024 * 1024
    maximum = guest.commands.configuration.max_file_bytes
    assert maximum == 100 * 1024 * 1024
    with guest.reader.path.open("wb") as source:
        source.truncate(maximum + 1)
    with pytest.raises(EnvironmentError) as caught:
        await guest.files.read_bytes("/file")
    assert caught.value.code == "environment_too_large"
    assert guest.reader.closed
    assert guest.reader.consumed == maximum + 1
    assert guest.actions == ["resolve"]
    guest.sandbox.files.read.assert_awaited_once()


@pytest.mark.parametrize("maximum,size", [(65536, 65537)])
async def test_complete_read_enforces_actual_bytes_and_closes_on_overflow(guest, maximum, size):
    guest.commands.configuration = guest.commands.configuration.model_copy(update={"max_file_bytes": maximum})
    guest.reader.path.write_bytes(b"x" * size)
    if size <= maximum:
        assert len(await guest.files.read_bytes("/file")) == size
    else:
        with pytest.raises(EnvironmentError) as caught:
            await guest.files.read_bytes("/file")
        assert caught.value.code == "environment_too_large"
    assert guest.reader.closed
    assert guest.reader.consumed <= maximum + 65536
    assert guest.actions == ["resolve"]


@pytest.mark.parametrize(
    "offset,length",
    [(65530, 20), (200000, None)],
)
async def test_ranges_keep_seek_and_eof_semantics_without_downloading_prefix(guest, offset, length):
    payload = bytes(range(256)) * 512
    guest.reader.path.write_bytes(payload)
    result = await guest.files.read_bytes("/file", offset=offset, length=length)
    assert result == payload[offset : None if length is None else offset + length]
    guest.sandbox.files.read.assert_not_awaited()
    assert all(action == "read" for action in guest.actions)
    if length == 0:
        assert guest.actions == []


@pytest.mark.parametrize(
    "kind,code",
    [
        ("missing", "environment_not_found"),
        ("directory", "environment_request_invalid"),
        ("escape", "environment_denied"),
    ],
)
async def test_complete_read_retains_path_validation_before_download(guest, tmp_path, kind, code, symlink):
    if kind == "directory":
        guest.reader.path.mkdir()
    elif kind == "escape":
        symlink(guest.reader.path, tmp_path.parent)
    with pytest.raises(EnvironmentError) as caught:
        await guest.files.read_bytes("/file")
    assert caught.value.code == code
    guest.sandbox.files.read.assert_not_awaited()


@pytest.mark.parametrize("line", ["中文\r\n"])
async def test_text_caller_budget_defers_whole_lines(guest, line):
    content = line * 3 + "tail"
    guest.reader.path.write_text(content)
    budget = len(line.encode()) * 2
    first = await guest.files.read_text("/file", line_limit=1000, max_bytes=budget)
    assert first.text == line * 2
    assert first.lines_read == 2 and first.has_more
    assert first.truncated_lines == ()
    second = await guest.files.read_text("/file", line_offset=2, max_bytes=budget)
    assert first.text + second.text == content
    assert not second.has_more

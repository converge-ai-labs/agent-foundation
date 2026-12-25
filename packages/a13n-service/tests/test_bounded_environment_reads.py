"""Service consumers own their readers even when the file grows after stat."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from a13n_harness.environment.files import FileMetadata, FileOperator
from a13n_harness.environment.providers import BoundEnvironment
from a13n_service.infra.errors import ServiceError
from a13n_service.runs import assets
from a13n_service.runs.environments import project_files
from pydantic_ai import ToolFailed

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("consumer", ["asset", "project"])
async def test_oversized_file_closes_reader_before_reporting_failure(monkeypatch, consumer):
    closed = False

    async def chunks():
        nonlocal closed
        try:
            yield b"abc"
            yield b"d"
            pytest.fail("read beyond limit")
        finally:
            closed = True

    files = Mock(spec=FileOperator)
    files.stat.return_value = FileMetadata(path="/file", kind="file", size=3, writable=False)
    files.read_bytes_stream.return_value = chunks()
    if consumer == "asset":
        environment = Mock(spec=BoundEnvironment)
        environment.resolve_files.return_value.logical_path = "/file"
        environment.open_files.return_value = nullcontext(files)
        with pytest.raises(ToolFailed, match="3-byte asset limit"):
            await assets._read(environment, "/file", 3)
    else:
        monkeypatch.setattr(project_files, "LIMIT", 3)
        body = project_files.Read(action="read", environment_id="env", path="file")
        with pytest.raises(ServiceError) as caught:
            await project_files.document(files, "/", "binding", body)
        assert caught.value.code == "payload_too_large"
    assert closed


async def test_project_file_accepts_iterator_without_aclose():
    class Chunks:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    files = Mock(spec=FileOperator)
    files.stat.return_value = FileMetadata(path="/empty", kind="file", size=0, writable=False)
    files.read_bytes_stream.return_value = Chunks()
    body = project_files.Read(action="read", environment_id="env", path="empty")
    result = await project_files.document(files, "/", "binding", body)
    assert result.content == ""

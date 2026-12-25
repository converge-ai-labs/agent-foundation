"""Bounded tool reads must release the source before returning an error."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from a13n_harness.capabilities.object_store import ObjectStoreConfiguration
from a13n_harness.environment.files import FileMetadata, FileOperator
from a13n_harness.toolsets.documents import DocumentsConfiguration, DocumentsToolset
from a13n_harness.toolsets.object_store import ObjectStoreTools
from pydantic_ai import ToolFailed

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("consumer", "chunk", "code"),
    [
        ("object", b"d", "object_too_large"),
        ("document", b"d", "document_source_too_large"),
        ("document", "not bytes", "document_source_invalid"),
    ],
)
async def test_rejected_chunk_closes_source(consumer, chunk, code):
    closed = False

    async def chunks():
        nonlocal closed
        try:
            yield b"abc"
            yield chunk
            pytest.fail("read past a rejected chunk")
        finally:
            closed = True

    files = Mock(spec=FileOperator)
    files.stat.return_value = FileMetadata(path="/file.pdf", kind="file", writable=False)
    files.read_bytes_stream.return_value = chunks()
    ctx = Mock()
    if consumer == "object":
        ctx.deps.environment.select_files.return_value.logical_path = "/file.pdf"
        ctx.deps.environment.open_files.return_value = nullcontext(files)
        objects = ObjectStoreTools(ObjectStoreConfiguration(max_object_bytes=3))
        with pytest.raises(ToolFailed, match=code):
            await objects.asset_ref(ctx, "/file.pdf")
    else:
        documents = DocumentsToolset(Mock(), DocumentsConfiguration(max_source_bytes=3), files=files)
        result = await documents.pdf_convert(ctx, "/file.pdf")
        assert result["error"]["code"] == code
    assert closed

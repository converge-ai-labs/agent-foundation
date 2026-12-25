"""Readable recovery files retain semantic text without changing the JSON spill."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from a13n_harness._json import redact_json
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
from a13n_harness.toolsets.files import FileToolset
from a13n_harness.toolsets.output import (
    DEFAULT_TOOL_OUTPUT_CHARS,
    create_tool_output_disclosure,
    disclose_text_fields,
    disclose_text_paths,
    tool_output_size,
)

from .environment_helpers import DirectLocalFilePolicy

pytestmark = pytest.mark.anyio


class _Context:
    def __init__(self, root: Path, unavailable: frozenset[str] = frozenset()) -> None:
        self.root = root
        self.unavailable = unavailable
        self.files: dict[str, bytes] = {}

    async def _spill_tool_result(self, data: bytes, *, suffix: str) -> dict[str, str] | None:
        if suffix in self.unavailable:
            return None
        name = f"result-{len(self.files)}{suffix}"
        self.files[(self.root / name).as_posix()] = data
        (self.root / name).write_bytes(data)
        return {"alias": "workspace", "path": (self.root / name).as_posix()}


@pytest.mark.parametrize("complete", [True, False])
async def test_nested_text_recovery_can_be_paged_with_view(tmp_path: Path, complete: bool) -> None:
    context = _Context(tmp_path)
    stdout = "".join(f'Section {i}: Unicode 界 and a quoted "value".\n' for i in range(900))
    value = {
        "ok": True,
        "stdout": {"text": stdout, "content_complete": complete},
        "stderr": {"text": "diagnostic\n"},
    }
    result = await disclose_text_paths(
        cast(Any, context),
        cast(Any, value),
        text_paths=(("stdout", "text"), ("stderr", "text")),
        content_complete=complete,
    )
    disclosure = result["disclosure"]
    assert disclosure["content_complete"] is complete
    assert tool_output_size(result) <= DEFAULT_TOOL_OUTPUT_CHARS
    saved = context.files[disclosure["output_file"]["path"]]
    assert json.loads(saved) == value
    assert disclosure["output_chars"] == len(saved.decode())
    assert disclosure["output_bytes"] == len(saved)
    assert context.files[disclosure["text_files"]["/stderr/text"]["path"]] == b"diagnostic\n"

    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=256 * 1024),
        execution_id="recovery",
        generation="test",
    )
    tools = FileToolset(files)
    ctx = cast(Any, SimpleNamespace(deps=context, capabilities={}))
    offset = 0
    recovered = ""
    while True:
        ref = disclosure["text_files"]["/stdout/text"]
        page = await tools.view(ctx, ref["path"], alias=ref["alias"], line_offset=offset)
        assert page["ok"] and not page["truncated_lines"]
        recovered += page["content"]
        if not page["has_more"]:
            break
        assert page["next_line_offset"] > offset
        offset = page["next_line_offset"]
    assert recovered == stdout
    assert offset > 0


async def test_text_files_use_redacted_values_and_unambiguous_field_paths(tmp_path: Path) -> None:
    context = _Context(tmp_path)
    value = {"content/~": "Bearer secret-value\n" + "line\n" * 4000, "api_key": "secret-value"}
    result = await disclose_text_fields(
        cast(Any, context), value, text_fields=("content/~", "api_key"), content_complete=True
    )
    disclosure = result["disclosure"]
    safe = redact_json(value)
    assert json.loads(context.files[disclosure["output_file"]["path"]]) == safe
    for field, pointer in (("content/~", "/content~1~0"), ("api_key", "/api_key")):
        assert context.files[disclosure["text_files"][pointer]["path"]].decode() == safe[field]
    assert all(b"secret-value" not in data for data in context.files.values())


@pytest.mark.parametrize("unavailable", [frozenset({".txt"}), frozenset({".json", ".txt"})])
async def test_unavailable_text_files_preserve_json_fallback(tmp_path: Path, unavailable: frozenset[str]) -> None:
    context = _Context(tmp_path, unavailable)
    result = await disclose_text_fields(
        cast(Any, context), {"content": "line\n" * 4000}, text_fields=("content",), content_complete=False
    )
    disclosure = result["disclosure"]
    assert "text_files" not in disclosure
    assert disclosure["content_complete"] is False
    assert (disclosure["output_file"] is None) == (".json" in unavailable)
    assert "text_files" not in disclosure["hint"]


async def test_spill_ceiling_also_bounds_text_recovery_files(tmp_path: Path) -> None:
    context = _Context(tmp_path)
    disclosure = await create_tool_output_disclosure(
        cast(Any, context),
        {"content": "界" * 100},
        content_complete=True,
        text_paths=(("content",),),
        max_spill_bytes=100,
    )
    assert disclosure["output_file"] is None
    assert "text_files" not in disclosure
    assert context.files == {}


async def test_small_text_result_does_not_create_recovery_files(tmp_path: Path) -> None:
    context = _Context(tmp_path)
    value = {"content": "short\n"}
    assert (
        await disclose_text_fields(cast(Any, context), value, text_fields=("content",), content_complete=True) == value
    )
    assert context.files == {}


async def test_native_text_parts_share_one_budget_and_keep_media():
    from a13n_harness.tools._output import _apply_native_tool_return_policy
    from a13n_harness.tools.metadata import ToolOutputPolicy
    from pydantic_ai import BinaryContent, TextContent, ToolReturn

    native = BinaryContent(b"data", media_type="image/png")
    ordinary = ToolReturn("ok", content=["雪" * 200, TextContent("馬" * 200), native, "end"])
    bounded = await _apply_native_tool_return_policy(
        ordinary, ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=1024), context=None, reject_non_json=True
    )
    assert isinstance(bounded.content, list)
    assert native in bounded.content
    sections = [
        item if isinstance(item, str) else item.content
        for item in bounded.content
        if isinstance(item, str | TextContent)
    ]
    assert len(json.dumps("ok")) + sum(len(part.encode()) for part in sections) <= 1024

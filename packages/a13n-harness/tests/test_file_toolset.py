"""File Toolset contracts exercised without an agent/model execution loop."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from a13n_harness.environment.files import FileEntriesResult, FileMetadata
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
from a13n_harness.toolsets.files import FileTextEdit, FileToolset
from a13n_harness.toolsets.output import disclose_sequence_field

from .environment_helpers import DirectLocalFilePolicy

pytestmark = pytest.mark.anyio


@pytest.fixture
def file_tools(tmp_path: Path):
    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=16 * 1024 * 1024),
        execution_id="file-tools",
        generation="test",
    )
    context = cast(Any, SimpleNamespace(deps=SimpleNamespace(), capabilities={}))
    return FileToolset(files), context


@pytest.mark.parametrize("include_ignored", [False, True])
async def test_glob_and_grep_continue_after_invalid_gitignore(tmp_path, file_tools, caplog, include_ignored):
    tools, ctx = file_tools
    (tmp_path / ".gitignore").write_text("ignored.txt\n!\ntrailing\\\n")
    (tmp_path / "ignored.txt").write_text("needle\n")
    (tmp_path / "visible.txt").write_text("needle\n")
    found = await tools.glob(ctx, "*.txt", root=tmp_path.as_posix(), include_ignored=include_ignored)
    searched = await tools.grep(ctx, "needle", root=tmp_path.as_posix(), include_ignored=include_ignored)
    assert found["ok"] and searched["ok"]
    expected = (
        [(tmp_path / "ignored.txt").as_posix(), (tmp_path / "visible.txt").as_posix()]
        if include_ignored
        else [(tmp_path / "visible.txt").as_posix()]
    )
    assert found["files"] == expected
    assert [match["file_path"] for match in searched["matches"].values()] == expected
    assert len(caplog.records) == (0 if include_ignored else 2)


async def test_incomplete_oversized_sequence_spills_before_preserving_provider_cursor() -> None:
    spilled: list[bytes] = []

    class Context:
        async def _spill_tool_result(self, data: bytes, *, suffix: str) -> dict[str, str]:
            assert suffix == ".json"
            spilled.append(data)
            return {"alias": "workspace", "path": "/workspace/page.json"}

    value = {
        "ok": True,
        "entries": [{"path": f"/entry-{index}-{'x' * 80}"} for index in range(200)],
        "has_more": True,
        "next_offset": 200,
    }
    bounded, showing = await disclose_sequence_field(
        cast(Any, Context()),
        cast(Any, value),
        field="entries",
        content_complete=False,
        noun="test page",
        continuation_hint="Continue from next_offset.",
    )

    assert showing < len(value["entries"])
    assert bounded["next_offset"] == 200
    assert bounded["disclosure"]["output_file"] == {"alias": "workspace", "path": "/workspace/page.json"}
    assert b"entry-199" in spilled[0]


async def test_file_list_restarts_page_when_secondary_spill_is_unavailable() -> None:
    class PagingFiles:
        async def list(self, path: str, *, offset: int, max_results: int, include_hidden: bool):
            del path, include_hidden
            entries = tuple(
                FileMetadata(
                    path=f"/entry-{index}-{'x' * 80}",
                    kind="file",
                    size=1,
                    writable=False,
                )
                for index in range(offset, min(200, offset + max_results))
            )
            return FileEntriesResult(
                entries=entries,
                offset=offset,
                has_more=offset + len(entries) < 200,
            )

    class Context:
        async def _spill_tool_result(self, data: bytes, *, suffix: str) -> None:
            del data, suffix
            return None

    toolset = FileToolset(cast(Any, PagingFiles()))
    ctx = cast(Any, SimpleNamespace(deps=Context()))

    oversized = await toolset.ls(ctx, "/", max_results=200)
    retried = await toolset.ls(ctx, "/", offset=oversized["next_offset"], max_results=10)

    assert oversized["showing"] < 200
    assert oversized["next_offset"] == 0
    assert oversized["has_more"] is True
    assert oversized["disclosure"]["output_file"] is None
    assert "smaller max_results" in oversized["disclosure"]["hint"]
    assert retried["entries"] == [
        {"path": f"/entry-{index}-{'x' * 80}", "kind": "file", "size": 1, "writable": False} for index in range(10)
    ]
    assert retried["next_offset"] == 10


@pytest.mark.parametrize("provider_budget", [9, 1000])
@pytest.mark.parametrize("line", ["abcd\n", "中文\n", "𐐀\r\n"])
async def test_text_view_batches_obey_actual_page_budget(tmp_path: Path, provider_budget: int, line: str) -> None:
    content = line * 7 + "tail"
    (tmp_path / "text").write_text(content, encoding="utf-8", newline="")
    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=provider_budget),
        execution_id="workspace",
        generation="test",
    )
    toolset = FileToolset(files)
    pages = []
    offset = 0
    for _ in range(10):
        page = await toolset._read_text_page(
            files,
            (tmp_path / "text").as_posix(),
            line_offset=offset,
            line_limit=1000,
            max_line_length=20_000,
            page_bytes=19,
        )
        assert len(page.text.encode("utf-8")) <= 19
        assert page.lines_read == len(page.text.splitlines()) > 0
        assert not page.truncated_lines
        pages.append(page.text)
        offset += page.lines_read
        if not page.has_more:
            break
    else:
        pytest.fail("Text pagination made no bounded progress")
    assert "".join(pages) == content
    assert offset == 8


async def test_file_toolset_creates_nested_parents_and_returns_stable_missing_error(tmp_path: Path) -> None:
    files = LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=16 * 1024 * 1024),
        execution_id="mount-1",
        generation="generation-1",
    )
    toolset = FileToolset(files)
    ctx = cast(Any, SimpleNamespace(deps=SimpleNamespace(environment=SimpleNamespace(files=files)), capabilities={}))

    written = await toolset.write(ctx, (tmp_path / "one/two/value.txt").as_posix(), "written")
    created = await toolset.edit(ctx, (tmp_path / "three/four/value.txt").as_posix(), "", "created")
    missing = await toolset.view(ctx, (tmp_path / "missing/ancestor/value.txt").as_posix())

    assert written["ok"] is True
    assert created["ok"] is True
    assert (tmp_path / "one" / "two" / "value.txt").read_text() == "written"
    assert (tmp_path / "three" / "four" / "value.txt").read_text() == "created"
    assert missing["ok"] is False
    assert missing["error"]["code"] == "environment_not_found"


async def test_file_toolset_creates_parent_on_a_mutation_only_mount(tmp_path, monkeypatch):
    from a13n_harness import RunBindings
    from a13n_harness.environment import EnvironmentAction, EnvironmentMount, EnvironmentPermissionSet
    from a13n_harness.environment.advanced import create_environment_runtime

    from .environment_helpers import DeferredDirectLocalSource

    stat = AsyncMock(side_effect=AssertionError("write must not call stat"))
    monkeypatch.setattr(LocalFileOperator, "stat", stat)
    runtime = create_environment_runtime(
        mounts={
            "local": EnvironmentMount(
                source=DeferredDirectLocalSource(tmp_path),
                permission_ceiling=EnvironmentPermissionSet(
                    operations=frozenset({EnvironmentAction.FILE_WRITE_TEXT, EnvironmentAction.FILE_MKDIR})
                ),
            )
        },
        default_mount="local",
    )
    async with runtime.bind(
        thread_id="thread", run_id="run", instance=RunBindings.embedded().instance, host_refs={}
    ) as env:
        tools = FileToolset(file_scopes=env)
        ctx = SimpleNamespace(deps=SimpleNamespace(environment=env))
        result = await tools.write(ctx, "sub/notes.txt", "written")

    assert result["ok"]
    assert (tmp_path / "sub/notes.txt").read_text() == "written"
    stat.assert_not_awaited()


async def test_file_toolset_writes_through_an_existing_directory_symlink(tmp_path, file_tools, monkeypatch):
    from a13n_harness.environment import EnvironmentError

    tools, ctx = file_tools
    target, link = tmp_path / "real", tmp_path / "link"
    target.mkdir()
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Directory symlinks unavailable: {exc}")

    mkdir = LocalFileOperator.mkdir
    attempts = []

    async def mkdir_without_following_symlink(self, path, **kwargs):
        attempts.append(path)
        if Path(path) == link:
            raise EnvironmentError("Directory entry already exists", code="environment_conflict")
        return await mkdir(self, path, **kwargs)

    monkeypatch.setattr(LocalFileOperator, "mkdir", mkdir_without_following_symlink)
    direct = await tools.write(ctx, (link / "notes.txt").as_posix(), "direct")
    nested = await tools.write(ctx, (link / "sub/notes.txt").as_posix(), "nested")
    assert direct["ok"] and nested["ok"]
    assert (target / "notes.txt").read_text() == "direct"
    assert (target / "sub/notes.txt").read_text() == "nested"
    assert attempts == [link.as_posix(), (link / "sub").as_posix()]


async def test_batch_changes_resolve_each_path_from_its_mount_directory(tmp_path, monkeypatch):
    from a13n_harness import RunBindings
    from a13n_harness.environment import EnvironmentMount
    from a13n_harness.environment.advanced import create_environment_runtime
    from a13n_harness.toolsets.files import FileCopyPair, FilePathPair

    from .environment_helpers import DeferredDirectLocalSource

    observed = []

    async def collect(ctx, *, tool_id, changes):
        observed.extend(changes)

    monkeypatch.setattr("a13n_harness.toolsets.files._emit_filesystem_changed", collect)
    cwd, shared = tmp_path / "cwd", tmp_path / "shared"
    cwd.mkdir()
    shared.mkdir()
    (cwd / "input").write_text("data")
    runtime = create_environment_runtime(
        mounts={
            "local": EnvironmentMount(source=DeferredDirectLocalSource(tmp_path), working_directory=cwd.as_posix()),
            "shared": EnvironmentMount(source=DeferredDirectLocalSource(shared)),
        },
        default_mount="local",
    )
    async with runtime.bind(
        thread_id="thread", run_id="run", instance=RunBindings.embedded().instance, host_refs={}
    ) as env:
        tools = FileToolset(file_scopes=env)
        ctx = SimpleNamespace(deps=SimpleNamespace(environment=env))
        await tools.mkdir(ctx, ["dir"])
        await tools.move(ctx, [FilePathPair(src="input", dst="dir/moved")])
        await tools.copy(ctx, [FileCopyPair(src="dir/moved", dst_alias="shared", dst="copy")])
        await tools.delete(ctx, ["copy", "missing"], alias="shared", force=True)
    assert [(item.alias, item.path, item.destination_alias, item.destination) for item in observed] == [
        ("local", (cwd / "dir").as_posix(), None, None),
        ("local", (cwd / "input").as_posix(), "local", (cwd / "dir/moved").as_posix()),
        ("local", (cwd / "dir/moved").as_posix(), "shared", (shared / "copy").as_posix()),
        ("shared", (shared / "copy").as_posix(), None, None),
    ]


async def test_copy_closes_source_before_returning_destination_failure(tmp_path, monkeypatch):
    from a13n_harness import RunBindings
    from a13n_harness.environment import EnvironmentError, EnvironmentMount
    from a13n_harness.environment.advanced import create_environment_runtime
    from a13n_harness.toolsets.files import FileCopyPair

    from .environment_helpers import DeferredDirectLocalSource

    closed = []

    async def read(self, path, **kwargs):
        try:
            yield b"data"
        finally:
            closed.append(path)

    async def reject(self, path, stream, *, mode):
        assert await anext(stream) == b"data"
        raise EnvironmentError("Destination full", code="environment_too_large")

    monkeypatch.setattr(LocalFileOperator, "read_bytes_stream", read)
    monkeypatch.setattr(LocalFileOperator, "write_bytes_stream", reject)
    shared = tmp_path / "shared"
    shared.mkdir()
    runtime = create_environment_runtime(
        mounts={
            "local": EnvironmentMount(source=DeferredDirectLocalSource(tmp_path)),
            "shared": EnvironmentMount(source=DeferredDirectLocalSource(shared)),
        },
        default_mount="local",
    )
    async with runtime.bind(
        thread_id="thread", run_id="run", instance=RunBindings.embedded().instance, host_refs={}
    ) as env:
        tools = FileToolset(file_scopes=env)
        ctx: Any = SimpleNamespace(deps=SimpleNamespace(environment=env))
        for alias in ("local", "shared"):
            result = await tools.copy(ctx, [FileCopyPair(src="input", dst_alias=alias, dst="copy")])
            assert not result["ok"]
            assert closed.pop() == (tmp_path / "input").as_posix()


async def test_exact_edits_are_agent_friendly_and_failed_batch_is_not_published(tmp_path: Path, file_tools) -> None:
    target = tmp_path / "edit.txt"
    target.write_text("alpha\nbeta\nbeta\n")
    toolset, ctx = file_tools
    failed = await toolset.multi_edit(
        ctx,
        (tmp_path / "edit.txt").as_posix(),
        [
            FileTextEdit(old_string="alpha", new_string="changed"),
            FileTextEdit(old_string="missing", new_string="never-written"),
        ],
    )
    assert target.read_text() == "alpha\nbeta\nbeta\n"
    changed = await toolset.edit(ctx, (tmp_path / "edit.txt").as_posix(), "beta", "gamma", replace_all=True)
    observed = [failed, changed]
    assert observed[0]["error"]["code"] == "environment_edit_not_found"
    assert observed[0]["error"]["details"] == {
        "edit_index": 2,
        "hint": "Read the current target and copy an exact old_string, including whitespace, before retrying the edit.",
    }
    assert observed[1]["ok"] is True
    assert target.read_text() == "alpha\ngamma\ngamma\n"


async def test_edit_rejects_overlapping_anchors_but_replace_all_uses_non_overlapping_matches(tmp_path, file_tools):
    tools, ctx = file_tools
    path = tmp_path / "target"
    path.write_bytes(b"aaa")
    result = await tools.edit(ctx, path.as_posix(), "aa", "b")
    assert result["error"]["code"] == "environment_edit_ambiguous"
    assert path.read_bytes() == b"aaa"
    assert (await tools.edit(ctx, path.as_posix(), "aa", "b", replace_all=True))["ok"]
    assert path.read_bytes() == b"ba"


async def test_multi_edit_tracks_utf8_size_before_expanding(tmp_path, file_tools, monkeypatch):
    tools, ctx = file_tools
    path = tmp_path / "target"
    path.write_bytes(b"aa!")
    monkeypatch.setattr("a13n_harness.toolsets.files._MAX_MODEL_EDIT_BYTES", 7)
    edits = [
        FileTextEdit(old_string="a", new_string="茶", replace_all=True),
        FileTextEdit(old_string="!", new_string="é"),
    ]
    result = await tools.multi_edit(ctx, path.as_posix(), edits)
    assert result["error"]["code"] == "environment_too_large"
    assert path.read_bytes() == b"aa!"
    assert (await tools.multi_edit(ctx, path.as_posix(), edits[:1]))["ok"]
    assert path.read_text(encoding="utf-8") == "茶茶!"


@pytest.mark.parametrize("suffix", [b"\x00", b"\xff"])
async def test_grep_skips_binary_files_even_after_page_lookahead(tmp_path: Path, file_tools, suffix: bytes) -> None:
    tools, ctx = file_tools
    (tmp_path / "a.bin").write_bytes(b"needle\nneedle\n" + suffix)
    (tmp_path / "b.txt").write_bytes(b"needle one\nneedle two\n")

    first = await tools.grep(ctx, "needle", root=tmp_path.as_posix(), context_lines=0, max_results=1)
    assert first["has_more"] and first["next_offset"] == 1
    second = await tools.grep(ctx, "needle", root=tmp_path.as_posix(), context_lines=0, max_results=1, offset=1)
    assert not second["has_more"]
    assert [match["matching_line"] for page in (first, second) for match in page["matches"].values()] == [
        "needle one",
        "needle two",
    ]


@pytest.mark.parametrize("file_root", [False, True])
async def test_grep_returns_requested_context_at_file_boundaries(tmp_path: Path, file_root: bool, file_tools) -> None:
    (tmp_path / "context.txt").write_bytes(
        b"needle0 top\nbefore middle\nneedle1 middle\nafter middle\nneedle2 bottom\n"
    )
    toolset, ctx = file_tools
    requests = (
        {"pattern": "needle0", "context_lines": 0},
        {"pattern": "needle1", "context_lines": 1},
        {"pattern": "needle2", "context_lines": 2},
    )
    if file_root:
        requests = tuple({**request, "root": (tmp_path / "context.txt").as_posix()} for request in requests)

    observed = [await toolset.grep(ctx, **{"root": tmp_path.as_posix(), **request}) for request in requests]
    assert all(item["ok"] for item in observed), observed
    matches = {match["matching_line"]: match for item in observed for match in item["matches"].values()}
    assert matches["needle0 top"]["context_start_line"] == 1
    assert matches["needle0 top"]["context"].splitlines() == ["needle0 top"]
    assert matches["needle1 middle"]["context_start_line"] == 2
    assert matches["needle1 middle"]["context"].splitlines() == [
        "before middle",
        "needle1 middle",
        "after middle",
    ]
    assert matches["needle2 bottom"]["context_start_line"] == 3
    assert matches["needle2 bottom"]["context"].splitlines() == [
        "needle1 middle",
        "after middle",
        "needle2 bottom",
    ]


@pytest.mark.parametrize("line_count", [160, 520])
@pytest.mark.parametrize("line_text", ["x" * 90, "中文𐐀" * 30, '\\"' * 45])
async def test_text_view_output_budget_continues_without_skipping_lines(
    tmp_path: Path, line_count: int, line_text: str, file_tools
) -> None:
    content = "".join(f"line {index}: {line_text}\n" for index in range(line_count)) + "tail"
    (tmp_path / "notes.md").write_bytes(content.encode("utf-8"))
    pages: list[dict[str, Any]] = []

    toolset, ctx = file_tools
    offset = 0
    for _ in range(line_count + 1):
        page = await toolset.view(ctx, (tmp_path / "notes.md").as_posix(), line_offset=offset, line_limit=1000)
        assert isinstance(page, dict)
        pages.append(page)
        assert page["ok"] is True
        assert page["file_path"] == (tmp_path / "notes.md").as_posix()
        assert page["truncated_lines"] == []
        assert page["lines_read"] == len(page["content"].splitlines())
        assert content.startswith("".join(item["content"] for item in pages))
        assert len(json.dumps(page, ensure_ascii=False, separators=(",", ":"))) <= 12_000
        if not page["has_more"]:
            assert "".join(item["content"] for item in pages) == content
            assert "next_line_offset" not in page
            break
        offset = page["next_line_offset"]
        assert offset == page["line_offset"] + page["lines_read"]
        assert offset > page["line_offset"]
        assert page["content"].endswith("\n")
        assert page["disclosure"]["content_complete"] is False
        assert page["disclosure"]["output_file"] is None
        assert "next_line_offset" in page["disclosure"]["hint"]
    else:
        pytest.fail("Text pagination made no bounded progress")
    assert len(pages) >= 2


async def test_text_view_pages_after_redaction_expands_content_at_eof(tmp_path: Path, file_tools) -> None:
    raw_line = "Bearer a " * 5 + "\n"
    safe_line = "Bearer [REDACTED] " * 5 + "\n"
    (tmp_path / "notes.txt").write_text(raw_line * 200 + "tail", encoding="utf-8", newline="\n")
    toolset, ctx = file_tools

    first = await toolset.view(ctx, (tmp_path / "notes.txt").as_posix(), line_limit=300)
    assert isinstance(first, dict) and first["ok"] is True
    assert 0 < first["lines_read"] < 200
    assert first["content"] == safe_line * first["lines_read"]
    assert first["truncated_lines"] == []
    assert first["has_more"] is True
    assert first["next_line_offset"] == first["lines_read"]
    assert first["disclosure"]["content_complete"] is False

    last = await toolset.view(
        ctx, (tmp_path / "notes.txt").as_posix(), line_offset=first["next_line_offset"], line_limit=300
    )
    assert isinstance(last, dict) and last["ok"] is True
    assert last["content"] == safe_line * (200 - first["lines_read"]) + "tail"
    assert last["lines_read"] + first["lines_read"] == 201
    assert last["has_more"] is False
    assert "next_line_offset" not in last


async def test_text_view_does_not_resume_inside_a_cross_line_redaction(tmp_path: Path, file_tools) -> None:
    prefix = ("x" * 400 + "\n") * 27
    suffix = " " + "y" * 1500 + "\ntail"
    (tmp_path / "notes.txt").write_text(prefix + "Bearer\nexample" + suffix, encoding="utf-8", newline="\n")
    toolset, ctx = file_tools

    first = await toolset.view(ctx, (tmp_path / "notes.txt").as_posix())
    assert isinstance(first, dict) and first["ok"] is True
    assert first["content"] == prefix
    assert first["next_line_offset"] == 27
    assert first["lines_read"] == 27

    last = await toolset.view(ctx, (tmp_path / "notes.txt").as_posix(), line_offset=first["next_line_offset"])
    assert isinstance(last, dict) and last["ok"] is True
    assert last["content"] == "Bearer\n[REDACTED]" + suffix
    assert last["lines_read"] == 3
    assert last["has_more"] is False


async def test_oversized_cross_line_redaction_spills_without_exposing_a_resume_gap(tmp_path: Path, file_tools) -> None:
    (tmp_path / "notes.txt").write_text("x" * 12000 + " Bearer\nexample\ntail", encoding="utf-8", newline="\n")
    toolset, ctx = file_tools
    spilled = []

    async def spill(data: bytes, *, suffix: str) -> dict[str, str]:
        assert suffix == ".json"
        spilled.append(json.loads(data))
        return {"alias": "workspace", "path": "/tmp/disclosed.json"}

    ctx.deps._spill_tool_result = spill
    first = await toolset.view(ctx, (tmp_path / "notes.txt").as_posix(), max_line_length=13000)
    assert isinstance(first, dict) and first["ok"] is True
    assert first["disclosure"]["output_file"] == {"alias": "workspace", "path": "/tmp/disclosed.json"}
    assert spilled[0]["content"] == "x" * 12000 + " Bearer\n[REDACTED]\ntail"
    assert first["lines_read"] == first["next_line_offset"] == 2
    assert len(first["content"].splitlines()) == 2
    assert first["truncated_lines"] == [1, 2]
    assert first["disclosure"]["truncated"] is True
    assert "example" not in first["content"]

    last = await toolset.view(ctx, (tmp_path / "notes.txt").as_posix(), line_offset=first["next_line_offset"])
    assert isinstance(last, dict) and last["ok"] is True
    assert last["content"] == "tail"


@pytest.mark.parametrize("width", [2_000, 16_000])
async def test_large_environment_result_is_bounded_without_retry_shaped_failure(
    tmp_path: Path, file_tools, width: int
) -> None:
    (tmp_path / "large.txt").write_text("\\" * (256 * 1024))
    toolset, ctx = file_tools
    ctx.deps._spill_tool_result = AsyncMock(return_value=None)
    observed = await toolset.view(ctx, (tmp_path / "large.txt").as_posix(), line_limit=1, max_line_length=width)
    assert observed["ok"] is True
    assert observed["has_more"] is False
    assert observed["truncated_lines"] == [1]
    assert observed["disclosure"]["content_complete"] is False
    assert "one-based" in observed["disclosure"]["hint"]
    assert "max_line_length" in observed["disclosure"]["hint"]
    assert "next_line_offset" not in observed["disclosure"]["hint"]
    assert "next_line_offset" not in observed
    assert isinstance(observed["content"], str)
    if width == 2_000:
        assert len(observed["content"]) == width
    else:
        assert 0 < len(observed["content"]) < width

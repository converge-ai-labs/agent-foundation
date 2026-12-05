from __future__ import annotations

import json
from collections.abc import Awaitable
from types import SimpleNamespace
from typing import Any, cast

import pytest
from a13n_harness._memory_reads import FileMemoryReads
from a13n_harness.capabilities import FileMount
from a13n_harness.context import AgentContext
from a13n_harness.providers.memory import DirectoryFileStore, FileFormat, Origin
from a13n_harness.state import AgentContextState
from a13n_harness.toolsets.memory_files import FILE_TOOL_KEYS, FileToolKey, MemoryFileToolset
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed

from .memory_helpers import FakeFileStore

pytestmark = pytest.mark.anyio

ORIGIN = Origin(run_id="run-1", principal_id="user-1")


def _tools(
    *mounts: FileMount,
    retries: int = 3,
    tools: tuple[FileToolKey, ...] = FILE_TOOL_KEYS,
    format: FileFormat | None = None,
    reads: FileMemoryReads | None = None,
    advance: bool = True,
) -> MemoryFileToolset:
    observations = reads or FileMemoryReads(AgentContextState())

    async def observed(ctx: RunContext[AgentContext]) -> FileMemoryReads:
        # Direct tool tests normally represent one model decision per call.
        if advance:
            await observations.deliver()
        return observations

    return MemoryFileToolset(
        mounts, format=format or FileFormat(), write_retries=retries, origin=ORIGIN, tools=tools, reads=observed
    )


def _ctx(call: str = "call-1", deps: AgentContext | None = None) -> RunContext[AgentContext]:
    return cast(RunContext[AgentContext], SimpleNamespace(tool_call_id=call, deps=deps))


async def _fails(call: Awaitable[object]) -> dict[str, Any]:
    with pytest.raises(ToolFailed) as caught:
        await call
    return json.loads(caught.value.message)


def _user(store: FakeFileStore | DirectoryFileStore) -> MemoryFileToolset:
    return _tools(FileMount("user", store, "write"))


async def test_view_lists_a_directory_level_and_reads_files() -> None:
    store = FakeFileStore({"README.md": "# Team\n", "prefs/tea.md": "likes tea\n", "prefs/deep/x.md": "x\n"})
    tools = _user(store)

    assert await tools.view(_ctx(), "user") == {
        "memory": "user",
        "path": "",
        "entries": [
            {"path": "README.md", "description": "# Team", "size": 7, "version": "v1"},
            {"path": "prefs/", "files": 2},
        ],
    }
    listed = await tools.view(_ctx(), "user", "prefs/")
    assert listed["entries"] == [
        {"path": "prefs/deep/", "files": 1},
        {"path": "prefs/tea.md", "description": "likes tea", "size": 10, "version": "v2"},
    ]
    assert await tools.view(_ctx(), "user", "prefs") == listed
    assert await tools.view(_ctx(), "user", "prefs/tea.md") == {
        "memory": "user",
        "path": "prefs/tea.md",
        "version": "v2",
        "size": 10,
        "content": "likes tea\n",
    }


@pytest.mark.parametrize(
    ("path", "code"), [("absent.md", "not_found"), ("absent/", "not_found"), ("../x", "invalid_path")]
)
async def test_view_reports_missing_and_invalid_paths(path: str, code: str) -> None:
    failure = await _fails(_user(FakeFileStore({"a.md": "a\n"})).view(_ctx(), "user", path))
    assert failure["error"] == code
    assert "current" not in failure


async def test_grep_is_literal_and_case_insensitive_by_default() -> None:
    store = FakeFileStore({"a.md": "call F(X).Y here\nfxxy\n", "sub/b.md": "f(x).y again\n"})
    tools = _user(store)

    assert await tools.grep(_ctx(), "user", "f(x).y") == {
        "memory": "user",
        "matches": [
            {"path": "a.md", "line": 1, "text": "call F(X).Y here"},
            {"path": "sub/b.md", "line": 1, "text": "f(x).y again"},
        ],
        "truncated": False,
    }
    sensitive = await tools.grep(_ctx(), "user", "f(x).y", case_sensitive=True)
    assert [match["path"] for match in sensitive["matches"]] == ["sub/b.md"]
    regex = await tools.grep(_ctx(), "user", r"^f.x", regex=True)
    assert [(match["path"], match["line"]) for match in regex["matches"]] == [("a.md", 2), ("sub/b.md", 1)]
    scoped = await tools.grep(_ctx(), "user", "f(x)", path="sub/")
    assert [match["path"] for match in scoped["matches"]] == ["sub/b.md"]
    limited = await tools.grep(_ctx(), "user", "f", limit=2)
    assert len(limited["matches"]) == 2
    assert limited["truncated"] is True


async def test_create_writes_a_new_file_attributed_to_the_tool_call() -> None:
    store = FakeFileStore()
    assert await _user(store).create(_ctx("call-7"), "user", "prefs/tea.md", "likes tea\n") == {
        "memory": "user",
        "path": "prefs/tea.md",
        "version": "v1",
        "size": 10,
    }
    assert store.origins == [Origin(run_id="run-1", principal_id="user-1", tool_call_id="call-7")]


@pytest.mark.parametrize(
    ("content", "code"),
    [("---\ndescription: [unclosed\n---\n", "invalid_file"), ("x" * 65537, "too_large")],
    ids=["invalid-frontmatter", "over-byte-limit"],
)
async def test_create_refuses_invalid_files(content: str, code: str) -> None:
    store = FakeFileStore()
    failure = await _fails(_user(store).create(_ctx(), "user", "a.md", content))
    assert failure["error"] == code
    assert store.files == {}


async def test_edit_needs_exactly_one_occurrence_of_an_existing_file() -> None:
    tools = _user(FakeFileStore({"a.md": "tea\ntea\n"}))
    ambiguous = await _fails(tools.edit(_ctx(), "user", "a.md", "tea", "coffee"))
    assert ambiguous["error"] == "ambiguous_match"
    assert ambiguous["current"]["content"] == "tea\ntea\n"
    missing = await _fails(tools.edit(_ctx(), "user", "b.md", "tea", "coffee"))
    assert missing == {"error": "not_found", "message": missing["message"], "current": None}


async def test_move_renames_to_a_free_destination() -> None:
    store = FakeFileStore({"inbox/tea.md": "likes tea\n", "prefs/coffee.md": "likes coffee\n"})
    tools = _user(store)
    assert await tools.move(_ctx(), "user", "inbox/tea.md", "prefs/tea.md") == {
        "memory": "user",
        "path": "prefs/tea.md",
        "version": "v4",
    }
    taken = await _fails(tools.move(_ctx(), "user", "prefs/tea.md", "prefs/coffee.md"))
    assert taken["error"] == "already_exists"
    assert taken["current"]["path"] == "prefs/coffee.md"
    missing = await _fails(tools.move(_ctx(), "user", "inbox/tea.md", "x.md"))
    assert missing["error"] == "not_found"
    assert missing["current"] is None


async def test_delete_needs_the_viewed_version() -> None:
    store = FakeFileStore({"tea.md": "likes tea\n"})
    tools = _user(store)
    stale = await _fails(tools.delete(_ctx(), "user", "tea.md", "v0"))
    assert stale["error"] == "version_mismatch"
    assert stale["current"]["version"] == "v1"

    assert await tools.delete(_ctx(), "user", "tea.md", "v1") == {"memory": "user", "path": "tea.md", "deleted": True}
    missing = await _fails(tools.delete(_ctx(), "user", "tea.md", "v1"))
    assert missing["error"] == "not_found"
    assert missing["current"] is None


async def test_a_lost_compare_and_swap_rechecks_against_the_new_content() -> None:
    store = FakeFileStore({"prefs.md": "reply in English\nlikes tea\n"})

    def other_writer(operation: str) -> None:
        if operation == "write" and store.files["prefs.md"].version == "v1":
            store.put("prefs.md", "reply in Chinese\nlikes tea\n")

    store.before = other_writer
    await _user(store).edit(_ctx(), "user", "prefs.md", "likes tea", "likes coffee")
    assert store.files["prefs.md"].text == "reply in Chinese\nlikes coffee\n"
    assert store.calls.count("write") == 2


async def test_mount_names_and_access_are_checked_at_the_call() -> None:
    tools = _tools(FileMount("team", FakeFileStore({"a.md": "a\n"}), "read"))
    assert (await _fails(tools.view(_ctx(), "user", "")))["error"] == "unknown_memory"
    assert (await _fails(tools.create(_ctx(), "team", "b.md", "b")))["error"] == "forbidden"


async def test_tools_are_offered_per_access_and_selection() -> None:
    user = FileMount("user", FakeFileStore(), "write")
    team = FileMount("team", FakeFileStore(), "read")

    both = _tools(user, team).get_toolset()
    assert both is not None
    definitions = {name: await tool.prepare_tool_def(_ctx()) for name, tool in both.tools.items()}
    assert list(definitions) == [f"memory_file_{key}" for key in FILE_TOOL_KEYS]
    for key in FILE_TOOL_KEYS:
        definition = definitions[f"memory_file_{key}"]
        assert definition is not None
        expected = ["user", "team"] if key in {"view", "grep"} else ["user"]
        assert definition.parameters_json_schema["properties"]["memory"]["enum"] == expected

    read_only = _tools(team).get_toolset()
    assert read_only is not None and list(read_only.tools) == ["memory_file_view", "memory_file_grep"]
    selected = _tools(user, tools=("view", "edit")).get_toolset()
    assert selected is not None and list(selected.tools) == ["memory_file_view", "memory_file_edit"]
    assert _tools(team, tools=("create",)).get_toolset() is None
    assert _tools().get_toolset() is None


@pytest.mark.parametrize("change", ["update", "delete", "move"])
@pytest.mark.parametrize("operation", ["create", "edit", "append", "move", "delete"])
async def test_source_conflicts_refuse_every_derived_mutation(change: str, operation: str) -> None:
    store = FakeFileStore({"source.md": "source v1", "target.md": "target"})
    tools = _user(store)
    await tools.view(_ctx(), "user", "source.md")
    if change == "update":
        store.put("source.md", "source v2")
    elif change == "delete":
        store.remove("source.md")
    else:
        await store.move("source.md", "moved.md", expected="v1", origin=ORIGIN)
    before = dict(store.files)
    calls = {
        "create": lambda: tools.create(_ctx(), "user", "derived.md", "derived from v1"),
        "edit": lambda: tools.edit(_ctx(), "user", "target.md", "target", "derived from v1"),
        "append": lambda: tools.append(_ctx(), "user", "target.md", "derived from v1"),
        "move": lambda: tools.move(_ctx(), "user", "target.md", "derived.md"),
        "delete": lambda: tools.delete(_ctx(), "user", "target.md", "v2"),
    }
    refused = await _fails(calls[operation]())
    assert refused["error"] == "read_conflict"
    assert "source.md" in refused["message"]
    assert store.files == before


@pytest.mark.parametrize("read", ["view", "grep", "list", "missing"])
async def test_model_visible_file_observations_are_dependencies(read: str) -> None:
    store = FakeFileStore({"source.md": "source", "nested/unseen.md": "unseen"})
    tools = _user(store)
    if read == "view":
        await tools.view(_ctx(), "user", "source.md")
    elif read == "grep":
        await tools.grep(_ctx(), "user", "source")
    elif read == "list":
        await tools.view(_ctx(), "user")
    else:
        await _fails(tools.view(_ctx(), "user", "missing.md"))
    store.put("nested/unseen.md", "an unrelated change")
    await tools.create(_ctx(), "user", "allowed.md", "allowed")
    store.put("missing.md" if read == "missing" else "source.md", "changed")
    refused = await _fails(tools.create(_ctx(), "user", "refused.md", "stale"))
    assert refused["error"] == "read_conflict"
    assert "refused.md" not in store.files


async def test_checkpoint_restoration_keeps_observed_and_pending_versions() -> None:
    store = FakeFileStore({"source.md": "v1"})
    state = AgentContextState()
    reads = FileMemoryReads(state)
    tools = _tools(FileMount("user", store, "write"), reads=reads, advance=False)
    await tools.view(_ctx(), "user", "source.md")
    await reads.deliver()
    store.put("source.md", "v2")
    await tools.view(_ctx(), "user", "source.md")
    restored = FileMemoryReads(AgentContextState(await state.snapshot()))
    tools = _tools(FileMount("user", store, "write"), reads=restored, advance=False)
    refused = await _fails(tools.create(_ctx(), "user", "derived.md", "from v1"))
    assert refused["error"] == "read_conflict"
    await restored.deliver()
    await tools.create(_ctx(), "user", "derived.md", "from v2")

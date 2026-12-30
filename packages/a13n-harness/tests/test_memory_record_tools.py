from __future__ import annotations

import json
from collections.abc import Awaitable
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import pytest
from a13n_harness.capabilities import RECORD_TOOL_KEYS, RecordMount, RecordToolKey
from a13n_harness.context import AgentContext
from a13n_harness.providers.memory import SUPERMEMORY, MemoryStoreError
from a13n_harness.tools.metadata import (
    HARNESS_TOOL_METADATA_KEY,
    RECOVERY_RETRY_SAFE_METADATA_KEY,
    ToolOutputPolicy,
)
from a13n_harness.toolsets.memory_records import MemoryRecordToolset
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed

from .memory_helpers import FakeRecordStore

pytestmark = pytest.mark.anyio


def _tools(
    *mounts: RecordMount, record_chars: int = 8000, tools: tuple[RecordToolKey, ...] = RECORD_TOOL_KEYS
) -> MemoryRecordToolset:
    return MemoryRecordToolset(mounts, record_chars=record_chars, tools=tools)


def _ctx() -> RunContext[AgentContext]:
    return cast(RunContext[AgentContext], SimpleNamespace(tool_call_id="call-1"))


async def _fails(call: Awaitable[object]) -> dict[str, Any]:
    with pytest.raises(ToolFailed) as caught:
        await call
    return json.loads(caught.value.message)


async def test_search_and_list_return_records_of_the_memory() -> None:
    store = FakeRecordStore(["likes tea", "works in Berlin", "prefers short answers"])
    tools = _tools(RecordMount("facts", store, "read"))

    assert await tools.search(_ctx(), "facts", "drinks", limit=2) == {
        "memory": "facts",
        "records": [
            {"id": "r1", "text": "likes tea", "score": 1.0},
            {"id": "r2", "text": "works in Berlin", "score": 1.0},
        ],
    }
    assert store.searches == [("drinks", 2)]
    first = await tools.list(_ctx(), "facts", limit=2)
    assert first == {
        "memory": "facts",
        "records": [{"id": "r1", "text": "likes tea"}, {"id": "r2", "text": "works in Berlin"}],
        "next_cursor": "2",
    }
    assert await tools.list(_ctx(), "facts", limit=2, cursor="2") == {
        "memory": "facts",
        "records": [{"id": "r3", "text": "prefers short answers"}],
        "next_cursor": None,
    }


async def test_writes_add_update_and_delete_records() -> None:
    store = FakeRecordStore(["likes tea"])
    tools = _tools(RecordMount("facts", store, "write"))

    assert await tools.add(_ctx(), "facts", "works in Berlin") == {"memory": "facts", "id": "r2"}
    assert await tools.update(_ctx(), "facts", "r1", "likes coffee") == {"memory": "facts", "id": "r1"}
    assert await tools.delete(_ctx(), "facts", "r2") == {"memory": "facts", "id": "r2", "deleted": True}
    assert store.records == {"r1": "likes coffee"}


@pytest.mark.parametrize("text", ["   ", "x" * 11])
async def test_a_record_is_not_blank_and_within_the_character_limit(text: str) -> None:
    store = FakeRecordStore(["likes tea"])
    tools = _tools(RecordMount("facts", store, "write"), record_chars=10)

    assert (await _fails(tools.add(_ctx(), "facts", text)))["error"] == "invalid_text"
    assert (await _fails(tools.update(_ctx(), "facts", "r1", text)))["error"] == "invalid_text"
    assert store.calls == []


async def test_store_refusals_reach_the_model_as_failures() -> None:
    store = FakeRecordStore(["likes tea"])
    tools = _tools(RecordMount("facts", store, "write"))

    failure = await _fails(tools.delete(_ctx(), "facts", "r9"))
    assert failure == {"error": "record_not_found", "message": "No record 'r9' in this memory."}

    async def unconfirmed(operation: str) -> None:
        raise MemoryStoreError("write_unconfirmed", "The backend did not confirm the write.")

    store.before = unconfirmed
    assert (await _fails(tools.add(_ctx(), "facts", "likes coffee")))["error"] == "write_unconfirmed"
    assert store.calls.count("add") == 1


async def test_mount_names_and_access_are_checked_at_the_call() -> None:
    tools = _tools(RecordMount("team", FakeRecordStore(["rule"]), "read"))
    assert (await _fails(tools.search(_ctx(), "user", "rule")))["error"] == "unknown_memory"
    assert (await _fails(tools.add(_ctx(), "team", "another rule")))["error"] == "forbidden"
    assert (await _fails(tools.delete(_ctx(), "team", "r1")))["error"] == "forbidden"


async def test_tools_are_offered_per_access_and_selection() -> None:
    facts = RecordMount("facts", FakeRecordStore(), "write")
    team = RecordMount("team", FakeRecordStore(), "read")

    both = _tools(facts, team).get_toolset()
    assert both is not None
    definitions = {name: await tool.prepare_tool_def(_ctx()) for name, tool in both.tools.items()}
    common = ("search", "list", "add", "update", "delete")
    assert list(definitions) == [f"memory_record_{key}" for key in common]
    for key in common:
        definition = definitions[f"memory_record_{key}"]
        assert definition is not None
        expected = ["facts", "team"] if key in {"search", "list"} else ["facts"]
        assert definition.parameters_json_schema["properties"]["memory"]["enum"] == expected

    read_only = _tools(team).get_toolset()
    assert read_only is not None and list(read_only.tools) == ["memory_record_search", "memory_record_list"]
    selected = _tools(facts, tools=("search", "add")).get_toolset()
    assert selected is not None and list(selected.tools) == ["memory_record_search", "memory_record_add"]
    assert _tools(team, tools=("add",)).get_toolset() is None
    assert _tools().get_toolset() is None


async def test_sm_get_profile_only_addresses_supermemory_mounts() -> None:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "POST" and request.url.path == "/ns/alice/profile"
        assert request.headers["Authorization"] == "Bearer test"
        body = json.loads(request.content)
        assert body in ({}, {"buckets": ["work"]})
        fact = {"id": "aggregated_1", "memory": "Builds robots"}
        buckets = {"work": [fact], "hobbies": []}
        return httpx2.Response(200, json={"profile": {"static": [fact], "dynamic": [], "buckets": buckets}})

    async with (
        httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as http,
        SUPERMEMORY.open({}, {"api_key": "test"}, namespace="alice", http=http) as store,
    ):
        profile = RecordMount("personal", store, "read", recall=False)
        other = RecordMount("other", FakeRecordStore(), "write")
        tools = _tools(profile, other, tools=("sm_get_profile",))
        toolset = tools.get_toolset()
        assert toolset is not None and list(toolset.tools) == ["sm_get_profile"]
        tool = toolset.tools["sm_get_profile"]
        definition = await tool.prepare_tool_def(_ctx())
        assert definition is not None
        assert definition.parameters_json_schema["properties"]["memory"]["enum"] == ["personal"]
        assert (tool.metadata or {})[RECOVERY_RETRY_SAFE_METADATA_KEY]
        assert (tool.metadata or {})[HARNESS_TOOL_METADATA_KEY].tool_id == "memory.record.sm_get_profile"
        assert await tools.sm_get_profile(_ctx(), "personal", ["work"]) == {
            "memory": "personal",
            "profile": {"static": ["Builds robots"], "dynamic": [], "buckets": {"work": ["Builds robots"]}},
        }
        assert "hobbies" in json.dumps(await tools.sm_get_profile(_ctx(), "personal"))
        for name in ("other", "alice"):
            assert (await _fails(tools.sm_get_profile(_ctx(), name)))["error"] == "unknown_memory"
        assert (await _fails(tools.sm_get_profile(_ctx(), "personal", ["static"])))["error"] == "invalid_buckets"
        assert _tools(other, tools=("sm_get_profile",)).get_toolset() is None


async def test_tool_metadata_declares_identity_output_and_recovery() -> None:
    toolset = _tools(RecordMount("facts", FakeRecordStore(), "write")).get_toolset()
    assert toolset is not None
    for key in ("search", "list", "add", "update", "delete"):
        tool = toolset.tools[f"memory_record_{key}"]
        metadata = (tool.metadata or {})[HARNESS_TOOL_METADATA_KEY]
        reads = key in {"search", "list"}
        assert metadata.tool_id == f"memory.record.{key}"
        assert isinstance(metadata.output_policy, ToolOutputPolicy)
        assert metadata.output_policy.overflow == "truncate"
        assert (tool.metadata or {}).get(RECOVERY_RETRY_SAFE_METADATA_KEY, False) is reads


async def test_record_metadata_options_are_mount_specific() -> None:
    plain = RecordMount("other", FakeRecordStore(), "write")
    plain_tools = _tools(plain).get_toolset()
    assert plain_tools is not None
    async with SUPERMEMORY.open({}, {"api_key": "test"}, namespace="alice") as store:
        tools = _tools(plain, RecordMount("personal", store, "write"))
        both = tools.get_toolset()
        assert both is not None
        for name, option in (
            ("memory_record_search", "filter"),
            ("memory_record_add", "metadata"),
            ("memory_record_update", "metadata"),
        ):
            original = await plain_tools.tools[name].prepare_tool_def(_ctx())
            mixed = await both.tools[name].prepare_tool_def(_ctx())
            assert original and mixed
            assert option not in original.parameters_json_schema["properties"]
            assert "personal" in mixed.parameters_json_schema["properties"][option]["description"]
        predicate = {"field": "project", "operator": "eq", "value": "atlas"}
        assert (await _fails(tools.search(_ctx(), "other", "billing", filter=predicate)))["error"] == "invalid_filter"
        assert (await _fails(tools.add(_ctx(), "other", "Billing", metadata={"project": "atlas"})))[
            "error"
        ] == "invalid_metadata"
        assert not plain.store.calls

"""Runs with mounted record memories: recall at a run's first input, the record tools a mount offers, memories a
run skips, and the per-call recheck of the run, the memory and its provider."""

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from a13n_harness.providers.memory import MemoryStoreError
from a13n_service.distribution import OSS
from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError
from a13n_service.runs.claim import claim
from a13n_service.runs.memories.execution import record_memory_capability, resolve_memories
from a13n_service.runs.tables import RunRow
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, ExecutionAuthority, Grant, Principal

from .conftest import domain_http
from .records_support import BACKEND, create_record_memory, with_fake_records
from .test_providers import Replying, serving
from .test_runs_memory import text, tool_names, tool_result

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(runtime):
    async with domain_http(runtime, *OSS.routers) as served:
        yield served


RECALL = '<memory-recall memory="facts" trust="untrusted">'
RECORD_TOOLS = {f"memory_record_{key}" for key in ("search", "list", "add", "update", "delete")}


async def facts(service: SimpleNamespace, *texts: str) -> dict[str, Any]:
    """A record memory of the fake provider holding `texts`."""
    memory = await create_record_memory(service, await with_fake_records(service))
    BACKEND.seed(memory["namespace"], *texts)
    return memory


def mount(memory: dict[str, Any], access: str = "write", **fields: Any) -> dict[str, Any]:
    return {"name": "facts", "memory_id": memory["id"], "access": access, **fields}


def memory_tools(request: dict[str, Any]) -> set[str]:
    return {name for name in tool_names(request) if name.startswith("memory_")}


async def test_a_run_recalls_at_its_first_input_and_writes_through_the_tools(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    memory = await facts(service, "likes green tea", "lives in Lisbon")
    namespace = memory["namespace"]
    agent = await runs_kit.create_agent(service, scripted_model)
    add = {"memory": "facts", "text": "prefers window seats"}
    scripted_model.call("memory_record_add", add, call_id="call_add")
    scripted_model.say("Noted")
    started = await runs_kit.start_thread(service, agent, "Which tea do I like?", memories=[mount(memory)])
    await (await runs_kit.attempt(service))

    first, second = await scripted_model.request(), await scripted_model.request()
    recalled = text(first)
    assert RECALL in recalled and "likes green tea" in recalled and "lives in Lisbon" not in recalled
    assert memory_tools(first) == RECORD_TOOLS
    # The recalled records are part of the input's history; the tool results' request recalls nothing new.
    assert text(second).count(RECALL) == 1
    assert '"id"' in tool_result(second, "call_add")
    assert "prefers window seats" in BACKEND.texts(namespace)
    assert [call for call in BACKEND.calls if call[0] != "search"] == [("add", namespace)]
    assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"
    page = (await service.client.get(f"{service.api}/memories/{memory['id']}/records")).json()["items"]
    saved = next(item for item in page if item["text"] == "prefers window seats")
    source = saved["provenance"]["created"]
    assert source["run_id"] == started["run"]["id"]
    assert source["principal_id"] == service.tenant.principal_id
    assert source["attempt_id"].startswith("rat_")
    assert source["tool_call_id"] == "call_add"
    assert saved["provenance"]["content_matches"] is True
    assert all(item["provenance"] is None for item in page if item != saved)


async def test_a_mount_and_the_toolset_limit_recall_and_tools(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    memory = await facts(service, "likes green tea")
    model = await runs_kit.create_model(service, scripted_model)
    no_list = {"memory": {"tools": {"record_list": {"enabled": False}}}}
    reader = await runs_kit.add_agent(service, "reader", model, toolsets=no_list)
    scripted_model.say("Read")
    await runs_kit.start_thread(service, reader, "Which tea?", memories=[mount(memory, "read", recall=False)])
    await (await runs_kit.attempt(service))
    request = await scripted_model.request()
    assert RECALL not in text(request) and memory_tools(request) == {"memory_record_search"}
    assert BACKEND.calls == []

    # Without the toolset the run still recalls, with no tool.
    silent = await runs_kit.add_agent(service, "silent", model, toolsets={"memory": {"enabled": False}})
    scripted_model.say("Quiet")
    await runs_kit.start_thread(service, silent, "Which tea?", memories=[mount(memory)])
    await (await runs_kit.attempt(service))
    request = await scripted_model.request()
    assert RECALL in text(request) and memory_tools(request) == set()


async def test_a_failing_recall_or_an_unusable_memory_does_not_fail_the_run(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    memory = await facts(service, "likes green tea")
    agent = await runs_kit.create_agent(service, scripted_model)
    BACKEND.failing["search"] = "unavailable"
    scripted_model.say("No recall")
    started = await runs_kit.start_thread(service, agent, "Which tea?", memories=[mount(memory)])
    await (await runs_kit.attempt(service))
    request = await scripted_model.request()
    assert RECALL not in text(request) and memory_tools(request) == RECORD_TOOLS
    assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"

    # A disabled provider leaves the memory out of the run altogether.
    provider_item = f"{service.api}/memory-providers/{memory['provider_id']}"
    provider = (await service.client.get(provider_item)).json()
    disabled = await service.client.patch(provider_item, json={"enabled": False}, headers=runs_kit.if_match(provider))
    assert disabled.status_code == 200, disabled.text
    scripted_model.say("No memory")
    started = await runs_kit.start_thread(service, agent, "Which tea?", memories=[mount(memory)])
    await (await runs_kit.attempt(service))
    request = await scripted_model.request()
    assert RECALL not in text(request) and memory_tools(request) == set()
    assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"


async def test_profile_reads_recheck_the_provider_on_a_read_only_mount(service, scripted_model, runs_kit) -> None:
    calls: list[str] = []

    class Profile(Replying):
        def do_POST(self) -> None:
            calls.append(self.path)
            self.reply(200, b'{"profile":{"static":[],"dynamic":[{"memory":"Learning French"}],"buckets":{}}}')

    with serving(Profile) as port:
        config = {"base_url": f"http://127.0.0.1:{port}"}
        provider = (
            await service.client.post(
                f"{service.api}/memory-providers",
                json={"name": "SM", "type": "supermemory", "config": config, "credential": {"api_key": "test"}},
            )
        ).json()
        memory = (
            await service.client.post(
                f"{service.api}/memories",
                json={"name": "Facts", "type": "supermemory", "provider_id": provider["id"]},
            )
        ).json()
        agent = await runs_kit.create_agent(service, scripted_model)
        gate = asyncio.Event()
        scripted_model.call("sm_get_profile", {"memory": "facts"}, call_id="first")
        scripted_model.call("sm_get_profile", {"memory": "facts"}, call_id="again", gate=gate)
        scripted_model.say("Done")
        await runs_kit.start_thread(service, agent, "My profile", memories=[mount(memory, "read", recall=False)])
        running = await runs_kit.attempt(service)
        assert "sm_get_profile" in tool_names(await scripted_model.request())
        assert "Learning French" in tool_result(await scripted_model.request(), "first")
        disabled = await service.client.patch(
            f"{service.api}/memory-providers/{provider['id']}",
            json={"enabled": False},
            headers=runs_kit.if_match(provider),
        )
        assert disabled.status_code == 200, disabled.text
        gate.set()
        await running
        assert "unavailable" in tool_result(await scripted_model.request(), "again")
        assert calls == [f"/ns/{memory['namespace']}/profile"]


async def test_a_transport_failure_reaches_the_model_as_a_store_error(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    memory = await facts(service, "likes green tea")
    agent = await runs_kit.create_agent(service, scripted_model)
    # A refused connection, and an answer the Service's transport cuts off at `providers.response_bytes`.
    BACKEND.failing.update(
        search=httpx2.ConnectError("refused"), add=ServiceError("payload_too_large", "The answer is too large.")
    )
    scripted_model.call("memory_record_add", {"memory": "facts", "text": "prefers window seats"}, call_id="call_add")
    scripted_model.call("memory_record_search", {"memory": "facts", "query": "tea"}, call_id="call_search")
    scripted_model.say("Done")
    started = await runs_kit.start_thread(service, agent, "Which tea?", memories=[mount(memory)])
    await (await runs_kit.attempt(service))
    first, second, third = [await scripted_model.request() for _ in range(3)]
    assert RECALL not in text(first)
    assert "write_unconfirmed" in tool_result(second, "call_add")
    assert "unavailable" in tool_result(third, "call_search")
    assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"


async def test_a_record_memory_deleted_mid_run_refuses_its_next_call(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    await runs_kit.pause_sweeps(service)
    memory = await facts(service, "likes green tea")
    agent = await runs_kit.create_agent(service, scripted_model)
    gate = asyncio.Event()
    scripted_model.call("memory_record_list", {"memory": "facts"}, call_id="call_list", gate=gate)
    scripted_model.say("Gone")
    await runs_kit.start_thread(service, agent, "list them", memories=[mount(memory)])
    running = await runs_kit.attempt(service)
    await scripted_model.request()
    deleted = await service.client.delete(f"{service.api}/memories/{memory['id']}", headers=runs_kit.if_match(memory))
    assert deleted.status_code == 204, deleted.text
    gate.set()
    await running
    assert "memory_deleted" in tool_result(await scripted_model.request(), "call_list")
    assert [call[0] for call in BACKEND.calls] == ["search"]


async def test_record_store_calls_recheck_the_run_and_the_provider(service, scripted_model, runs_kit) -> None:
    await runs_kit.pause_sweeps(service)
    memory = await facts(service, "likes green tea")
    agent = await runs_kit.create_agent(service, scripted_model)
    await runs_kit.start_thread(service, agent, "tea", memories=[mount(memory)])
    (lease,) = await claim(service.runtime, worker_id="memory-test", worker_build="test", limit=1)
    tenant = service.tenant
    viewer = Principal(
        tenant.principal_id, "user", (Grant(tenant.organization_id, tenant.workspace_id, BUILT_IN_ROLES["viewer"]),)
    )
    authority = ExecutionAuthority(
        principal_id=tenant.principal_id,
        organization_id=tenant.organization_id,
        workspace_id=tenant.workspace_id,
        verbs=frozenset({"read", "run"}),
    )
    async with short_session(service.runtime.storage) as session:
        run = await session.get_one(RunRow, lease.run_id)
        planned = await resolve_memories(session, run)
    async with record_memory_capability(
        service.runtime,
        planned,
        lease=lease,
        principal=viewer,
        authority=authority,
        tools=("search", "add"),
    ) as capability:
        assert capability is not None
        [store] = [item.store for item in capability.mounts]
        assert [record.text for record in await store.search("green tea", limit=5)] == ["likes green tea"]
        with pytest.raises(MemoryStoreError) as refused:
            await store.add("prefers window seats")
        assert refused.value.code == "forbidden"

        provider_item = f"{service.api}/memory-providers/{memory['provider_id']}"
        provider = (await service.client.get(provider_item)).json()
        headers = {"if-match": f'"{provider["id"]}:{provider["version"]}"'}
        assert (await service.client.patch(provider_item, json={"enabled": False}, headers=headers)).status_code == 200
        with pytest.raises(MemoryStoreError) as disabled:
            await store.search("green tea", limit=5)
        assert disabled.value.code == "unavailable"
    assert BACKEND.calls == [("search", memory["namespace"])]


async def test_record_memory_uses_the_accepted_run_configuration(service, scripted_model, runs_kit, monkeypatch):
    from contextlib import asynccontextmanager
    from urllib.parse import urlsplit

    from a13n_service.runs.memories import execution

    memory = await facts(service, "likes green tea")
    configuration = {
        "allowed_hosts": [urlsplit(scripted_model.url).hostname],
        "extensions": {"example.reader": {"images": True}},
    }
    native = execution.open_record_store
    seen = []

    @asynccontextmanager
    async def capture(runtime, provider, namespace, *, configuration=None):
        seen.append(configuration.model_dump(mode="json"))
        async with native(runtime, provider, namespace, configuration=configuration) as store:
            yield store

    monkeypatch.setattr(execution, "open_record_store", capture)
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.say("Noted")
    started = await runs_kit.start_thread(
        service, agent, "tea", memories=[mount(memory)], options={"configuration": configuration}
    )
    accepted = started["run"]["options"]["configuration"]
    assert accepted == {**configuration, "private_network_access": "allow_local"}
    await (await runs_kit.attempt(service))
    assert seen == [accepted]


async def test_reply_sources_match_live_end_and_saved_history(service, scripted_model, runs_kit):
    import hashlib
    import json

    from a13n_service.runs.stream import stream_key

    memory = await facts(service, "likes green tea", "lives in Lisbon")
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.say("Have some tea")
    started = await runs_kit.start_thread(service, agent, "tea", memories=[mount(memory)])
    await (await runs_kit.attempt(service))
    run_id = started["run"]["id"]
    result = await runs_kit.get_run(service, run_id)
    assert result["status"] == "completed", result
    items = (await runs_kit.items(service, run_id))["items"]
    [reply] = [item for item in items if item["kind"] == "text_message" and item["content"].get("role") == "assistant"]
    [source] = reply["content"]["memory_sources"]
    assert source["memory_id"] == memory["id"] and source["memory"] == "facts"
    [record] = source["records"]
    assert BACKEND.records[record["id"]] == (memory["namespace"], "likes green tea")
    assert record["sha256"] == hashlib.sha256(b"likes green tea").hexdigest()
    entries = await service.runtime.redis.xrange(stream_key(result["thread_id"]))
    ends = [
        json.loads(fields["item"])
        for _, fields in entries
        if "event" in fields and json.loads(fields["event"])["type"] == "TEXT_MESSAGE_END"
    ]
    [live] = [change for patch in ends for change in patch["changes"] if change.get("id") == reply["id"]]
    assert live["set"]["memory_sources"] == reply["content"]["memory_sources"]
    calls = list(BACKEND.calls)
    BACKEND.records[record["id"]] = (memory["namespace"], "now prefers coffee")
    again = (await runs_kit.items(service, run_id))["items"]
    assert next(item for item in again if item["id"] == reply["id"]) == reply
    assert BACKEND.calls == calls  # No search or provider read while loading history.

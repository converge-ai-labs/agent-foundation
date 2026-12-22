"""Platform admission and deferred writes preserve the reviewed execution boundary."""

import json
import re
from dataclasses import replace

import pytest
from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity, source_tool_id
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.platform import PLATFORM_GROUPS
from a13n_service.runs.platform_tokens import issue
from a13n_service.runs.platform_tools import PlatformToolset

from .conftest import add_agent
from .mcp_support import key
from .mcp_support import rpc as external_rpc
from .platform_support import call, client, rpc
from .test_platform_tools import lease_for

pytestmark = pytest.mark.anyio


async def test_run_credentials_admit_only_internal_platform_transport(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset(PLATFORM_GROUPS))
    async with client(service, {"secret": token}) as http:
        assert (await rpc(http, "tools/list")).status_code == 200
        assert (await external_rpc(http, "tools/list")).status_code == 401
        # Direct Service operations reject before routing, validation or effects.
        # The exact signed callback ignores Service credentials and authenticates its sender separately.
        import asyncio

        checks = [
            (method, template, re.sub(r"\{[^}]+\}", "unavailable", template))
            for template, operations in service.app.openapi()["paths"].items()
            for method in operations.keys() & {"get", "post", "put", "patch", "delete", "head", "options"}
        ]
        for start in range(0, len(checks), 24):
            batch = checks[start : start + 24]
            responses = await asyncio.gather(*(http.request(method, path) for method, _, path in batch))
            for (method, template, path), response in zip(batch, responses, strict=True):
                if (method, template) == ("post", "/api/v1/connector-webhooks/{provider_id}"):
                    assert response.status_code == 404, response.text  # Provider lookup, not Run authority.
                else:
                    assert response.status_code == 403, (method, path, response.text)
        assert (await http.post("/api/v1/connector-webhooks/unavailable/extra")).status_code == 403
        for path in ("/healthz", "/api/v1/openapi.json", "/api/v1/connector-webhooks/unavailable"):
            assert (await http.get(path)).status_code == 403
    async with client(service, await key(service)) as http:
        assert (await external_rpc(http, "tools/list")).status_code == 200
        assert (await rpc(http, "tools/list")).status_code == 401
        assert (await rpc(http, "tools/call", name="list_agents", arguments={})).status_code == 401


async def test_invalid_tool_calls_fail_before_business_effects(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    lease, agent, _ = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset(PLATFORM_GROUPS))
    async with client(service, {"secret": token}) as http:
        before = await call(http, "list_agents")
        for name, arguments in (
            ("nonexistent_tool", {}),
            ("create_agent", {"request_body": {"name": "Wrapped request"}}),
            ("update_agent_metadata", {"agent_id": agent["id"], "description": "Unversioned write"}),
        ):
            rejected = await rpc(http, "tools/call", name=name, arguments=arguments)
            assert rejected.json()["result"]["isError"], rejected.text
        rejected = await call(
            http,
            "update_agent_configuration",
            agent_id=agent["id"],
            expected_version="v",
            toolsets={"web": {"tools": {"search": {"config": {"backends": [new_object_id("wprov"), "native"]}}}}},
        )
        assert rejected["error"]["code"] == "invalid_argument"
        assert rejected["error"]["fields"] == [
            {
                "path": ["toolsets", "web", "tools", "search", "config", "backends"],
                "type": "value_error",
                "message": "The native Web backend must be first",
            }
        ]
        assert (await call(http, "list_agents"))["items"] == before["items"]
        unchanged = await call(http, "get_agent", agent_id=agent["id"])
        assert unchanged["version"] == agent["version"]
        assert unchanged["description"] != "Unversioned write"


@pytest.mark.parametrize("proxy", [False, True])
async def test_invalid_writes_are_corrected_before_approval(service, scripted_model, runs_kit, proxy):
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(
        service,
        scripted_model,
        toolsets={"agents": {}, "schedules": {}},
        tool_search={"automatic": {}} if proxy else None,
    )

    def submit(group, name, arguments, call_id):
        if proxy:
            scripted_model.call("call_tool", {"group": group, "tool": name, "arguments": arguments}, call_id=call_id)
        else:
            scripted_model.call(name, arguments, call_id=call_id)

    schedule_id = new_object_id("sch")
    submit(
        "schedules",
        "update_schedule",
        {
            "schedule_id": schedule_id,
            "expected_version": f"{schedule_id}:1",
            "options": {"max_usage": {"cost_limit": 100}},
        },
        "budget",
    )

    def edit(backends):
        return {
            "agent_id": agent["id"],
            "expected_version": f"{agent['id']}:{agent['version']}",
            "toolsets": {"web": {"tools": {"search": {"config": {"backends": backends}}}}},
        }

    submit("agents", "update_agent_configuration", edit([new_object_id("wprov"), "native"]), "order")
    submit("agents", "update_agent_configuration", edit([]), "missing")
    corrected = edit(["native"])
    submit("agents", "update_agent_configuration", corrected, "corrected")
    async with runs_kit.platform_runtime(service) as runtime:
        submitted = await runs_kit.start_thread(service, agent, "configure web search")
        await (await runs_kit.attempt(service, runtime=runtime))
        waiting = await runs_kit.get_run(service, submitted["run"]["id"])
        assert waiting["status"] == "waiting", waiting
        [approval] = waiting["pending"]["approvals"]
        assert approval["tool_name"] == "update_agent_configuration"
        assert approval["arguments"] == corrected
        requests = [scripted_model.requests.get_nowait() for _ in range(4)]
        replies = {m["tool_call_id"]: m["content"] for m in requests[-1]["messages"] if m["role"] == "tool"}
        assert "extra_forbidden" in replies["budget"] and "requests" in replies["budget"]
        assert "The native Web backend must be first" in replies["order"]
        assert "at least one backend is required" in replies["missing"]
        assert "missing-sentinel" not in replies["order"] and "function-after" not in replies["order"]


@pytest.mark.parametrize("boundary", ["stale_version", "old_source"])
async def test_reviewed_write_never_rebinds_target_delta_version_or_source(
    service, scripted_model, runs_kit, monkeypatch, boundary
):
    await runs_kit.pause_sweeps(service)
    target = await runs_kit.create_agent(service, scripted_model)
    editor = await add_agent(service, "Editor", "scripted", toolsets={"agents": {"enabled": True}})
    arguments = {
        "agent_id": target["id"],
        "expected_version": f"{target['id']}:{target['version']}",
        "description": "Reviewed delta",
    }
    original = PlatformToolset.get_tools

    async def old_identity(self, ctx):
        tools = await original(self, ctx)
        tool = tools["update_agent_metadata"]
        tools["update_agent_metadata"] = replace(
            tool,
            tool_def=replace(
                tool.tool_def,
                metadata={
                    **tool.tool_def.metadata,
                    TOOL_IDENTITY_KEY: ToolIdentity(
                        source_tool_id("platform", "update_agent_metadata", kind="mcp"), "ask"
                    ),
                },
            ),
        )
        return tools

    if boundary == "old_source":
        monkeypatch.setattr(PlatformToolset, "get_tools", old_identity)
    scripted_model.call("update_agent_metadata", arguments, call_id="write")
    async with runs_kit.platform_runtime(service) as runtime:
        submitted = await runs_kit.start_thread(service, editor, "apply the reviewed change")
        await (await runs_kit.attempt(service, runtime=runtime))
        waiting = await runs_kit.get_run(service, submitted["run"]["id"])
        assert waiting["status"] == "waiting", waiting
        approval = waiting["pending"]["approvals"][0]
        assert approval["tool_call_id"] == "write"
        assert approval["arguments"] == arguments
        if boundary == "stale_version":
            changed = await service.client.patch(
                f"/api/v1/agents/{target['id']}",
                json={"description": "Concurrent change"},
                headers={"if-match": f'"{target["id"]}:{target["version"]}"'},
            )
            assert changed.status_code == 200, changed.text
            expected = changed.json()
        else:
            expected = target
            monkeypatch.setattr(PlatformToolset, "get_tools", original)
        scripted_model.say("Finished checking the outcome")
        resumed = await service.client.post(
            f"/api/v1/runs/{waiting['id']}/resume",
            json={"approvals": {"write": {"action": "approve"}}, "calls": {}},
            headers=runs_kit.fresh_key(),
        )
        assert resumed.status_code == 201, resumed.text
        await (await runs_kit.attempt(service, runtime=runtime))
        actual = (await service.client.get(f"/api/v1/agents/{target['id']}")).json()
        assert actual["version"] == expected["version"]
        assert actual["description"] == expected["description"]
        requests = []
        while not scripted_model.requests.empty():
            requests.append(scripted_model.requests.get_nowait())
        if boundary == "stale_version":
            assert "precondition_failed" in json.dumps(requests)
        else:
            resumed_run = await runs_kit.get_run(service, resumed.json()["id"])
            assert resumed_run["status"] == "failed", resumed_run
            assert "pending target identity changed" in json.dumps(resumed_run), resumed_run


async def test_unknown_write_response_is_not_replayed(service, scripted_model, runs_kit, monkeypatch):
    import httpx2

    await runs_kit.pause_sweeps(service)
    target = await runs_kit.create_agent(service, scripted_model)
    editor = await add_agent(service, "Editor", "scripted", toolsets={"agents": {"enabled": True}})
    scripted_model.call(
        "update_agent_metadata",
        {
            "agent_id": target["id"],
            "expected_version": f"{target['id']}:{target['version']}",
            "description": "Committed before disconnect",
        },
        call_id="write",
    )
    sends = 0
    original = httpx2.AsyncClient.send

    async def lose_response(self, request, *args, **kwargs):
        nonlocal sends
        response = await original(self, request, *args, **kwargs)
        if request.url.path == "/api/v1/platform-tools/" and request.method == "POST":
            body = json.loads(request.content)
            if body.get("method") == "tools/call" and body.get("params", {}).get("name") == "update_agent_metadata":
                sends += 1
                # Drain the real successful response: the business mutation is committed.
                await response.aread()
                await response.aclose()
                raise httpx2.ReadError("Response lost after committed write", request=request)
        return response

    async with runs_kit.platform_runtime(service) as runtime:
        submitted = await runs_kit.start_thread(service, editor, "make the change")
        await (await runs_kit.attempt(service, runtime=runtime))
        waiting = await runs_kit.get_run(service, submitted["run"]["id"])
        assert waiting["status"] == "waiting", waiting
        monkeypatch.setattr(httpx2.AsyncClient, "send", lose_response)
        scripted_model.say("The response was lost; inspect before retrying")
        resumed = await service.client.post(
            f"/api/v1/runs/{waiting['id']}/resume",
            json={"approvals": {"write": {"action": "approve"}}, "calls": {}},
            headers=runs_kit.fresh_key(),
        )
        assert resumed.status_code == 201, resumed.text
        await (await runs_kit.attempt(service, runtime=runtime))
        assert sends == 1
        actual = (await service.client.get(f"/api/v1/agents/{target['id']}")).json()
        assert actual["description"] == "Committed before disconnect"
        assert actual["version"] == target["version"] + 1

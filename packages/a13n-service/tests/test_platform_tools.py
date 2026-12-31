"""Run-scoped MCP operations keep their authority through discovery, HTTP and recovery."""

import asyncio
import json
from dataclasses import replace

import pytest
from a13n_service.api_tools import tool_name
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import now, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.platform import PLATFORM_GROUPS
from a13n_service.runs.claim import claim
from a13n_service.runs.platform_tokens import issue
from a13n_service.runs.seal import LeaseExpirer
from a13n_service.runs.tables import AttemptRow, RunRow
from a13n_service.tenancy.access import reauthenticate
from a13n_service.tenancy.authorize import WorkspaceScope, allowed_verbs
from a13n_service.tenancy.tables import GrantRow, PrincipalRow, TokenRow, WorkspaceRow
from sqlalchemy import delete, select, update
from starlette.requests import Request
from starlette.responses import Response

from .platform_support import call, client, rpc
from .test_providers import models_endpoint

pytestmark = pytest.mark.anyio


async def set_role(session, service, role):
    await session.execute(delete(GrantRow).where(GrantRow.principal_id == service.tenant.principal_id))
    session.add(
        GrantRow(
            id=new_object_id("gr"),
            organization_id=service.tenant.organization_id,
            workspace_id=None,
            principal_id=service.tenant.principal_id,
            created_by_id=service.tenant.principal_id,
            role=role,
        )
    )


async def lease_for(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model)
    submitted = await runs_kit.start_thread(service, agent, "configure resources")
    (lease,) = await claim(service.runtime, worker_id="platform-test", worker_build="test", limit=1)
    return (lease, agent, submitted)


async def authenticate_token(service, token):
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/agents",
            "headers": [(b"authorization", ("Bearer " + token).encode())],
            "app": service.app,
        }
    )
    credential = await service.runtime.access.authenticator.authenticate(request, Response())
    assert credential is not None
    return credential


async def test_run_mcp_discovery_http_scope_versions_and_audit(service, scripted_model, runs_kit):
    lease, agent, _ = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset({"agents", "connections", "execution"}))
    async with client(service, {"secret": token}) as http:
        response = await rpc(http, "tools/list")
        assert response.status_code == 200, response.text
        tools = response.json()["result"]["tools"]
        assert tools and all(
            tool["_meta"]["x-a13n-platform"]["group"] in {"agents", "connections", "execution"} for tool in tools
        )
        names = {tool["name"] for tool in tools}
        paths = service.app.openapi()["paths"]
        for suffix in ("/apps", "/apps/{app}", "/apps/{app}/actions"):
            assert tool_name(paths["/api/v1/connector-providers/{provider_id}" + suffix]["get"]["operationId"]) in names
        assert tool_name(paths["/api/v1/models"]["get"]["operationId"]) not in names
        assert "search_documents" not in {tool["name"] for tool in tools}
        for name in ("search_documents", "nonexistent_tool"):
            refusal = (await rpc(http, "tools/call", name=name, arguments={"query": "agents"})).json()["result"]
            assert refusal["isError"]
            error = json.loads(refusal["content"][0]["text"])["error"]
            assert error == {
                "source": "system",
                "code": "forbidden",
                "message": "Run credential does not admit this operation.",
                "details": {},
            }
        for path in ("/api/v1/memories", "/api/v1/users/me", "/api/v1/openapi.json", "/healthz"):
            assert (await http.get(path)).status_code == 403
        assert (await http.post(f"/api/v1/runs/{lease.run_id}/cancel")).status_code == 403
        http.headers["x-workspace-id"] = "ws_another"
        assert (await rpc(http, "tools/list")).status_code == 403
        del http.headers["x-workspace-id"]
        read = await call(http, "get_agent", agent_id=agent["id"])
        etag = f"{read['id']}:{read['version']}"
        changed = await call(
            http, "update_agent_metadata", agent_id=agent["id"], expected_version=etag, description="from a run"
        )
        assert "error" not in changed, changed
        stale = await call(
            http, "update_agent_metadata", agent_id=agent["id"], expected_version=etag, description="stale"
        )
        assert stale["error"]["code"] == "precondition_failed"
        assert "source" not in stale["error"]
        listed = await call(http, "list_runs", agent_id=agent["id"], status="running", limit=1)
        assert [item["id"] for item in listed["items"]] == [lease.run_id]
        detail = await call(http, "get_run_attempt", run_id=lease.run_id, attempt_id=lease.attempt_id)
        assert "error" not in detail and "lease_token_hash" not in detail
    async with transaction(service.runtime.storage) as session:
        event = await session.scalar(
            select(AuditEventRow).where(AuditEventRow.target_id == agent["id"], AuditEventRow.action == "agent.update")
        )
        assert event.actor_id == service.tenant.principal_id
        assert event.details["execution_origin"]["run_id"] == lease.run_id
        assert event.details["execution_origin"]["attempt_id"] == lease.attempt_id
        assert event.details["execution_origin"]["request_id"]


async def test_run_provider_test_discovery_and_group_scope(service, scripted_model, runs_kit):
    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset({"providers"}))
    paths = service.app.openapi()["paths"]
    async with client(service, {"secret": token}) as http:
        discovered = (await rpc(http, "tools/list")).json()["result"]["tools"]
        tools = {tool["name"]: tool for tool in discovered}
        for kind in ("model", "environment", "connector", "web"):
            operation = paths[f"/api/v1/{kind}-providers/{{provider_id}}/test"]["post"]
            tool = tools[tool_name(operation["operationId"])]
            assert tool["_meta"]["x-a13n-platform"] == {"group": "providers", "effect": "write"}
            assert tool["annotations"]["readOnlyHint"] is False
            assert set(tool["inputSchema"]["properties"]) == {"provider_id"}
            assert tool["inputSchema"]["required"] == ["provider_id"]
        memory = paths["/api/v1/memory-providers/{provider_id}/test"]["post"]
        assert tool_name(memory["operationId"]) not in tools
        rejected = await rpc(
            http, "tools/call", name=tool_name(memory["operationId"]), arguments={"provider_id": "mp_hidden"}
        )
        assert rejected.json()["result"]["isError"]
        assert (await http.post("/api/v1/memory-providers/mp_hidden/test")).status_code == 403
    token = await issue(service.runtime, lease, frozenset({"models"}))
    operation = paths["/api/v1/model-providers/{provider_id}/test"]["post"]
    async with client(service, {"secret": token}) as http:
        discovered = (await rpc(http, "tools/list")).json()["result"]["tools"]
        assert tool_name(operation["operationId"]) not in {tool["name"] for tool in discovered}
        rejected = await rpc(
            http, "tools/call", name=tool_name(operation["operationId"]), arguments={"provider_id": "mp_hidden"}
        )
        assert rejected.json()["result"]["isError"]
        assert (await http.post("/api/v1/model-providers/mp_hidden/test")).status_code == 403


async def test_run_platform_excludes_secret_store_mutations_and_credential_refresh(service, scripted_model, runs_kit):
    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset(PLATFORM_GROUPS))
    paths = service.app.openapi()["paths"]
    async with client(service, {"secret": token}) as http:
        discovered = (await rpc(http, "tools/list")).json()["result"]["tools"]
        names = {tool["name"] for tool in discovered}
        for method, path in (
            ("post", "/api/v1/secret-stores"),
            ("patch", "/api/v1/secret-stores/{store_id}"),
            ("delete", "/api/v1/secret-stores/{store_id}"),
            ("post", "/api/v1/secret-stores/{store_id}/test"),
            ("post", "/api/v1/egress-credentials/{credential_id}/refresh"),
        ):
            assert tool_name(paths[path][method]["operationId"]) not in names
            response = await http.request(method, path.format(store_id="sstore_hidden", credential_id="ecred_hidden"))
            assert response.status_code == 403


async def test_run_token_fails_closed_after_execution_or_authority_changes(service, scripted_model, runs_kit):
    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset({"agents"}))
    credential = await authenticate_token(service, token)
    async with client(service, {"secret": token}) as http:
        assert (await rpc(http, "tools/list")).status_code == 200
        tampered = "Bearer " + token[:-12] + "AAAAAAAAAAAA"
        original_auth = http.headers["authorization"]
        http.headers["authorization"] = tampered
        assert (await rpc(http, "tools/list")).status_code == 401
        http.headers["authorization"] = original_auth
        for change in ("cancel", "revoke", "disable", "archive", "expire"):
            async with transaction(service.runtime.storage) as session:
                run = await session.get_one(RunRow, lease.run_id)
                attempt = await session.get_one(AttemptRow, lease.attempt_id)
                if change == "cancel":
                    run.cancel_requested_at = run.created_at
                elif change == "expire":
                    attempt.lease_expires_at = attempt.created_at
                elif change == "revoke":
                    await set_role(session, service, "viewer")
                elif change == "disable":
                    (await session.get_one(PrincipalRow, service.tenant.principal_id)).status = "disabled"
                elif change == "archive":
                    (await session.get_one(WorkspaceRow, service.tenant.workspace_id)).archived_at = await now(session)
            assert (await rpc(http, "tools/list")).status_code == 401, change
            async with transaction(service.runtime.storage) as session:
                with pytest.raises(ServiceError):
                    await reauthenticate(session, service.runtime.access, credential)
            if change != "expire":
                async with transaction(service.runtime.storage) as session:
                    if change == "cancel":
                        (await session.get_one(RunRow, lease.run_id)).cancel_requested_at = None
                    elif change == "revoke":
                        await set_role(session, service, "admin")
                    elif change == "disable":
                        (await session.get_one(PrincipalRow, service.tenant.principal_id)).status = "active"
                    elif change == "archive":
                        (await session.get_one(WorkspaceRow, service.tenant.workspace_id)).archived_at = None


async def test_recovered_attempt_issues_new_credentials_and_rejects_old_worker(service, scripted_model, runs_kit):
    from a13n_service.runs.attempts import LeaseLost

    await runs_kit.pause_sweeps(service)
    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    token = await issue(service.runtime, lease, frozenset({"agents"}))
    async with transaction(service.runtime.storage) as session:
        await session.execute(
            update(AttemptRow).where(AttemptRow.id == lease.attempt_id).values(lease_expires_at=AttemptRow.created_at)
        )
    await LeaseExpirer(service.runtime, batch=10)()
    async with transaction(service.runtime.storage) as session:
        run = await session.get_one(RunRow, lease.run_id)
        assert run.status == "accepted"
        run.available_at = await now(session)
    (replacement,) = await claim(service.runtime, worker_id="new-worker", worker_build="test", limit=1)
    assert replacement.attempt_id != lease.attempt_id
    async with client(service, {"secret": token}) as http:
        assert (await rpc(http, "tools/list")).status_code == 401
    with pytest.raises(LeaseLost):
        await issue(service.runtime, lease, frozenset({"agents"}))
    fresh = await issue(service.runtime, replacement, frozenset({"agents"}))
    async with client(service, {"secret": fresh}) as http:
        assert (await rpc(http, "tools/list")).status_code == 200


async def test_accepted_run_outlives_login_but_each_token_expires(service, scripted_model, runs_kit, monkeypatch):
    from datetime import timedelta

    from a13n_service.runs import platform_tokens

    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    async with transaction(service.runtime.storage) as session:
        await session.execute(
            update(TokenRow)
            .where(TokenRow.principal_id == service.tenant.principal_id)
            .values(revoked_at=await now(session))
        )
    token = await issue(service.runtime, lease, frozenset({"agents"}))
    async with client(service, {"secret": token}) as http:
        assert (await rpc(http, "tools/list")).status_code == 200
    monkeypatch.setattr(platform_tokens, "_LIFETIME", timedelta(seconds=-1))
    expired = await issue(service.runtime, lease, frozenset({"agents"}))
    async with client(service, {"secret": expired}) as http:
        assert (await rpc(http, "tools/list")).status_code == 401


async def test_run_query_filters_pages_and_attempt_ownership(service, scripted_model, runs_kit):
    lease, agent, _ = await lease_for(service, scripted_model, runs_kit)
    other = await runs_kit.start_thread(service, agent, "another run")
    token = await issue(service.runtime, lease, frozenset({"execution"}))
    async with client(service, {"secret": token}) as http:
        first = await call(http, "list_runs", agent_id=agent["id"], limit=1)
        page = first
        assert [item["id"] for item in page["items"]] == [other["run"]["id"]]
        cursor = page["next_cursor"]
        assert cursor
        second = await call(http, "list_runs", agent_id=agent["id"], limit=1, cursor=cursor)
        assert [item["id"] for item in second["items"]] == [lease.run_id]
        assert second["next_cursor"] is None
        changed = await call(http, "list_runs", status="running", limit=1, cursor=cursor)
        assert changed["error"]["code"] == "invalid_cursor"
        timestamp = other["run"]["created_at"]
        after = await call(http, "list_runs", created_after=timestamp)
        before = await call(http, "list_runs", created_before=timestamp)
        assert [item["id"] for item in after["items"]] == [other["run"]["id"]]
        assert [item["id"] for item in before["items"]] == [lease.run_id]
        wrong_parent = await call(http, "get_run_attempt", run_id=other["run"]["id"], attempt_id=lease.attempt_id)
        assert wrong_parent["error"]["code"] == "not_found"


async def test_composer_discovers_and_calls_message_text_search(service, scripted_model, runs_kit):
    lease, agent, _ = await lease_for(service, scripted_model, runs_kit)
    matching = (await runs_kit.start_thread(service, agent, "南京部署故障"))["run"]
    token = await issue(service.runtime, lease, frozenset(PLATFORM_GROUPS))
    async with client(service, {"secret": token}) as http:
        discovery = await rpc(http, "tools/list")
        assert discovery.status_code == 200, discovery.text
        tools = {tool["name"]: tool for tool in discovery.json()["result"]["tools"]}
        paths = service.app.openapi()["paths"]
        for resource, field in (("sessions", "session_id"), ("threads", "thread_id"), ("runs", "id")):
            operation = paths[f"/api/v1/{resource}"]["get"]
            tool = tools[tool_name(operation["operationId"])]
            assert "text_query" in tool["inputSchema"]["properties"]
            assert tool["_meta"]["x-a13n-platform"] == {"group": "execution", "effect": "read"}
            filters = {"agent_id": agent["id"]} if resource == "runs" else {}
            if resource == "runs":
                assert "view" not in tool["inputSchema"]["properties"]
            if resource == "sessions":
                properties = tool["inputSchema"]["properties"]
                assert properties["sort"]["enum"] == ["updated_at", "runs", "cost"]
                assert properties["direction"]["enum"] == ["asc", "desc"]
                filters = {"sort": "cost", "direction": "desc"}
            result = await call(http, f"list_{resource}", text_query="南京 故障", **filters)
            assert "error" not in result, result
            assert [row["id"] for row in result["items"]] == [matching[field]]
            missing = await call(http, f"list_{resource}", text_query="南京 missing", **filters)
            assert "error" not in missing and missing["items"] == []


async def test_new_grants_do_not_widen_accepted_run(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model)
    async with transaction(service.runtime.storage) as session:
        await set_role(session, service, "runner")
    await runs_kit.start_thread(service, agent, "read only authority")
    (lease,) = await claim(service.runtime, worker_id="platform-test", worker_build="test", limit=1)
    token = await issue(service.runtime, lease, frozenset({"agents"}))
    credential = await authenticate_token(service, token)
    assert credential.kind == "run"
    assert credential.platform.groups == frozenset({"agents"})
    assert credential.platform.run_id == lease.run_id
    assert credential.platform.attempt_id == lease.attempt_id
    async with transaction(service.runtime.storage) as session:
        await set_role(session, service, "admin")
    async with transaction(service.runtime.storage) as session:
        refreshed = await reauthenticate(session, service.runtime.access, credential)
    workspace = WorkspaceScope(service.tenant.organization_id, service.tenant.workspace_id)
    assert refreshed.confinement == workspace
    assert allowed_verbs(refreshed, workspace) == frozenset({"read", "run"})
    async with client(service, {"secret": token}) as http:
        result = await call(
            http,
            "update_agent_metadata",
            agent_id=agent["id"],
            expected_version=f'''"{agent["id"]}:{agent["version"]}"''',
            description="not authorized",
        )
        assert result["error"]["code"] == "forbidden"


async def test_composer_inspects_large_inputs_and_sensitive_field_names(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    await runs_kit.create_model(service, scripted_model)
    response = await service.client.post(f"{service.api}/agent-composer")
    assert response.status_code == 200, response.text
    groups = {
        "agents": ["create_agent", "validate_agent_configuration", "update_agent_configuration"],
        "schedules": ["create_schedule", "update_schedule"],
        "environment_templates": ["create_environment_template", "update_environment_template"],
        "egress_credentials": ["get_egress_credential"],
        "connections": ["create_connection"],
    }
    fragments = {"agents": "ToolsetSelection", "environment_templates": "DockerRecipe"}
    scripted_model.call("list_tool_groups", {}, call_id="groups")
    for group, names in groups.items():
        for name in names:
            identity = {"group": group, "tool": name}
            scripted_model.call("describe_tool", identity, call_id=name)
            if group in fragments:
                pointer = f"/parameters_json_schema/$defs/{fragments[group]}"
                scripted_model.call("describe_tool", {**identity, "pointer": pointer}, call_id=f"part-{name}")
    scripted_model.say("Done")
    async with runs_kit.platform_runtime(service) as runtime:
        submitted = await runs_kit.start_thread(service, response.json(), "Inspect configuration options")
        await (await runs_kit.attempt(service, runtime=runtime))
        assert (await runs_kit.get_run(service, submitted["run"]["id"]))["status"] == "completed"
    request = scripted_model.requests.get_nowait()
    while not scripted_model.requests.empty():
        request = scripted_model.requests.get_nowait()
    replies = {m["tool_call_id"]: json.loads(m["content"]) for m in request["messages"] if m["role"] == "tool"}
    assert replies["groups"]["next_offset"] is None
    assert {g["group"] for g in replies["groups"]["groups"]} == set(PLATFORM_GROUPS) - {"execution_control"}
    for group in fragments:
        for name in groups[group]:
            assert replies[name]["detail"] == "index"
            items = {item["pointer"]: item for item in replies[name]["items"]}
            assert "value" not in items["/parameters_json_schema/$defs"]
            assert items["/parameters_json_schema/required"]["value"]
            properties = items["/parameters_json_schema/properties"]["value"]
            part = replies[f"part-{name}"]
            assert part["detail"] == "fragment"
            if group == "environment_templates":
                assert properties["recipe"]["discriminator"]["mapping"]["docker"] == "#/$defs/DockerRecipeInput"
                assert "execution" in part["value"]["properties"]
            else:
                assert ("config" if name == "validate_agent_configuration" else "toolsets") in properties
                assert "tools" in part["value"]["properties"]
    for name in groups["schedules"]:
        assert replies[name]["detail"] == "full"
        definitions = replies[name]["tool"]["parameters_json_schema"]["$defs"]
        assert "overrides" not in definitions["TaskOptions"]["properties"]
        assert definitions["UsageLimit"]["properties"]["requests"]["maximum"] == 10000
    credential = replies["get_egress_credential"]["tool"]["parameters_json_schema"]
    assert credential["properties"]["credential_id"]["type"] == "string"
    oauth = replies["create_connection"]["tool"]["parameters_json_schema"]["$defs"]["OAuthSettings"]["properties"]
    assert oauth["grant_type"]["$ref"] == "#/$defs/OAuthGrant"
    assert oauth["token_endpoint_auth_method"]["$ref"] == "#/$defs/ClientAuthentication"


async def test_platform_catalog_is_cached_across_steps_and_handoff_but_not_runs(
    service, scripted_model, runs_kit, monkeypatch
):
    import httpx2
    from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
    from a13n_harness.capabilities import HandoffCapability
    from a13n_harness.tools.identity import ToolIdentity, source_tool_id
    from a13n_service.runs.platform_tools import platform_capability
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    lease, _, _ = await lease_for(service, scripted_model, runs_kit)
    lists = 0
    steps = 0
    original = httpx2.AsyncClient.send

    async def count_lists(self, request, *args, **kwargs):
        nonlocal lists
        if request.url.path == "/api/v1/platform-tools/" and request.method == "POST":
            if json.loads(request.content).get("method") == "tools/list":
                lists += 1
        return await original(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx2.AsyncClient, "send", count_lists)

    async def model(messages, info):
        nonlocal steps
        steps += 1
        step = (steps - 1) % 5
        if step == 4:
            yield "done"
        elif step == 2:
            # Explicit handoff restarts the internal Agent attempt within this Harness Run.
            yield {0: DeltaToolCall(name="summarize", json_args='{"content":"Continue listing agents"}')}
        else:
            if step == 3:
                assert "# Context Summary" in str(messages)
                assert f"read-{steps - 2}" not in str(messages)
                assert f"read-{steps - 3}" not in str(messages)
            assert "list_agents" in {tool.name for tool in info.function_tools}
            yield {0: DeltaToolCall(name="list_agents", json_args="{}", tool_call_id=f"read-{steps}")}

    tools = {"list_agents": ToolIdentity(source_tool_id("service-platform", "list_agents", kind="mcp"), "allow")}
    async with runs_kit.platform_runtime(service) as runtime:
        async with platform_capability(runtime, lease, tools) as capability:
            executable = HarnessBuilder().build(
                AgentSpec(),
                output_type=str,
                model=FunctionModel(stream_function=model),
                capabilities=(capability, HandoffCapability()),
            )
            for run in (1, 2):
                result = await executable.run("List agents", bindings=RunBindings.embedded())
                assert result.output_or_raise() == "done"
                assert steps == run * 5
                assert lists == run


async def test_native_platform_read_and_write_review_survive_resume(
    skill_service, scripted_model, runs_kit, listen, monkeypatch
):
    import ssl

    import httpx2
    from a13n_service.runs import platform_tools as platform_tools_module

    service = skill_service
    await runs_kit.pause_sweeps(service)
    seen_timeouts: list[tuple[object, object]] = []
    seen_tls = []
    ssl_context = ssl.create_default_context()

    def outbound_context(*, verify: bool):
        assert verify is True  # Internal MCP keeps its previous TLS policy.
        return ssl_context

    monkeypatch.setattr(platform_tools_module, "outbound_ssl_context", outbound_context)
    real_init = platform_tools_module.MCPToolset.__init__

    def capture_init(self, *args, **kwargs):
        http_client = kwargs.get("http_client")
        if http_client is not None:
            seen_timeouts.append((http_client.timeout, kwargs.get("init_timeout")))
            seen_tls.append(http_client._transport._transport._pool._ssl_context)
        return real_init(self, *args, **kwargs)

    monkeypatch.setattr(platform_tools_module.MCPToolset, "__init__", capture_init)
    schema = service.app.openapi()["paths"]
    read_name = tool_name(schema["/api/v1/agents"]["get"]["operationId"])
    write_name = "update_agent_metadata"
    disabled = tool_name(schema["/api/v1/agents/{agent_id}/archive"]["post"]["operationId"])
    agent = await runs_kit.create_agent(
        service,
        scripted_model,
        builtin_skills=["platform-operations"],
        toolsets={
            "files": {"enabled": True},
            "shell": {"enabled": False},
            "agents": {"enabled": True, "tools": {disabled: {"enabled": False}}},
        },
    )
    scripted_model.call("view", {"alias": "builtin-skills", "file_path": runs_kit.GUIDE}, call_id="guide")
    scripted_model.call(read_name, {}, call_id="read")
    scripted_model.call(
        write_name,
        {
            "agent_id": agent["id"],
            "expected_version": f'''"{agent["id"]}:{agent["version"]}"''',
            "description": "Reviewed change",
        },
        call_id="write",
    )
    first_request = True

    async def slow_control(scope, receive, send):
        nonlocal first_request
        if first_request:
            first_request = False
            await asyncio.sleep(0.05)
        await service.app(scope, receive, send)

    async with listen(slow_control) as url:
        settings = service.runtime.settings
        runtime = replace(
            service.runtime,
            settings=settings.model_copy(update={"server": settings.server.model_copy(update={"control_url": url})}),
        )
        submitted = await runs_kit.start_thread(service, agent, "inspect and update")
        await (await runs_kit.attempt(service, runtime=runtime))
        assert seen_timeouts and all(
            http_timeout == httpx2.Timeout(60) and init_timeout == 60 for http_timeout, init_timeout in seen_timeouts
        ), seen_timeouts
        run = await runs_kit.get_run(service, submitted["run"]["id"])
        assert run["status"] == "waiting", run
        offered = {tool["function"]["name"] for tool in scripted_model.requests.get_nowait()["tools"]}
        assert {read_name, write_name} <= offered and disabled not in offered
        unchanged = (await service.client.get(f"/api/v1/agents/{agent['id']}")).json()
        assert unchanged["description"] != "Reviewed change"
        scripted_model.say("Saved")
        resumed = await service.client.post(
            f"/api/v1/runs/{run['id']}/resume",
            json={"approvals": {"write": {"action": "approve"}}, "calls": {}},
            headers=runs_kit.fresh_key(),
        )
        assert resumed.status_code == 201, resumed.text
        await (await runs_kit.attempt(service, runtime=runtime))
        assert (await runs_kit.get_run(service, resumed.json()["id"]))["status"] == "completed"
        assert len(seen_tls) == 2 and all(context is ssl_context for context in seen_tls)
        changed = (await service.client.get(f"/api/v1/agents/{agent['id']}")).json()
        assert changed["description"] == "Reviewed change"


async def test_provider_probe_waits_for_review_and_returns_saved_credential_status(
    service, scripted_model, runs_kit, listen
):
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model, toolsets={"providers": {"enabled": True}})
    with models_endpoint() as (base_url, requests, received):
        created = await service.client.post(
            "/api/v1/model-providers",
            json={
                "type": "openrouter",
                "name": "Probe target",
                "config": {"base_url": base_url},
                "credential": {"api_key": "good"},
            },
        )
        assert created.status_code == 201, created.text
        provider = created.json()
        path = "/api/v1/model-providers/{provider_id}"
        schema = service.app.openapi()["paths"]
        read_name = tool_name(schema[path]["get"]["operationId"])
        test_name = tool_name(schema[path + "/test"]["post"]["operationId"])
        scripted_model.call(read_name, {"provider_id": provider["id"]}, call_id="read")
        scripted_model.call(test_name, {"provider_id": provider["id"]}, call_id="probe")
        async with listen(service.app) as url:
            settings = service.runtime.settings
            runtime = replace(
                service.runtime,
                settings=settings.model_copy(
                    update={"server": settings.server.model_copy(update={"control_url": url})}
                ),
            )
            submitted = await runs_kit.start_thread(service, agent, "Test the saved provider")
            await (await runs_kit.attempt(service, runtime=runtime))
            run = await runs_kit.get_run(service, submitted["run"]["id"])
            assert run["status"] == "waiting", run
            assert requests == []
            scripted_model.say("Connection verified")
            resumed = await service.client.post(
                f"/api/v1/runs/{run['id']}/resume",
                json={"approvals": {"probe": {"action": "approve"}}, "calls": {}},
                headers=runs_kit.fresh_key(),
            )
            assert resumed.status_code == 201, resumed.text
            await (await runs_kit.attempt(service, runtime=runtime))
            assert (await runs_kit.get_run(service, resumed.json()["id"]))["status"] == "completed"
        assert requests == ["/v1/key"]
        assert received[0]["authorization"] == "Bearer good"
        current = await service.client.get(f"/api/v1/model-providers/{provider['id']}")
        assert current.json() == provider
    model_requests = [await scripted_model.request() for _ in range(3)]
    results = {
        message["tool_call_id"]: json.loads(message["content"])
        for message in model_requests[-1]["messages"]
        if message["role"] == "tool"
    }
    assert results["read"]["credential_configured"] is True
    assert "credential" not in results["read"]
    assert {key: value for key, value in results["probe"].items() if key != "request_id"} == {
        "provider_id": provider["id"],
        "provider_version": provider["version"],
        "status": "succeeded",
        "message": None,
    }


async def test_inline_child_reads_builtin_skill_in_parent_environment_without_parent_skill(
    skill_service, scripted_model, runs_kit
):
    service = skill_service
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.delegating(
        service,
        scripted_model,
        "inline",
        worker={
            "builtin_skills": ["platform-operations"],
            "toolsets": {"files": {"enabled": True}, "shell": {"enabled": False}},
        },
    )
    scripted_model.call(
        "delegate", {"subagent": "helper", "prompt": "read the guide"}, call_id="delegate", to="coordinator"
    )
    scripted_model.call("view", {"alias": "builtin-skills", "file_path": runs_kit.GUIDE}, call_id="guide", to="worker")
    scripted_model.say("Guide read", to="worker")
    scripted_model.say("Done", to="coordinator")
    submitted = await runs_kit.start_thread(service, agent, "ask the helper")
    await (await runs_kit.attempt(service))
    run = await runs_kit.get_run(service, submitted["run"]["id"])
    assert run["status"] == "completed" and run["output"] == "Done", run
    requests = [await scripted_model.request() for _ in range(4)]
    assert "# Platform operations" in json.dumps(requests)

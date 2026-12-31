"""The MCP boundary uses real Service credentials, routes, preconditions and audit."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, get_args

import pytest
from a13n_service.api_tools import tool_name
from a13n_service.app import build_app
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import short_session
from a13n_service.infra.http import MCP_EFFECT, mcp_operation
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.runs.claim import claim
from a13n_service.runs.findings.schemas import Category
from a13n_service.runs.platform_tokens import issue
from a13n_service.settings import Settings
from a13n_service.tenancy.access import Authenticated
from a13n_service.tenancy.authenticate import LocalAuthenticator
from a13n_service.tenancy.requests import Actor
from fastapi import APIRouter, Request, Response
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.tools import Tool
from sqlalchemy import select

from .mcp_support import HEADERS, MCP, call, client, key, rpc

pytestmark = pytest.mark.anyio


async def test_management_fidelity_and_audit(service: SimpleNamespace) -> None:
    credential = await key(service)
    async with client(service, credential) as http:
        discovery = await rpc(http, "tools/list")
        assert discovery.status_code == 200, discovery.text
        tools = {tool["name"] for tool in discovery.json()["result"]["tools"]}
        assert {"get_workspace_storage", "list_assets", "list_budgets", "get_budget"} <= tools
        assert {"create_budget", "update_budget", "reset_budget", "delete_budget"}.isdisjoint(tools)
        assert {"list_secret_store_types", "list_secret_stores", "get_secret_store"} <= tools
        assert {
            "create_secret_store",
            "update_secret_store",
            "delete_secret_store",
            "test_secret_store",
            "refresh_egress_credential",
        }.isdisjoint(tools)
        stores = await call(http, service, "GET", "/secret-stores")
        assert stores["status"] == 200 and stores["body"]["items"] == []
        budgets = await call(http, service, "GET", "/budgets")
        assert budgets["status"] == 200 and budgets["body"]["items"] == []
        usage = await call(http, service, "GET", "/storage")
        assert usage["status"] == 200 and usage["body"]["total_bytes"] == 0
        files = await call(
            http, service, "GET", "/assets", source_kind="agent_run", status="active", query="report", order="newest"
        )
        assert files["status"] == 200 and files["body"]["total_count"] == 0
        created = await call(
            http,
            service,
            "POST",
            "/memories",
            request_body={"name": "notes", "guidance": {"custom": "Remember project decisions."}},
        )
        assert created["status"] == 201
        memory_id = created["body"]["id"]
        assert created["headers"]["etag"]
        assert created["headers"]["x-request-id"]
        args = {"memory_id": memory_id}
        automation = await call(http, service, "GET", "/memories/{memory_id}/organization", **args)
        assert automation["status"] == 200
        assert automation["body"]["processed_history_runs"] == 0
        assert automation["body"]["policy"]["enabled"] is False
        missing = await call(http, service, "PATCH", "/memories/{memory_id}", **args, request_body={})
        assert missing["status"] == 428
        assert missing["body"]["error"]["code"] == "precondition_required"
        unchanged = await call(
            http,
            service,
            "PATCH",
            "/memories/{memory_id}",
            **args,
            expected_version=created["headers"]["etag"],
            request_body={},
        )
        assert unchanged["status"] == 200 and unchanged["body"]["guidance"]["custom"] == "Remember project decisions."
        cleared = await call(
            http,
            service,
            "PATCH",
            "/memories/{memory_id}",
            **args,
            expected_version=unchanged["headers"]["etag"],
            request_body={"guidance": {}},
        )
        assert cleared["status"] == 200 and cleared["body"]["guidance"] == {
            "system_preset": "general",
            "modules": None,
            "system_override": None,
            "custom": "",
            "timezone": "UTC",
        }
        stale = await call(
            http,
            service,
            "PATCH",
            "/memories/{memory_id}",
            **args,
            expected_version=created["headers"]["etag"],
            request_body={"guidance": {"custom": "stale"}},
        )
        assert stale["status"] == 412 and stale["body"]["error"]["code"] == "precondition_failed"
        assert stale["body"]["error"]["request_id"] == stale["headers"]["x-request-id"]
        listing = await call(http, service, "GET", "/memories", limit=1)
        assert listing["body"]["items"][0]["id"] == memory_id
        deleted = await call(
            http, service, "DELETE", "/memories/{memory_id}", **args, expected_version=cleared["headers"]["etag"]
        )
        assert deleted["status"] == 204 and deleted["body"] is None
    async with short_session(service.runtime.storage) as session:
        events = (
            await session.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.target_id == memory_id)
                .order_by(AuditEventRow.occurred_at, AuditEventRow.id)
            )
        ).all()
    assert [event.action for event in events] == ["memory.create", "memory.update", "memory.delete"]
    assert all(event.actor_id == service.tenant.principal_id for event in events)


async def test_list_memory_mounts_mcp_preserves_workspace_authorization(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model)
    thread = (await runs_kit.start_thread(service, agent, "hi"))["thread"]["id"]
    path = "/threads/{thread_id}/memories"
    operation = service.app.openapi()["paths"]["/api/v1" + path]["get"]
    assert operation[MCP_EFFECT] == "read"
    own = await key(service)
    workspace = await service.client.post(f"{service.organization}/workspaces", json={"name": "Other"})
    assert workspace.status_code == 201, workspace.text
    foreign = await key(service, workspace.json()["id"])
    async with client(service, own) as allowed, client(service, foreign) as denied:
        tools = await rpc(allowed, "tools/list")
        assert tools.status_code == 200
        assert tool_name(operation["operationId"]) in {item["name"] for item in tools.json()["result"]["tools"]}
        response = await service.client.get(f"{service.api}/threads/{thread}/memories")
        assert response.status_code == 200
        result = await call(allowed, service, "GET", path, thread_id=thread)
        assert result["status"] == 200 and result["body"] == response.json()
        refused = await call(denied, service, "GET", path, thread_id=thread)
        assert refused["status"] == 404 and refused["body"]["error"]["code"] == "not_found"


async def test_credentials_discovery_confinement_and_concurrency(service: SimpleNamespace) -> None:
    # A valid browser session is not an MCP credential.
    cookie_only = await service.client.post(
        MCP, headers=HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    assert cookie_only.status_code == 401
    a = await key(service)
    other = await service.client.post(f"{service.organization}/workspaces", json={"name": "Other"})
    other_id = other.json()["id"]
    b = await key(service, other_id)
    async with client(service, a) as first, client(service, b) as second:
        results = await asyncio.gather(
            *[
                call(first if i % 2 else second, service, "POST", "/memories", request_body={"name": f"notes-{i}"})
                for i in range(8)
            ]
        )
        for i, result in enumerate(results):
            assert result["status"] == 201
            assert result["body"]["workspace_id"] == (service.tenant.workspace_id if i % 2 else other_id)
        first.headers["x-workspace-id"] = other_id
        assert (await rpc(first, "tools/list")).status_code == 403
        del first.headers["x-workspace-id"]
        foreign = await call(first, service, "GET", "/memories/{memory_id}", memory_id=results[0]["body"]["id"])
        assert foreign["status"] == 404
        revoked = await service.client.delete(
            f"/api/v1/users/me/keys/{a['key']['id']}", headers={"If-Match": f'"{a["key"]["id"]}:{a["key"]["version"]}"'}
        )
        assert revoked.status_code == 200, revoked.text
        assert (await rpc(first, "tools/list")).status_code == 401
        assert (await rpc(second, "tools/list")).status_code == 200
        second.headers["origin"] = "https://attacker.test"
        assert (await rpc(second, "tools/list")).status_code == 403
        del second.headers["origin"]
        second.headers["host"] = "attacker.test"
        assert (await rpc(second, "tools/list")).status_code == 421


async def test_real_client_and_two_api_process_lifespans(
    service: SimpleNamespace, service_app: Any, listen: Any
) -> None:
    credential = await key(service)
    second = service_app(role="all", settings=service.runtime.settings)
    async with second.router.lifespan_context(second):
        assert second.state.runtime is not service.runtime
        async with listen(service.app) as first_url, listen(second) as second_url:
            headers = {"authorization": "Bearer " + credential["secret"]}
            async with Client(StreamableHttpTransport(first_url + MCP, headers=headers)) as first:
                tools = await first.list_tools()
                assert any(tool.name == "search_documents" for tool in tools)
                operation = service.app.openapi()["paths"]["/api/v1/memories"]["post"]
                created = await first.call_tool(
                    tool_name(operation["operationId"]), {"request_body": {"name": "shared"}}
                )
                assert created.structured_content["status"] == 201
                memory_id = created.structured_content["body"]["id"]
                # A second process requires no affinity, cached credential or protocol session.
                async with Client(StreamableHttpTransport(second_url + MCP, headers=headers)) as other:
                    operation = second.openapi()["paths"]["/api/v1/memories/{memory_id}"]["get"]
                    read = await other.call_tool(tool_name(operation["operationId"]), {"memory_id": memory_id})
                    assert read.structured_content["body"]["name"] == "shared"
                    docs = await other.call_tool("search_documents", {"query": "upload", "limit": 1})
                    assert docs.structured_content["results"]
    # Shutting down another process must not stop this one's MCP manager or Runtime.
    async with client(service, credential) as http:
        assert (await rpc(http, "tools/list")).status_code == 200


class ExtensionAuthenticator(LocalAuthenticator):
    """A Distribution-owned bearer format and credential kind, without browser cookie fallback."""

    def __init__(self) -> None:
        self.credential: Authenticated | None = None
        self.cookies: list[str] = []

    async def authenticate(self, request: Request, response: Response) -> Authenticated | None:
        if request.headers.get("authorization") == "Bearer extension-key":
            self.cookies.append(request.headers.get("cookie", ""))
            return self.credential
        result = await super().authenticate(request, response)
        if result is not None and result.principal.confinement is not None:
            self.credential = replace(result, kind="distribution-key")
        return result


async def test_distribution_authentication_and_explicit_operation_admission(
    serve: Any, scripted_model: Any, runs_kit: Any
) -> None:
    router = APIRouter(prefix="/api/v1/extension")

    @router.get("/selected", operation_id="extension_selected", openapi_extra=mcp_operation("read"))
    async def selected(actor: Actor) -> dict[str, str]:
        return {"principal": actor.id}

    @router.get("/legacy-read", operation_id="extension_legacy_read", openapi_extra={"x-a13n-mcp": True})
    async def legacy_read(actor: Actor) -> dict[str, str]:
        return {"principal": actor.id}

    @router.post("/legacy-write", operation_id="extension_legacy_write", openapi_extra={"x-a13n-mcp": True})
    async def legacy_write(actor: Actor) -> dict[str, str]:
        return {"principal": actor.id}

    @router.get("/unselected", operation_id="extension_unselected")
    async def unselected(actor: Actor) -> dict[str, str]:
        return {"principal": actor.id}

    auth = ExtensionAuthenticator()
    distribution = OSS.extend(Distribution(name="extension", routers=(router,), authenticator=auth))
    # Native pairing has its own credential even when a Distribution owns normal authentication.
    contract = build_app(distribution, role="control", settings=Settings(), apps=()).openapi()
    assert set(contract["components"]["securitySchemes"]) == {"deviceCredential"}
    claim_operation = contract["paths"]["/api/v1/client-environments/pairings/{pairing_id}/claim"]["post"]
    assert claim_operation["security"] == [{"deviceCredential": []}]
    assert "security" not in contract["paths"]["/api/v1/realtime/sessions"]["post"]
    async with serve(distribution=distribution) as service:
        credential = await key(service)
        async with client(service, credential) as http:
            assert (await rpc(http, "tools/list")).status_code == 200
            http.headers["authorization"] = "Bearer extension-key"
            http.headers["cookie"] = "session=must-not-reach-authenticator"
            tools = (await rpc(http, "tools/list")).json()["result"]["tools"]
            by_name = {tool["name"]: tool for tool in tools}
            assert "extension_selected" in by_name
            assert "extension_unselected" not in by_name
            for name, read_only in (("extension_legacy_read", True), ("extension_legacy_write", False)):
                annotations = by_name[name]["annotations"]
                assert annotations["readOnlyHint"] is read_only
                assert annotations["destructiveHint"] is not read_only
            result = await call(http, service, "GET", "/extension/selected")
            assert result["body"] == {"principal": service.tenant.principal_id}
            assert auth.cookies and not any(auth.cookies)
            assert auth.credential is not None
            auth.credential = replace(auth.credential, principal=replace(auth.credential.principal, confinement=None))
            assert (await rpc(http, "tools/list")).status_code == 401
            auth.credential = None
            assert (await rpc(http, "tools/list")).status_code == 401
        # Installing a Distribution authenticator still admits independently validated Run credentials.
        agent = await runs_kit.create_agent(service, scripted_model)
        await runs_kit.start_thread(service, agent, "inspect agents")
        (lease,) = await claim(service.runtime, worker_id="extension-test", worker_build="test", limit=1)
        token = await issue(service.runtime, lease, frozenset({"agents"}))
        from .platform_support import rpc as platform_rpc

        async with client(service, {"secret": token}) as http:
            assert (await rpc(http, "tools/list")).status_code == 401
            response = await platform_rpc(http, "tools/list")
            assert response.status_code == 200, response.text
            names = {tool["name"] for tool in response.json()["result"]["tools"]}
            assert names and "extension_selected" not in names
            assert (await http.get("/api/v1/extension/selected")).status_code == 403


def test_operations_take_route_names_and_a_duplicate_fails_assembly(service_app) -> None:
    settings = Settings()
    distribution = replace(OSS, routers=(agents_router,), platform_tools=())
    schema = service_app(role="control", settings=settings).openapi()
    assert schema["paths"]["/api/v1/agents/{agent_id}/revisions"]["get"]["operationId"] == "list_agent_revisions"
    router = APIRouter(prefix="/api/v1/extension")

    @router.get("/agents")
    async def list_agents() -> dict[str, str]:
        return {}

    with (
        pytest.warns(UserWarning, match=r"^Duplicate Operation ID list_agents for function list_agents"),
        pytest.raises(ValueError, match="list_agents"),
    ):
        build_app(replace(distribution, routers=(*distribution.routers, router)), role="control", settings=settings)


def test_worker_has_no_api_routes() -> None:
    worker = build_app(role="worker", settings=Settings())
    assert not any(route.path.startswith("/api/v1") for route in worker.routes)


def assert_mcp_schema_and_tools(schema: dict[str, Any], tools: list[Tool]) -> None:
    selected = {
        (path, method) for path, item in schema["paths"].items() for method, op in item.items() if op.get("x-a13n-mcp")
    }
    assert {
        ("/api/v1/runs", "get"),
        ("/api/v1/sessions", "get"),
        ("/api/v1/runs/{run_id}/attempts/{attempt_id}", "get"),
        ("/api/v1/runs/{run_id}/agent", "get"),
    } <= selected
    executions = "/api/v1/threads/{thread_id}/tool-executions"
    assert (executions, "get") in selected
    kind = next(item for item in schema["paths"][executions]["get"]["parameters"] if item["name"] == "kind")
    assert kind["schema"]["anyOf"][0]["$ref"] == "#/components/schemas/ExecutionKind"
    assert schema["components"]["schemas"]["ExecutionKind"]["enum"] == ["shell", "mcp_task", "external"]
    assert (f"{executions}/{{execution_id}}/respond", "post") not in selected
    assert (f"{executions}/{{execution_id}}/cancel", "post") not in selected
    assert ("/api/v1/runs/{run_id}/cancel", "post") not in selected
    assert ("/api/v1/runs/{run_id}/attempts/{attempt_id}/trace", "get") in selected
    assert ("/api/v1/traces/{trace_id}/spans/{span_id}", "get") in selected
    assert ("/api/v1/sessions/{session_id}/threads", "get") in selected
    assert ("/api/v1/usage/runs", "get") in selected
    assert ("/api/v1/usage", "get") in selected
    assert ("/api/v1/assets", "get") in selected
    assert ("/api/v1/storage", "get") in selected
    assert ("/api/v1/assets/{asset_id}/content", "get") not in selected
    assert ("/api/v1/usage/records/{record_id}/metrics", "get") in selected
    assert ("/api/v1/usage/context", "get") in selected
    overview_parameters = {
        item["name"]: item["schema"] for item in schema["paths"]["/api/v1/usage/overview"]["get"]["parameters"]
    }
    assert overview_parameters["group_by"]["anyOf"][0]["enum"] == ["agents", "models"]
    assert overview_parameters["metric"]["enum"] == ["cost", "tokens"]
    for path in ("overview", "agents", "models", "members", "sessions"):
        assert (f"/api/v1/usage/{path}", "get") in selected
    assert ("/api/v1/skills", "post") in selected
    assert {
        ("/api/v1/sessions", "get"),
        ("/api/v1/sessions/{session_id}", "get"),
        ("/api/v1/memory-spaces", "get"),
        ("/api/v1/memory-spaces/{space_id}", "get"),
        ("/api/v1/memory-spaces/{space_id}/organization", "get"),
        ("/api/v1/memory-spaces/{space_id}/organizations", "get"),
        ("/api/v1/memory-spaces/{space_id}/sessions", "get"),
        ("/api/v1/memory-organizations", "get"),
        ("/api/v1/memory-organizations/{organization_id}", "get"),
        ("/api/v1/memory-organizations/{organization_id}/candidate/file", "get"),
        ("/api/v1/memory-organizations/{organization_id}/candidate/replacement", "get"),
    } <= selected
    assert {
        ("/api/v1/findings", "get"),
        ("/api/v1/findings", "post"),
        ("/api/v1/findings/{finding_id}", "get"),
        ("/api/v1/findings/{finding_id}/recurrences", "get"),
        ("/api/v1/finding-analyses", "get"),
        ("/api/v1/finding-analyses/{analysis_id}", "get"),
        ("/api/v1/finding-automation", "get"),
        ("/api/v1/finding-automation/status", "get"),
        ("/api/v1/runs/summary", "get"),
    } <= selected
    assert {
        ("/api/v1/findings/{finding_id}", "patch"),
        ("/api/v1/finding-analyses", "post"),
        ("/api/v1/finding-automation", "put"),
        ("/api/v1/finding-automation/run", "post"),
        ("/api/v1/finding-agent", "post"),
    }.isdisjoint(selected)
    assert not any(
        "/auth" in path or "/uploads" in path or path.startswith("/api/v1/organizations") or "/users" in path
        for path, _ in selected
    )
    assert {path for path, _ in selected if path.endswith("/content")} == {
        "/api/v1/runs/{run_id}/items/{item_id}/content",
        "/api/v1/traces/{trace_id}/spans/{span_id}/content",
    }
    browser_geometry = "/api/v1/browsers/{browser_id}/geometry"
    assert schema["paths"][browser_geometry]["post"].get("x-a13n-mcp") is None
    assert (browser_geometry, "post") not in selected
    update_notices = "/api/v1/organizations/{organization_id}/update-notices"
    assert schema["paths"][update_notices]["get"].get("x-a13n-mcp") is None
    assert not any(path.endswith("/authorize") for path, _ in selected)
    monitoring = {
        (path, method)
        for path, item in schema["paths"].items()
        for method, operation in item.items()
        if path.startswith(("/api/v1/metrics-data-sources", "/api/v1/metrics-dashboards", "/api/v1/devices"))
        or (path.startswith("/api/v1/environments/") and "/metrics" in path)
    }
    assert monitoring
    assert monitoring.isdisjoint(selected)
    assert all(schema["paths"][path][method].get("x-a13n-mcp") is None for path, method in monitoring)
    assert len(tools) == len(selected) == len({tool.name for tool in tools})
    assert all(schema["paths"][path][method].get(MCP_EFFECT) in {"read", "write"} for path, method in selected)
    assert all(len(tool.name) <= 64 for tool in tools)
    assert all("X-Workspace-ID" not in tool.parameters["properties"] for tool in tools)
    by_name = {tool.name: tool for tool in tools}
    for name in (
        "search_records",
        "vercel_provider_options",
        "validate_agent",
        "validate_skill",
        "preview_schedule",
        "check_computer",
    ):
        annotations = by_name[name].annotations
        assert annotations is not None and annotations.read_only_hint is True and annotations.destructive_hint is False
    annotations = by_name["create_finding"].annotations
    assert annotations is not None and annotations.read_only_hint is False and annotations.destructive_hint is True
    for collection in ("sessions", "environments", "browsers", "memory-spaces", "schedules", "egress-credentials"):
        operation = schema["paths"][f"/api/v1/{collection}"]["get"]
        assert operation["x-a13n-mcp"] is True
        assert "app_id" in by_name[tool_name(operation["operationId"])].parameters["properties"]
    browser_schemas = schema["components"]["schemas"]
    assert browser_schemas["Browser"]["properties"]["app_id"]["readOnly"] is True
    assert "app_context" not in browser_schemas["Browser"]["properties"]
    for write_schema in ("BrowserCreate", "BrowserAttach"):
        assert {"app_id", "app_context"}.isdisjoint(browser_schemas[write_schema]["properties"])
    findings = next(
        tool for tool in tools if tool.name == tool_name(schema["paths"]["/api/v1/findings"]["get"]["operationId"])
    )
    category = findings.parameters["properties"]["category"]
    assert category["anyOf"][0] == {"$ref": "#/$defs/Category"}
    assert set(findings.parameters["$defs"]["Category"]["enum"]) == set(get_args(Category.__value__))

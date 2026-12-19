"""Installed App registration, organization admission and accepted Run activation."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace

import httpx2
import pytest
from a13n_service import app as assembly
from a13n_service.app_definitions import AppDefinition, InstalledApp, OrganizationSweep
from a13n_service.app_plugin_runtime import app_sweeps
from a13n_service.app_plugins import (
    BUILTIN_THEME_REFS,
    ORG_THEME_SETTING_KEY,
    AppActivation,
    AppCatalog,
    AppPolicy,
    Frontend,
    ThemeAsset,
)
from a13n_service.app_sdk import require_workspace_access
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.http import mcp_operation
from a13n_service.runs.agent import ResolvedSubagent, build
from a13n_service.runs.claim import claim
from a13n_service.runs.execute import _plan
from a13n_service.runs.tables import RunRow
from a13n_service.settings import Settings
from a13n_service.tenancy.app_plugins import app_router
from a13n_service.tenancy.requests import Actor, CurrentRuntime, WorkspaceId
from a13n_service.tenancy.tables import OrganizationRow
from fastapi import Depends
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from .conftest import EMAIL, PASSWORD, if_match
from .test_agents import HELPER, HELPER_REVISION, PLUGINS, config, resolved
from .test_tenancy import join

pytestmark = pytest.mark.anyio

APP_ID = "test.reports"


def installed_apps(*, version="1.0", routers=(), frontend=None, sweeps=(), startup=None):
    return (
        InstalledApp(
            AppDefinition(
                app_id=APP_ID,
                name="Reports",
                factory_keys=frozenset({"test.audit"}),
                routers=routers,
                frontend=frontend,
                sweeps=sweeps,
                startup=startup,
            ),
            "test-reports",
            version,
        ),
    )


def catalog(**kwargs):
    return AppCatalog(tuple(app.manifest for app in installed_apps(**kwargs)))


@pytest.fixture
async def apps_service(serve, monkeypatch, tmp_path):
    calls = []
    router = app_router(APP_ID)

    async def dependency():
        calls.append("dependency")

    @router.post("/report", name="create_test_report", dependencies=[Depends(dependency)])
    async def report(actor: Actor, workspace_id: WorkspaceId, runtime: CurrentRuntime):
        async with short_session(runtime.storage) as session:
            await require_workspace_access(session, actor, workspace_id, "write")
        calls.append("handler")
        return {"created": True}

    resource_events = []

    async def startup(runtime, stack):
        calls.append("startup")
        stack.callback(calls.append, "closed")
        stack.callback(resource_events.append, "resource-close")
        started = asyncio.Event()

        async def background():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                resource_events.append("task-cleanup")

        runtime.tasks.start(background(), name="app-resource-user", service=True)
        await started.wait()

    assets = tmp_path / "reports_assets"
    assets.mkdir()
    (assets / "__init__.py").write_text("")
    (assets / "static").mkdir()
    (assets / "static" / "index.js").write_text('import "./chunk.js"; export const bridge = 1;')
    (assets / "static" / "chunk.js").write_text('export const name = "Reports";')
    (assets / "static" / "index.css").write_text(".reports {color: blue}")
    monkeypatch.syspath_prepend(str(tmp_path))
    installed = installed_apps(
        routers=(router,), frontend=Frontend("reports_assets", "static", styles=("index.css",)), startup=startup
    )
    monkeypatch.setattr(assembly, "discover_apps", lambda: installed)
    monkeypatch.setattr(assembly, "build_harness_plugin_factory_catalog", lambda **_: PLUGINS)
    async with serve(distribution=OSS.extend(Distribution(name="apps-test"))) as service:
        service.calls, service.apps = calls, installed
        yield service
    assert calls[-1] == "closed"
    assert resource_events == ["task-cleanup", "resource-close"]


async def toggle(service, enabled):
    path = f"{service.organization}/app-plugins"
    current = await service.client.get(path)
    result = await service.client.put(f"{path}/{APP_ID}", json={"enabled": enabled}, headers=if_match(current.json()))
    assert result.status_code == 200, result.text
    return result


async def test_http_bootstrap_seeds_app_policy_once(settings: Settings, service_app) -> None:
    app = InstalledApp(AppDefinition(app_id=APP_ID, name="Reports"), "test-reports", "1.0")
    other = InstalledApp(AppDefinition(app_id="test.other", name="Other"), "test-other", "1.0")
    config = settings.model_copy(
        update={"plugins": settings.plugins.model_copy(update={"bootstrap_enabled_apps": (APP_ID, APP_ID)})}
    )
    service = service_app(role="control", settings=config, apps=(app, other))
    async with (
        service.router.lifespan_context(service),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=service), base_url="https://service.test") as client,
    ):
        await service.state.runtime.redis.flushdb()
        credentials = {"email": EMAIL, "password": PASSWORD}
        invalid = await client.post("/api/v1/auth/bootstrap", json={**credentials, "unknown": True})
        assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "invalid_argument"
        created = await client.post("/api/v1/auth/bootstrap", json=credentials)
        assert created.status_code == 200, created.text
        [org] = (await client.get("/api/v1/organizations")).json()["items"]
        path = f"/api/v1/organizations/{org['id']}/app-plugins"
        current = await client.get(path)
        assert {item["app_id"]: item["enabled"] for item in current.json()["items"]} == {
            APP_ID: True,
            "test.other": False,
        }
        disabled = await client.put(
            f"{path}/{APP_ID}",
            json={"enabled": False},
            headers={"If-Match": current.headers["etag"], "X-CSRF-Token": created.json()["csrf_token"]},
        )
        assert disabled.status_code == 200, disabled.text
        repeat = await client.post("/api/v1/auth/bootstrap", json=credentials)
        assert repeat.status_code == 409
        assert (await client.get(path)).json() == disabled.json()


async def test_policy_preconditions_authority_and_atomic_audit(apps_service):
    service = apps_service
    path = f"{service.organization}/app-plugins"
    async with transaction(service.runtime.storage) as session:
        organization = await session.get_one(OrganizationRow, service.tenant.organization_id)
        organization.settings = {"other": {"value": 1}}
    current = await service.client.get(path)
    assert current.headers["cache-control"] == "no-store"
    assert current.headers["etag"] == if_match(current.json())["if-match"]
    assert current.json()["items"][0]["enabled"] is False
    assert current.json()["items"][0]["frontend"] is None
    target = f"{path}/{APP_ID}"
    assert (await service.client.put(target, json={"enabled": True})).status_code == 428
    enabled = await toggle(service, True)
    assert enabled.json()["version"] == current.json()["version"] + 1
    stale = await service.client.put(target, json={"enabled": False}, headers=if_match(current.json()))
    assert stale.status_code == 412
    assert (await toggle(service, True)).json()["version"] == enabled.json()["version"]
    async with AsyncExitStack() as stack:
        viewer = await join(service, stack, "viewer@example.com", "viewer")
        read = await viewer.get(path)
        assert read.status_code == 200 and "admin" not in read.json()["permissions"]
        denied = await viewer.put(target, json={"enabled": False}, headers=if_match(read.json()))
        assert denied.status_code == 403
    async with short_session(service.runtime.storage) as session:
        organization = await session.get_one(OrganizationRow, service.tenant.organization_id)
        assert organization.settings == {"other": {"value": 1}, "app_plugins": {"enabled": [APP_ID]}}
        events = list(await session.scalars(select(AuditEventRow).where(AuditEventRow.action == "app_plugin.update")))
    assert sorted(event.outcome for event in events) == ["denied", "ok"]
    [changed] = [event for event in events if event.outcome == "ok"]
    assert changed.details == {"enabled": True}
    retained = "retired.reports"
    async with transaction(service.runtime.storage) as session:
        organization = await session.get_one(OrganizationRow, service.tenant.organization_id)
        organization.settings = {"other": {"value": 1}, "app_plugins": {"enabled": [retained]}}
    current = await service.client.get(path)
    response = await service.client.put(f"{path}/{retained}", json={"enabled": False}, headers=if_match(current.json()))
    assert response.status_code == 200, response.text
    assert response.json()["version"] == current.json()["version"] + 1
    async with short_session(service.runtime.storage) as session:
        organization = await session.get_one(OrganizationRow, service.tenant.organization_id)
        assert organization.settings == {"other": {"value": 1}, "app_plugins": {"enabled": []}}
        events = list(await session.scalars(select(AuditEventRow).where(AuditEventRow.target_id == retained)))
        assert len(events) == 1 and events[0].details == {"enabled": False}
    denied = await service.client.put(f"{path}/{retained}", json={"enabled": True}, headers=if_match(response.json()))
    assert denied.status_code == 404


async def test_guard_runs_before_dependencies_and_preserves_csrf_and_workspace_authority(apps_service):
    service = apps_service
    path = f"/api/v1/apps/{APP_ID}/report"
    assert service.calls == ["startup"]
    disabled = await service.client.post(path)
    assert disabled.status_code == 422, disabled.text
    assert service.calls == ["startup"]
    enabled = await toggle(service, True)
    csrf = service.client.headers.pop("x-csrf-token")
    assert (await service.client.post(path)).status_code == 403
    service.client.headers["x-csrf-token"] = csrf
    async with AsyncExitStack() as stack:
        viewer = await join(service, stack, "viewer@example.com", "viewer")
        private = await service.client.post(f"{service.organization}/workspaces", json={"name": "Private"})
        refused = await viewer.post(path, headers={"x-workspace-id": private.json()["id"]})
        assert refused.status_code == 403
    assert service.calls == ["startup"]
    allowed = await service.client.post(path)
    assert allowed.status_code == 200, allowed.text
    assert service.calls == ["startup", "dependency", "handler"]
    frontend = enabled.json()["items"][0]["frontend"]
    entry = await service.client.get(frontend["entry"])
    assert entry.status_code == 200 and "./chunk.js" in entry.text
    assert "immutable" in entry.headers["cache-control"]
    assert entry.headers["x-content-type-options"] == "nosniff"
    chunk = await service.client.get(frontend["entry"].replace("index.js", "chunk.js"))
    css = await service.client.get(frontend["styles"][0])
    assert chunk.status_code == css.status_code == 200
    assert "javascript" in chunk.headers["content-type"] and "text/css" in css.headers["content-type"]
    missing = await service.client.get(frontend["entry"].replace("index.js", "missing.js"))
    assert missing.status_code == 404 and "text/html" not in missing.headers["content-type"]
    assert (await service.client.get(frontend["entry"].replace("/1.0/", "/2.0/"))).status_code == 404
    for bad_path in ("%00.js", "..%2F..%2Foutside.js", "a" * 300):
        response = await service.client.get(frontend["entry"].replace("index.js", bad_path))
        assert response.status_code == 404, response.text
        assert "text/html" not in response.headers["content-type"]
    await toggle(service, False)
    assert (await service.client.post(path)).status_code == 422
    assert service.calls == ["startup", "dependency", "handler"]
    # Public code is cached independently of business authority, as with core Console assets.
    assert (await service.client.get(frontend["entry"])).status_code == 200


async def test_app_workspace_write_authority_is_stronger_than_route_admission(apps_service):
    service = apps_service
    await toggle(service, True)
    path = f"/api/v1/apps/{APP_ID}/report"
    headers = {"x-workspace-id": service.tenant.workspace_id}
    async with AsyncExitStack() as stack:
        viewer = await join(service, stack, "report-viewer@example.com", "viewer")
        denied = await viewer.post(path, headers=headers)
        assert denied.status_code == 403, denied.text
    assert service.calls == ["startup", "dependency"]

    allowed = await service.client.post(path)
    assert allowed.status_code == 200, allowed.text
    workspace = await service.client.get(service.workspace)
    assert workspace.status_code == 200, workspace.text
    archived = await service.client.post(f"{service.workspace}/archive", headers=if_match(workspace.json()))
    assert archived.status_code == 200, archived.text
    denied = await service.client.post(path)
    assert denied.status_code == 422 and denied.json()["error"]["code"] == "disabled", denied.text
    assert service.calls == ["startup", "dependency", "dependency", "handler", "dependency"]


async def test_development_assets_override_only_the_selected_app(serve, service_app, monkeypatch, tmp_path):
    for name, content in (("dev", "updated source"), ("packaged", "packaged source")):
        package = tmp_path / name
        package.mkdir()
        (package / "__init__.py").touch()
        (package / "static").mkdir()
        (package / "static" / "index.js").write_text(content)
    monkeypatch.syspath_prepend(str(tmp_path))
    apps = (
        InstalledApp(AppDefinition(APP_ID, "Dev", frontend=Frontend("dev", "missing")), "dev", "1.0"),
        InstalledApp(AppDefinition("other.app", "Other", frontend=Frontend("packaged", "static")), "other", "1.0"),
    )
    monkeypatch.setattr(assembly, "discover_apps", lambda: apps)

    def build(distribution, **kwargs):
        return service_app(distribution, dev_app=APP_ID, dev_assets=tmp_path / "dev/static", **kwargs)

    async with serve(service_app=build) as service:
        for app, cache, content in (
            (apps[0], "no-store", "updated source"),
            (apps[1], "public, max-age=31536000, immutable", "packaged source"),
        ):
            response = await service.client.get(app.manifest.asset_url("index.js"))
            assert response.status_code == 200, response.text
            assert response.headers["cache-control"] == cache
            assert response.text == content


async def test_acceptance_freezes_policy_new_runs_refresh_and_snapshot_is_immutable(
    apps_service, runs_kit, scripted_model
):
    service = apps_service
    enabled = await toggle(service, True)
    agent = await runs_kit.create_agent(service, scripted_model)
    first = await runs_kit.start_thread(service, agent, "first")
    await toggle(service, False)
    second = await runs_kit.start_thread(service, agent, "second")
    async with short_session(service.runtime.storage) as session:
        old = await session.get_one(RunRow, first["run"]["id"])
        new = await session.get_one(RunRow, second["run"]["id"])
        accepted = AppActivation.model_validate(old.app_activation)
        assert accepted.organization_version == enabled.json()["version"]
        assert accepted.apps[0].enabled and not AppActivation.model_validate(new.app_activation).apps[0].enabled
    [lease] = await claim(service.runtime, worker_id="worker-test", worker_build="test", limit=1)
    plan = await _plan(service.runtime, lease)
    assert plan.app_activation == accepted
    # Planning/recovery uses this Run's column, not the subsequently changed organization settings.
    assert (await _plan(service.runtime, lease)).app_activation == accepted
    with pytest.raises(DBAPIError, match="accepted run selection is immutable"):
        async with transaction(service.runtime.storage) as session:
            await session.execute(update(RunRow).where(RunRow.id == lease.run_id).values(app_activation={}))
    mismatched = replace(service.runtime, apps=catalog(version="2.0"))
    with pytest.raises(ServiceError) as error:
        await _plan(mismatched, lease)
    assert error.value.details == {"reason": "app_inventory_mismatch", "app_id": APP_ID}


@pytest.mark.parametrize("enabled", [False, True])
def test_root_and_inline_nodes_share_snapshot_but_keep_local_declarations(enabled):
    selected = config(
        plugins=[{"instance_name": "audit", "plugin_key": "test.audit"}],
        subagents={"mode": "inline", "named": {"helper": {"agent_id": HELPER, "revision_id": HELPER_REVISION}}},
    )
    child = resolved(
        HELPER, HELPER_REVISION, config(plugins=[{"instance_name": "child-audit", "plugin_key": "test.audit"}])
    )
    root = resolved(
        "agt_test",
        "apr_test",
        selected,
        subagents={"helper": ResolvedSubagent(selected.subagents.named["helper"], child.revision_id, "Helps", child)},
    )
    installed = catalog()
    activation = installed.capture(AppPolicy(enabled=(APP_ID,) if enabled else ()), 3)
    executable = build(
        root,
        capabilities=lambda _: [],
        plugins=PLUGINS,
        instrumentation=None,
        apps=installed,
        app_activation=activation,
    )
    assert executable.plugin_activation.is_enabled("audit") is enabled
    assert executable.definition.subagents[0].agent.plugins[0].enabled is enabled
    # A missing worker catalog cannot reinterpret frozen disabled ownership as a standalone factory.
    if not enabled:
        rebuilt = build(
            root, capabilities=lambda _: [], plugins=PLUGINS, instrumentation=None, app_activation=activation
        )
        assert rebuilt.plugin_activation.disabled_ids == frozenset({"audit"})
    assert not AppActivation().factory_enabled("test.audit", installed)
    assert AppActivation().factory_enabled("standalone", installed)


@pytest.fixture
def app_sessions(monkeypatch):
    # Background services share the pool; inspect only this adapter's SQL scopes.
    sessions = []

    @asynccontextmanager
    async def tracked(storage):
        async with short_session(storage) as session:
            sessions.append(session)
            yield session

    monkeypatch.setattr("a13n_service.app_plugin_runtime.short_session", tracked)
    return sessions


async def test_background_adapter_selects_only_enabled_tenants_outside_sql(apps_service, app_sessions):
    service = apps_service
    calls = []

    async def sweep(runtime, organization_id):
        assert runtime is scoped
        assert app_sessions and all(not session.in_transaction() for session in app_sessions)
        calls.append(organization_id)

    apps = installed_apps(sweeps=(OrganizationSweep("reports", 1, 10, sweep),))
    scoped = replace(service.runtime, apps=AppCatalog(tuple(app.manifest for app in apps)))
    [job] = app_sweeps(scoped, apps)
    await job.run()
    assert calls == []
    await toggle(service, True)
    await job.run()
    assert calls == [service.tenant.organization_id]
    await toggle(service, False)
    await job.run()
    assert calls == [service.tenant.organization_id]


async def test_background_callbacks_isolate_tenant_failures_and_preserve_cancellation(runtime, app_sessions):
    organizations = ["org_app_first", "org_app_second"]
    async with transaction(runtime.storage) as session:
        session.add_all(
            [
                OrganizationRow(
                    id=organization_id, name=organization_id, settings={"app_plugins": {"enabled": [APP_ID]}}
                )
                for organization_id in organizations
            ]
        )
    settings = runtime.settings.model_copy(
        update={"control": runtime.settings.control.model_copy(update={"sweep_batch": 2})}
    )
    for failure in ("error", "cancel"):
        calls = []

        async def sweep(runtime, organization_id, *, failure=failure, calls=calls):
            assert app_sessions and all(not session.in_transaction() for session in app_sessions)
            calls.append(organization_id)
            if organization_id == organizations[0]:
                if failure == "error":
                    raise RuntimeError("First organization failed")
                raise asyncio.CancelledError

        apps = installed_apps(sweeps=(OrganizationSweep("reports", 1, 0.01, sweep),))
        scoped = replace(runtime, settings=settings, apps=AppCatalog(tuple(app.manifest for app in apps)))
        [job] = app_sweeps(scoped, apps)
        if failure == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await job.run()
            assert calls == organizations[:1]
        else:
            with pytest.raises(ExceptionGroup) as error:
                await job.run()
            assert len(error.value.exceptions) == 1 and isinstance(error.value.exceptions[0], RuntimeError)
            assert organizations[0] in error.value.exceptions[0].__notes__[0]
            assert calls == organizations


async def test_background_admission_failure_does_not_skip_later_healthy_tenants(runtime, app_sessions):
    organizations = ["org_app_first", "org_app_second", "org_app_third"]
    async with transaction(runtime.storage) as session:
        for organization_id in organizations:
            selection = {"enabled": [APP_ID]}
            if organization_id == organizations[1]:
                selection["unsupported"] = True
            session.add(OrganizationRow(id=organization_id, name=organization_id, settings={"app_plugins": selection}))
    calls = []

    async def sweep(runtime, organization_id):
        assert app_sessions and all(not session.in_transaction() for session in app_sessions)
        calls.append(organization_id)

    apps = installed_apps(sweeps=(OrganizationSweep("reports", 1, 10, sweep),))
    scoped = replace(runtime, apps=AppCatalog(tuple(app.manifest for app in apps)))
    [job] = app_sweeps(scoped, apps)
    with pytest.raises(ExceptionGroup) as error:
        await job.run()
    assert len(error.value.exceptions) == 1
    assert organizations[1] in error.value.exceptions[0].__notes__[0]
    assert calls == [organizations[0], organizations[2]]


def test_catalog_rejects_duplicate_identity_ownership_and_unguarded_routes():
    from a13n_service.app_plugin_runtime import app_routers, app_webhook_routers
    from a13n_service.tenancy.app_plugins import app_webhook_router
    from fastapi import APIRouter

    [app] = catalog().apps
    with pytest.raises(ValueError, match="Duplicate App ID"):
        AppCatalog((app, app))
    other = InstalledApp(AppDefinition("other", "Other", factory_keys=frozenset({"test.audit"})), "other", "1")
    with pytest.raises(ValueError, match="factory ownership"):
        AppCatalog((app, other.manifest))
    router = APIRouter()
    router.get("/api/v1/apps/test.reports/unsafe")(lambda: {})
    with pytest.raises(ValueError, match="app_router"):
        app_routers(installed_apps(routers=(router,)))

    webhook = app_webhook_router(APP_ID)
    webhook.post("/events")(lambda: {})
    # Mixing webhook routers into business routers fails assembly.
    with pytest.raises(ValueError, match="app_router"):
        app_routers(installed_apps(routers=(webhook,)))

    business = app_router(APP_ID)
    business.post("/report")(lambda: {})
    wrong_app_webhook = app_webhook_router("other.app")
    wrong_app_webhook.post("/events")(lambda: {})
    plain_webhook = APIRouter()
    plain_webhook.post(f"/api/v1/app-webhooks/{APP_ID}/events")(lambda: {})
    root_webhook = app_webhook_router(APP_ID)
    root_webhook.post("")(lambda: {})
    for bad in (business, wrong_app_webhook, plain_webhook, root_webhook):
        bad_app = (InstalledApp(AppDefinition(APP_ID, "Reports", webhook_routers=(bad,)), "test-reports", "1.0"),)
        with pytest.raises(ValueError, match="app_webhook_router"):
            app_webhook_routers(bad_app)

    mcp_webhook = app_webhook_router(APP_ID)
    mcp_webhook.post("/events", openapi_extra=mcp_operation("write"))(lambda: {})
    mcp_app = (InstalledApp(AppDefinition(APP_ID, "Reports", webhook_routers=(mcp_webhook,)), "test-reports", "1.0"),)
    with pytest.raises(ValueError, match="management MCP"):
        app_webhook_routers(mcp_app)


async def test_webhook_ingress_bypasses_service_auth_and_excludes_openapi_security_and_mcp(serve, monkeypatch):
    from a13n_service.app_sdk import is_app_enabled
    from a13n_service.app_sdk import short_session as sdk_short_session
    from a13n_service.tenancy.app_plugins import app_webhook_router
    from fastapi import Request

    from .mcp_support import client as mcp_client
    from .mcp_support import key as mcp_key
    from .mcp_support import rpc as mcp_rpc

    business = app_router(APP_ID)

    @business.post("/report", name="create_webhook_test_report")
    async def report():
        return {"ok": True}

    webhook = app_webhook_router(APP_ID)
    received = []

    @webhook.post("/events", name="receive_test_webhook")
    async def receive(request: Request):
        payload = await request.json()
        runtime = request.app.state.runtime
        async with sdk_short_session(runtime.storage) as session:
            enabled = await is_app_enabled(session, runtime, APP_ID, organization_id=payload["organization_id"])
        received.append({"auth": request.headers.get("authorization"), "enabled": enabled, "payload": payload})
        return {"accepted": True, "enabled": enabled}

    installed = (
        InstalledApp(
            AppDefinition(
                app_id=APP_ID,
                name="Reports",
                routers=(business,),
                webhook_routers=(webhook,),
            ),
            "test-reports",
            "1.0",
        ),
    )
    monkeypatch.setattr(assembly, "discover_apps", lambda: installed)
    async with serve(distribution=OSS.extend(Distribution(name="webhook-test"))) as service:
        webhook_path = f"/api/v1/app-webhooks/{APP_ID}/events"
        # Anonymous client: no Service cookie, API key, X-Workspace-ID, or CSRF header.
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=service.app), base_url="https://service.test"
        ) as external:
            first = await external.post(
                webhook_path,
                json={"organization_id": service.tenant.organization_id, "event": "msg.1"},
            )
            assert first.status_code == 200, first.text
            assert first.headers["cache-control"] == "no-store"
            assert first.json() == {"accepted": True, "enabled": False}

            await toggle(service, True)
            # Third-party Authorization header passes through CredentialAccess rather than returning 401.
            second = await external.post(
                webhook_path,
                headers={"Authorization": "Bearer external-sender-token"},
                json={"organization_id": service.tenant.organization_id, "event": "msg.2"},
            )
            assert second.status_code == 200, second.text
            assert second.json() == {"accepted": True, "enabled": True}

        assert received == [
            {
                "auth": None,
                "enabled": False,
                "payload": {"organization_id": service.tenant.organization_id, "event": "msg.1"},
            },
            {
                "auth": "Bearer external-sender-token",
                "enabled": True,
                "payload": {"organization_id": service.tenant.organization_id, "event": "msg.2"},
            },
        ]

        # OpenAPI omits Service security schemes on webhook routes while retaining them on business routes.
        schema = service.app.openapi()
        assert "security" not in schema["paths"][webhook_path]["post"]
        assert "security" in schema["paths"][f"/api/v1/apps/{APP_ID}/report"]["post"]

        # Management MCP never exposes webhook routes.
        credential = await mcp_key(service)
        async with mcp_client(service, credential) as http:
            discovery = await mcp_rpc(http, "tools/list")
            assert discovery.status_code == 200, discovery.text
            mcp_tool_names = {tool["name"] for tool in discovery.json()["result"]["tools"]}
            assert "receive_test_webhook" not in mcp_tool_names

        # Host rate limiting protects unauthenticated webhook ingress per App and client address.
        from a13n_service.infra.errors import rate_limited
        from a13n_service.tenancy import app_plugins as tenancy_apps

        async def reject_limit(_request, _runtime, _app_id):
            raise rate_limited("Too many requests", 5)

        monkeypatch.setattr(tenancy_apps, "limit_app_webhook", reject_limit)
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=service.app), base_url="https://service.test"
        ) as external:
            throttled = await external.post(
                webhook_path,
                json={"organization_id": service.tenant.organization_id, "event": "msg.3"},
            )
            assert throttled.status_code == 429
            assert throttled.headers["retry-after"] == "5"


async def test_disabled_pending_target_is_not_reenabled_or_dispatched(
    apps_service, runs_kit, scripted_model, monkeypatch
):
    from a13n_harness import AbstractHarnessPlugin
    from pydantic_ai import Tool
    from pydantic_ai.capabilities import Capability

    from .test_agents import _Factory

    service = apps_service
    effects = []

    def approve_report():
        effects.append("approved")
        return "done"

    class Reports(AbstractHarnessPlugin):
        @property
        def plugin_id(self):
            return "reports"

        def get_capabilities(self):
            return [Capability(id="reports-tools", tools=[Tool(approve_report, requires_approval=True)])]

    monkeypatch.setattr(_Factory, "create_plugin", lambda *_: Reports())
    await toggle(service, True)
    agent = await runs_kit.create_agent(
        service, scripted_model, plugins=[{"plugin_key": "test.audit", "instance_name": "reports"}]
    )
    scripted_model.call("approve_report", {}, call_id="report-call")
    initial = await runs_kit.start_thread(service, agent, "Create report")
    await (await runs_kit.attempt(service))
    waiting = await runs_kit.get_run(service, initial["run"]["id"])
    assert waiting["status"] == "waiting", waiting
    assert effects == []
    await toggle(service, False)
    response = await service.client.post(
        f"{service.api}/runs/{waiting['id']}/resume",
        json={"approvals": {"report-call": {"action": "approve"}}, "calls": {}},
        headers=runs_kit.fresh_key(),
    )
    assert response.status_code == 201, response.text

    # Disabled construction and execution must both remain absent on the successor.
    def forbidden(*_):
        raise AssertionError("Disabled plugin constructed")

    monkeypatch.setattr(_Factory, "create_plugin", forbidden)
    await (await runs_kit.attempt(service))
    failed = await runs_kit.get_run(service, response.json()["id"])
    assert failed["status"] == "failed", failed
    assert failed["failure"]["code"] == "deferred_surface_mismatch"
    assert effects == []
    async with short_session(service.runtime.storage) as session:
        row = await session.get_one(RunRow, failed["id"])
        assert not AppActivation.model_validate(row.app_activation).apps[0].enabled


def test_cli_discovers_once_before_app_settings_validation(tmp_path, monkeypatch, clean_environment, service_app):
    from a13n_service import cli
    from a13n_service.settings import Section
    from click.testing import CliRunner

    class ReportsSettings(Section):
        label: str

    app = InstalledApp(AppDefinition(APP_ID, "Reports", settings={"reports": ReportsSettings}), "test-reports", "1")
    discoveries, served = [], []

    def discover():
        discoveries.append(True)
        return (app,)

    monkeypatch.setattr(cli, "discover_apps", discover)
    monkeypatch.setattr(cli, "build_app", service_app)
    monkeypatch.setattr(assembly, "discover_apps", lambda: pytest.fail("App definitions rediscovered"))
    monkeypatch.setattr(cli.uvicorn, "run", lambda application, **_: served.append(application))
    config = tmp_path / "service.toml"
    config.write_text('[reports]\nlabel = "Team reports"\n')
    result = CliRunner().invoke(cli.main, ["--config", str(config), "run", "--role", "control"])
    assert result.exit_code == 0, result.output
    assert discoveries == [True] and len(served) == 1


def test_theme_asset_and_theme_only_frontend_validation():
    theme = ThemeAsset(
        id="mocha",
        label={"en": "Mocha", "zh-CN": "摩卡"},
        stylesheet="mocha.css",
        appearance="dark",
        preview=("#1e1e2e", "#cba6f7"),
        title="Acme Console",
        logo="logo.svg",
        favicon="favicon.png",
    )
    theme_only = Frontend(package="acme_skin", directory="assets", themes=(theme,))
    assert theme_only.entry is None
    assert theme_only.themes == (theme,)

    default_entry = Frontend(package="acme_app", directory="assets")
    assert default_entry.entry == "index.js"

    with pytest.raises(ValueError, match="generic styles"):
        Frontend(package="acme_skin", directory="assets", styles=("extra.css",), themes=(theme,))
    with pytest.raises(ValueError, match="Duplicate theme ID"):
        Frontend(package="acme_skin", directory="assets", themes=(theme, theme))
    with pytest.raises(ValueError, match=r"\.css"):
        ThemeAsset(id="bad", label="Bad", stylesheet="theme.js")
    with pytest.raises(ValueError, match="package-relative"):
        ThemeAsset(id="escape", label="Escape", stylesheet="../outside.css")
    with pytest.raises(ValueError, match="Invalid theme ID"):
        ThemeAsset(id="Bad_ID", label="Bad", stylesheet="bad.css")
    assert "core:dracula" in BUILTIN_THEME_REFS and "core:light" in BUILTIN_THEME_REFS
    # AppPolicy stays strictly scoped so rolling-upgrade readers never fail on extra keys.
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AppPolicy.model_validate({"enabled": [], "theme": "core:dracula"})


async def test_theme_only_app_and_organization_default_theme(serve, monkeypatch, tmp_path):
    skin_pkg = tmp_path / "skin_assets"
    skin_pkg.mkdir()
    (skin_pkg / "__init__.py").write_text("")
    (skin_pkg / "themes").mkdir()
    (skin_pkg / "themes" / "mocha.css").write_text(':root[data-skin="test.skin:mocha"] { --background: #1e1e2e; }\n')
    (skin_pkg / "themes" / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    (skin_pkg / "themes" / "favicon.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.syspath_prepend(str(tmp_path))

    skin_app_id = "test.skin"
    apps = (
        InstalledApp(
            AppDefinition(
                app_id=skin_app_id,
                name="Skin Pack",
                frontend=Frontend(
                    package="skin_assets",
                    directory="themes",
                    themes=(
                        ThemeAsset(
                            id="mocha",
                            label={"en": "Mocha", "zh-CN": "摩卡"},
                            description="Warm dark skin",
                            stylesheet="mocha.css",
                            appearance="dark",
                            preview=("#1e1e2e", "#cba6f7"),
                            title="Mocha Console",
                            logo="logo.svg",
                            favicon="favicon.png",
                        ),
                    ),
                ),
            ),
            "test-skin",
            "1.0",
        ),
    )

    monkeypatch.setattr(assembly, "discover_apps", lambda: apps)

    async with serve() as service:
        path = f"{service.organization}/app-plugins"
        initial = await service.client.get(path)
        assert initial.status_code == 200, initial.text
        assert initial.json()["default_theme"] is None
        assert initial.json()["items"][0]["frontend"] is None

        # Precondition required on PATCH; non-admin forbidden.
        assert (await service.client.patch(path, json={"default_theme": "core:dracula"})).status_code == 428
        async with AsyncExitStack() as stack:
            viewer = await join(service, stack, "viewer@example.com", "viewer")
            forbidden = await viewer.patch(
                path, json={"default_theme": "core:dracula"}, headers=if_match(initial.json())
            )
            assert forbidden.status_code == 403

        # Setting built-in Dracula works even while no App plugin is enabled.
        dracula = await service.client.patch(
            path, json={"default_theme": "core:dracula"}, headers=if_match(initial.json())
        )
        assert dracula.status_code == 200, dracula.text
        assert dracula.json()["default_theme"] == "core:dracula"
        assert dracula.json()["version"] == initial.json()["version"] + 1

        # Omitting the theme or repeating its current value preserves the resource.
        for body in ({}, {"default_theme": "core:dracula"}):
            noop = await service.client.patch(path, json=body, headers=if_match(dracula.json()))
            assert noop.status_code == 200
            assert noop.json() == dracula.json()

        # Stale ETag rejected.
        stale = await service.client.patch(path, json={"default_theme": "system"}, headers=if_match(initial.json()))
        assert stale.status_code == 412

        # Disabled plugin theme is rejected until the plugin is enabled.
        disabled_ref = await service.client.patch(
            path, json={"default_theme": f"{skin_app_id}:mocha"}, headers=if_match(dracula.json())
        )
        assert disabled_ref.status_code == 400

        # Enable the pure-skin plugin: entry is None and themes + assets are exposed.
        enabled = await service.client.put(
            f"{path}/{skin_app_id}", json={"enabled": True}, headers=if_match(dracula.json())
        )
        assert enabled.status_code == 200, enabled.text
        frontend = enabled.json()["items"][0]["frontend"]
        assert frontend["entry"] is None
        assert frontend["styles"] == []
        assert len(frontend["themes"]) == 1
        theme_view = frontend["themes"][0]
        assert theme_view["id"] == "mocha"
        assert theme_view["title"] == "Mocha Console"
        assert (await service.client.get(theme_view["stylesheet_url"])).status_code == 200
        assert (await service.client.get(theme_view["logo_url"])).status_code == 200
        assert (await service.client.get(theme_view["favicon_url"])).status_code == 200

        # Select the plugin theme as org default.
        selected = await service.client.patch(
            path, json={"default_theme": f"{skin_app_id}:mocha"}, headers=if_match(enabled.json())
        )
        assert selected.status_code == 200, selected.text
        assert selected.json()["default_theme"] == f"{skin_app_id}:mocha"

        # Disabling the plugin atomically clears the org default theme.
        disabled = await service.client.put(
            f"{path}/{skin_app_id}", json={"enabled": False}, headers=if_match(selected.json())
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["default_theme"] is None

        # Stale stored ref (e.g. uninstalled plugin) resolves to None on GET without mutating DB.
        async with transaction(service.runtime.storage) as session:
            org = await session.get_one(OrganizationRow, service.tenant.organization_id)
            org.settings = {**org.settings, ORG_THEME_SETTING_KEY: "removed.skin:ghost"}
        after_stale = await service.client.get(path)
        assert after_stale.status_code == 200
        assert after_stale.json()["default_theme"] is None
        async with short_session(service.runtime.storage) as session:
            org = await session.get_one(OrganizationRow, service.tenant.organization_id)
            assert org.settings[ORG_THEME_SETTING_KEY] == "removed.skin:ghost"
            events = list(
                await session.scalars(select(AuditEventRow).where(AuditEventRow.action == "app_plugin.theme.update"))
            )
        assert sorted(event.outcome for event in events) == ["denied", "ok", "ok"]

        # Clearing with "core" removes the setting key cleanly.
        cleared = await service.client.patch(path, json={"default_theme": "core"}, headers=if_match(after_stale.json()))
        assert cleared.status_code == 200
        assert cleared.json()["default_theme"] is None
        async with short_session(service.runtime.storage) as session:
            org = await session.get_one(OrganizationRow, service.tenant.organization_id)
            assert ORG_THEME_SETTING_KEY not in org.settings

"""App-owned definitions remain installed while organization and Run authority diverge."""

from dataclasses import replace

import httpx2
import pytest
from a13n_harness.providers.model.definition import ModelProviderDefinition
from a13n_harness.providers.model.openai_chatgpt import DEFINITION as CHATGPT
from a13n_service.app import _registry, build_app
from a13n_service.app_definitions import AppDefinition, InstalledApp
from a13n_service.app_plugins import AppActivation, AppCatalog, AppPolicy
from a13n_service.app_sdk.providers import EnvironmentManagementDefinition, ProbeResult
from a13n_service.distribution import OSS
from a13n_service.infra.db import transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.browser.builtins import builtins
from a13n_service.providers.registry import ProviderTypeRef
from a13n_service.resources.models.schemas import ModelCatalog
from a13n_service.settings import Browsers, Section, Settings
from a13n_service.tenancy.provider_access import require_provider_available
from a13n_service.tenancy.tables import GrantRow, OrganizationRow, WorkspaceRow

from .conftest import _signed_in
from .mcp_support import call, client, key
from .test_models_catalog import one

APP = "testing.providers"
CHANNEL = "testing-models"
CORE = {ProviderTypeRef.of(item): item for item in (*OSS.providers, *builtins(Browsers(), include_unconfigured=True))}
BASE_TYPES = {
    "environment": "docker",
    "browser": "docker",
    "model": "openai",
    "connector": "composio",
    "memory": "mem0_platform",
    "web": "duckduckgo",
}


def installed(*providers, app_id=APP, **kwargs):
    return InstalledApp(AppDefinition(app_id=app_id, name="Test Providers", providers=providers, **kwargs), app_id, "1")


async def set_app_enabled(service, enabled):
    path = f"{service.organization}/app-plugins"
    listing = await service.client.get(path)
    response = await service.client.put(
        f"{path}/{APP}", json={"enabled": enabled}, headers={"If-Match": listing.headers["etag"]}
    )
    assert response.status_code == 200, response.text


def custom_definitions(probe):
    definitions = []
    for kind, type_ in BASE_TYPES.items():
        core = CORE[ProviderTypeRef(kind=kind, type=type_)]
        key = f"testing_{kind}"
        if isinstance(core, ModelProviderDefinition):
            updated = replace(core, type=key, catalog_providers=(CHANNEL,))
        elif isinstance(core, EnvironmentManagementDefinition):
            updated = replace(core, type=key, execution=replace(core.execution, type=key), probe=probe)
        else:
            updated = replace(core, type=key)
        definitions.append(updated)
    return definitions


@pytest.mark.parametrize(
    "kind,type_",
    [
        ("environment", "local"),
        ("environment", "kubernetes"),
        ("browser", "native"),
        ("browser", "docker"),
        ("connector", "mcp"),
    ],
)
def test_reserved_names_even_when_unconfigured(kind, type_):
    base = CORE[ProviderTypeRef(kind=kind, type=BASE_TYPES[kind] if type_ == "mcp" else type_)]
    with pytest.raises(ValueError, match="reserved"):
        build_app(settings=Settings(), apps=(installed(replace(base, type=type_)),))


def test_provider_collisions_within_and_between_apps():
    provider = custom_definitions(None)[0]
    for apps in [(installed(provider, provider),), (installed(provider), installed(provider, app_id="testing.other"))]:
        with pytest.raises(ValueError, match=r"[Dd]uplicate"):
            build_app(settings=Settings(), apps=apps)


def test_app_oauth_model_provider_rejected_at_startup():
    definition = replace(CHATGPT, type="testing_oauth")
    with pytest.raises(ValueError, match="Model Provider testing_oauth cannot declare OAuth"):
        build_app(settings=Settings(), apps=(installed(definition),))


def test_rolling_upgrade_snapshots_omit_provider_types_for_apps_without_providers():
    catalog = AppCatalog((installed().manifest, installed(app_id="testing.other").manifest))
    snapshot = catalog.capture(AppPolicy(enabled=(APP,)), 2).model_dump(mode="json")
    assert [app["enabled"] for app in snapshot["apps"]] == [True, False]
    assert all("provider_types" not in app for app in snapshot["apps"])


def test_activation_preserves_disabled_ownership_and_historical_rows_grant_no_new_authority():
    app = installed(*custom_definitions(None))
    registry = _registry(OSS, Settings(), apps=(app,))
    catalog = AppCatalog((app.manifest,))
    accepted = catalog.capture(AppPolicy(enabled=(APP,)), 3)
    disabled = catalog.capture(AppPolicy(), 4)
    legacy_catalog = AppCatalog((installed().manifest,))
    legacy_json = {
        "schema_version": 1,
        "organization_version": 2,
        "apps": [{"app_id": APP, "distribution": APP, "version": "1", "factory_keys": [], "enabled": True}],
    }
    legacy = AppActivation.model_validate(legacy_json)
    assert accepted.schema_version == disabled.schema_version == legacy.schema_version == 1
    assert AppActivation.model_validate(accepted.model_dump(mode="json")) == accepted
    disabled = AppActivation.model_validate(disabled.model_dump(mode="json"))
    assert accepted.has_provider_types and disabled.has_provider_types
    assert disabled.apps[0].provider_types == app.manifest.provider_types
    assert not legacy.has_provider_types and legacy.apps[0].provider_types == ()
    assert legacy.model_dump(mode="json") == legacy_json
    assert legacy_catalog.capture(AppPolicy(enabled=(APP,)), 2).model_dump(mode="json") == legacy_json
    assert legacy.provider_enabled("model", "openai", registry)
    for ref in app.manifest.provider_types:
        assert registry.owner_app_id(ref.kind, ref.type) == APP
        require_provider_available(registry, ref.kind, ref.type, accepted)
        assert not legacy.provider_enabled(ref.kind, ref.type, registry)
        assert not disabled.provider_enabled(ref.kind, ref.type, _registry(OSS, Settings()))
        with pytest.raises(ServiceError) as error:
            require_provider_available(registry, ref.kind, ref.type, disabled)
        assert (error.value.code, error.value.details) == ("disabled", {"app_id": APP})
    accepted.require_installed(catalog)
    with pytest.raises(ServiceError) as error:
        accepted.require_installed(AppCatalog((installed().manifest,)))
    assert error.value.details == {"reason": "app_inventory_mismatch", "app_id": APP}


@pytest.mark.anyio
async def test_workspace_discovery_mcp_probes_and_downgrades(settings, service_app):
    class ProviderSettings(Section):
        enabled: bool = True

    builder_calls, probes = [], []

    async def probe(context):
        probes.append(context)
        return ProbeResult("succeeded")

    environment, *static = custom_definitions(probe)

    def build(sections):
        assert tuple(sections) == ("test_provider",)
        assert isinstance(sections["test_provider"], ProviderSettings)
        assert sections["test_provider"].enabled is True
        builder_calls.append("build")
        return [environment]

    settings = settings.model_copy(
        update={"providers": settings.providers.model_copy(update={"require_https": True, "http_origins": ()})}
    )
    app = service_app(
        role="control",
        settings=settings,
        apps=(installed(*static, settings={"test_provider": ProviderSettings}, provider_builder=build),),
    )
    async with app.router.lifespan_context(app), _signed_in(app, app.state.runtime) as service:
        assert builder_calls == ["build"]
        path = service.organization + "/app-plugins"
        listing = await service.client.get(path)
        [view] = listing.json()["items"]
        assert not view["enabled"]
        assert {item["kind"] for item in view["provider_types"]} == BASE_TYPES.keys()
        enabled = await service.client.put(
            path + f"/{APP}", json={"enabled": True}, headers={"If-Match": listing.headers["etag"]}
        )
        assert enabled.status_code == 200, enabled.text

        org_b, ws_b = new_object_id("org"), new_object_id("ws")
        async with transaction(service.runtime.storage) as session:
            session.add(OrganizationRow(id=org_b, name="Disabled organization"))
            await session.flush()
            session.add(WorkspaceRow(id=ws_b, organization_id=org_b, name="Disabled workspace"))
            await session.flush()
            session.add(
                GrantRow(
                    id=new_object_id("grant"),
                    principal_id=service.tenant.principal_id,
                    created_by_id=service.tenant.principal_id,
                    organization_id=org_b,
                    workspace_id=None,
                    role="admin",
                )
            )

        entry = one({"input": 5, "output": 10})
        custom = entry.model_copy(update={"ref": entry.ref.model_copy(update={"provider": CHANNEL})})

        class Catalog:
            async def read(self):
                return ModelCatalog(items=[entry, custom], status="ready")

        app.state.model_catalog = Catalog()
        auth_a, auth_b = await key(service), await key(service, ws_b)
        async with client(service, auth_a) as mcp_a, client(service, auth_b) as mcp_b:
            for kind in BASE_TYPES:
                url = f"/api/v1/provider-types/{kind}"
                current = await service.client.get(url)
                disabled = await service.client.get(url, headers={"X-Workspace-ID": ws_b})
                assert current.status_code == disabled.status_code == 200, (current.text, disabled.text)
                assert [p["type"] for p in current.json()["items"] if p["owner_app_id"] == APP] == [f"testing_{kind}"]
                assert not any(p["owner_app_id"] == APP for p in disabled.json()["items"])
                assert (await mcp_a.get(url)).json() == current.json()
                assert (await call(mcp_a, service, "GET", "/provider-types/{kind}", kind=kind))[
                    "body"
                ] == current.json()
                assert (await call(mcp_b, service, "GET", "/provider-types/{kind}", kind=kind))[
                    "body"
                ] == disabled.json()
            for origin, count in [(mcp_a, 1), (mcp_b, 0)]:
                response = await origin.get("/api/v1/model-catalog", params={"provider": CHANNEL})
                assert response.status_code == 200, response.text
                assert len(response.json()["items"]) == count
                mirrored = await call(origin, service, "GET", "/model-catalog", provider=CHANNEL)
                assert mirrored["body"] == response.json()
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="https://service.test", cookies=service.client.cookies
        ) as unscoped:
            for url in ["/api/v1/provider-types/model", "/api/v1/model-catalog"]:
                assert (await unscoped.get(url)).status_code == 400

        # An App Environment uses the same dial policy as a core account.
        collection = "/api/v1/environment-providers"
        blocked = await service.client.post(
            collection,
            json={"name": "Unsafe", "type": "testing_environment", "config": {"docker_host": "tcp://127.0.0.1:8233"}},
        )
        assert blocked.status_code == 201, blocked.text
        denied = await service.client.post(f"{collection}/{blocked.json()['id']}/test")
        assert denied.status_code == 200 and denied.json()["status"] == "failed", denied.text
        assert denied.json()["message"] == "provider_endpoint_denied"
        assert not probes

        accounts = {}
        for kind in BASE_TYPES:
            collection = f"/api/v1/{kind}-providers"
            body = {"name": "Custom", "type": f"testing_{kind}"}
            if kind in {"model", "connector", "memory"}:
                body["credential"] = {"api_key": "test-provider-key"}
            created = await service.client.post(collection, json=body)
            assert created.status_code == 201, created.text
            accounts[kind] = (collection + "/" + created.json()["id"], body)
        tested = await service.client.post(accounts["environment"][0] + "/test")
        assert tested.status_code == 200 and tested.json()["status"] == "succeeded", tested.text
        [context] = probes
        assert context.timeout > 0 and context.max_bytes > 0 and context.endpoint is None

        turned_off = await service.client.put(
            path + f"/{APP}", json={"enabled": False}, headers={"If-Match": enabled.headers["etag"]}
        )
        assert turned_off.status_code == 200, turned_off.text
        for kind, (url, body) in accounts.items():
            saved = await service.client.get(url)
            assert (saved.json()["availability"], saved.json()["owner_app_id"], saved.json()["enabled"]) == (
                "app_disabled",
                APP,
                True,
            )
            headers = {"If-Match": saved.headers["etag"]}
            for response in [
                await service.client.post(f"/api/v1/{kind}-providers", json=body),
                await service.client.post(url + "/test"),
                await service.client.patch(url, json={"name": "Blocked"}, headers=headers),
            ]:
                assert response.status_code == 422, response.text
                assert response.json()["error"]["code"] == "disabled"
                assert response.json()["error"]["details"]["app_id"] == APP
            downgrade = await service.client.patch(url, json={"enabled": False}, headers=headers)
            assert downgrade.status_code == 200 and not downgrade.json()["enabled"], downgrade.text


@pytest.mark.anyio
async def test_accepted_run_opens_app_provider_after_disable_but_successors_do_not(
    settings, service_app, runs_kit, scripted_model
):
    from a13n_service.runs.attempts import AttemptControl
    from a13n_service.runs.claim import claim
    from a13n_service.runs.execute import _plan, execute

    provider = next(item for item in custom_definitions(None) if isinstance(item, ModelProviderDefinition))
    app = service_app(role="control", settings=settings, apps=(installed(provider),))
    async with app.router.lifespan_context(app), _signed_in(app, app.state.runtime) as service:
        path = service.organization + "/app-plugins"
        listing = await service.client.get(path)
        enabled = await service.client.put(
            path + f"/{APP}", json={"enabled": True}, headers={"If-Match": listing.headers["etag"]}
        )
        assert enabled.status_code == 200, enabled.text
        account = await service.client.post(
            "/api/v1/model-providers",
            json={
                "type": "testing_model",
                "name": "App model",
                "config": {"base_url": scripted_model.url},
                "credential": {"api_key": "sk-scripted"},
            },
        )
        assert account.status_code == 201, account.text
        model = await service.client.post(
            "/api/v1/models",
            json={
                "provider_id": account.json()["id"],
                "key": "app-model",
                "name": "App Model",
                "config": {"model_name": "app-model", "model_api": "openai.chat_completions"},
            },
        )
        assert model.status_code == 201, model.text
        agent = await runs_kit.add_agent(service, "App Agent", model.json()["key"])
        first = await runs_kit.start_thread(service, agent, "first")
        waiting_agent = await runs_kit.add_agent(
            service,
            "Waiting Agent",
            model.json()["key"],
            client_tools=[{"name": "lookup", "description": "Lookup", "parameters_json_schema": {"type": "object"}}],
        )
        second = await runs_kit.start_thread(service, waiting_agent, "second")
        turned_off = await service.client.put(
            path + f"/{APP}", json={"enabled": False}, headers={"If-Match": enabled.headers["etag"]}
        )
        assert turned_off.status_code == 200, turned_off.text

        leases = await claim(service.runtime, worker_id="app-model-test", worker_build="test", limit=2)
        by_id = {lease.run_id: lease for lease in leases}
        first_lease = by_id[first["run"]["id"]]
        changed = replace(service.runtime, apps=AppCatalog(), registry=_registry(OSS, settings))
        with pytest.raises(ServiceError) as drift:
            await _plan(changed, first_lease)
        assert drift.value.details == {"reason": "app_inventory_mismatch", "app_id": APP}
        scripted_model.say("Opened after disablement", to="first")
        scripted_model.call("lookup", {}, call_id="lookup_1", to="second")
        await execute(service.runtime, first_lease, AttemptControl())
        completed = await runs_kit.get_run(service, first_lease.run_id)
        assert (completed["status"], completed["output"]) == ("completed", "Opened after disablement"), completed
        second_lease = by_id[second["run"]["id"]]
        await execute(service.runtime, second_lease, AttemptControl())
        waiting = await runs_kit.get_run(service, second_lease.run_id)
        assert waiting["status"] == "waiting", waiting

        fresh = await service.client.post(
            "/api/v1/threads", json=runs_kit.message(agent, "fresh"), headers=runs_kit.fresh_key()
        )
        resumed = await service.client.post(
            f"/api/v1/runs/{waiting['id']}/resume",
            json={"approvals": {}, "calls": {"lookup_1": {"status": "returned", "value": {}}}},
            headers=runs_kit.fresh_key(),
        )
        for rejected in (fresh, resumed):
            assert rejected.status_code == 422, rejected.text
            assert rejected.json()["error"]["code"] == "disabled"
            assert rejected.json()["error"]["details"]["app_id"] == APP


@pytest.mark.anyio
async def test_app_disabled_browser_rejects_start_but_stops_and_releases(settings, service_app):
    from a13n_service.app_sdk.providers import BrowserProviderDefinition, LiveBrowser

    from .test_browsers import Inputs, Supplier

    class StoppableSupplier(Supplier):
        async def stop(self, allocation_id, state):
            stopped = LiveBrowser(state, status="stopped")
            self.live[allocation_id] = stopped
            return stopped

    supplier = StoppableSupplier()

    async def factory(_config, _credential, _policy):
        return supplier

    definition = BrowserProviderDefinition(
        type="testing_browser",
        display_name="App Browser",
        configuration_model=Inputs,
        recipe_model=Inputs,
        backend_identity=lambda config: "test",
        provider_factory=factory,
        supports_stop=True,
        supports_viewer=True,
    )
    app = service_app(role="control", settings=settings, apps=(installed(definition),))
    async with app.router.lifespan_context(app), _signed_in(app, app.state.runtime) as service:
        path = service.organization + "/app-plugins"
        listing = await service.client.get(path)
        enabled = await service.client.put(
            path + f"/{APP}", json={"enabled": True}, headers={"If-Match": listing.headers["etag"]}
        )
        assert enabled.status_code == 200, enabled.text
        provider = await service.client.post(
            "/api/v1/browser-providers", json={"type": definition.type, "name": "Browser account"}
        )
        assert provider.status_code == 201, provider.text
        created = await service.client.post(
            "/api/v1/browsers", json={"provider_id": provider.json()["id"], "name": "App Browser", "prepare": True}
        )
        assert created.status_code == 201 and created.json()["status"] == "ready", created.text
        browser_id = created.json()["id"]
        endpoint = f"/api/v1/browsers/{browser_id}"
        turned_off = await service.client.put(
            path + f"/{APP}", json={"enabled": False}, headers={"If-Match": enabled.headers["etag"]}
        )
        assert turned_off.status_code == 200, turned_off.text
        view = (await service.client.get(endpoint)).json()
        assert view["provider_availability"] == "app_disabled" and view["supports_stop"] and view["supports_viewer"]
        stopped = await service.client.post(endpoint + "/stop", headers={"If-Match": created.headers["etag"]})
        assert stopped.status_code == 200 and stopped.json()["status"] == "stopped", stopped.text
        start = await service.client.post(endpoint + "/prepare")
        assert start.status_code == 422 and start.json()["error"]["details"]["app_id"] == APP, start.text
        deleted = await service.client.post(endpoint + "/release", headers={"If-Match": stopped.headers["etag"]})
        assert deleted.status_code == 200 and deleted.json()["status"] == "deleted", deleted.text
        assert not supplier.live


@pytest.fixture
async def app_environment(settings, service_app, runs_kit):
    from .environments_support import FAKE

    app = service_app(role="control", settings=settings, apps=(installed(FAKE),))
    async with app.router.lifespan_context(app), _signed_in(app, app.state.runtime) as service:
        await runs_kit.pause_sweeps(service)
        await set_app_enabled(service, True)
        provider = await service.client.post(
            "/api/v1/environment-providers", json={"name": "App provider", "type": FAKE.type}
        )
        assert provider.status_code == 201, provider.text
        template = await service.client.post(
            "/api/v1/environment-templates", json={"name": "App template", "provider_id": provider.json()["id"]}
        )
        assert template.status_code == 201, template.text
        yield service, template.json()


@pytest.mark.anyio
async def test_disabled_app_environment_template_is_read_only_except_disable_and_migration(app_environment, runs_kit):
    service, template = app_environment
    core = await service.client.post("/api/v1/environment-providers", json={"name": "Core", "type": "docker"})
    assert core.status_code == 201, core.text
    await set_app_enabled(service, False)

    url = f"/api/v1/environment-templates/{template['id']}"
    version = runs_kit.if_match(template)
    for patch in ({"name": "Rename"}, {"enabled": True}, {"enabled": False, "name": "Rename"}):
        rejected = await service.client.patch(url, json=patch, headers=version)
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["error"]["code"] == "disabled"
        assert rejected.json()["error"]["details"]["app_id"] == APP
    downgrade = await service.client.patch(url, json={"enabled": False}, headers=version)
    assert downgrade.status_code == 200 and not downgrade.json()["enabled"], downgrade.text
    migrated = await service.client.patch(
        url,
        json={"provider_id": core.json()["id"], "config": {"recipe": {}}, "enabled": True},
        headers={"If-Match": downgrade.headers["etag"]},
    )
    assert migrated.status_code == 200, migrated.text
    assert migrated.json()["enabled"] and migrated.json()["provider_id"] == core.json()["id"]


@pytest.mark.anyio
async def test_dynamic_environments_distinguish_run_activation_from_live_thread_policy(
    app_environment, runs_kit, scripted_model
):
    from a13n_service.runs.claim import claim
    from a13n_service.runs.environments.connections import list_connectable
    from a13n_service.runs.environments.lifecycle import advance
    from a13n_service.runs.platform_tokens import issue
    from a13n_service.tenancy.access import principal_for

    from .environments_support import environment, reserve
    from .platform_support import call as platform_call

    service, template = app_environment
    runtime = service.runtime
    agent = await runs_kit.create_agent(service, scripted_model)
    environment_id = (await reserve(service, template["id"]))["id"]
    await advance(runtime, environment_id, owner="app-environment-fixture")
    assert (await environment(service, environment_id))["status"] == "ready"
    async with transaction(runtime.storage) as session:
        actor = await principal_for(session, runtime.access, service.tenant.principal_id)

    async def workspace_options():
        page = await list_connectable(runtime, actor, service.tenant.workspace_id, q=None, limit=1, cursor=None)
        return [entry.environment_id for entry in page.items]

    assert await workspace_options() == [environment_id]
    previously_enabled = await runs_kit.start_thread(service, agent, "enabled")
    await set_app_enabled(service, False)
    disabled = await runs_kit.start_thread(service, agent, "disabled")
    assert await workspace_options() == []

    leases = await claim(runtime, worker_id="app-environment", worker_build="test", limit=2)
    for receipt, permitted in ((previously_enabled, True), (disabled, False)):
        lease = next(item for item in leases if item.run_id == receipt["run"]["id"])
        token = await issue(runtime, lease, frozenset({"environments"}))
        thread_path = f"/api/v1/threads/{lease.thread_id}/environments"
        before = await service.client.get(thread_path)
        initial_mounts = receipt["run"]["environment_mounts"]
        async with client(service, {"secret": token}) as mcp:
            selection = await platform_call(mcp, "list_connectable_environments")
            assert [entry["environment_id"] for entry in selection["items"]] == ([environment_id] if permitted else [])
            persistent = await platform_call(
                mcp,
                "connect_environment",
                alias="app-env",
                environment_id=environment_id,
                persist_to_thread=True,
                expected_version=before.headers["etag"],
            )
            assert persistent["error"]["code"] == "disabled"
            assert persistent["error"]["details"]["app_id"] == APP
            assert (await runs_kit.get_run(service, lease.run_id))["environment_mounts"] == initial_mounts
            transient = await platform_call(mcp, "connect_environment", alias="app-env", environment_id=environment_id)
            if permitted:
                assert transient["status"] == "accepted" and not transient["persisted_to_thread"]
            else:
                assert transient["error"]["code"] == "disabled"
                assert transient["error"]["details"]["app_id"] == APP
        after = await service.client.get(thread_path)
        assert after.json() == before.json() and after.headers["etag"] == before.headers["etag"]
        run_mounts = (await runs_kit.get_run(service, lease.run_id))["environment_mounts"]
        assert [mount["name"] for mount in run_mounts if mount["name"] == "app-env"] == (
            ["app-env"] if permitted else []
        )

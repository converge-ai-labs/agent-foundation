"""Exercise trusted plugin admission and the Host-owned OAuth runtime."""

import os
import sys
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from importlib.metadata import EntryPoint
from types import ModuleType
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import httpx2
import pytest
from a13n_harness.configuration import RunConfiguration
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.model_accounts.login import LoginRequest
from a13n_harness_ui.model_accounts.models import AccountStoreConflictError
from a13n_harness_ui.model_authoring import ModelOptionsRequest, ModelRecipeRequest
from a13n_harness_ui.model_providers import (
    AccountContext,
    AuthorizedAccount,
    BuildModelContext,
    CallbackChallenge,
    DeviceChallenge,
    LoopbackCallbackSpec,
    ModelProviderDeclaration,
    ModelProviderPlugin,
    OAuthContext,
    PluginModelSuggestion,
)
from a13n_harness_ui.model_providers.catalog import ModelProviderCatalog
from a13n_harness_ui.model_providers.credentials import PluginAccountStore, PluginCredentialSource
from a13n_harness_ui.model_providers.transport import provider_http_client
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from anyio import create_task_group, fail_after, sleep
from pydantic import BaseModel, Field
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


class ExampleSettings(BaseModel):
    workspace: str = Field(default="team", title="Workspace")


class ExampleProvider(ModelProviderPlugin):
    configuration_model = ExampleSettings
    refreshes = 0

    def declaration(self) -> ModelProviderDeclaration:
        return ModelProviderDeclaration(
            provider_key="example-oauth",
            display_name="Example Cloud",
            logo_url="https://cdn.example.test:443/icons/logo.svg?v=1",
            allowed_origins=("https://model.example.test",),
            login_methods=("device", "browser", "manual_callback"),
            loopback_callback=LoopbackCallbackSpec(),
            supports_model_discovery=True,
            models=(PluginModelSuggestion(model_id="example-text", label="Example Text"),),
            default_model="example-text",
        )

    async def start_device_login(self, ctx: OAuthContext) -> DeviceChallenge:
        return DeviceChallenge(
            verification_url="https://model.example.test/activate",
            user_code="TEST-0000",
            expires_in=30,
            poll_interval=1,
            state={"internal": "not projected"},
        )

    async def poll_device_login(self, ctx: OAuthContext, challenge: DeviceChallenge) -> AuthorizedAccount:
        assert challenge.state == {"internal": "not projected"}
        return AuthorizedAccount(upstream_account_id="team", credentials={"access_token": "example-initial"})

    async def begin_callback_login(self, ctx: OAuthContext) -> CallbackChallenge:
        assert ctx.pkce and ctx.redirect_uri
        query = urlencode(
            {
                "state": ctx.pkce.state,
                "redirect_uri": ctx.redirect_uri,
                "code_challenge_method": "S256",
                "code_challenge": ctx.pkce.challenge_s256,
            }
        )
        return CallbackChallenge(
            authorization_url=f"https://model.example.test/authorize?{query}", expires_in=30, state={}
        )

    async def complete_callback_login(
        self, ctx: OAuthContext, challenge: CallbackChallenge, callback_params: Mapping[str, str]
    ) -> AuthorizedAccount:
        assert ctx.pkce and callback_params["code"] == "example-grant"
        return AuthorizedAccount(upstream_account_id="team", credentials={"access_token": "example-initial"})

    async def refresh_credentials(self, ctx: OAuthContext, current: AuthorizedAccount) -> AuthorizedAccount:
        self.refreshes += 1
        await sleep(0.02)
        return current.model_copy(update={"credentials": {"access_token": "example-renewed"}})

    def build_model(self, ctx: BuildModelContext) -> FunctionModel:
        async def reply(_messages: list[ModelMessage], _info: AgentInfo) -> AsyncIterator[str]:
            yield "Response from Example Cloud"

        return FunctionModel(stream_function=reply)

    async def discover_models(self, ctx: AccountContext) -> tuple[PluginModelSuggestion, ...]:
        return (PluginModelSuggestion(model_id="discovered", label="Discovered Model", base_model="openai:gpt-5.4"),)


def test_entry_points_and_explicit_plugins_share_registration(monkeypatch):
    module = ModuleType("example_oauth_test_plugin")
    module.ExampleProvider = ExampleProvider
    monkeypatch.setitem(sys.modules, module.__name__, module)
    group = "a13n_harness_ui.model_providers"
    point = EntryPoint(name="example-oauth", value=f"{module.__name__}:ExampleProvider", group=group)
    broken = EntryPoint(name="broken", value=f"{module.__name__}:MissingProvider", group=group)
    installed = ModelProviderCatalog(installed=(point, broken))
    embedded = ModelProviderCatalog((ExampleProvider(),), installed=())
    assert installed.registrations[point.name].declaration == embedded.registrations[point.name].declaration
    assert (
        installed.registrations[point.name].configuration_schema
        == embedded.registrations[point.name].configuration_schema
    )
    assert len(installed.diagnostics) == 1
    conflicts = ModelProviderCatalog((ExampleProvider(),), installed=(point, broken))
    assert not conflicts.registrations
    assert len(conflicts.diagnostics) == 2


@pytest.mark.usefixtures("migrated_databases")
async def test_webui_admits_provider_logo_origins_without_loading_pricing(tmp_path, monkeypatch):
    from a13n_harness_ui import app as app_module
    from a13n_harness_ui import model_authoring
    from a13n_harness_ui.webui import create_webui

    config = tmp_path / "config.yaml"
    config.write_text('schema_version: "1"\n')
    (tmp_path / "index.html").write_text("<!doctype html>")
    connections = app_module.SUBSCRIPTION_CONNECTIONS[:2]
    builtins = []
    for connection, url in zip(
        connections,
        ("https://builtin.example.test:8443/logo.svg", "https://builtin.example.test:8443/logo.png"),
        strict=True,
    ):
        assert connection.account is not None
        builtins.append(
            connection.model_copy(update={"account": connection.account.model_copy(update={"logo_url": url})})
        )
    monkeypatch.setattr(app_module, "SUBSCRIPTION_CONNECTIONS", tuple(builtins))

    def unexpected_pricing():
        pytest.fail("WebUI logo metadata must not construct the pricing catalog")

    @asynccontextmanager
    async def factory():
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        async with open_harness_ui_app(
            settings,
            configuration_path=config,
            integrations=HarnessUiIntegrations(model_providers=(ExampleProvider(),)),
        ) as app:
            yield app

    server = create_webui(factory, api_key="test-only-key", static_root=tmp_path, no_update_check=True)
    with monkeypatch.context() as patch:
        patch.setattr(model_authoring, "get_current_pricing_catalog", unexpected_pricing)
        async with (
            server.router.lifespan_context(server),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://127.0.0.1") as client,
        ):
            response = await client.get("/")
            response.raise_for_status()
            images = next(
                item.split()
                for item in response.headers["content-security-policy"].split(";")
                if item.strip().startswith("img-src ")
            )
            assert images.count("https://cdn.example.test") == 1
            assert images.count("https://builtin.example.test:8443") == 1
            assert "https://model.example.test" not in images


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("method", ["device", "browser", "manual_callback"])
async def test_plugin_login_and_discovery(tmp_path, method):
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(
        settings,
        configuration_path=tmp_path / "config.yaml",
        integrations=HarnessUiIntegrations(model_providers=(ExampleProvider(),)),
    ) as app:
        choices = await app.model_choices()
        connection = next(item for item in choices.connections if item.id == "example-oauth")
        assert connection.account and connection.account.managed_accounts
        assert connection.account in (await app.subscriptions()).providers
        assert choices.base_models
        request = LoginRequest.model_validate({"provider": connection.id, "method": method})
        status = await app.start_login(request)
        with fail_after(8):
            while status.state == "starting":
                await sleep(0.02)
                status = await app.login_status(status.session_id)
            assert status.state == "waiting", status
            assert status.verification_url
            if method != "device":
                values = parse_qs(urlsplit(status.verification_url).query)
                redirect = values["redirect_uri"][0]
                state = values["state"][0]
                with pytest.raises(Exception, match="callback"):
                    await app.submit_login_callback(status.session_id, f"{redirect}?code=wrong&state=wrong")
                callback = f"{redirect}?code=example-grant&state={state}"
                if method == "browser":
                    async with httpx2.AsyncClient() as client:
                        response = await client.get(callback)
                        assert response.status_code == 200
                else:
                    await app.submit_login_callback(status.session_id, callback)
            while status.state == "waiting":
                await sleep(0.02)
                status = await app.login_status(status.session_id)
            assert status.state == "succeeded", status
        account_file = tmp_path / "data/oauth/accounts/acct-example-oauth-default.json"
        assert account_file.is_file()
        if os.name == "posix":
            assert account_file.stat().st_mode & 0o777 == 0o600
        models = await app.discover_account_models(connection.id)
        assert models[0].base_model == "openai:gpt-5.4"
        options = await app.model_options(ModelOptionsRequest(connection=connection.id, model_id="discovered"))
        assert options.base_model == "openai:gpt-5.4"
        assert options.known_context_window
        assert options.characteristics.capabilities
        assert options.pricing is not None and options.pricing.key == "openai:gpt-5.4"
        recipe = await app.prepare_model(ModelRecipeRequest(connection=connection.id, model_id="discovered"))
        assert recipe.base_model == "openai:gpt-5.4"
        assert recipe.authentication.kind == "plugin_subscription"


class StreamingResponse(httpx2.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"upstream response"


async def test_exact_origin_and_concurrent_401_refresh(tmp_path):
    plugin = ExampleProvider()
    registration = ModelProviderCatalog((plugin,), installed=()).registrations["example-oauth"]
    store = PluginAccountStore(tmp_path, provider="example-oauth", account_id="acct-example-oauth-default")
    await store.write(
        AuthorizedAccount(upstream_account_id="team", credentials={"access_token": "example-initial"}), None
    )
    snapshot = await store.read()
    source = PluginCredentialSource(store, registration, expected_generation=snapshot.generation)
    received = []

    async def upstream(request):
        token = request.headers["authorization"]
        received.append(token)
        await sleep(0.03)
        return httpx2.Response(401 if token.endswith("initial") else 200, stream=StreamingResponse())

    async with provider_http_client(registration.declaration, transport=httpx2.MockTransport(upstream)) as client:

        async def ask():
            response = await client.post(
                "https://model.example.test/infer", json={"prompt": "hello"}, auth=source.bearer_auth({})
            )
            assert response.status_code == 200

        async with create_task_group() as tasks:
            tasks.start_soon(ask)
            tasks.start_soon(ask)
        assert plugin.refreshes == 1
        assert len(received) == 4
        with pytest.raises(ValueError, match="exact"):
            await client.get("https://model.example.test:444/infer", auth=source.bearer_auth({}))
        with pytest.raises(ValueError, match="authority"):
            await client.get(
                "https://model.example.test/infer", headers={"Host": "other.example.test"}, auth=source.bearer_auth({})
            )
    async with provider_http_client(
        registration.declaration,
        RunConfiguration(allowed_hosts=("other.example.test",)),
        transport=httpx2.MockTransport(upstream),
    ) as client:
        with pytest.raises(Exception, match="allowed"):
            await client.get("https://model.example.test/infer", auth=source.bearer_auth({}))
    latest = await store.read()
    await store.write(
        AuthorizedAccount(upstream_account_id="switched", credentials={"access_token": "switched"}), latest.digest
    )
    with pytest.raises(AccountStoreConflictError):
        await source.current()


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("strategy", ["ordered", "weighted"])
async def test_plugin_group_routes_a_real_run(tmp_path, strategy):
    import yaml
    from a13n_harness_ui.model_accounts.managed import SubscriptionAccounts
    from a13n_harness_ui.surfaces import RootOperationStatus

    from .test_app import _write_configuration

    root = _write_configuration(tmp_path)
    model_path = tmp_path / "models/primary.yaml"
    model = yaml.safe_load(model_path.read_text())
    model.update(
        route="example-oauth:example-text",
        authentication={"kind": "plugin_subscription", "provider": "example-oauth", "group": "example-pool"},
        model_configuration={"workspace": "inference"},
    )
    model_path.write_text(yaml.safe_dump(model))
    accounts = SubscriptionAccounts(tmp_path / "data")
    first = await accounts.create("example-oauth", "Paused")
    second = await accounts.create("example-oauth", "Active")
    for account in (first, second):
        await accounts.publish_plugin_login(
            account,
            None,
            AuthorizedAccount(upstream_account_id=account.name, credentials={"access_token": "example-token"}),
            allow_account_switch=False,
        )
    await accounts.update(first.id, enabled=False)
    directory = tmp_path / "subscription_groups"
    directory.mkdir()
    (directory / "example.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "1",
                "kind": "subscription_group",
                "id": "example-pool",
                "name": "Example pool",
                "strategy": strategy,
                "provider": "example-oauth",
                "accounts": [{"account": first.id, "weight": 100}, {"account": second.id, "weight": 1}],
            }
        )
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(
        settings, configuration_path=root, integrations=HarnessUiIntegrations(model_providers=(ExampleProvider(),))
    ) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="hello")
        operation = await app.wait_root_operation(receipt.receipt_id)
        assert operation.status is RootOperationStatus.completed, operation
        assert operation.main_account is not None
        assert operation.main_account.account_id == second.id


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("method", ["browser", "manual_callback"])
async def test_google_ai_plan_login_and_private_refresh(tmp_path, monkeypatch, method):
    from datetime import UTC, datetime, timedelta

    from a13n_harness.providers.model.oauth.google_ai_plan import (
        DPoPKey,
        GoogleAIPlanClient,
        GoogleAIPlanConsentRequired,
        GoogleAIPlanCredentials,
        GoogleAIPlanFlow,
    )
    from a13n_harness_ui.model_accounts.models import AccountStoreError
    from a13n_harness_ui.model_providers import google_ai_plan

    registration = GoogleAIPlanClient.configured("fixture-client", "fixture-secret")
    initial = GoogleAIPlanCredentials(
        account_id="fixture-subject",
        client_id=registration.client_id,
        registration_binding=registration.binding,
        access_token="fixture-initial-access",
        refresh_token="fixture-initial-refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        dpop_jwk=DPoPKey.generate(),
        dpop_nonce="fixture-initial-nonce",
    )
    exchanges = []

    async def exchange(flow, code):
        assert flow.registration == registration
        assert flow.code_verifier and flow.nonce
        exchanges.append(code)
        if len(exchanges) == 1:
            raise GoogleAIPlanConsentRequired()
        return initial

    monkeypatch.setattr(GoogleAIPlanFlow, "exchange_code", exchange)
    monkeypatch.setenv("A13N_GOOGLE_AI_PLAN_CLIENT_ID", "deployment-client")
    monkeypatch.setenv("A13N_GOOGLE_AI_PLAN_CLIENT_SECRET", "deployment-secret")
    root = tmp_path / "data"
    settings = HarnessUiSettings(storage=StorageSettings(data_root=root), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=tmp_path / "config.yaml") as app:
        connection = next(item for item in (await app.model_choices()).connections if item.id == "google-ai-plan")
        assert connection.account and connection.account.managed_accounts
        request = LoginRequest.model_validate({"provider": connection.id, "method": method})
        assert (await app.google_ai_plan_client_status()).source == "deployment"
        saved = await app.update_google_ai_plan_client(registration)
        assert saved.source == "stored" and saved.client_id == registration.client_id
        assert "fixture-secret" not in saved.model_dump_json()
        first = await app.start_login(request)
        with fail_after(8):
            while first.state == "starting":
                await sleep(0.02)
                first = await app.login_status(first.session_id)
            assert first.verification_url
            fields = parse_qs(urlsplit(first.verification_url).query)
            assert "prompt" not in fields and fields["client_id"] == [registration.client_id]
            await app.submit_login_callback(
                first.session_id,
                fields["redirect_uri"][0] + "?" + urlencode({"code": "first-code", "state": fields["state"][0]}),
            )
            while first.state == "waiting":
                await sleep(0.02)
                first = await app.login_status(first.session_id)
        assert first.state == "failed" and first.error_code == "oauth_reauthentication_required"
        status = await app.start_login(request)
        with fail_after(8):
            while status.state == "starting":
                await sleep(0.02)
                status = await app.login_status(status.session_id)
            assert status.state == "waiting" and status.verification_url
            fields = parse_qs(urlsplit(status.verification_url).query)
            assert fields["code_challenge_method"] == ["S256"] and fields["prompt"] == ["consent"]
            callback = (
                fields["redirect_uri"][0] + "?" + urlencode({"code": "fixture-code", "state": fields["state"][0]})
            )
            with pytest.raises(Exception, match="callback"):
                await app.submit_login_callback(status.session_id, callback + "&code=duplicate")
            if method == "browser":
                async with httpx2.AsyncClient(trust_env=False) as client:
                    assert (await client.get(callback)).status_code == 200
            else:
                await app.submit_login_callback(status.session_id, callback)
            while status.state == "waiting":
                await sleep(0.02)
                status = await app.login_status(status.session_id)
            assert status.state == "succeeded", status
        assert exchanges == ["first-code", "fixture-code"]
        assert "fixture-initial" not in status.model_dump_json()
    oauth_root = root / "oauth"
    account_id = "acct-google-ai-plan-default"
    store = PluginAccountStore(oauth_root, provider="google-ai-plan", account_id=account_id)
    snapshot = await store.read()
    assert snapshot.account is not None
    assert (
        GoogleAIPlanCredentials.model_validate(
            google_ai_plan._HostCredentials.model_validate(snapshot.account.credentials).model_dump(
                exclude={"registration_revision"}
            )
        )
        == initial
    )
    if os.name == "posix":
        assert (oauth_root / "accounts" / f"{account_id}.json").stat().st_mode & 0o777 == 0o600
        assert (oauth_root / "google-ai-plan-client.json").stat().st_mode & 0o777 == 0o600
    plugin = google_ai_plan.GoogleAIPlanPlugin()
    plugin.bind_store(oauth_root)
    admitted = ModelProviderCatalog((plugin,), installed=()).registrations["google-ai-plan"]
    source = PluginCredentialSource(store, admitted, expected_generation=snapshot.generation)
    updates = {"refresh_token": "fixture-rotated", "dpop_nonce": "fixture-renewed-nonce"}
    refreshes = []

    async def refresh(client_registration, http, current):
        assert (
            client_registration == registration
            and current.model_dump(exclude={"registration_revision"}) == initial.model_dump()
        )
        refreshes.append(current)
        await sleep(0.03)
        return current.model_copy(update=updates)

    monkeypatch.setattr(google_ai_plan, "refresh_google_ai_plan", refresh)
    _, digest = await source.current()
    async with create_task_group() as tasks:
        tasks.start_soon(source.refresh, digest)
        tasks.start_soon(source.refresh, digest)
    latest = await store.read()
    assert len(refreshes) == 1 and latest.generation == snapshot.generation and latest.account is not None
    assert GoogleAIPlanCredentials.model_validate(
        google_ai_plan._HostCredentials.model_validate(latest.account.credentials).model_dump(
            exclude={"registration_revision"}
        )
    ) == initial.model_copy(update=updates)

    expired = {**latest.account.credentials, "refresh_token_expires_at": "2000-01-01T00:00:00Z"}
    await store.write(
        latest.account.model_copy(update={"credentials": expired}), latest.digest, generation=latest.generation
    )
    projection = await store.inspect(plugin)
    assert not projection.usable and projection.required_action == "reauthenticate"
    assert projection.message and "every 7 days" in projection.message
    with pytest.raises(AccountStoreError, match="every 7 days"):
        await source.current()
    assert len(refreshes) == 1
    assert (await plugin.update_client(None)).source == "deployment"


async def test_google_ai_plan_requires_explicit_client_registration(monkeypatch):
    from a13n_harness_ui.model_providers.google_ai_plan import GoogleAIPlanPlugin

    monkeypatch.delenv("A13N_GOOGLE_AI_PLAN_CLIENT_ID", raising=False)
    monkeypatch.delenv("A13N_GOOGLE_AI_PLAN_CLIENT_SECRET", raising=False)
    assert (await GoogleAIPlanPlugin().client_status()).source == "unconfigured"


async def test_google_ai_plan_host_inference_settings_are_private_and_separate(tmp_path, monkeypatch):
    from a13n_harness.providers.model.oauth.google_ai_plan import GoogleAIPlanClient
    from a13n_harness_ui.model_providers.google_ai_plan import GoogleAIPlanInferenceUpdate, GoogleAIPlanPlugin
    from pydantic import ValidationError
    from pydantic_ai.exceptions import ModelAPIError
    from pydantic_ai.messages import ModelRequest, UserPromptPart
    from pydantic_ai.models import ModelRequestParameters, override_allow_model_requests

    monkeypatch.setenv("A13N_GOOGLE_AI_PLAN_USER_AGENT", "fixture-deployment/1")
    monkeypatch.setenv("A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS", '{"X-Deployment":"fixture-deployment"}')
    plugin = GoogleAIPlanPlugin()
    plugin.bind_store(tmp_path)
    await plugin.update_client(GoogleAIPlanClient.configured("fixture-id", "fixture-secret"))
    status = await plugin.update_inference(GoogleAIPlanInferenceUpdate(extra_headers={"X-Missing": None}))
    assert not status.saved
    assert (await plugin.load_inference()).extra_headers == {"x-deployment": "fixture-deployment"}
    state, _ = await plugin._snapshot()
    before = state.revision
    with pytest.raises(ValidationError):
        await plugin.update_inference(GoogleAIPlanInferenceUpdate(extra_headers={"Proxy-Tag": "blocked"}))
    status = await plugin.update_inference(GoogleAIPlanInferenceUpdate(extra_headers={"X-Fixture": "fixture-private"}))
    assert status.header_names == ("x-fixture",) and status.user_agent is None
    status = await plugin.update_inference(GoogleAIPlanInferenceUpdate(user_agent="my-org-agent/1.0"))
    assert status.header_names == ("x-fixture",) and "fixture-private" not in status.model_dump_json()
    restored = GoogleAIPlanPlugin()
    restored.bind_store(tmp_path)
    assert (await restored._snapshot())[0].revision == before
    if os.name == "posix":
        assert (tmp_path / "google-ai-plan-client.json").stat().st_mode & 0o777 == 0o600

    def respond(request):
        assert request.headers["user-agent"] == "my-org-agent/1.0"
        assert request.headers["x-fixture"] == "fixture-private"
        assert "x-deployment" not in request.headers and "x-goog-user-project" not in request.headers
        return httpx2.Response(400, json={})

    async with httpx2.AsyncClient(
        headers={"x-goog-user-project": "blocked"}, transport=httpx2.MockTransport(respond)
    ) as client:
        model = restored.build_model(BuildModelContext(client, lambda _: httpx2.Auth(), "gemini-4-hydrogen", None))
        with override_allow_model_requests(True), pytest.raises(ModelAPIError):
            await model.request([ModelRequest(parts=[UserPromptPart("Hello")])], None, ModelRequestParameters())
    mixed = await restored.update_inference(GoogleAIPlanInferenceUpdate(extra_headers={"X-Next": "added"}))
    assert mixed.header_names == ("x-fixture", "x-next")
    changed = await restored.update_inference(
        GoogleAIPlanInferenceUpdate(extra_headers={"X-Fixture": None, "X-Next": "changed"})
    )
    assert changed.header_names == ("x-next",) and "changed" not in changed.model_dump_json()
    assert (await restored.load_inference()).extra_headers == {"x-next": "changed"}
    with pytest.raises(ValidationError):
        GoogleAIPlanInferenceUpdate(extra_headers={"X-Next": None, "x-next": "duplicate"})
    with pytest.raises(ValidationError):
        await restored.update_inference(
            GoogleAIPlanInferenceUpdate(extra_headers={f"X-Fresh-{index}": "new" for index in range(32)})
        )
    assert (await restored.inference_status()).header_names == ("x-next",)
    await restored.update_inference(GoogleAIPlanInferenceUpdate(extra_headers={"X-Next": None}))
    assert (await restored.load_inference()).extra_headers == {}
    await restored.update_inference(None)
    assert (await restored.load_inference()).extra_headers == {"x-deployment": "fixture-deployment"}
    assert (await restored._snapshot())[0].revision == before

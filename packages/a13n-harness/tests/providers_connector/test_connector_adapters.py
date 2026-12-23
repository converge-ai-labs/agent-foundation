from __future__ import annotations

import json

import httpx2
import pytest
from a13n_harness.providers.connector.composio.runtime import ComposioProvider
from a13n_harness.providers.connector.configuration import ApiKeyCredentials
from a13n_harness.providers.connector.contracts import ConnectionBinding, ConnectorProviderError, SetupContext
from a13n_harness.providers.connector.http import ConnectorHttpClient
from jsonschema import Draft202012Validator
from pydantic import ValidationError

pytestmark = pytest.mark.anyio


class _AllowEndpoint:
    async def validate(self, endpoint: str) -> str:
        return endpoint.rstrip("/")


def _context(*, callback: bool = False) -> SetupContext:
    return SetupContext(
        connector_key="github",
        external_user_correlation="usrh_opaque",
        callback_url=("https://foundation.example/connector-setup/callback" if callback else None),
    )


def _composio(http_client: httpx2.AsyncClient) -> ComposioProvider:
    return ComposioProvider(
        ConnectorHttpClient(http_client, _AllowEndpoint(), response_max_bytes=1024 * 1024),
        ApiKeyCredentials(api_key="secret"),
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error_fields", "expected_error_fields"),
    [({"error": None}, {}), ({"error": "notice"}, {"error": "notice"})],
)
async def test_composio_verified_callback_safe_projection_and_pinned_tool_version(
    error_fields: dict[str, str | None], expected_error_fields: dict[str, str]
) -> None:
    requests: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/toolkits"):
            return httpx2.Response(
                200, json={"items": [{"slug": "github", "name": "GitHub", "meta": {"version": "20260903_01"}}]}
            )
        if path.endswith("/auth_configs"):
            return httpx2.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "ac_github",
                            "toolkit": {"slug": "github"},
                            "status": "ENABLED",
                            "auth_scheme": "OAUTH2",
                            "credentials": {"client_secret": "excluded"},
                        }
                    ]
                },
            )
        if path.endswith("/toolkits/github"):
            return httpx2.Response(
                200,
                json={
                    "slug": "github",
                    "name": "GitHub",
                    "meta": {"version": "20260903_01"},
                    "auth_config_details": [
                        {"mode": "OAUTH2", "fields": {"connected_account_initiation": {"required": [], "optional": []}}}
                    ],
                },
            )
        if path.endswith("/tools/GITHUB_CREATE"):
            assert request.url.params["version"] == "20260903_01"
            return httpx2.Response(
                200,
                json={
                    "slug": "GITHUB_CREATE",
                    "toolkit": {"slug": "github"},
                    "version": "20260903_01",
                    "input_parameters": {"type": "object"},
                    "output_parameters": {
                        "type": "object",
                        "$defs": {"Result": {"type": "object", "required": ["id"]}},
                        "properties": {
                            "data": {"$ref": "#/$defs/Result"},
                            "successful": {"type": "boolean"},
                            "error": {"type": "string"},
                        },
                        "required": ["data", "successful"],
                    },
                },
            )
        if path.endswith("/connected_accounts/link"):
            return httpx2.Response(
                200,
                json={
                    "connected_account_id": "ca_external",
                    "link_token": "not-a-callback-session",
                    "expires_at": "2026-09-09T12:00:00Z",
                    "redirect_url": "https://connect.composio.dev/link/private",
                },
            )
        if path.endswith("/connected_accounts"):
            return httpx2.Response(200, json={"items": []})
        if path.endswith("/connected_accounts/complete_auth"):
            return httpx2.Response(200, json={"connected_account_id": "ca_external", "toolkit_slug": "github"})
        if path.endswith("/connected_accounts/ca_external"):
            return httpx2.Response(200, json=_composio_account())
        if path.endswith("/api/v3.1/tools"):
            assert request.url.params["toolkit_versions[github]"] == "20260903_01"
            return httpx2.Response(
                200,
                json={
                    "items": [
                        {
                            "slug": "GITHUB_CREATE",
                            "description": "Create",
                            "input_parameters": {"type": "object"},
                        }
                    ],
                    "toolkit_version": "20260903_01",
                },
            )
        if path.endswith("/execute/GITHUB_CREATE"):
            body = json.loads(request.content)
            if body.get("user_id") != "usrh_opaque":
                return httpx2.Response(400, json={"error": "User ID is required with connected account"})
            return httpx2.Response(200, json={"successful": True, "data": {"id": 1, "nullable": None}, **error_fields})
        if path.endswith("/revoke"):
            return httpx2.Response(200, json={"status": "REVOKED"})
        raise AssertionError(f"unexpected request: {request.method} {path}")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http_client:
        adapter = _composio(http_client)
        setup = {"auth_config_id": "ac_github", "toolkit_version": "20260903_01"}
        await adapter.test()
        started = await adapter.start_setup(
            setup=setup,
            context=_context(callback=True),
        )
        inspection = await adapter.complete_setup(
            session_uri="opaque-session",
            context=_context(callback=True),
            expected_external_ref=started.external_ref,
        )
        connection = adapter.connect(
            ConnectionBinding(
                external_user_correlation="usrh_opaque", external_ref=started.external_ref, connector_key="github"
            )
        )
        catalog = await connection.discover_tools(
            cursor=None,
        )
        outcome = await connection.execute_tool(
            tool_key="GITHUB_CREATE",
            provider_version=catalog.items[0].provider_version,
            arguments={},
            request_id="op_2",
        )

    assert started.expected_metadata == {"auth_config_id": "ac_github", "auth_scheme": "OAUTH2"}
    assert inspection.status == "ready"
    assert "state" not in inspection.safe_metadata
    assert "access_token" not in inspection.safe_metadata
    assert outcome.kind == "succeeded"
    assert outcome.result == {"successful": True, "data": {"id": 1, "nullable": None}, **expected_error_fields}
    assert catalog.items[0].output_schema is not None
    Draft202012Validator(catalog.items[0].output_schema).validate(outcome.result)
    execute_body = json.loads(requests[-1].content)
    assert execute_body["connected_account_id"] == "ca_external"
    assert execute_body["version"] == "20260903_01"


def test_connector_setup_contracts_reject_provider_credentials_and_unpinned_versions() -> None:
    with pytest.raises(ValidationError):
        from a13n_harness.providers.connector.composio.configuration import ComposioSetup

        ComposioSetup.model_validate({"auth_config_id": "ac", "toolkit_version": "latest"})


def _composio_account() -> dict[str, object]:
    return {
        "id": "ca_external",
        "toolkit": {"slug": "github"},
        "user_id": "usrh_opaque",
        "status": "ACTIVE",
        "alias": "Work",
        "state": {"access_token": "masked"},
        "access_token": "masked",
    }


@pytest.mark.anyio
@pytest.mark.parametrize("malformed", [{"slug": "other"}, "github"])
async def test_composio_account_inspection_rejects_invalid_toolkit(malformed):
    account = _composio_account()
    account["toolkit"] = malformed
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=account))
    ) as http:
        with pytest.raises(ConnectorProviderError):
            await _composio(http).inspect_setup(setup_ref="ca_external", context=_context(callback=True))


@pytest.mark.anyio
async def test_composio_account_disabled_flag_overrides_active_status():
    account = {**_composio_account(), "is_disabled": True}
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=account))
    ) as http:
        inspection = await _composio(http).inspect_setup(setup_ref="ca_external", context=_context(callback=True))
        assert inspection.status == "disabled"


@pytest.mark.parametrize(
    "url",
    [
        "http://connect.composio.dev/link/test",
        "https://connect.composio.dev.evil.example/link",
        "https://user:secret@connect.composio.dev/link",
        "https://connect.composio.dev:444/link",
        "https://backend.composio.dev/link/test",
    ],
)
def test_composio_authorization_origin_is_exact(url):
    from a13n_harness.providers.connector.composio.runtime import _authorization_url

    with pytest.raises(ValueError):
        _authorization_url(url)


@pytest.mark.anyio
async def test_same_type_accounts_have_independent_directories_and_bindings() -> None:
    from contextlib import AsyncExitStack

    from a13n_harness.providers.connector.builtins import COMPOSIO

    requests: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.url.path.endswith("/toolkits/github"):
            return httpx2.Response(
                200,
                json={
                    "slug": "github",
                    "name": "GitHub",
                    "meta": {"version": "20260903_01"},
                    "auth_config_details": [{"mode": "OAUTH2", "fields": {"connected_account_initiation": {}}}],
                },
            )
        if request.url.path.endswith("/toolkits"):
            return httpx2.Response(
                200,
                json={
                    "items": [
                        {
                            "slug": "github",
                            "name": "GitHub",
                            "meta": {"version": "20260903_01"},
                            "credentials": "must not leak",
                        },
                        {"slug": "slack", "name": "Slack", "meta": {"version": "20260903_01"}},
                    ]
                },
            )
        if request.url.path.endswith("/auth_configs"):
            return httpx2.Response(
                200,
                json={
                    "items": [
                        {
                            "id": request.headers["x-api-key"] + "-config",
                            "toolkit": {"slug": "github"},
                            "status": "ENABLED",
                            "auth_scheme": "OAUTH2",
                            "credentials": {"secret": "must not leak"},
                        },
                        {
                            "id": "key-config",
                            "toolkit": {"slug": "slack"},
                            "status": "ENABLED",
                            "auth_scheme": "API_KEY",
                        },
                    ]
                },
            )
        raise AssertionError("construction, closing, and rejected setup must perform no remote mutation")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        transport = ConnectorHttpClient(http, _AllowEndpoint(), response_max_bytes=65536)
        definition = COMPOSIO
        assert requests == []
        assert definition.credential_model.model_json_schema()["properties"]["api_key"]["writeOnly"] is True
        async with AsyncExitStack() as stack:
            first = await stack.enter_async_context(definition.open({}, {"api_key": "first"}, http=transport))
            second = await stack.enter_async_context(definition.open({}, {"api_key": "second"}, http=transport))
            first_items = await first.discover_connectors(query=None, cursor=None, limit=50)
            second_items = await second.discover_connectors(query=None, cursor=None, limit=50)
            assert (await first.discover_connector("github")).setup_schema != (
                await second.discover_connector("github")
            ).setup_schema
            assert first_items.items[1].authentication_methods == ()
            assert len(second_items.items) == 2
            assert "must not leak" not in repr(first_items)
            with pytest.raises(ConnectorProviderError, match="invalid_setup_options"):
                await second.start_setup(
                    setup={"auth_config_id": "first-config", "toolkit_version": "20260903_01"},
                    context=_context(callback=True),
                )
            count = len(requests)
            second.connect(
                ConnectionBinding(
                    external_user_correlation="usrh_opaque", external_ref="verified", connector_key="github"
                )
            )
            assert len(requests) == count
            assert not http.is_closed


@pytest.mark.anyio
async def test_discovery_rejects_repeated_pages_and_partial_failures() -> None:
    from a13n_harness.providers.connector.directory import DirectoryBudget, directory_items

    for responses in [
        [
            httpx2.Response(200, json={"items": [{}], "next_cursor": "same"}),
            httpx2.Response(200, json={"items": [{}], "next_cursor": "same"}),
        ],
        [httpx2.Response(200, json={"items": [{}], "next_cursor": "second"}), httpx2.Response(503)],
    ]:
        pages = iter(responses)
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _, pages=pages: next(pages))) as http:
            with pytest.raises(ConnectorProviderError):
                await directory_items(
                    ConnectorHttpClient(http, _AllowEndpoint(), response_max_bytes=65536),
                    endpoint="https://backend.composio.dev",
                    api_key="secret",
                    path="/api/v3.1/toolkits",
                    budget=DirectoryBudget(),
                )


@pytest.mark.anyio
async def test_malformed_setup_response_retains_unknown_outcome(monkeypatch) -> None:
    from a13n_harness.providers.connector.composio.catalog import AuthConfiguration, ComposioCatalog
    from a13n_harness.providers.connector.contracts import DiscoveredConnector

    async def connector(self, key):
        return DiscoveredConnector(
            key=key, name="GitHub", setup_schema={"type": "object"}, authentication_methods=("OAUTH2",)
        )

    async def resolve(self, *args):
        return AuthConfiguration("ac", "Test", "github", True, "OAUTH2")

    monkeypatch.setattr(ComposioCatalog, "connector", connector)
    monkeypatch.setattr(ComposioCatalog, "prepare_setup", resolve)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json={}))) as http:
        with pytest.raises(ConnectorProviderError) as raised:
            await _composio(http).start_setup(
                setup={"auth_config_id": "ac", "toolkit_version": "20260903_01"}, context=_context(callback=True)
            )
        assert raised.value.outcome_unknown


@pytest.mark.anyio
async def test_directory_budget_covers_catalog_and_auth_config_reads(monkeypatch) -> None:
    from a13n_harness.providers.connector import directory as discovery

    monkeypatch.setattr(discovery, "DISCOVERY_MAX_TOOLS", 2)
    responses = iter(
        [
            httpx2.Response(200, json={"items": [{}], "total_items": 1}),
            httpx2.Response(200, json={"items": [{}, {}], "total_items": 2}),
        ]
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: next(responses))) as http:
        client = ConnectorHttpClient(http, _AllowEndpoint(), response_max_bytes=65536)
        budget = discovery.DirectoryBudget()
        await discovery.directory_items(
            client,
            endpoint="https://backend.composio.dev",
            api_key="secret",
            path="/toolkits",
            budget=budget,
        )
        with pytest.raises(ConnectorProviderError, match="directory_too_large"):
            await discovery.directory_items(
                client,
                endpoint="https://backend.composio.dev",
                api_key="secret",
                path="/auth_configs",
                budget=budget,
            )


@pytest.mark.anyio
async def test_malformed_completion_response_retains_unknown_outcome() -> None:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json={}))) as http:
        with pytest.raises(ConnectorProviderError) as raised:
            await _composio(http).complete_setup(
                session_uri="session", context=_context(callback=True), expected_external_ref="account-1"
            )
        assert raised.value.outcome_unknown


@pytest.mark.parametrize(
    ("response", "code", "unknown"),
    [
        pytest.param(httpx2.Response(200, json={}), "invalid_provider_response", True, id="missing-fields"),
        pytest.param(httpx2.Response(503), "provider_unavailable", True, id="unavailable"),
        pytest.param(
            httpx2.Response(200, json={"id": "another-account"}),
            "connection_substitution",
            False,
            id="substitution",
        ),
    ],
)
async def test_completion_followup_read_preserves_effect_evidence(response, code, unknown):
    calls = []

    def respond(request):
        calls.append(request.method)
        if request.method == "POST":
            return httpx2.Response(200, json={"connected_account_id": "account-1", "toolkit_slug": "github"})
        return response

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        with pytest.raises(ConnectorProviderError) as raised:
            await _composio(http).complete_setup(
                session_uri="session", context=_context(callback=True), expected_external_ref="account-1"
            )
    assert calls == ["POST", "GET"]
    assert raised.value.code == code
    assert raised.value.outcome_unknown is unknown


async def test_composio_details_are_bounded_parallel_and_return_name_order():
    import anyio

    active = 0
    peak = 0
    names = [f"GITHUB_TOOL_{i}" for i in range(64)]

    async def respond(request):
        nonlocal active, peak
        path = request.url.path
        if path.endswith("/toolkits/github"):
            return httpx2.Response(
                200,
                json={
                    "slug": "github",
                    "name": "GitHub",
                    "meta": {"version": "20260903_01"},
                    "auth_config_details": [
                        {"mode": "OAUTH2", "fields": {"connected_account_initiation": {"required": [], "optional": []}}}
                    ],
                },
            )
        if path.endswith("/tools"):
            return httpx2.Response(200, json={"items": [{"slug": name} for name in names]})
        key = path.rsplit("/", 1)[1]
        assert request.url.params["version"] == "20260903_01"
        active += 1
        peak = max(peak, active)
        try:
            await anyio.sleep(0.02)
            return httpx2.Response(
                200,
                json={
                    "slug": key,
                    "toolkit": {"slug": "github"},
                    "version": "20260903_01",
                    "input_parameters": {"type": "object"},
                },
            )
        finally:
            active -= 1

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        page = await _composio(http).tool_catalog("github").discover_tools(cursor=None)
    assert 2 <= peak <= 32
    assert [item.key for item in page.items] == sorted(names)


async def test_composio_directory_definitions_avoid_redundant_detail_requests():
    detail_requests = []
    schema = {"type": "object", "$defs": {"Id": {"type": "integer"}}, "properties": {"id": {"$ref": "#/$defs/Id"}}}

    def definition(key):
        return {
            "slug": key,
            "toolkit": {"slug": "github"},
            "version": "20260903_01",
            "input_parameters": {"type": "object"},
            "output_parameters": schema,
        }

    def respond(request):
        path = request.url.path
        if path.endswith("/toolkits/github"):
            return httpx2.Response(
                200,
                json={
                    "slug": "github",
                    "name": "GitHub",
                    "meta": {"version": "20260903_01"},
                    "auth_config_details": [
                        {"mode": "OAUTH2", "fields": {"connected_account_initiation": {"required": [], "optional": []}}}
                    ],
                },
            )
        if path.endswith("/tools"):
            assert request.url.params["toolkit_versions[github]"] == "20260903_01"
            if request.url.params.get("cursor") == "next":
                return httpx2.Response(200, json={"items": [definition("GITHUB_THIRD")]})
            return httpx2.Response(
                200,
                json={"items": [definition("GITHUB_FIRST"), {"slug": "GITHUB_SECOND"}], "next_cursor": "next"},
            )
        assert path.endswith("/tools/GITHUB_SECOND")
        assert request.url.params["version"] == "20260903_01"
        detail_requests.append(path)
        return httpx2.Response(200, json=definition("GITHUB_SECOND"))

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        catalog = _composio(http).tool_catalog("github")
        first = await catalog.discover_tools(cursor=None)
        second = await catalog.discover_tools(cursor=first.next_cursor)
        tools = first.items + second.items
        version = first.provider_version
        assert second.provider_version == version and second.next_cursor is None
    assert [tool.key for tool in tools] == ["GITHUB_FIRST", "GITHUB_SECOND", "GITHUB_THIRD"]
    assert version == "20260903_01"
    assert all(tool.output_schema == schema for tool in tools)
    assert len(detail_requests) == 1


@pytest.mark.parametrize("changed", [{"toolkit": {"slug": "gmail"}}, {"version": "20260903_02"}])
async def test_composio_complete_directory_definition_rejects_identity_changes(changed):
    def respond(request):
        if request.url.path.endswith("/toolkits/github"):
            return httpx2.Response(
                200,
                json={
                    "slug": "github",
                    "name": "GitHub",
                    "meta": {"version": "20260903_01"},
                    "auth_config_details": [
                        {"mode": "OAUTH2", "fields": {"connected_account_initiation": {"required": [], "optional": []}}}
                    ],
                },
            )
        assert request.url.path.endswith("/tools"), "Invalid complete definitions must not fall back to detail requests"
        return httpx2.Response(
            200,
            json={
                "items": [
                    {
                        "slug": "GITHUB_FIRST",
                        "toolkit": {"slug": "github"},
                        "version": "20260903_01",
                        "input_parameters": {"type": "object"},
                        "output_parameters": None,
                        **changed,
                    }
                ]
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        with pytest.raises(ConnectorProviderError, match="incompatible_tool_version"):
            await _composio(http).tool_catalog("github").discover_tools(cursor=None)


async def test_connector_http_wall_deadline_preserves_unknown_write():
    import anyio

    class Trickle(httpx2.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(1000):
                await anyio.sleep(0.005)
                yield b" "

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, stream=Trickle()))
    ) as client:
        http = ConnectorHttpClient(client, _AllowEndpoint(), response_max_bytes=1024, timeout_seconds=0.03)
        with pytest.raises(ConnectorProviderError) as failure:
            await http.request(
                "POST", endpoint="https://provider.example", path="/effect", api_key="secret", write=True
            )
        assert failure.value.outcome_unknown and failure.value.retryable


@pytest.mark.anyio
async def test_application_pages_forward_search_and_do_not_load_the_directory():
    requests = []

    def respond(request):
        requests.append(request)
        assert request.url.path == "/api/v3.1/toolkits"
        assert request.url.params["sort_by"] == "alphabetically"
        assert request.url.params["search"] == "code hosting"
        assert request.url.params["limit"] == "1"
        second = request.url.params.get("cursor") == "next"
        return httpx2.Response(
            200,
            json={
                "items": [
                    {
                        "slug": "gitlab" if second else "github",
                        "name": "Code",
                        "meta": {},
                        "credentials": "do not expose",
                    }
                ],
                "next_cursor": None if second else "next",
                "total_items": 2077,
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        provider = _composio(http)
        first = await provider.discover_connectors(query="code hosting", cursor=None, limit=1)
        assert len(requests) == 1
        assert first.items[0].key == "github" and first.next_cursor == "next"
        assert "setup_schema" not in first.items[0].model_dump()
        assert "do not expose" not in repr(first)
        second = await provider.discover_connectors(query="code hosting", cursor=first.next_cursor, limit=1)
        assert second.items[0].key == "gitlab" and second.next_cursor is None
        assert len(requests) == 2


@pytest.mark.anyio
@pytest.mark.parametrize(
    "body",
    [
        {"items": [], "next_cursor": "next"},
        {"items": [{"slug": "github", "name": "GitHub", "meta": {}}], "next_cursor": "current"},
        {"items": [{}, {}]},
    ],
)
async def test_application_pages_reject_invalid_continuations(body):
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=body))) as http:
        with pytest.raises(ConnectorProviderError):
            await _composio(http).discover_connectors(query=None, cursor="current", limit=1)


@pytest.mark.anyio
async def test_selected_application_only_reads_its_auth_configs():
    paths = []

    def respond(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/toolkits/github"):
            return httpx2.Response(200, json={"slug": "github", "name": "GitHub", "meta": {"version": "20260903_01"}})
        assert request.url.path == "/api/v3.1/auth_configs"
        assert request.url.params["toolkit_slug"] == "github"
        return httpx2.Response(200, json={"items": []})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        app = await _composio(http).discover_connector("github")
        assert app.key == "github" and app.setup_schema is not None
        assert paths == ["/api/v3.1/toolkits/github", "/api/v3.1/auth_configs"]

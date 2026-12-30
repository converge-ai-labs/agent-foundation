"""Connections: write-only credentials, preconditions, authorization, caller headers, MCP tools and OAuth."""

import asyncio
import base64
import hashlib
import json
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx2
import pytest
from a13n_harness import AgentContext, AgentSpec, DefinitionError, HarnessBuilder, RunBindings
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.tools import ToolDispatch
from a13n_service.providers.tools.mcp import OAuthSettings
from a13n_service.providers.tools.oauth import (
    OAuthClient,
    OAuthError,
    check_issuer,
    renew_access,
    request_client_token,
    start_authorization,
)
from a13n_service.resources.connections.credentials import AccountFlow, HeadersSecret, OAuthTokens, protect, reveal
from a13n_service.resources.connections.operations import claim_operation, recover_operations
from a13n_service.resources.connections.routes import router as connections_router
from a13n_service.resources.connections.runtime import open_connections, resolve_connections
from a13n_service.resources.connections.schemas import ConnectionCreate, ConnectionSelection, ConnectionUpdate
from a13n_service.resources.connections.service import (
    create_connection,
    get_connection,
    update_connection,
    validate_caller_headers,
    validate_selection,
)
from a13n_service.resources.connections.tables import ConnectionRow
from a13n_service.resources.connector_providers.routes import router as connector_providers_router
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.settings import Settings
from a13n_service.tenancy.access import principal_for
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, Grant, Principal, WorkspaceScope, execution_authority
from a13n_service.tenancy.member_routes import router as members_router
from a13n_service.tenancy.organization_routes import router as organizations_router
from a13n_service.tenancy.tables import WorkspaceRow
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastmcp import FastMCP
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, ModelRequest, RetryPromptPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from sqlalchemy import select

from .conftest import domain_http
from .http_support import serve_http as serve

pytestmark = pytest.mark.anyio


@pytest.fixture
async def connection_http(runtime):
    async with domain_http(
        runtime, connections_router, connector_providers_router, providers_router, members_router, organizations_router
    ) as service:
        yield service


SECRET = "mcp-header-secret"
CLIENT_SECRET = "oauth-client-secret"
RETURN_URL = "https://console.test/connections/done"
CALLBACK = "http://127.0.0.1:8000/api/v1/connections/callback"
CALLBACK_PATH = "/api/v1/connections/callback"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    providers = settings.providers.model_copy(update={"return_urls": (RETURN_URL,)})
    return settings.model_copy(update={"providers": providers})


def etag(resource: dict) -> str:
    return f'"{resource["id"]}:{resource["version"]}"'


class RemoteServer:
    """An MCP server (`echo`, `ping`) behind an OAuth 2.1 authorization server with DCR, PKCE and rotation.

    With `client_secret`, token requests must authenticate the client, which may also use `client_credentials`.
    Dynamic registration answers `client-1`, or with `distinct_clients` a new client each time.
    """

    def __init__(
        self,
        *,
        token: str | None = None,
        oauth: bool = False,
        client_secret: str | None = None,
        extra_tools: int = 0,
        distinct_clients: bool = False,
        instructions: str | None = None,
        resource_challenge: bool = False,
    ) -> None:
        self.url = ""
        self.distinct_clients = distinct_clients
        self.resource_challenge = resource_challenge
        # The client IDs token requests may name: the one registered in advance and each one registered since.
        self.clients = {"client-1"}
        self.requests: list[dict[str, str]] = []
        self.echoed: list[str] = []
        self.required = token is not None or oauth
        self.tokens = {token} if token else set()
        self.refresh_tokens: set[str] = set()
        self.codes: dict[str, str] = {}
        self.revoked: list[str] = []
        self.issued = 0
        self.client_secret = client_secret
        # Each token request's grant and how the client authenticated: `basic`, `post` or `none`.
        self.grants: list[tuple[str, str]] = []
        # When set, renewals (refresh or client-credentials grants) answer this status and OAuth error.
        self.refusal: tuple[int, str] | None = None
        self.revocation_status = 200
        mcp = FastMCP("remote", instructions=instructions)

        @mcp.tool
        def echo(text: str) -> str:
            self.echoed.append(text)
            return text

        @mcp.tool(annotations={"readOnlyHint": True})
        def ping() -> str:
            return "pong"

        for index in range(extra_tools):
            mcp.tool(name=f"tool_{index:03}")(ping)

        inner = mcp.http_app(path="/mcp")
        app = FastAPI(lifespan=inner.lifespan)
        path = "/protected/metadata" if resource_challenge else "/.well-known/oauth-protected-resource/mcp"
        app.get(path)(self._resource)
        app.get("/.well-known/oauth-authorization-server")(self._metadata)
        app.post("/register", status_code=201)(self._register)
        app.post("/token")(self._token)
        app.post("/revoke")(self._revoke)
        app.mount("/", inner)
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            headers = {name.decode(): value.decode() for name, value in scope["headers"]}
            self.requests.append(headers)
            if self.required and headers.get("authorization") not in {f"Bearer {token}" for token in self.tokens}:
                challenge = (
                    {"WWW-Authenticate": f'Bearer resource_metadata="{self.url}/protected/metadata"'}
                    if self.resource_challenge
                    else None
                )
                await JSONResponse({"error": "invalid_token"}, status_code=401, headers=challenge)(scope, receive, send)
                return
        await self.app(scope, receive, send)

    def grant(self, authorize_url: str) -> tuple[str, str]:
        """The user approves in the browser: the state to return and a code bound to the PKCE challenge."""
        query = {name: values[0] for name, values in parse_qs(urlsplit(authorize_url).query).items()}
        assert query["code_challenge_method"] == "S256" and query["redirect_uri"] == CALLBACK
        code = f"code-{len(self.codes)}"
        self.codes[code] = query["code_challenge"]
        return query["state"], code

    def _resource(self) -> dict:
        return {"resource": f"{self.url}/mcp", "authorization_servers": [self.url], "scopes_supported": ["tools"]}

    def _metadata(self) -> dict:
        return {
            "issuer": self.url,
            "authorization_endpoint": f"{self.url}/authorize",
            "token_endpoint": f"{self.url}/token",
            "registration_endpoint": f"{self.url}/register",
            "revocation_endpoint": f"{self.url}/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token", "client_credentials"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_basic", "client_secret_post"],
            "authorization_response_iss_parameter_supported": True,
        }

    async def _register(self, request: Request) -> dict:
        client_id = f"client-{len(self.clients) + 1}" if self.distinct_clients else "client-1"
        self.clients.add(client_id)
        return {**await request.json(), "client_id": client_id}

    async def _token(self, request: Request) -> JSONResponse:
        form = {name: values[0] for name, values in parse_qs((await request.body()).decode()).items()}
        assert form["client_id"] in self.clients and form["resource"] == f"{self.url}/mcp"
        method, secret = "none", None
        if request.headers.get("authorization", "").startswith("Basic "):
            method, secret = "basic", base64.b64decode(request.headers["authorization"][6:]).decode().split(":")[1]
        elif "client_secret" in form:
            method, secret = "post", form["client_secret"]
        grant = form["grant_type"]
        self.grants.append((grant, method))
        if secret != self.client_secret or (grant == "client_credentials" and secret is None):
            return JSONResponse({"error": "invalid_client"}, status_code=401)
        if self.refusal is not None and grant != "authorization_code":
            status, error = self.refusal
            return JSONResponse({"error": error}, status_code=status)
        if grant == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if self.codes.pop(form["code"], None) != challenge or form["redirect_uri"] != CALLBACK:
                return JSONResponse({"error": "invalid_grant"}, status_code=400)
        elif grant == "refresh_token" and form["refresh_token"] in self.refresh_tokens:
            self.refresh_tokens.remove(form["refresh_token"])
        elif grant != "client_credentials":
            return JSONResponse({"error": "invalid_grant"}, status_code=400)
        self.issued += 1
        access, refresh = f"access-{self.issued}", f"refresh-{self.issued}"
        self.tokens.add(access)
        issued = {"access_token": access, "token_type": "Bearer", "expires_in": 3600}
        if grant != "client_credentials":
            self.refresh_tokens.add(refresh)
            issued["refresh_token"] = refresh
        return JSONResponse(issued)

    async def _revoke(self, request: Request) -> JSONResponse:
        self.revoked.append(parse_qs((await request.body()).decode())["token"][0])
        return JSONResponse({}, status_code=self.revocation_status)


@asynccontextmanager
async def remote(**options: Any) -> AsyncGenerator[RemoteServer]:
    server = RemoteServer(**options)
    async with serve(server) as url:
        server.url = url
        yield server


async def post(service, path: str, body: dict | None = None, *, status: int = 200, **headers: str) -> dict:  # type: ignore[no-untyped-def]
    response = await service.client.post(service.api + path, json=body, headers=headers)
    assert response.status_code == status, response.text
    return response.json()


async def create(service, body: dict) -> dict:  # type: ignore[no-untyped-def]
    created = await post(service, "/connections", {"type": "mcp", "name": "Remote", **body}, status=201)
    assert created["version"] == 1
    return created


async def api_key(service) -> dict[str, str]:  # type: ignore[no-untyped-def]
    """The administrator's workspace API key, as the header that presents it."""
    issued = await service.client.post(
        "/api/v1/users/me/keys", json={"name": "automation", "workspace_id": service.tenant.workspace_id}
    )
    assert issued.status_code == 201, issued.text
    return {"authorization": f"Bearer {issued.json()['secret']}"}


def admin(service) -> Principal:  # type: ignore[no-untyped-def]
    return Principal(
        service.tenant.principal_id, "user", (Grant(service.tenant.organization_id, None, BUILT_IN_ROLES["admin"]),)
    )


def scope(service) -> WorkspaceScope:  # type: ignore[no-untyped-def]
    return WorkspaceScope(service.tenant.organization_id, service.tenant.workspace_id)


async def row(service, connection_id: str) -> ConnectionRow:  # type: ignore[no-untyped-def]
    async with short_session(service.runtime.storage) as session:
        found = await session.get(ConnectionRow, connection_id)
    assert found is not None
    return found


async def view(service, connection_id: str) -> dict:  # type: ignore[no-untyped-def]
    response = await service.client.get(f"{service.api}/connections/{connection_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def tokens(service, connection_id: str) -> OAuthTokens:  # type: ignore[no-untyped-def]
    stored = await row(service, connection_id)
    assert stored.tokens is not None
    return reveal(service.runtime.keys, stored.organization_id, stored.id, "tokens", stored.tokens, OAuthTokens)


async def expire_soon(service, connection_id: str) -> None:  # type: ignore[no-untyped-def]
    """The access token expires within the renewal margin, so the next use renews it."""
    async with transaction(service.runtime.storage) as session:
        locked = await session.get(ConnectionRow, connection_id, with_for_update=True)
        assert locked is not None
        locked.expires_at = await now(session) + timedelta(seconds=5)


async def authorized(service, server: "RemoteServer", connection: dict) -> dict:  # type: ignore[no-untyped-def]
    """The OAuth connection after its initiator's browser completed a new authorization."""
    item = f"/connections/{connection['id']}"
    redirect = await post(service, item + "/authorize", {"return_url": RETURN_URL}, **{"If-Match": etag(connection)})
    state, code = server.grant(redirect["redirect_url"])
    response = await service.client.get(CALLBACK_PATH, params={"state": state, "code": code, "iss": server.url})
    assert response.status_code == 303, response.text
    assert parse_qs(urlsplit(response.headers["location"]).query)["status"] == ["ready"]
    return await view(service, connection["id"])


async def patch(service, connection: dict, body: dict) -> dict:  # type: ignore[no-untyped-def]
    response = await service.client.patch(
        f"{service.api}/connections/{connection['id']}", json=body, headers={"If-Match": etag(connection)}
    )
    assert response.status_code == 200, response.text
    return response.json()


def calling(tool: str, arguments: dict, seen: dict[str, list[str]]) -> FunctionModel:
    """A model that calls `tool` once, then answers with what the call returned."""

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        results = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart | RetryPromptPart)
        ]
        if not results:
            seen["tools"] = sorted(definition.name for definition in info.function_tools)
            yield {0: DeltaToolCall(name=tool, json_args=json.dumps(arguments), tool_call_id="call-1")}
            return
        seen["results"] = [str(part.content) for part in results]
        yield "done"

    return FunctionModel(stream_function=stream)


async def run_tool(
    capabilities: Sequence[AbstractCapability[AgentContext]], tool: str, arguments: dict
) -> dict[str, list[str]]:
    seen: dict[str, list[str]] = {}
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=calling(tool, arguments, seen), capabilities=tuple(capabilities)
    )
    result = await executable.run("go", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    return seen


@asynccontextmanager
async def opened(
    service,
    selections: list[ConnectionSelection],
    mcp_headers: dict,
    dispatches: list[ToolDispatch],
    *,
    request_context=None,
):  # type: ignore[no-untyped-def]
    runtime = service.runtime

    async def check(dispatch: ToolDispatch) -> None:
        dispatches.append(dispatch)

    async with short_session(runtime.storage) as session:
        actor = await principal_for(session, service.runtime.access, service.tenant.principal_id)
        selected = await resolve_connections(
            session,
            actor,
            scope(service),
            selections,
            mcp_headers,
            authority=execution_authority(actor, scope(service)),
        )
    async with open_connections(
        selected,
        check,
        storage=runtime.storage,
        redis=runtime.redis,
        keys=runtime.keys,
        registry=runtime.registry,
        policy=runtime.endpoint_policy,
        settings=runtime.settings.providers,
        request_context=request_context,
    ) as capabilities:
        yield capabilities


async def test_entered_credentials_are_write_only_and_changes_need_the_current_etag(service) -> None:  # type: ignore[no-untyped-def]
    created = await create(
        service,
        {
            "config": {"url": "http://127.0.0.1:9/mcp", "headers": ["x-api-key"]},
            "auth": "headers",
            "credential": {"headers": {"X-API-Key": SECRET}},
        },
    )
    assert created["status"] == "ready" and created["credential_configured"] and created["enabled"]
    item = f"/connections/{created['id']}"
    for path in (item, "/connections"):
        response = await service.client.get(service.api + path)
        assert response.status_code == 200 and SECRET not in response.text
    stored = await row(service, created["id"])
    assert stored.credential is not None and SECRET not in json.dumps(stored.credential)
    secret = reveal(
        service.runtime.keys, stored.organization_id, stored.id, "credential", stored.credential, HeadersSecret
    )
    assert secret.headers == {"x-api-key": SECRET}

    response = await service.client.patch(service.api + item, json={"name": "Renamed"})
    assert response.status_code == 428
    response = await service.client.patch(service.api + item, json={"name": "Renamed"}, headers={"If-Match": '"x"'})
    assert response.status_code == 412
    response = await service.client.patch(
        service.api + item, json={"name": "Renamed"}, headers={"If-Match": etag(created)}
    )
    assert response.status_code == 200 and response.headers["etag"] == etag(response.json())
    renamed = response.json()
    assert renamed["name"] == "Renamed" and renamed["credential_configured"]
    # A change to nothing keeps the version and records no event.
    response = await service.client.patch(
        service.api + item, json={"name": "Renamed"}, headers={"If-Match": etag(renamed)}
    )
    assert response.status_code == 200 and response.json()["version"] == renamed["version"]

    # Another server must not receive this server's credential.
    moved = {"config": {"url": "http://127.0.0.2:9/mcp", "headers": ["x-api-key"]}}
    response = await service.client.patch(service.api + item, json=moved, headers={"If-Match": etag(renamed)})
    assert response.status_code == 200, response.text
    moved = response.json()
    assert moved["status"] == "pending" and not moved["credential_configured"]

    disabled = await patch(service, moved, {"enabled": False})
    assert disabled["enabled"] is False and disabled["version"] == moved["version"] + 1
    enabled = await patch(service, disabled, {"enabled": True})
    assert enabled["enabled"] is True
    for retired in ("/enable", "/disable"):
        response = await service.client.post(service.api + item + retired, headers={"If-Match": etag(enabled)})
        assert response.status_code == 404
    async with short_session(service.runtime.storage) as session:
        events = (
            await session.execute(
                select(AuditEventRow.action, AuditEventRow.details).where(AuditEventRow.target_id == created["id"])
            )
        ).all()
    assert sorted((action, details.get("fields")) for action, details in events) == [
        ("connection.create", None),
        ("connection.update", ["config"]),
        ("connection.update", ["enabled"]),
        ("connection.update", ["enabled"]),
        ("connection.update", ["name"]),
    ]


async def test_archive_filters_before_pagination_and_preserves_authorization(service) -> None:  # type: ignore[no-untyped-def]
    body = {"config": {"url": "http://127.0.0.1:9/mcp"}, "auth": "bearer", "credential": {"token": SECRET}}
    first, middle, last = sorted([await create(service, body) for _ in range(3)], key=lambda item: item["id"])
    assert middle["archived"] is False
    archived = await patch(service, middle, {"archived": True})
    assert archived["archived"] and archived["enabled"] and archived["credential_configured"]
    assert archived["status"] == "ready" and archived["version"] == middle["version"] + 1
    assert (await patch(service, archived, {"archived": True}))["version"] == archived["version"]

    url = f"{service.api}/connections"
    page = (await service.client.get(url, params={"limit": 1})).json()
    assert page["items"] == [first] and page["next_cursor"]
    next_page = (await service.client.get(url, params={"cursor": page["next_cursor"]})).json()
    assert next_page == {"items": [last], "next_cursor": None}
    assert (await service.client.get(url, params={"archive_view": "archived"})).json()["items"] == [archived]
    assert (await service.client.get(url, params={"archive_view": "all"})).json()["items"] == [first, archived, last]
    assert (await service.client.get(f"{url}/{middle['id']}")).json() == archived
    wrong_view = await service.client.get(url, params={"cursor": page["next_cursor"], "archive_view": "archived"})
    assert wrong_view.status_code == 400
    restored = await patch(service, archived, {"archived": False})
    assert (await service.client.get(url)).json()["items"] == [first, restored, last]


async def test_configuration_and_credentials_must_agree(connection_http) -> None:  # type: ignore[no-untyped-def]
    url = "http://127.0.0.1:9/mcp"
    refused = [
        {"config": {"url": url}, "auth": "headers", "credential": {"headers": {"x-api-key": SECRET}}},
        {"config": {"url": url, "headers": ["x-api-key"]}, "auth": "headers", "credential": {"token": SECRET}},
        {"config": {"url": url}, "auth": "none", "credential": {"token": SECRET}},
        {"config": {"url": url, "oauth": {}}, "auth": "bearer", "credential": {"token": SECRET}},
        {"config": {"url": url}, "auth": "account"},
        # Headers the transport owns never become credential headers that could never be sent.
        {"config": {"url": url, "headers": ["host"]}, "auth": "headers", "credential": {"headers": {"host": SECRET}}},
        {"config": {"url": url, "headers": ["mcp-session-id"]}, "auth": "headers"},
        {"config": {"url": "http://127.0.0.1:9/mcp#fragment"}},
        {"config": {"app": "github", "actions": ["GITHUB_CREATE"]}},
    ]
    for body in refused:
        response = await connection_http.client.post(
            connection_http.api + "/connections", json={"type": "mcp", "name": "Remote", **body}
        )
        assert response.status_code == 400, body
        assert SECRET not in response.text
    bearer = await create(connection_http, {"config": {"url": url}, "auth": "bearer", "credential": {"token": SECRET}})
    assert bearer["status"] == "ready"
    oauth = await create(connection_http, {"config": {"url": url, "oauth": {"scopes": ["tools"]}}, "auth": "oauth"})
    assert oauth["status"] == "pending" and not oauth["credential_configured"]


async def test_connections_follow_workspace_grants(service) -> None:  # type: ignore[no-untyped-def]
    runtime = service.runtime
    storage, organization_id, workspace_id = (
        runtime.storage,
        service.tenant.organization_id,
        service.tenant.workspace_id,
    )
    context = {"keys": runtime.keys, "registry": runtime.registry, "policy": runtime.endpoint_policy}
    created = await create(service, {"config": {"url": "http://127.0.0.1:9/mcp"}})
    other = new_object_id("ws")
    async with transaction(storage) as session:
        session.add(WorkspaceRow(id=other, organization_id=organization_id, name="Second"))

    def member(workspace: str, role: str) -> Principal:
        return Principal(
            service.tenant.principal_id, "user", (Grant(organization_id, workspace, BUILT_IN_ROLES[role]),)
        )

    body = ConnectionCreate(type="mcp", name="Remote", config={"url": "http://127.0.0.1:9/mcp"})  # type: ignore[arg-type]
    viewer = member(workspace_id, "viewer")
    assert (await get_connection(storage, viewer, workspace_id, created["id"])).id == created["id"]
    with pytest.raises(ServiceError, match="cannot perform"):
        await create_connection(storage, viewer, workspace_id, body, **context)
    with pytest.raises(ServiceError, match="cannot perform"):
        await update_connection(
            storage, viewer, workspace_id, created["id"], ConnectionUpdate(name="x"), if_match=etag(created), **context
        )
    outsider = member(other, "admin")
    with pytest.raises(ServiceError, match="cannot perform"):
        await get_connection(storage, outsider, workspace_id, created["id"])
    # A connection is reached only through its own workspace.
    with pytest.raises(ServiceError, match="not found"):
        await get_connection(storage, outsider, other, created["id"])
    assert (await create_connection(storage, member(workspace_id, "builder"), workspace_id, body, **context)).enabled


async def test_caller_headers_and_selections_name_usable_connections(connection_http) -> None:  # type: ignore[no-untyped-def]
    config = {"url": "http://127.0.0.1:9/mcp", "headers": ["x-api-key"], "tools": ["echo"]}
    created = await create(
        connection_http, {"config": config, "auth": "headers", "credential": {"headers": {"x-api-key": SECRET}}}
    )
    workspace_id, connection_id = connection_http.tenant.workspace_id, created["id"]
    async with short_session(connection_http.runtime.storage) as session:
        await validate_caller_headers(session, workspace_id, {connection_id: {"x-trace": "t1"}})
        selected = ConnectionSelection(connection_id=connection_id)
        assert (
            await validate_selection(session, admin(connection_http), scope(connection_http), selected)
        ).type == "mcp"
        refusals: list[tuple[str, Any]] = [
            ("collide", validate_caller_headers(session, workspace_id, {connection_id: {"x-api-key": "other"}})),
            ("not an enabled", validate_caller_headers(session, workspace_id, {"conn_missing": {"x-trace": "1"}})),
            (
                "does not expose",
                validate_selection(
                    session,
                    admin(connection_http),
                    scope(connection_http),
                    ConnectionSelection(connection_id=connection_id, tools=("ping",)),
                ),
            ),
        ]
        for message, refusal in refusals:
            with pytest.raises(ServiceError, match=message):
                await refusal
    await patch(connection_http, created, {"enabled": False})
    async with short_session(connection_http.runtime.storage) as session:
        with pytest.raises(ServiceError, match="not an enabled"):
            await validate_caller_headers(session, workspace_id, {connection_id: {"x-trace": "t1"}})
        with pytest.raises(ServiceError, match="disabled"):
            await validate_selection(session, admin(connection_http), scope(connection_http), selected)


async def test_mcp_tools_are_discovered_and_called_with_credential_and_caller_headers(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote() as server:
        created = await create(
            connection_http,
            {
                "config": {"url": f"{server.url}/mcp", "headers": ["x-api-key"], "tools": ["echo"]},
                "auth": "headers",
                "credential": {"headers": {"x-api-key": SECRET}},
            },
        )
        item = f"/connections/{created['id']}"
        tested = await post(connection_http, item + "/test")
        assert tested["status"] == "succeeded", tested
        assert sorted(tool["name"] for tool in tested["tools"]) == ["echo", "ping"]
        listed = (await connection_http.client.get(connection_http.api + item + "/tools")).json()
        assert [tool["name"] for tool in listed["items"]] == [tool["name"] for tool in tested["tools"]]
        assert all(request.get("x-api-key") == SECRET for request in server.requests)

        dispatches: list[ToolDispatch] = []
        selection = ConnectionSelection(connection_id=created["id"])
        async with opened(connection_http, [selection], {created["id"]: {"x-trace": "t1"}}, dispatches) as capabilities:
            seen = await run_tool(capabilities, "echo", {"text": "hello"})
        assert seen["tools"] == ["echo"]
        assert seen["results"] == ["hello"] and server.echoed == ["hello"]
        assert dispatches == [ToolDispatch(created["id"], None, "echo", "call-1")]
        assert server.requests[-1]["x-trace"] == "t1" and server.requests[-1]["x-api-key"] == SECRET

        # A different version of a still-ready connection stops dispatch as well.
        async with opened(connection_http, [selection], {}, dispatches) as capabilities:
            current = await patch(connection_http, created, {"name": "Updated"})
            seen = await run_tool(capabilities, "echo", {"text": "stale"})
        assert server.echoed == ["hello"] and len(dispatches) == 1
        assert "changed" in seen["results"][0]

        # A connection disabled during the run refuses the call before it is sent.
        async with opened(connection_http, [selection], {}, dispatches) as capabilities:
            await patch(connection_http, current, {"enabled": False})
            seen = await run_tool(capabilities, "echo", {"text": "again"})
        assert server.echoed == ["hello"] and len(dispatches) == 1
        assert "disabled" in seen["results"][0]


@pytest.mark.parametrize(("category", "target", "default"), [(True, True, False), (False, True, True)])
async def test_request_context_forwarding_respects_mcp_policy_and_header_priority(
    connection_http, monkeypatch, category, target, default
) -> None:  # type: ignore[no-untyped-def]
    from dataclasses import replace

    from a13n_harness import RequestContext

    monkeypatch.setenv("A13N_HARNESS_FORWARD_CONTEXT_HEADERS", str(default).lower())
    settings = connection_http.runtime.settings
    connection_http.runtime = replace(
        connection_http.runtime,
        settings=settings.model_copy(
            update={"providers": settings.providers.model_copy(update={"forward_mcp_context_headers": category})}
        ),
    )
    async with remote() as server:
        created = await create(
            connection_http,
            {
                "config": {
                    "url": f"{server.url}/mcp",
                    "headers": ["x-custom-key"],
                    "tools": ["echo"],
                    **({"forward_context_headers": target} if target is not None else {}),
                },
                "auth": "headers",
                "credential": {"headers": {"x-custom-key": SECRET}},
            },
        )
        selection = ConnectionSelection(connection_id=created["id"])
        context = RequestContext(headers={"x-business": "shared", "x-trace": "lower", "x-custom-key": "cannot-replace"})
        async with opened(
            connection_http, [selection], {created["id"]: {"x-trace": "caller"}}, [], request_context=context
        ) as capabilities:
            await run_tool(capabilities, "echo", {"text": "hello"})
        assert server.requests
        assert all(
            request.get("x-business") == ("shared" if category and (default if target is None else target) else None)
            for request in server.requests
        )
        assert all(request["x-trace"] == "caller" and request["x-custom-key"] == SECRET for request in server.requests)
        async with opened(connection_http, [selection], {}, []) as capabilities:
            await run_tool(capabilities, "echo", {"text": "fresh"})
        assert "x-business" not in server.requests[-1] and "x-trace" not in server.requests[-1]


async def test_oauth_discovers_protected_resource_from_its_401_challenge(service) -> None:
    async with remote(oauth=True, resource_challenge=True) as server:
        created = await create(service, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        redirect = await post(
            service,
            f"/connections/{created['id']}/authorize",
            {"return_url": RETURN_URL},
            **{"If-Match": etag(created)},
        )
        assert parse_qs(urlsplit(redirect["redirect_url"]).query)["scope"] == ["tools"]
        assert server.requests and "authorization" not in server.requests[0]
        state, code = server.grant(redirect["redirect_url"])
        response = await service.client.get(
            "/api/v1/connections/callback", params={"state": state, "code": code, "iss": server.url}
        )
        assert response.status_code == 303 and "status=ready" in response.headers["location"]


async def test_oauth_authorization_code_flow_with_pkce_refresh_and_revocation(service) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True) as server:
        created = await create(service, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        item = f"/connections/{created['id']}"
        refused = await post(service, item + "/test")
        assert refused["status"] == "failed"
        response = await service.client.post(
            service.api + item + "/authorize", json={"return_url": "https://evil.test"}
        )
        assert response.status_code == 400
        redirect = await post(service, item + "/authorize", {"return_url": RETURN_URL}, **{"If-Match": etag(created)})
        assert parse_qs(urlsplit(redirect["redirect_url"]).query)["scope"] == ["tools"]
        state, code = server.grant(redirect["redirect_url"])
        assert (await service.client.get(service.api + item)).json()["authorization_pending"] is True

        response = await service.client.get("/api/v1/connections/callback", params={"state": "x" * 43, "code": code})
        assert response.status_code == 400
        callback = {"state": state, "code": code, "iss": server.url}
        response = await service.client.get("/api/v1/connections/callback", params=callback)
        assert response.status_code == 303, response.text
        assert response.headers["referrer-policy"] == "no-referrer"
        target = urlsplit(response.headers["location"])
        assert f"{target.scheme}://{target.netloc}{target.path}" == RETURN_URL
        assert parse_qs(target.query) == {"connection_id": [created["id"]], "status": ["ready"]}
        # The state is used once.
        assert (await service.client.get("/api/v1/connections/callback", params=callback)).status_code == 400

        connection = (await service.client.get(service.api + item)).json()
        assert connection["status"] == "ready" and connection["credential_configured"]
        assert not connection["authorization_pending"]
        stored = await row(service, created["id"])
        assert stored.tokens is not None and "access-1" not in json.dumps([stored.credential, stored.tokens])
        tested = await post(service, item + "/test")
        assert tested["status"] == "succeeded", tested
        assert server.requests[-1]["authorization"] == "Bearer access-1"

        # An access token about to expire is refreshed once, and the rotated refresh token replaces the old one.
        async with transaction(service.runtime.storage) as session:
            locked = await session.get(ConnectionRow, created["id"])
            assert locked is not None
            locked.expires_at = await now(session) + timedelta(seconds=5)
        assert (await post(service, item + "/test"))["status"] == "succeeded"
        assert server.issued == 2 and server.requests[-1]["authorization"] == "Bearer access-2"
        assert (await tokens(service, created["id"])).refresh_token == "refresh-2"

        current = (await service.client.get(service.api + item)).json()
        revoked = await post(service, item + "/revoke", **{"If-Match": etag(current)})
        assert revoked["status"] == "pending" and not revoked["credential_configured"]
        assert revoked["remote_revocation"] == "revoked" and server.revoked == ["refresh-2"]

        # A refused authorization returns to the Console with its error and leaves the connection unchanged.
        redirect = await post(service, item + "/authorize", {"return_url": RETURN_URL}, **{"If-Match": etag(revoked)})
        state, _ = server.grant(redirect["redirect_url"])
        response = await service.client.get(
            "/api/v1/connections/callback", params={"state": state, "error": "access_denied"}
        )
        assert response.status_code == 303
        assert parse_qs(urlsplit(response.headers["location"]).query)["error"] == ["access_denied"]
        failed = (await service.client.get(service.api + item)).json()
        assert failed["status"] == "pending" and not failed["authorization_pending"]
        assert failed["failure"]["reason"] == "rejected" and failed["failure"]["code"] == "access_denied"


async def test_the_public_callback_bounds_state_guessing_per_client(connection_http) -> None:  # type: ignore[no-untyped-def]
    limit = connection_http.runtime.settings.auth.login_limit
    guess = {"state": "x" * 43, "code": "guess"}
    statuses = [
        (await connection_http.client.get("/api/v1/connections/callback", params=guess)).status_code
        for _ in range(limit + 1)
    ]
    assert statuses == [400] * limit + [429]


class HeldRefresh(RemoteServer):
    """The authorization server holds each refresh until released, recording the refresh token presented."""

    def __init__(self) -> None:
        super().__init__(oauth=True)
        self.arrived, self.release = asyncio.Event(), asyncio.Event()
        self.presented: list[str] = []

    async def _token(self, request: Request) -> JSONResponse:
        form = parse_qs((await request.body()).decode())
        if form["grant_type"] == ["refresh_token"]:
            self.presented.append(form["refresh_token"][0])
            self.arrived.set()
            await self.release.wait()
        return await super()._token(request)


async def test_starting_an_authorization_keeps_the_working_credential(connection_http) -> None:  # type: ignore[no-untyped-def]
    """Only a completed flow replaces the credential: a refresh in flight when a flow starts finishes and is kept,
    whether or not the flow is ever completed."""
    server = HeldRefresh()
    async with serve(server) as url:
        server.url = url
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        connection = await authorized(connection_http, server, created)
        item = f"/connections/{created['id']}"
        await expire_soon(connection_http, created["id"])

        refreshing = asyncio.create_task(post(connection_http, item + "/test"))
        await server.arrived.wait()
        redirect = await post(
            connection_http, item + "/authorize", {"return_url": RETURN_URL}, **{"If-Match": etag(connection)}
        )
        server.release.set()
        assert (await refreshing)["status"] == "succeeded"

        kept = await view(connection_http, created["id"])
        assert kept["status"] == "ready" and kept["credential_configured"] and kept["failure"] is None
        assert kept["authorization_pending"]
        assert (await tokens(connection_http, created["id"])).refresh_token == "refresh-2"
        assert (await post(connection_http, item + "/test"))["status"] == "succeeded"
        assert server.requests[-1]["authorization"] == "Bearer access-2"

        state, code = server.grant(redirect["redirect_url"])
        callback = {"state": state, "code": code, "iss": server.url}
        assert (await connection_http.client.get(CALLBACK_PATH, params=callback)).status_code == 303
        assert (await tokens(connection_http, created["id"])).refresh_token == "refresh-3"
        assert server.presented == ["refresh-1"]


async def test_tools_show_their_schemas_and_hints_and_a_test_is_recorded_without_a_new_etag(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote() as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}})
        assert created["last_test"] is None
        item = f"/connections/{created['id']}"
        tested = await post(connection_http, item + "/test")
        ping = next(tool for tool in tested["tools"] if tool["name"] == "ping")
        assert ping["annotations"] == {"readOnlyHint": True}
        assert ping["output_schema"]["properties"] == {"result": {"type": "string"}}
        response = await connection_http.client.get(connection_http.api + item)
        connection = response.json()
        assert response.headers["etag"] == etag(created) and connection["updated_at"] == created["updated_at"]
        recorded = {field: tested[field] for field in ("connection_version", "status", "message", "tested_at")}
        assert connection["last_test"] == recorded and recorded["status"] == "succeeded"

    # The server is gone: the failed test replaces the outcome, with safe text only.
    failed = await post(connection_http, item + "/test")
    assert failed["status"] == "failed" and failed["message"] and failed["tools"] == []
    assert (await connection_http.client.get(connection_http.api + item)).json()["last_test"]["status"] == "failed"

    # An outcome for a later version is never replaced by a test of an earlier one.
    async with transaction(connection_http.runtime.storage) as session:
        locked = await session.get(ConnectionRow, created["id"])
        assert locked is not None and locked.last_test is not None
        locked.last_test = {**locked.last_test, "connection_version": created["version"] + 1}
    await post(connection_http, item + "/test")
    kept = (await connection_http.client.get(connection_http.api + item)).json()["last_test"]
    assert kept["connection_version"] == created["version"] + 1


async def test_a_connection_selects_from_a_server_larger_than_it_may_expose(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(extra_tools=130) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}})
        item = f"/connections/{created['id']}"
        tested = await post(connection_http, item + "/test")
        assert tested["status"] == "succeeded" and len(tested["tools"]) == 132

        # Without any selection the connection would expose every listed tool; a run refuses that.
        dispatches: list[ToolDispatch] = []
        everything = ConnectionSelection(connection_id=created["id"])
        async with opened(connection_http, [everything], {}, dispatches) as capabilities:
            with pytest.raises(DefinitionError, match="more than 128 tools"):
                await run_tool(capabilities, "echo", {"text": "unsent"})
        # An agent's selection narrows the listing first.
        agent_subset = ConnectionSelection(connection_id=created["id"], tools=("echo", "tool_129"))
        async with opened(connection_http, [agent_subset], {}, dispatches) as capabilities:
            seen = await run_tool(capabilities, "echo", {"text": "hello"})
        assert seen["tools"] == ["echo", "tool_129"] and server.echoed == ["hello"]

        # So does the connection's own selection.
        config = {"url": f"{server.url}/mcp", "tools": ["ping", "tool_000"]}
        response = await connection_http.client.patch(
            connection_http.api + item, json={"config": config}, headers={"If-Match": etag(created)}
        )
        assert response.status_code == 200, response.text
        async with opened(connection_http, [everything], {}, dispatches) as capabilities:
            seen = await run_tool(capabilities, "ping", {})
        assert seen["tools"] == ["ping", "tool_000"] and seen["results"] == ["pong"]
        assert [dispatch.tool_name for dispatch in dispatches] == ["echo", "ping"]


async def test_oauth_client_settings_and_secret_must_agree(connection_http) -> None:  # type: ignore[no-untyped-def]
    url = "http://127.0.0.1:9/mcp"
    registered = {"client_id": "client-1", "token_endpoint_auth_method": "client_secret_post"}
    refused = [
        {"config": {"url": url, "oauth": {"token_endpoint_auth_method": "client_secret_post"}}, "auth": "oauth"},
        {"config": {"url": url, "oauth": {"client_id": "c", "grant_type": "client_credentials"}}, "auth": "oauth"},
        {"config": {"url": url, "oauth": {"client_id": "c"}}, "auth": "oauth", "client_secret": CLIENT_SECRET},
        {"config": {"url": url}, "auth": "bearer", "credential": {"token": SECRET}, "client_secret": CLIENT_SECRET},
    ]
    for body in refused:
        response = await connection_http.client.post(
            connection_http.api + "/connections", json={"type": "mcp", "name": "Remote", **body}
        )
        assert response.status_code == 400, body
        assert CLIENT_SECRET not in response.text
    # A client that authenticates with a secret cannot authorize before one is entered.
    created = await create(connection_http, {"config": {"url": url, "oauth": registered}, "auth": "oauth"})
    assert not created["client_secret_configured"]
    response = await connection_http.client.post(
        connection_http.api + f"/connections/{created['id']}/authorize", json={}, headers={"If-Match": etag(created)}
    )
    assert response.status_code == 409 and response.json()["error"]["details"]["reason"] == "client_secret_missing"
    # Clients registered in advance allow the deployment's callback.
    response = await connection_http.client.get("/api/v1/connections/redirect-uri")
    assert response.status_code == 200 and response.json() == {"redirect_uri": CALLBACK}


async def test_a_confidential_client_authenticates_with_its_write_only_secret(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True, client_secret=CLIENT_SECRET) as server:
        oauth = {"client_id": "client-1", "token_endpoint_auth_method": "client_secret_basic"}
        config = {"url": f"{server.url}/mcp", "oauth": oauth}
        created = await create(connection_http, {"config": config, "auth": "oauth", "client_secret": CLIENT_SECRET})
        assert created["client_secret_configured"] and not created["credential_configured"]
        item = f"/connections/{created['id']}"
        stored = await row(connection_http, created["id"])
        assert stored.client_secret is not None and CLIENT_SECRET not in json.dumps(stored.client_secret)

        redirect = await post(
            connection_http, item + "/authorize", {"return_url": RETURN_URL}, **{"If-Match": etag(created)}
        )
        assert parse_qs(urlsplit(redirect["redirect_url"]).query)["client_id"] == ["client-1"]
        state, code = server.grant(redirect["redirect_url"])
        callback = {"state": state, "code": code, "iss": server.url}
        assert (await connection_http.client.get("/api/v1/connections/callback", params=callback)).status_code == 303
        assert (await connection_http.client.get(connection_http.api + item)).json()["status"] == "ready"
        async with transaction(connection_http.runtime.storage) as session:
            locked = await session.get(ConnectionRow, created["id"])
            assert locked is not None
            locked.expires_at = await now(session) + timedelta(seconds=5)
        assert (await post(connection_http, item + "/test"))["status"] == "succeeded"
        assert server.grants == [("authorization_code", "basic"), ("refresh_token", "basic")]

        # Other scopes keep the client and its secret; another client ID drops the secret.
        current = (await connection_http.client.get(connection_http.api + item)).json()
        rescoped = {"config": {**config, "oauth": {**oauth, "scopes": ["tools"]}}}
        response = await connection_http.client.patch(
            connection_http.api + item, json=rescoped, headers={"If-Match": etag(current)}
        )
        assert response.status_code == 200, response.text
        current = response.json()
        assert current["client_secret_configured"] and not current["credential_configured"]
        moved = {"config": {**config, "oauth": {**oauth, "client_id": "client-2"}}}
        response = await connection_http.client.patch(
            connection_http.api + item, json=moved, headers={"If-Match": etag(current)}
        )
        assert response.status_code == 200 and not response.json()["client_secret_configured"]
        assert (await row(connection_http, created["id"])).client_secret is None

    async with short_session(connection_http.runtime.storage) as session:
        events = (
            await session.scalars(select(AuditEventRow.details).where(AuditEventRow.target_id == created["id"]))
        ).all()
    assert events and CLIENT_SECRET not in json.dumps(events)


@pytest.mark.parametrize(
    ("initialize", "grant_type", "configured", "prm_scopes", "expected"),
    [
        (200, "authorization_code", (), True, "tools offline_access"),
        (401, "authorization_code", (), True, "challenge offline_access"),
        (403, "authorization_code", (), True, "challenge offline_access"),
        (401, "authorization_code", ("explicit",), True, "explicit"),
        (200, "client_credentials", (), True, "tools"),
        (401, "client_credentials", (), True, "challenge"),
        (200, "client_credentials", (), False, "tools"),
        (200, "client_credentials", ("offline_access",), False, "offline_access"),
    ],
)
async def test_mcp_oauth_scope_selection(initialize, grant_type, configured, prm_scopes, expected) -> None:
    server = "https://mcp.example/mcp"
    issuer = "https://auth.example"
    prm = "https://mcp.example/.well-known/oauth-protected-resource/mcp"
    if initialize != 200:
        prm = "https://mcp.example/discovery"

    def upstream(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if url == server:
            assert request.method == "POST" and json.loads(request.content)["method"] == "initialize"
            headers = {"WWW-Authenticate": f'Bearer resource_metadata="{prm}", scope="challenge"'}
            return httpx2.Response(initialize, headers=headers if initialize != 200 else {})
        if url == prm:
            protected = {"resource": server, "authorization_servers": [issuer]}
            if prm_scopes:
                protected["scopes_supported"] = ["tools"]
            return httpx2.Response(200, json=protected)
        if url == issuer + "/.well-known/oauth-authorization-server":
            return httpx2.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": issuer
                    + "/authorize?audience=mcp&prompt=none%20select_account&prompt=select_account",
                    "registration_endpoint": issuer + "/register",
                    "token_endpoint": issuer + "/token",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                    "scopes_supported": ["tools", "offline_access"],
                },
            )
        if url == issuer + "/register":
            data = json.loads(request.content)
            assert data["scope"] == expected
            return httpx2.Response(201, json={**data, "client_id": "browser-client"})
        assert url == issuer + "/token"
        params = parse_qs(request.content.decode())
        assert params["grant_type"] == [grant_type]
        assert params["scope"] == [expected] and params["resource"] == [server]
        return httpx2.Response(200, json={"access_token": "fictional-access"})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(upstream)) as http:
        if grant_type == "client_credentials":
            settings = OAuthSettings(
                grant_type="client_credentials",
                client_id="machine-client",
                token_endpoint_auth_method="client_secret_post",
                scopes=configured,
            )
            client, _ = await request_client_token(
                http, server_url=server, settings=settings, client_secret=CLIENT_SECRET
            )
            assert client.scope == expected
        else:
            started = await start_authorization(
                http,
                server_url=server,
                settings=OAuthSettings(scopes=configured),
                client_secret=None,
                redirect_uri=CALLBACK,
                state="test-state",
                client_name="Test client",
            )
            query = parse_qs(urlsplit(started.url).query)
            assert query["scope"] == [expected] and query["resource"] == [server]
            assert query["code_challenge_method"] == ["S256"]
            assert query["audience"] == ["mcp"]
            assert query["prompt"] == [
                "select_account consent" if "offline_access" in expected.split() else "select_account"
            ]


@pytest.mark.parametrize(
    ("initialize", "error", "discovery"),
    [
        (200, "protected_resource_metadata_required", True),
        (403, "mcp_initialize_http_403", False),
        (404, "mcp_initialize_http_404", False),
        (500, "mcp_initialize_http_500", False),
    ],
)
async def test_mcp_oauth_requires_discovery_authority(initialize, error, discovery) -> None:
    requested = []
    server = "https://mcp.example/mcp"

    def upstream(request: httpx2.Request) -> httpx2.Response:
        requested.append(request.url.path)
        return httpx2.Response(initialize if str(request.url) == server else 404)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(upstream)) as http:
        with pytest.raises(OAuthError, match=error):
            await start_authorization(
                http,
                server_url=server,
                settings=OAuthSettings(),
                client_secret=None,
                redirect_uri=CALLBACK,
                state="test-state",
                client_name="Test client",
            )
    assert requested == ["/mcp"] + (
        ["/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource"] if discovery else []
    )


@pytest.mark.parametrize(
    ("initialize", "path_status", "root_status", "issuer", "error"),
    [
        (401, 429, 404, "https://mcp.example", "protected_resource_metadata_unavailable"),
        (401, 503, 404, "https://mcp.example", "protected_resource_metadata_unavailable"),
        (401, 503, 200, "https://mcp.example", None),
        (401, 200, 404, "https://mcp.example/", "issuer_mismatch"),
        (401, 404, 404, "https://unrelated.example", "issuer_mismatch"),
        (403, 404, 404, "https://mcp.example/", None),
    ],
)
async def test_mcp_oauth_uses_prm_authority_before_legacy_fallback(
    initialize, path_status, root_status, issuer, error
) -> None:
    origin = "https://mcp.example"
    server = origin + "/mcp"
    prm_path = "/.well-known/oauth-protected-resource"
    asm_path = "/.well-known/oauth-authorization-server"
    requested = []

    def upstream(request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        requested.append(path)
        if path == "/mcp":
            headers = {"WWW-Authenticate": 'Bearer error="insufficient_scope"'} if initialize == 403 else {}
            return httpx2.Response(initialize, headers=headers)
        if path in {prm_path, prm_path + "/mcp"}:
            status = root_status if path == prm_path else path_status
            resource = origin + "/" if path == prm_path else server
            return httpx2.Response(status, json={"resource": resource, "authorization_servers": [origin]})
        if path == asm_path:
            return httpx2.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": origin + "/authorize",
                    "registration_endpoint": origin + "/register",
                    "token_endpoint": origin + "/token",
                    "response_types_supported": ["code"],
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        assert path == "/register" and request.method == "POST"
        return httpx2.Response(201, json={"client_id": "registered-client"})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(upstream)) as http:

        async def start():
            return await start_authorization(
                http,
                server_url=server,
                settings=OAuthSettings(),
                client_secret=None,
                redirect_uri=CALLBACK,
                state="test-state",
                client_name="Test client",
            )

        if error is None:
            started = await start()
            assert started.client.issuer == issuer
            assert requested == ["/mcp", prm_path + "/mcp", prm_path, asm_path, "/register"]
            assert started.client.resource == (origin + "/" if root_status == 200 else server)
            check_issuer(started.client, issuer, required=True)
            other_form = issuer.removesuffix("/") if issuer.endswith("/") else issuer + "/"
            with pytest.raises(OAuthError, match="issuer_mismatch"):
                check_issuer(started.client, other_form, required=True)
        else:
            with pytest.raises(OAuthError, match=error):
                await start()
            assert "/register" not in requested
            if error == "protected_resource_metadata_unavailable":
                assert requested == ["/mcp", prm_path + "/mcp", prm_path]


async def test_a_client_credentials_grant_authorizes_a_machine_account_without_a_browser(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True, client_secret=CLIENT_SECRET) as server:
        oauth = {
            "client_id": "client-1",
            "token_endpoint_auth_method": "client_secret_post",
            "grant_type": "client_credentials",
        }
        body = {"config": {"url": f"{server.url}/mcp", "oauth": oauth}, "auth": "oauth", "client_secret": CLIENT_SECRET}
        created = await create(connection_http, body)
        item = f"/connections/{created['id']}"
        # No browser takes part, so an API key may authorize it.
        authorized = await post(
            connection_http, item + "/authorize", {}, **{"If-Match": etag(created)}, **await api_key(connection_http)
        )
        assert authorized == {"redirect_url": None, "expires_at": None}
        connection = (await connection_http.client.get(connection_http.api + item)).json()
        assert connection["status"] == "ready" and connection["credential_configured"]
        assert not connection["authorization_pending"] and connection["failure"] is None
        assert (await post(connection_http, item + "/test"))["status"] == "succeeded"
        assert server.requests[-1]["authorization"] == "Bearer access-1"

        # An expiring token is renewed by asking again: there is no refresh token.
        async with transaction(connection_http.runtime.storage) as session:
            locked = await session.get(ConnectionRow, created["id"])
            assert locked is not None
            locked.expires_at = await now(session) + timedelta(seconds=5)
        assert (await post(connection_http, item + "/test"))["status"] == "succeeded"
        assert server.requests[-1]["authorization"] == "Bearer access-2"
        assert server.grants == [("client_credentials", "post"), ("client_credentials", "post")]

        # A new secret drops the tokens obtained with the old one; a rejected one is recorded, never echoed.
        current = (await connection_http.client.get(connection_http.api + item)).json()
        response = await connection_http.client.patch(
            connection_http.api + item, json={"client_secret": "wrong-secret"}, headers={"If-Match": etag(current)}
        )
        assert response.status_code == 200, response.text
        current = response.json()
        assert current["status"] == "pending" and not current["credential_configured"]
        response = await connection_http.client.post(
            connection_http.api + item + "/authorize", json={}, headers={"If-Match": etag(current)}
        )
        assert response.status_code == 503 and "wrong-secret" not in response.text
        failed = (await connection_http.client.get(connection_http.api + item)).json()
        assert failed["status"] == "pending" and failed["failure"]["code"] == "invalid_client"

        # Revoking ends the machine account's token and keeps the client's secret for a later authorization.
        response = await connection_http.client.patch(
            connection_http.api + item, json={"client_secret": CLIENT_SECRET}, headers={"If-Match": etag(failed)}
        )
        await post(connection_http, item + "/authorize", {}, **{"If-Match": etag(response.json())})
        current = (await connection_http.client.get(connection_http.api + item)).json()
        revoked = await post(connection_http, item + "/revoke", **{"If-Match": etag(current)})
        assert revoked["status"] == "pending" and revoked["client_secret_configured"]
        assert server.revoked == ["access-3"]


async def test_the_sweep_fails_an_operation_whose_owner_vanished(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        await authorized(connection_http, server, created)
    storage = connection_http.runtime.storage
    async with transaction(storage) as session:
        locked = await session.get(ConnectionRow, created["id"], with_for_update=True)
        assert locked is not None
        claim_operation(locked, "refresh", current=await now(session) - timedelta(seconds=60), seconds=5)
    assert await recover_operations(storage, limit=10) == 1
    recovered = await view(connection_http, created["id"])
    assert recovered["status"] == "reauthorization_required" and not recovered["credential_configured"]
    assert recovered["failure"]["reason"] == "outcome_unknown"
    assert recovered["failure"]["code"] == "deadline_exceeded"
    assert await recover_operations(storage, limit=10) == 0


async def test_a_refresh_whose_owner_vanished_is_failed_before_its_refresh_token_is_presented_again(  # type: ignore[no-untyped-def]
    connection_http,
) -> None:
    """The owner may have rotated the refresh token before it crashed, so the next user never sends it again."""
    server = HeldRefresh()
    server.release.set()
    async with serve(server) as url:
        server.url = url
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        await authorized(connection_http, server, created)
        async with transaction(connection_http.runtime.storage) as session:
            locked = await session.get(ConnectionRow, created["id"], with_for_update=True)
            assert locked is not None
            current = await now(session)
            locked.expires_at = current + timedelta(seconds=5)
            claim_operation(locked, "refresh", current=current - timedelta(seconds=60), seconds=5)

        assert (await post(connection_http, f"/connections/{created['id']}/test"))["status"] == "failed"
        lost = await view(connection_http, created["id"])
        assert lost["status"] == "reauthorization_required" and not lost["credential_configured"]
        assert lost["failure"]["operation_kind"] == "refresh" and lost["failure"]["code"] == "deadline_exceeded"
        assert server.presented == []
    async with short_session(connection_http.runtime.storage) as session:
        actions = (
            await session.scalars(select(AuditEventRow.action).where(AuditEventRow.target_id == created["id"]))
        ).all()
    assert "connection.operation.expire" in actions


async def test_a_cancelled_caller_never_loses_the_rotated_credential(connection_http) -> None:  # type: ignore[no-untyped-def]
    """The renewal and its publication finish shielded; the caller's cancellation arrives afterwards."""
    server = HeldRefresh()
    async with serve(server) as url:
        server.url = url
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        connection = await authorized(connection_http, server, created)
        await expire_soon(connection_http, created["id"])
        async with anyio.create_task_group() as group:
            group.start_soon(post, connection_http, f"/connections/{created['id']}/test")
            await server.arrived.wait()
            group.cancel_scope.cancel()
            server.release.set()

        renewed = await view(connection_http, created["id"])
        assert renewed["status"] == "ready" and renewed["failure"] is None
        assert renewed["version"] == connection["version"]
        assert (await tokens(connection_http, created["id"])).refresh_token == "refresh-2"
        assert (await post(connection_http, f"/connections/{created['id']}/test"))["status"] == "succeeded"
        assert server.requests[-1]["authorization"] == "Bearer access-2" and server.presented == ["refresh-1"]


async def test_only_a_lost_or_refused_grant_clears_the_credential(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        connection = await authorized(connection_http, server, created)
        item = f"/connections/{created['id']}/test"

        # A refusal that never touched the grant keeps the credential; a later use renews again.
        server.refusal = (400, "temporarily_unavailable")
        await expire_soon(connection_http, created["id"])
        assert (await post(connection_http, item))["status"] == "failed"
        kept = await view(connection_http, created["id"])
        assert kept["status"] == "ready" and kept["credential_configured"]
        assert kept["failure"]["reason"] == "rejected" and kept["failure"]["code"] == "temporarily_unavailable"
        assert kept["version"] == connection["version"]
        server.refusal = None
        assert (await post(connection_http, item))["status"] == "succeeded"
        assert (await tokens(connection_http, created["id"])).refresh_token == "refresh-2"
        assert (await view(connection_http, created["id"]))["failure"] is None

        # A refused grant is gone.
        server.refusal = (400, "invalid_grant")
        await expire_soon(connection_http, created["id"])
        assert (await post(connection_http, item))["status"] == "failed"
        lost = await view(connection_http, created["id"])
        assert lost["status"] == "reauthorization_required" and not lost["credential_configured"]
        assert lost["failure"]["code"] == "invalid_grant"


async def move_token_endpoint(service, connection_id: str, url: str) -> None:  # type: ignore[no-untyped-def]
    """The stored credential's client now asks for tokens at `url`."""
    keys = service.runtime.keys
    async with transaction(service.runtime.storage) as session:
        locked = await session.get(ConnectionRow, connection_id, with_for_update=True)
        assert locked is not None and locked.credential is not None
        client = reveal(keys, locked.organization_id, locked.id, "credential", locked.credential, OAuthClient)
        moved = client.model_copy(update={"token_endpoint": url})
        locked.credential = protect(keys, locked.organization_id, locked.id, "credential", moved)


async def test_a_refresh_the_endpoint_policy_refuses_keeps_the_credential(connection_http) -> None:  # type: ignore[no-untyped-def]
    """A refused destination is never dialed, so the grant is intact once the operator allows it again."""
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        await authorized(connection_http, server, created)
        item = f"/connections/{created['id']}/test"
        await move_token_endpoint(connection_http, created["id"], f"{server.url}/token#fragment")
        await expire_soon(connection_http, created["id"])
        assert (await post(connection_http, item))["status"] == "failed"
        kept = await view(connection_http, created["id"])
        assert kept["status"] == "ready" and kept["credential_configured"]
        assert kept["failure"]["reason"] == "rejected" and kept["failure"]["code"] == "token_endpoint_denied"

        await move_token_endpoint(connection_http, created["id"], f"{server.url}/token")
        assert (await post(connection_http, item))["status"] == "succeeded"
        assert (await tokens(connection_http, created["id"])).refresh_token == "refresh-2"


async def test_a_refresh_that_never_reached_the_token_endpoint_keeps_the_credential(  # type: ignore[no-untyped-def]
    serve, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Connecting times out well inside the operation's bound, so an unreachable authorization server is known
    never to have received the refresh token."""
    resolve = anyio.getaddrinfo

    async def stalled(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host == "token.test":
            await anyio.sleep_forever()
        return await resolve(host, *args, **kwargs)

    providers = settings.providers.model_copy(update={"operation_seconds": 2})
    async with (
        serve(settings=settings.model_copy(update={"providers": providers})) as service,
        remote(oauth=True) as server,
    ):
        created = await create(service, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        await authorized(service, server, created)
        await move_token_endpoint(service, created["id"], "http://token.test/token")
        monkeypatch.setattr(anyio, "getaddrinfo", stalled)
        await expire_soon(service, created["id"])
        assert (await post(service, f"/connections/{created['id']}/test"))["status"] == "failed"
        kept = await view(service, created["id"])
        assert kept["status"] == "ready" and kept["credential_configured"]
        assert kept["failure"]["reason"] == "rejected" and kept["failure"]["code"] == "token_endpoint_unreachable"


@pytest.mark.parametrize(
    ("failure", "unknown"),
    [
        (httpx2.ConnectError("refused"), False),
        (httpx2.ConnectTimeout("unreachable"), False),
        (httpx2.PoolTimeout("no connection"), False),
        (httpx2.ReadTimeout("no answer"), True),
    ],
)
async def test_only_a_token_request_that_may_have_been_sent_has_an_unknown_outcome(
    failure: httpx2.TransportError, unknown: bool
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise failure

    client = OAuthClient(
        issuer="https://auth.test",
        token_endpoint="https://auth.test/token",
        revocation_endpoint=None,
        resource="https://mcp.test/mcp",
        client_id="client-1",
        authentication="none",
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(fail)) as http:
        with pytest.raises(OAuthError) as refused:
            await renew_access(http, client, "refresh-1")
    assert (refused.value.code, refused.value.unknown) == ("token_endpoint_unreachable", unknown)


async def test_token_renewal_keeps_the_etag_so_edits_and_tests_stay_current(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        connection = await authorized(connection_http, server, created)
        await expire_soon(connection_http, created["id"])
        tested = await post(connection_http, f"/connections/{created['id']}/test")
        assert tested["status"] == "succeeded" and server.issued == 2
        current = await view(connection_http, created["id"])
        assert current["version"] == connection["version"] == tested["connection_version"]
        assert current["last_test"]["connection_version"] == current["version"]
        # The ETag read before the renewal still guards an edit.
        renamed = await patch(connection_http, connection, {"name": "Renamed"})
        assert renamed["version"] == connection["version"] + 1 and renamed["credential_configured"]


async def test_browser_flows_need_a_login_session_and_are_bound_to_its_browser(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with (
        remote(oauth=True) as server,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=connection_http.app), base_url="https://service.test"
        ) as other,
    ):
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        item = f"{connection_http.api}/connections/{created['id']}"
        response = await connection_http.client.post(
            item + "/authorize", json={"return_url": RETURN_URL}, headers={"If-Match": etag(created)}
        )
        assert response.status_code == 200, response.text
        (cookie,) = [
            cookie
            for cookie in response.headers.get_list("set-cookie")
            if cookie.startswith(f"a13n_flow_{created['id']}=")
        ]
        assert all(part in cookie for part in ("HttpOnly", f"Path={CALLBACK_PATH}", "SameSite=lax"))

        # Another browser holding the link cannot complete the flow; it is refused and dropped.
        state, code = server.grant(response.json()["redirect_url"])
        callback = {"state": state, "code": code, "iss": server.url}
        refused = await other.get(CALLBACK_PATH, params=callback)
        assert refused.status_code == 303
        assert parse_qs(urlsplit(refused.headers["location"]).query)["error"] == ["browser_mismatch"]
        dropped = await view(connection_http, created["id"])
        assert dropped["status"] == "pending" and not dropped["authorization_pending"]
        assert dropped["failure"]["code"] == "browser_mismatch" and server.issued == 0
        assert (await connection_http.client.get(CALLBACK_PATH, params=callback)).status_code == 400

        # The initiating browser completes its own flow.
        current = await authorized(connection_http, server, dropped)
        assert current["status"] == "ready"

        # An API key never starts a browser flow: it could hand the authorization URL to someone else.
        response = await other.post(
            item + "/authorize",
            json={"return_url": RETURN_URL},
            headers={"If-Match": etag(current), **await api_key(connection_http)},
        )
        assert response.status_code == 403, response.text
        assert response.json()["error"]["message"] == "This operation requires a login session"
        assert not any("a13n_flow_" in cookie for cookie in response.headers.get_list("set-cookie"))
        assert not (await view(connection_http, created["id"]))["authorization_pending"]


async def test_a_callback_during_a_refresh_supersedes_the_refresh(connection_http) -> None:  # type: ignore[no-untyped-def]
    server = HeldRefresh()
    async with serve(server) as url:
        server.url = url
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        connection = await authorized(connection_http, server, created)
        item = f"/connections/{created['id']}"
        redirect = await post(
            connection_http, item + "/authorize", {"return_url": RETURN_URL}, **{"If-Match": etag(connection)}
        )
        await expire_soon(connection_http, created["id"])
        refreshing = asyncio.create_task(post(connection_http, item + "/test"))
        await server.arrived.wait()

        state, code = server.grant(redirect["redirect_url"])
        response = await connection_http.client.get(
            CALLBACK_PATH, params={"state": state, "code": code, "iss": server.url}
        )
        assert response.status_code == 303, response.text
        assert parse_qs(urlsplit(response.headers["location"]).query)["status"] == ["ready"]
        server.release.set()
        assert (await refreshing)["status"] == "failed"

        completed = await view(connection_http, created["id"])
        assert completed["status"] == "ready" and completed["failure"] is None
        assert (await post(connection_http, item + "/test"))["status"] == "succeeded"
        assert server.requests[-1]["authorization"] == "Bearer access-2" and server.presented == ["refresh-1"]


async def test_browser_flows_return_to_the_service_origin_and_expire(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        item = f"{connection_http.api}/connections/{created['id']}/authorize"
        console = "http://127.0.0.1:8000/connections/callback"
        for refused in ("http://127.0.0.1:8000.evil.test/callback", "http://127.0.0.1:8001/", "http://127.0.0.1:8000"):
            response = await connection_http.client.post(
                item, json={"return_url": refused}, headers={"If-Match": etag(created)}
            )
            assert response.status_code == 400, refused
        response = await connection_http.client.post(
            item, json={"return_url": console}, headers={"If-Match": etag(created)}
        )
        assert response.status_code == 200, response.text
        assert (await view(connection_http, created["id"]))["authorization_pending"]

        async with transaction(connection_http.runtime.storage) as session:
            locked = await session.get(ConnectionRow, created["id"], with_for_update=True)
            assert locked is not None
            locked.authorization_expires_at = await now(session) - timedelta(seconds=1)
        assert not (await view(connection_http, created["id"]))["authorization_pending"]
        state, code = server.grant(response.json()["redirect_url"])
        expired = await connection_http.client.get(
            CALLBACK_PATH, params={"state": state, "code": code, "iss": server.url}
        )
        assert expired.status_code == 303 and expired.headers["location"].startswith(console + "?")
        assert parse_qs(urlsplit(expired.headers["location"]).query)["error"] == ["authorization_expired"]


async def test_revocation_reports_what_the_remote_side_was_asked(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        first = await authorized(connection_http, server, created)
        # A new grant to the same client of the same issuer leaves the one it replaced alone: a server that keeps
        # one grant per user and client would end the new one with it.
        second = await authorized(connection_http, server, first)
        assert server.revoked == [] and second["status"] == "ready"
        assert (await post(connection_http, f"/connections/{created['id']}/test"))["status"] == "succeeded"

        server.revocation_status = 503
        failed = await post(connection_http, f"/connections/{created['id']}/revoke", **{"If-Match": etag(second)})
        assert failed["remote_revocation"] == "failed" and not failed["credential_configured"]
        assert failed["failure"]["operation_kind"] == "revoke" and failed["failure"]["reason"] == "outcome_unknown"

        # Revoking is offboarding: a disabled connection's credential is still ended remotely.
        server.revocation_status = 200
        third = await authorized(connection_http, server, failed)
        disabled = await patch(connection_http, third, {"enabled": False})
        revoked = await post(connection_http, f"/connections/{created['id']}/revoke", **{"If-Match": etag(disabled)})
        assert revoked["remote_revocation"] == "revoked" and not revoked["credential_configured"]
        assert server.revoked == ["refresh-2", "refresh-3"]

    bearer = await create(connection_http, {"config": {"url": "http://127.0.0.1:9/mcp"}, "auth": "bearer"})
    revoked = await post(connection_http, f"/connections/{bearer['id']}/revoke", **{"If-Match": etag(bearer)})
    assert revoked["remote_revocation"] == "skipped"


async def test_a_new_authorization_revokes_a_grant_made_to_another_client(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote(oauth=True, distinct_clients=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        first = await authorized(connection_http, server, created)
        second = await authorized(connection_http, server, first)
        assert server.revoked == ["refresh-1"] and second["status"] == "ready"


async def test_revocation_ends_credentials_of_an_archived_workspace(connection_http) -> None:  # type: ignore[no-untyped-def]
    """Connections have no delete, so revoking is how offboarding ends the grants an archived workspace holds."""
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": f"{server.url}/mcp"}, "auth": "oauth"})
        connection = await authorized(connection_http, server, created)
        workspace = (await connection_http.client.get(connection_http.workspace)).json()
        archived = await connection_http.client.post(
            f"{connection_http.workspace}/archive", headers={"If-Match": etag(workspace)}
        )
        assert archived.status_code == 200, archived.text

        item = f"{connection_http.api}/connections/{created['id']}"
        renamed = await connection_http.client.patch(
            item, json={"name": "Renamed"}, headers={"If-Match": etag(connection)}
        )
        assert renamed.status_code == 422 and renamed.json()["error"]["details"]["kind"] == "workspace"
        revoked = await post(connection_http, f"/connections/{created['id']}/revoke", **{"If-Match": etag(connection)})
        assert revoked["remote_revocation"] == "revoked" and not revoked["credential_configured"]
        assert server.revoked == ["refresh-1"]


VERSION = "20260903_01"
COMPOSIO_KEY = "composio-api-key"


class Composio:
    """The Composio v3.1 endpoints hosted setup, the app catalogue and account tools use.

    Each hosted setup links a new connected account: `ca_1`, `ca_2` and so on.
    """

    def __init__(self, toolkit: str = "github") -> None:
        self.toolkit = toolkit
        self.auth_config_id = f"ac_{toolkit}"
        self.account_status = "ACTIVE"
        self.url = ""
        self.user_id = ""
        self.callback_url = ""
        self.accounts: list[str] = []
        self.executed: list[dict] = []
        self.revoked: list[str] = []
        self.listed = 0
        self.scheme = "OAUTH2"
        self.account_auth: dict = {"id": self.auth_config_id, "auth_scheme": self.scheme}
        self.auth_config_reads = 0
        self.has_auth_config = True
        self.completions = 0
        self.inspections = 0
        app = FastAPI()
        app.middleware("http")(self._authenticate)
        app.get("/api/v3.1/toolkits")(self._toolkits)
        app.get(f"/api/v3.1/toolkits/{toolkit}")(self._toolkit)
        app.get("/api/v3.1/auth_configs")(self._auth_configs)
        app.post("/api/v3.1/auth_configs")(self._create_auth_config)
        app.get("/api/v3.1/tools")(self._tools)
        app.post("/api/v3.1/connected_accounts/link")(self._link)
        app.post("/api/v3.1/connected_accounts/complete_auth")(self._complete)
        app.get("/api/v3.1/connected_accounts/{account}")(self._account)
        app.post("/api/v3.1/connected_accounts/{account}/revoke")(self._revoke)
        app.post("/api/v3.1/tools/execute/GITHUB_CREATE")(self._execute)
        self.app = app

    async def _authenticate(self, request: Request, call_next: Any) -> Any:
        if request.headers.get("x-api-key") != COMPOSIO_KEY:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)

    def _toolkits(self, limit: int = 50, cursor: str | None = None, search: str = "", sort_by: str = "") -> dict:
        self.listed += 1
        assert sort_by == "alphabetically"
        slack = {**self._toolkit(), "slug": "slack", "name": "Slack"}
        items = [item for item in [self._toolkit(), slack] if search.casefold() in item["name"].casefold()]
        offset = int(cursor or 0)
        page = items[offset : offset + limit]
        return {
            "items": page,
            "next_cursor": str(offset + limit) if offset + limit < len(items) else None,
            "total_items": len(items),
        }

    def _toolkit(self) -> dict:
        return {
            "slug": self.toolkit,
            "name": "GitHub" if self.toolkit == "github" else self.toolkit.title(),
            "meta": {"version": VERSION, "description": "Code hosting"},
            "auth_schemes": [self.scheme],
            "composio_managed_auth_schemes": [self.scheme],
        }

    def _auth_configs(self) -> dict:
        self.auth_config_reads += 1
        config = {
            "id": self.auth_config_id,
            "toolkit": {"slug": self.toolkit},
            "status": "ENABLED",
            "auth_scheme": self.scheme,
        }
        return {"items": [{**config, "is_composio_managed": True}] if self.has_auth_config else []}

    async def _create_auth_config(self, request: Request) -> dict:
        body = await request.json()
        assert body["auth_config"]["type"] == "use_composio_managed_auth"
        self.has_auth_config = True
        return {"toolkit": {"slug": self.toolkit}, "auth_config": self._auth_configs()["items"][0]}

    def _tools(self) -> dict:
        tool = {
            "slug": "GITHUB_CREATE",
            "toolkit": {"slug": self.toolkit},
            "version": VERSION,
            "description": "Create an issue",
            "input_parameters": {"type": "object", "properties": {"title": {"type": "string"}}},
            "output_parameters": None,
        }
        return {"items": [tool], "toolkit_version": VERSION}

    async def _link(self, request: Request) -> dict:
        body = await request.json()
        assert body["auth_config_id"] == self.auth_config_id
        self.user_id, self.callback_url = body["user_id"], body["callback_url"]
        self.accounts.append(f"ca_{len(self.accounts) + 1}")
        expires = "2099-01-01T00:00:00Z"
        return {"connected_account_id": self.accounts[-1], "expires_at": expires, "redirect_url": f"{self.url}/link/1"}

    async def _complete(self, request: Request) -> dict:
        self.completions += 1
        body = await request.json()
        assert body == {"session_uri": "verifier-session", "user_id": self.user_id}
        return {"connected_account_id": self.accounts[-1], "toolkit_slug": self.toolkit}

    def _account(self, account: str) -> dict:
        self.inspections += 1
        assert account in self.accounts
        return {
            "id": account,
            "toolkit": {"slug": self.toolkit},
            "user_id": self.user_id,
            "status": self.account_status,
            "auth_config": self.account_auth,
        }

    def _revoke(self, account: str) -> dict:
        self.revoked.append(account)
        return {"status": "REVOKED"}

    async def _execute(self, request: Request) -> dict:
        self.executed.append(await request.json())
        return {"successful": True, "data": {"number": 7}}


@asynccontextmanager
async def composio_connection(  # type: ignore[no-untyped-def]
    service,
    monkeypatch: pytest.MonkeyPatch,
    *,
    toolkit: str = "github",
    scheme: str = "OAUTH2",
    selector: str = "ac_github",
    actions: tuple[str, ...] = ("GITHUB_CREATE",),
    provider_type: str = "composio",
) -> AsyncGenerator[tuple[Composio, dict]]:
    from a13n_harness.providers.connector.composio import catalog, runtime

    composio = Composio(toolkit)
    composio.scheme = scheme
    composio.has_auth_config = not selector.startswith("create:")
    composio.account_auth = {"id": composio.auth_config_id, "auth_scheme": scheme}
    async with serve(composio.app) as url:
        composio.url = url
        monkeypatch.setattr(runtime, "COMPOSIO_ENDPOINT", url)
        monkeypatch.setattr(catalog, "COMPOSIO_ENDPOINT", url)
        monkeypatch.setattr(runtime, "COMPOSIO_CONNECT_ENDPOINT", url)
        response = await service.client.post(
            service.api + "/connector-providers",
            json={"type": provider_type, "name": "Composio", "credential": {"api_key": COMPOSIO_KEY}},
        )
        assert response.status_code == 201, response.text
        created = await post(
            service,
            "/connections",
            {
                "type": provider_type,
                "name": toolkit,
                "connector_provider_id": response.json()["id"],
                "auth": "account",
                "config": {
                    "app": toolkit,
                    "actions": actions,
                    "setup": {"auth_config_id": selector, "toolkit_version": VERSION},
                },
            },
            status=201,
        )
        yield composio, created


async def complete_account(  # type: ignore[no-untyped-def]
    service, composio: Composio, *, callback_account: str | None = None
) -> dict:
    state = parse_qs(urlsplit(composio.callback_url).query)["state"][0]
    callback = await service.client.get(
        CALLBACK_PATH,
        params={"state": state, "status": "success", "connected_account_id": callback_account or composio.accounts[-1]},
    )
    assert callback.status_code == 200, callback.text
    return callback.json()


@pytest.mark.parametrize(("account_status", "error"), [("ACTIVE", None), ("INITIATED", "account_not_ready")])
async def test_figma_oauth_callback_without_session_uri(  # type: ignore[no-untyped-def]
    connection_http, monkeypatch: pytest.MonkeyPatch, account_status: str, error: str | None
) -> None:
    async with composio_connection(connection_http, monkeypatch, toolkit="figma", selector="ac_figma", actions=()) as (
        composio,
        created,
    ):
        await post(connection_http, f"/connections/{created['id']}/authorize", {}, **{"If-Match": etag(created)})
        composio.account_status = account_status
        callback = await complete_account(connection_http, composio, callback_account="ca_from_browser")
        assert callback == {
            "connection_id": created["id"],
            "status": "ready" if error is None else "pending",
            "error": error,
        }
        assert composio.inspections == 1 and composio.completions == 0
        stored = await row(connection_http, created["id"])
        assert (stored.credential is not None) == (error is None)


# Each selector completes a valid account and refuses a changed one; each way of changing the account's
# authentication configuration is refused once. The comparison does not depend on the selector.
@pytest.mark.parametrize(
    "scheme,selector,change",
    [
        ("OAUTH2", "ac_github", "valid"),
        ("OAUTH2", "ac_github", "wrong_id"),
    ],
)
async def test_account_completion_checks_setup_identity(  # type: ignore[no-untyped-def]
    connection_http, monkeypatch: pytest.MonkeyPatch, scheme: str, selector: str, change: str
) -> None:
    async with composio_connection(connection_http, monkeypatch, scheme=scheme, selector=selector) as (
        composio,
        created,
    ):
        item = f"/connections/{created['id']}"
        await post(connection_http, item + "/authorize", {}, **{"If-Match": etag(created)})
        stored = await row(connection_http, created["id"])
        flow = reveal(
            connection_http.runtime.keys,
            stored.organization_id,
            stored.id,
            "authorization",
            stored.authorization,
            AccountFlow,
        )
        assert flow.expected_metadata == {"auth_config_id": "ac_github", "auth_scheme": scheme}
        reads = composio.auth_config_reads
        if change == "wrong_id":
            composio.account_auth["id"] = "ac_other"
        elif change == "wrong_scheme":
            composio.account_auth["auth_scheme"] = "BASIC"
        elif change == "missing_id":
            del composio.account_auth["id"]
        elif change == "missing_scheme":
            del composio.account_auth["auth_scheme"]
        elif change == "null":
            composio.account_auth = {"id": None, "auth_scheme": None}
        elif change == "empty":
            composio.account_auth = {}
        # The callback must not resolve a mutable selector again.
        composio.scheme = "BASIC"
        result = await complete_account(connection_http, composio)
        valid = change == "valid"
        assert result["error"] == (None if valid else "account_metadata_mismatch")
        assert composio.auth_config_reads == reads
        assert composio.completions == 0
        assert composio.inspections == 1
        stored = await row(connection_http, created["id"])
        assert (stored.credential is not None) is valid
        assert stored.status == ("ready" if valid else "pending")
        assert stored.authorization is None and stored.operation_id is None
        if not valid:
            assert stored.failure["reason"] == "rejected"


@pytest.mark.parametrize(
    "expected,actual,valid",
    [
        ({"realm": "chosen"}, {"realm": "chosen"}, True),
        ({"realm": "chosen"}, {"realm": "other"}, False),
    ],
)
async def test_account_metadata_predicates_are_provider_neutral(  # type: ignore[no-untyped-def]
    connection_http, monkeypatch: pytest.MonkeyPatch, expected: dict, actual: dict, valid: bool
) -> None:
    from a13n_harness.providers.connector.composio.runtime import ComposioProvider

    start_setup = ComposioProvider.start_setup
    inspect_setup = ComposioProvider.inspect_setup

    async def start(self, **kwargs):  # type: ignore[no-untyped-def]
        started = await start_setup(self, **kwargs)
        return started.model_copy(update={"expected_metadata": expected})

    async def inspect(self, **kwargs):  # type: ignore[no-untyped-def]
        inspection = await inspect_setup(self, **kwargs)
        return inspection.model_copy(update={"safe_metadata": {**actual, "display_name": "Account"}})

    monkeypatch.setattr(ComposioProvider, "start_setup", start)
    monkeypatch.setattr(ComposioProvider, "inspect_setup", inspect)
    async with composio_connection(connection_http, monkeypatch) as (composio, created):
        await post(connection_http, f"/connections/{created['id']}/authorize", {}, **{"If-Match": etag(created)})
        result = await complete_account(connection_http, composio)
        assert result["error"] == (None if valid else "account_metadata_mismatch")
        assert ((await row(connection_http, created["id"])).credential is not None) is valid


async def test_composio_account_is_set_up_through_hosted_flow_and_runs_its_pinned_actions(  # type: ignore[no-untyped-def]
    service, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness.providers.connector.composio import catalog, runtime

    composio = Composio()
    async with serve(composio.app) as url:
        composio.url = url
        for module, name in ((runtime, "COMPOSIO_ENDPOINT"), (catalog, "COMPOSIO_ENDPOINT")):
            monkeypatch.setattr(module, name, url)
        monkeypatch.setattr(runtime, "COMPOSIO_CONNECT_ENDPOINT", url)
        response = await service.client.post(
            service.api + "/connector-providers",
            json={"type": "composio", "name": "Composio", "credential": {"api_key": COMPOSIO_KEY}},
        )
        assert response.status_code == 201, response.text
        provider_id = response.json()["id"]
        provider = f"/connector-providers/{provider_id}"
        apps = (await service.client.get(service.api + provider + "/apps", params={"query": "git"})).json()
        assert [app["key"] for app in apps["items"]] == ["github"] and apps["next_cursor"] is None
        assert apps["items"][0]["authentication_methods"] == ["OAUTH2"]
        # The catalogue is cached briefly; `refresh` reads it anew. A cursor stays bound to its query.
        first = (await service.client.get(service.api + provider + "/apps", params={"limit": 1})).json()
        assert [app["key"] for app in first["items"]] == ["github"] and composio.listed == 2
        assert "setup_schema" not in first["items"][0]
        assert composio.auth_config_reads == 0
        repeated = await service.client.get(service.api + provider + "/apps", params={"limit": 1})
        assert repeated.json() == first and composio.listed == 2
        rest = {"limit": 1, "cursor": first["next_cursor"]}
        assert [
            app["key"]
            for app in (await service.client.get(service.api + provider + "/apps", params=rest)).json()["items"]
        ] == ["slack"]
        response = await service.client.get(service.api + provider + "/apps", params={**rest, "query": "s"})
        assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_cursor"
        await service.client.get(service.api + provider + "/apps", params={"refresh": True})
        assert composio.listed == 4
        for changed in ({"limit": 2}, {"query": "github"}):
            invalid = await service.client.get(service.api + provider + "/apps", params={**rest, **changed})
            assert invalid.status_code == 400
        other = await post(
            service,
            "/connector-providers",
            {"type": "composio", "name": "Other", "credential": {"api_key": COMPOSIO_KEY}},
            status=201,
        )
        invalid = await service.client.get(service.api + f"/connector-providers/{other['id']}/apps", params=rest)
        assert invalid.status_code == 400
        app = (await service.client.get(service.api + provider + "/apps/github")).json()
        assert app["setup_schema"]["properties"]["toolkit_version"]["const"] == VERSION
        actions = (await service.client.get(service.api + provider + "/apps/github/actions")).json()
        assert [action["name"] for action in actions["items"]] == ["GITHUB_CREATE"]

        setup = {"auth_config_id": "ac_github", "toolkit_version": VERSION}
        created = await post(
            service,
            "/connections",
            {
                "type": "composio",
                "name": "GitHub",
                "connector_provider_id": provider_id,
                "auth": "account",
                "config": {"app": "github", "actions": ["GITHUB_CREATE"], "setup": setup},
            },
            status=201,
        )
        assert created["status"] == "pending"
        item = f"/connections/{created['id']}"
        # Before an account is bound, the tools are the app's catalogue, and a test fails.
        listed = (await service.client.get(service.api + item + "/tools")).json()
        assert [tool["name"] for tool in listed["items"]] == ["GITHUB_CREATE"]
        unbound = await post(service, item + "/test")
        assert unbound["status"] == "failed" and "not authorized" in unbound["message"]

        async def link(connection: dict) -> dict:
            redirect = await post(service, item + "/authorize", {}, **{"If-Match": etag(connection)})
            assert redirect["redirect_url"] == f"{url}/link/1" and composio.user_id == created["id"]
            callback = await complete_account(service, composio)
            assert callback == {"connection_id": created["id"], "status": "ready", "error": None}
            return await view(service, created["id"])

        # The hosted setup is a browser flow: an API key never starts one.
        refused = await service.client.post(
            service.api + item + "/authorize",
            json={},
            headers={"If-Match": etag(created), **await api_key(service)},
        )
        assert refused.status_code == 403 and composio.accounts == []
        connection = await link(created)
        assert connection["credential_configured"] and "ca_1" not in json.dumps(connection)
        # Linking again replaces the account, and the replaced one is revoked at the provider.
        connection = await link(connection)
        assert composio.revoked == ["ca_1"]

        dispatches: list[ToolDispatch] = []
        async with opened(service, [ConnectionSelection(connection_id=created["id"])], {}, dispatches) as capabilities:
            seen = await run_tool(capabilities, "GITHUB_CREATE", {"title": "Bug"})
        assert seen["tools"] == ["GITHUB_CREATE"] and "7" in seen["results"][0]
        assert dispatches == [ToolDispatch(created["id"], provider_id, "GITHUB_CREATE", "call-1")]
        executed = composio.executed[0]
        assert executed["arguments"] == {"title": "Bug"} and executed["connected_account_id"] == "ca_2"
        assert executed["version"] == VERSION

        revoked = await post(service, item + "/revoke", **{"If-Match": etag(connection)})
        assert revoked["status"] == "pending" and revoked["remote_revocation"] == "revoked"
        assert composio.revoked == ["ca_1", "ca_2"]


async def test_two_github_connections_dispatch_the_same_native_action_by_prefix(service, monkeypatch) -> None:
    from a13n_service.resources.agents.definition import connection_tool_prefixes
    from a13n_service.resources.agents.schemas import AgentConfig
    from a13n_service.resources.agents.validation import connection_info

    from .test_agents import create_agent, create_model, revision_config

    async with composio_connection(service, monkeypatch) as (composio, personal):
        work = await post(
            service,
            "/connections",
            {
                "type": "composio",
                "name": "GitHub work",
                "connector_provider_id": personal["connector_provider_id"],
                "auth": "account",
                "config": personal["config"],
            },
            status=201,
        )
        for connection in (personal, work):
            await post(service, f"/connections/{connection['id']}/authorize", {}, **{"If-Match": etag(connection)})
            assert (await complete_account(service, composio))["status"] == "ready"
        agent = await create_agent(
            service,
            "GitHub tools",
            await create_model(service),
            connection_tools=[{"connection_id": personal["id"]}, {"connection_id": work["id"], "tool_prefix": "work"}],
        )
        config = AgentConfig.model_validate(await revision_config(service, agent))
        actor, workspace = admin(service), scope(service)
        async with short_session(service.runtime.storage) as session:
            selected = await resolve_connections(
                session,
                actor,
                workspace,
                config.connection_tools,
                {},
                tool_prefixes=connection_tool_prefixes(
                    config, await connection_info(session, workspace.workspace_id, [personal["id"], work["id"]])
                ),
                authority=execution_authority(actor, workspace),
            )
        dispatches: list[ToolDispatch] = []

        async def check(dispatch: ToolDispatch) -> None:
            dispatches.append(dispatch)

        runtime = service.runtime
        async with open_connections(
            selected,
            check,
            storage=runtime.storage,
            redis=runtime.redis,
            keys=runtime.keys,
            registry=runtime.registry,
            policy=runtime.endpoint_policy,
            settings=runtime.settings.providers,
        ) as capabilities:
            for prefix in ("github", "work"):
                result = await run_tool(capabilities, f"{prefix}_GITHUB_CREATE", {"title": prefix})
                assert result["tools"] == ["github_GITHUB_CREATE", "work_GITHUB_CREATE"]
                assert "7" in result["results"][0]
        assert [dispatch.tool_name for dispatch in dispatches] == ["GITHUB_CREATE", "GITHUB_CREATE"]
        assert [dispatch.connection_id for dispatch in dispatches] == [personal["id"], work["id"]]
        assert [call["connected_account_id"] for call in composio.executed] == ["ca_1", "ca_2"]


async def test_mcp_native_runs_have_independent_authenticated_client_lifetimes(connection_http) -> None:  # type: ignore[no-untyped-def]
    async with remote() as server:
        created = await create(
            connection_http,
            {
                "config": {"url": f"{server.url}/mcp", "headers": ["x-api-key"], "tools": ["echo"]},
                "auth": "headers",
                "credential": {"headers": {"x-api-key": SECRET}},
            },
        )
        dispatches: list[ToolDispatch] = []
        selection = ConnectionSelection(connection_id=created["id"])
        async with opened(
            connection_http, [selection], {created["id"]: {"x-trace": "shared-attempt"}}, dispatches
        ) as capabilities:
            # Native attempts may overlap, and later attempts must not inherit a closed toolset/client.
            results = await asyncio.gather(
                *(run_tool(capabilities, "echo", {"text": value}) for value in ("one", "two"))
            )
            assert sorted(result["results"][0] for result in results) == ["one", "two"]
            assert (await run_tool(capabilities, "echo", {"text": "three"}))["results"] == ["three"]
        assert sorted(server.echoed) == ["one", "three", "two"]
        assert len(dispatches) == 3
        assert all(
            request.get("x-api-key") == SECRET and request.get("x-trace") == "shared-attempt"
            for request in server.requests
        )
        # Another attempt has its own caller headers, even for the same connection.
        async with opened(
            connection_http, [selection], {created["id"]: {"x-trace": "next-attempt"}}, dispatches
        ) as capabilities:
            assert (await run_tool(capabilities, "echo", {"text": "four"}))["results"] == ["four"]
        assert server.requests[-1]["x-trace"] == "next-attempt"


def test_overlong_header_value_reports_its_size_without_echoing_the_value() -> None:
    from a13n_service.resources.connections.headers import normalize_headers

    with pytest.raises(ValueError, match="at most 4096 ASCII bytes") as error:
        normalize_headers({"x-api-key": "s" * 4097})
    assert "s" * 100 not in str(error.value)


@pytest.mark.parametrize("provider", ["mcp", "composio"])
async def test_direct_connection_calls(connection_http, monkeypatch, caplog, provider: str) -> None:  # type: ignore[no-untyped-def]
    from contextlib import AsyncExitStack

    service = connection_http
    caplog.set_level("INFO", logger="a13n_service.resources.connections.direct")
    accounts = f"{service.workspace}/service-accounts"
    sa = (await service.client.post(accounts, json={"name": "Studio"})).json()
    issued = (await service.client.post(f"{accounts}/{sa['id']}/keys", json={"name": "Studio"})).json()
    headers = {"authorization": "Bearer " + issued["secret"]}
    async with AsyncExitStack() as stack:
        if provider == "mcp":
            server = await stack.enter_async_context(remote())
            conn = await create(service, {"config": {"url": server.url + "/mcp"}, "auth": "none"})
            tool, arguments, calls = "echo", {"text": "hello"}, server.echoed
        else:
            endpoint, conn = await stack.enter_async_context(composio_connection(service, monkeypatch))
            await post(service, f"/connections/{conn['id']}/authorize", {}, **{"If-Match": etag(conn)})
            await complete_account(service, endpoint)
            tool, arguments, calls = "GITHUB_CREATE", {"title": "hello"}, endpoint.executed
        path = f"{service.api}/connections/{conn['id']}/tools/{tool}/execute"
        body = {"arguments": arguments}
        assert (await service.client.post(path, headers=headers, json=body)).status_code == 403
        grant = service.runtime.settings.providers.direct_tool_grants
        grant[sa["id"]] = {conn["id"]: (tool,)}
        assert (
            await service.client.post(path, headers={**headers, "x-workspace-id": new_object_id("ws")}, json=body)
        ).status_code == 403
        first = await service.client.post(path, headers=headers, json=body)
        choices = f"{accounts}/{sa['id']}/connections"
        choice = f"{choices}/{conn['id']}"
        assert (await service.client.get(choices, params={"ready_only": True})).json()["items"][0][
            "connection_id"
        ] == conn["id"]
        assert (await service.client.get(choices, headers=headers)).status_code == 403
        assert (await service.client.put(choice, headers=headers, json={"allowed": True})).status_code == 403
        assert (await service.client.get(choices)).json()["items"] == [
            {"connection_id": conn["id"], "name": conn["name"], "created_at": conn["created_at"], "access": "limited"}
        ]
        assert (await service.client.put(choice, json={"allowed": False})).json()["access"] == "none"
        assert (await service.client.post(path, headers=headers, json=body)).status_code == 403
        assert (await service.client.put(choice, json={"allowed": True})).json()["access"] == "all"
        grant.clear()  # Calls now use the persisted connection choice for both providers.
        second = await service.client.post(path, headers=headers, json=body)
        assert first.status_code == second.status_code == 200
        assert first.json()["call_id"] != second.json()["call_id"]
        assert all(r.json()["status"] == "succeeded" and r.json()["result"] for r in (first, second))
        assert len(calls) == 2
        logged = [record for record in caplog.records if record.getMessage() == "Direct connection call finished"]
        assert {record.call_id for record in logged if record.status == "succeeded"} == {
            first.json()["call_id"],
            second.json()["call_id"],
        }
        for record in logged:
            assert record.connection_id == conn["id"] and record.tool == tool
            assert "arguments" not in vars(record) and "result" not in vars(record)
        if provider == "composio":
            from a13n_service.resources.connections import direct

            original = direct.execute_connector_tool

            async def lost_reply(*args, **kwargs):  # type: ignore[no-untyped-def]
                await original(*args, **kwargs)
                raise TimeoutError

            monkeypatch.setattr(direct, "execute_connector_tool", lost_reply)
            lost = (await service.client.post(path, headers=headers, json=body)).json()
            assert lost["status"] == "outcome_unknown"
            assert len(calls) == 3
        assert (await service.client.get(choices)).json()["items"][0]["access"] == "all"
        for _ in range(2):
            assert (await service.client.put(choice, json={"allowed": False})).json()["access"] == "none"
        assert (await service.client.put(f"{choices}/conn_missing", json={"allowed": True})).status_code == 404
        # A stale deployment grant must not undo the administrator's explicit revocation.
        grant[sa["id"]] = {conn["id"]: (tool,)}
        assert (await service.client.post(path, headers=headers, json=body)).status_code == 403

        if provider == "composio":
            provider_url = f"{service.api}/connector-providers/{conn['connector_provider_id']}"
            current = await service.client.get(provider_url)
            changed = await service.client.patch(
                provider_url, headers={"If-Match": current.headers["etag"]}, json={"enabled": False}
            )
            assert changed.status_code == 200
            assert (await service.client.get(choices, params={"ready_only": True})).json()["items"] == []


async def test_service_account_connected_picker_filters_before_pagination(connection_http) -> None:  # type: ignore[no-untyped-def]
    service = connection_http
    accounts = f"{service.workspace}/service-accounts"
    account = (await service.client.post(accounts, json={"name": "Studio"})).json()
    choices = f"{accounts}/{account['id']}/connections"
    body = {"name": "Figma", "config": {"url": "http://127.0.0.1:9/mcp"}, "auth": "none"}
    first, disabled, archived, last = sorted([await create(service, body) for _ in range(4)], key=lambda c: c["id"])
    await patch(service, disabled, {"enabled": False})
    await patch(service, archived, {"archived": True})
    pending = await create(service, {**body, "auth": "bearer"})
    assert pending["status"] != "ready"
    page = (await service.client.get(choices, params={"ready_only": True, "limit": 1})).json()
    assert [item["connection_id"] for item in page["items"]] == [first["id"]]
    cursor = page["next_cursor"]
    assert cursor
    next_page = (await service.client.get(choices, params={"ready_only": True, "cursor": cursor})).json()
    assert [item["connection_id"] for item in next_page["items"]] == [last["id"]]
    assert next_page["next_cursor"] is None
    assert (await service.client.get(choices, params={"cursor": cursor})).status_code == 400
    assert len((await service.client.get(choices)).json()["items"]) == 5


async def test_oauth_client_preflight_refuses_a_replaced_grant(connection_http) -> None:
    from a13n_service.resources.connections.access import McpConnection, resolve_connection
    from a13n_service.resources.connections.oauth import McpAuthentication

    runtime = connection_http.runtime
    async with remote(oauth=True) as server:
        created = await create(connection_http, {"config": {"url": server.url + "/mcp"}, "auth": "oauth"})
        ready = await authorized(connection_http, server, created)
        async with short_session(runtime.storage) as session:
            connection = await resolve_connection(
                session, admin(connection_http), scope(connection_http), ready["id"], verb="run"
            )
        assert isinstance(connection, McpConnection)
        auth = McpAuthentication(
            connection,
            storage=runtime.storage,
            keys=runtime.keys,
            policy=runtime.endpoint_policy,
            settings=runtime.settings.providers,
        )
        await auth.prepare()
        replacement = await authorized(connection_http, server, ready)
        assert replacement["version"] > ready["version"]
        with pytest.raises(ServiceError) as error:
            await auth.prepare()
        assert error.value.details["reason"] == "connection_changed"


async def test_explicit_deny_precedes_any_deployment_grant(connection_http) -> None:
    service = connection_http
    accounts = f"{service.workspace}/service-accounts"
    account = (await service.client.post(accounts, json={"name": "Deny before deployment"})).json()
    async with remote() as server:
        connection = await create(service, {"config": {"url": server.url + "/mcp"}, "auth": "none"})
        choices = f"{accounts}/{account['id']}/connections"
        denied = await service.client.put(f"{choices}/{connection['id']}", json={"allowed": False})
        assert denied.status_code == 200 and denied.json()["access"] == "none"
        service.runtime.settings.providers.direct_tool_grants[account["id"]] = {connection["id"]: ("echo",)}
        listed = await service.client.get(choices)
        assert [item["access"] for item in listed.json()["items"]] == ["none"]


@pytest.mark.parametrize("completion", ["current", "legacy", "invalid_grant", "superseded"])
async def test_joined_callback_authenticates_browser_and_reports_that_operation(
    connection_http, monkeypatch, completion
):
    from a13n_service.resources.connections import authorization, oauth
    from a13n_service.resources.connections import service as connections

    service = connection_http
    started, release, joined = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original_wait, original_exchange = authorization.wait_for, oauth.exchange_code

    async def observe_join(*args, **kwargs):
        joined.set()
        await original_wait(*args, **kwargs)

    async def gated_exchange(*args, **kwargs):
        started.set()
        await release.wait()
        if completion == "invalid_grant":
            raise OAuthError("invalid_grant")
        return await original_exchange(*args, **kwargs)

    async with (
        remote(oauth=True) as server,
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=service.app), base_url="https://service.test") as other,
    ):
        created = await create(service, {"config": {"url": server.url + "/mcp"}, "auth": "oauth"})
        ready = await authorized(service, server, created)
        redirect = await post(
            service, f"/connections/{ready['id']}/authorize", {"return_url": RETURN_URL}, **{"If-Match": etag(ready)}
        )
        version = (await view(service, ready["id"]))["version"]
        if completion == "legacy":
            original_audit = connections.audit_row

            def legacy_authorization_audit(session, actor, row, action, details=None):
                if action == "authorization.complete":
                    details = None
                original_audit(session, actor, row, action, details)

            monkeypatch.setattr(connections, "audit_row", legacy_authorization_audit)
        state, code = server.grant(redirect["redirect_url"])
        params = {"state": state, "code": code, "iss": server.url}
        cookie_name = f"a13n_flow_{ready['id']}"
        first_cookie = f"{cookie_name}={service.client.cookies[cookie_name]}"
        monkeypatch.setattr(oauth, "exchange_code", gated_exchange)
        monkeypatch.setattr(authorization, "wait_for", observe_join)
        async with asyncio.TaskGroup() as tasks:
            first = tasks.create_task(service.client.get(CALLBACK_PATH, params=params))
            await asyncio.wait_for(started.wait(), timeout=3)
            missing = await other.get(CALLBACK_PATH, params=params)
            assert parse_qs(urlsplit(missing.headers["location"]).query)["error"] == ["browser_mismatch"]
            async with transaction(service.runtime.storage) as session:
                locked = await session.get_one(ConnectionRow, ready["id"])
                locked.authorization_expires_at = await now(session) - timedelta(seconds=1)
            expired = await service.client.get(CALLBACK_PATH, params=params)
            assert parse_qs(urlsplit(expired.headers["location"]).query)["error"] == ["authorization_expired"]
            async with transaction(service.runtime.storage) as session:
                locked = await session.get_one(ConnectionRow, ready["id"])
                locked.authorization_expires_at = await now(session) + timedelta(seconds=60)
            # Reuse the initiating browser cookie; callback responses may clear it from the jar.
            duplicate = tasks.create_task(
                service.client.get(CALLBACK_PATH, params=params, headers={"cookie": first_cookie})
            )
            await asyncio.wait_for(joined.wait(), timeout=3)
            if completion == "superseded":
                await patch(service, await view(service, ready["id"]), {"auth": "none"})
            release.set()
        first_outcome = parse_qs(urlsplit(first.result().headers["location"]).query)
        joined_outcome = parse_qs(urlsplit(duplicate.result().headers["location"]).query)
        assert joined_outcome["status"] == ["ready"]
        match completion:
            case "superseded":
                assert first_outcome["error"] == ["superseded"]
                assert joined_outcome["error"] == ["not_completed"]
            case "invalid_grant":
                assert first_outcome["error"] == joined_outcome["error"] == ["invalid_grant"]
            case _:
                assert "error" not in first_outcome and "error" not in joined_outcome
        stored = await view(service, ready["id"])
        assert stored["status"] == "ready"
        assert stored["version"] == version + (completion != "invalid_grant")

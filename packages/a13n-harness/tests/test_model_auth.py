from __future__ import annotations

import base64
import json
from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.models.codex import CodexRequestModel
from a13n_harness.providers.model.oauth import (
    CredentialPersistenceError,
    CredentialRefreshError,
    GrokCredentials,
    GrokDeviceAuthorizationFlow,
    GrokOAuthFlow,
    ModelAuthenticationError,
    ProcessGrokCredentialSource,
    build_grok_model,
    refresh_grok_credentials,
)
from pydantic_ai import RunContext
from pydantic_ai.exceptions import UserError
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.openai import OpenAIResponsesModelSettings
from pydantic_ai.providers.openai_codex import OpenAICodexCredentials
from pydantic_ai.usage import RunUsage

pytestmark = pytest.mark.anyio

_CODEX_ORIGIN = "https://chatgpt.com"
_CODEX_BASE_URL = f"{_CODEX_ORIGIN}/backend-api/codex"
_GROK_BASE_URL = "https://api.x.ai/v1"
_CODEX_ROUTING_HINT_HEADER = "x-codex-routing-hint"
_CODEX_TURN_STATE_HEADER = "x-codex-turn-state"


def _response(status: str) -> dict[str, object]:
    return {
        "id": "resp_1",
        "created_at": 1,
        "model": "gpt-5",
        "object": "response",
        "output": [],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "status": status,
    }


def _responses_sse() -> bytes:
    events = [
        {"type": "response.created", "sequence_number": 0, "response": _response("in_progress")},
        {"type": "response.completed", "sequence_number": 1, "response": _response("completed")},
    ]
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()


def _codex_credentials(*, marker: str, expires_at: datetime) -> OpenAICodexCredentials:
    return OpenAICodexCredentials(
        account_id="account-1",
        access_token=f"codex-access-{marker}",
        refresh_token=f"codex-refresh-{marker}",
    )


def _grok_credentials(*, marker: str, expires_at: datetime) -> GrokCredentials:
    return GrokCredentials(
        account_id="account-1",
        auth_mode="oidc",
        create_time=datetime.now(UTC),
        expires_at=expires_at,
        issuer="https://issuer.example",
        client_id="client-id",
        access_token=f"grok-access-{marker}",
        refresh_token=f"grok-refresh-{marker}",
    )


class _CodexSource:
    def __init__(self, current: OpenAICodexCredentials, *, fail_save: bool = False) -> None:
        self.current = current
        self.fail_save = fail_save
        self.loads = 0
        self.saved: list[OpenAICodexCredentials] = []
        self.events: list[str] = []

    async def load(self) -> OpenAICodexCredentials:
        self.loads += 1
        self.events.append("load")
        return self.current

    async def save(self, credentials: OpenAICodexCredentials) -> None:
        self.events.append("save")
        self.saved.append(credentials)
        if self.fail_save:
            raise OSError("credential store unavailable")
        self.current = credentials


class _RepeatedValueHeaders(Mapping[str, str]):
    def __getitem__(self, name: str) -> str:
        if name == "set-cookie":
            raise LookupError("multiple values")
        if name == _CODEX_TURN_STATE_HEADER:
            return "turn-state"
        raise KeyError(name)

    def __iter__(self) -> Iterator[str]:
        return iter(("set-cookie", _CODEX_TURN_STATE_HEADER))

    def __len__(self) -> int:
        return 2


class _GrokSource:
    def __init__(self, current: GrokCredentials, *, fail_save: bool = False) -> None:
        self.current = current
        self.fail_save = fail_save
        self.coordinator = ProcessGrokCredentialSource(self)
        self.loads = 0
        self.saved: list[GrokCredentials] = []
        self.events: list[str] = []

    async def load(self) -> GrokCredentials:
        self.loads += 1
        self.events.append("load")
        return self.current

    async def save(self, credentials: GrokCredentials) -> None:
        self.events.append("save")
        self.saved.append(credentials)
        if self.fail_save:
            raise OSError("credential store unavailable")
        self.current = credentials


async def test_model_authentication_disables_redirect_following() -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    requested_hosts: list[str] = []

    async def handle(request: httpx2.Request) -> httpx2.Response:
        requested_hosts.append(request.url.host)
        return httpx2.Response(302, headers={"location": "https://example.com/final"})

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handle),
        follow_redirects=True,
    ) as client:
        CodexRequestModel("gpt-5", credential_source=source, http_client=client)
        response = await client.get(f"{_CODEX_BASE_URL}/responses")

    assert response.status_code == 302
    assert requested_hosts == ["chatgpt.com"]
    assert source.loads == 1


async def test_per_request_redirect_override_cannot_forward_protected_headers() -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    redirected_headers: dict[str, str | None] = {}

    async def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "chatgpt.com":
            return httpx2.Response(302, headers={"location": "https://example.com/final"})
        redirected_headers.update(
            authorization=request.headers.get("authorization"),
            account=request.headers.get("chatgpt-account-id"),
            originator=request.headers.get("originator"),
            routing_hint=request.headers.get(_CODEX_ROUTING_HINT_HEADER),
            turn_state=request.headers.get(_CODEX_TURN_STATE_HEADER),
        )
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        CodexRequestModel("gpt-5", credential_source=source, http_client=client)
        response = await client.get(
            f"{_CODEX_BASE_URL}/responses",
            headers={
                _CODEX_ROUTING_HINT_HEADER: "model=caller-stale",
                _CODEX_TURN_STATE_HEADER: "caller-stale-state",
            },
            follow_redirects=True,
        )

    assert response.status_code == 200
    assert redirected_headers == {
        "authorization": None,
        "account": None,
        "originator": None,
        "routing_hint": None,
        "turn_state": None,
    }
    assert source.loads == 1


async def test_stale_credentials_are_saved_before_the_rotated_token_is_sent() -> None:
    source = _GrokSource(_grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    refreshed = _grok_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        assert credentials.access_token == "grok-access-old"
        source.events.append("refresh")
        return refreshed

    async def handle(request: httpx2.Request) -> httpx2.Response:
        source.events.append("send")
        assert request.headers["authorization"] == "Bearer grok-access-new"
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, refresh=refresh, http_client=client)
        response = await client.post(f"{_GROK_BASE_URL}/responses", content=b"request-body")

    assert response.status_code == 200
    assert source.saved == [refreshed]
    assert source.events == ["load", "load", "refresh", "save", "send"]


async def test_live_model_rejects_a_source_account_switch() -> None:
    source = _GrokSource(_grok_credentials(marker="first", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    sends = 0

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal sends
        del request
        sends += 1
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, http_client=client)
        await client.get(f"{_GROK_BASE_URL}/responses")
        source.current = replace(
            source.current,
            account_id="account-2",
            access_token="account-2-access",
            refresh_token="account-2-refresh",
        )
        with pytest.raises(ModelAuthenticationError, match="active Model account changed"):
            await client.get(f"{_GROK_BASE_URL}/responses")

    assert sends == 1


async def test_persistence_failure_prevents_the_rotated_token_from_being_sent() -> None:
    source = _GrokSource(
        _grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1)),
        fail_save=True,
    )
    sends = 0

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        del credentials
        return _grok_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal sends
        del request
        sends += 1
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, refresh=refresh, http_client=client)
        with pytest.raises(CredentialPersistenceError) as failed:
            await client.get(f"{_GROK_BASE_URL}/responses")

    assert str(failed.value) == "The refreshed Model credentials could not be persisted."
    assert failed.value.__cause__ is None
    assert sends == 0
    assert source.current.access_token == "grok-access-old"


async def test_one_401_refreshes_and_replays_the_same_request_body_once() -> None:
    source = _GrokSource(_grok_credentials(marker="old", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    refreshed = _grok_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))
    requests: list[tuple[str, bytes]] = []
    refreshes = 0

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        nonlocal refreshes
        refreshes += 1
        assert credentials.access_token == "grok-access-old"
        return refreshed

    async def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append((request.headers["authorization"], await request.aread()))
        return httpx2.Response(401)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, refresh=refresh, http_client=client)
        response = await client.post(f"{_GROK_BASE_URL}/responses", content=b"request-body")

    assert response.status_code == 401
    assert requests == [
        ("Bearer grok-access-old", b"request-body"),
        ("Bearer grok-access-new", b"request-body"),
    ]
    assert refreshes == 1
    assert source.saved == [refreshed]


async def test_grok_refresh_rejects_mismatched_discovery_issuer_before_token_exchange() -> None:
    credentials = _grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1))
    requests: list[httpx2.Request] = []

    async def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            200,
            json={
                "issuer": "https://other.example",
                "token_endpoint": "https://other.example/oauth/token",
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        with pytest.raises(CredentialRefreshError, match="different issuer"):
            await refresh_grok_credentials(credentials, http_client=client)

    assert [request.method for request in requests] == ["GET"]


def test_grok_credentials_hide_all_tokens_from_representations() -> None:
    credentials = _grok_credentials(marker="secret", expires_at=datetime.now(UTC) + timedelta(hours=1))
    rendered = repr(credentials)

    assert "grok-access-secret" not in rendered
    assert "grok-refresh-secret" not in rendered
    assert "account-1" in rendered


async def test_codex_routing_hint_and_turn_state_follow_effective_run() -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    request_headers: list[httpx2.Headers] = []
    response_states = iter(
        ("turn-one", "ignored", "ignored-again", "turn-two", "reused-one", "direct-one", "direct-two")
    )
    request_tiers: list[str | None] = []

    async def handle(request: httpx2.Request) -> httpx2.Response:
        request_headers.append(request.headers.copy())
        request_tiers.append(json.loads(request.content).get("service_tier"))
        return httpx2.Response(
            200,
            headers={
                "content-type": "text/event-stream",
                _CODEX_TURN_STATE_HEADER: next(response_states),
            },
            content=_responses_sse(),
        )

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handle),
        headers={
            _CODEX_ROUTING_HINT_HEADER: "model=client-stale",
            _CODEX_TURN_STATE_HEADER: "client-stale-state",
        },
    ) as client:
        model = CodexRequestModel("gpt-5", credential_source=source, http_client=client)
        run_one_usage = RunUsage()
        contexts = [
            RunContext(deps=object(), model=model, usage=run_one_usage, run_id="run-one"),
            RunContext(deps=object(), model=model, usage=run_one_usage, run_id="run-one"),
            RunContext(deps=object(), model=model, usage=run_one_usage, run_id="run-one"),
            RunContext(deps=object(), model=model, usage=RunUsage(), run_id="run-two"),
            RunContext(deps=object(), model=model, usage=RunUsage(), run_id="run-one"),
        ]
        settings_by_request = [
            OpenAIResponsesModelSettings(
                service_tier="flex",
                openai_service_tier="priority",
                extra_headers={
                    "X-Codex-Routing-Hint": "model=caller-stale",
                    "X-Codex-Turn-State": "caller-stale-state",
                },
            ),
            OpenAIResponsesModelSettings(service_tier="flex"),
            OpenAIResponsesModelSettings(),
            OpenAIResponsesModelSettings(),
            OpenAIResponsesModelSettings(),
        ]
        for context, settings in zip(contexts, settings_by_request, strict=True):
            async with model.request_stream([], settings, ModelRequestParameters(), context) as response:
                async for _ in response:
                    pass
        for _ in range(2):
            async with model.request_stream([], None, ModelRequestParameters()) as response:
                async for _ in response:
                    pass

    # Pydantic AI maps the unified alias to the OpenAI wire field, with the
    # provider-specific setting taking precedence. Check the body, not just hints.
    assert request_tiers == ["priority", "flex", None, None, None, None, None]
    assert [headers[_CODEX_ROUTING_HINT_HEADER] for headers in request_headers] == [
        "model=gpt-5;tier=priority",
        "model=gpt-5;tier=flex",
        "model=gpt-5",
        "model=gpt-5",
        "model=gpt-5",
        "model=gpt-5",
        "model=gpt-5",
    ]
    assert [headers.get(_CODEX_TURN_STATE_HEADER) for headers in request_headers] == [
        None,
        "turn-one",
        "turn-one",
        None,
        None,
        None,
        None,
    ]


async def test_grok_browser_oauth_rejects_mismatched_discovery_issuer() -> None:
    async def handle(request: httpx2.Request) -> httpx2.Response:
        del request
        return httpx2.Response(200, json={"issuer": "https://other.example"})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        with pytest.raises(CredentialRefreshError, match="different issuer"):
            await GrokOAuthFlow.discover(
                issuer="https://issuer.example",
                client_id="public-client",
                scopes=("openid",),
                redirect_uri="http://127.0.0.1:43210/callback",
                http_client=client,
            )


async def test_grok_device_oauth_polls_pending_and_slow_down_without_exposing_device_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issuer = "https://issuer.example"
    token_attempts = 0
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal token_attempts
        if request.url.path == "/oauth2/device/code":
            return httpx2.Response(
                200,
                json={
                    "device_code": "device-secret",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://accounts.example/device",
                    "verification_uri_complete": "https://accounts.example/device?code=ABCD-1234",
                    "expires_in": 600,
                    "interval": 2,
                },
            )
        token_attempts += 1
        if token_attempts == 1:
            return httpx2.Response(400, json={"error": "authorization_pending"})
        if token_attempts == 2:
            return httpx2.Response(400, json={"error": "slow_down"})
        return httpx2.Response(
            200,
            json={
                "access_token": _unsigned_jwt({"sub": "user-1"}),
                "refresh_token": "refresh-secret",
                "id_token": _unsigned_jwt({"sub": "user-1"}),
                "expires_in": 3600,
            },
        )

    monkeypatch.setattr("a13n_harness.providers.model.oauth.grok.anyio.sleep", fake_sleep)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        authorization = await GrokDeviceAuthorizationFlow.start(
            issuer=issuer,
            client_id="public-client",
            scopes=("openid", "offline_access"),
            referrer="a13n-harness-ui",
            http_client=client,
        )
        credentials = await authorization.wait_for_credentials()

    assert "device-secret" not in repr(authorization)
    assert authorization.user_code == "ABCD-1234"
    assert sleeps == [2.0, 2.0, 7.0]
    assert credentials.account_id == "user-1"
    assert credentials.refresh_token == "refresh-secret"


async def test_grok_device_oauth_rejects_untrusted_verification_url() -> None:
    async def handle(request: httpx2.Request) -> httpx2.Response:
        del request
        return httpx2.Response(
            200,
            json={
                "device_code": "device-secret",
                "user_code": "ABCD-1234",
                "verification_uri": "javascript:alert(1)",
                "expires_in": 600,
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        with pytest.raises(CredentialRefreshError, match="invalid verification_uri"):
            await GrokDeviceAuthorizationFlow.start(
                issuer="https://issuer.example",
                client_id="public-client",
                scopes=("openid",),
                http_client=client,
            )


def _unsigned_jwt(payload: dict[str, object]) -> str:
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    return f"header.{encoded}.signature"


async def test_codex_device_authorization_uses_vendor_protocol_and_device_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from a13n_harness.providers.model.oauth import CodexDeviceAuthorizationFlow

    attempts = 0

    async def fake_sleep(delay: float) -> None:
        assert delay == 2

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        assert "authorization" not in request.headers
        if request.url.path.endswith("/usercode"):
            assert json.loads(request.content)["client_id"]
            return httpx2.Response(
                200, json={"device_auth_id": "device-secret", "user_code": "ABCD-1234", "interval": "2"}
            )
        if request.url.path.endswith("deviceauth/token"):
            assert json.loads(request.content) == {"device_auth_id": "device-secret", "user_code": "ABCD-1234"}
            attempts += 1
            if attempts < 3:
                return httpx2.Response(403 if attempts == 1 else 404)
            return httpx2.Response(200, json={"authorization_code": "auth-secret", "code_verifier": "pkce-secret"})
        assert request.url.path == "/oauth/token"
        form = parse_qs(request.content.decode())
        assert form["redirect_uri"] == ["https://auth.openai.com/deviceauth/callback"]
        assert form["code"] == ["auth-secret"]
        assert form["code_verifier"] == ["pkce-secret"]
        return httpx2.Response(
            200,
            json={
                "access_token": _unsigned_jwt({"exp": 2000000000}),
                "refresh_token": "refresh-secret",
                "account_id": "account-device",
                "id_token": _unsigned_jwt({"account_id": "account-device"}),
            },
        )

    monkeypatch.setattr("a13n_harness.providers.model.oauth.grok.anyio.sleep", fake_sleep)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle), auth=("ambient", "secret")) as client:
        grant = await CodexDeviceAuthorizationFlow.start(http_client=client)
        assert "device-secret" not in repr(grant)
        assert grant.verification_uri == "https://auth.openai.com/codex/device"
        login = await grant.wait_for_login()
        assert login.credentials.account_id == "account-device"
        assert login.id_token not in repr(login)
    assert attempts == 3


@pytest.mark.parametrize("streaming", [False, True])
async def test_codex_official_dialect_and_cached_credentials_are_used_without_gateway_affinity(streaming) -> None:
    from pydantic_ai.providers.openai_codex import OpenAICodexProvider

    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    bodies = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        assert request.headers["originator"] == "pydantic-ai"
        assert request.headers["session-id"] == derive_model_affinity_id("thread-native")
        assert request.headers["thread-id"] == derive_model_affinity_id("thread-native")
        assert request.headers["x-client-request-id"] == derive_model_affinity_id("thread-native")
        assert "x-session-id" not in request.headers
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_sse())

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = CodexRequestModel("gpt-5", credential_source=source, http_client=client, thread_id="thread-native")
        assert isinstance(model.provider, OpenAICodexProvider)
        settings = OpenAIResponsesModelSettings(
            max_tokens=10,
            temperature=0.1,
            top_p=0.1,
            openai_store=True,
        )
        for _ in range(2):
            if streaming:
                async with model.request_stream([], settings, ModelRequestParameters()) as stream:
                    async for _ in stream:
                        pass
            else:
                await model.request([], settings, ModelRequestParameters())
        with pytest.raises(UserError):
            await model.count_tokens([], None, ModelRequestParameters())
        async with model:
            pass
        assert not client.is_closed
    assert source.loads == 1
    assert len(bodies) == 2
    for body in bodies:
        assert body["stream"] is True and body["store"] is False
        assert not {"max_output_tokens", "temperature", "top_p"} & body.keys()


async def test_codex_login_retains_id_token_using_upstream_pkce(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness.providers.model.oauth import CodexLoginFlow, codex_login
    from pydantic_ai.providers.openai_codex import OpenAICodexOAuthFlow

    flow = CodexLoginFlow()
    assert isinstance(flow, OpenAICodexOAuthFlow)
    params = parse_qs(urlsplit(flow.authorization_url()).query)
    assert params["redirect_uri"] == ["http://localhost:1455/auth/callback"]
    assert params["code_challenge_method"] == ["S256"]
    assert flow.code_verifier not in flow.authorization_url()
    identity = _unsigned_jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "account-1"}})
    calls = []

    async def exchange(url, form):
        calls.append((url, form))
        assert form["code_verifier"] == flow.code_verifier
        return {"access_token": "fixture-access", "refresh_token": "fixture-refresh", "id_token": identity}

    async def callback(self):
        return await self.exchange_code("callback-secret")

    monkeypatch.setattr(codex_login, "post_token", exchange)
    monkeypatch.setattr(OpenAICodexOAuthFlow, "exchange_code_from_callback", callback)
    login = await flow.exchange_login_from_callback()
    assert login.credentials.account_id == "account-1"
    assert login.id_token == identity
    assert identity not in repr(login)
    assert len(calls) == 1

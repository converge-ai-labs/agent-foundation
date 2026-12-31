from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx2
import jwt
import pytest
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.models import codex as model_auth_runtime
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
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic_ai import RunContext
from pydantic_ai.exceptions import UserError
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.openai import OpenAIResponsesModelSettings
from pydantic_ai.providers.openai_codex import OpenAICodexCredentials
from pydantic_ai.settings import ModelSettings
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


async def test_refresh_adopts_a_newer_same_account_source_value() -> None:
    old = _grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1))
    sibling = _grok_credentials(marker="sibling", expires_at=datetime.now(UTC) + timedelta(hours=1))

    class SequencedSource(_GrokSource):
        async def load(self) -> GrokCredentials:
            credentials = old if self.loads == 0 else sibling
            self.current = credentials
            return await super().load()

    source = SequencedSource(old)
    refreshes = 0

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        nonlocal refreshes
        del credentials
        refreshes += 1
        return _grok_credentials(marker="callback", expires_at=datetime.now(UTC) + timedelta(hours=1))

    async def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["authorization"] == "Bearer grok-access-sibling"
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model(
            "gpt-5",
            credential_source=source.coordinator,
            refresh=refresh,
            refresh_window=timedelta(hours=2),
            http_client=client,
        )
        response = await client.get(f"{_GROK_BASE_URL}/responses")

    assert response.status_code == 200
    assert refreshes == 0
    assert source.saved == []
    assert source.loads == 2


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


async def test_later_request_requires_a_new_grant_after_uncertain_refresh() -> None:
    source = _GrokSource(_grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    refreshes = 0
    sends = 0

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        nonlocal refreshes
        del credentials
        refreshes += 1
        if refreshes == 1:
            raise CredentialRefreshError("grok", "Refresh response was lost.")
        return _grok_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal sends
        sends += 1
        assert request.headers["authorization"] == "Bearer grok-access-new"
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, refresh=refresh, http_client=client)
        with pytest.raises(CredentialRefreshError):
            await client.get(f"{_GROK_BASE_URL}/responses")
        with pytest.raises(ModelAuthenticationError, match="unknown"):
            await client.get(f"{_GROK_BASE_URL}/responses")
        source.current = _grok_credentials(marker="new-grant", expires_at=datetime.now(UTC) - timedelta(minutes=1))
        response = await client.get(f"{_GROK_BASE_URL}/responses")

    assert response.status_code == 200
    assert refreshes == 2
    assert sends == 1


async def test_concurrent_stale_requests_block_old_grant_until_reauthentication() -> None:
    source = _GrokSource(_grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    refreshes = 0
    failures: list[ModelAuthenticationError] = []
    refreshing, release = anyio.Event(), anyio.Event()

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        nonlocal refreshes
        del credentials
        refreshes += 1
        if refreshes == 1:
            refreshing.set()
            await release.wait()
            raise CredentialRefreshError("grok", "Refresh response was lost.")
        return _grok_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))

    async def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["authorization"] == "Bearer grok-access-new"
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, refresh=refresh, http_client=client)

        async def send() -> None:
            try:
                await client.get(f"{_GROK_BASE_URL}/responses")
            except ModelAuthenticationError as exc:
                failures.append(exc)

        with anyio.fail_after(5):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(send)
                await refreshing.wait()
                for _ in range(4):
                    tasks.start_soon(send)
                await anyio.wait_all_tasks_blocked()
                assert refreshes == 1
                release.set()

        assert refreshes == 1
        with pytest.raises(ModelAuthenticationError, match="unknown"):
            await client.get(f"{_GROK_BASE_URL}/responses")
        source.current = _grok_credentials(marker="new-grant", expires_at=datetime.now(UTC) - timedelta(minutes=1))
        recovered = await client.get(f"{_GROK_BASE_URL}/responses")

    assert recovered.status_code == 200
    assert refreshes == 2
    assert len(failures) == 5


async def test_invalid_refreshed_credentials_are_not_saved_or_sent() -> None:
    source = _GrokSource(_grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    sends = 0

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        return GrokCredentials(
            account_id=credentials.account_id,
            access_token="new-access",
            refresh_token="new-refresh",
        )

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal sends
        del request
        sends += 1
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, refresh=refresh, http_client=client)
        with pytest.raises(CredentialRefreshError):
            await client.get(f"{_GROK_BASE_URL}/responses")

    assert source.saved == []
    assert sends == 0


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


async def test_grok_refresh_bypasses_model_auth_when_oidc_uses_model_origin() -> None:
    credentials = GrokCredentials(
        account_id="account-1",
        auth_mode="oidc",
        create_time=datetime.now(UTC) - timedelta(hours=1),
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
        issuer="https://api.x.ai",
        client_id="client-id",
        access_token="grok-access-old",
        refresh_token="grok-refresh-old",
    )
    source = _GrokSource(credentials)
    events: list[str] = []

    async def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/.well-known/openid-configuration":
            assert request.headers.get("authorization") is None
            events.append("discovery")
            return httpx2.Response(
                200,
                json={
                    "issuer": "https://api.x.ai",
                    "token_endpoint": "https://api.x.ai/oauth/token",
                },
            )
        if request.url.path == "/oauth/token":
            assert request.headers.get("authorization") is None
            events.append("token")
            return httpx2.Response(
                200,
                json={
                    "access_token": "grok-access-new",
                    "refresh_token": "grok-refresh-new",
                    "expires_in": 3600,
                },
            )
        events.append("model")
        assert request.headers["authorization"] == "Bearer grok-access-new"
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("grok-code", credential_source=source.coordinator, http_client=client)
        with anyio.fail_after(1):
            response = await client.get(f"{_GROK_BASE_URL}/models")

    assert response.status_code == 200
    assert events == ["discovery", "token", "model"]
    assert len(source.saved) == 1
    assert source.saved[0].access_token == "grok-access-new"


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


async def test_concurrent_401s_block_old_grant_until_reauthentication() -> None:
    source = _GrokSource(_grok_credentials(marker="old", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    refreshes = 0
    initial_requests = 0
    all_started = anyio.Event()
    request_lock = anyio.Lock()
    failures: list[ModelAuthenticationError] = []

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        nonlocal refreshes
        del credentials
        refreshes += 1
        if refreshes == 1:
            raise CredentialRefreshError("grok", "Refresh response was lost.")
        return _grok_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))

    async def handle(request: httpx2.Request) -> httpx2.Response:
        nonlocal initial_requests
        if request.headers["authorization"] == "Bearer grok-access-new":
            return httpx2.Response(200)
        async with request_lock:
            initial_requests += 1
            if initial_requests == 5:
                all_started.set()
        await all_started.wait()
        return httpx2.Response(401)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("gpt-5", credential_source=source.coordinator, refresh=refresh, http_client=client)

        async def send() -> None:
            try:
                await client.get(f"{_GROK_BASE_URL}/responses")
            except ModelAuthenticationError as exc:
                failures.append(exc)

        async with anyio.create_task_group() as tasks:
            for _ in range(5):
                tasks.start_soon(send)

        assert refreshes == 1
        with pytest.raises(ModelAuthenticationError, match="unknown"):
            await client.get(f"{_GROK_BASE_URL}/responses")
        source.current = _grok_credentials(marker="new-grant", expires_at=datetime.now(UTC) - timedelta(minutes=1))
        recovered = await client.get(f"{_GROK_BASE_URL}/responses")

    assert recovered.status_code == 200
    assert refreshes == 2
    assert initial_requests == 5
    assert len(failures) == 5
    assert all(isinstance(error, ModelAuthenticationError) for error in failures)


async def test_concurrent_stale_requests_share_one_process_local_refresh() -> None:
    source = _GrokSource(_grok_credentials(marker="old", expires_at=datetime.now(UTC) - timedelta(minutes=1)))
    refreshed = _grok_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))
    refreshes = 0
    authorizations: list[str] = []
    refreshing, release = anyio.Event(), anyio.Event()

    async def refresh(credentials: GrokCredentials) -> GrokCredentials:
        nonlocal refreshes
        assert credentials.access_token == "grok-access-old"
        refreshes += 1
        refreshing.set()
        await release.wait()
        return refreshed

    async def handle(request: httpx2.Request) -> httpx2.Response:
        authorizations.append(request.headers["authorization"])
        return httpx2.Response(200)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        build_grok_model("grok-code", credential_source=source.coordinator, refresh=refresh, http_client=client)

        async def send() -> None:
            response = await client.get(f"{_GROK_BASE_URL}/models")
            assert response.status_code == 200

        with anyio.fail_after(5):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(send)
                await refreshing.wait()
                for _ in range(7):
                    tasks.start_soon(send)
                await anyio.wait_all_tasks_blocked()
                assert refreshes == 1
                assert not authorizations
                release.set()

    assert refreshes == 1
    assert source.saved == [refreshed]
    assert authorizations == ["Bearer grok-access-new"] * 8


async def test_caller_owned_client_stays_open_after_model_lifecycle() -> None:
    source = _GrokSource(_grok_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    client = httpx2.AsyncClient()
    try:
        model = build_grok_model("grok-code", credential_source=source.coordinator, http_client=client)
        assert model.provider is not None
        assert model.provider.name == "grok"
        async with model:
            pass
        assert client.is_closed is False
    finally:
        await client.aclose()


async def test_builder_rejects_a_client_that_already_has_authentication() -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))

    async with httpx2.AsyncClient(auth=httpx2.BasicAuth("name", "secret")) as client:
        with pytest.raises(UserError, match="already has auth configured"):
            CodexRequestModel("gpt-5", credential_source=source, http_client=client)


def test_grok_credentials_hide_all_tokens_from_representations() -> None:
    credentials = _grok_credentials(marker="secret", expires_at=datetime.now(UTC) + timedelta(hours=1))
    rendered = repr(credentials)

    assert "grok-access-secret" not in rendered
    assert "grok-refresh-secret" not in rendered
    assert "account-1" in rendered


def test_codex_turn_state_capture_skips_unrelated_repeated_headers() -> None:
    state = model_auth_runtime._CodexTurnState()

    state.capture(_RepeatedValueHeaders())

    assert state.value == "turn-state"


@pytest.mark.parametrize("observer_fails", [False, True])
async def test_codex_response_observer_runs_before_stream_without_replay(observer_fails: bool) -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    requests = []
    observations = []

    async def observe(headers: Mapping[str, str]) -> None:
        observations.append(headers["x-codex-primary-used-percent"])
        if observer_fails:
            raise OSError("snapshot publication failed")

    async def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream", "x-codex-primary-used-percent": "42"},
            content=_responses_sse(),
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = CodexRequestModel("gpt-5", credential_source=source, http_client=client, response_headers=observe)
        async with model.request_stream([], None, ModelRequestParameters()) as response:
            assert observations == ["42"]
            async for _ in response:
                pass
    assert len(requests) == 1


@pytest.mark.parametrize(
    "url, observed",
    [
        ("https://chatgpt.com/backend-api/codex/responses", True),
        ("https://chatgpt.com:443/backend-api/codex/responses", True),
        ("http://chatgpt.com/backend-api/codex/responses", False),
        ("https://chatgpt.com:8443/backend-api/codex/responses", False),
        ("https://example.com/responses", False),
    ],
)
async def test_codex_error_response_observer_is_origin_scoped(url: str, observed: bool) -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    observations = []

    async def observe(headers: Mapping[str, str]) -> None:
        observations.append(headers["x-codex-primary-used-percent"])

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(
            lambda request: httpx2.Response(429, headers={"x-codex-primary-used-percent": "100"}),
        )
    ) as client:
        CodexRequestModel("gpt-5", credential_source=source, http_client=client, response_headers=observe)
        response = await client.get(url)
        assert response.status_code == 429
    assert observations == (["100"] if observed else [])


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


async def test_codex_turn_state_ignores_401_and_captures_successful_replay() -> None:
    source = _CodexSource(_codex_credentials(marker="old", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    refreshed = _codex_credentials(marker="new", expires_at=datetime.now(UTC) + timedelta(hours=1))
    request_headers: list[httpx2.Headers] = []

    async def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/oauth/token":
            return httpx2.Response(
                200,
                json={
                    "access_token": refreshed.access_token,
                    "refresh_token": refreshed.refresh_token,
                    "account_id": refreshed.account_id,
                },
            )
        request_headers.append(request.headers.copy())
        if len(request_headers) == 1:
            return httpx2.Response(401, headers={_CODEX_TURN_STATE_HEADER: "unauthorized-state"})
        state = "valid-state" if len(request_headers) == 2 else "ignored-state"
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream", _CODEX_TURN_STATE_HEADER: state},
            content=_responses_sse(),
        )

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handle),
        headers={_CODEX_TURN_STATE_HEADER: "client-stale-state"},
    ) as client:
        model = CodexRequestModel(
            "gpt-5",
            credential_source=source,
            http_client=client,
        )
        usage = RunUsage()
        context = RunContext(deps=object(), model=model, usage=usage, run_id="run-one")
        settings = OpenAIResponsesModelSettings(extra_headers={_CODEX_TURN_STATE_HEADER: "request-stale-state"})
        for _ in range(2):
            async with model.request_stream([], settings, ModelRequestParameters(), context) as response:
                async for _ in response:
                    pass

    assert [headers["authorization"] for headers in request_headers] == [
        "Bearer codex-access-old",
        "Bearer codex-access-new",
        "Bearer codex-access-new",
    ]
    assert [headers[_CODEX_ROUTING_HINT_HEADER] for headers in request_headers] == ["model=gpt-5"] * 3
    assert [headers.get(_CODEX_TURN_STATE_HEADER) for headers in request_headers] == [
        None,
        None,
        "valid-state",
    ]
    assert source.saved == [refreshed]


async def test_codex_turn_state_is_isolated_between_concurrent_runs() -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    first_started = {"one": anyio.Event(), "two": anyio.Event()}
    seen: dict[tuple[str, str], httpx2.Headers] = {}

    async def handle(request: httpx2.Request) -> httpx2.Response:
        run = request.headers["x-test-run"]
        phase = request.headers["x-test-phase"]
        seen[(run, phase)] = request.headers.copy()
        if phase == "first":
            first_started[run].set()
            other = "two" if run == "one" else "one"
            await first_started[other].wait()
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream", _CODEX_TURN_STATE_HEADER: f"state-{run}"},
            content=_responses_sse(),
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = CodexRequestModel("gpt-5", credential_source=source, http_client=client)
        contexts = {
            run: RunContext(deps=object(), model=model, usage=RunUsage(), run_id=f"run-{run}") for run in ("one", "two")
        }

        async def consume(run: str, phase: str) -> None:
            settings = OpenAIResponsesModelSettings(extra_headers={"x-test-run": run, "x-test-phase": phase})
            async with model.request_stream([], settings, ModelRequestParameters(), contexts[run]) as response:
                async for _ in response:
                    pass

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(consume, "one", "first")
            tasks.start_soon(consume, "two", "first")
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(consume, "one", "continuation")
            tasks.start_soon(consume, "two", "continuation")

    assert seen[("one", "first")].get(_CODEX_TURN_STATE_HEADER) is None
    assert seen[("two", "first")].get(_CODEX_TURN_STATE_HEADER) is None
    assert seen[("one", "continuation")][_CODEX_TURN_STATE_HEADER] == "state-one"
    assert seen[("two", "continuation")][_CODEX_TURN_STATE_HEADER] == "state-two"
    assert all(headers[_CODEX_ROUTING_HINT_HEADER] == "model=gpt-5" for headers in seen.values())


async def test_grok_browser_oauth_discovers_endpoints_and_verifies_identity() -> None:
    issuer = "https://issuer.example"
    client_id = "public-client"
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    jwk["kid"] = "key-1"
    requests: list[httpx2.Request] = []
    flow: GrokOAuthFlow | None = None

    async def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx2.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/oauth2/token",
                    "jwks_uri": f"{issuer}/.well-known/jwks.json",
                    "id_token_signing_alg_values_supported": ["RS256"],
                },
            )
        if request.url.path == "/oauth2/token":
            assert flow is not None
            id_token = jwt.encode(
                {
                    "iss": issuer,
                    "aud": client_id,
                    "sub": "user-1",
                    "nonce": flow.nonce,
                    "exp": int((datetime.now(UTC) + timedelta(minutes=5)).timestamp()),
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "key-1"},
            )
            return httpx2.Response(
                200,
                json={
                    "access_token": "access-secret",
                    "refresh_token": "refresh-secret",
                    "id_token": id_token,
                    "expires_in": 3600,
                },
            )
        if request.url.path.endswith("/jwks.json"):
            return httpx2.Response(200, json={"keys": [jwk]})
        raise AssertionError(f"unexpected request: {request.url}")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        flow = await GrokOAuthFlow.discover(
            issuer=issuer,
            client_id=client_id,
            scopes=("openid", "offline_access"),
            redirect_uri="http://127.0.0.1:43210/callback",
            referrer="a13n-harness-ui",
            http_client=client,
        )
        query = parse_qs(urlsplit(flow.authorization_url()).query)
        credentials = await flow.exchange_code("authorization-code")

    assert query == {
        "response_type": ["code"],
        "client_id": [client_id],
        "redirect_uri": ["http://127.0.0.1:43210/callback"],
        "scope": ["openid offline_access"],
        "state": [flow.state],
        "nonce": [flow.nonce],
        "code_challenge": [flow.code_challenge],
        "code_challenge_method": ["S256"],
        "referrer": ["a13n-harness-ui"],
    }
    assert credentials.account_id == "user-1"
    assert credentials.access_token == "access-secret"
    assert credentials.refresh_token == "refresh-secret"
    token_form = parse_qs(requests[1].content.decode())
    assert token_form["code"] == ["authorization-code"]
    assert token_form["code_verifier"] == [flow.code_verifier]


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


async def test_grok_device_oauth_lifetime_starts_with_authorization_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0

    async def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path != "/oauth2/device/code":
            raise AssertionError("an expired device code must not be polled")
        return httpx2.Response(
            200,
            json={
                "device_code": "device-secret",
                "user_code": "ABCD-1234",
                "verification_uri": "https://accounts.example/device",
                "expires_in": 1,
            },
        )

    monkeypatch.setattr("a13n_harness.providers.model.oauth.grok.time.monotonic", lambda: now)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        authorization = await GrokDeviceAuthorizationFlow.start(
            issuer="https://issuer.example",
            client_id="public-client",
            scopes=("openid",),
            http_client=client,
        )
        now = 101.0
        with pytest.raises(CredentialRefreshError, match="Device authorization expired"):
            await authorization.wait_for_credentials()


async def test_grok_device_oauth_bounds_each_token_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_sleep(delay: float) -> None:
        del delay

    async def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/oauth2/device/code":
            return httpx2.Response(
                200,
                json={
                    "device_code": "device-secret",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://accounts.example/device",
                    "expires_in": 600,
                },
            )
        await anyio.Event().wait()
        raise AssertionError("unreachable")

    monkeypatch.setattr("a13n_harness.providers.model.oauth.grok.anyio.sleep", fake_sleep)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        authorization = await GrokDeviceAuthorizationFlow.start(
            issuer="https://issuer.example",
            client_id="public-client",
            scopes=("openid",),
            http_client=client,
        )
        authorization = replace(authorization, _expires_at=time.monotonic() + 0.01)
        with pytest.raises(CredentialRefreshError, match="Device authorization expired"):
            await authorization.wait_for_credentials()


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


async def test_codex_subscription_settings_use_bound_thread_not_gateway_header() -> None:
    original = ModelSettings(
        max_tokens=123,
        temperature=0.4,
        top_p=0.8,
        openai_store=True,
        openai_user="unsupported",
        extra_headers={
            "X-Session-ID": "thread-1",
            "Thread-ID": "explicit-thread",
            "X-Custom": "custom",
        },
    )

    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    async with httpx2.AsyncClient() as client:
        model = CodexRequestModel("gpt-5", credential_source=source, http_client=client, thread_id="bound-thread")
        settings = model._affinity_settings(original)

    assert settings["openai_store"] is True
    assert settings["max_tokens"] == original["max_tokens"]
    assert settings["temperature"] == original["temperature"]
    assert settings["top_p"] == original["top_p"]
    assert settings["openai_user"] == original["openai_user"]
    assert settings["extra_headers"] == {
        "X-Session-ID": "thread-1",
        "Thread-ID": "explicit-thread",
        "X-Custom": "custom",
        "session-id": derive_model_affinity_id("bound-thread"),
        "x-client-request-id": derive_model_affinity_id("bound-thread"),
    }
    assert original["openai_store"] is True
    assert original["extra_headers"] == {
        "X-Session-ID": "thread-1",
        "Thread-ID": "explicit-thread",
        "X-Custom": "custom",
    }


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


async def test_codex_device_unsupported_expiry_and_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness.providers.model.oauth import CodexDeviceAuthorizationFlow, DeviceAuthorizationError

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: httpx2.Response(404))) as client:
        with pytest.raises(DeviceAuthorizationError) as caught:
            await CodexDeviceAuthorizationFlow.start(http_client=client)
        assert caught.value.reason == "unsupported"
    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(
            lambda _: httpx2.Response(
                200, json={"device_auth_id": "private-device", "user_code": "ABC-123", "interval": 1}
            )
        )
    ) as client:
        grant = await CodexDeviceAuthorizationFlow.start(http_client=client)
        with pytest.raises(DeviceAuthorizationError) as caught:
            await replace(grant, _expires_at=time.monotonic() - 1).wait_for_login()
        assert caught.value.reason == "expired"
        with anyio.move_on_after(0.01) as scope:
            await grant.wait_for_login()
        assert scope.cancel_called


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
            with pytest.warns(UserWarning, match=r"^Sampling parameters \['temperature', 'top_p'\] are not supported"):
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


@pytest.mark.parametrize(
    ("mode", "extra_body"),
    [
        ("standard", None),
        ("pro", {"reasoning": {"mode": "pro"}}),
        ("standard", MappingProxyType({"reasoning": MappingProxyType({"mode": "pro", "summary": "detailed"})})),
    ],
)
async def test_codex_omits_reasoning_mode_from_the_request(mode, extra_body) -> None:
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    bodies = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_sse())

    settings = OpenAIResponsesModelSettings(openai_reasoning_mode=mode, openai_reasoning_effort="high")
    if extra_body is not None:
        settings["extra_body"] = extra_body
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = CodexRequestModel("gpt-5.6-sol", credential_source=source, http_client=client)
        await model.request([], settings, ModelRequestParameters())
    reasoning = bodies[0]["reasoning"]
    assert "mode" not in reasoning
    if extra_body is not None and "summary" in extra_body["reasoning"]:
        assert reasoning["summary"] == "detailed"
    else:
        assert reasoning["effort"] == "high"
    assert settings["openai_reasoning_mode"] == mode
    if extra_body is not None:
        assert extra_body["reasoning"]["mode"] == "pro"


async def test_codex_official_refresh_persistence_failure_keeps_rotated_memory() -> None:
    from pydantic_ai.providers.openai_codex import CredentialsPersistenceError, OpenAICodexProvider

    old = OpenAICodexCredentials(
        account_id="account-1",
        access_token=_unsigned_jwt({"exp": 1}),
        refresh_token="old-refresh",
    )
    new = OpenAICodexCredentials(
        account_id="account-1",
        access_token=_unsigned_jwt({"exp": 2000000000}),
        refresh_token="new-refresh",
    )
    source = _CodexSource(old, fail_save=True)
    requests = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request.url.path)
        if request.url.path == "/oauth/token":
            return httpx2.Response(200, json={"access_token": new.access_token, "refresh_token": new.refresh_token})
        assert request.headers["authorization"] == f"Bearer {new.access_token}"
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_sse())

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = CodexRequestModel("gpt-5", credential_source=source, http_client=client)
        with pytest.raises(CredentialsPersistenceError):
            await model.request([], None, ModelRequestParameters())
        assert isinstance(model.provider, OpenAICodexProvider)
        assert model.provider.credentials == new
        assert requests == ["/oauth/token"]
        await model.request([], None, ModelRequestParameters())
    assert source.current == old
    assert source.saved == [new]
    assert requests == ["/oauth/token", "/backend-api/codex/responses"]


@pytest.mark.parametrize("verify", ["true", "false"])
async def test_codex_owned_client_supports_nested_entry_and_reopening(monkeypatch, verify) -> None:
    import ssl

    monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", verify)
    source = _CodexSource(_codex_credentials(marker="current", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    model = CodexRequestModel("gpt-5", credential_source=source)
    assert model.provider is not None
    original = model.provider.client
    async with model:
        async with model:
            assert not original.is_closed()
        assert not original.is_closed()
    assert original.is_closed()
    assert model._client._transport._pool._ssl_context.verify_mode == (
        ssl.CERT_REQUIRED if verify == "true" else ssl.CERT_NONE
    )
    async with model:
        assert model.provider is not None
        reopened = model.provider.client
        assert model._client._transport._pool._ssl_context.verify_mode == (
            ssl.CERT_REQUIRED if verify == "true" else ssl.CERT_NONE
        )
        assert reopened is not original
        assert not reopened.is_closed()
    assert reopened.is_closed()
    assert source.loads == 0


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


@pytest.mark.parametrize("streaming", [False, True])
async def test_codex_host_review_headers_do_not_change_priority_routing(streaming) -> None:
    source = _CodexSource(_codex_credentials(marker="guardian", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    seen = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        seen.append(body)
        assert request.headers["x-openai-subagent"] == "guardian"
        assert request.headers["x-codex-guardian"] == "reviewer"
        assert request.headers["x-codex-routing-hint"] == "model=gpt-5.6-luna;tier=priority"
        assert body["service_tier"] == "priority"
        assert body["client_metadata"] == {"parent_response_id": "resp_parent", "x-openai-subagent": "guardian"}
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_sse())

    settings = OpenAIResponsesModelSettings(
        openai_service_tier="priority",
        extra_headers={"x-openai-subagent": "guardian", "x-codex-guardian": "reviewer"},
        extra_body={
            "service_tier": "priority",
            "client_metadata": {"parent_response_id": "resp_parent", "x-openai-subagent": "guardian"},
        },
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        model = CodexRequestModel("gpt-5.6-luna", credential_source=source, http_client=client)
        if streaming:
            async with model.request_stream([], settings, ModelRequestParameters()) as stream:
                async for _ in stream:
                    pass
        else:
            await model.request([], settings, ModelRequestParameters())
    assert len(seen) == 1
    assert settings["openai_service_tier"] == "priority"
    assert settings["extra_body"]["service_tier"] == "priority"


@pytest.mark.parametrize("streaming", [False, True])
async def test_codex_omits_auto_service_tier_without_mutating_inputs(streaming: bool) -> None:
    from a13n_harness.models.responses import ResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    source = _CodexSource(_codex_credentials(marker="auto-tier", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    codex_requests: list[tuple[dict[str, object], str]] = []

    def handle_codex(request: httpx2.Request) -> httpx2.Response:
        codex_requests.append((json.loads(request.content), request.headers[_CODEX_ROUTING_HINT_HEADER]))
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_sse())

    cases: list[tuple[dict[str, object], str | None, str]] = [
        ({"openai_service_tier": "auto"}, None, "model=gpt-6.3-astra"),
        ({"service_tier": "auto"}, None, "model=gpt-6.3-astra"),
        # Provider-specific ``auto`` must not fall back to a lower-precedence paid tier.
        ({"openai_service_tier": "auto", "service_tier": "priority"}, None, "model=gpt-6.3-astra"),
        ({"openai_service_tier": "default"}, "default", "model=gpt-6.3-astra;tier=default"),
        ({"service_tier": "default"}, "default", "model=gpt-6.3-astra;tier=default"),
        ({"openai_service_tier": "default", "service_tier": "auto"}, "default", "model=gpt-6.3-astra;tier=default"),
        ({"openai_service_tier": "priority"}, "priority", "model=gpt-6.3-astra;tier=priority"),
        # Raw extra_body.service_tier stays untouched while top-level auto is omitted from routing hint.
        ({"openai_service_tier": "auto", "extra_body": {"service_tier": "auto"}}, "auto", "model=gpt-6.3-astra"),
    ]
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle_codex)) as client:
        model = CodexRequestModel("gpt-6.3-astra", credential_source=source, http_client=client)
        prepared_input: dict[str, object] = {"openai_service_tier": "auto", "service_tier": "priority"}
        prepared, _ = model.prepare_request(prepared_input, ModelRequestParameters())
        assert prepared is not None
        assert "openai_service_tier" not in prepared
        assert "service_tier" not in prepared
        assert prepared_input == {"openai_service_tier": "auto", "service_tier": "priority"}

        for raw_settings, expected_tier, expected_hint in cases:
            before = dict(raw_settings)
            if streaming:
                async with model.request_stream([], raw_settings, ModelRequestParameters()) as stream:
                    async for _ in stream:
                        pass
            else:
                await model.request([], raw_settings, ModelRequestParameters())
            assert raw_settings == before
            body, hint = codex_requests[-1]
            assert hint == expected_hint
            if expected_tier is None:
                assert "service_tier" not in body
            else:
                assert body["service_tier"] == expected_tier

    # Public OpenAI Responses API retains explicit ``auto`` unchanged.
    public_bodies: list[dict[str, object]] = []

    def handle_public(request: httpx2.Request) -> httpx2.Response:
        public_bodies.append(json.loads(request.content))
        if streaming:
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_sse())
        return httpx2.Response(
            200,
            json={
                "id": "resp-public",
                "object": "response",
                "created_at": 0,
                "status": "completed",
                "model": "gpt-6.3-astra",
                "output": [
                    {
                        "id": "msg-public",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [{"type": "output_text", "text": "ok", "annotations": []}],
                    }
                ],
                "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle_public)) as public_client:
        public_model = ResponsesModel(
            "gpt-6.3-astra",
            provider=OpenAIProvider(api_key="test-key", http_client=public_client),
        )
        if streaming:
            async with public_model.request_stream(
                [], OpenAIResponsesModelSettings(openai_service_tier="auto"), ModelRequestParameters()
            ) as stream:
                async for _ in stream:
                    pass
        else:
            await public_model.request(
                [], OpenAIResponsesModelSettings(openai_service_tier="auto"), ModelRequestParameters()
            )
    assert len(public_bodies) == 1
    assert public_bodies[0]["service_tier"] == "auto"

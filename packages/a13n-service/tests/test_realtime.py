"""Exercise realtime execution with a Service-composed Agent and a persisted Thread checkpoint."""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from importlib import import_module
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness import (
    AgentDefinition,
    AgentSpec,
    HarnessBuilder,
    HarnessEvent,
    HarnessState,
    RunBindings,
    RunConfiguration,
)
from a13n_harness.providers.endpoint_policy import EndpointPolicy, EndpointPolicyError
from a13n_harness.providers.model.azure_openai import DEFINITION as AZURE
from a13n_harness.providers.model.google_gemini import DEFINITION as GOOGLE
from a13n_harness.providers.model.openai import DEFINITION as OPENAI
from a13n_harness.providers.model.xai import DEFINITION as XAI
from a13n_service.infra.crypto import KeyRing, SecretLocation
from a13n_service.infra.db import short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.registry import Registry
from a13n_service.resources.models.realtime import open_realtime_model
from a13n_service.resources.models.schemas import ModelConfig
from a13n_service.resources.models.service import ResolvedModel
from a13n_service.resources.providers.service import ResolvedProvider
from a13n_service.runs import agent, checkpoints, compactions, realtime, realtime_cleanup, realtime_transport
from a13n_service.runs.attempts import LeaseLost
from a13n_service.runs.realtime_transport import Bridge, Pipe, TransportError
from a13n_service.runs.seal import LeaseExpirer
from a13n_service.runs.tables import AttemptRow, RealtimeCallRow, RunRow
from a13n_service.settings import Providers
from jsonschema import Draft202012Validator
from pydantic import SecretStr
from pydantic_ai import ApprovalRequired, ModelRetry, RunContext, Tool
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    BinaryAudio,
    BinaryImage,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RealtimeSessionReconnectEvent,
    RealtimeTurnCompleteEvent,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.realtime import RealtimeError, RealtimeModelSettings, WebRTCAnswer, WebRTCSession
from pydantic_ai.realtime.azure import AzureRealtimeModel
from pydantic_ai.realtime.codec import (
    AudioDelta,
    CreateResponse,
    OutputTranscript,
    RealtimeCodecEvent,
    RealtimeConnection,
    RealtimeInput,
    ResponseDone,
    TextContext,
    ToolCall,
    ToolResult,
    TruncateOutput,
)
from pydantic_ai.realtime.google import GoogleRealtimeModel
from pydantic_ai.realtime.lifecycle import InferredLifecycle, LifecycleEvent, RealtimeFrame
from pydantic_ai.realtime.openai import OpenAIRealtimeModel
from pydantic_ai.realtime.openai_live import OpenAILiveModel
from pydantic_ai.realtime.xai import XaiRealtimeModel
from redis.asyncio import Redis
from sqlalchemy import JSON, func, select, update
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError, InvalidStatus

from .http_support import serve_http

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.filterwarnings("error:Capability .* implements .*which realtime sessions never call:UserWarning"),
]


@pytest.fixture(autouse=True)
def _fast_realtime_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(realtime_transport, "HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(realtime_transport, "_PEER_TIMEOUT", 1)
    monkeypatch.setattr(realtime_transport, "_COMMIT_WAIT", 0.02)


OPENAI_AUDIO_OFFER = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"


@pytest.fixture
async def realtime_agent(service, runs_kit):
    return await create_voice_agent(service, runs_kit)


async def create_voice_agent(service, runs_kit, model_api="openai.realtime", *, key="voice", model_name=None, **config):
    provider_type, default_model_name = {
        "openai.realtime": ("openai", "gpt-realtime-2.1"),
        "openai.live": ("openai", "gpt-live-1"),
        "azure.realtime": ("azure_openai", "azure-deployment"),
        "google.realtime": ("google_gemini", "gemini-3.1-flash-live-preview"),
        "xai.realtime": ("xai", "grok-voice-latest"),
    }[model_api]
    provider_config = (
        {"resource_endpoint": "https://resource.openai.azure.com"} if model_api == "azure.realtime" else {}
    )
    provider = await service.client.post(
        f"{service.api}/model-providers",
        json={
            "type": provider_type,
            "name": "Realtime",
            "config": provider_config,
            "credential": {"api_key": "test-key"},
        },
    )
    assert provider.status_code == 201, provider.text
    model = await service.client.post(
        f"{service.api}/models",
        json={
            "provider_id": provider.json()["id"],
            "key": key,
            "name": "Voice",
            "config": {"model_name": model_name or default_model_name, "model_api": model_api},
        },
    )
    assert model.status_code == 201, model.text
    return await runs_kit.add_agent(service, "voice", model.json()["key"], **config)


async def test_realtime_subagent_model_selection(service, runs_kit, realtime_agent, scripted_model):
    text = await runs_kit.create_model(service, scripted_model)
    for policy, field in [
        ({"mode": mode, "named": {"child": {"agent_id": realtime_agent["id"]}}}, "subagents.named.child")
        for mode in ("inline", "async")
    ] + [
        ({"dynamic": {"enabled": True}}, "subagents.dynamic.default_model"),
        (
            {"dynamic": {"enabled": True, "allowed_models": [text, "voice"], "default_model": text}},
            "subagents.dynamic.allowed_models",
        ),
    ]:
        response = await service.client.post(
            f"{service.api}/agents",
            json={"name": "Parent", "config": {"model": "voice", "subagents": {"mode": "async", **policy}}},
        )
        assert response.status_code == 400, response.text
        assert response.json()["error"]["details"]["fields"][0]["field"] == field
    await runs_kit.add_agent(
        service,
        "Parent",
        "voice",
        subagents={"mode": "async", "dynamic": {"enabled": True, "allowed_models": [text], "default_model": text}},
    )


async def test_http_submission_requires_a_realtime_connection(service, runs_kit, realtime_agent):
    response = await service.client.post(
        f"{service.api}/threads",
        json=runs_kit.message(realtime_agent, "Hello"),
        headers=runs_kit.fresh_key(),
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["details"]["fields"][0]["reason"] == "This model requires a realtime conversation"
    assert (await service.client.get(f"{service.api}/threads")).json()["items"] == []


async def test_realtime_budget_restriction_is_reported_before_start(service, realtime_agent, monkeypatch):
    for strict in (False, True):
        runtime = replace(service.runtime, admission=Mock(requires_per_dispatch_reservation=strict))
        monkeypatch.setattr(service.app.state, "runtime", runtime)
        response = await service.client.get(f"{service.api}/realtime", params={"agent_id": realtime_agent["id"]})
        assert response.status_code == 200, response.text
        assert response.json()["can_start"] is (not strict)
        if strict:
            assert "per-call budget reservations" in response.json()["reason"]
        ticket = await service.client.post(f"{service.api}/realtime/sessions", json={"agent_id": realtime_agent["id"]})
        assert ticket.status_code == (503 if strict else 201)


async def test_failed_plan_finishes_an_accepted_realtime_connection(settings, serve, runs_kit, monkeypatch):
    execution = import_module("a13n_service.runs.execute")
    monkeypatch.setattr(execution, "_plan", AsyncMock(side_effect=ServiceError("forbidden", "Execution denied")))
    async with serve(role="all", settings=settings) as service:
        agent_view = await create_voice_agent(service, runs_kit)
        bearer = await runs_kit.bearer(service)
        response = await service.client.post(
            f"{service.api}/realtime/sessions",
            headers=bearer,
            json={
                "agent_id": agent_view["id"],
            },
        )
        assert response.status_code == 201, response.text
        ticket = response.json()
        async with serve_http(service.app, lifespan="off") as url, asyncio.timeout(10):
            socket_url = url.replace("http://", "ws://", 1) + ticket["websocket_path"]
            async with connect(socket_url, subprotocols=[ticket["subprotocol"], ticket["ticket"]]) as socket:
                accepted = json.loads(await socket.recv())
                assert accepted["type"] == "accepted"
                assert json.loads(await socket.recv()) == {
                    "type": "error",
                    "code": "authority_revoked",
                    "message": "The realtime run failed",
                }
                assert json.loads(await socket.recv()) == {
                    "type": "sealed",
                    "status": "failed",
                    "run_id": ticket["run_id"],
                    "reason": "authority_revoked",
                }
        assert (await runs_kit.get_run(service, accepted["run_id"]))["status"] == "failed"


@pytest.mark.parametrize(
    ("provider_type", "api", "name", "adapter"),
    [
        ("openai", "openai.realtime", "gpt-realtime-2.1", OpenAIRealtimeModel),
        ("openai", "openai.live", "gpt-live-1", OpenAILiveModel),
        ("azure_openai", "azure.realtime", "azure-deployment", AzureRealtimeModel),
        ("google_gemini", "google.realtime", "gemini-3.1-flash-live-preview", GoogleRealtimeModel),
        ("xai", "xai.realtime", "grok-voice-latest", XaiRealtimeModel),
    ],
)
async def test_primary_model_selects_its_realtime_adapter(provider_type, api, name, adapter, monkeypatch):
    location = SecretLocation("org_test", "model_providers", "credential", "mp_test")
    keys = KeyRing(active_key_id="test", keys={"test": SecretStr(base64.b64encode(bytes(32)).decode())})
    provider = ResolvedProvider(
        id="mp_test",
        version=1,
        type=provider_type,
        config={"resource_endpoint": "https://resource.openai.azure.com"} if api == "azure.realtime" else {},
        enabled=True,
        credential=keys.protect(b'{"api_key":"test-key"}', location),
        extra_headers={},
        location=location,
    )
    model = ResolvedModel(
        id="mdl_test",
        key="primary",
        version=1,
        config=ModelConfig(model_name=name, model_api=api),
        pricing=None,
        provider=provider,
    )
    registry = Registry.of((OPENAI, XAI, AZURE, GOOGLE))
    options = {"registry": registry, "keys": keys, "settings": Providers()}
    async with open_realtime_model(model, policy=EndpointPolicy(), **options) as native:
        assert type(native) is adapter and native.model_name == name
        assert native.profile["audio_input_sample_rate"] == (16000 if api == "google.realtime" else 24000)
        assert native.profile["audio_output_sample_rate"] == 24000
        if api in {"azure.realtime", "google.realtime"}:
            assert native.profile["supports_image_input"]
        if isinstance(native, AzureRealtimeModel):
            assert native.profile["azure_realtime_apis"] == frozenset(("azure_openai",))
        if isinstance(native, GoogleRealtimeModel):
            socket = AsyncMock()
            socket.recv.return_value = b'{"setupComplete":{"sessionId":"session"}}'

            @asynccontextmanager
            async def mock_connect(url, *, additional_headers, **options):
                assert url == (
                    "wss://generativelanguage.googleapis.com/ws/"
                    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
                )
                assert additional_headers["x-goog-api-key"] == "test-key"
                yield socket

            monkeypatch.setattr("google.genai.live.ws_connect", mock_connect)
            async with native.client.aio.live.connect(model=name) as session:
                assert session.session_id == "session"
            socket.send.assert_awaited_once()

            hybrid = replace(model, config=ModelConfig(model_name="gemini-4-live-preview", model_api=api))
            for level in ("LOW", "MEDIUM", "HIGH"):
                async with open_realtime_model(
                    hybrid,
                    policy=EndpointPolicy(),
                    model_settings={"google_thinking_config": {"thinking_level": level}},
                    **options,
                ) as live:
                    assert live.profile["google_thinking_levels"] == {"MINIMAL", "LOW", "MEDIUM", "HIGH"}
                    assert live.profile["google_supports_async_tool_call_scheduling"] is False

    restricted = EndpointPolicy().for_run(RunConfiguration(allowed_hosts=frozenset()))
    with pytest.raises(ServiceError, match="outbound policy"):
        async with open_realtime_model(model, policy=restricted, **options):
            pytest.fail("a disabled destination was accepted")

    custom = replace(
        model, provider=replace(provider, config={**provider.config, "base_url": "https://gateway.example/v1"})
    )
    with pytest.raises(ServiceError, match="official API endpoint"):
        async with open_realtime_model(custom, policy=EndpointPolicy(), **options):
            pytest.fail("a custom realtime destination was accepted")

    assert provider.credential is not None
    for header in ("x-gateway", "Authorization", "Sec-WebSocket-Protocol"):
        with_headers = replace(model, provider=replace(provider, extra_headers={header: provider.credential}))
        with pytest.raises(ServiceError, match="without custom headers"):
            async with open_realtime_model(with_headers, policy=EndpointPolicy(), **options):
                pytest.fail("an unsupported realtime header was accepted")

    attempts = []
    validate = EndpointPolicy.validate

    async def deny_upgrade(policy, endpoint):
        attempts.append(endpoint)
        if len(attempts) == 2:
            raise EndpointPolicyError("WebSocket blocked")
        return await validate(policy, endpoint)

    monkeypatch.setattr(EndpointPolicy, "validate", deny_upgrade)
    with pytest.raises(ServiceError, match="outbound policy"):
        async with open_realtime_model(model, policy=EndpointPolicy(), **options):
            pytest.fail("a denied WebSocket destination was accepted")
    assert len(attempts) == 2 and attempts[1].startswith(attempts[0].rstrip("/") + "/")


class ScriptedConnection(RealtimeConnection):
    def __init__(self) -> None:
        self.incoming: asyncio.Queue[RealtimeCodecEvent] = asyncio.Queue()
        self.outgoing: asyncio.Queue[RealtimeInput] = asyncio.Queue()
        self.lifecycle = InferredLifecycle()

    async def send(self, content: RealtimeInput) -> list[LifecycleEvent]:
        with self.lifecycle.sending(content):
            await self.outgoing.put(content)
        return self.lifecycle.take_pending()

    def frames(self) -> AsyncIterator[RealtimeFrame]:
        return self.lifecycle.frames(self._events())

    async def _events(self) -> AsyncIterator[RealtimeCodecEvent]:
        while True:
            yield await self.incoming.get()


class ScriptedRealtimeProvider:
    def __init__(self) -> None:
        self.connection = ScriptedConnection()
        self.messages: Sequence[ModelMessage] = ()
        self.settings: RealtimeModelSettings = {}
        self.tools: set[str] = set()

    @asynccontextmanager
    async def connect(
        self,
        *,
        messages: Sequence[ModelMessage],
        model_settings: RealtimeModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> AsyncIterator[RealtimeConnection]:
        self.settings = model_settings or {}
        self.messages = messages
        self.tools = {tool.name for tool in model_request_parameters.function_tools}
        yield self.connection


@pytest.mark.parametrize(
    ("api", "adapter", "media_enabled"),
    [
        pytest.param("google.realtime", GoogleRealtimeModel, True, id="google-overlay"),
        pytest.param("openai.realtime", OpenAIRealtimeModel, False, id="openai-overlay"),
    ],
)
async def test_live_desktop_over_split_worker_routes_frames_and_transient_overlay(
    settings, serve, service_app, runs_kit, monkeypatch, api, adapter, media_enabled
):
    from a13n_harness.environment._facades import _ComputerFacade
    from a13n_harness.environment.computer import ComputerScreenFrame, ComputerScreenStream
    from a13n_service.infra.http import etag
    from a13n_service.runs.environments.desktop import control
    from a13n_service.runs.environments.desktop.schemas import DesktopTakeover
    from a13n_service.runs.environments.desktop.tables import DesktopBlockedRow
    from a13n_service.runs.tables import InboxEntryRow, ThreadRow
    from a13n_service.tenancy.access import principal_for

    from .test_desktop_control import create_native_environment, fake_desktop_guest

    worker_policy = settings.worker.model_copy(update={"authority_seconds": 1})
    settings = settings.model_copy(update={"worker": worker_policy})
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(adapter, "connect", provider.connect)
    fake_desktop_guest(monkeypatch)
    active_streams: set[object] = set()
    screen_opened = asyncio.Event()
    screenshots: asyncio.Queue[bytes] = asyncio.Queue()

    @asynccontextmanager
    async def screen(_computer, *, alias, **_):
        assert alias == "workspace"
        stream_id = object()
        active_streams.add(stream_id)
        screen_opened.set()

        async def frames():
            while True:
                yield ComputerScreenFrame(1, 0, 800, 600, await screenshots.get())

        try:
            yield ComputerScreenStream("display", frames(), "execution", "generation")
        finally:
            active_streams.remove(stream_id)

    monkeypatch.setattr(_ComputerFacade, "open_screen_stream", screen)
    async with AsyncExitStack() as stack, asyncio.timeout(35):
        service = await stack.enter_async_context(serve(role="control", settings=settings))
        worker = service_app(role="worker", settings=settings)
        await stack.enter_async_context(worker.router.lifespan_context(worker))
        environment = await create_native_environment(service)
        voice = await create_voice_agent(service, runs_kit, api, toolsets={"computer": {"enabled": False}})
        headers = await runs_kit.bearer(service)
        reply = await service.client.post(
            f"{service.api}/realtime/sessions",
            headers=headers,
            json={
                "agent_id": voice["id"],
                "audio": False,
                "options": {
                    "overrides": {
                        "toolsets": {
                            "computer": {
                                "enabled": True,
                                "tools": {
                                    "observe": {"enabled": True},
                                    "overlay": {"enabled": True},
                                    "click": {"enabled": True},
                                },
                            }
                        }
                    }
                },
                "environments": [
                    {
                        "name": "workspace",
                        "environment_id": environment,
                        "permission_ceiling": {
                            "operations": ["environment.computer.observe", "environment.computer.click"]
                        },
                    }
                ],
            },
        )
        assert reply.status_code == 201, reply.text
        ticket = reply.json()
        url = await stack.enter_async_context(serve_http(service.app, lifespan="off"))
        async with connect(
            url.replace("http://", "ws://", 1) + ticket["websocket_path"],
            subprotocols=[ticket["subprotocol"], ticket["ticket"]],
        ) as socket:
            validators = _server_frame_validators()[1]

            async def receive(kind, *, nonempty=False):
                async with asyncio.timeout(10):
                    while True:
                        frame = json.loads(await socket.recv())
                        validators[frame["type"]].validate(frame)
                        if frame["type"] == "desktop_overlay":
                            assert all(item["id"] != "paused" for item in frame["snapshot"]["items"])
                        if frame["type"] == kind and (not nonempty or frame["snapshot"]["items"]):
                            return frame

            async def draw(marker):
                await provider.connection.incoming.put(
                    ToolCall(
                        f"call_{marker}",
                        tool_name="overlay_set",
                        args=json.dumps({"upsert": [{"id": marker, "kind": "point", "x": 350, "y": 250}]}),
                        response_usage_follows=True,
                    )
                )
                await provider.connection.incoming.put(ResponseDone())

            await receive("ready")
            assert "overlay_set" in provider.tools
            assert "computer_click" in provider.tools
            if media_enabled:
                await screen_opened.wait()
                screenshots.put_nowait(b"initial JPEG")
                assert (await provider.connection.outgoing.get()).data == b"initial JPEG"
            await provider.connection.incoming.put(
                ToolCall(
                    "call_click",
                    tool_name="computer_click",
                    args=json.dumps({"observation_id": "obs-missing", "point": {"x": 4, "y": 5}}),
                    response_usage_follows=True,
                )
            )
            await provider.connection.incoming.put(ResponseDone())
            click = await provider.connection.outgoing.get()
            assert isinstance(click, ToolResult) and click.tool_call_id == "call_click"
            assert json.loads(click.output)["error"]["code"] in {"environment_stale_mount", "environment_not_found"}
            await provider.connection.incoming.put(ResponseDone())

            async with runs_kit.frames(f"{url}{service.api}/sessions/{ticket['session_id']}/stream", headers) as stream:
                await draw("marker")
                overlay = (await receive("desktop_overlay", nonempty=True))["snapshot"]
                assert overlay["target"]["mount"] == "workspace"
                epoch = overlay["target"]["share_epoch"]
                assert isinstance(epoch, int) and epoch >= 0
                assert overlay["items"][0]["id"] == "marker"
                events = await runs_kit.until(
                    stream,
                    lambda frame: (
                        frame[0] == "delta"
                        and frame[2]["event"].get("name") == "a13n.desktop.overlay"
                        and frame[2]["event"]["value"]["event"]["payload"]["items"]
                    ),
                )
                data = events[-1][2]
                assert data.get("item") is None
                assert data["event"]["value"]["event"]["payload"] == overlay
            assert isinstance(await provider.connection.outgoing.get(), ToolResult)
            await provider.connection.incoming.put(ResponseDone())

            runtime = service.runtime
            workspace = service.tenant.workspace_id
            async with short_session(runtime.storage) as session:
                actor = await principal_for(session, runtime.access, service.tenant.principal_id)

            async def handback(takeover):
                # The worker can register while maintenance is still granting control.
                # Use the settled version of this episode, not the initial intent's ETag.
                while (current := await control.get(runtime, actor, workspace, environment)).control == "draining":
                    await asyncio.sleep(0.02)
                assert current.control == "human"
                assert (current.id, current.episode) == (takeover.id, takeover.episode)
                await control.handback(
                    runtime, actor, workspace, environment, if_match=etag(current.id, current.version)
                )

            async def registered(episode):
                async with asyncio.timeout(4):
                    while True:
                        async with short_session(runtime.storage) as session:
                            found = await session.scalar(
                                select(DesktopBlockedRow.id).where(
                                    DesktopBlockedRow.run_id == ticket["run_id"],
                                    DesktopBlockedRow.episode == episode,
                                )
                            )
                        if found is not None:
                            return
                        await asyncio.sleep(0.02)

            automatic = await control.get(runtime, actor, workspace, environment)
            human = await control.takeover(
                runtime,
                actor,
                workspace,
                environment,
                DesktopTakeover(thread_id=ticket["thread_id"]),
                if_match=etag(automatic.id, automatic.version),
            )
            # Registration follows the worker's awaited pause and closes the previous share.
            await registered(human.episode)
            assert not active_streams
            while (cleared := (await receive("desktop_overlay"))["snapshot"])["items"]:
                pass
            assert cleared["target"]["share_epoch"] == epoch
            await draw("paused")
            while True:
                denied = await provider.connection.outgoing.get()
                assert not isinstance(denied, BinaryImage), "frame delivered during human takeover"
                if isinstance(denied, ToolResult) and denied.tool_call_id == "call_paused":
                    break
            assert json.loads(denied.output)["ok"] is False
            await provider.connection.incoming.put(ResponseDone())

            assert not active_streams
            await handback(human)
            async with asyncio.timeout(10):
                while True:
                    sent = await provider.connection.outgoing.get()
                    assert not isinstance(sent, BinaryImage), "prior-epoch frame delivered after takeover"
                    text = sent.text if isinstance(sent, TextContext) else sent
                    if (
                        isinstance(text, str)
                        and 'takeover you registered for ended for desktop on mount "workspace"' in text
                    ):
                        break
            if media_enabled:
                screenshots.put_nowait(b"new JPEG")
                async with asyncio.timeout(10):
                    while not isinstance(image := await provider.connection.outgoing.get(), BinaryImage):
                        pass
                assert image.data == b"new JPEG"
            else:
                assert not screen_opened.is_set()
            resumed = (await receive("desktop_overlay"))["snapshot"]
            assert not resumed["items"] and resumed["target"]["share_epoch"] > epoch
            await draw("resumed")
            resumed = (await receive("desktop_overlay", nonempty=True))["snapshot"]
            assert resumed["items"][0]["id"] == "resumed" and resumed["target"]["share_epoch"] > epoch
            assert isinstance(await provider.connection.outgoing.get(), ToolResult)
            await provider.connection.incoming.put(ResponseDone())
            await provider.connection.incoming.put(RealtimeSessionReconnectEvent(state_restored=False))
            warning = await receive("error")
            assert warning["code"] == "desktop_control_lost" and warning["recoverable"]
            automatic = await control.get(runtime, actor, workspace, environment)
            human = await control.takeover(
                runtime,
                actor,
                workspace,
                environment,
                DesktopTakeover(thread_id=ticket["thread_id"]),
                if_match=etag(automatic.id, automatic.version),
            )
            await registered(human.episode)
            assert not active_streams
            await socket.send('{"type":"stop"}')
            assert (await receive("sealed"))["status"] == "completed"

        items = await service.client.get(f"{service.api}/runs/{ticket['run_id']}/items", headers=headers)
        assert items.status_code == 200, items.text
        assert "a13n.desktop.overlay" not in items.text
        await handback(human)
        async with asyncio.timeout(5):
            while True:
                async with short_session(runtime.storage) as session:
                    thread = await session.get_one(ThreadRow, ticket["thread_id"])
                    entry = await session.scalar(
                        select(InboxEntryRow).where(
                            InboxEntryRow.kind == "desktop_handback",
                            InboxEntryRow.input["episode"].as_integer() == human.episode,
                        )
                    )
                    assert thread.current_run_id is None
                    if entry is not None:
                        assert entry.status == "pending" and entry.origin_run_id == ticket["run_id"]
                        break
                await asyncio.sleep(0.02)


class ScriptedWebRTCProvider(ScriptedRealtimeProvider):
    session = WebRTCSession(provider_name="openai", session_id="provider-call")

    def __init__(self) -> None:
        super().__init__()
        self.hangups = 0
        self.offer_tools: set[str] = set()
        self.attach_error: ServiceError | None = None

    async def answer(self, offer, *, tools, **kwargs):
        assert offer == OPENAI_AUDIO_OFFER
        self.offer_tools = {tool.name for tool in tools}
        return WebRTCAnswer(sdp="answer-sdp", session=self.session)

    @asynccontextmanager
    async def attach(self, session, **kwargs):
        assert session is self.session
        if self.attach_error is not None:
            raise self.attach_error
        async with self.connect(**kwargs) as connection:
            yield connection

    async def hang_up(self, session):
        assert session is self.session
        self.hangups += 1


_SERVER_FRAME_SCHEMA: tuple[dict, dict[str, Draft202012Validator]] | None = None


def _server_frame_validators() -> tuple[dict, dict[str, Draft202012Validator]]:
    global _SERVER_FRAME_SCHEMA
    if _SERVER_FRAME_SCHEMA is None:
        schema = realtime.frames_schema()
        validators = {
            name: Draft202012Validator({"$defs": schema["$defs"], **frame})
            for name, frame in schema["server_frames"].items()
        }
        _SERVER_FRAME_SCHEMA = (schema, validators)
    return _SERVER_FRAME_SCHEMA


@pytest.mark.parametrize(
    ("split", "cases"),
    [
        (
            False,
            [
                ("openai.realtime", "webrtc", OpenAIRealtimeModel),
                ("openai.live", "websocket", OpenAILiveModel),
            ],
        ),
        (
            True,
            [
                ("openai.live", "webrtc", OpenAILiveModel),
                ("google.realtime", "websocket", GoogleRealtimeModel),
            ],
        ),
    ],
)
async def test_app_opens_realtime_over_http_and_websocket(
    settings, serve, service_app, runs_kit, monkeypatch, split, cases
):
    # These are transport and approval cases, not a sub-50 ms database heartbeat test.
    worker_policy = settings.worker.model_copy(update={"authority_seconds": 1})
    settings = settings.model_copy(update={"worker": worker_policy})
    schema, validators = _server_frame_validators()

    def server_frame(raw):
        frame = json.loads(raw)
        validators[frame["type"]].validate(frame)
        return frame

    settings = settings.model_copy(
        update={
            "control": type(settings.control).model_validate(
                {
                    **settings.control.model_dump(),
                    "realtime_ice_servers": [
                        {"urls": ["turn:relay.example.org:3478"], "username": "voice", "credential": "fake-turn"}
                    ],
                }
            )
        }
    )
    orig_build = agent.build
    async with AsyncExitStack() as stack:
        service = await stack.enter_async_context(serve(role="control" if split else "all", settings=settings))
        ingress = service.app
        if split:
            # The setup API and the ingress share stores; only ingress needs to sweep them.
            await runs_kit.pause_sweeps(service)
            ingress = service_app(role="control", settings=settings)
            await stack.enter_async_context(ingress.router.lifespan_context(ingress))
            # Both independent workers watch the same PostgreSQL queue and use separate Redis clients.
            for _ in range(2):
                worker = service_app(role="worker", settings=settings)
                await stack.enter_async_context(worker.router.lifespan_context(worker))
        bearer = await runs_kit.bearer(service)
        url = await stack.enter_async_context(serve_http(ingress, lifespan="off"))

        async def run_case(idx: int, api: str, transport: str, adapter: type) -> None:
            audio_enabled = (api, transport) != ("openai.live", "websocket")
            input_hz = 16000 if api == "google.realtime" else 24000
            interruption = api not in {"openai.live", "google.realtime"}
            provider = ScriptedWebRTCProvider()
            calls: list[str] = []
            with monkeypatch.context() as patch:
                patch.setattr(adapter, "connect", provider.connect)
                if transport == "webrtc":
                    patch.setattr(adapter, "answer_webrtc_offer", provider.answer)
                    patch.setattr(adapter, "connect_webrtc", provider.attach)
                    patch.setattr(adapter, "hang_up", provider.hang_up)

                    def validate_order(ctx: RunContext) -> None:
                        if ctx.tool_call_approved and ctx.tool_call_id == "call_revalidate":
                            raise ModelRetry("Order changed while waiting for approval")

                    def lookup_order(ctx: RunContext) -> str:
                        if not ctx.tool_call_approved:
                            raise ApprovalRequired()
                        calls.append("lookup_order")
                        return "Order shipped"

                    def with_tool(root, *, capabilities, **kwargs):
                        return orig_build(
                            root,
                            capabilities=lambda node: [
                                *capabilities(node),
                                # Cover both a declared approval and a tool that asks from its body.
                                Capability(
                                    tools=[
                                        Tool(lookup_order, requires_approval=not split, args_validator=validate_order)
                                    ]
                                ),
                            ],
                            **kwargs,
                        )

                    patch.setattr(agent, "build", with_tool)
                agent_view = await create_voice_agent(service, runs_kit, api, key=f"voice-{idx}")
                available = await service.client.get(
                    f"{service.api}/realtime", headers=bearer, params={"agent_id": agent_view["id"]}
                )
                checks = available.json()
                assert checks["maturity"] == "alpha" and checks["can_start"]
                assert (checks["audio_input_hz"], checks["audio_output_hz"]) == (input_hz, 24000)
                assert checks["supports_interruption"] is interruption
                assert checks["max_duration_seconds"] == settings.worker.realtime_max_duration_seconds
                image_types, image_limit = {
                    "openai.realtime": (["image/png", "image/jpeg"], 4),
                    "azure.realtime": (["image/png", "image/jpeg"], 4),
                    "google.realtime": (["image/jpeg"], 1),
                }.get(api, ([], 0))
                assert checks["accepts_images"] is bool(image_types)
                assert checks["supported_image_types"] == image_types
                assert checks["max_images_per_input"] == image_limit
                if api == "google.realtime":
                    too_many = await service.client.post(
                        f"{service.api}/realtime/sessions",
                        headers=bearer,
                        json={
                            "agent_id": agent_view["id"],
                            "draft_asset_ids": [new_object_id("ast"), new_object_id("ast")],
                        },
                    )
                    assert too_many.status_code == 400 and "at most 1" in too_many.text
                if api in {"xai.realtime", "google.realtime"}:
                    assert checks["transports"] == ["websocket"]
                    unsupported = await service.client.post(
                        f"{service.api}/realtime/sessions",
                        headers=bearer,
                        json={"agent_id": agent_view["id"], "transport": "webrtc"},
                    )
                    assert unsupported.status_code == 400
                    assert unsupported.json()["error"]["details"]["fields"][0]["field"] == "transport"
                if transport == "webrtc":
                    assert checks["transports"] == ["websocket", "webrtc"]
                response = await service.client.post(
                    f"{service.api}/realtime/sessions",
                    headers=bearer,
                    json={
                        "agent_id": agent_view["id"],
                        "transport": transport,
                        "audio": audio_enabled,
                        "options": {"max_usage": {"requests": 12}},
                        "memory": {"enabled": True},
                    },
                )
                assert response.status_code == 201, response.text
                assert response.headers["cache-control"] == "no-store"
                ticket = response.json()
                assert ticket["maturity"] == "alpha"
                assert (ticket["audio_input_hz"], ticket["audio_output_hz"]) == (input_hz, 24000)
                assert ticket["max_duration_seconds"] == settings.worker.realtime_max_duration_seconds
                assert ticket["ice_servers"] == (
                    [{"urls": ["turn:relay.example.org:3478"], "username": "voice", "credential": "fake-turn"}]
                    if transport == "webrtc"
                    else []
                )
                assert len((await service.client.get(f"{service.api}/threads")).json()["items"]) == idx
                async with asyncio.timeout(30):
                    socket_url = url.replace("http://", "ws://", 1) + ticket["websocket_path"]
                    protocols = [ticket["subprotocol"], ticket["ticket"]]
                    async with connect(
                        socket_url, subprotocols=protocols, origin="https://external-app.test"
                    ) as socket:
                        assert socket.subprotocol == ticket["subprotocol"] == schema["subprotocol"]
                        if transport == "webrtc":
                            await socket.send(json.dumps({"type": "offer", "sdp": OPENAI_AUDIO_OFFER}))
                        receipt = server_frame(await socket.recv())
                        assert receipt == {
                            "type": "accepted",
                            **{k: ticket[k] for k in ("run_id", "thread_id", "session_id")},
                        }
                        if transport == "webrtc":
                            assert server_frame(await socket.recv()) == {"type": "answer", "sdp": "answer-sdp"}
                            assert server_frame(await socket.recv()) == {
                                "type": "ready",
                                "transport": "webrtc",
                                "accepts_text": True,
                                "audio_input_hz": input_hz,
                                "audio_output_hz": 24000,
                                "supports_interruption": interruption,
                            }
                            assert "lookup_order" in provider.offer_tools & provider.tools
                            # The next control frame is a tool approval on this same sideband, never another answer/ready.
                            await provider.connection.incoming.put(RealtimeSessionReconnectEvent(state_restored=True))
                        else:
                            assert server_frame(await socket.recv()) == {
                                "type": "ready",
                                "audio_hz": 24000,
                                "accepts_text": True,
                                "audio_input_hz": input_hz,
                                "audio_output_hz": 24000,
                                "supports_interruption": interruption,
                            }
                        if api == "openai.live":
                            assert provider.settings.get("openai_live_idle_audio", False) is (not audio_enabled)
                        if api == "openai.realtime":
                            assert provider.settings["turn_detection"]["silence_duration_ms"] == 850
                        await socket.send(json.dumps({"type": "text", "text": "Hello from an App."}))
                        assert await provider.connection.outgoing.get() == "Hello from an App."
                        pcm = b"\x01\x00" * 480
                        if transport == "websocket" and audio_enabled:
                            await socket.send(pcm)
                            audio = await provider.connection.outgoing.get()
                            assert isinstance(audio, BinaryAudio) and audio.data == pcm
                            await provider.connection.incoming.put(AudioDelta(pcm))
                            assert await socket.recv() == pcm
                        elif transport == "webrtc":
                            for call_id, allowed, expected in (
                                ("call_declined", False, "denied"),
                                ("call_revalidate", True, "Order changed"),
                                ("call_order", True, "Order shipped"),
                            ):
                                await provider.connection.incoming.put(
                                    ToolCall(call_id, tool_name="lookup_order", args="{}", response_usage_follows=True)
                                )
                                await provider.connection.incoming.put(ResponseDone())
                                approval = server_frame(await socket.recv())
                                assert approval["type"] == "approval_required" and approval["call_id"] == call_id
                                assert calls == []
                                await socket.send(
                                    json.dumps({"type": "approval", "call_id": call_id, "approve": allowed})
                                )
                                result = await provider.connection.outgoing.get()
                                assert isinstance(result, ToolResult) and result.tool_call_id == call_id
                                assert expected in result.output
                            assert calls == ["lookup_order"]
                        await provider.connection.incoming.put(OutputTranscript("Hello!", is_final=True))
                        await provider.connection.incoming.put(ResponseDone())
                        transcript = server_frame(await socket.recv())
                        assert transcript["type"] == "transcript" and transcript["text"] == "Hello!"
                        if api == "openai.live" and transport == "webrtc":
                            # The peer is still playing the tail of the exchange the provider just completed.
                            await socket.send('{"type":"interrupt"}')
                            received = []
                            while "playback_end" not in received:
                                received.append(server_frame(await socket.recv())["type"])
                            assert "interrupted" in received
                        if transport == "webrtc":
                            await provider.connection.incoming.put(
                                ToolCall(
                                    "call_pending", tool_name="lookup_order", args="{}", response_usage_follows=True
                                )
                            )
                            await provider.connection.incoming.put(ResponseDone())
                            while (event := json.loads(await socket.recv()))["type"] == "transcript":
                                pass
                            assert event["type"] == "approval_required" and event["call_id"] == "call_pending"
                        await socket.send('{"type":"stop"}')
                        async for frame in socket:
                            assert server_frame(frame)["type"] in {"transcript", "sealed"}, frame
                run = await runs_kit.get_run(service, receipt["run_id"])
                session = (await service.client.get(f"{service.api}/sessions/{ticket['session_id']}")).json()
                assert session["memory"]["enabled"] is True
                assert run["options"]["max_usage"] == {"requests": 12}
                assert run["trigger"] == "realtime" and run["max_attempts"] == 1
                assert run["status"] == "completed"
                assert provider.hangups == (1 if transport == "webrtc" else 0)
                items = await runs_kit.items(service, run["id"])
                assert ("user", "Hello from an App.") in runs_kit.texts(items)
                if transport == "webrtc":
                    outcomes = {i["content"]["toolCallId"]: i for i in items["items"] if i["kind"] == "tool_call"}
                    assert outcomes["call_declined"]["content"]["outcome"] == "denied"
                    assert outcomes["call_revalidate"]["state"] == "failed"
                    assert "Order changed" in str(outcomes["call_revalidate"]["content"])
                    assert outcomes["call_order"]["state"] == "completed"
                    assert outcomes["call_pending"]["content"]["outcome"] == "expired"

        for idx, (api, transport, adapter) in enumerate(cases):
            await run_case(idx, api, transport, adapter)


@pytest.fixture
async def image_realtime(settings, serve):
    server = settings.server.model_copy(update={"request_bytes": 8 * 1024 * 1024})
    worker = settings.worker.model_copy(update={"scan_seconds": 0.015})
    objects = settings.objects.model_copy(update={"upload_bytes": 8 * 1024 * 1024})
    async with serve(
        role="all", settings=settings.model_copy(update={"server": server, "worker": worker, "objects": objects})
    ) as app:
        yield app


@pytest.mark.parametrize("vision", [True, False])
async def test_realtime_image_assets_use_the_worker_and_keep_rejected_calls_open(
    image_realtime, runs_kit, monkeypatch, vision
):
    executing = image_realtime
    from a13n_service.runs.realtime import IMAGE_MAX_BYTES

    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel if vision else XaiRealtimeModel, "connect", provider.connect)
    agent_view = await create_voice_agent(executing, runs_kit, "openai.realtime" if vision else "xai.realtime")
    api, client = executing.api, executing.client
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jV0sAAAAASUVORK5CYII="
    )

    async def asset(name, mime, content, workspace_id=None):
        scope = {"X-Workspace-ID": workspace_id} if workspace_id else {}
        staged = await client.post(
            f"{api}/uploads", files={"file": (name, content, mime)}, headers={**scope, **runs_kit.fresh_key()}
        )
        assert staged.status_code == 201, staged.text
        promoted = await client.post(
            f"{api}/assets", json={"upload_id": staged.json()["upload_id"], "name": name}, headers=scope
        )
        assert promoted.status_code == 201, promoted.text
        return promoted.json()["id"]

    picture = await asset("picture.png", "image/png", image)
    request = {"agent_id": agent_view["id"]}
    with_image = await client.post(
        f"{api}/realtime/sessions", json={**request, "draft": "Opening image", "draft_asset_ids": [picture]}
    )
    invalid_inputs = [([picture] * 5, "too many"), ([], "   ")]
    if vision:
        assert with_image.status_code == 201, with_image.text
        ticket = with_image.json()
        other = await client.post(f"{executing.organization}/workspaces", json={"name": "Other image workspace"})
        assert other.status_code == 201, other.text
        foreign = await asset("foreign.png", "image/png", image, other.json()["id"])
        text_file = await asset("note.txt", "text/plain", b"not an image")
        large = await asset("large.png", "image/png", image + bytes(IMAGE_MAX_BYTES))
        unsupported_image = await asset("picture.gif", "image/gif", b"GIF89a")
        invalid_ids = (foreign, text_file, large, unsupported_image, new_object_id("ast"))
        invalid_inputs.extend(([value], "rejected") for value in invalid_ids)
        for value in invalid_ids:
            invalid = await client.post(f"{api}/realtime/sessions", json={**request, "draft_asset_ids": [value]})
            assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "invalid_argument"
    else:
        assert with_image.status_code == 400, with_image.text
        assert with_image.json()["error"]["details"]["fields"][0]["field"] == "draft_asset_ids"
        response = await client.post(f"{api}/realtime/sessions", json=request)
        assert response.status_code == 201, response.text
        ticket = response.json()
        invalid_inputs.append(([picture], "no vision"))

    storage_reads: list[str] = []
    get_object = executing.runtime.objects.get

    async def record_read(key: str) -> bytes | None:
        storage_reads.append(key)
        return await get_object(key)

    monkeypatch.setattr(executing.runtime.objects, "get", record_read)

    async with serve_http(executing.app, lifespan="off") as url, asyncio.timeout(15):
        async with connect(
            url.replace("http://", "ws://", 1) + ticket["websocket_path"],
            subprotocols=[ticket["subprotocol"], ticket["ticket"]],
        ) as socket:
            assert json.loads(await socket.recv())["type"] == "accepted"
            assert json.loads(await socket.recv())["type"] == "ready"
            if vision:
                assert await provider.connection.outgoing.get() == TextContext("Opening image")
                received = await provider.connection.outgoing.get()
                assert (
                    isinstance(received, BinaryImage) and received.data == image and received.media_type == "image/png"
                )
                assert isinstance(await provider.connection.outgoing.get(), CreateResponse)
            prior_reads = len(storage_reads)
            for ids, text in invalid_inputs:
                await socket.send(json.dumps({"type": "input", "text": text, "asset_ids": ids}))
                error = json.loads(await socket.recv())
                assert error["type"] == "error" and error["code"] == "invalid_argument" and error["recoverable"]
            assert provider.connection.outgoing.empty()
            assert len(storage_reads) == prior_reads
            if vision:
                await socket.send(json.dumps({"type": "input", "asset_ids": [picture], "respond": False}))
                received = await provider.connection.outgoing.get()
                assert isinstance(received, BinaryImage) and received.data == image
                headers = await runs_kit.bearer(executing)
                async with runs_kit.frames(f"{url}{api}/sessions/{ticket['session_id']}/stream", headers) as stream:
                    events = await runs_kit.until(
                        stream,
                        lambda frame: (
                            frame[0] == "delta"
                            and frame[2]["event"].get("name") == "a13n.input.user"
                            and frame[2]["event"]["value"]["event"]["content"] == ""
                        ),
                    )
                    assert events[-1][2]["event"]["metadata"]["realtime_asset_ids"] == [picture]
            await socket.send('{"type":"text","text":"Still here"}')
            assert await provider.connection.outgoing.get() == "Still here"
            await provider.connection.incoming.put(OutputTranscript("Acknowledged", is_final=True))
            await provider.connection.incoming.put(ResponseDone())
            assert json.loads(await socket.recv())["type"] == "transcript"
            await socket.send('{"type":"stop"}')
            [sealed] = [json.loads(frame) async for frame in socket if json.loads(frame)["type"] == "sealed"]
            assert sealed["status"] == "completed"

    items = await runs_kit.items(executing, ticket["run_id"])
    rendered = [
        item["content"] for item in items["items"] if item["content"].get("metadata", {}).get("realtime_asset_ids")
    ]
    if vision:
        assert [item["text"] for item in rendered] == ["Opening image", ""]
        assert all(item["metadata"]["realtime_asset_ids"] == [picture] for item in rendered)
    else:
        assert not rendered


@pytest.mark.parametrize(
    ("api", "adapter"), [("openai.realtime", OpenAIRealtimeModel), ("openai.live", OpenAILiveModel)]
)
async def test_two_pcm_interruptions_preserve_playback_and_model_guarantees(
    settings, serve, runs_kit, monkeypatch, api, adapter
):
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(adapter, "connect", provider.connect)
    async with serve(role="all", settings=settings) as service:
        voice = await create_voice_agent(service, runs_kit, api)
        response = await service.client.post(f"{service.api}/realtime/sessions", json={"agent_id": voice["id"]})
        ticket = response.json()
        async with (
            serve_http(service.app, lifespan="off") as url,
            connect(
                url.replace("http://", "ws://") + ticket["websocket_path"],
                subprotocols=[ticket["subprotocol"], ticket["ticket"]],
            ) as ws,
            asyncio.timeout(15),
        ):
            assert json.loads(await ws.recv())["type"] == "accepted"
            assert json.loads(await ws.recv())["type"] == "ready"
            pcm = bytes(4800)  # 100 ms of 24 kHz PCM16 in each reply.
            for turn in range(2):
                item = f"audio{turn}"
                await ws.send(json.dumps({"type": "text", "text": item}))
                while await provider.connection.outgoing.get() != item:
                    pass
                await provider.connection.incoming.put(AudioDelta(pcm, item_id=item))
                frame = await ws.recv()
                while isinstance(frame, str):
                    assert json.loads(frame)["type"] == "transcript"
                    frame = await ws.recv()
                assert frame == pcm
                await ws.send(json.dumps({"type": "interrupt", "played_bytes": turn * len(pcm) + 1200}))
                if api == "openai.realtime":
                    cut = await provider.connection.outgoing.get()
                    assert isinstance(cut, TruncateOutput)
                    assert (cut.item_id, cut.audio_end_ms) == (item, 25)
                else:
                    assert provider.connection.outgoing.empty()
                control = json.loads(await ws.recv())["type"]
                while control == "transcript":
                    control = json.loads(await ws.recv())["type"]
                assert control == "interrupted"
                # A late tail from this item cannot play in the new epoch.
                await provider.connection.incoming.put(AudioDelta(bytes(240), item_id=item))
                await provider.connection.incoming.put(ResponseDone())
            await ws.send('{"type":"stop"}')
            async for frame in ws:
                assert json.loads(frame)["type"] in {"sealed", "transcript"}


@pytest.fixture
async def pcm_call(executing, runs_kit, monkeypatch):
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    voice = await create_voice_agent(executing, runs_kit)
    response = await executing.client.post(f"{executing.api}/realtime/sessions", json={"agent_id": voice["id"]})
    ticket = response.json()
    async with (
        serve_http(executing.app, lifespan="off") as url,
        connect(
            url.replace("http://", "ws://") + ticket["websocket_path"],
            subprotocols=[ticket["subprotocol"], ticket["ticket"]],
        ) as ws,
    ):
        async with asyncio.timeout(10):
            assert json.loads(await ws.recv())["type"] == "accepted"
            assert json.loads(await ws.recv())["type"] == "ready"
        yield ws, provider.connection
        async with asyncio.timeout(10):
            await ws.send('{"type":"stop"}')
            async for frame in ws:
                assert json.loads(frame)["type"] in {"sealed", "transcript"}


async def test_provider_reconnect_drains_queued_pcm_and_keeps_the_call_audible(pcm_call, monkeypatch):
    ws, connection = pcm_call
    held, stale, fresh = (bytes([value]) * 480 for value in (1, 2, 3))
    in_flight = asyncio.Event()
    queued = asyncio.Event()
    release = asyncio.Event()
    send = Pipe.send
    emit = realtime.Channel.emit

    async def hold_first_packet(pipe, frame):
        if frame.startswith(b"b") and frame[9:] == held:
            in_flight.set()
            await release.wait()
        await send(pipe, frame)

    def observe_queue(channel, frame):
        emit(channel, frame)
        if frame == stale:
            queued.set()

    monkeypatch.setattr(Pipe, "send", hold_first_packet)
    monkeypatch.setattr(realtime.Channel, "emit", observe_queue)
    async with asyncio.timeout(10):
        await ws.send('{"type":"text","text":"start"}')
        assert await connection.outgoing.get() == "start"
        connection.incoming.put_nowait(AudioDelta(held, item_id="before"))
        await in_flight.wait()
        connection.incoming.put_nowait(AudioDelta(stale, item_id="before"))
        await queued.wait()
        connection.incoming.put_nowait(ResponseDone())
        connection.incoming.put_nowait(RealtimeSessionReconnectEvent(state_restored=True))
        # The ordered transcript proves the Worker has handled the reconnect before we unblock media.
        connection.incoming.put_nowait(OutputTranscript("resumed", is_final=True))
        connection.incoming.put_nowait(ResponseDone())
        while (event := json.loads(await ws.recv())).get("text") != "resumed":
            assert event["type"] == "transcript"
        release.set()
        connection.incoming.put_nowait(AudioDelta(fresh, item_id="after"))
        assert await _next_playback_frame(ws) == held
        assert await _next_playback_frame(ws) == {"type": "playback_position", "offset": len(held) + len(stale)}
        assert await _next_playback_frame(ws) == fresh


async def _next_playback_frame(ws):
    while True:
        raw = await ws.recv()
        if isinstance(raw, bytes):
            return raw
        frame = json.loads(raw)
        if frame["type"] != "transcript":
            return frame


async def test_unconfirmed_interrupt_releases_waiting_pcm_after_the_error(pcm_call, monkeypatch):
    ws, connection = pcm_call
    monkeypatch.setattr(ScriptedConnection, "transport_errors", (OSError,))
    monkeypatch.setattr(ScriptedConnection, "_can_reconnect", True)
    send = connection.send
    receive = Pipe.receive
    failed = asyncio.Event()
    buffered = asyncio.Event()
    first, fresh = bytes(4800), bytes([1]) * 480

    async def drop_command(content):
        if isinstance(content, TruncateOutput):
            failed.set()
            await buffered.wait()
            raise OSError("interrupt delivery unknown")
        if content == "drop text":
            raise OSError("text delivery unknown")
        return await send(content)

    async def observe_media(pipe):
        raw = await receive(pipe)
        if pipe.side == "control" and raw.startswith(b"b") and raw[9:] == fresh:
            buffered.set()
        return raw

    monkeypatch.setattr(connection, "send", drop_command)
    monkeypatch.setattr(Pipe, "receive", observe_media)
    async with asyncio.timeout(10):
        await ws.send('{"type":"text","text":"drop text"}')
        error = await _next_playback_frame(ws)
        assert error["type"] == "error" and error["code"] == "delivery_unconfirmed" and error["recoverable"]
        _server_frame_validators()[1]["error"].validate(error)
        await ws.send('{"type":"text","text":"start"}')
        assert await connection.outgoing.get() == "start"
        connection.incoming.put_nowait(AudioDelta(first, item_id="before"))
        assert await _next_playback_frame(ws) == first
        await ws.send('{"type":"interrupt","played_bytes":1200}')
        await failed.wait()
        connection.incoming.put_nowait(ResponseDone())
        connection.incoming.put_nowait(AudioDelta(fresh, item_id="after"))
        assert await _next_playback_frame(ws) == error
        assert await _next_playback_frame(ws) == fresh
        connection.incoming.put_nowait(AudioDelta(first, item_id="after"))
        assert await _next_playback_frame(ws) == first


async def test_split_realtime_stops_when_no_capable_worker_attaches(
    settings, serve, service_app, runs_kit, monkeypatch
):
    transport = import_module("a13n_service.runs.realtime_transport")
    monkeypatch.setattr(transport, "ATTACH_SECONDS", 1)
    async with AsyncExitStack() as stack:
        service = await stack.enter_async_context(serve(role="control", settings=settings))
        agent_view = await create_voice_agent(service, runs_kit)
        bearer = await runs_kit.bearer(service)
        response = await service.client.post(
            f"{service.api}/realtime/sessions", headers=bearer, json={"agent_id": agent_view["id"]}
        )
        assert response.status_code == 201, response.text
        ticket = response.json()
        async with serve_http(service.app, lifespan="off") as url, asyncio.timeout(10):
            socket_url = url.replace("http://", "ws://", 1) + ticket["websocket_path"]
            async with connect(socket_url, subprotocols=[ticket["subprotocol"], ticket["ticket"]]) as socket:
                accepted = json.loads(await socket.recv())
                assert accepted["type"] == "accepted"
                assert json.loads(await socket.recv())["type"] == "error"
            run = await runs_kit.sealed(service, accepted["run_id"])
        assert run["status"] == "failed"
        assert run["failure"]["code"] == "realtime_unavailable"
        assert run["attempts"] == 0


async def test_split_realtime_reconnects_after_lease_expiry(settings, serve, service_app, runs_kit, monkeypatch):
    settings = settings.model_copy(update={"worker": settings.worker.model_copy(update={"authority_seconds": 1.0})})
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)

    async with AsyncExitStack() as stack:
        service = await stack.enter_async_context(serve(role="control", settings=settings))
        worker = service_app(role="worker", settings=settings)
        await stack.enter_async_context(worker.router.lifespan_context(worker))
        url = await stack.enter_async_context(serve_http(service.app, lifespan="off"))
        agent_view = await create_voice_agent(service, runs_kit)
        headers = await runs_kit.bearer(service)

        @asynccontextmanager
        async def connection(**selection):
            response = await service.client.post(
                f"{service.api}/realtime/sessions",
                headers=headers,
                json={"agent_id": agent_view["id"], "audio": False, **selection},
            )
            assert response.status_code == 201, response.text
            ticket = response.json()
            async with connect(
                url.replace("http://", "ws://", 1) + ticket["websocket_path"],
                subprotocols=[ticket["subprotocol"], ticket["ticket"]],
            ) as socket:
                yield socket

        async with connection() as socket, asyncio.timeout(10):
            accepted = json.loads(await socket.recv())
            assert accepted["type"] == "accepted"
            assert json.loads(await socket.recv())["type"] == "ready"
            # Simulate a dead worker: the attempt and its heartbeats stop, but the lease remains durable.
            async with short_session(service.runtime.storage) as session:
                attempt_id = await session.scalar(
                    select(RunRow.current_attempt_id).where(RunRow.id == accepted["run_id"])
                )
            (attempt,) = (task for task in asyncio.all_tasks() if task.get_name() == f"attempt-{attempt_id}")
            attempt.cancel()
            await asyncio.gather(attempt, return_exceptions=True)
            async with transaction(service.runtime.storage) as session:
                await session.execute(
                    update(AttemptRow).where(AttemptRow.id == attempt_id).values(lease_expires_at=AttemptRow.created_at)
                )
            assert json.loads(await socket.recv())["type"] == "error"
            with pytest.raises(ConnectionClosedError):
                await socket.recv()

        expired = await runs_kit.sealed(service, accepted["run_id"])
        assert expired["status"] == "failed" and expired["failure"]["code"] == "lease_expired"
        assert expired["attempts"] == 1

        async with connection(thread_id=accepted["thread_id"]) as socket, asyncio.timeout(10):
            resumed = json.loads(await socket.recv())
            assert resumed["type"] == "accepted" and resumed["thread_id"] == accepted["thread_id"]
            assert resumed["run_id"] != accepted["run_id"]
            assert json.loads(await socket.recv())["type"] == "ready"
            await socket.send('{"type":"stop"}')
            assert json.loads(await socket.recv())["type"] == "sealed"

        finished = await runs_kit.get_run(service, resumed["run_id"])
        assert finished["status"] == "completed" and finished["attempts"] == 1


async def test_webrtc_rejects_data_channels_and_hangs_up_when_sideband_fails(settings, serve, runs_kit, monkeypatch):
    provider = ScriptedWebRTCProvider()
    provider.attach_error = ServiceError("conflict", "Sideband failed")
    monkeypatch.setattr(OpenAIRealtimeModel, "answer_webrtc_offer", provider.answer)
    monkeypatch.setattr(OpenAIRealtimeModel, "connect_webrtc", provider.attach)
    monkeypatch.setattr(OpenAIRealtimeModel, "hang_up", provider.hang_up)
    async with serve(role="all", settings=settings) as service:
        await runs_kit.pause_sweeps(service)
        agent_view = await create_voice_agent(service, runs_kit)
        bearer = await runs_kit.bearer(service)
        async with serve_http(service.app, lifespan="off") as url, asyncio.timeout(15):
            for sdp in (
                OPENAI_AUDIO_OFFER + " m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n",
                OPENAI_AUDIO_OFFER,
            ):
                response = await service.client.post(
                    f"{service.api}/realtime/sessions",
                    headers=bearer,
                    json={"agent_id": agent_view["id"], "transport": "webrtc"},
                )
                assert response.status_code == 201, response.text
                ticket = response.json()
                socket_url = url.replace("http://", "ws://", 1) + ticket["websocket_path"]
                async with connect(socket_url, subprotocols=[ticket["subprotocol"], ticket["ticket"]]) as socket:
                    await socket.send(json.dumps({"type": "offer", "sdp": sdp}))
                    first = json.loads(await socket.recv())
                    if sdp != OPENAI_AUDIO_OFFER:
                        assert "audio-only" in first["message"]
                        assert (await service.client.get(f"{service.api}/threads")).json()["items"] == []
                        continue
                    assert first["type"] == "accepted"
                    assert json.loads(await socket.recv())["type"] == "answer"
                    assert json.loads(await socket.recv())["type"] == "error"
                    assert (await runs_kit.get_run(service, first["run_id"]))["status"] == "failed"
                    assert provider.hangups == 1
                    run_id = first["run_id"]
                    async with transaction(service.runtime.storage) as db:
                        assert (
                            await db.scalar(
                                select(RealtimeCallRow.run_id).where(
                                    RealtimeCallRow.run_id == run_id, RealtimeCallRow.provider_session.is_(None)
                                )
                            )
                            == run_id
                        )
                        # Previously a successful hangup could persist JSON null instead of SQL NULL.
                        await db.execute(
                            update(RealtimeCallRow)
                            .where(RealtimeCallRow.run_id == run_id)
                            .values(provider_session=JSON.NULL)
                        )
                    await realtime_cleanup.reconcile(service.runtime)
                    async with short_session(service.runtime.storage) as db:
                        assert await db.get(RealtimeCallRow, run_id) is None
                    assert provider.hangups == 1


async def test_provider_call_defers_only_cleanup_errors(monkeypatch):
    from a13n_service.runs.attempts import LeaseLost

    runtime, lease, model = Mock(), Mock(), Mock()
    transaction = Mock(side_effect=OSError("Database is unavailable"))
    monkeypatch.setattr(realtime_cleanup, "transaction", transaction)

    await realtime_cleanup.provider_call(runtime, lease, model, None)
    with pytest.raises(OSError):
        await realtime_cleanup.provider_call(runtime, lease, model, "rtc_call")
    transaction.side_effect = LeaseLost()
    with pytest.raises(LeaseLost):
        await realtime_cleanup.provider_call(runtime, lease, model, None)


@pytest.mark.parametrize(
    ("api", "adapter"), [("openai.realtime", OpenAIRealtimeModel), ("azure.realtime", AzureRealtimeModel)]
)
async def test_orphaned_webrtc_call_survives_interrupted_cleanup(executing, runs_kit, monkeypatch, api, adapter):
    outcomes = Mock()
    monkeypatch.setattr(realtime_cleanup, "ORPHAN_HANGUPS", outcomes)
    service = executing
    await runs_kit.pause_sweeps(service)
    provider = ScriptedWebRTCProvider()
    monkeypatch.setattr("a13n_harness.live._WEBRTC_HANGUP_SECONDS", 0)
    monkeypatch.setattr(adapter, "answer_webrtc_offer", provider.answer)

    @asynccontextmanager
    async def attach(model, session, **kwargs):
        async with short_session(service.runtime.storage) as db:
            run = await db.get_one(RunRow, ticket["run_id"])
            attempt = await db.get_one(AttemptRow, run.current_attempt_id)
            assert attempt.status == "running" and attempt.harness_run_id
        async with provider.attach(session, **kwargs) as connected:
            yield connected

    async def stalled_hangup(session):
        await asyncio.Event().wait()

    monkeypatch.setattr(adapter, "connect_webrtc", attach)
    hangup = AsyncMock(side_effect=stalled_hangup)
    monkeypatch.setattr(adapter, "hang_up", hangup)
    voice = await create_voice_agent(service, runs_kit, api)
    response = await service.client.post(
        f"{service.api}/realtime/sessions", json={"agent_id": voice["id"], "transport": "webrtc"}
    )
    assert response.status_code == 201, response.text
    ticket = response.json()
    async with serve_http(service.app, lifespan="off") as url, asyncio.timeout(15):
        async with connect(
            url.replace("http://", "ws://") + ticket["websocket_path"],
            subprotocols=[ticket["subprotocol"], ticket["ticket"]],
        ) as socket:
            await socket.send(json.dumps({"type": "offer", "sdp": OPENAI_AUDIO_OFFER}))
            assert json.loads(await socket.recv())["type"] == "accepted"
            assert json.loads(await socket.recv())["type"] == "answer"
            assert json.loads(await socket.recv())["type"] == "ready"
            await socket.send('{"type":"stop"}')
            terminal = [json.loads(frame) async for frame in socket]
            assert terminal[-1]["status"] == "completed"
    run_id = ticket["run_id"]
    hangup.assert_awaited_once()
    async with short_session(service.runtime.storage) as db:
        run = await db.get_one(RunRow, run_id)
        assert run.status == "completed" and run.checkpoint

    model = (await service.client.get(f"{service.api}/models/voice")).json()
    provider_url = f"{service.api}/model-providers/{model['provider_id']}"
    saved = await service.client.get(provider_url)
    changed = await service.client.patch(
        provider_url,
        headers={"if-match": saved.headers["etag"]},
        json={
            "config": {**saved.json()["config"], "session_affinity_header": "x-thread"},
            "extra_headers": {"x-inference": "enabled"},
        },
    )
    assert changed.status_code == 200, changed.text

    hangup.reset_mock()
    entered = asyncio.Event()

    async def interrupted(session):
        assert session.session_id == provider.session.session_id
        entered.set()
        await asyncio.Event().wait()

    hangup.side_effect = interrupted
    async with asyncio.timeout(10):
        sweep = asyncio.create_task(realtime_cleanup.reconcile(service.runtime))
        try:
            await entered.wait()
            await realtime_cleanup.reconcile(service.runtime)
            assert hangup.await_count == 1
        finally:
            sweep.cancel()
            await asyncio.gather(sweep, return_exceptions=True)

    async def retry_now():
        async with transaction(service.runtime.storage) as db:
            call = await db.get_one(RealtimeCallRow, run_id)
            assert call.provider_session and call.hangup_retry_at
            call.hangup_retry_at = None

    outcomes.add.assert_not_called()  # Cancelling the sweep leaves the cleanup outcome unknown.
    await retry_now()
    hangup.side_effect = OSError("Provider temporarily unavailable")
    await realtime_cleanup.reconcile(service.runtime)
    outcomes.add.assert_called_once_with(1, {"result": "failed"})
    await retry_now()
    hangup.side_effect = None
    await realtime_cleanup.reconcile(service.runtime)
    outcomes.add.assert_called_with(1, {"result": "succeeded"})
    assert outcomes.add.call_count == 2
    assert hangup.await_count == 3
    assert all(args.args[0].session_id == provider.session.session_id for args in hangup.await_args_list)
    async with short_session(service.runtime.storage) as db:
        assert await db.get(RealtimeCallRow, run_id) is None


async def test_app_realtime_rejects_expired_tickets_and_closes_revoked_connections(
    settings, serve, runs_kit, monkeypatch
):
    settings = settings.model_copy(
        update={
            "worker": settings.worker.model_copy(update={"authority_seconds": 1.0}),
        }
    )
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    realtime = import_module("a13n_service.runs.realtime")
    async with serve(role="all", settings=settings) as service:
        agent_view = await create_voice_agent(service, runs_kit)
        issued = await service.client.post(
            "/api/v1/users/me/keys",
            json={"name": "voice", "workspace_id": service.tenant.workspace_id},
        )
        assert issued.status_code == 201, issued.text
        key = issued.json()["key"]
        bearer = {"authorization": f"Bearer {issued.json()['secret']}"}
        endpoint = f"{service.api}/realtime/sessions"
        body = {"agent_id": agent_view["id"], "audio": False}
        response = await service.client.post(endpoint, headers=bearer, json=body)
        assert response.status_code == 201, response.text
        ticket = response.json()
        with monkeypatch.context() as expired:
            expired.setattr(realtime, "TICKET_SECONDS", 0)
            response = await service.client.post(endpoint, headers=bearer, json=body)
        assert response.status_code == 201, response.text
        stale = response.json()
        async with serve_http(service.app, lifespan="off") as url, asyncio.timeout(15):
            socket_url = url.replace("http://", "ws://", 1) + ticket["websocket_path"]
            protocols = [ticket["subprotocol"], ticket["ticket"]]
            wrong_workspace = socket_url.replace(service.tenant.workspace_id, "ws_00000000000000000000")
            with pytest.raises(InvalidStatus):
                async with connect(wrong_workspace, subprotocols=protocols):
                    pytest.fail("A ticket cannot open another workspace")
            with pytest.raises(InvalidStatus):
                async with connect(socket_url, subprotocols=[stale["subprotocol"], stale["ticket"]]):
                    pytest.fail("An expired ticket cannot open a connection")
            spare = await service.client.post(endpoint, headers=bearer, json=body)
            assert spare.status_code == 201
            unused = spare.json()
            async with connect(socket_url, subprotocols=protocols) as socket:
                assert json.loads(await socket.recv())["type"] == "accepted"
                assert json.loads(await socket.recv())["type"] == "ready"
                with pytest.raises(InvalidStatus):
                    async with connect(socket_url, subprotocols=protocols):
                        pytest.fail("A used ticket cannot open a second connection")
                revoked = await service.client.delete(
                    f"/api/v1/users/me/keys/{key['id']}",
                    headers=runs_kit.if_match(key),
                )
                assert revoked.status_code == 200, revoked.text
                assert json.loads(await socket.recv())["type"] == "error"
                with pytest.raises(ConnectionClosedError):
                    await socket.recv()
            with pytest.raises(InvalidStatus):
                async with connect(socket_url, subprotocols=[unused["subprotocol"], unused["ticket"]]):
                    pytest.fail("A ticket cannot outlive the credential that issued it")


async def test_service_agent_can_run_realtime_from_a_thread_checkpoint(
    executing, scripted_model, runs_kit, monkeypatch
):
    service_agent = await runs_kit.create_agent(executing, scripted_model, instructions="Help with order tracking.")
    original_resolve = agent.resolve
    resolved_agents = []

    async def capture_resolution(*args, **kwargs):
        resolved = await original_resolve(*args, **kwargs)
        resolved_agents.append(resolved)
        return resolved

    # Keep the worker's real authorization and definition resolution.
    with monkeypatch.context() as patch:
        patch.setattr(agent, "resolve", capture_resolution)
        scripted_model.say("I can check order 42.")
        submitted = await runs_kit.start_thread(executing, service_agent, "My order number is 42.")
        run = await runs_kit.sealed(executing, submitted["run"]["id"])
    assert run["status"] == "completed"
    (resolved,) = resolved_agents
    await scripted_model.request()

    runtime = executing.runtime
    async with short_session(runtime.storage) as session:
        row = await session.get_one(RunRow, run["id"])
        pointer = checkpoints.StatePointer.model_validate(row.checkpoint)
    saved = await checkpoints.load_state(runtime.objects, pointer)
    assert saved is not None

    def build_agent(selected):
        return agent.build(selected, capabilities=lambda _: [], plugins=runtime.plugins, instrumentation=None)

    realtime_agent = replace(
        resolved,
        model=replace(
            resolved.model,
            provider=replace(resolved.model.provider, config={}),
            config=resolved.model.config.model_copy(
                update={"model_api": "openai.realtime", "model_name": "gpt-realtime-2.1"}
            ),
        ),
    )
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    async with (
        asyncio.timeout(10),
        agent.open_realtime(
            runtime,
            realtime_agent,
            build_agent(realtime_agent),
            bindings=RunBindings.embedded(),
            previous_state=saved.harness,
        ) as stream,
        stream,
    ):
        assert stream.thread_id == saved.harness.thread_id
        assert "My order number is 42." in str(provider.messages)
        await provider.connection.incoming.put(OutputTranscript("Your order has shipped.", is_final=True))
        await provider.connection.incoming.put(ResponseDone())
        async for item in stream:
            if isinstance(item, HarnessEvent) and isinstance(item.event, RealtimeTurnCompleteEvent):
                await stream.close()

    assert stream.result is not None and stream.result.status == "completed"
    updated = saved.model_copy(update={"harness": await stream.export_state()})
    restored = checkpoints.RunState.model_validate_json(updated.to_json_bytes())

    scripted_model.say("Tracking will follow.")
    async with AsyncExitStack() as stack:
        configuration = RunConfiguration.model_validate(run["options"]["configuration"])
        models = await agent.open_models(stack, runtime, resolved, configuration=configuration)
        ordinary = await build_agent(resolved).run(
            "What happens next?",
            previous_state=restored.harness,
            bindings=RunBindings.embedded(
                configuration=configuration, model_resolver=agent.model_resolver(resolved, models)
            ),
        )
    assert ordinary.output == "Tracking will follow."
    request = await scripted_model.request()
    assert "Your order has shipped." in str(request["messages"])


async def test_concurrent_redemptions_on_two_controls(service, service_app, settings, runs_kit, realtime_agent):
    from a13n_service.infra.crypto import secret_hash
    from a13n_service.runs.realtime import ConnectionTicket, _redeem, _stop_abandoned
    from a13n_service.runs.tables import RealtimeTicketRow

    endpoint = f"{service.api}/realtime/sessions"
    workspace = service.tenant.workspace_id

    async def mint(thread=None):
        body = {"agent_id": realtime_agent["id"]}
        if thread:
            body["thread_id"] = thread
        response = await service.client.post(endpoint, json=body)
        assert response.status_code == 201, response.text
        raw = response.json()["ticket"]
        async with short_session(service.runtime.storage) as session:
            row = await session.get_one(RealtimeTicketRow, secret_hash(raw))
            return raw, ConnectionTicket.model_validate(row.request)

    async def race(runtimes, tickets):
        results = await asyncio.gather(
            *(_redeem(runtime, workspace, *ticket) for runtime, ticket in zip(runtimes, tickets, strict=True)),
            return_exceptions=True,
        )
        assert results.count(None) == 1
        return next(error for error in results if isinstance(error, ServiceError))

    second = service_app(role="control", settings=settings)
    async with second.router.lifespan_context(second):
        runtimes = service.runtime, second.state.runtime
        ticket = await mint()
        assert (await race(runtimes, (ticket, ticket))).code == "unauthenticated"
        await _stop_abandoned(service.runtime, workspace, ticket[1].run_id)
        tickets = await asyncio.gather(mint(ticket[1].thread_id), mint(ticket[1].thread_id))
        assert (await race(runtimes, tickets)).code == "conflict"
        async with short_session(service.runtime.storage) as session:
            assert (
                await session.scalar(
                    select(func.count()).select_from(RunRow).where(RunRow.thread_id == ticket[1].thread_id)
                )
                == 2
            )


@pytest.mark.parametrize("missing_side", ["control", "worker"])
async def test_realtime_pipe_detects_expired_peer_heartbeat(redis_url: str, missing_side: str) -> None:
    async with Redis.from_url(redis_url) as redis, AsyncExitStack() as stack:
        control = Pipe(Bridge(redis), "run_heartbeat", side="control")
        worker = Pipe(Bridge(redis), "run_heartbeat", side="worker")
        control.attempt_id = worker.attempt_id = "att_heartbeat"
        control.peer = worker.bridge.id
        worker.peer = worker.control_id = control.bridge.id
        for pipe in (control, worker):
            stack.push_async_callback(pipe.bridge.close)
            await stack.enter_async_context(pipe.subscribe())
        missing, remaining = (control, worker) if missing_side == "control" else (worker, control)
        async with asyncio.timeout(5):
            async with remaining.handshake():
                await missing.send(b"ping")
                await missing.send(b"ready")
                assert await remaining.receive() == b"ready"

            # A dead process sends no close marker. Let its last Redis heartbeat expire.
            with pytest.raises(TransportError, match="realtime transport is unavailable"):
                await remaining.receive()


async def test_control_delivery_with_saturated_pcm(service):
    first = service.runtime.realtime_bridge
    other = Bridge(first.redis)
    try:
        control = Pipe(first, "run_pressure", side="control")
        worker = Pipe(other, "run_pressure", side="worker")
        control.attempt_id = worker.attempt_id = "att_pressure"
        control.peer = other.id
        worker.peer = worker.control_id = first.id
        async with control.subscribe(), worker.subscribe(), asyncio.timeout(5):
            for seq in range(1, 129):
                await worker.send(b"b" + seq.to_bytes(2) * 480)
            # Publication and delivery use separate Redis connections. Wait for the
            # listener's notification without draining the queue under test.
            while True:
                control.wake.clear()
                if control.audio and control.audio[-1].endswith((128).to_bytes(2)):
                    break
                await control.wake.wait()
            assert len(control.audio) == 32
            assert await control.receive() == b"b" + (97).to_bytes(2) * 480
            for frame in (b'j{"type":"approval","call_id":"one","approve":true}', b"stop"):
                await control.send(frame)
                assert await worker.receive() == frame
            sealed = b'j{"type":"sealed","status":"completed"}'
            await worker.send(sealed)
            while (frame := await control.receive()) != sealed:
                assert frame.startswith(b"b")
            await control.shutdown()
            assert await worker.receive() == b"closed"
    finally:
        await other.close()


async def test_crash_before_notice_checkpoint_redelivers_on_reconnect(
    settings, serve, service_app, runs_kit, monkeypatch
):
    from a13n_service.runs import inbox
    from a13n_service.runs.execute import _Attempt
    from a13n_service.runs.tables import InboxEntryRow, ThreadRow

    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    calls = []

    def lookup() -> str:
        calls.append("lookup")
        return "receipt created"

    build = agent.build

    def with_tool(root, *, capabilities, **kwargs):
        return build(root, capabilities=lambda node: [*capabilities(node), Capability(tools=[lookup])], **kwargs)

    monkeypatch.setattr(agent, "build", with_tool)
    opening_started = asyncio.Event()
    deliver_opening = asyncio.Event()
    opening_delivered = asyncio.Event()
    readiness = []
    send = provider.connection.send
    emit = realtime.Channel.emit

    async def hold_opening(content):
        if "opening draft" not in str(content):
            return await send(content)
        assert "tool_receipt" in str(content)
        opening_started.set()
        await deliver_opening.wait()
        result = await send(content)
        opening_delivered.set()
        return result

    def note_ready(channel, frame):
        if isinstance(frame, dict) and frame.get("type") == "ready" and channel.draft == "opening draft":
            readiness.append(opening_delivered.is_set())
        emit(channel, frame)

    monkeypatch.setattr(provider.connection, "send", hold_opening)
    monkeypatch.setattr(realtime.Channel, "emit", note_ready)
    original = _Attempt._commit_cut
    staged = asyncio.Event()
    allow = asyncio.Event()

    async def hold(attempt, *args, **kwargs):
        if attempt.offers.open and not allow.is_set():
            staged.set()
            await allow.wait()
        return await original(attempt, *args, **kwargs)

    monkeypatch.setattr(_Attempt, "_commit_cut", hold)
    async with serve(role="control", settings=settings) as service:
        await runs_kit.pause_sweeps(service)
        worker = service_app(role="worker", settings=settings)
        async with (
            worker.router.lifespan_context(worker),
            serve_http(service.app, lifespan="off") as url,
            asyncio.timeout(30),
        ):
            agent_view = await create_voice_agent(service, runs_kit)
            body = {"agent_id": agent_view["id"]}
            for attempt in range(2):
                response = await service.client.post(f"{service.api}/realtime/sessions", json=body)
                assert response.status_code == 201, response.text
                ticket = response.json()
                async with connect(
                    url.replace("http://", "ws://") + ticket["websocket_path"],
                    subprotocols=[ticket["subprotocol"], ticket["ticket"]],
                ) as socket:
                    assert json.loads(await socket.recv())["type"] == "accepted"
                    if attempt == 1:
                        await opening_started.wait()
                        deliver_opening.set()
                    assert json.loads(await socket.recv())["type"] == "ready"
                    if attempt == 1:
                        assert readiness == [True], "Reconnected call became ready before delivering the opening draft"
                    if attempt == 0:
                        body.update(thread_id=ticket["thread_id"], draft="opening draft")
                        # Capture the completion of one independent tool operation.
                        await provider.connection.incoming.put(
                            ToolCall("call_lookup", tool_name="lookup", args="{}", response_usage_follows=True)
                        )
                        await provider.connection.incoming.put(ResponseDone())
                        result = await provider.connection.outgoing.get()
                        assert isinstance(result, ToolResult) and result.output == "receipt created"
                        await provider.connection.incoming.put(ResponseDone())
                        async with transaction(service.runtime.storage) as session:
                            thread = await session.get_one(ThreadRow, ticket["thread_id"], with_for_update=True)
                            run = await session.get_one(RunRow, ticket["run_id"])
                            entry = await inbox.append_tool_result(
                                session, thread, run, {"execution_id": "tool_receipt", "status": "succeeded"}
                            )
                            notice_id = entry.id
                            service.runtime.mailbox.notify(session, entry)
                    while "tool_receipt" not in str(await provider.connection.outgoing.get()):
                        pass
                    if attempt == 0:
                        await staged.wait()
                        async with short_session(service.runtime.storage) as session:
                            run = await session.get_one(RunRow, ticket["run_id"])
                            attempt_id = run.current_attempt_id
                        task = next(task for task in asyncio.all_tasks() if task.get_name() == f"attempt-{attempt_id}")
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                        async with transaction(service.runtime.storage) as session:
                            await session.execute(
                                update(AttemptRow)
                                .where(AttemptRow.id == attempt_id)
                                .values(lease_expires_at=func.now())
                            )
                        expirer = LeaseExpirer(service.runtime, batch=10)
                        while True:
                            await expirer()
                            async with short_session(service.runtime.storage) as session:
                                if (await session.get_one(RunRow, ticket["run_id"])).status == "failed":
                                    assert (await session.get_one(InboxEntryRow, notice_id)).status == "pending"
                                    break
                            await asyncio.sleep(0.05)
                        allow.set()
                    else:
                        # The mic is usable before the opening reply completes.
                        pcm = bytes(960)
                        await socket.send(pcm)
                        audio = await provider.connection.outgoing.get()
                        assert isinstance(audio, BinaryAudio) and audio.data == pcm
                        await socket.send('{"type":"stop"}')
                        terminal = [json.loads(frame) async for frame in socket]
                        assert terminal[-1]["type"] == "sealed"
            async with short_session(service.runtime.storage) as session:
                notice = await session.get_one(InboxEntryRow, notice_id)
                assert notice.status == "consumed" and notice.incorporated_checkpoint_seq is not None
                assert notice.assigned_run_id == ticket["run_id"]
            visible = runs_kit.texts(await runs_kit.items(service, ticket["run_id"]))
            assert [text for role, text in visible if role == "user"] == ["opening draft"]
            assert all("tool_receipt" not in text for _, text in visible)
            assert calls == ["lookup"]


async def test_approval_close_straddles_dispatch_gate(settings, serve, service_app, runs_kit, monkeypatch):
    from a13n_harness.live import HarnessLiveStream
    from a13n_service.runs.boundaries import Boundaries
    from pydantic_ai.messages import ToolReturnPart

    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    build = agent.build
    original = Boundaries.before_tool_execute
    close = HarnessLiveStream.close
    settings = settings.model_copy(update={"worker": settings.worker.model_copy(update={"scan_seconds": 0.015})})
    async with serve(role="control", settings=settings) as service:
        worker = service_app(role="worker", settings=settings)
        async with (
            worker.router.lifespan_context(worker),
            serve_http(service.app, lifespan="off") as url,
            asyncio.timeout(30),
        ):
            voice = await create_voice_agent(service, runs_kit)

            async def run_case(after_dispatch: bool, requires_approval: bool) -> None:
                provider = ScriptedRealtimeProvider()
                dispatched = asyncio.Event()
                gate = asyncio.Event()
                resume = asyncio.Event()
                ended = asyncio.Event()
                close_requested = asyncio.Event()
                usage = None

                async def lookup_order() -> str:
                    dispatched.set()
                    try:
                        await asyncio.Event().wait()
                        raise AssertionError("unreachable")
                    finally:
                        ended.set()

                def with_tool(root, *, capabilities, **kwargs):
                    return build(
                        root,
                        capabilities=lambda node: [
                            *capabilities(node),
                            Capability(tools=[Tool(lookup_order, requires_approval=requires_approval)]),
                        ],
                        **kwargs,
                    )

                async def pause(boundary, ctx, *, call, tool_def, args):
                    nonlocal usage
                    usage = ctx.usage
                    if boundary.before_dispatch and not after_dispatch:
                        verify = boundary.before_dispatch

                        async def hold(call_id):
                            gate.set()
                            await close_requested.wait()
                            try:
                                return await verify(call_id)
                            finally:
                                resume.set()

                        boundary.before_dispatch = hold
                    return await original(boundary, ctx, call=call, tool_def=tool_def, args=args)

                async def close_after_gate(stream):
                    # Let the dispatch hook observe a closed channel while the native session is still open.
                    close_requested.set()
                    await resume.wait()
                    await close(stream)

                with monkeypatch.context() as patch:
                    patch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
                    patch.setattr(agent, "build", with_tool)
                    patch.setattr(Boundaries, "before_tool_execute", pause)
                    if not after_dispatch:
                        patch.setattr(HarnessLiveStream, "close", close_after_gate)
                    response = await service.client.post(
                        f"{service.api}/realtime/sessions", json={"agent_id": voice["id"]}
                    )
                    ticket = response.json()
                    async with connect(
                        url.replace("http://", "ws://") + ticket["websocket_path"],
                        subprotocols=[ticket["subprotocol"], ticket["ticket"]],
                    ) as ws:
                        assert json.loads(await ws.recv())["type"] == "accepted"
                        assert json.loads(await ws.recv())["type"] == "ready"
                        await provider.connection.incoming.put(
                            ToolCall("call_order", tool_name="lookup_order", args="{}", response_usage_follows=True)
                        )
                        await provider.connection.incoming.put(ResponseDone())
                        if requires_approval:
                            assert json.loads(await ws.recv())["type"] == "approval_required"
                            await ws.send('{"type":"approval","call_id":"call_order","approve":true}')
                        await (dispatched if after_dispatch else gate).wait()
                        if after_dispatch:
                            response = await service.client.post(f"{service.api}/runs/{ticket['run_id']}/cancel")
                            assert response.status_code == 200
                            await runs_kit.sealed(service, ticket["run_id"])
                    run = await runs_kit.sealed(service, ticket["run_id"])
                    assert run["status"] == ("cancelled" if after_dispatch else "completed")
                    assert dispatched.is_set() == after_dispatch
                    if after_dispatch:
                        assert ended.is_set()
                    else:
                        assert usage is not None and usage.tool_calls == 0
                        async with short_session(service.runtime.storage) as db:
                            row = await db.get_one(RunRow, run["id"])
                            pointer = checkpoints.StatePointer.model_validate(row.checkpoint)
                        state = await checkpoints.load_state(service.runtime.objects, pointer)
                        assert state is not None
                        assert [
                            part.outcome
                            for message in state.harness.message_history
                            for part in message.parts
                            if isinstance(part, ToolReturnPart) and part.tool_call_id == "call_order"
                        ] == ["interrupted"]
                    items = await runs_kit.items(service, ticket["run_id"])
                    item = next(i for i in items["items"] if i["content"].get("toolCallId") == "call_order")
                    assert item["content"]["outcome"] == ("interrupted" if after_dispatch else "expired")

            for after_dispatch, requires_approval in [(False, True), (True, True), (False, False)]:
                await run_case(after_dispatch, requires_approval)


async def test_provider_reconnect_expires_pending_approval_without_running_tool(executing, runs_kit, monkeypatch):
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    lookup = Mock()

    async def lookup_order() -> str:
        lookup()
        return "order found"

    build = agent.build

    def with_tool(root, *, capabilities, **kwargs):
        return build(
            root,
            capabilities=lambda node: [
                *capabilities(node),
                Capability(tools=[Tool(lookup_order, requires_approval=True)]),
            ],
            **kwargs,
        )

    monkeypatch.setattr(agent, "build", with_tool)
    voice = await create_voice_agent(executing, runs_kit)
    response = await executing.client.post(f"{executing.api}/realtime/sessions", json={"agent_id": voice["id"]})
    assert response.status_code == 201, response.text
    ticket = response.json()
    async with (
        serve_http(executing.app, lifespan="off") as url,
        connect(
            url.replace("http://", "ws://") + ticket["websocket_path"],
            subprotocols=[ticket["subprotocol"], ticket["ticket"]],
        ) as socket,
        asyncio.timeout(15),
    ):
        assert json.loads(await socket.recv())["type"] == "accepted"
        assert json.loads(await socket.recv())["type"] == "ready"
        await provider.connection.incoming.put(
            ToolCall("call_order", tool_name="lookup_order", args="{}", response_usage_follows=True)
        )
        await provider.connection.incoming.put(ResponseDone())
        approval = json.loads(await socket.recv())
        assert approval["type"] == "approval_required" and approval["call_id"] == "call_order"

        await provider.connection.incoming.put(RealtimeSessionReconnectEvent(state_restored=False))
        assert json.loads(await socket.recv()) == {"type": "approval_expired", "call_id": "call_order"}
        await socket.send('{"type":"approval","call_id":"call_order","approve":true}')
        await socket.send('{"type":"stop"}')
        assert json.loads(await socket.recv())["type"] == "sealed"

    run = await runs_kit.sealed(executing, ticket["run_id"])
    assert run["status"] == "completed"
    lookup.assert_not_called()
    items = await runs_kit.items(executing, run["id"])
    tool = next(i for i in items["items"] if i["content"].get("toolCallId") == "call_order")
    assert tool["content"]["outcome"] == "expired"


async def test_missed_sealed_receipt_recovers_via_http(settings, serve, service_app, runs_kit, monkeypatch):
    from a13n_service.runs.realtime_transport import Pipe

    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    send = Pipe.send
    dropped = asyncio.Event()

    async with serve(role="control", settings=settings) as service:

        async def drop_receipt(pipe, frame):
            if frame.startswith(b"j") and (event := json.loads(frame[1:]))["type"] == "sealed":
                run = await runs_kit.get_run(service, event["run_id"])
                assert run["status"] == event["status"] == "completed"
                dropped.set()
                return
            await send(pipe, frame)

        monkeypatch.setattr(Pipe, "send", drop_receipt)
        worker = service_app(role="worker", settings=settings)
        async with (
            worker.router.lifespan_context(worker),
            serve_http(service.app, lifespan="off") as url,
            asyncio.timeout(15),
        ):
            agent_view = await create_voice_agent(service, runs_kit)
            body = {"agent_id": agent_view["id"]}
            response = await service.client.post(f"{service.api}/realtime/sessions", json=body)
            assert response.status_code == 201, response.text
            ticket = response.json()
            async with connect(
                url.replace("http://", "ws://") + ticket["websocket_path"],
                subprotocols=[ticket["subprotocol"], ticket["ticket"]],
            ) as socket:
                assert json.loads(await socket.recv())["type"] == "accepted"
                assert json.loads(await socket.recv())["type"] == "ready"
                await socket.send('{"type":"stop"}')
                async for frame in socket:
                    assert json.loads(frame)["type"] != "sealed"
            assert dropped.is_set()
            run = await runs_kit.get_run(service, ticket["run_id"])
            assert run["status"] == "completed"
            eligibility = await service.client.get(
                f"{service.api}/realtime", params={**body, "thread_id": ticket["thread_id"]}
            )
            assert eligibility.json()["can_start"]


async def test_handshake_refusal_preserves_error_envelope_without_starting_a_run(service, realtime_agent, monkeypatch):
    from redis.exceptions import ConnectionError as RedisConnectionError

    async with serve_http(service.app, lifespan="off") as url:
        for code, status in (("unavailable", 503), ("forbidden", 403)):
            response = await service.client.post(
                f"{service.api}/realtime/sessions", json={"agent_id": realtime_agent["id"]}
            )
            assert response.status_code == 201 and response.headers["cache-control"] == "no-store"
            ticket = response.json()
            with monkeypatch.context() as patch:
                if code == "forbidden":
                    patch.setattr(
                        realtime, "_connection_principal", AsyncMock(side_effect=ServiceError(code, "Access revoked"))
                    )
                else:
                    patch.setattr(
                        service.runtime.realtime_bridge.redis, "ping", AsyncMock(side_effect=RedisConnectionError())
                    )
                with pytest.raises(InvalidStatus) as denied:
                    async with connect(
                        url.replace("http://", "ws://") + ticket["websocket_path"],
                        subprotocols=[ticket["subprotocol"], ticket["ticket"]],
                    ):
                        pytest.fail("The handshake must refuse redemption")
            assert denied.value.response.status_code == status
            assert json.loads(denied.value.response.body)["error"]["code"] == code
            async with short_session(service.runtime.storage) as session:
                assert await session.get(RunRow, ticket["run_id"]) is None


def test_realtime_settings_expose_inference_and_protect_service_owned_fields():
    from a13n_service.providers.model_settings import check_settings, settings_schema

    schema = settings_schema("openai.realtime")
    assert check_settings(schema, {"max_tokens": 256}, field="settings") == {"max_tokens": 256}
    for key in ("instructions", "tools", "api_key", "extra_headers", "transport"):
        with pytest.raises(ServiceError):
            check_settings(schema, {key: "override"}, field="settings")


async def test_voice_fork_redeems_into_a_new_thread_at_the_selected_checkpoint(executing, runs_kit, monkeypatch):
    from a13n_service.app_provenance import AppProvenance
    from a13n_service.runs.sessions import new_session
    from a13n_service.runs.threads import new_thread

    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    agent_view = await create_voice_agent(executing, runs_kit)
    api = executing.api
    client = executing.client

    async with serve_http(executing.app, lifespan="off") as url, asyncio.timeout(35):

        async def talk(text, **selection):
            response = await client.post(
                f"{api}/realtime/sessions",
                json={
                    "agent_id": agent_view["id"],
                    "draft": text,
                    **selection,
                },
            )
            assert response.status_code == 201, response.text
            ticket = response.json()
            if "fork_run_id" in selection:
                assert (await client.get(f"{api}/threads/{ticket['thread_id']}")).status_code == 404
            async with connect(
                url.replace("http://", "ws://") + ticket["websocket_path"],
                subprotocols=[ticket["subprotocol"], ticket["ticket"]],
            ) as socket:
                assert json.loads(await socket.recv())["type"] == "accepted"
                assert json.loads(await socket.recv())["type"] == "ready"
                before = str(provider.messages)
                assert await provider.connection.outgoing.get() == text
                await provider.connection.incoming.put(OutputTranscript("Acknowledged", is_final=True))
                await provider.connection.incoming.put(ResponseDone())
                assert json.loads(await socket.recv())["type"] == "transcript"
                await socket.send('{"type":"stop"}')
                events = [json.loads(frame) async for frame in socket]
                assert events[-1]["status"] == "completed"
            return await runs_kit.get_run(executing, ticket["run_id"]), before

        tenant = executing.tenant
        provenance = AppProvenance("voice-app", {"instance": "one"})
        owner = new_session(tenant.organization_id, tenant.workspace_id, tenant.principal_id, provenance=provenance)
        thread = new_thread(owner, mcp_headers={})
        async with transaction(executing.runtime.storage) as db:
            db.add_all((owner, thread))
        root, _ = await talk("Original branch point", thread_id=thread.id)
        invalid_selection = await client.get(
            f"{api}/realtime", params={"agent_id": agent_view["id"], "fork_run_id": root["id"], "model": "other"}
        )
        assert invalid_selection.status_code == 400
        assert invalid_selection.json()["error"]["details"]["fields"][0]["field"] == "model"
        newer, _ = await talk("Later source message", thread_id=root["thread_id"])
        branch, inherited = await talk("New branch message", fork_run_id=root["id"])
        assert branch["session_id"] == root["session_id"] and branch["thread_id"] != root["thread_id"]
        assert branch["trigger"] == "realtime" and branch["lineage"] == "fork" and branch["parent_run_id"] == root["id"]
        for run in (root, newer, branch):
            assert run["app_id"] == "voice-app" and run["trigger_app_id"] is None
        async with short_session(executing.runtime.storage) as db:
            for run in (newer, branch):
                assert (await db.get_one(RunRow, run["id"])).app_context == provenance.app_context
        assert branch["agent_revision_id"] == root["agent_revision_id"]
        assert "Original branch point" in inherited and "Later source message" not in inherited
        source_thread = (await client.get(f"{api}/threads/{root['thread_id']}")).json()
        assert source_thread["last_run_id"] == newer["id"]


async def test_stale_run_removed_during_reconcile_does_not_skip_next_run(settings, serve, runs_kit, monkeypatch):
    from datetime import timedelta

    from a13n_service.runs import realtime
    from a13n_service.runs.realtime import ConnectionTicket
    from a13n_service.runs.tables import RealtimeTicketRow

    async with serve(role="control", settings=settings) as service:
        await runs_kit.pause_sweeps(service)
        voice = await create_voice_agent(service, runs_kit)
        workspace = service.tenant.workspace_id
        ids = []
        for _ in range(2):
            response = await service.client.post(f"{service.api}/realtime/sessions", json={"agent_id": voice["id"]})
            assert response.status_code == 201
            raw = response.json()["ticket"]
            async with short_session(service.runtime.storage) as db:
                row = await db.get_one(RealtimeTicketRow, realtime.secret_hash(raw))
                ticket = ConnectionTicket.model_validate(row.request)
            await realtime._redeem(service.runtime, workspace, raw, ticket)
            ids.append(ticket.run_id)
        async with transaction(service.runtime.storage) as db:
            await db.execute(
                update(RunRow).where(RunRow.id.in_(ids)).values(available_at=func.now() - timedelta(minutes=1))
            )
        stop = realtime._stop_abandoned
        visited = []

        async def remove_first(runtime, workspace_id, run_id):
            visited.append(run_id)
            await stop(runtime, workspace_id, run_id if len(visited) > 1 else "run_missing")

        monkeypatch.setattr(realtime, "_stop_abandoned", remove_first)
        await realtime_cleanup.reconcile(service.runtime)
        assert set(visited) == set(ids)
        assert (await runs_kit.get_run(service, visited[1]))["status"] == "failed"


async def test_realtime_commands_do_not_acknowledge_or_retry_a_failed_send(monkeypatch):
    from a13n_service.runs.execute import _Attempt

    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    monkeypatch.setattr(ScriptedConnection, "transport_errors", (OSError,))
    monkeypatch.setattr(ScriptedConnection, "_can_reconnect", True)
    model = OpenAIRealtimeModel(
        "gpt-realtime", provider=OpenAIProvider(api_key="unused"), profile={"supports_output_truncation": False}
    )
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    channel = realtime.Channel("owner", "workspace")
    output = Mock()
    async with executable.live(model=model) as stream, asyncio.timeout(5):
        fail = AsyncMock(side_effect=OSError("disconnected"))
        monkeypatch.setattr(provider.connection, "send", fail)
        async with asyncio.TaskGroup() as tasks:
            receive = tasks.create_task(_Attempt._realtime_input(Mock(), stream, channel, output, tasks))
            for payload in (
                "text",
                realtime.Media(type="interrupt"),
                realtime.Media(type="audio_commit"),
                realtime.Media(type="input_discontinuity"),
            ):
                channel.incoming.put_nowait(payload)
                error = await channel.outgoing.get()
                assert error["type"] == "error" and error["code"] == "delivery_unconfirmed" and error["recoverable"]
            assert fail.await_count == 4
            output.realtime_input.assert_not_called()
            assert channel.outgoing.empty()
            receive.cancel()
        monkeypatch.setattr(ScriptedConnection, "_can_reconnect", False)
        channel.incoming.put_nowait("permanent")
        with pytest.raises(RealtimeError):
            await _Attempt._realtime_input(Mock(), stream, channel, output, tasks)
        await stream.close()
        async for _ in stream:
            pass


async def test_realtime_tool_boundary_restores_canonical_seed_at_tool_cut(monkeypatch):
    from a13n_service.runs.boundaries import Boundaries

    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAILiveModel, "connect", provider.connect)
    model = OpenAILiveModel("gpt-live", provider=OpenAIProvider(api_key="unused"))
    executable = HarnessBuilder().build(AgentDefinition(output_type=str, agent=AgentSpec()))
    image = BinaryImage(data=b"original", media_type="image/jpeg")
    state = HarnessState.new(message_history=[ModelRequest(parts=[UserPromptPart(["prompt", image])])])
    boundaries = Boundaries(dict)
    commit = AsyncMock()
    boundaries.freeze_display = Mock()
    async with executable.live(model=model, previous_state=state) as stream, boundaries.process(commit):
        boundaries.primary = stream.run_id
        boundaries.canonical_messages = stream.canonical_messages
        assert "[Media omitted]" in str(provider.messages)
        call = ToolCallPart("lookup", {}, "tool-1")
        cut = ModelResponse(parts=[call])
        assert stream._native_context is not None
        ctx = replace(stream._native_context, messages=[provider.messages[0], cut])
        await stream.send("later input", respond=False)
        await boundaries.before_tool_execute(ctx, call=call, tool_def=Mock(), args={})
        assert commit.await_args is not None
        staged = commit.await_args.args[0]
        assert staged.state.message_history == (*state.message_history, cut)
        assert "[Media omitted]" in str(ctx.messages[0])
        await stream.close()
        async for _ in stream:
            pass


async def test_realtime_continues_after_turn_compaction_publication_fails(
    executing, runs_kit, monkeypatch, scripted_model
):
    text = await runs_kit.create_model(executing, scripted_model)
    voice = await create_voice_agent(
        executing, runs_kit, compaction_model=text, background_compaction={"enabled": True}
    )
    provider = ScriptedRealtimeProvider()
    monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
    failed = asyncio.Event()

    async def fail_publish(runtime, owner, value):
        failed.set()
        raise OSError("Compaction storage unavailable")

    reserve = AsyncMock(wraps=compactions.reserve)
    monkeypatch.setattr(compactions, "reserve", reserve)
    monkeypatch.setattr(compactions, "publish", fail_publish)
    response = await executing.client.post(f"{executing.api}/realtime/sessions", json={"agent_id": voice["id"]})
    assert response.status_code == 201, response.text
    ticket = response.json()
    async with (
        asyncio.timeout(20),
        serve_http(executing.app, lifespan="off") as url,
        connect(
            url.replace("http://", "ws://") + ticket["websocket_path"],
            subprotocols=[ticket["subprotocol"], ticket["ticket"]],
        ) as socket,
    ):
        assert json.loads(await socket.recv())["type"] == "accepted"
        assert json.loads(await socket.recv())["type"] == "ready"
        await socket.send('{"type":"text","text":"Check order"}')
        assert await provider.connection.outgoing.get() == "Check order"
        await provider.connection.incoming.put(OutputTranscript("Order details " + "x" * 65536, is_final=True))
        await provider.connection.incoming.put(ResponseDone())
        assert json.loads(await socket.recv())["type"] == "transcript"
        await failed.wait()
        async with short_session(executing.runtime.storage) as session:
            assert (await session.get_one(RunRow, ticket["run_id"])).checkpoint is not None

        await socket.send('{"type":"text","text":"When will it arrive?"}')
        assert await provider.connection.outgoing.get() == "When will it arrive?"
        await provider.connection.incoming.put(OutputTranscript("Tomorrow", is_final=True))
        await provider.connection.incoming.put(ResponseDone())
        assert json.loads(await socket.recv())["text"] == "Tomorrow"
        await socket.send('{"type":"stop"}')
        events = [json.loads(frame) async for frame in socket]
        assert events[-1]["type"] == "sealed" and events[-1]["status"] == "completed"
    reserve.assert_awaited_once()


@pytest.mark.parametrize(
    "close_only, admission_error", [(False, None), (True, None), (True, LeaseLost), (True, OSError)]
)
async def test_realtime_compaction_seals_even_if_admission_fails_and_restores_ready_results(
    executing, runs_kit, monkeypatch, scripted_model, close_only, admission_error
):
    from a13n_service.runs.boundaries import Boundaries
    from a13n_service.runs.tables import CompactionRow

    text = await runs_kit.create_model(executing, scripted_model)
    voice = await create_voice_agent(
        executing, runs_kit, compaction_model=text, background_compaction={"enabled": True}
    )
    invalid = await executing.client.post(
        f"{executing.api}/agents", json={"name": "Invalid", "config": {"model": text, "compaction_model": "voice"}}
    )
    assert invalid.status_code == 400 and invalid.json()["error"]["details"]["fields"][0]["field"] == "compaction_model"
    body = {"agent_id": voice["id"]}
    gate = asyncio.Event()
    if close_only:
        # Simulate a final response that settles only as the call is closing.
        monkeypatch.setattr(Boundaries, "stage_live", AsyncMock())
    if admission_error:
        reserve = AsyncMock(side_effect=admission_error)
        monkeypatch.setattr(compactions, "reserve", reserve)
    scripted_model.say("Saved order summary", gate=gate)
    async with serve_http(executing.app, lifespan="off") as url, asyncio.timeout(20):
        for index in range(2):
            provider = ScriptedRealtimeProvider()
            monkeypatch.setattr(OpenAIRealtimeModel, "connect", provider.connect)
            response = await executing.client.post(f"{executing.api}/realtime/sessions", json=body)
            assert response.status_code == 201, response.text
            ticket = response.json()
            body["thread_id"] = ticket["thread_id"]
            async with connect(
                url.replace("http://", "ws://") + ticket["websocket_path"],
                subprotocols=[ticket["subprotocol"], ticket["ticket"]],
            ) as socket:
                assert json.loads(await socket.recv())["type"] == "accepted"
                assert json.loads(await socket.recv())["type"] == "ready"
                if index == 0:
                    await socket.send('{"type":"text","text":"Check order"}')
                    assert await provider.connection.outgoing.get() == "Check order"
                    await provider.connection.incoming.put(
                        OutputTranscript("Order details " + "x" * 65536, is_final=True)
                    )
                    await provider.connection.incoming.put(ResponseDone())
                    if close_only:
                        assert json.loads(await socket.recv())["type"] == "transcript"
                    else:
                        request = await scripted_model.request()
                        assert "Order details" in str(request["messages"]) and not request.get("tools")
                else:
                    assert "Saved order summary" in str(provider.messages) and "Order details" not in str(
                        provider.messages
                    )
                await socket.send('{"type":"stop"}')
                [sealed] = [json.loads(frame) async for frame in socket if json.loads(frame)["type"] == "sealed"]
                assert sealed["status"] == "completed"
            if index == 0:
                operation = await executing.runtime.compactions.inspect(ticket["thread_id"])
                if admission_error:
                    reserve.assert_awaited_once()
                    assert operation is None
                    return
                assert operation is not None and operation.status == "running" and operation.input.model_id == text
                operation_id = operation.input.basis.operation_id
                gate.set()
                assert (await executing.runtime.compactions.wait(ticket["thread_id"], operation_id)).status == "ready"
    async with short_session(executing.runtime.storage) as session:
        row = await session.get_one(CompactionRow, operation_id)
        assert row.disposition == "applied"

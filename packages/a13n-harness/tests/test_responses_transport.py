"""Exercise the pinned native Responses transport with a real local socket."""

import json
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx2
import pytest
from a13n_harness import HarnessBuilder, HarnessState, RunConfiguration
from a13n_harness.capabilities import RuntimeContextCapability
from a13n_harness.compaction import CompactionInput, CompactionResult
from a13n_harness.models.responses import ResponsesModel
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.state import encode_messages
from openai import AsyncAzureOpenAI, AsyncOpenAI
from pydantic_ai import Agent
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import (
    CompactionPart,
    InstructionPart,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.azure import AzureProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTProvider
from pydantic_ai.providers.openai_codex import OpenAICodexProvider
from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider
from websockets.asyncio.server import serve

from .test_first_party_events import _collect_extensions, _payloads

pytestmark = pytest.mark.anyio
PARAMETERS = ModelRequestParameters()
_LOCAL_POLICY = EndpointPolicy(configuration=RunConfiguration(private_network_access="allow_local"))
INSTRUCTION_TRANSPORT_CASES = [
    ("gpt-6.2-sol", "full"),
    ("gpt-6.2-sol", "http-auto"),
    ("gpt-6.2-sol", "websocket-auto"),
    ("gpt-6.2-sol", "websocket-default"),
    ("gpt-6.2-astra", "http-auto"),
    ("gpt-6.2-astra", "websocket-auto"),
    ("gpt-6.3-astra", "full"),
    ("gpt-6.3-astra", "http-auto"),
    ("gpt-6.3-astra", "websocket-auto"),
    ("gpt-6.3-astra", "azure-http-auto"),
    ("gpt-6.3-astra-2026-12-11", "full"),
    ("gpt-6.4-sol", "http-auto"),
    ("gpt-6.4-sol", "websocket-auto"),
]


def responses_provider(*, azure=False, **client_options):
    if azure:
        return AzureProvider(
            openai_client=AsyncAzureOpenAI(
                api_key="test-key",
                azure_endpoint="https://test.openai.azure.com",
                api_version="2025-04-01-preview",
                **client_options,
            )
        )
    return OpenAIProvider(openai_client=AsyncOpenAI(api_key="test-key", **client_options))


async def _test_ips(host, **options):
    assert host == "chatgpt.com"
    return ("127.0.0.1",)


def events(response_id="resp-test"):
    response = {
        "id": response_id,
        "created_at": 1,
        "model": "gpt-6.1-sol",
        "object": "response",
        "output": [],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
    }
    return [
        {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
        {
            "type": "response.output_item.added",
            "sequence_number": 1,
            "output_index": 0,
            "item": {"type": "message", "id": "msg-test", "role": "assistant", "content": [], "status": "in_progress"},
        },
        {
            "type": "response.content_part.added",
            "sequence_number": 2,
            "output_index": 0,
            "content_index": 0,
            "item_id": "msg-test",
            "part": {"type": "output_text", "text": "", "annotations": []},
        },
        {
            "type": "response.output_text.delta",
            "sequence_number": 3,
            "output_index": 0,
            "content_index": 0,
            "item_id": "msg-test",
            "delta": "OK",
        },
        {"type": "response.completed", "sequence_number": 4, "response": {**response, "status": "completed"}},
    ]


@asynccontextmanager
async def endpoint(
    *,
    process_request=None,
    handler=None,
    model_name="gpt-6.1-sol",
    settings=None,
    report_store=False,
    azure=False,
    profile=None,
):
    sockets, requests, http_requests = [], [], []

    async def respond(socket):
        sockets.append(socket)
        async for message in socket:
            requests.append(json.loads(message))
            for event in events(f"resp-{len(requests)}"):
                if report_store and "response" in event:
                    event["response"]["store"] = requests[-1].get("store")
                await socket.send(json.dumps(event))

    async def http_respond(request):
        payload = json.loads(request.content)
        http_requests.append(payload)
        frames = events(f"resp-{len(http_requests)}")
        if not payload.get("stream"):
            return httpx2.Response(
                200,
                json={
                    **frames[-1]["response"],
                    "output": [
                        {
                            **frames[1]["item"],
                            "status": "completed",
                            "content": [{**frames[2]["part"], "text": frames[3]["delta"]}],
                        }
                    ],
                },
            )
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in frames),
        )

    async with serve(handler or respond, "127.0.0.1", 0, process_request=process_request) as server:
        port = server.sockets[0].getsockname()[1]
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(http_respond)) as http:
            provider = (
                responses_provider(azure=True, http_client=http)
                if azure
                else responses_provider(base_url=f"http://127.0.0.1:{port}/v1", http_client=http)
            )
            model = ResponsesModel(
                model_name,
                provider=provider,
                settings={"openai_transport": "websocket", "openai_store": False} if settings is None else settings,
                profile=profile,
            )
            model.endpoint_policy = _LOCAL_POLICY
            yield model, sockets, requests, http_requests


async def consume(model, messages, settings=None):
    async with model.request_stream(messages, settings, PARAMETERS) as response:
        async for _ in response:
            pass
        return response.get()


@pytest.mark.parametrize("azure", [False, True], ids=["openai", "azure"])
@pytest.mark.parametrize(
    ("model_name", "enabled"),
    [
        ("gpt-6.2-sol", True),
        ("gpt-6.2-astra", True),
        ("gpt-6.3-astra", True),
        ("gpt-6.3-astra-2026-12-11", True),
        ("gpt-6.4-sol", True),
        ("gpt-6.10-mini", True),
        ("gpt-7", True),
        ("gpt-7-astra", True),
        ("gpt-7.1-pro", True),
        ("gpt-6-astra", False),
        ("gpt-6-sol", False),
        ("gpt-6.1-sol", False),
        ("gpt-6.1-terra", False),
        ("gpt-5.6-sol", False),
        ("gpt-4o", False),
        ("gpt-oss-120b", False),
        ("gpt-audio", False),
        ("gpt-live", False),
        ("custom-alias", False),
    ],
)
async def test_responses_profile_defaults_by_model_name(azure, model_name, enabled):
    async with httpx2.AsyncClient() as http:
        provider = responses_provider(azure=azure, http_client=http)
        profile = ResponsesModel(model_name, provider=provider).profile
        assert profile.get("openai_responses_stable_instructions_as_input", False) is enabled
        upstream = OpenAIResponsesModel(model_name, provider=provider).profile
        if enabled:
            assert profile["openai_supports_phase"] is True
            assert profile.get("openai_system_prompt_role") is None
            assert profile == {
                **upstream,
                "openai_responses_stable_instructions_as_input": True,
                "openai_supports_phase": True,
            }
        else:
            assert profile == upstream


async def test_responses_explicit_profile_takes_precedence():
    def customize(default):
        assert default["openai_responses_stable_instructions_as_input"] is True
        assert default["openai_supports_phase"] is True
        return {**default, "openai_supports_phase": False}

    async with httpx2.AsyncClient() as http:
        provider = responses_provider(http_client=http)
        model = ResponsesModel(
            "gpt-6.3-astra",
            provider=provider,
            profile=OpenAIModelProfile(
                openai_responses_stable_instructions_as_input=False,
                openai_supports_phase=False,
                openai_system_prompt_role="developer",
            ),
        )
        assert model.profile["openai_responses_stable_instructions_as_input"] is False
        assert model.profile["openai_supports_phase"] is False
        assert model.profile["openai_system_prompt_role"] == "developer"
        callable_profile = ResponsesModel("gpt-6.3-astra", provider=provider, profile=customize).profile
        assert callable_profile["openai_responses_stable_instructions_as_input"] is True
        assert callable_profile["openai_supports_phase"] is False


@pytest.mark.parametrize("provider_name", ["codex", "chatgpt", "compatible"])
async def test_responses_does_not_change_other_provider_profiles(provider_name):
    from datetime import UTC, datetime, timedelta

    from .providers_model.test_chatgpt import MemoryStore
    from .test_model_auth import _codex_credentials, _CodexSource

    async with httpx2.AsyncClient() as http:
        if provider_name == "codex":
            credentials = _codex_credentials(marker="initial", expires_at=datetime.now(UTC) + timedelta(hours=1))
            provider = OpenAICodexProvider(credential_source=_CodexSource(credentials), http_client=http)
        elif provider_name == "chatgpt":
            provider = OpenAIChatGPTProvider(credential_source=MemoryStore(), http_client=http)
        else:
            provider = OpenAICompatibleProvider(
                "compatible", base_url="https://compatible.example/v1", http_client=http
            )
        profile = ResponsesModel("gpt-6.3-astra", provider=provider).profile
        assert profile == OpenAIResponsesModel("gpt-6.3-astra", provider=provider).profile


@pytest.mark.parametrize("model_name", ["gpt-6.3-astra", "gpt-6.4-sol"])
@pytest.mark.parametrize("supports_phase", [True, False], ids=["default", "disabled"])
async def test_responses_stateless_replay_preserves_assistant_phase(model_name, supports_phase):
    async with endpoint(
        model_name=model_name,
        settings={"openai_transport": "http", "openai_store": False},
        profile=None if supports_phase else OpenAIModelProfile(openai_supports_phase=False),
    ) as (model, _, _, http_requests):
        messages = [
            ModelRequest(parts=[UserPromptPart("turn 1")]),
            ModelResponse(
                parts=[
                    TextPart("Checking", provider_name=model.system, provider_details={"phase": "commentary"}),
                    TextPart("Result", provider_name=model.system, provider_details={"phase": "final_answer"}),
                    TextPart("Unlabelled", provider_name=model.system),
                ],
                provider_name=model.system,
            ),
            ModelRequest(parts=[UserPromptPart("turn 2")]),
        ]
        await consume(model, messages)

    (request,) = http_requests
    assert "previous_response_id" not in request
    assistant_items = [item for item in request["input"] if item.get("role") == "assistant"]
    assert [item["content"] for item in assistant_items] == ["Checking", "Result", "Unlabelled"]
    commentary, final_answer, unlabelled = assistant_items
    if supports_phase:
        assert commentary["phase"] == "commentary"
        assert final_answer["phase"] == "final_answer"
    else:
        assert "phase" not in commentary
        assert "phase" not in final_answer
    assert "phase" not in unlabelled


@pytest.mark.parametrize(
    ("provider_compaction", "request_context"),
    [
        pytest.param(False, False, id="local-summary"),
        pytest.param(True, False, id="provider-compaction"),
        pytest.param(False, True, id="outgoing-only-context"),
    ],
)
async def test_background_compaction_replays_or_chains_openai_history(provider_compaction, request_context):
    settings = {"openai_transport": "websocket", "openai_store": True, "openai_previous_response_id": "auto"}
    async with endpoint(settings=settings, report_store=True, model_name="gpt-4.1") as (
        model,
        _sockets,
        requests,
        http_requests,
    ):
        executable = HarnessBuilder(instrumentation=None).build(AgentSpec(), model=model, output_type=str)
        first = await executable.run("original long history")
        delta = await executable.run("retained delta", previous_state=first.state)
        assert delta.status == "completed", delta.failure
        assert requests[1]["previous_response_id"] == "resp-1"
        basis = CompactionInput.create(
            operation_id="compaction-old-prefix",
            thread_id=first.state.thread_id,
            run_id="detached-run",
            messages=first.state.message_history,
            model_name=model.model_name,
            provider_name=model.system,
            parameters=PARAMETERS,
        ).basis
        previous = delta.state
        if provider_compaction:
            *prefix, latest = previous.message_history
            item = CompactionPart(provider_name="openai", encrypted_content="opaque-old-prefix")
            latest = replace(latest, parts=[item, *latest.parts])
            previous = previous.model_copy(update={"message_history_json": encode_messages([*prefix, latest])})
        if request_context:
            executable = HarnessBuilder(instrumentation=None).build(
                AgentSpec(), model=model, output_type=str, capabilities=(RuntimeContextCapability(),)
            )
        applied = await executable.run(
            "after compaction",
            previous_state=previous,
            compaction_result=CompactionResult.from_summary(basis, "summary of the old prefix"),
        )
        assert applied.status == "completed", applied.failure
        assert requests[2].get("previous_response_id") is None
        body = json.dumps(requests[2]["input"])
        assert all(text in body for text in ("summary of the old prefix", "retained delta", "after compaction"))
        assert "original long history" not in body and "opaque-old-prefix" not in body
        assert delta.state.message_history[-1].provider_response_id == "resp-2"
        assert applied.state.message_history[-3].provider_response_id is None

        following = await executable.run("keep chaining", previous_state=applied.state)
        assert following.status == "completed", following.failure
        replay = json.dumps(requests[3]["input"])
        assert "keep chaining" in replay
        assert requests[3]["previous_response_id"] == "resp-3"
        assert "summary of the old prefix" not in replay
        if request_context:
            assert body.count("<runtime-context ") == replay.count("<runtime-context ") == 1
            assert "<runtime-context " in applied.state.model_dump_json()
            assert "<runtime-context " in following.state.model_dump_json()
        assert not http_requests


async def test_responses_conversation_receives_request_scoped_input():
    async with endpoint(model_name="gpt-4.1", settings={"openai_conversation_id": "conv_test"}) as (
        model,
        _,
        requests,
        http_requests,
    ):
        executable = HarnessBuilder(instrumentation=None).build(
            AgentSpec(), model=model, output_type=str, capabilities=(RuntimeContextCapability(),)
        )
        result = await executable.run("Send to the conversation")
        assert result.status == "completed", result.failure
        assert not requests
        (payload,) = http_requests
        assert payload["conversation"] == "conv_test"
        assert "<runtime-context " in json.dumps(payload["input"][-1])
        assert "<runtime-context " not in result.state.model_dump_json()


@pytest.mark.parametrize("from_model", [False, True], ids=["agent-settings", "model-settings"])
@pytest.mark.parametrize(
    ("key", "wire_key", "seed"),
    [
        ("openai_previous_response_id", "previous_response_id", "resp_old"),
        ("openai_conversation_id", "conversation", "conv_old"),
    ],
)
async def test_compacted_checkpoint_never_sends_pinned_openai_history(from_model, key, wire_key, seed):
    transport = {"openai_transport": "http"}
    pinned = {key: seed, "openai_prompt_cache_key": "preserved"}
    async with endpoint(settings={**transport, **pinned} if from_model else transport, model_name="gpt-4.1") as (
        model,
        _sockets,
        _requests,
        http_requests,
    ):
        previous = HarnessState.new(
            message_history=(
                ModelRequest(parts=[UserPromptPart("old history")]),
                ModelResponse(parts=[TextPart("old answer")]),
            )
        )
        basis = CompactionInput.create(
            operation_id="compaction-pinned-seed",
            thread_id=previous.thread_id,
            run_id="detached-run",
            messages=previous.message_history,
            model_name=model.model_name,
            provider_name=model.system,
            parameters=PARAMETERS,
        ).basis
        executable = HarnessBuilder(instrumentation=None).build(
            AgentSpec(model_settings=None if from_model else pinned), model=model, output_type=str
        )
        first = await executable.run(
            "resume",
            previous_state=previous,
            compaction_result=CompactionResult.from_summary(basis, "compressed memory"),
        )
        second = await executable.run("follow up", previous_state=first.state)
        assert first.status == second.status == "completed"
        assert len(http_requests) == 2
        for request in http_requests:
            assert request.get(wire_key) is None
            assert request["prompt_cache_key"] == "preserved"
            assert "compressed memory" in json.dumps(request["input"])


@pytest.mark.parametrize("transport", ["http", "websocket"])
async def test_actual_transport_event_without_instrumentation(transport):
    async with endpoint() as (model, _sockets, requests, http_requests):
        executable = HarnessBuilder(instrumentation=None).build(
            AgentSpec(model_settings={"openai_transport": transport, "service_tier": "ultrafast"}),
            model=model,
            output_type=str,
        )
        extensions, terminal = await _collect_extensions(executable, "Say OK")
        assert terminal.result.status == "completed"
        lifecycle = _payloads(extensions, "lifecycle")
        observed = [event for event in lifecycle if event["type"] == "model_request_transport"]
        assert observed == [
            {
                "type": "model_request_transport",
                "request_id": "model-request-1",
                "request_index": 0,
                "transport": transport,
            }
        ]
        assert len(requests) == (transport == "websocket")
        assert len(http_requests) == (transport == "http")
        assert (requests or http_requests)[0]["service_tier"] == "ultrafast"


async def test_native_auto_continuation_reuses_socket_with_store_false(monkeypatch):
    lookups = []

    async def resolve(host, **options):
        lookups.append((host, options["private_network_access"]))
        return ("127.0.0.2", "127.0.0.1")

    monkeypatch.setattr("a13n_harness.models.responses.resolve_and_validate_ips", resolve)
    async with endpoint() as (model, sockets, requests, http_requests):
        messages = [ModelRequest(parts=[UserPromptPart("One")])]
        async with model:
            first = await consume(model, messages)
            messages.extend([first, ModelRequest(parts=[UserPromptPart("Two")])])
            second = await consume(model, messages)
            assert second.provider_details["transport"] == "websocket"
        assert lookups == [("127.0.0.1", "allow_local")]
        assert len(sockets) == 1
        assert len(requests) == 2
        assert requests[0]["store"] is False
        assert requests[1]["previous_response_id"] == "resp-1"
        assert requests[1]["input"] == [{"role": "user", "content": "Two"}]
        assert not http_requests


async def test_native_handshake_status_is_preserved():
    from pydantic_ai.exceptions import ModelHTTPError

    def reject(socket, request):
        return socket.respond(503, "Unavailable")

    async with endpoint(process_request=reject) as (model, _sockets, requests, http_requests):
        async with model:
            with pytest.raises(ModelHTTPError) as error:
                await consume(model, [])
        assert error.value.status_code == 503
        assert not requests
        assert not http_requests


async def test_native_connect_failure_uses_http(monkeypatch):
    import openai.lib._websocket as sdk

    async def unavailable(*args, **kwargs):
        raise OSError("Connection unavailable")

    monkeypatch.setattr(sdk, "_WebSocketConnect", unavailable)
    async with endpoint() as (model, _sockets, requests, http_requests):
        async with model:
            with pytest.warns(UserWarning, match="could not be established"):
                result = await consume(model, [])
        assert (result.provider_details or {}).get("transport") != "websocket"
        assert not requests
        assert len(http_requests) == 1


async def test_post_dispatch_disconnect_is_not_replayed():
    requests = []

    async def disconnect(socket):
        requests.append(await socket.recv())
        await socket.close(code=1011, reason="Interrupted")

    async with endpoint(handler=disconnect) as (model, _sockets, _, http_requests):
        from pydantic_ai.exceptions import ModelAPIError

        async with model:
            with pytest.raises(ModelAPIError):
                await consume(model, [])
        assert len(requests) == 1
        assert not http_requests


async def test_websocket_response_byte_limit():
    from pydantic_ai.exceptions import ModelAPIError

    async with endpoint() as (model, _sockets, requests, http_requests):
        for expected_count, limit in enumerate((100, 900), start=1):
            model.max_response_bytes = limit
            async with model:
                with pytest.raises(ModelAPIError):
                    await consume(model, [])
            assert len(requests) == expected_count
        assert not http_requests


async def test_endpoint_policy_runs_before_connect():
    validated = []

    class Deny:
        async def validate(self, endpoint):
            validated.append(endpoint)
            raise ValueError("Endpoint denied")

    async with endpoint() as (model, sockets, _requests, http_requests):
        model.endpoint_policy = Deny()
        async with model:
            with pytest.raises(ValueError, match="Endpoint denied"):
                await consume(model, [])
        assert validated == [str(model.client.base_url) + "responses"]
        assert not sockets and not http_requests


async def test_redirect_does_not_forward_credentials():
    redirected = []

    async def target(socket):
        redirected.append(socket.request)

    async with serve(target, "127.0.0.1", 0) as other:

        def redirect(socket, request):
            result = socket.respond(302, "Moved")
            result.headers["Location"] = f"ws://127.0.0.1:{other.sockets[0].getsockname()[1]}/responses"
            return result

        async with endpoint(process_request=redirect) as (model, _sockets, _requests, http_requests):
            async with model:
                with pytest.warns(UserWarning, match="could not be established"):
                    await consume(model, [])
            assert not redirected
            assert len(http_requests) == 1


async def test_native_header_mismatch_and_busy_lane_use_http():
    async with endpoint() as (model, _sockets, requests, http_requests):
        async with model:
            async with model.request_stream([], {"extra_headers": {"x-session": "one"}}, PARAMETERS) as first:
                await consume(model, [], {"extra_headers": {"x-session": "one"}})
                async for _ in first:
                    pass
            await consume(model, [], {"extra_headers": {"x-session": "two"}})
        assert len(requests) == 1
        assert len(http_requests) == 2


async def test_native_idle_close_reconnects():
    from anyio import Event

    closed = Event()
    sockets, requests = [], []

    async def respond(socket):
        sockets.append(socket)
        async for message in socket:
            requests.append(json.loads(message))
            for event in events(f"resp-{len(requests)}"):
                await socket.send(json.dumps(event))
            if len(sockets) == 1:
                await socket.close()
                closed.set()

    async with endpoint(handler=respond) as (model, _, _, http_requests):
        async with model:
            first = await consume(model, [])
            await closed.wait()
            second = await consume(model, [first, ModelRequest(parts=[UserPromptPart("Again")])])
        assert second.provider_details["transport"] == "websocket"
        assert len(sockets) == 2
        assert len(requests) == 2
        assert not http_requests


def test_websocket_proxy_and_tls_operator_settings(monkeypatch):
    import ssl

    from a13n_harness.models.responses import _websocket_options

    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("NO_PROXY", "local.example")
    monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", "false")
    options = _websocket_options("https://remote.example/responses", 1000)
    assert options["proxy"] == "http://proxy.example:8080"
    assert options["ssl"].verify_mode == ssl.CERT_NONE
    assert options["max_size"] == 1000
    assert _websocket_options("https://local.example/responses", None)["proxy"] is None


async def test_codex_uses_http_without_explicit_websocket(monkeypatch):
    from datetime import UTC, datetime, timedelta

    import openai.lib._websocket as sdk
    from a13n_harness.models.codex import CodexRequestModel

    from .test_model_auth import _codex_credentials, _CodexSource

    requests = []

    async def forbidden_socket(*args, **kwargs):
        pytest.fail("Codex must not select WebSocket implicitly")

    async def respond(request):
        requests.append(request)
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events()),
        )

    monkeypatch.setattr(sdk, "_WebSocketConnect", forbidden_socket)
    source = _CodexSource(_codex_credentials(marker="initial", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http:
        async with CodexRequestModel("gpt-6.1-sol", credential_source=source, http_client=http) as model:
            for expected_count, settings in enumerate((None, {}, {"openai_transport": "http"}), start=1):
                response = await consume(model, [], settings)
                assert len(requests) == expected_count
                assert (response.provider_details or {}).get("transport") != "websocket"


@pytest.mark.parametrize(
    ("refresh", "transition"),
    [(False, "reuse"), (True, "reuse"), (True, "token_rotation"), (False, "new_run")],
)
async def test_codex_websocket_auth_and_turn_state(monkeypatch, refresh, transition):
    from datetime import UTC, datetime, timedelta

    import openai.lib._websocket as sdk
    from a13n_harness.models.codex import CodexRequestModel
    from pydantic_ai import RunContext
    from pydantic_ai.usage import RunUsage
    from websockets.asyncio.client import connect

    from .test_model_auth import _codex_credentials, _CodexSource

    source = _CodexSource(_codex_credentials(marker="initial", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    handshakes, requests, observations, http_requests = [], [], [], []
    reject_http = False

    def handshake(socket, request):
        handshakes.append(dict(request.headers))
        if refresh and len(handshakes) == 1:
            return socket.respond(401, "Rejected")

    def headers(socket, request, response):
        response.headers["x-codex-turn-state"] = "server-turn"
        return response

    async def respond(socket):
        async for message in socket:
            requests.append(json.loads(message))
            for event in events(f"resp-{len(requests)}"):
                await socket.send(json.dumps(event))

    async def observe(headers):
        observations.append(headers)

    async def http_respond(request):
        nonlocal reject_http
        if request.url.host == "auth.openai.com":
            return httpx2.Response(
                200,
                json={"access_token": f"codex-access-refreshed-{len(source.saved)}", "refresh_token": "new-refresh"},
            )
        assert request.url.host == "chatgpt.com"
        http_requests.append(dict(request.headers))
        if reject_http:
            reject_http = False
            return httpx2.Response(401, json={"error": {"message": "Expired"}})
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream", "x-codex-turn-state": "http-turn"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events()),
        )

    async with serve(respond, "127.0.0.1", 0, process_request=handshake, process_response=headers) as server:

        async def routed(url, **options):
            assert url == "wss://chatgpt.com/backend-api/codex/responses"
            options.pop("ssl", None)
            options.pop("host", None)
            options["proxy"] = None
            return await connect(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/responses", **options)

        monkeypatch.setattr(sdk, "_WebSocketConnect", routed)
        monkeypatch.setattr("a13n_harness.models.responses.resolve_and_validate_ips", _test_ips)
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(http_respond)) as http:
            model = CodexRequestModel(
                "gpt-6.1-sol",
                credential_source=source,
                http_client=http,
                thread_id="thread-test",
                response_headers=observe,
            )
            context = RunContext(deps=None, model=model, usage=RunUsage(), run_id="run-test")
            async with model:
                for _ in range(2):
                    async with model.request_stream(
                        [], {"openai_transport": "websocket"}, PARAMETERS, context
                    ) as response:
                        async for _ in response:
                            pass
                        assert response.get().provider_details["transport"] == "websocket"
                if transition == "token_rotation":
                    # Refresh through the real HTTP auth flow while the reusable socket is live.
                    reject_http = True
                    await consume(model, [], {"openai_transport": "http"})
                    assert len(source.saved) == (2 if refresh else 1)
                elif transition == "new_run":
                    context = RunContext(deps=None, model=model, usage=RunUsage(), run_id="another-run")
                if transition != "reuse":
                    for _ in range(2):
                        async with model.request_stream(
                            [], {"openai_transport": "websocket"}, PARAMETERS, context
                        ) as response:
                            async for _ in response:
                                pass
                            assert (response.get().provider_details or {}).get("transport") != "websocket"
                    assert len(http_requests) == (4 if transition == "token_rotation" else 2)
                    if transition == "token_rotation":
                        assert http_requests[-1]["authorization"] == f"Bearer {source.current.access_token}"
                        assert http_requests[-1]["authorization"] != handshakes[-1]["authorization"]
                        assert http_requests[-1]["x-codex-turn-state"] == "server-turn"
                    else:
                        assert "x-codex-turn-state" not in http_requests[0]
                        assert http_requests[1]["x-codex-turn-state"] == "http-turn"
        assert len(handshakes) == (2 if refresh else 1)
        assert len(requests) == 2
        assert handshakes[0]["authorization"] == "Bearer codex-access-initial"
        assert handshakes[-1]["chatgpt-account-id"] == "account-1"
        assert handshakes[-1]["session-id"] == handshakes[-1]["thread-id"]
        assert sum(headers.get("upgrade") == "websocket" for headers in observations) == 1
        assert len(observations) == 1 + len(http_requests)
        if refresh:
            assert handshakes[-1]["authorization"] == "Bearer codex-access-refreshed-0"
            assert len(source.saved) == (2 if transition == "token_rotation" else 1)


@pytest.mark.parametrize(("model_name", "path"), INSTRUCTION_TRANSPORT_CASES)
async def test_static_instruction_prefix_and_tool_continuation(model_name, path):
    requests = []
    websocket = path.startswith("websocket")

    def reply(request):
        requests.append(request)
        frames = events(f"resp-{len(requests)}")
        if len(requests) == 1:
            item = {
                "type": "function_call",
                "id": "fc-test",
                "call_id": "call-test",
                "name": "lookup",
                "arguments": "{}",
                "status": "completed",
            }
            frames = [
                frames[0],
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "sequence_number": 1,
                    "item": item,
                },
                {
                    "type": "response.output_item.done",
                    "output_index": 0,
                    "sequence_number": 2,
                    "item": item,
                },
                frames[-1],
            ]
            frames[-1]["response"]["output"] = [item]
        return frames

    async def reply_ws(socket):
        async for message in socket:
            for event in reply(json.loads(message)):
                await socket.send(json.dumps(event))

    async def reply_http(request):
        assert not websocket, "WebSocket silently fell back to HTTP"
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in reply(json.loads(request.content))),
        )

    async with (
        serve(reply_ws, "127.0.0.1", 0) as server,
        httpx2.AsyncClient(transport=httpx2.MockTransport(reply_http)) as http,
    ):
        port = server.sockets[0].getsockname()[1]
        provider = responses_provider(
            azure=path.startswith("azure"), http_client=http, websocket_base_url=f"ws://127.0.0.1:{port}/v1"
        )
        settings = {"openai_transport": "websocket" if websocket else "http", "openai_store": not websocket}
        if path.endswith("-auto"):
            settings["openai_previous_response_id"] = "auto"
        model = ResponsesModel(model_name, provider=provider, settings=settings)
        model.endpoint_policy = _LOCAL_POLICY

        async def send(messages, instruction):
            parameters = ModelRequestParameters(
                instruction_parts=[
                    InstructionPart(instruction),
                    InstructionPart(
                        "Stable append block", dynamic=True, on_change="append", name="append", id="run:append"
                    ),
                ]
            )
            async with model.request_stream(messages, None, parameters) as response:
                async for _ in response:
                    pass
                return response.get()

        async with model:
            messages = [ModelRequest(parts=[UserPromptPart("Look up the result")])]
            first = await send(messages, "Agent A instructions")
            (call,) = first.parts
            assert isinstance(call, ToolCallPart)
            messages += [
                first,
                ModelRequest(parts=[ToolReturnPart("lookup", "result", tool_call_id=call.tool_call_id)]),
            ]
            second = await send(messages, "Agent A instructions")
            messages += [second, ModelRequest(parts=[UserPromptPart("Continue under new instructions")])]
            await send(messages, "Agent B instructions")

    initial, follow_up, switched = requests
    assert initial["input"][0] == {"role": "system", "content": "Agent A instructions"}
    assert initial["input"][1]["role"] == "system"
    assert "Stable append block" in initial["input"][1]["content"]
    assert "instructions" not in initial
    assert "instructions" not in follow_up
    if path == "full":
        assert "previous_response_id" not in follow_up
        assert [item.get("content") for item in follow_up["input"]].count("Agent A instructions") == 1
    else:
        assert follow_up["previous_response_id"] == "resp-1"
        assert [item["type"] for item in follow_up["input"]] == ["function_call_output"]
    assert "previous_response_id" not in switched
    assert "instructions" not in switched
    assert switched["input"][0] == {"role": "system", "content": "Agent B instructions"}
    assert switched["input"][1] == initial["input"][1]
    assert all(item.get("content") != "Agent A instructions" for item in switched["input"])


@pytest.mark.parametrize(("model_name", "path"), INSTRUCTION_TRANSPORT_CASES)
async def test_append_on_change_delta_preserves_instruction_prefix(model_name, path):
    websocket = path.startswith("websocket")
    settings = {"openai_transport": "websocket" if websocket else "http", "openai_store": not websocket}
    if path.endswith("-auto"):
        settings["openai_previous_response_id"] = "auto"

    async with endpoint(model_name=model_name, settings=settings, azure=path.startswith("azure")) as (
        model,
        sockets,
        ws_requests,
        http_requests,
    ):
        catalog = "Catalog V1"
        agent = Agent(model, instructions="Static A")

        @agent.instructions(name="catalog", on_change="append")
        def catalog_instructions():
            return catalog

        async def turn(prompt, history=None):
            if not websocket:
                return (await agent.run(prompt, message_history=history)).all_messages()
            async with agent.run_stream(prompt, message_history=history) as result:
                assert await result.get_output() == "OK"
                return result.all_messages()

        async with model:
            first = await turn("turn 1")
            catalog = "Catalog V2"
            second = await turn("turn 2", first)
            await turn("turn 3", second)

    if websocket:
        assert len(sockets) == 1
        assert not http_requests
        initial, appended, unchanged = ws_requests
    else:
        assert not ws_requests
        initial, appended, unchanged = http_requests

    assert all("instructions" not in request for request in (initial, appended, unchanged))
    assert "previous_response_id" not in initial
    assert initial["input"][0] == {"role": "system", "content": "Static A"}
    assert initial["input"][1]["role"] == "system"
    assert "Catalog V1" in initial["input"][1]["content"]
    assert sum("Catalog V2" in str(item.get("content", "")) for item in appended["input"]) == 1

    if path == "full":
        assert "previous_response_id" not in appended
        assert "previous_response_id" not in unchanged
        assert appended["input"][: len(initial["input"])] == initial["input"]
        assert unchanged["input"][: len(appended["input"])] == appended["input"]
        assert sum("Catalog V2" in str(item.get("content", "")) for item in unchanged["input"]) == 1
    else:
        # Continue the chain with only the update and user turn, then send just the next user turn.
        assert appended["previous_response_id"] == "resp-1"
        assert all(item.get("content") != "Static A" for item in appended["input"])
        assert unchanged["previous_response_id"] == "resp-2"
        assert unchanged["input"] == [{"role": "user", "content": "turn 3"}]


@pytest.mark.parametrize(("model_name", "path"), INSTRUCTION_TRANSPORT_CASES)
async def test_rewrite_after_append_preserves_instruction_prefix(model_name, path):
    websocket = path.startswith("websocket")
    settings = {"openai_transport": "websocket" if websocket else "http", "openai_store": not websocket}
    if path.endswith("-auto"):
        settings["openai_previous_response_id"] = "auto"

    async with endpoint(model_name=model_name, settings=settings, azure=path.startswith("azure")) as (
        model,
        sockets,
        ws_requests,
        http_requests,
    ):
        catalog = "Catalog V1"
        request_local = "Request-local V1"
        agent = Agent(model, instructions="Static A")

        @agent.instructions(name="catalog", on_change="append")
        def catalog_instructions():
            return catalog

        @agent.instructions(name="request-local", on_change="rewrite")
        def request_instructions():
            return request_local

        async def turn(prompt, history=None):
            async with agent.run_stream(prompt, message_history=history) as result:
                assert await result.get_output() == "OK"
                return result.all_messages()

        async with model:
            first = await turn("turn 1")
            catalog = "Catalog V2"
            second = await turn("turn 2", first)
            request_local = "Request-local V2"
            await turn("turn 3", second)

    if websocket:
        assert len(sockets) == 1
        assert not http_requests
        initial, appended, rewritten = ws_requests
    else:
        assert not ws_requests
        initial, appended, rewritten = http_requests

    assert "previous_response_id" not in initial
    assert [request["instructions"] for request in (initial, appended, rewritten)] == [
        "Request-local V1",
        "Request-local V1",
        "Request-local V2",
    ]
    assert initial["input"][0] == {"role": "system", "content": "Static A"}
    assert initial["input"][1]["role"] == "system"
    assert "Catalog V1" in initial["input"][1]["content"]
    assert sum("Catalog V2" in str(item.get("content", "")) for item in appended["input"]) == 1

    if path == "full":
        assert "previous_response_id" not in appended
        assert "previous_response_id" not in rewritten
        assert appended["input"][: len(initial["input"])] == initial["input"]
        # The entire prior input, including the recorded delta, stays in place.
        assert rewritten["input"][: len(appended["input"])] == appended["input"]
        assert sum("Catalog V2" in str(item.get("content", "")) for item in rewritten["input"]) == 1
    else:
        assert appended["previous_response_id"] == "resp-1"
        assert all("Static A" not in str(item.get("content", "")) for item in appended["input"])
        # The server-side chain already contains the leading input and append delta.
        assert rewritten["previous_response_id"] == "resp-2"
        assert rewritten["input"] == [{"role": "user", "content": "turn 3"}]


async def test_codex_websocket_omits_auto_service_tier(monkeypatch):
    from datetime import UTC, datetime, timedelta

    import openai.lib._websocket as sdk
    from a13n_harness.models.codex import CodexRequestModel
    from pydantic_ai import RunContext
    from pydantic_ai.usage import RunUsage
    from websockets.asyncio.client import connect

    from .test_model_auth import _codex_credentials, _CodexSource

    source = _CodexSource(_codex_credentials(marker="ws-auto", expires_at=datetime.now(UTC) + timedelta(hours=1)))
    handshakes: list[dict[str, str]] = []
    frames: list[dict[str, object]] = []

    def handshake(socket, request):
        handshakes.append(dict(request.headers))

    async def respond(socket):
        async for message in socket:
            frames.append(json.loads(message))
            for event in events(f"resp-{len(frames)}"):
                await socket.send(json.dumps(event))

    async def forbidden_http(request):
        pytest.fail(f"Unexpected HTTP fallback: {request.url}")

    async with serve(respond, "127.0.0.1", 0, process_request=handshake) as server:

        async def routed(url, **options):
            assert url == "wss://chatgpt.com/backend-api/codex/responses"
            options.pop("ssl", None)
            options.pop("host", None)
            options["proxy"] = None
            return await connect(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/responses", **options)

        monkeypatch.setattr(sdk, "_WebSocketConnect", routed)
        monkeypatch.setattr("a13n_harness.models.responses.resolve_and_validate_ips", _test_ips)
        for run_id, tier_settings in (
            (
                "run-auto",
                {
                    "openai_transport": "websocket",
                    "openai_service_tier": "auto",
                    "service_tier": "priority",
                },
            ),
            ("run-default", {"openai_transport": "websocket", "openai_service_tier": "default"}),
        ):
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(forbidden_http)) as http:
                model = CodexRequestModel("gpt-6.3-astra", credential_source=source, http_client=http)
                async with model:
                    context = RunContext(deps=None, model=model, usage=RunUsage(), run_id=run_id)
                    async with model.request_stream([], tier_settings, PARAMETERS, context) as response:
                        async for _ in response:
                            pass
                        assert response.get().provider_details["transport"] == "websocket"

    assert len(handshakes) == 2
    assert handshakes[0]["x-codex-routing-hint"] == "model=gpt-6.3-astra"
    assert handshakes[1]["x-codex-routing-hint"] == "model=gpt-6.3-astra;tier=default"
    assert len(frames) == 2
    assert "service_tier" not in frames[0]
    assert frames[1]["service_tier"] == "default"


async def test_responses_websocket_refuses_private_direct_target(monkeypatch):
    from a13n_harness.providers.ssrf import PrivateNetworkError

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    async with endpoint() as (model, sockets, requests, http_requests):
        model.endpoint_policy = EndpointPolicy()
        async with model:
            with pytest.raises(PrivateNetworkError):
                await consume(model, [])
        assert not sockets and not requests and not http_requests

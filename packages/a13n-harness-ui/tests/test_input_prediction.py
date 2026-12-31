import asyncio
import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import httpx2
import pytest
import yaml
from a13n_harness import PluginPostRunContext
from a13n_harness.content import ContentMetadata
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.models.transport import create_model_http_client
from a13n_harness.providers.model import routes
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.chat_titles import TitleMessage
from a13n_harness_ui.input_prediction import (
    NO_SUGGESTION,
    PREDICTION_PROMPT,
    STANDALONE_PREDICTION_PROMPT,
    ConversationReference,
    InputPredictionPlugin,
    conversation_reference,
    normalize_prediction,
    prediction_reference,
)
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.schedules.models import ExistingThread, ScheduleCreate
from a13n_harness_ui.schedules.rules import IntervalRule
from a13n_harness_ui.shared_drafts import SharedDraft, composer_options, options_document
from a13n_harness_ui.surfaces import (
    NewThreadDefaults,
    RootOperationStatus,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
    TranscriptEntry,
    TranscriptPart,
)
from openai.types.responses import WebSearchToolParam
from pydantic_ai.messages import ModelMessage, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIResponsesModelSettings

from .acp_execution_support import _ui_peer_config
from .app_test_support import _settings, _write_configuration
from .test_model_provider_plugins import ExampleProvider
from .test_thread_collaboration import controller

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


LONG_PREDICTION = "Please add an example for each of the proposed changes. " * 12


async def _published(app, thread_id):
    return (await app.shared_draft(thread_id)).prediction


@pytest.mark.parametrize(
    ("answer", "native_search"),
    [
        pytest.param(TextPart(LONG_PREDICTION), False, id="plain-text"),
        pytest.param(TextPart(LONG_PREDICTION), True, id="native-search-text"),
        pytest.param(ToolCallPart("not_executed", {}), False, id="plain-tool"),
        pytest.param(RuntimeError, False, id="plain-error"),
    ],
)
async def test_prediction_replays_settled_prefix_and_persists_only_text(tmp_path, monkeypatch, answer, native_search):
    root = _write_configuration(tmp_path)
    root.write_text(
        root.read_text() + "auto_chat_title: false\ninput_prediction: {enabled: true, model: model-primary}\n"
    )
    if native_search:
        with (tmp_path / "agents/assistant.yaml").open("a") as agent:
            agent.write("capabilities:\n  - capability: NativeTool\n    configuration: {kind: web_search}\n")
    foreground = []
    samples = []
    started = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    generate = InputPredictionPlugin.post_run

    async def observe_generation(self, *args):
        try:
            await generate(self, *args)
        finally:
            finished.set()

    monkeypatch.setattr(InputPredictionPlugin, "post_run", observe_generation)

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        foreground.append((list(messages), info))
        yield "I wrote the draft."

    async def sample(messages, info):
        samples.append((messages, info))
        started.set()
        await release.wait()
        if answer is RuntimeError:
            raise RuntimeError("Provider failed")
        if isinstance(answer, ToolCallPart):
            yield {0: DeltaToolCall(name=answer.tool_name, json_args="{}", tool_call_id="call-invalid")}
        else:
            yield answer.content

    defaults = (
        OpenAIResponsesModelSettings(openai_native_tools=(WebSearchToolParam(type="web_search"),))
        if native_search
        else None
    )

    async def run_model(self, context, model_id):
        return FunctionModel(stream_function=stream, settings=defaults)

    async def prediction_model(
        self, model_id, *, thread_id, prediction=False, prediction_account=None, notify_selection=True
    ):
        return FunctionModel(stream_function=sample, settings=defaults)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", run_model)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", prediction_model)
    settings = _settings(tmp_path / "state")
    expected = LONG_PREDICTION.strip() if isinstance(answer, TextPart) else None
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Draft a note.")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        detail = await app.get_thread(thread_id)
        continuation_id = detail.continuation_id
        assert continuation_id and detail.thread.title is None
        await asyncio.wait_for(started.wait(), timeout=2)

        async def manual_title(thread_id, messages, source, model_id, *, configuration):
            assert messages == [TitleMessage("user", "Draft a note."), TitleMessage("assistant", "I wrote the draft.")]
            return "Manual title"

        monkeypatch.setattr(app, "_generate_chat_title", manual_title)
        assert await app.suggest_chat_title(thread_id, model_id="model-primary") == "Manual title"
        latest_root = await app._store.usage.latest_root_request(thread_id=thread_id)
        assert latest_root is not None and latest_root.source == "agent"
        assert await _published(app, thread_id) is None
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=2)
        draft_prediction = await _published(app, thread_id)
        assert (draft_prediction.text if draft_prediction else None) == expected
        if draft_prediction:
            assert draft_prediction.continuation_id == continuation_id
        assert len(samples) == 1
        usage = await app.thread_usage(thread_id=thread_id)
        prediction_groups = [group for group in usage.groups if group.source == "input_prediction"]
        if answer is not RuntimeError:
            assert len(prediction_groups) == 1
            assert prediction_groups[0].totals.model_requests == 1
        assert await app._store.usage.latest_root_request(thread_id=thread_id) == latest_root
        messages, info = samples[0]
        assert messages[:-2] == foreground[0][0]
        assert messages[-2].parts[0].content == "I wrote the draft."
        assert messages[-1].parts[0].content == PREDICTION_PROMPT
        foreground_settings = foreground[0][1].model_settings
        expected_settings = {**(foreground_settings or {}), "tool_choice": "none"}
        assert info.model_settings == expected_settings
        assert bool(foreground[0][1].model_request_parameters.native_tools) == native_search
        assert info.model_request_parameters.native_tools == foreground[0][1].model_request_parameters.native_tools
        foreground_info = foreground[0][1]
        assert info.function_tools == [
            replace(tool, metadata=None) for tool in (*foreground_info.function_tools, *foreground_info.output_tools)
        ]
        draft = await app.shared_draft(thread_id)
        assert draft.unsent_since is None
        assert (draft.prediction.text if draft.prediction else None) == expected
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        draft_prediction = await _published(app, thread_id)
        assert (draft_prediction.text if draft_prediction else None) == expected
        assert len(samples) == 1
        usage = await app.thread_usage(thread_id=thread_id)
        if answer is not RuntimeError:
            assert any(group.source == "input_prediction" for group in usage.groups)
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        if expected is not None:
            stored = await app._store.drafts.get(thread_id)
            assert stored is not None and stored.options_update is not None
            options = options_document()
            options.apply_update(stored.options_update)
            assert (prediction := composer_options(options).prediction) is not None
            assert prediction.text == expected
        await app.clear_thread_context(thread_id=thread_id, expected_continuation_id=continuation_id)
        if expected is not None:
            stored = await app._store.drafts.get(thread_id)
            assert stored is not None and stored.options_update is not None
            options = options_document()
            options.apply_update(stored.options_update)
            assert composer_options(options).prediction is None
        assert await _published(app, thread_id) is None


def _prediction_config(tmp_path, *peer_flags, acp, model=True, workers=False):
    root = _write_configuration(tmp_path)
    if acp:
        _ui_peer_config(tmp_path, *peer_flags)
        root.write_text(root.read_text(encoding="utf-8") + "  project: project-main\n", encoding="utf-8")
    fields = "enabled: true"
    if model:
        fields += ", model: model-primary"
    if workers:
        fields += ", include_workers: true"
    root.write_text(
        root.read_text(encoding="utf-8") + f"auto_chat_title: false\ninput_prediction: {{{fields}}}\n", encoding="utf-8"
    )
    return root


@pytest.mark.parametrize("acp", [False, True], ids=["native", "acp"])
@pytest.mark.parametrize("invalidate", ["new_run", "clear", "archive", "shutdown"])
async def test_invalidating_a_thread_cancels_pending_prediction(tmp_path, monkeypatch, invalidate, acp):
    root = _prediction_config(tmp_path, acp=acp)
    started = asyncio.Event()
    cancelled = asyncio.Event()
    calls = 0

    async def stream(messages, info):
        yield "Ready."

    async def run_model(self, context, model_id):
        return FunctionModel(stream_function=stream)

    async def prediction_model(
        self, model_id, *, thread_id, prediction=False, prediction_account=None, notify_selection=True
    ):
        async def sample(messages, info):
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
            yield ""

        return FunctionModel(stream_function=sample)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", run_model)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", prediction_model)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Hello.")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        continuation_id = (await app.get_thread(thread_id)).continuation_id
        assert continuation_id
        await asyncio.wait_for(started.wait(), timeout=2)
        if invalidate == "new_run":
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Next.")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        elif invalidate == "clear":
            await app.clear_thread_context(thread_id=thread_id, expected_continuation_id=continuation_id)
        elif invalidate == "archive":
            detail = await app.get_thread(thread_id)
            await app.update_thread_metadata(
                thread_id=thread_id,
                mutation=ThreadMetadataMutation(
                    expected_version=detail.thread.metadata_version, patch=ThreadMetadataPatch(archived=True)
                ),
            )
        if invalidate != "shutdown":
            await asyncio.wait_for(cancelled.wait(), timeout=2)
            assert await _published(app, thread_id) is None
    assert cancelled.is_set()
    if invalidate == "shutdown":
        async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
            assert await _published(app, thread_id) is None
        assert calls == 1


async def test_prediction_does_not_retry_failed_provider_request(tmp_path, monkeypatch):
    root = _write_configuration(tmp_path)
    root.write_text(root.read_text() + "auto_chat_title: false\ninput_prediction: {enabled: true}\n")
    model_file = tmp_path / "models/primary.yaml"
    source = yaml.safe_load(model_file.read_text(encoding="utf-8"))
    source["route"] = "openai-responses:gpt-6.1-sol"
    model_file.write_text(yaml.safe_dump(source), encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "local-fixture-key")
    calls = []
    finished = asyncio.Event()
    generate = InputPredictionPlugin.post_run

    async def stream(messages, info):
        yield "Ready."

    async def run_model(self, context, model_id):
        return FunctionModel(stream_function=stream)

    async def observe_generation(self, *args):
        try:
            await generate(self, *args)
        finally:
            finished.set()

    def reject(request):
        calls.append(request.url.path)
        return httpx2.Response(503, json={"error": {"message": "Unavailable"}})

    def scripted_client(**kwargs):
        assert kwargs["retry"] is None
        return create_model_http_client(**kwargs, transport=httpx2.MockTransport(reject))

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", run_model)
    monkeypatch.setattr(InputPredictionPlugin, "post_run", observe_generation)
    monkeypatch.setattr(routes, "create_model_http_client", scripted_client)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Hello.")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        continuation_id = (await app.get_thread(thread_id)).continuation_id
        assert continuation_id
        await asyncio.wait_for(finished.wait(), timeout=2)
        assert await _published(app, thread_id) is None
        assert calls == ["/v1/responses"]


async def test_disabled_then_enabled_chat_does_not_replay_a_prefix_captured_while_disabled(tmp_path, monkeypatch):
    root = _write_configuration(tmp_path)
    root.write_text(root.read_text() + "auto_chat_title: false\n")

    async def stream(messages, info):
        yield "Ready."

    async def run_model(self, context, model_id):
        return FunctionModel(stream_function=stream)

    async def no_sample(self, *args, **kwargs):
        pytest.fail("A disabled or cold Thread must not sample")

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", run_model)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", no_sample)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Hello.")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        continuation_id = (await app.get_thread(thread_id)).continuation_id
        assert continuation_id
        assert not (await app.status()).input_prediction_enabled
        assert await _published(app, thread_id) is None
        root.write_text(root.read_text() + "input_prediction: {enabled: true}\n")
        await app.reload_configuration()
        assert (await app.status()).input_prediction_enabled
        assert await _published(app, thread_id) is None


@pytest.mark.parametrize(
    "answer, reason, expected",
    [
        ("  可以。\r\n开始吧。  ", "stop", "可以。\n开始吧。"),
        ("Please start with", "length", None),
        ("Please proceed", "content_filter", None),
        ("Please proceed", "error", None),
        (NO_SUGGESTION, None, None),
        (None, None, None),
    ],
)
async def test_acp_prediction_uses_bounded_context_and_standalone_stream(
    tmp_path, monkeypatch, answer, reason, expected
):
    root = _prediction_config(tmp_path, acp=True)
    (tmp_path / "AGENTS.md").write_text("<GLOBAL> 中文", encoding="utf-8")
    (tmp_path / "workspace/AGENTS.md").write_text("<PROJECT> conventions", encoding="utf-8")
    for file, text in {
        "global/MEMORY.md": "Global memory & terminology",
        "global/preferences/chat.md": "Keep it brief",
        "projects/project-main/workflow/review.md": "Ask to merge after a review",
        "projects/project-main/decisions/deep.md": "decision body is not read",
    }.items():
        path = tmp_path / "memory" / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    model_path = tmp_path / "models/primary.yaml"
    model_source = yaml.safe_load(model_path.read_text(encoding="utf-8"))
    model_source.update(
        route="example-oauth:example-text",
        authentication={"kind": "plugin_subscription", "provider": "example-oauth"},
        model_configuration={"workspace": "review-workspace"},
        settings={
            "openai_transport": "websocket",
            "openai_store": True,
            "thinking": "high",
            "openai_service_tier": "priority",
            "openai_reasoning_summary": "detailed",
            "openai_native_tools": [{"type": "web_search"}],
            "extra_body": {"instruction": "secret-settings"},
        },
    )
    model_path.write_text(yaml.safe_dump(model_source), encoding="utf-8")
    finished = asyncio.Event()
    generate = InputPredictionPlugin.post_run
    calls = []
    errors = []

    async def observe_generation(self, context):
        assert not context.agent.can_replay_prefix
        try:
            await generate(self, context)
        except Exception as error:
            errors.append(error)
            raise
        finally:
            finished.set()

    async def sample(messages, info):
        calls.append((messages, info))
        if answer is None:
            yield {0: DeltaToolCall(name="unexpected", json_args="{}", tool_call_id="call-invalid")}
        else:
            yield answer

    class PredictionModel(FunctionModel):
        @asynccontextmanager
        async def request_stream(self, *args, **kwargs):
            async with super().request_stream(*args, **kwargs) as stream:
                stream.finish_reason = reason
                yield stream

    async def prediction_model(self, model_id, *, thread_id, prediction, notify_selection):
        recipe = self.configured_models[model_id]
        assert recipe.model_id == "model-primary"
        assert recipe.settings == {"cache": True} and recipe.automatic_cache_keys == ("cache",)
        assert thread_id == "input-prediction:project-main"
        assert recipe.model_configuration == {"workspace": "review-workspace"}
        assert prediction == "standalone" and not notify_selection
        return PredictionModel(stream_function=sample, profile={"supports_thinking": True, "supports_cache": True})

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", prediction_model)
    monkeypatch.setattr(InputPredictionPlugin, "post_run", observe_generation)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"),
        configuration_path=root,
        host_mode="webui",
        share_computer=True,
        integrations=HarnessUiIntegrations(model_providers=(ExampleProvider(),)),
    ) as app:
        thread = await app.create_thread(title="Review <change>")
        status = await app.status()
        assert status.input_prediction_enabled and status.input_prediction_acp_enabled
        assert not status.input_prediction_include_workers
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="请审核 <改动>。")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        primary = await app._store.usage.latest_root_request(thread_id=thread.thread_id)
        await asyncio.wait_for(finished.wait(), timeout=5)
        assert not errors, errors
        ((messages, info),) = calls
        assert info.instructions == STANDALONE_PREDICTION_PROMPT
        assert info.model_settings == {"openai_transport": "http", "openai_store": False, "max_tokens": 4096}
        parameters = info.model_request_parameters
        assert parameters.thinking == "low" and parameters.cache is True
        assert parameters.output_mode == "text" and parameters.allow_text_output and not parameters.allow_image_output
        assert not (parameters.native_tools or parameters.function_tools or parameters.output_tools)
        stable, current = (part.content for part in messages[0].parts)
        assert (
            stable.startswith("<memory-context") and "<thread-context" not in stable and "<conversation" not in stable
        )
        assert current.startswith("<thread-context")
        reference = f"{stable}\n{current}"
        assert re.findall(r'^<([\w-]+) trust="reference-only">$', reference, re.MULTILINE) == [
            "memory-context",
            "thread-context",
            "conversation",
        ]
        assert reference.endswith("\n</conversation>")
        assert "User: 请审核 &lt;改动&gt;。" in reference and "Assistant: done:" in reference
        assert "Title: Review &lt;change&gt;" in reference and "Project: Main" in reference
        assert "GLOBAL" not in reference and "PROJECT" not in reference
        assert "Global memory &amp; terminology" in stable and "Ask to merge after a review" in stable
        assert all(text not in reference for text in ("Other files:", "decisions/deep.md", "decision body is not read"))
        suggestion = await _published(app, thread.thread_id)
        assert (suggestion.text if suggestion else None) == expected
        usage = await app.thread_usage(thread_id=thread.thread_id)
        assert sum(group.totals.model_requests for group in usage.groups if group.source == "input_prediction") == 1
        assert await app._store.usage.latest_root_request(thread_id=thread.thread_id) == primary


@pytest.mark.parametrize(
    "route, policy, stable_prefix, affinity_enabled",
    [
        ("anthropic:claude-sonnet-5-5", "{anthropic: 1h}", True, True),
        ("openrouter:anthropic/claude-sonnet-4.6", "{anthropic: 1h}", True, True),
        ("openai-responses:gpt-6.2-sol", "{openai: 12h}", True, True),
        ("openai-responses:gpt-6.2-sol", "{openai: 12h}", True, False),
        ("openai-responses:gpt-6.2-sol", "{openai: 12h}", False, True),
        ("openai-responses:gpt-6.2-sol", "false", True, True),
        ("anthropic:claude-sonnet-5-5", "false", True, True),
    ],
)
async def test_acp_prediction_cache_and_affinity_reach_the_provider_request(
    tmp_path, monkeypatch, route, policy, stable_prefix, affinity_enabled
):
    root = _prediction_config(tmp_path, acp=True)
    root.write_text(root.read_text(encoding="utf-8") + f"auto_prompt_cache: {policy}\n", encoding="utf-8")
    if stable_prefix:
        memory = tmp_path / "memory/global/MEMORY.md"
        memory.parent.mkdir(parents=True)
        memory.write_text("Remember this shared convention.", encoding="utf-8")
    expect_openai_key = route.startswith("openai") and policy != "false" and stable_prefix and affinity_enabled
    monkeypatch.setenv("A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED", str(affinity_enabled).lower())
    model_file = tmp_path / "models/primary.yaml"
    source = yaml.safe_load(model_file.read_text(encoding="utf-8"))
    source.update(
        route=route,
        model_configuration={"session_affinity_header": "x-test-affinity"},
        settings={"extra_body": {"should_not_leak": True}},
    )
    model_file.write_text(yaml.safe_dump(source), encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "local-fixture-key")
    calls = []
    finished = asyncio.Queue()
    post_run = InputPredictionPlugin.post_run

    async def observe(self, context):
        try:
            await post_run(self, context)
        finally:
            await finished.put(context.thread_id)

    def reject(request):
        calls.append((request.headers["x-test-affinity"], json.loads(request.content)))
        return httpx2.Response(400, json={"error": {"message": "Captured local test request"}})

    def scripted_client(**kwargs):
        return create_model_http_client(**kwargs, transport=httpx2.MockTransport(reject))

    monkeypatch.setattr(InputPredictionPlugin, "post_run", observe)
    monkeypatch.setattr(routes, "create_model_http_client", scripted_client)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        expected_projects = ["project-main", "project-main", "global"] if expect_openai_key else ["project-main"]
        for i, project in enumerate(expected_projects):
            thread = await app.create_thread(
                defaults=NewThreadDefaults(project_id=None if project == "global" else project)
            )
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=f"Review change {i}.")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert await asyncio.wait_for(finished.get(), timeout=5) == thread.thread_id
        assert [header for header, _ in calls] == [
            derive_model_affinity_id(f"input-prediction:{p}") for p in expected_projects
        ]

    if expect_openai_key:
        assert [body["prompt_cache_key"] for _, body in calls] == [header for header, _ in calls]
    else:
        assert all("prompt_cache_key" not in body for _, body in calls)

    _, body = calls[0]
    assert body["stream"] and "should_not_leak" not in body and not body.get("tools")
    if route.startswith("openai"):
        if policy != "false":
            assert body["prompt_cache_options"]["ttl"] == "12h"
        assert body["store"] is False and body["max_output_tokens"] == 4096
    else:
        blocks = [part for message in body["messages"] if message["role"] == "user" for part in message["content"]]
        cached = [part for part in blocks if "cache_control" in part]
        if policy == "false":
            assert not cached
        else:
            (prefix,) = cached
            assert prefix["cache_control"]["ttl"] == "1h" and prefix["text"].startswith("<memory-context")
        if route.startswith("anthropic"):
            assert body["thinking"]["type"] == "adaptive"
            assert body["output_config"]["effort"] == "low"
            assert body["max_tokens"] == 4096


async def test_acp_coordinator_prediction_labels_messages_by_sender_ownership(tmp_path, monkeypatch):
    root = _prediction_config(tmp_path, acp=True)
    finished = asyncio.Queue()
    references = []
    post_run = InputPredictionPlugin.post_run

    async def observed(self, context):
        await post_run(self, context)
        await finished.put(context.metadata["execution_id"])

    async def resolve(self, *args, **kwargs):
        async def sample(messages, info):
            references.append(messages[0].parts[-1].content)
            yield NO_SUGGESTION

        return FunctionModel(stream_function=sample)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    monkeypatch.setattr(InputPredictionPlugin, "post_run", observed)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        lead = await app.create_thread(coordinator=True)
        ordinary = await app.create_thread()
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        for sender, message in [(ordinary, "Independent update."), (worker, "Delegated report.")]:
            accepted = await controller(app).send_thread_message(
                source_thread_id=sender.thread_id, thread_id=lead.thread_id, message=message
            )
            receipt = accepted["receipt"]["receipt_id"]
            assert (await app.wait_root_operation(receipt)).status is RootOperationStatus.completed
            assert await asyncio.wait_for(finished.get(), timeout=5) == receipt
        assert "Thread: Independent update." in references[-1]
        assert "Worker: Delegated report." in references[-1]


async def test_empty_acp_conversation_skips_standalone_model_resolution(tmp_path, monkeypatch):
    root = _prediction_config(tmp_path, acp=True)
    resolve = AsyncMock()
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        thread = await app.create_thread()
        context = Mock(spec=PluginPostRunContext, thread_id=thread.thread_id, metadata={})
        assert await app._predict_acp_input(context) is None
        resolve.assert_not_awaited()


@pytest.mark.parametrize(
    "acp,model,worker,include_workers,expected",
    [
        (True, False, False, False, False),
        (True, True, True, False, False),
        (True, True, True, True, True),
        (False, True, True, False, False),
        (False, True, True, True, True),
    ],
)
async def test_prediction_admission_tracks_acp_model_and_worker_opt_in(
    tmp_path, monkeypatch, acp, model, worker, include_workers, expected
):
    root = _prediction_config(tmp_path, acp=acp, model=model, workers=include_workers)
    finished = asyncio.Event()
    generate = InputPredictionPlugin.post_run

    async def stream(messages, info):
        yield "Ready."

    async def resolver(self, *args, **kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolver)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolver)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        owner = (await app.create_thread(coordinator=True)).thread_id if worker else None
        thread = await app.create_thread(coordinator_thread_id=owner)

        async def observed(self, context):
            is_target = context.thread_id == thread.thread_id
            if is_target:
                assert expected, "Ineligible execution attached the prediction plugin"
            await generate(self, context)
            if is_target:
                finished.set()

        monkeypatch.setattr(InputPredictionPlugin, "post_run", observed)
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Hello.")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        if expected:
            await asyncio.wait_for(finished.wait(), timeout=5)
            assert await _published(app, thread.thread_id) is not None
        else:
            assert await _published(app, thread.thread_id) is None
            detail = await app.get_thread(thread.thread_id)
            assert detail.continuation_id and detail.thread.last_execution
            assert not await app._prediction_eligible(
                thread.thread_id,
                detail.continuation_id,
                detail.thread.last_execution.execution_id,
                "acp_agent" if acp else "agent",
            )


async def _entries(items):
    for item in items:
        yield item, False


@pytest.mark.parametrize(
    "sender_roles, sender",
    [({"thread-related": "Worker"}, "Worker"), ({"thread-related": "Coordinator"}, "Coordinator"), ({}, "Thread")],
)
async def test_prediction_context_anchors_human_inputs_and_keeps_the_end_of_the_last_reply(sender_roles, sender):
    def entry(position, kind, text, **metadata):
        return TranscriptEntry(
            position=position,
            message_kind="response" if kind == "assistant" else "request",
            parts=(TranscriptPart(kind=kind, text=text, metadata=ContentMetadata(**metadata)),),
        )

    # ACP keeps the visible metadata and drops the hidden thread-message-context part.
    leading = [
        entry(0, "user", "Visible thread", harness_ui={"thread_message": {"source_thread_id": "thread-related"}}),
        entry(1, "user", "Hidden marker", source_id="a13n-harness-ui.thread-message-context"),
        entry(
            2,
            "user",
            "First anchor",
            harness_ui={
                "selected_skills": [{"name": "review"}],
                "attachment": {"attachment_id": "file-1", "name": "review.md", "media_type": "text/plain"},
            },
        ),
        entry(3, "assistant", "First reply"),
        entry(4, "user", "Second anchor"),
        entry(5, "user", "Third prompt is not an anchor"),
    ]

    tail = [entry(position, "user", f"Recent {position}") for position in range(20, 31)]
    tail.extend(
        [
            entry(31, "user", "Unknown sender", harness_ui={"thread_message": {}}),
            entry(32, "user", "Related thread", harness_ui={"thread_message": {"source_thread_id": "thread-related"}}),
            entry(33, "user", "Unrelated thread", harness_ui={"thread_message": {"source_thread_id": "thread-other"}}),
            entry(34, "assistant", "Reply intro " + "x" * 3800 + " Ready for merge approval?"),
        ]
    )
    conversation = await conversation_reference(_entries(leading), _entries(reversed(tail)), sender_roles=sender_roles)
    assert conversation.has_user_text
    reference = conversation.text
    assert "User: [Skills: review] [Attachments: review.md]" in reference
    assert "Second anchor" not in reference and "Third prompt" not in reference and "Recent 20" not in reference
    assert f"{sender}: Related thread" in reference
    assert "Thread: Unrelated thread" in reference
    assert "Unknown sender" not in reference
    assert "Reply intro" in reference and "Ready for merge approval?" in reference
    assert reference.count("x") < 2800


def test_prediction_language_fallback_applies_only_without_human_text():
    fallback = "Preferred language: 中文. " + "x" * 800
    common = {"thread": "Role: coordinator", "guidance": fallback, "memory": ""}
    prefix, current = prediction_reference(
        conversation=ConversationReference("User: [Attachments: screenshot.png]\nAssistant: User: This is quoted."),
        **common,
    )
    assert "Preferred language: 中文." in prefix
    assert len(prefix.splitlines()[1]) <= 600
    assert current.startswith("<thread-context")
    (current,) = prediction_reference(
        conversation=ConversationReference("User: Please merge.", has_user_text=True), **common
    )
    assert "<global-guidance" not in current


@pytest.mark.parametrize("substantive_final_reply", [False, True], ids=["adjacent-fragments", "stale-progress"])
async def test_prediction_context_keeps_recent_user_voice_through_long_worker_history(substantive_final_reply):
    entries = []

    def add(speaker, text):
        worker = (
            {"harness_ui": {"thread_message": {"source_thread_id": "thread-worker"}}} if speaker == "worker" else {}
        )
        entries.append(
            TranscriptEntry(
                position=len(entries),
                message_kind="response" if speaker == "assistant" else "request",
                parts=(
                    TranscriptPart(
                        kind="assistant" if speaker == "assistant" else "user",
                        text=text,
                        metadata=ContentMetadata.model_validate(worker),
                    ),
                ),
            )
        )

    add("user", "Initial task anchor")
    add("user", "Obsolete follow-up")
    for i in range(1, 4):
        add("user", f"Recent human style {i}")
    for i in range(12):
        for j in range(8):
            add("worker", f"Report {i}.{j}: " + "w" * 400)
        add("assistant", f"Checkpoint {i}")
    add("assistant", "Completed integration. " + "p" * 1800 + " Previous turn conclusion.")
    add("worker", "The result was forwarded.")
    add("assistant", "Progress before final reply.")
    if substantive_final_reply:
        add("assistant", "CI still pending. " + "s" * 750)
    add("assistant", "Final intro. " + ("f" * 3600 + " " if substantive_final_reply else "") + "Ready to merge?")
    add("worker", "Absorbed result.")
    add("worker", "Absorbed settlement notice.")

    result = await conversation_reference(
        _entries(entries), _entries(reversed(entries)), sender_roles={"thread-worker": "Worker"}, quiet_completion=True
    )
    assert result.has_user_text
    text = result.text
    assert "User: Initial task anchor" in text and "Obsolete follow-up" not in text
    assert all(f"User: Recent human style {i}" in text for i in range(1, 4))
    assert "Report 11.5" not in text and "Report 11.6" in text and "Report 11.7" in text
    assert "w" * 301 not in text
    assert "Completed integration." in text and "Previous turn conclusion." in text and text.count("p") < 800
    if substantive_final_reply:
        assert "Assistant: Final intro." in text
        assert "Progress before final reply." not in text and "CI still pending." not in text
    else:
        assert "Assistant: Progress before final reply.\n\nFinal intro." in text
    assert text.endswith("Ready to merge?") and "Absorbed" not in text

    without_reply = [entry for entry in entries if entry.message_kind != "response"]
    assert not (
        await conversation_reference(
            _entries(without_reply), _entries(reversed(without_reply)), sender_roles={}, quiet_completion=True
        )
    ).text


@pytest.mark.parametrize(
    "raw, expected",
    [
        (" \n\t ", None),
        (None, None),
        ("No_Suggestion", None),
        ("[no_suggestion]", None),
        ("<NO_SUGGESTION>", None),
        ("`NO_SUGGESTION`", None),
        ("(NO_SUGGESTION)", None),
        ("\uff08NO_SUGGESTION\uff09", None),
        ("NO_SUGGESTION.", None),
        ("NO_SUGGESTION。", None),
        ("`no_suggestion`。", None),
        ("[NO_SUGGESTION].", None),
        ("[NO_SUGGESTION).", "[NO_SUGGESTION)."),
        ("Use `NO_SUGGESTION` as the fallback.", "Use `NO_SUGGESTION` as the fallback."),
        ('"NO_SUGGESTION"', None),
        ('"NO_SUGGESTION".', None),
        ("“NO_SUGGESTION”。", None),
        ("\u2018NO_SUGGESTION.\u2019", None),
        ("NO_SUGGESTION\n\nNo follow-up needed.", None),
        ("Looks good.\n\nNO_SUGGESTION.\nCheck progress?", None),
        ("要检查吗\uff1fNO_SUGGESTION", None),
        ("要检查吗\uff1f NO_SUGGESTION.", None),
        ("请检查NO_SUGGESTION", None),
        ("Use `NO_SUGGESTION`.", "Use `NO_SUGGESTION`."),
        ('Set the value to "NO_SUGGESTION".', 'Set the value to "NO_SUGGESTION".'),
        ("Use FLAG_NO_SUGGESTION", "Use FLAG_NO_SUGGESTION"),
        ("```\n[NO_SUGGESTION]\n```", None),
        ("```text\n(NO_SUGGESTION)。\n```", None),
        ("```text\nRun the checks.\n```", "Run the checks."),
        ("```TXT\nCheck the draft.\n```", "Check the draft."),
        ("```markdown\nMake these changes:\n\n- Add a test.\n```", "Make these changes:\n\n- Add a test."),
        ("```python\nprint('ready')\n```", "```python\nprint('ready')\n```"),
        ("```markdown\nRun this:\n```sh\nmake test\n```\n```", "```markdown\nRun this:\n```sh\nmake test\n```\n```"),
        ("“Please proceed.\r\n\r\n  - Keep the fixtures. \t\r”", "Please proceed.\n\n  - Keep the fixtures."),
        ("'Yes, please merge.'", "Yes, please merge."),
        ("\n```\n\r\nStart here.   \n\t\n\n\n Then run tests. \n\n```\n", "Start here.\n\n Then run tests."),
        ('"First option" or "second option"?', '"First option" or "second option"?'),
        (
            "Use `<input>` with a > b && c < d.\n\n```bash\necho ok\n```",
            "Use `<input>` with a > b && c < d.\n\n```bash\necho ok\n```",
        ),
        ("Fix <conversation-item>.", "Fix <conversation-item>."),
        ("Follow up with Alice.\n\tCoordinator: report", None),
        (" assistant: I am ready.", None),
        ("USER\uff1aGo ahead.", None),
        ("worker: Results are ready.", None),
        ("Message from Thread thread_abc: Sent.", None),
        ('The change is good.\n<project-guidance trust="reference-only">', None),
        ("Merge.\n</conversation>", None),
        ("Merge.\n<thread-context>", None),
        ("Merge.\n<global-guidance>", None),
        ("Merge.\n<memory-context>", None),
        ("Use &lt;input&gt; &amp; compare.", None),
        ("Use &#x3C;input&#x3E;.", None),
        ("x" * 1601, None),
        ("\n".join(["next step"] * 17), None),
    ],
)
def test_normalize_prediction_preserves_prose_and_discards_invalid_output(raw, expected):
    assert normalize_prediction(raw) == expected


@pytest.mark.parametrize(
    "invalid",
    ["\x00", "\ufffc", "\ufffd", "\v", "\x1f", "\x7f", "\x85", "\u061c", "\u202a", "\u202e", "\u2066", "\u2069"],
)
def test_normalize_prediction_rejects_controls_before_trimming(invalid):
    assert normalize_prediction(f"Please continue.{invalid}") is None


async def test_quiet_completion_does_not_check_prediction_eligibility(tmp_path, monkeypatch):
    root = _prediction_config(tmp_path, acp=False)
    finished = asyncio.Event()
    generated = AsyncMock()
    checked = AsyncMock()
    post_run = InputPredictionPlugin.post_run

    async def observed(self, context):
        await post_run(self, context)
        assert context.metadata.get("quiet_completion") is True
        finished.set()

    async def stream(messages, info):
        yield {0: DeltaToolCall(name="finish_silently", json_args="{}", tool_call_id="quiet")}

    async def resolver(self, *args, **kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(InputPredictionPlugin, "post_run", observed)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolver)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", generated)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        monkeypatch.setattr(app, "_prediction_eligible", checked)
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="No reply needed.")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        await asyncio.wait_for(finished.wait(), timeout=5)
        checked.assert_not_awaited()
        generated.assert_not_awaited()
        assert await _published(app, thread.thread_id) is None


@pytest.mark.parametrize("case", ["carry", "buffered", "after_failure"])
async def test_acp_prediction_after_quiet_worker_settlement(tmp_path, monkeypatch, case):
    gate = tmp_path / "release-peer"
    root = _prediction_config(
        tmp_path, "quiet-lifecycle", "no-steering", "partial-failure", f"steer-gate={gate}", acp=True
    )
    finished = asyncio.Queue()
    references = []
    post_run = InputPredictionPlugin.post_run

    async def observe(self, context):
        await post_run(self, context)
        if context.metadata["quiet_completion"] or (case != "buffered" and context.result.status == "completed"):
            await finished.put(context.metadata)

    async def resolve(self, *args, **kwargs):
        async def sample(messages, info):
            references.append(messages[0].parts[-1].content)
            yield "Please prepare the handoff."

        return FunctionModel(stream_function=sample)

    async def resolve_worker(self, *args, **kwargs):
        async def reply(messages, info):
            yield "Worker verified the fix."

        return FunctionModel(stream_function=reply)

    monkeypatch.setattr(InputPredictionPlugin, "post_run", observe)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve_worker)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(
            coordinator_thread_id=lead.thread_id, defaults=NewThreadDefaults(agent_id="agent-assistant")
        )
        # Seed a previous worker continuation without delivering its first-start notice to the Coordinator.
        on_settled = app._root_runs._on_settled
        assert on_settled is not None
        worker_settled = asyncio.Event()

        async def after_worker_settlement(project_id, operation):
            await on_settled(project_id, operation)
            if operation.receipt.thread_id == worker.thread_id:
                worker_settled.set()

        monkeypatch.setattr(app._root_runs, "_on_settled", after_worker_settlement)
        await app.set_auto_followup(lead.thread_id, False)
        setup = await app.submit_thread(thread_id=worker.thread_id, prompt="Prepare to verify the fix.")
        assert (await app.wait_root_operation(setup.receipt_id)).status is RootOperationStatus.completed
        await asyncio.wait_for(worker_settled.wait(), timeout=5)
        await app.set_auto_followup(lead.thread_id, True)
        worker_settled.clear()

        superseded = None
        if case != "buffered":
            first = await app.submit_thread(thread_id=lead.thread_id, prompt="Report current status.")
            assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
            initial = await asyncio.wait_for(finished.get(), timeout=5)
            assert initial["execution_id"] == first.receipt_id and not initial["quiet_completion"]
            assert await _published(app, lead.thread_id) is not None
            if case == "after_failure":
                failed = await app.submit_thread(thread_id=lead.thread_id, prompt="fail-steering-prompt")
                assert (await app.wait_root_operation(failed.receipt_id)).status is RootOperationStatus.failed
                superseded = (await app.get_thread(lead.thread_id)).continuation_id
                assert superseded is not None and superseded != initial["continuation_id"]
                transcript = await app.get_thread_transcript(thread_id=lead.thread_id)
                assert any(
                    part.text == "Unfinished response before failure."
                    for entry in transcript.entries
                    for part in entry.parts
                )
            work = await app.submit_thread(thread_id=worker.thread_id, prompt="Verify the fix.")
        else:
            async with asyncio.timeout(10), app.live_events(root_thread_id=lead.thread_id) as live:
                first = await app.submit_thread(thread_id=lead.thread_id, prompt="wait-steer")
                while ((await live.receive()).payload or {}).get("delta") != "waiting":
                    pass
                work = await app.submit_thread(thread_id=worker.thread_id, prompt="Verify the fix.")
                await worker_settled.wait()
                assert app._thread_tools is not None and await app._thread_tools.has_pending_followups(lead.thread_id)
                assert await _published(app, lead.thread_id) is None
                gate.touch()
        first_outcome = await app.wait_root_operation(first.receipt_id)
        assert first_outcome.status is RootOperationStatus.completed
        assert (await app.wait_root_operation(work.receipt_id)).status is RootOperationStatus.completed
        quiet = await asyncio.wait_for(finished.get(), timeout=5)
        detail = await app.get_thread(lead.thread_id)
        completion = detail.thread.completion
        assert completion is not None and completion.run_id == first_outcome.run_id
        assert quiet["quiet_completion"] and quiet["quiet_followup_from"] == (superseded or completion.continuation_id)
        assert quiet["continuation_id"] != completion.continuation_id
        suggestion = await _published(app, lead.thread_id)
        assert suggestion is not None and suggestion.text == "Please prepare the handoff."
        assert suggestion.continuation_id == quiet["continuation_id"]
        assert len(references) == (2 if case == "after_failure" else 1)
        reference = references[-1]
        reply = "waiting" if case == "buffered" else "done:Report current status."
        assert reference.endswith(f"Assistant: {reply}\n</conversation>")
        assert all(
            text not in reference
            for text in ("Host notification", "Unfinished response before failure.", "fail-steering-prompt")
        )


async def test_scheduled_quiet_completion_does_not_check_prediction_eligibility(tmp_path, monkeypatch):
    root = _prediction_config(tmp_path, acp=False)
    finished = asyncio.Queue()
    post_run = InputPredictionPlugin.post_run
    calls = 0

    async def observe(self, context):
        await post_run(self, context)
        await finished.put(context.metadata)

    async def resolve(self, *args, **kwargs):
        async def stream(messages, info):
            nonlocal calls
            calls += 1
            if calls == 1:
                yield "Visible answer."
            else:
                yield {0: DeltaToolCall(name="finish_silently", json_args="{}", tool_call_id="quiet-schedule")}

        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    monkeypatch.setattr(InputPredictionPlugin, "post_run", observe)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        checked = AsyncMock(return_value=False)
        monkeypatch.setattr(app, "_prediction_eligible", checked)
        thread = await app.create_thread()
        first = await app.submit_thread(thread_id=thread.thread_id, prompt="Check status.")
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        assert (await asyncio.wait_for(finished.get(), timeout=5))["execution_id"] == first.receipt_id
        checked.assert_awaited_once()
        checked.reset_mock()
        completion = (await app.get_thread(thread.thread_id)).thread.completion
        assert completion is not None
        schedules = app.schedules()
        schedule = await schedules.create(
            ScheduleCreate(
                name="Quiet check",
                prompt="Check again silently.",
                target=ExistingThread(thread_id=thread.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        run = await schedules.run_now(schedule.schedule_id)
        assert run.receipt_id is not None
        assert (await app.wait_root_operation(run.receipt_id)).status is RootOperationStatus.completed
        metadata = await asyncio.wait_for(finished.get(), timeout=5)
        assert metadata["quiet_completion"] and metadata["quiet_followup_from"] is None
        checked.assert_not_awaited()
        assert (await app.get_thread(thread.thread_id)).thread.completion == completion


async def test_acp_prediction_language_fallback_ignores_scheduled_prompt(tmp_path, monkeypatch):
    root = _prediction_config(tmp_path, acp=True)
    (tmp_path / "AGENTS.md").write_text("Preferred language: 中文。", encoding="utf-8")
    received = asyncio.Queue()

    async def resolve(self, *args, **kwargs):
        async def sample(messages, info):
            await received.put(tuple(part.content for part in messages[0].parts))
            yield NO_SUGGESTION

        return FunctionModel(stream_function=sample)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        thread = await app.create_thread()
        schedules = app.schedules()
        schedule = await schedules.create(
            ScheduleCreate(
                name="Automated check",
                prompt="Poll work status.",
                target=ExistingThread(thread_id=thread.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        run = await schedules.run_now(schedule.schedule_id)
        assert run.receipt_id is not None
        assert (await app.wait_root_operation(run.receipt_id)).status is RootOperationStatus.completed
        prefix, context = await asyncio.wait_for(received.get(), timeout=5)
        assert "<global-guidance" in prefix and "Preferred language: 中文。" in prefix
        assert "User:" not in context and "Scheduled: Poll work status." in context


async def test_acp_prediction_uses_retained_long_user_text_preview(tmp_path, monkeypatch):
    root = _prediction_config(tmp_path, acp=True)
    root.write_text(root.read_text(encoding="utf-8") + "input:\n  long_text_threshold_chars: 300\n", encoding="utf-8")
    finished = asyncio.Event()
    references = []

    async def resolve(self, *args, **kwargs):
        async def sample(messages, info):
            references.append(messages[0].parts[-1].content)
            finished.set()
            yield NO_SUGGESTION

        return FunctionModel(stream_function=sample)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(
            thread_id=thread.thread_id, prompt="请核对长输入的开头。" + "段" * 2500 + "Unsent long-text tail."
        )
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        await asyncio.wait_for(finished.wait(), timeout=5)
        (reference,) = references
        assert "User: 请核对长输入的开头。" in reference
        assert "Unsent long-text tail." not in reference and "段" * 600 not in reference


async def test_coordinator_prediction_waits_for_worker_settlement_and_a_new_reply(tmp_path, monkeypatch):
    root = _prediction_config(tmp_path, acp=False)
    worker_release = asyncio.Event()
    worker_settling = asyncio.Event()
    deliver = asyncio.Event()
    worker_settled = asyncio.Event()
    publish_waiting = asyncio.Event()
    publish_release = asyncio.Event()
    finished = asyncio.Queue()
    post_run = InputPredictionPlugin.post_run
    suggestions = []

    async def observed(self, context):
        try:
            await post_run(self, context)
        finally:
            await finished.put(context.metadata["execution_id"])

    async def foreground(self, context, model_id):
        async def stream(messages, info):
            if context.deps.thread_id == worker.thread_id:
                await worker_release.wait()
                yield "Finished the report."
            elif "Review it now." in str(messages[-1]) or "<goal-check>" in str(messages[-1]):
                yield "Report verified. Ready for the handoff?\n[GOAL_COMPLETE]"
            else:
                yield "Waiting for the worker report."

        return FunctionModel(stream_function=stream)

    async def prediction(self, *args, **kwargs):
        async def stream(messages, info):
            suggestions.append(messages[-1].parts[0].content)
            yield "Yes, please hand it off."

        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(InputPredictionPlugin, "post_run", observed)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", foreground)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", prediction)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        await app.set_auto_followup(lead.thread_id, False)
        runs = app._root_runs
        on_settled = runs._on_settled
        assert on_settled is not None

        async def settle(project_id, operation):
            if operation.receipt.thread_id != worker.thread_id:
                await on_settled(project_id, operation)
                return
            worker_settling.set()
            await deliver.wait()
            await on_settled(project_id, operation)
            worker_settled.set()

        monkeypatch.setattr(runs, "_on_settled", settle)

        async def reply(prompt, *, mode="normal"):
            receipt = await app.submit_thread(thread_id=lead.thread_id, prompt=prompt, mode=mode)
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status is RootOperationStatus.completed
            assert await asyncio.wait_for(finished.get(), timeout=5) == receipt.receipt_id
            return receipt, result

        try:
            await app.submit_thread(thread_id=worker.thread_id, prompt="Write the report.")
            await reply("Any progress?")
            assert not suggestions
            worker_release.set()
            await asyncio.wait_for(worker_settling.wait(), timeout=5)
            assert await runs.active(worker.thread_id) is None
            await reply("Is it done?")
            assert not suggestions
            receipt, waiting = await reply("Verify the worker report.", mode="goal")
            assert waiting.goal is not None and waiting.goal.status == "waiting"
            assert not suggestions
            deliver.set()
            await asyncio.wait_for(worker_settled.wait(), timeout=5)
            continuation_id = (await app.get_thread(lead.thread_id)).continuation_id
            assert continuation_id is not None
            assert not await app._prediction_eligible(lead.thread_id, continuation_id, receipt.receipt_id, "agent")
            _, final = await reply("Review it now.")
            assert final.goal is not None and final.goal.status == "verified"
            assert suggestions == [PREDICTION_PROMPT]
            published = await _published(app, lead.thread_id)
            assert published is not None and published.text == "Yes, please hand it off."

            # Admit a worker while the draft save is awaiting completion.
            draft = await app.shared_draft(lead.thread_id)
            persist = draft._persist
            assert persist is not None

            async def pause_during_save(value):
                if not publish_waiting.is_set():
                    publish_waiting.set()
                    await publish_release.wait()
                await persist(value)

            monkeypatch.setattr(draft, "_persist", pause_during_save)
            worker_release.clear()
            followup = await app.submit_thread(thread_id=lead.thread_id, prompt="Review it now.")
            await asyncio.wait_for(publish_waiting.wait(), timeout=5)
            await app.submit_thread(thread_id=worker.thread_id, prompt="Check one more detail.")
            publish_release.set()
            assert await asyncio.wait_for(finished.get(), timeout=5) == followup.receipt_id
            assert len(suggestions) == 2
            assert (await app.get_thread(lead.thread_id)).continuation_id != published.continuation_id
            assert await _published(app, lead.thread_id) == published
            stored = await app._store.drafts.get(lead.thread_id)
            assert stored is not None
            assert SharedDraft(thread_id=lead.thread_id, stored=stored).prediction == published
        finally:
            worker_release.set()
            deliver.set()
            publish_release.set()

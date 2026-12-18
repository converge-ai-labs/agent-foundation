import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from math import inf
from unittest.mock import AsyncMock, Mock

import httpx2
import pytest
import yaml
from a13n_harness import PluginPostRunContext
from a13n_harness.content import ContentMetadata
from a13n_harness.models.transport import create_model_http_client
from a13n_harness.providers.model import routes
from a13n_harness_ui import dictation_workspace
from a13n_harness_ui.app import HarnessUiIntegrations, open_harness_ui_app
from a13n_harness_ui.chat_titles import TitleMessage
from a13n_harness_ui.input_prediction import (
    NO_SUGGESTION,
    PREDICTION_PROMPT,
    STANDALONE_PREDICTION_PROMPT,
    InputPredictionPlugin,
    conversation_reference,
    normalize_prediction,
)
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.shared_drafts import SharedDraft, composer_options, options_document
from a13n_harness_ui.surfaces import (
    RootOperationStatus,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
    TranscriptEntry,
    TranscriptPart,
)
from pydantic_ai.messages import ModelMessage, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIResponsesModelSettings

from .app_test_support import _settings, _write_configuration
from .test_acp_execution import _ui_peer_config
from .test_model_provider_plugins import ExampleProvider
from .test_thread_collaboration import controller

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


LONG_PREDICTION = "Please add an example for each of the proposed changes. " * 12


async def _published(app, thread_id):
    return (await app.shared_draft(thread_id)).prediction


@pytest.mark.parametrize("native_search", [False, True], ids=["plain", "native-search"])
@pytest.mark.parametrize("answer", [TextPart(LONG_PREDICTION), ToolCallPart("not_executed", {}), RuntimeError])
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

    defaults = OpenAIResponsesModelSettings(openai_native_tools=({"type": "web_search"},)) if native_search else None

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

        async def manual_title(thread_id, messages, source, model_id):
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


def _prediction_config(tmp_path, *, acp, model=True, workers=False):
    root = _write_configuration(tmp_path)
    if acp:
        _ui_peer_config(tmp_path)
        root.write_text(root.read_text() + "  project: project-main\n")
    fields = "enabled: true"
    if model:
        fields += ", model: model-primary"
    if workers:
        fields += ", include_workers: true"
    root.write_text(root.read_text() + f"auto_chat_title: false\ninput_prediction: {{{fields}}}\n")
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
    # Exercise workspace context independently of its best-effort lookup deadline.
    monkeypatch.setattr("a13n_harness_ui.app._DICTATION_REFERENCE_SECONDS", inf)
    root = _prediction_config(tmp_path, acp=True)
    (tmp_path / "AGENTS.md").write_text("<GLOBAL> 中文", encoding="utf-8")
    (tmp_path / "workspace/AGENTS.md").write_text("<PROJECT> conventions")
    for file, text in {
        "global/MEMORY.md": "Global memory & terminology",
        "global/preferences/chat.md": "Keep it brief",
        "projects/project-main/workflow/review.md": "Ask to merge after a review",
        "projects/project-main/decisions/deep.md": "decision body is not read",
    }.items():
        path = tmp_path / "memory" / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    model_path = tmp_path / "models/primary.yaml"
    model_source = yaml.safe_load(model_path.read_text())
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
    model_path.write_text(yaml.safe_dump(model_source))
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
        assert recipe.settings == {} and recipe.automatic_cache_keys == ()
        assert recipe.model_configuration == {"workspace": "review-workspace"}
        assert prediction == "standalone" and not notify_selection
        return PredictionModel(stream_function=sample, profile={"supports_thinking": True})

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
        assert info.model_settings == {"openai_transport": "http", "openai_store": False, "max_tokens": 512}
        parameters = info.model_request_parameters
        assert parameters.thinking is False
        assert parameters.output_mode == "text" and parameters.allow_text_output and not parameters.allow_image_output
        assert not (parameters.native_tools or parameters.function_tools or parameters.output_tools)
        stable, current = (part.content for part in messages[0].parts)
        assert "<conversation" not in stable and current.startswith("<memory-context")
        reference = f"{stable}\n{current}"
        sections = ["global-guidance", "memory-context", "thread-context", "conversation"]
        if dictation_workspace._DIRECTORY_FDS:
            sections.insert(1, "project-guidance")
        assert re.findall(r'^<([\w-]+) trust="reference-only">$', reference, re.MULTILINE) == sections
        assert reference.endswith("\n</conversation>")
        assert "User: 请审核 &lt;改动&gt;。" in reference and "Assistant: done:" in reference
        assert "Title: Review &lt;change&gt;" in reference and "Project: Main" in reference
        assert "&lt;GLOBAL&gt; 中文" in reference
        assert ("&lt;PROJECT&gt; conventions" in reference) == dictation_workspace._DIRECTORY_FDS
        assert "Global memory &amp; terminology" in reference and "Ask to merge after a review" in reference
        assert "decisions/deep.md" in reference and "decision body is not read" not in reference
        suggestion = await _published(app, thread.thread_id)
        assert (suggestion.text if suggestion else None) == expected
        usage = await app.thread_usage(thread_id=thread.thread_id)
        assert sum(group.totals.model_requests for group in usage.groups if group.source == "input_prediction") == 1
        assert await app._store.usage.latest_root_request(thread_id=thread.thread_id) == primary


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
        context = Mock(spec=PluginPostRunContext, thread_id=thread.thread_id)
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

    async def anchors():
        for item in leading:
            yield item

    tail = [entry(position, "user", f"Recent {position}") for position in range(20, 31)]
    tail.extend(
        [
            entry(31, "user", "Related thread", harness_ui={"thread_message": {"source_thread_id": "thread-related"}}),
            entry(32, "user", "Unrelated thread", harness_ui={"thread_message": {"source_thread_id": "thread-other"}}),
            entry(33, "user", "Unknown sender", harness_ui={"thread_message": {}}),
            entry(34, "assistant", "Reply intro " + "x" * 3800 + " Ready for merge approval?"),
        ]
    )
    reference = await conversation_reference(anchors(), tail, sender_roles=sender_roles)
    assert "User: [Skills: review] [Attachments: review.md]" in reference
    assert "User: Second anchor" in reference
    assert "Third prompt" not in reference and "Recent 20" not in reference
    assert f"{sender}: Related thread" in reference
    assert "Thread: Unrelated thread" in reference
    assert "Thread: Unknown sender" in reference
    assert "Reply intro" in reference and "Ready for merge approval?" in reference
    assert reference.count("x") < 2800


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

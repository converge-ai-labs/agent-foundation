"""Exercise outbound ACP Host input, attachments, and device approvals."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from a13n_harness.acp import (
    acp_host_tool_turn_id,
)
from a13n_harness.context import AgentContext
from a13n_harness_ui import acp_execution
from a13n_harness_ui.acp_execution import AcpTurn
from a13n_harness_ui.acp_sessions import (
    AcpOptionChange,
    AcpSessions,
)
from a13n_harness_ui.configuration import canonical_digest
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.mcp_runtime.inputs import Inputs, McpInputResponse
from acp import schema
from pydantic_ai import RunContext
from pydantic_ai.messages import TextContent
from pydantic_ai.toolsets import FunctionToolset

from .acp_execution_support import _PEER, _latest_reply_text, _resource, _ui_peer_config

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("flow", ["files", "inbox"])
async def test_acp_host_inputs_and_inbox_links(tmp_path: Path, flow: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.browser import HostBrowsers
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload
    from a13n_harness_ui.webui import create_webui
    from httpx import ASGITransport, AsyncClient

    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text(
        'schema_version: "1"\ndefaults:\n  agent: acp-fixture\ninput:\n  long_text_threshold_chars: 512\n',
        encoding="utf-8",
    )
    directory = tmp_path / "acp_agents"
    directory.mkdir()
    peer_flags = (flow,)
    if flow == "inbox":
        # Advertise a ready binding without launching Chromium; the stdio peer
        # checks the real Browser capabilities via MCP tools/list on turn one.
        async def admit_browser(_self: HostBrowsers, _thread_id: str) -> str:
            return "fixture-browser"

        monkeypatch.setattr(HostBrowsers, "admit", admit_browser)
        peer_flags += ("browser",)
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", *peer_flags)})
    (directory / "fixture.yaml").write_text(resource.model_dump_json(exclude_none=True), encoding="utf-8")
    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=root,
        host_mode="webui",
    ) as app:
        thread = await app.create_thread()
        if flow == "files":
            attachment = await app.stage_thread_attachment(
                thread_id=thread.thread_id,
                upload=AttachmentUpload("sample.csv", b"name,value\nexample,42\n", "text/csv"),
            )
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                receipt = await app.submit_thread(
                    thread_id=thread.thread_id, prompt="initial line\n" * 80, attachment_ids=(attachment.attachment_id,)
                )

                async def peer_read_files() -> None:
                    while "Files read" not in str((await live.receive()).payload):
                        pass

                async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
                    ready = tasks.create_task(peer_read_files())
                    settled = tasks.create_task(app.wait_root_operation(receipt.receipt_id))
                    done, _ = await asyncio.wait((ready, settled), return_when=asyncio.FIRST_COMPLETED)
                    assert settled not in done, settled.result() if settled in done else None
                    await ready
                    steer = await app.steer_root_operation(receipt_id=receipt.receipt_id, message="steered line\n" * 80)
                    assert steer.accepted
                    outcome = await settled
                    assert outcome.status is RootOperationStatus.completed, outcome.failure
            assert (await app.get_thread(thread.thread_id)).thread.excerpt.latest_reply == "Steering file read"
            transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
            replies = [part.text for entry in transcript.entries for part in entry.parts if part.kind == "assistant"]
            assert replies == ["Files read", "Steering file read"]
            assert transcript.turns[0].preview.startswith("initial line initial line")
            assert "retained input file" not in transcript.turns[0].preview
            converted = [
                part.metadata.preview
                for entry in transcript.entries
                for part in entry.parts
                if (part.metadata.model_extra or {}).get("harness_ui", {}).get("long_text")
            ]
            assert len(converted) == 2
            assert [preview.splitlines()[0] for preview in converted if preview] == ["initial line", "steered line"]
        else:
            options = await app.acp_options(thread.thread_id)
            assert [(item.id, item.value) for item in options] == [("mode", "")]
            assert await app._store.threads.acp_state(thread.thread_id) is None
            assert (await app.get_thread(thread.thread_id)).continuation_id is None
            changed = await app.acp_options(thread.thread_id, AcpOptionChange(id="mode", value="plan"))
            assert changed[0].value == "plan"
            prewarmed = await app._store.threads.acp_state(thread.thread_id)
            assert prewarmed is not None
            post = app.inbox().post
            posted = asyncio.Queue()

            async def pause_after_post(**kwargs):
                item = await post(**kwargs)
                posted.put_nowait(item)
                await resume.acquire()
                return item

            monkeypatch.setattr(app.inbox(), "post", pause_after_post)
            for prompt, post_count in (("inbox exact", 1), ("inbox fallback", 2)):
                resume = asyncio.Semaphore(0)
                receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
                try:
                    for _ in range(post_count):
                        async with asyncio.timeout(10):
                            item = await posted.get()
                        operation = await app.get_root_operation(receipt.receipt_id)
                        assert operation.status is RootOperationStatus.running and operation.run_id is not None
                        if prompt == "inbox exact":
                            assert item.tool_call_id == "inbox-exact"
                            expected_turn = None
                        else:
                            assert acp_host_tool_turn_id(item.tool_call_id) == operation.run_id
                            expected_turn = operation.run_id
                        location = await app.inbox().location(item.item_id)
                        assert location.active_run_id == operation.run_id
                        assert location.continuation_id is None and location.turn_id == expected_turn
                        resume.release()
                finally:
                    for _ in range(post_count):
                        resume.release()
                outcome = await app.wait_root_operation(receipt.receipt_id)
                assert outcome.status is RootOperationStatus.completed, outcome.failure
            options = await app.acp_options(thread.thread_id)
            assert [(item.id, item.value) for item in options] == [("mode", "plan")]
            assert app._acp_sessions.matches(
                thread.thread_id, json.loads(prewarmed)["digest"], json.loads(prewarmed)["session_id"]
            )
            history = await app.get_thread_transcript(thread_id=thread.thread_id)
            items = (await app.inbox().page(state="open", before=None, limit=10)).items
            exact_turn, fallback_turn = history.turns
            assert len(items) == 3
            by_title = {item.title: item for item in items}
            exact = by_title["Review checkpoint"]
            milestone = by_title["Review started"]
            result = by_title["Review finished"]
            assert exact.tool_call_id == "inbox-exact"
            assert len({item.item_id for item in items}) == len({item.tool_call_id for item in items}) == 3
            fallback_entries = [entry for entry in history.entries if entry.position >= fallback_turn.input_position]
            assert not any(
                part.kind in {"assistant", "tool_result"} for entry in fallback_entries for part in entry.parts
            )

            legacy = await app.inbox().post(
                thread_id=thread.thread_id,
                tool_call_id=fallback_turn.turn_id,
                kind="result",
                title="Legacy item",
                message="Older Run ID anchor.",
            )

            @asynccontextmanager
            async def factory():
                yield app

            key = "fixture-key"
            server = create_webui(factory, api_key=key)
            async with (
                server.router.lifespan_context(server),
                AsyncClient(
                    transport=ASGITransport(app=server),
                    base_url="http://localhost",
                    headers={"Authorization": f"Bearer {key}"},
                ) as client,
            ):
                for item, turn in (
                    (exact, exact_turn),
                    (milestone, fallback_turn),
                    (result, fallback_turn),
                    (legacy, fallback_turn),
                ):
                    response = await client.get(f"/api/inbox/{item.item_id}/location")
                    assert response.status_code == 200
                    location = response.json()
                    assert (location["continuation_id"], location["turn_id"]) == (history.continuation_id, turn.turn_id)
                    assert location["active_run_id"] is None
                response = await client.get(f"/api/inbox/threads/{thread.thread_id}")
                assert response.status_code == 200
                posts = {post["item_id"]: post for post in response.json()}
                for item in (milestone, result):
                    post = posts[item.item_id]
                    assert post["has_transcript"] and post["turn_id"] == fallback_turn.turn_id
                assert posts[exact.item_id]["turn_id"] is None


async def test_acp_shell_review_on_app_callbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from a13n_harness.capabilities.tool_review import (
        AgentToolReviewer,
        ToolReviewAssessment,
        ToolReviewRequest,
        ToolReviewResult,
    )
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.models.test import TestModel

    reviewed: list[ToolReviewRequest] = []

    async def review(self, request: ToolReviewRequest, **_: Any) -> ToolReviewResult:
        reviewed.append(request)
        risk = "high" if request.arguments["command"] == ["denied"] else "low"
        return ToolReviewResult(assessment=ToolReviewAssessment(risk=risk, reason="Fixture assessment"))

    async def resolve(self, model_id: str, **_: Any) -> TestModel:
        return TestModel()

    monkeypatch.setattr(AgentToolReviewer, "review", review)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text(
        'schema_version: "1"\ndefaults:\n  agent: acp-fixture\nsecurity:\n  shell_review:\n'
        "    enable: true\n    model: model-review\n    risk_threshold: high\n    on_flagged: deny\n",
        encoding="utf-8",
    )
    directory = tmp_path / "acp_agents"
    directory.mkdir()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui")})
    (directory / "fixture.yaml").write_text(
        json.dumps(resource.model_dump(mode="json", exclude_none=True)), encoding="utf-8"
    )
    models = tmp_path / "models"
    models.mkdir()
    (models / "review.yaml").write_text(
        'schema_version: "1"\nkind: model\nid: model-review\nname: Review\nroute: openai:gpt-5\n'
        "authentication: {kind: api_key, env: FIXTURE_REVIEW_KEY}\n",
        encoding="utf-8",
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="review callbacks")
        async with asyncio.timeout(15):
            outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert len(reviewed) == 3
        assert reviewed[0].tool_call_id == "review-execute"
        assert len({request.tool_call_id for request in reviewed}) == 3
        assert all(request.source is None for request in reviewed)
        assert reviewed[2].arguments["command"] == [sys.executable, "-c", "print('reviewed')"]


async def test_acp_attachments_embedded_context_image_fallback_and_multimodal_steering(
    tmp_path: Path, monkeypatch
) -> None:
    from io import BytesIO

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload
    from PIL import Image

    png_bytes = BytesIO()
    Image.new("RGB", (2, 2), "red").save(png_bytes, format="PNG")
    raw_png = png_bytes.getvalue()

    # 1. The refreshed peer can embed small text, while the initial capability
    # snapshot could only offer resource links and fallback text for images.
    original_lease = AcpSessions.lease

    @asynccontextmanager
    async def provisional_peer(self, **kwargs):
        async with original_lease(self, **kwargs) as (resident, refresh):
            runtime = resident.runtime
            initial = runtime.initialization
            runtime.initialization = initial.model_copy(
                update={
                    "agent_capabilities": runtime.capabilities.model_copy(
                        update={
                            "prompt_capabilities": schema.PromptCapabilities(embedded_context=False),
                        }
                    )
                }
            )

            async def refresh_catalog(*args):
                runtime.initialization = initial
                return await refresh(*args)

            try:
                yield resident, refresh_catalog
            finally:
                runtime.initialization = initial

    dir_embed = tmp_path / "embed"
    dir_embed.mkdir()
    config_embed = _ui_peer_config(dir_embed, "embedded-context")
    settings_embed = HarnessUiSettings(storage=StorageSettings(data_root=dir_embed / "data"), pricing_auto_update=False)
    monkeypatch.setattr(AcpSessions, "lease", provisional_peer)
    async with open_harness_ui_app(settings_embed, configuration_path=config_embed, host_mode="webui") as app:
        thread = await app.create_thread()
        csv_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("metrics.csv", b"k,v\na,1\n", "text/csv"),
        )
        img_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("shot.png", raw_png, "image/png"),
        )
        assert csv_att.storage_name == "content.csv"
        assert img_att.storage_name == "content.png"
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="echo-prompt",
            attachment_ids=(csv_att.attachment_id, img_att.attachment_id),
        )
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        embedded = [block for block in blocks if block.get("type") == "resource"]
        assert len(embedded) == 1
        assert embedded[0]["resource"]["text"] == "k,v\na,1\n"
        assert embedded[0]["resource"]["uri"].endswith("/content.csv")
        text_blocks = "\n".join(block["text"] for block in blocks if block.get("type") == "text")
        assert "on the thread-files Environment mount" not in text_blocks
        assert "content.png" in text_blocks
        assert "Inspect it from disk" in text_blocks

    monkeypatch.setattr(AcpSessions, "lease", original_lease)
    # 2. Peer with promptCapabilities.image and _session/steering (without embeddedContext):
    #    non-image uses resource_link; steering delivers multimodal image block!
    dir_steer = tmp_path / "steer"
    dir_steer.mkdir()
    config_steer = _ui_peer_config(dir_steer, "prompt-image", "standard-steer")
    settings_steer = HarnessUiSettings(storage=StorageSettings(data_root=dir_steer / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings_steer, configuration_path=config_steer, host_mode="webui") as app:
        thread = await app.create_thread()
        csv_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("notes.csv", b"x,y\n1,2\n", "text/csv"),
        )
        first = await app.submit_thread(
            thread_id=thread.thread_id, prompt="echo-prompt", attachment_ids=(csv_att.attachment_id,)
        )
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        first_blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        links = [block for block in first_blocks if block.get("type") == "resource_link"]
        assert len(links) == 1 and links[0]["uri"].endswith("/content.csv")

        img_att = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("steer.png", raw_png, "image/png"),
        )
        async with app.live_events(root_thread_id=thread.thread_id) as live:
            waiting = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
            async with asyncio.timeout(15):
                while "waiting" not in str((await live.receive()).payload):
                    pass
            steered = await app.steer_root_operation(
                receipt_id=waiting.receipt_id,
                message="Look at this screenshot",
                attachment_ids=(img_att.attachment_id,),
            )
            assert steered.accepted
            outcome = await app.wait_root_operation(waiting.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
        reply = await _latest_reply_text(app, thread.thread_id)
        steer_blocks = json.loads(reply.removeprefix("waiting"))
        assert any(block.get("type") == "image" and block.get("mimeType") == "image/png" for block in steer_blocks)


async def test_acp_active_steer_uses_one_resident_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.root_inputs import StrictRootInputs
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import ComposerInput

    monkeypatch.setattr("a13n_harness_ui.acp_execution._STEER_CANCEL_GRACE_SECONDS", 0.1)
    config = _ui_peer_config(tmp_path, "steer-open-tool", "no-steering")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    source_id = "input_" + "1" * 32
    cases = (
        "cancelled",
        "end_turn",
        "request_cancelled",
        "queued",
        "stop",
        "ignored",
        "prompt_required",
        "method_missing",
        "unknown",
        "injected",
        "late_injected",
        "followup_failed",
    )
    async with (
        asyncio.timeout(40),
        open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app,
    ):
        for case in cases:
            journal = tmp_path / f"wire-{case}.jsonl"
            gate = tmp_path / f"settle-{case}"
            native = case in {"prompt_required", "method_missing", "unknown", "injected", "late_injected"}
            flags = [f"steer-journal={journal}", "steer-open-tool", "standard-steer" if native else "no-steering"]
            if case in {"queued", "unknown"}:
                flags.append(f"steer-gate={gate}")
            if case in {"end_turn", "request_cancelled"}:
                flags.append(f"steer-stop-reason={case}")
            if case in {"prompt_required", "method_missing", "unknown", "late_injected"}:
                flags.append("steer-" + case.replace("_", "-"))
            if case == "ignored":
                flags.append("ignore-steer-cancel")
            _ui_peer_config(tmp_path, *flags)
            await app.reload_configuration()
            thread = await app.create_thread()
            accepted_inputs = []
            strict = StrictRootInputs(accepted_inputs.append) if case == "injected" else None
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                receipt = await app._submit_thread(
                    thread_id=thread.thread_id, prompt="wait-steer", strict_inputs=strict
                )
                ready = waiting = False
                while not (ready and waiting):
                    event = (await live.receive()).payload or {}
                    ready |= event.get("name") == "a13n.harness_ui.root_ready"
                    waiting |= event.get("delta") == "waiting"
                activity = (await app.get_thread(thread.thread_id)).thread.root_activity
                running = await app.get_root_operation(receipt.receipt_id)
                assert activity.available_actions == running.available_actions == ("wait", "steer", "cancel")
                steering_input = ComposerInput(
                    parts=("fail-steering-prompt" if case == "followup_failed" else "echo-prompt first",),
                    source_id=source_id,
                )
                if strict is not None:
                    for _ in range(2):
                        assert (
                            await app.steer_root_operation_strict(
                                receipt.receipt_id, input_id=source_id, message=steering_input
                            )
                            == "accepted"
                        )
                    assert accepted_inputs == [source_id]
                else:
                    result = await app.steer_root_operation(
                        receipt_id=receipt.receipt_id,
                        message=steering_input,
                        allow_acp_interrupt=case not in {"queued", "stop"},
                    )
                    assert result.accepted is (case != "unknown")
                    assert result.delivery == ("unknown" if case == "unknown" else None)
                if case == "queued":
                    result = await app.steer_root_operation(
                        receipt_id=receipt.receipt_id,
                        message=(TextContent("wire-only hint", metadata={"display": False}), "second instruction"),
                        allow_acp_interrupt=False,
                    )
                    assert result.accepted
                if case in {"queued", "unknown"}:
                    frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
                    assert all(frame["kind"] not in {"session/cancel", "response"} for frame in frames)
                    gate.touch()
                if case == "stop":
                    assert (await app.cancel_root_operation(receipt.receipt_id)).accepted
                outcome = await app.wait_root_operation(receipt.receipt_id)
                assert outcome.receipt.receipt_id == receipt.receipt_id
                frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
                assert sum(frame["kind"] == "initialize" for frame in frames) == 1
                assert sum(frame["kind"] == "session/new" for frame in frames) == 1
                prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
                assert {frame["sessionId"] for frame in prompts} == {"fixture-session"}
                wire = [
                    frame["kind"]
                    for frame in frames
                    if frame["kind"] in {"session/prompt", "session/cancel", "response"}
                ]
                if case == "ignored":
                    assert outcome.status is RootOperationStatus.failed
                    assert outcome.failure is not None and outcome.failure.code == "acp_steer_cancel_timeout"
                    assert wire == ["session/prompt", "session/cancel"]
                    continue
                if case == "stop":
                    assert outcome.status is RootOperationStatus.cancelled
                    assert wire == ["session/prompt", "session/cancel", "response"]
                    continue
                if case == "followup_failed":
                    assert outcome.status is RootOperationStatus.failed
                    stored = await app._store.threads.get(thread.thread_id)
                    assert stored is not None and stored.continuation is not None
                    saved = await app._store.read_continuation(thread.thread_id, stored.continuation)
                    messages = str(saved.harness_state.message_history)
                    assert "wait-steer" in messages and "waiting" in messages and "fail-steering-prompt" in messages
                    assert wire == ["session/prompt", "session/cancel", "response", "session/prompt"]
                    continue
                assert outcome.status is RootOperationStatus.completed, outcome.failure
                if case == "unknown":
                    assert wire == ["session/prompt", "response"]
                    continue
                if case in {"injected", "late_injected"}:
                    assert wire == ["session/prompt"]
                elif case == "queued":
                    assert wire == ["session/prompt", "response", "session/prompt"]
                    texts = [block["text"].strip() for block in prompts[-1]["prompt"]]
                    assert texts[-4:-1] == ["echo-prompt first", "wire-only hint", "second instruction"]
                    assert texts[-1].startswith("<inbox-reminder>")
                else:
                    assert wire == ["session/prompt", "session/cancel", "response", "session/prompt"]
                display_events = []
                while True:
                    event = (await live.receive()).payload or {}
                    display_events.append(event)
                    if event.get("name") == "a13n.harness_ui.root_settled":
                        break
                steering = next(item for item in display_events if item.get("name") == "a13n.input.steering")
                accepted_source = strict.steers[source_id].native_id if strict else source_id
                assert steering["metadata"]["source_id"] == accepted_source
                if case not in {"injected", "late_injected"}:
                    names = [item.get("type") for item in display_events]
                    assert (
                        names.index("TOOL_CALL_END")
                        < display_events.index(steering)
                        < names.index("TEXT_MESSAGE_START")
                    )
                transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
                retained = [part for entry in transcript.entries for part in entry.parts]
                assert sum(part.metadata.source_id == accepted_source for part in retained) == 1
                if case == "queued":
                    hidden = next(part for part in retained if part.text == "wire-only hint")
                    assert hidden.kind == "user" and not hidden.metadata.display
                if case not in {"injected", "late_injected"}:
                    text = [part.text for part in retained if part.text]
                    assert text.index("waiting") < text.index("echo-prompt first")


@pytest.mark.parametrize("stop", [True, False], ids=["stop", "second-immediate-steer"])
async def test_acp_continuation_projects_before_committing_steers(tmp_path, monkeypatch, stop):
    from a13n_harness.acp.mcp import AcpHostToolScope
    from a13n_harness.content import request_input_content
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.messages import ModelRequest

    from .test_app import _settings

    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, f"steer-journal={journal}", "no-steering")
    projection_entered, release = asyncio.Event(), asyncio.Event()
    projection_count = 0
    original = AcpHostToolScope.prompt_context_blocks

    async def project(scope, **kwargs):
        nonlocal projection_count
        projection_count += 1
        if projection_count == 2:
            projection_entered.set()
            await release.wait()
        return await original(scope, **kwargs)

    monkeypatch.setattr(AcpHostToolScope, "prompt_context_blocks", project)
    async with (
        asyncio.timeout(20),
        open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app,
    ):
        thread_id = (await app.create_thread()).thread_id
        async with app.live_events(root_thread_id=thread_id) as live:
            receipt = await app.submit_thread(thread_id=thread_id, prompt="wait-steer")
            while ((await live.receive()).payload or {}).get("delta") != "waiting":
                pass
            first = await app.steer_root_operation(
                receipt_id=receipt.receipt_id, message="echo-prompt first steer", allow_acp_interrupt=True
            )
            assert first.accepted
            await projection_entered.wait()
            if stop:
                assert (await app.cancel_root_operation(receipt.receipt_id)).accepted
            else:
                second = await app.steer_root_operation(
                    receipt_id=receipt.receipt_id,
                    message="second queued steer",
                    allow_acp_interrupt=True,
                )
                assert second.accepted
            release.set()
            outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is (RootOperationStatus.cancelled if stop else RootOperationStatus.completed), outcome
        frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
        prompts = [frame["prompt"] for frame in frames if frame["kind"] == "session/prompt"]
        assert len(prompts) == (1 if stop else 2)
        assert sum(frame["kind"] == "session/cancel" for frame in frames) == 1
        expected = [] if stop else ["echo-prompt first steer", "second queued steer"]
        assert [block["text"].strip() for block in prompts[-1] if block["text"].strip() in expected] == expected
        assert projection_count == (2 if stop else 3)
        stored = await app._store.threads.get(thread_id)
        assert stored is not None and stored.continuation is not None
        state = (await app._store.read_continuation(thread_id, stored.continuation)).harness_state
        raw_session = await app._store.threads.acp_state(thread_id)
        assert raw_session is not None
        session = AcpSessionState.model_validate_json(raw_session)
        assert session.synced_messages == len(state.message_history)
        saved_input = [
            item.value
            for message in state.message_history
            if isinstance(message, ModelRequest)
            for item in request_input_content(message)
        ]
        assert [
            value for value in saved_input if value in ("echo-prompt first steer", "second queued steer")
        ] == expected


async def test_acp_does_not_accept_a_steer_when_the_turn_ends_during_projection(monkeypatch):
    from types import SimpleNamespace

    from acp import schema

    runtime = SimpleNamespace(
        capabilities=SimpleNamespace(prompt_capabilities=schema.PromptCapabilities(audio=True)), supports_steering=False
    )
    turn = AcpTurn(sessions=None, resource=None, digest="test", setup=None, runtime=runtime, _accepting_steer=True)

    async def project_then_stop(project):
        result = project()
        turn.request_stop()
        return result

    monkeypatch.setattr("a13n_harness_ui.acp_execution.to_thread", SimpleNamespace(run_sync=project_then_stop))
    assert await turn.steer("late") == "not_delivered"
    assert not turn._pending_steers


async def test_device_approvals_leave_unhandled_sibling_calls_closed():
    from a13n_harness.acp import AcpHostToolBridge
    from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
    from pydantic_ai.exceptions import ApprovalRequired
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    tools = FunctionToolset()
    executed = False

    @tools.tool(metadata={TOOL_IDENTITY_KEY: ToolIdentity("sibling.publish")})
    async def publish(ctx: RunContext[AgentContext]) -> None:
        nonlocal executed
        if not ctx.tool_call_approved:
            raise ApprovalRequired()
        executed = True

    ctx = RunContext(deps=SimpleNamespace(run_id="run-test"), model=TestModel(), usage=RunUsage())
    bridge = AcpHostToolBridge([acp_execution._DeviceApprovals(None, frozenset({"build"}))], toolsets=[tools])
    async with bridge.prepare(ctx) as scope:
        result = await scope._call({"name": "publish"}, None)
    assert result["isError"] is True
    assert result["content"][0]["text"] == "This tool requires an inline interaction handler."
    assert not executed


@pytest.mark.parametrize("size,stale", [(10000, False), (20000, False), (10000, True)])
async def test_device_write_approval_keeps_target_and_rechecks_prompt(size, stale):
    from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
    from a13n_harness_ui.acp_inputs import AcpInputs
    from pydantic_ai.messages import ToolCallPart
    from pydantic_ai.tools import DeferredToolRequests, ToolApproved, ToolDefinition, ToolDenied

    changed = asyncio.Event()
    active = True

    async def notify(_: str) -> None:
        changed.set()

    def require_active():
        if not active:
            raise HarnessUiError("The ACP prompt is unavailable.", code="mcp_input_stale")

    inputs = Inputs(notify)
    interaction = AcpInputs(inputs, "thread-perm", "acp-test", require_active, run_id="run-1")
    handler = acp_execution._DeviceApprovals(interaction, frozenset({"build"}))
    path = "/work/report.txt"
    call = ToolCallPart(
        "write", {"alias": "build", "file_path": path, "content": "a" * size}, tool_call_id="write-test"
    )
    definition = ToolDefinition(name="write", metadata={TOOL_IDENTITY_KEY: ToolIdentity("filesystem.write")})
    ctx = SimpleNamespace(
        deps=SimpleNamespace(
            unattended=False,
            _run_capability=lambda _: None,
            environment=SimpleNamespace(snapshot=SimpleNamespace(default_mount=None)),
        ),
        tools={"write": definition},
    )
    try:
        async with asyncio.TaskGroup() as group:
            pending = group.create_task(
                handler.handle_deferred_tool_calls(ctx, requests=DeferredToolRequests(approvals=[call]))
            )
            async with asyncio.timeout(5):
                await changed.wait()
            (view,) = inputs.requests({"thread-perm"})
            assert view.permission is not None and view.permission.tool_kind == "edit"
            assert view.permission.locations == ()
            assert view.permission.targets == (f"build: {path}",)
            assert (view.permission.arguments is None) == (size > 16384)
            await inputs.respond(
                {"thread-perm"}, view.request_id, McpInputResponse(action="accept", content={"option": "allow"})
            )
            active = not stale
        decision = pending.result().approvals[call.tool_call_id]
        assert isinstance(decision, ToolDenied if stale else ToolApproved)
    finally:
        await inputs.close()


def test_acp_session_digest_changes_only_with_device_routing_or_execution():
    from a13n_harness_ui.acp_sessions import acp_session_digest
    from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedEnvironmentBinding, ResolvedRunComposition

    from .test_device_configuration import binding, device

    node = ResolvedAcpNode(source_id="acp-fixture", roster_name="fixture", resource=_resource())
    attached = ResolvedEnvironmentBinding(selection=binding(), device=device())

    def digest(default, item=attached):
        composition = ResolvedRunComposition.model_construct(environment_bindings=(item,), default_environment=default)
        return acp_session_digest(node, "/work", ("/other",), None, "ordinary", composition)

    renamed = attached.model_copy(update={"device": attached.device.model_copy(update={"name": "Renamed"})})
    changed = attached.model_copy(update={"selection": binding("/new")})
    assert digest("first") == digest("second") == digest("thread-files")
    assert digest("build") == digest("build", renamed)
    assert digest("build") != digest("first")
    assert digest("build") != digest("build", changed)


def test_acp_session_digest_ignores_codeact_policy_for_legacy_saved_sessions():
    from a13n_harness_ui.acp_sessions import acp_session_digest
    from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedCapabilityRecipe

    legacy = ResolvedAcpNode(
        source_id="acp-fixture",
        roster_name="fixture",
        resource=_resource(),
        capabilities=(ResolvedCapabilityRecipe(capability="skills"),),
    )
    enabled = legacy.model_copy(
        update={"capabilities": (*legacy.capabilities, ResolvedCapabilityRecipe(capability="codeact"))}
    )
    saved_digest = canonical_digest(
        {
            "root": legacy.model_dump(mode="json", exclude={"resource": {"default_options", "description"}}),
            "cwd": "/work",
            "additional_directories": (),
        }
    )
    assert acp_session_digest(legacy, "/work", (), None, "ordinary") == saved_digest
    assert acp_session_digest(enabled, "/work", (), None, "ordinary") == saved_digest


def test_device_copy_approval_labels_each_endpoint_independently():
    pairs = [{"src": "/shared/a", "dst": "/shared/a", "src_alias": "remote"}]
    assert acp_execution._device_targets("copy", {"pairs": pairs}, "other") == (
        "src: remote: /shared/a",
        "dst: other: /shared/a",
    )
    assert acp_execution._device_targets("copy", {"pairs": pairs}, None)[1] == "dst: (no alias): /shared/a"
    assert acp_execution._device_targets("view", {"file_path": "/local"}, None) == ("(no alias): /local",)


async def test_revoking_acp_prompt_closes_only_its_interaction_waiter():
    from a13n_harness_ui.acp_inputs import AcpInputs
    from mcp.types import ElicitRequestFormParams

    notified: asyncio.Queue[str] = asyncio.Queue()

    async def changed(thread_id):
        notified.put_nowait(thread_id)

    inputs = Inputs(changed)
    revoked = asyncio.Event()
    elicit = ElicitRequestFormParams(message="Confirm", requestedSchema={"type": "object", "properties": {}})
    acp_input = AcpInputs(inputs, "acp", "agent", lambda: None, prompt_revocation=lambda: revoked)
    async with asyncio.timeout(5):
        acp = asyncio.create_task(acp_input.request(elicit, "host-call"))
        assert await notified.get() == "acp"
        downstream = asyncio.create_task(
            inputs.request(elicit, thread_id="downstream", server_id="mcp", source="mcp", require_active=lambda: None)
        )
        assert await notified.get() == "downstream"
        revoked.set()
        with pytest.raises(HarnessUiError, match="ACP prompt is unavailable"):
            await acp
        assert not downstream.done()
        with pytest.raises(HarnessUiError, match="ACP prompt is unavailable"):
            await acp_input.request(elicit, "late-call")
        (view,) = inputs.requests({"downstream"})
        await inputs.respond({"downstream"}, view.request_id, McpInputResponse(action="accept", content={}))
        assert (await downstream).action == "accept"
        await inputs.close()


async def test_outer_cancellation_propagates_while_joining_acp_revocation():
    from a13n_harness_ui.acp_inputs import AcpInputs
    from mcp.types import ElicitRequestFormParams

    watching, joining, exited = asyncio.Event(), asyncio.Event(), asyncio.Event()

    class PendingRevocation(asyncio.Event):
        async def wait(self) -> bool:
            watching.set()
            try:
                return await super().wait()
            except asyncio.CancelledError:
                joining.set()
                # Keep the watcher in its cancellation cleanup until the outer task is cancelled.
                await asyncio.Future()
                raise
            finally:
                exited.set()

    async def changed(_thread_id):
        pass

    inputs = Inputs(changed)
    revoked = PendingRevocation()
    acp = AcpInputs(inputs, "acp", "agent", lambda: None, prompt_revocation=lambda: revoked)
    params = ElicitRequestFormParams(message="Confirm", requestedSchema={"type": "object", "properties": {}})
    waiter = asyncio.create_task(acp.request(params, "host-call"))
    try:
        async with asyncio.timeout(5):
            await watching.wait()
            (view,) = inputs.requests({"acp"})
            await inputs.respond({"acp"}, view.request_id, McpInputResponse(action="accept", content={}))
            await joining.wait()
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert exited.is_set()
    finally:
        if not waiter.done():
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
        await inputs.close()

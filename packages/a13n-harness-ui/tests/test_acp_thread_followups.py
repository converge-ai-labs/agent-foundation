"""Exercise cross-Thread delivery across ACP prompt and Run boundaries."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from a13n_harness.acp import AcpSessionRuntime
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.live import HarnessUiSummaryHub, RootOperationNotice
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.storage.contracts import ThreadReadReceipt
from a13n_harness_ui.surfaces import (
    NewThreadDefaults,
    RootControlResult,
    RootOperationStatus,
    RootOperationView,
    RootRunReceipt,
    ThreadReadAcknowledgement,
)
from a13n_harness_ui.thread_capability import ThreadToolController
from a13n_harness_ui.web_push import WebPush
from anyio import Event, create_task_group, fail_after
from pydantic_ai.models.function import FunctionModel

from .acp_test_support import FramePeer, script_local_peer
from .fixtures.acp_model_script import model_peer
from .test_acp_execution import _PEER, _ui_peer_config
from .test_app import _settings
from .test_coordinators import coordinator_configuration
from .test_thread_collaboration import controller

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def _wait_for_prompt(live) -> None:
    while ((await live.receive()).payload or {}).get("delta") != "waiting":
        pass


def _wire_frames(journal: Path):
    return [json.loads(line) for line in journal.read_text().splitlines()]


async def _queued(tools: ThreadToolController, target, message: str, receipt, *, source=None) -> None:
    assert await tools.send_thread_message(
        source_thread_id=source.thread_id if source else None,
        thread_id=target.thread_id,
        message=message,
        retain_run=True,
    ) == {
        "ok": True,
        "mode": "queued",
        "receipt_id": receipt.receipt_id,
        "accepted": True,
        "enqueue_id": None,
    }


@pytest.mark.parametrize("recovery", ["session/resume", "session/load"])
async def test_worker_messages_wait_for_coordinator_model_on_recovery(tmp_path, monkeypatch, recovery):
    from a13n_harness_ui import acp_sessions

    _ui_peer_config(tmp_path)
    monkeypatch.setattr(acp_sessions, "PROMPT_MODEL_OPTION_GRACE_SECONDS", 3)
    calls = []
    recovering = Event()

    def open_peer():
        handler, ready = model_peer("standard")
        empty, _ = model_peer("empty-model")

        def record(frame):
            method = frame["method"]
            calls.append(method)
            if method == recovery:
                recovering.set()
                asyncio.get_running_loop().call_later(0.6, peer.incoming.put_nowait, ready)
                return empty({**frame, "method": "session/resume"})
            replies = handler(frame)
            if method == "initialize" and recovery == "session/load":
                replies[0]["result"]["agentCapabilities"] = {"loadSession": True}
            return replies

        peer = FramePeer(record)
        return peer

    script_local_peer(monkeypatch, (str(_PEER), "ui", "use-http"), open_peer)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    with fail_after(20):
        async with open_harness_ui_app(
            settings, configuration_path=coordinator_configuration(tmp_path), host_mode="webui"
        ) as app:
            lead = await app.create_thread(
                coordinator=True, defaults=NewThreadDefaults(project_id="project-main", agent_id="acp-fixture")
            )
            worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
            initial = await app.submit_thread(thread_id=lead.thread_id, prompt="Start")
            assert (await app.wait_root_operation(initial.receipt_id)).status == RootOperationStatus.completed
            await app._acp_sessions.retire(lead.thread_id)
            settled = app._root_runs._on_settled
            done = Event()
            results = []

            async def observe(project_id, operation):
                if operation.receipt == initial:
                    await settled(project_id, operation)
                    return
                results.append(operation)
                # Force cold recovery for the buffered successor as well as the direct admission.
                await app._acp_sessions.retire(lead.thread_id)
                await settled(project_id, operation)
                if len(results) == 2:
                    done.set()

            app._root_runs._on_settled = observe
            tools = app._thread_tools
            report = await tools.send_thread_message(
                source_thread_id=worker.thread_id, thread_id=lead.thread_id, message="Direct report"
            )
            assert report["mode"] == "run"
            await recovering.wait()
            receipt = (await app.get_root_operation(report["receipt"]["receipt_id"])).receipt
            await _queued(tools, lead, "Buffered report", receipt, source=worker)
            await done.wait()
            assert [result.status for result in results] == [RootOperationStatus.completed] * 2
            assert calls.count(recovery) == 2 and calls.count("session/prompt") == 3


@pytest.mark.parametrize(
    "flags, visible",
    [
        ((), None),
        (("quiet-boilerplate",), None),
        (
            ("quiet-boilerplate", "quiet-visible"),
            "Worker results are ready for review.",
        ),
    ],
)
async def test_acp_coordinator_reconciles_worker_settlement_quietly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flags: tuple[str, ...], visible: str | None
) -> None:
    _ui_peer_config(tmp_path, "quiet-lifecycle", *flags)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    notices: list[RootOperationNotice] = []
    pushed: list[RootOperationNotice] = []
    publish = HarnessUiSummaryHub.publish
    enqueue = WebPush.enqueue

    async def resolve(*args):
        async def worker_reply(messages, info):
            yield "Worker verified the fix."

        return FunctionModel(stream_function=worker_reply)

    async def observe_publish(self, **kwargs):
        if isinstance(notice := kwargs.get("notice"), RootOperationNotice):
            notices.append(notice)
        return await publish(self, **kwargs)

    def observe_enqueue(self, thread_id, notice):
        if isinstance(notice, RootOperationNotice):
            pushed.append(notice)
        enqueue(self, thread_id, notice)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    monkeypatch.setattr(HarnessUiSummaryHub, "publish", observe_publish)
    monkeypatch.setattr(WebPush, "enqueue", observe_enqueue)
    with fail_after(20):
        async with open_harness_ui_app(
            settings, configuration_path=coordinator_configuration(tmp_path), host_mode="webui"
        ) as app:
            lead = await app.create_thread(
                coordinator=True, defaults=NewThreadDefaults(project_id="project-main", agent_id="acp-fixture")
            )
            worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
            report = await controller(app).send_thread_message(
                source_thread_id=worker.thread_id, thread_id=lead.thread_id, message="The fix is verified."
            )
            initial = await app.wait_root_operation(report["receipt"]["receipt_id"])
            assert initial.status is RootOperationStatus.completed and initial.outcome is not None
            prior_reply = initial.outcome.execution.output
            assert isinstance(prior_reply, str) and "The fix is verified." in prior_reply
            before = (await app.get_thread(lead.thread_id)).thread
            assert before.unread and before.completion is not None
            await app.acknowledge_threads_read(
                ThreadReadAcknowledgement(
                    threads=(
                        ThreadReadReceipt(
                            thread_id=lead.thread_id,
                            completion_version=before.completion.version,
                            read_state_version=before.read_state_version,
                        ),
                    )
                )
            )
            followed_up = Event()
            followups: list[RootOperationView] = []
            on_settled = app._root_runs._on_settled
            assert on_settled is not None

            async def capture_after_notice(project_id, operation):
                await on_settled(project_id, operation)
                if operation.receipt.thread_id == lead.thread_id and operation.receipt != initial.receipt:
                    followups.append(operation)
                    followed_up.set()

            app._root_runs._on_settled = capture_after_notice
            async with app.live_events(root_thread_id=lead.thread_id) as live:
                receipt = await app._root_runs.submit_prompt(thread_id=worker.thread_id, prompt="Finish work")
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                events = []
                while True:
                    event = await live.receive()
                    if event.run_id == initial.run_id:
                        continue
                    events.append(event)
                    if event.event_type in {"RUN_FINISHED", "RUN_ERROR"}:
                        break
                await followed_up.wait()
            (settled,) = followups
            assert settled.status is RootOperationStatus.completed, settled.failure
            assert settled.outcome is not None and settled.outcome.execution.output is None
            assert [e.payload.get("delta") for e in events if e.event_type == "TEXT_MESSAGE_CONTENT" and e.payload] == (
                [visible] if visible else []
            )
            assert any(
                e.event_type == "TOOL_CALL_START" and e.payload and e.payload.get("toolCallName") == "finish_silently"
                for e in events
            )
            after = (await app.get_thread(lead.thread_id)).thread
            assert after.unread is bool(visible) and after.completion is not None
            assert after.completion.version == before.completion.version + int(bool(visible))
            terminal_notices = [notice for notice in notices if notice.receipt_id == settled.receipt.receipt_id]
            assert terminal_notices == [notice for notice in pushed if notice.receipt_id == settled.receipt.receipt_id]
            assert [notice.brief for notice in terminal_notices] == ([visible] if visible else [])
            history = await app.get_thread_transcript(thread_id=lead.thread_id)
            parts = [part for entry in history.entries for part in entry.parts]
            assert [part.text for part in parts if part.kind == "assistant"] == [prior_reply] + (
                [visible] if visible else []
            )
            quiet_parts = [part for part in parts if part.tool_name == "finish_silently"]
            assert [part.kind for part in quiet_parts] == ["tool_call", "tool_result"]
            assert all(part.metadata.model_dump()["acp"]["hostTool"] for part in quiet_parts)


@pytest.mark.parametrize(("auto_followup", "unowned_report"), [(True, False), (False, False), (True, True)])
async def test_nonsteering_coordinator_collects_messages_and_worker_lifecycle_in_one_next_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, auto_followup: bool, unowned_report: bool
) -> None:
    journal, gate = tmp_path / "wire.jsonl", tmp_path / "release-peer"
    acp_config = _ui_peer_config(tmp_path, "no-steering", f"steer-journal={journal}", f"steer-gate={gate}")
    config = coordinator_configuration(acp_config.parent)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    opening, release_session = Event(), Event()
    open_session = AcpSessionRuntime.open_session

    async def gated_open(runtime, *args, **kwargs):
        opening.set()
        await release_session.wait()
        return await open_session(runtime, *args, **kwargs)

    async def resolve(*args):
        return FunctionModel(stream_function=worker_reply)

    async def worker_reply(messages, info):
        yield "Worker completed."

    monkeypatch.setattr(AcpSessionRuntime, "open_session", gated_open)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            lead = await app.create_thread(
                coordinator=True, defaults=NewThreadDefaults(project_id="project-main", agent_id="acp-fixture")
            )
            first, second = [
                await app.create_thread(coordinator_thread_id=lead.thread_id, title=title)
                for title in ("First worker", "Second worker")
            ]
            reporter = await app.create_thread() if unowned_report else first
            preparing, release_execution = Event(), Event()
            execute = app._root_runs._executor.execute

            async def gated_execute(admission, **callbacks):
                if admission.thread.thread_id == lead.thread_id:
                    preparing.set()
                    await release_execution.wait()
                return await execute(admission, **callbacks)

            monkeypatch.setattr(app._root_runs._executor, "execute", gated_execute)
            settled = app._root_runs._on_settled
            assert settled is not None
            worker_hooks = {first.thread_id: Event(), second.thread_id: Event()}
            followup_done = Event()
            followups = []

            async def observe(project_id, operation):
                await settled(project_id, operation)
                thread_id = operation.receipt.thread_id
                if thread_id in worker_hooks:
                    worker_hooks[thread_id].set()
                elif thread_id == lead.thread_id and operation.receipt != initial:
                    followups.append(operation)
                    followup_done.set()

            app._root_runs._on_settled = observe
            tools = app._thread_tools
            followup_waiting, release_followup = Event(), Event()
            submit_prompt = app._root_runs.submit_prompt

            async def gate_followup(**kwargs):
                if kwargs["thread_id"] == lead.thread_id and kwargs.get("on_admitted") is not None:
                    followup_waiting.set()
                    await release_followup.wait()
                return await submit_prompt(**kwargs)

            if not auto_followup:
                monkeypatch.setattr(app._root_runs, "submit_prompt", gate_followup)
            async with app.live_events(root_thread_id=lead.thread_id) as live:
                initial = await app.submit_thread(thread_id=lead.thread_id, prompt="wait-steer")
                await preparing.wait()
                assert (await app.get_root_operation(initial.receipt_id)).status is RootOperationStatus.preparing
                await _queued(tools, lead, "Report one", initial, source=reporter)
                release_execution.set()
                await opening.wait()
                # Lifecycle events also queue while the peer has not opened its session.
                for worker in (first, second):
                    receipt = await app._root_runs.submit_prompt(thread_id=worker.thread_id, prompt="Do work")
                    await worker_hooks[worker.thread_id].wait()
                    assert (await app.get_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                release_session.set()
                await _wait_for_prompt(live)
                # A non-steering peer with an active wire prompt uses the same buffer.
                await _queued(tools, lead, "Report two", initial, source=second)
                gate.touch()
                if not auto_followup:
                    await followup_waiting.wait()
                    await app.set_auto_followup(lead.thread_id, False)
                    release_followup.set()
                await followup_done.wait()

            first_run = await app.get_root_operation(initial.receipt_id)
            assert first_run.status is RootOperationStatus.completed
            assert len(followups) == 1
            assert followups[0].status is RootOperationStatus.completed, followups[0].failure
            assert followups[0].run_id != first_run.run_id
            assert lead.thread_id not in tools._pending_followups
            settled_lead = await app._store.threads.get(lead.thread_id)
            assert settled_lead is not None and settled_lead.continuation is not None
            saved = await app._store.read_continuation(lead.thread_id, settled_lead.continuation)
            assert saved.interactive_schedules is not unowned_report
            frames = _wire_frames(journal)
            assert sum(frame["kind"] == "initialize" for frame in frames) == 1
            assert sum(frame["kind"] == "session/new" for frame in frames) == 1
            assert not any(frame["kind"] == "session/cancel" for frame in frames)
            prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
            assert len(prompts) == 2
            assert prompts[0]["sessionId"] == prompts[1]["sessionId"]
            *blocks, reminder = [block["text"].strip() for block in prompts[-1]["prompt"]]
            assert reminder.startswith("<inbox-reminder>")
            expected = [
                f"Message from Thread {reporter.thread_id}:",
                "Report one",
                f"Message from Thread {second.thread_id}:",
                "Report two",
            ]
            assert blocks[-5:-1] == expected if auto_followup else blocks[-4:] == expected
            if auto_followup:
                assert "Multiple managed worker operations updated" in blocks[-1]
                assert second.thread_id in blocks[-1]
                assert "call finish_silently" in blocks[-1]
            else:
                assert not any("Host notification:" in block for block in blocks)
            transcript = await app.get_thread_transcript(thread_id=lead.thread_id)
            parts = [part for entry in transcript.entries for part in entry.parts if part.kind == "user"]
            assert [part.text for part in parts if part.metadata.display] == ["wait-steer", "Report one", "Report two"]
            for part, worker in zip(
                [part for part in parts if part.text in expected[1::2]], (reporter, second), strict=True
            ):
                assert part.metadata.model_dump()["harness_ui"]["thread_message"] == {
                    "source_thread_id": worker.thread_id,
                    "source_thread_title": worker.title,
                }
            notices = [part for part in parts if part.metadata.source_id == "a13n-harness-ui.thread-lifecycle"]
            assert len(notices) == int(auto_followup)
            assert all(not part.metadata.display for part in notices)


@pytest.mark.parametrize(
    "flags, expected_mode, expected_delivery",
    [
        ((), "steer", None),
        (("steer-prompt-required",), "queued", None),
        (("steer-method-missing",), "queued", None),
        (("steer-unknown",), "steer", "unknown"),
    ],
)
async def test_cross_thread_native_acp_steering_distinguishes_wire_outcomes(
    tmp_path: Path, flags: tuple[str, ...], expected_mode: str, expected_delivery: str | None
) -> None:
    journal, gate = tmp_path / "wire.jsonl", tmp_path / "release-peer"
    config = _ui_peer_config(tmp_path, "standard-steer", f"steer-journal={journal}", f"steer-gate={gate}", *flags)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            thread = await app.create_thread()
            tools = app._thread_tools
            settled = app._root_runs._on_settled
            assert settled is not None
            initial_done = Event()

            async def observe(project_id, operation):
                await settled(project_id, operation)
                if operation.receipt == initial:
                    initial_done.set()

            app._root_runs._on_settled = observe
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                initial = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
                await _wait_for_prompt(live)
                result = await tools.send_thread_message(
                    source_thread_id=None, thread_id=thread.thread_id, message="Cross-Thread input", retain_run=True
                )
                assert result["mode"] == expected_mode
                assert result.get("delivery") == expected_delivery
                assert result["ok"] is result["accepted"] is (expected_delivery != "unknown")
                assert result["receipt_id"] == initial.receipt_id
                gate.touch()
                await initial_done.wait()

            assert thread.thread_id not in tools._pending_followups
            latest = (await app._root_runs.active(thread.thread_id)) or (await app._root_runs.latest(thread.thread_id))
            assert latest is not None
            assert (await app.wait_root_operation(latest.receipt.receipt_id)).status is RootOperationStatus.completed
            assert (latest.receipt != initial) is (expected_mode == "queued")
            frames = _wire_frames(journal)
            assert not any(frame["kind"] == "session/cancel" for frame in frames)
            prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
            assert len(prompts) == (2 if expected_mode == "queued" else 1)
            if expected_mode == "queued":
                content, reminder = prompts[-1]["prompt"][-2:]
                assert content["text"].strip() == "Cross-Thread input"
                assert reminder["text"].startswith("<inbox-reminder>")


@pytest.mark.parametrize("successor_settles_first", [False, True])
async def test_flush_preserves_fifo_and_cap_when_admission_races_a_successor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, successor_settles_first: bool
) -> None:
    journal, gate = tmp_path / "wire.jsonl", tmp_path / "release-peer"
    config = _ui_peer_config(tmp_path, "no-steering", f"steer-journal={journal}", f"steer-gate={gate}")
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    monkeypatch.setattr("a13n_harness_ui.thread_capability._MAX_PENDING_FOLLOWUP_MESSAGES", 2)
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            thread = await app.create_thread()
            tools = app._thread_tools
            original = app._root_runs._on_settled
            assert original is not None
            allow_flush, before_flush, initial_hook_done, successor_hook_done = Event(), Event(), Event(), Event()
            before_admit, allow_admit = Event(), Event()
            original_submit = app._root_runs.submit_prompt

            async def delay_admission(**kwargs):
                if kwargs["prompt"][-1].content == "First message":
                    before_admit.set()
                    await allow_admit.wait()
                return await original_submit(**kwargs)

            if not successor_settles_first:
                monkeypatch.setattr(app._root_runs, "submit_prompt", delay_admission)

            async def delay_flush(project_id, operation):
                if operation.receipt == first:
                    gate.unlink()
                    before_flush.set()
                    await allow_flush.wait()
                    await original(project_id, operation)
                    initial_hook_done.set()
                else:
                    await original(project_id, operation)
                    if operation.receipt == second:
                        successor_hook_done.set()

            app._root_runs._on_settled = delay_flush
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                first = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
                await _wait_for_prompt(live)
                await _queued(tools, thread, "First message", first)
                gate.touch()
                await before_flush.wait()
                if not successor_settles_first:
                    allow_flush.set()
                    await before_admit.wait()
                second = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
                await _wait_for_prompt(live)
                await _queued(tools, thread, "Second message", second)
                with pytest.raises(ThreadError) as error:
                    await tools.send_thread_message(
                        source_thread_id=None, thread_id=thread.thread_id, message="Overflow"
                    )
                assert error.value.code == "thread_followup_buffer_full"
                if successor_settles_first:
                    gate.touch()
                    await successor_hook_done.wait()
                    allow_flush.set()
                    await initial_hook_done.wait()
                else:
                    allow_admit.set()
                    await initial_hook_done.wait()
                    assert list(tools._pending_followups[thread.thread_id].buffers) == [second.receipt_id]
                    gate.touch()
                    await successor_hook_done.wait()

            latest = await app._root_runs.active(thread.thread_id) or await app._root_runs.latest(thread.thread_id)
            assert latest is not None and latest.receipt not in (first, second)
            assert (await app.wait_root_operation(latest.receipt.receipt_id)).status is RootOperationStatus.completed
            frames = _wire_frames(journal)
            prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
            assert len(prompts) == 3
            *messages, reminder = [block["text"].strip() for block in prompts[-1]["prompt"]]
            assert messages[-2:] == ["First message", "Second message"]
            assert reminder.startswith("<inbox-reminder>")


@pytest.mark.parametrize("stop", [False, True])
async def test_cross_thread_buffer_discards_unsuccessful_settlement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: bool
) -> None:
    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, "no-steering", f"steer-journal={journal}")
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    opening, release_session = Event(), Event()
    open_session = AcpSessionRuntime.open_session

    async def gated_open(runtime, *args, **kwargs):
        opening.set()
        await release_session.wait()
        return await open_session(runtime, *args, **kwargs)

    monkeypatch.setattr(AcpSessionRuntime, "open_session", gated_open)
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            thread = await app.create_thread()
            tools = app._thread_tools
            original = app._root_runs._on_settled
            assert original is not None
            flush_done = Event()

            async def observe(project_id, operation):
                await original(project_id, operation)
                flush_done.set()

            app._root_runs._on_settled = observe
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="fail-after-progress")
            await opening.wait()
            await _queued(tools, thread, "Discard this", receipt)
            if stop:
                # Stop has latched intent but has not dispatched cancellation yet.
                stop_started, finish_stop = Event(), Event()
                restart = app._root_runs._restart
                assert restart is not None
                invalidate = type(restart).invalidate

                async def pause_invalidation(self, thread_id, *, suppress=False):
                    if suppress:
                        stop_started.set()
                        await finish_stop.wait()
                    await invalidate(self, thread_id, suppress=suppress)

                monkeypatch.setattr(type(restart), "invalidate", pause_invalidation)
                async with create_task_group() as tasks:
                    tasks.start_soon(app.cancel_root_operation, receipt.receipt_id)
                    await stop_started.wait()
                    rejected = await tools.send_thread_message(
                        source_thread_id=None, thread_id=thread.thread_id, message="Too late"
                    )
                    assert rejected == {
                        "ok": False,
                        "mode": "steer",
                        "receipt_id": receipt.receipt_id,
                        "accepted": False,
                        "enqueue_id": None,
                    }
                    finish_stop.set()
            else:
                release_session.set()
            await flush_done.wait()
            operation = await app.get_root_operation(receipt.receipt_id)
            assert operation.status is (RootOperationStatus.cancelled if stop else RootOperationStatus.failed)
            assert thread.thread_id not in tools._pending_followups
            assert await app._root_runs.active(thread.thread_id) is None


async def test_cross_thread_steering_retries_once_when_target_completed_during_offer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _ui_peer_config(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            thread = await app.create_thread()
            gated, release = Event(), Event()
            open_session = AcpSessionRuntime.open_session

            async def gated_open(runtime, *args, **kwargs):
                gated.set()
                await release.wait()
                return await open_session(runtime, *args, **kwargs)

            monkeypatch.setattr(AcpSessionRuntime, "open_session", gated_open)
            first = await app.submit_thread(thread_id=thread.thread_id, prompt="First turn")
            await gated.wait()

            async def late_rejection(*, receipt_id, message, allow_acp_queue, worker_settlement_id):
                assert receipt_id == first.receipt_id and allow_acp_queue is False
                assert message == "Retry on the boundary" and worker_settlement_id is None
                release.set()
                assert (await app.wait_root_operation(receipt_id)).status is RootOperationStatus.completed
                return RootControlResult(receipt_id=receipt_id, accepted=False)

            monkeypatch.setattr(app._root_runs, "steer", late_rejection)
            result = await app._thread_tools.send_thread_message(
                source_thread_id=None, thread_id=thread.thread_id, message="Retry on the boundary"
            )
            assert result["ok"] and result["mode"] == "run"
            assert result["receipt"]["receipt_id"] != first.receipt_id
            assert (
                await app.wait_root_operation(result["receipt"]["receipt_id"])
            ).status is RootOperationStatus.completed


async def test_suspended_settlement_discards_pending_messages(tmp_path: Path) -> None:
    config = _ui_peer_config(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = RootRunReceipt(
            receipt_id="receipt-suspended", thread_id=thread.thread_id, submitted_at=thread.created_at
        )
        tools = app._thread_tools
        tools._buffer_followup(thread.thread_id, receipt.receipt_id, "Discard this", None)
        await tools.on_operation_settled(None, RootOperationView(receipt=receipt, status=RootOperationStatus.suspended))
        assert thread.thread_id not in tools._pending_followups
        assert await app._root_runs.active(thread.thread_id) is None


async def test_flush_waits_for_a_message_edit_reservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gate = tmp_path / "release-peer"
    config = _ui_peer_config(tmp_path, "no-steering", f"steer-gate={gate}")
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            thread = await app.create_thread()
            waiting_for_edit, followup_done = Event(), Event()
            original_wait = app._root_runs.wait_for_message_edit
            original_settled = app._root_runs._on_settled
            assert original_settled is not None

            async def observe_wait(thread_id):
                waiting_for_edit.set()
                return await original_wait(thread_id)

            async def observe_settled(project_id, operation):
                await original_settled(project_id, operation)
                if operation.receipt != receipt:
                    followup_done.set()

            monkeypatch.setattr(app._root_runs, "wait_for_message_edit", observe_wait)
            app._root_runs._on_settled = observe_settled
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
                await _wait_for_prompt(live)
                await _queued(app._thread_tools, thread, "Preserve this message", receipt)
                # Reserve admission without publishing a successor, as an abandoned edit does.
                async with app._root_runs.reserve_message_edit(thread.thread_id):
                    gate.touch()
                    await waiting_for_edit.wait()
                    assert await app.active_root_operation(thread.thread_id) is None
                await followup_done.wait()
            assert thread.thread_id not in app._thread_tools._pending_followups
            transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
            assert any(
                part.kind == "user" and part.text == "Preserve this message"
                for entry in transcript.entries
                for part in entry.parts
            )


async def test_queued_long_message_retains_one_attachment_only_in_the_followup_run(tmp_path: Path) -> None:
    gate = tmp_path / "release-peer"
    config = _ui_peer_config(tmp_path, "no-steering", f"steer-gate={gate}")
    with config.open("a") as document:
        document.write("input:\n  long_text_threshold_chars: 64\n")
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    message = "This report should be retained once, when the follow-up Run prepares its input. " * 10
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            source = await app.create_thread(title="Reporter")
            target = await app.create_thread()
            retained = settings.storage.data_root / "threads" / target.thread_id / "attachments"
            followup_done = Event()
            original_settled = app._root_runs._on_settled
            assert original_settled is not None

            async def observe_settled(project_id, operation):
                await original_settled(project_id, operation)
                if operation.receipt != initial:
                    assert operation.status is RootOperationStatus.completed, operation.failure
                    followup_done.set()

            app._root_runs._on_settled = observe_settled
            async with app.live_events(root_thread_id=target.thread_id) as live:
                initial = await app.submit_thread(thread_id=target.thread_id, prompt="wait-steer")
                await _wait_for_prompt(live)
                await _queued(app._thread_tools, target, message, initial, source=source)
                assert not list(retained.glob("attachment-*"))
                gate.touch()
                await followup_done.wait()

            (attachment_dir,) = retained.glob("attachment-*")
            _, content = await app.read_thread_attachment(thread_id=target.thread_id, attachment_id=attachment_dir.name)
            assert content == message.encode()
            transcript = await app.get_thread_transcript(thread_id=target.thread_id)
            (metadata,) = [
                part.metadata.model_dump()["harness_ui"]
                for entry in transcript.entries
                for part in entry.parts
                if part.kind == "user" and part.metadata.model_dump().get("harness_ui", {}).get("long_text")
            ]
            assert metadata["attachment"]["attachment_id"] == attachment_dir.name
            assert metadata["thread_message"] == {
                "source_thread_id": source.thread_id,
                "source_thread_title": source.title,
            }

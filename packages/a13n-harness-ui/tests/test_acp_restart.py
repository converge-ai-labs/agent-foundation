"""Exercise ACP restart handoff across App lifetimes with scripted ACP frames."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from a13n_harness.acp import AcpSessionRuntime
from a13n_harness_ui.acp_execution import AcpTurn
from a13n_harness_ui.acp_sessions import acp_options_scope, acp_session_digest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition.models import ResolvedAcpNode
from a13n_harness_ui.configuration.models import AcpAgentResource
from a13n_harness_ui.goal import GoalCapability, saved_goal
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage import open_local_store
from a13n_harness_ui.storage.repositories import ThreadRepository
from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus
from anyio import Event, create_task_group, fail_after
from pydantic_ai.messages import ModelResponse, TextPart, UserPromptPart

from .acp_test_support import FramePeer, script_local_peer
from .app_test_support import _write_configuration
from .fixtures.acp_restart_script import RestartJournal, restart_peer
from .test_external_tool_executions import admit, answer
from .test_restart_recovery import install_model, release_during_shutdown

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]
_PROMPT = "Finish the original work."
_GUIDANCE = "Initial Agent instructions from the captured setup."


def test_acp_task_guidance_preserves_peer_session_and_option_scopes(tmp_path: Path) -> None:
    resource = AcpAgentResource(schema_version="1", kind="acp_agent", id="acp-test", name="Test", command="peer")
    node = ResolvedAcpNode(source_id=resource.id, roster_name=resource.name, resource=resource)
    changed = resource.model_copy(update={"description": "Review a specific change."})
    changed_node = node.model_copy(update={"resource": changed})
    cwd = str(tmp_path)
    assert acp_options_scope(resource, cwd) == acp_options_scope(changed, cwd)
    assert acp_session_digest(node, cwd, (), None, "ordinary") == acp_session_digest(
        changed_node, cwd, (), None, "ordinary"
    )


def configure(tmp_path, monkeypatch, transport="resume", behavior="interrupt"):
    config = _write_configuration(tmp_path)
    journal = RestartJournal()
    args = ("acp-restart-test-peer",)
    script_local_peer(monkeypatch, args, lambda: FramePeer(restart_peer(journal, transport, behavior)))
    resource = AcpAgentResource(
        schema_version="1",
        kind="acp_agent",
        id="acp-restart",
        name="Restart Fixture",
        preset="antigravity" if behavior == "model-missing" else "custom",
        instructions=_GUIDANCE,
        command=sys.executable,
        args=args,
    )
    folder = tmp_path / "acp_agents"
    folder.mkdir()
    (folder / "restart.yaml").write_text(resource.model_dump_json(exclude_none=True), encoding="utf-8")
    # Exercise the handoff with the App's normal grace budget; ACP protocol events control ordering.
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    return settings, config, journal


async def new_acp_thread(app, **kwargs):
    return await app.create_thread(defaults=NewThreadDefaults(agent_id="acp-restart"), **kwargs)


async def saved_batch(settings):
    async with open_local_store(settings.storage) as store:
        return await store.restarts.get()


async def checkpoint(store, thread_id, reference):
    return await store.read_continuation(thread_id, reference, include_display=True)


async def wait_for_completion(app, thread_id):
    operation = await app._root_runs.active(thread_id) or await app._root_runs.latest(thread_id)
    assert operation is not None
    with fail_after(10):
        await app.wait_root_operation(operation.receipt.receipt_id)
    thread = await app._store.threads.get(thread_id)
    assert thread is not None and thread.completion is not None
    return thread


@pytest.mark.parametrize("transport", ["resume", "load"])
async def test_acp_shutdown_reopens_session_without_repeating_user_input(tmp_path, monkeypatch, transport):
    settings, config, journal = configure(tmp_path, monkeypatch, transport)
    prompt = AcpSessionRuntime.prompt

    async def require_release(self, content, *, binding, context=(), epilogue=()):
        if any("The host application restarted" in part for part in context):
            batch = await saved_batch(settings)
            assert batch is not None and batch.state == "consumed" and batch.results[0].state == "restored"
        return await prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", require_release)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await new_acp_thread(app)
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=_PROMPT)
        await journal.wait_for_prompt()
        offered = await app.steer_root_operation(
            receipt_id=receipt.receipt_id, message="Undispatched restart steering", allow_acp_interrupt=False
        )
        assert offered.accepted
        assert await app._store.restarts.get() is None  # No process-loss candidate while ACP is active.
        assert not journal.protocol("session/cancel")  # Queued steering leaves cancellation to shutdown.
    async with open_local_store(settings.storage) as store:
        batch = await store.restarts.get()
        assert batch is not None and batch.state == "ready", app._restart.errors
        (item,) = batch.items
        assert item.thread_id == thread.thread_id and item.cause == "graceful"
        saved = await checkpoint(store, thread.thread_id, item.checkpoint)
        session = saved.harness_state.agent_context_state.get("a13n.acp")
        assert session is not None
        assert session.data["session_id"] == "restart-fixture" and session.data["prompted"] is True
        assert session.data["context_window"] == [34, 100] and session.data["synced_messages"] == 2
        assert session.data["options"] == {"mode": "plan"}
        assert session.data["pending_prompt"] is None
        assert "Undispatched restart steering" not in str(saved.harness_state.message_history)
        assert "Partial reply 1." in str(saved.harness_state.message_history)
        assert await store.threads.acp_state(thread.thread_id) is not None
    cancels = journal.protocol("session/cancel")
    assert len(cancels) == 1 and cancels[0]["params"]["sessionId"] == "restart-fixture"

    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        completed = await wait_for_completion(app, thread.thread_id)
        batch = await app._store.restarts.get()
        assert batch is not None and batch.state == "consumed" and batch.results[0].state == "restored"
        saved = await checkpoint(app._store, thread.thread_id, completed.continuation)
        user_parts = [
            part
            for message in saved.harness_state.message_history
            for part in message.parts
            if isinstance(part, UserPromptPart)
        ]
        assert len(user_parts) == 1 and _PROMPT in str(user_parts[0].content)
        assert "host application restarted" not in str(saved.harness_state.message_history)
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        shown = [part.text for entry in transcript.entries for part in entry.parts if part.text]
        assert shown.count(_PROMPT) == 1
        assert "Partial reply 1." in shown and "ACP finished." in shown
    methods = [message["method"] for message in journal.protocol()]
    assert methods.count("session/new") == 1 and methods.count(f"session/{transport}") == 1
    assert methods[-3:] == [f"session/{transport}", "session/set_config_option", "session/prompt"]
    _, resumed = journal.protocol("session/prompt")
    text = str(resumed["params"]["prompt"])
    assert "The host application restarted" in text and "retained outputs" in text and _PROMPT not in text
    assert "Undispatched restart steering" not in text


@pytest.mark.parametrize("phase", ["queued", "idle"])
async def test_undispatched_tool_completion_is_offered_once_after_acp_restart(tmp_path, monkeypatch, phase):
    settings, config, journal = configure(tmp_path, monkeypatch, behavior="early" if phase == "idle" else "interrupt")
    received, release = Event(), Event()
    if phase == "idle":
        run_prompt = AcpTurn._run_prompt

        async def pause_before_dispatch(self, *args, **kwargs):
            if len(journal.protocol("session/prompt")) == 1 and not received.is_set():
                received.set()
                await release.wait()
            return await run_prompt(self, *args, **kwargs)

        monkeypatch.setattr(AcpTurn, "_run_prompt", pause_before_dispatch)
    async with (
        create_task_group() as group,
        open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app,
    ):
        thread_id = (await new_acp_thread(app)).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt=_PROMPT)
        await journal.wait_for_prompt()
        if phase == "idle":
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        else:
            deliver = app._tool_executions.deliver

            async def observe_offer(*args):
                outcome = await deliver(*args)
                if outcome is True:
                    received.set()
                return outcome

            app._tool_executions.deliver = observe_offer
        record = await admit(app, thread_id)
        await answer(app, thread_id, record.execution_id)
        with fail_after(10):
            await received.wait()
        assert "Private answer" not in str(journal.protocol())
        if phase == "idle":
            group.start_soon(release_during_shutdown, app, release)

    assert await saved_batch(settings) is not None
    async with open_local_store(settings.storage) as store:
        assert [item.execution_id for item in await store.tool_executions.pending(thread_id)] == [record.execution_id]
    acknowledged = Event()
    select = ThreadRepository.select_continuation

    async def observe_acknowledgement(self, **kwargs):
        thread = await select(self, **kwargs)
        if record.execution_id in kwargs.get("tool_completions", ()):
            acknowledged.set()
        return thread

    monkeypatch.setattr(ThreadRepository, "select_continuation", observe_acknowledgement)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        with fail_after(10):
            await acknowledged.wait()
        assert await app._store.tool_executions.pending(thread_id) == ()
    assert sum("Private answer" in str(frame) for frame in journal.protocol("session/prompt")) == 1


async def test_acp_natural_completion_during_drain_is_not_replayed(tmp_path, monkeypatch):
    settings, config, journal = configure(tmp_path, monkeypatch, behavior="natural")
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await new_acp_thread(app)
        await app.submit_thread(thread_id=thread.thread_id, prompt=_PROMPT)
        await journal.wait_for_prompt()
    assert len(journal.protocol("session/cancel")) == 1
    assert await saved_batch(settings) is None
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        assert (await app.get_thread(thread.thread_id)).thread.completion is not None
        assert await app._root_runs.active(thread.thread_id) is None
    assert len(journal.protocol("session/prompt")) == 1


@pytest.mark.parametrize("race", [False, True])
async def test_acp_user_stop_excludes_restart(tmp_path, monkeypatch, race):
    settings, config, journal = configure(tmp_path, monkeypatch)
    watcher_entered, stop_sent = Event(), Event()
    original = AcpSessionRuntime.cancel
    if race:

        async def cancel(self):
            if not watcher_entered.is_set():
                watcher_entered.set()
                # Hold the shutdown watcher until explicit Stop sends the wire cancellation.
                await stop_sent.wait()
                return False
            sent = await original(self)
            stop_sent.set()
            return sent

        monkeypatch.setattr(AcpSessionRuntime, "cancel", cancel)

    async with (
        create_task_group() as group,
        open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app,
    ):
        thread = await new_acp_thread(app)
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=_PROMPT)
        await journal.wait_for_prompt()

        async def stop():
            with fail_after(10):
                if race:
                    await watcher_entered.wait()
                assert (await app._root_runs.cancel(receipt.receipt_id)).accepted
                assert (await app._root_runs.wait(receipt.receipt_id)).status == RootOperationStatus.cancelled

        if race:
            group.start_soon(stop)
        else:
            await stop()
    assert len(journal.protocol("session/cancel")) == 1
    assert await saved_batch(settings) is None


@pytest.mark.parametrize("case", ["unsupported", "resume-error", "options-error", "model-missing"])
async def test_acp_restart_exclusion_or_failure_does_not_block_native_family(tmp_path, monkeypatch, case):
    unsupported = case == "unsupported"
    settings, config, journal = configure(tmp_path, monkeypatch, "none" if unsupported else "resume", case)
    native_started, native_release = Event(), Event()
    requests = 0

    async def model(messages, info):
        nonlocal requests
        requests += 1
        if requests == 1:
            native_started.set()
            await native_release.wait()
            # A tool response advances the native Run to a graceful model boundary.
            from pydantic_ai.messages import ToolCallPart

            return ModelResponse(parts=[ToolCallPart("store", {"key": "native", "value": True})])
        return ModelResponse(parts=[TextPart("Native finished")])

    install_model(monkeypatch, model)
    async with (
        create_task_group() as group,
        open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app,
    ):
        acp = await new_acp_thread(app)
        native = await app.create_thread()
        await app.submit_thread(thread_id=acp.thread_id, prompt=_PROMPT)
        await app.submit_thread(thread_id=native.thread_id, prompt="Native request")
        await journal.wait_for_prompt()
        with fail_after(10):
            await native_started.wait()
        if unsupported:
            assert acp.thread_id not in app._restart.active  # Drain will not wait on the hanging peer.
        group.start_soon(release_during_shutdown, app, native_release)
    batch = await saved_batch(settings)
    assert batch is not None and batch.state == "ready"
    assert {item.thread_id for item in batch.items} == (
        {native.thread_id} if unsupported else {native.thread_id, acp.thread_id}
    )
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        batch = await app._store.restarts.get()
        assert batch is not None and batch.state == "watching"
        assert {item.thread_id: item.state for item in batch.results} == (
            {native.thread_id: "restored"} if unsupported else {native.thread_id: "restored", acp.thread_id: "blocked"}
        )
        if case == "model-missing":
            restored_acp = await app._root_runs.latest(acp.thread_id)
            assert restored_acp is not None and restored_acp.failure is not None
            assert restored_acp.failure.code == "acp_catalog_unavailable"
        restored_native = await app._root_runs.active(native.thread_id) or await app._root_runs.latest(native.thread_id)
        assert restored_native is not None
        assert (
            await app.wait_root_operation(restored_native.receipt.receipt_id)
        ).status == RootOperationStatus.completed
        receipt = await app.submit_thread(thread_id=native.thread_id, prompt="New native work")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == RootOperationStatus.completed
    assert len(journal.protocol("session/prompt")) == 1


async def test_acp_chained_graceful_restarts_resume_and_notify_coordinator(tmp_path, monkeypatch):
    settings, config, journal = configure(tmp_path, monkeypatch, behavior="chained")
    notices = []
    notified = Event()

    async def model(messages, info):
        notices.append(str(messages))
        notified.set()
        return ModelResponse(parts=[TextPart("Noted the saved completion.")])

    install_model(monkeypatch, model)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        lead = await app.create_thread(coordinator=True)
        worker = await new_acp_thread(app, coordinator_thread_id=lead.thread_id)
        await app._root_runs.submit_prompt(thread_id=worker.thread_id, prompt=_PROMPT)
        await journal.wait_for_prompt()
    first = await saved_batch(settings)
    assert first is not None and first.state == "ready"
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        await journal.wait_for_prompt(2)
        consumed = await app._store.restarts.get()
        assert consumed is not None and consumed.state == "consumed"  # ACP still does not arm process-loss.
    second = await saved_batch(settings)
    assert second is not None and second.state == "ready" and second.batch_id != first.batch_id
    assert [item.thread_id for item in second.items] == [worker.thread_id]
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        await wait_for_completion(app, worker.thread_id)
        with fail_after(10):
            await notified.wait()
        await wait_for_completion(app, lead.thread_id)
        assert len(notices) == 1 and "Status: completed" in notices[0] and worker.thread_id in notices[0]
    assert len(journal.protocol("session/resume")) == len(journal.protocol("session/cancel")) == 2


@pytest.mark.parametrize(
    "phase", ["session-open", "goal-boundary", "goal-audit-boundary", "goal-interrupted", "goal-compaction"]
)
async def test_acp_restores_undispatched_prompt_and_goal_progress(tmp_path, monkeypatch, phase):
    goal = phase != "session-open"
    behavior = "early" if not goal else "goal-boundary" if phase == "goal-audit-boundary" else phase
    settings, config, journal = configure(tmp_path, monkeypatch, behavior=behavior)
    reached, release = Event(), Event()
    if phase == "session-open":
        open_session = AcpSessionRuntime.open_session

        async def open_at_shutdown(self, *args, **kwargs):
            result = await open_session(self, *args, **kwargs)
            if kwargs["saved_session_id"] is None:
                reached.set()
                await release.wait()
            return result

        monkeypatch.setattr(AcpSessionRuntime, "open_session", open_at_shutdown)
    elif phase in {"goal-boundary", "goal-audit-boundary"}:
        after_reply = GoalCapability.after_reply

        async def settle_goal(self, ctx, output, continue_with):
            if phase == "goal-audit-boundary" and not reached.is_set():
                await self.observe_restore(ctx, "acp_compaction")
                output = "[GOAL_COMPLETE]"
            await after_reply(self, ctx, output, continue_with)
            if not reached.is_set():
                reached.set()
                await release.wait()

        monkeypatch.setattr(GoalCapability, "after_reply", settle_goal)
    async with (
        create_task_group() as group,
        open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app,
    ):
        thread = await new_acp_thread(app)
        await app.submit_thread(thread_id=thread.thread_id, prompt=_PROMPT, mode="goal" if goal else "normal")
        if phase in {"goal-interrupted", "goal-compaction"}:
            await journal.wait_for_prompt()
        else:
            with fail_after(10):
                await reached.wait()
            group.start_soon(release_during_shutdown, app, release)
    assert len(journal.protocol("session/prompt")) == int(goal)
    assert len(journal.protocol("session/cancel")) == int(phase in {"goal-interrupted", "goal-compaction"})
    batch = await saved_batch(settings)
    assert batch is not None and batch.state == "ready"
    if goal:
        async with open_local_store(settings.storage) as store:
            paused = saved_goal((await checkpoint(store, thread.thread_id, batch.items[0].checkpoint)).harness_state)
            assert paused is not None and paused.active and paused.objective == _PROMPT
            assert paused.iteration == 0
            if phase in {"goal-interrupted", "goal-compaction"}:
                assert (paused.input_tokens, paused.output_tokens) == (11, 7)
            assert paused.needs_restore_audit is (phase in {"goal-compaction", "goal-audit-boundary"})
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        completed = await wait_for_completion(app, thread.thread_id)
        if goal:
            result = saved_goal((await checkpoint(app._store, thread.thread_id, completed.continuation)).harness_state)
            iteration = int(phase in {"goal-compaction", "goal-boundary", "goal-audit-boundary"})
            assert result is not None and result.status == "verified" and result.iteration == iteration
            assert not result.needs_restore_audit
    resumed = journal.protocol("session/prompt")[int(goal)]
    text = str(resumed["params"]["prompt"])
    assert "The host application restarted" in text
    if phase == "session-open":
        assert text.count(_PROMPT) == 1 and text.count(_GUIDANCE) == 1
    elif phase in {"goal-boundary", "goal-audit-boundary"}:
        tag = "<goal-check>" if phase == "goal-boundary" else "<goal-post-restore-audit>"
        assert tag in text and "[GOAL_COMPLETE]" in text


@pytest.mark.parametrize("exit_mode", ["cli", "abnormal"])
async def test_acp_cli_and_abnormal_exit_do_not_publish_handoffs(tmp_path, monkeypatch, exit_mode):
    settings, config, journal = configure(tmp_path, monkeypatch)

    async def run():
        async with open_harness_ui_app(
            settings, configuration_path=config, host_mode="cli" if exit_mode == "cli" else "webui"
        ) as app:
            thread = await new_acp_thread(app)
            await app.submit_thread(thread_id=thread.thread_id, prompt=_PROMPT)
            await journal.wait_for_prompt()
            assert await app._store.restarts.get() is None
            if exit_mode == "abnormal":
                raise RuntimeError("Abnormal exit")

    if exit_mode == "abnormal":
        with pytest.RaisesGroup(pytest.RaisesExc(RuntimeError, match="Abnormal exit")):
            await run()
    else:
        await run()
    assert await saved_batch(settings) is None
    assert len(journal.protocol("session/prompt")) == 1

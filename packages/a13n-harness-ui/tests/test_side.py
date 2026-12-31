"""Temporary side turns use a separate model boundary and no root admission."""

import asyncio
import gc
from contextlib import aclosing, asynccontextmanager
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from weakref import ref

import pytest
from a13n_harness.acp import AcpSessionRuntime
from a13n_harness.errors import ModelResolutionError
from a13n_harness_ui import acp_sessions, root_execution
from a13n_harness_ui import side as side_module
from a13n_harness_ui.acp_sessions import AcpOptionChange
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.interactive.backend import SessionBackend
from a13n_harness_ui.interactive.decisions import DecisionInteraction
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.model_accounts.models import MainAccountSelection
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.share_models import ShareCreate
from a13n_harness_ui.side import SideBoundary, SideFrame, SideRunner, SideSessionManager, apply_side_event
from a13n_harness_ui.storage import AgentResourceSource, ThreadConfigurationMutation, ThreadConfigurationPatch
from a13n_harness_ui.surfaces import (
    ApprovalRequestView,
    DecisionBatchView,
    RootOperationStatus,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
)
from a13n_harness_ui.webui import create_webui
from acp import RequestError, schema
from fastapi.testclient import TestClient
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from pydantic_ai.messages import ModelMessagesTypeAdapter
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .test_app import _settings, _write_configuration

pytestmark = pytest.mark.usefixtures("migrated_databases")


async def settled(app, parent):
    current = None
    async with asyncio.timeout(5), aclosing(app.side_events(parent)) as events:
        async for event in events:
            current = apply_side_event(current, event)
            if current and current.side and current.side.turn_id is None and current.side.messages:
                return current.side
    raise AssertionError("side did not settle")


def pin_boundary(prepare, continuation_id=None):
    async def pin():
        return SideBoundary(continuation_id, prepare)

    return pin


@pytest.mark.anyio
async def test_side_manager_fences_duplicate_open_and_cancel_then_broadcasts_close():
    entered = asyncio.Event()
    release = asyncio.Event()
    starts = []

    async def prepare(_side):
        starts.append(True)

        async def send(question, emit):
            emit(question)
            entered.set()
            await release.wait()

        return SideRunner(send)

    manager = SideSessionManager()

    async def open_side(question):
        return await manager.open("main", question, pin=pin_boundary(prepare))

    async with manager.subscribe("main") as (initial, left), manager.subscribe("main") as (_, right):
        assert initial.side is None
        a, b = await asyncio.gather(open_side("first"), open_side("ignored"))
        assert a.side is not None and b.side is not None and a.side.side_id == b.side.side_id
        assert a.accepted and b.accepted is False
        await entered.wait()
        assert len(starts) == 1
        for queue in (left, right):
            view = await queue.get()
            assert isinstance(view, SideFrame) and view.side.messages[-1].text == "first"
        assert (await manager.cancel("main", a.side.side_id, "stale-turn")).side.turn_id == a.side.turn_id
        stopped = await manager.cancel("main", a.side.side_id, a.side.turn_id)
        assert stopped.side.turn_id is None
        await manager.close("main", a.side.side_id)
        for queue in (left, right):
            view = await queue.get()
            assert isinstance(view, SideFrame) and view.side is None and view.revision > stopped.revision
        with pytest.raises(HarnessUiError, match="has closed"):
            await manager.send("main", a.side.side_id, "late")


def test_side_snapshot_ignores_older_revisions_within_an_epoch():
    latest = SideFrame(epoch="process", revision=5, side=None)
    older = SideFrame(epoch="process", revision=2, side=None)
    restarted = SideFrame(epoch="another-process", revision=0, side=None)
    assert apply_side_event(latest, older) is latest
    assert apply_side_event(latest, restarted) is restarted


@pytest.mark.anyio
async def test_open_during_in_flight_close_admits_a_fresh_side():
    manager = SideSessionManager()
    close_started, finish_close = asyncio.Event(), asyncio.Event()

    async def send(question, emit):
        emit(question)

    async def close_runner():
        close_started.set()
        await finish_close.wait()

    async def prepare(_side):
        return SideRunner(send, close_runner)

    async with asyncio.timeout(5):
        opened = await manager.open("main", "first", pin=pin_boundary(prepare))
        assert opened.side is not None
        old_id = opened.side.side_id
        async with manager.subscribe("main") as (initial, queue):
            if initial.side.turn_id is not None:
                while (frame := await queue.get()).kind != "side" or frame.side.turn_id is not None:
                    pass
        closing = asyncio.create_task(manager.close("main", old_id))
        try:
            await close_started.wait()
            reopening = asyncio.create_task(manager.open("main", "after close", pin=pin_boundary(prepare)))
            await asyncio.sleep(0)
            assert not reopening.done()
        finally:
            finish_close.set()
            await closing
        reopened = await reopening
        assert reopened.accepted and reopened.side and reopened.side.side_id != old_id
        async with manager.subscribe("main") as (current, _):
            assert current.side and current.side.side_id == reopened.side.side_id
            assert current.side.messages[0].text == "after close"
        await manager.shutdown()


@pytest.mark.anyio
async def test_fresh_is_atomic_rejects_active_turn_and_closes_idle_runner():
    manager = SideSessionManager()
    waiting, release, closing, closed = (asyncio.Event() for _ in range(4))

    async def send(question, emit):
        emit(question)
        waiting.set()
        await release.wait()

    async def close():
        closing.set()
        await closed.wait()

    async def prepare(side):
        return SideRunner(send, close)

    async def unexpected_pin():
        pytest.fail("Revealing an existing side or rejecting a busy one must not read the main boundary")

    async with asyncio.timeout(5), manager.subscribe("main") as (_, queue):
        old = await manager.open("main", "old question", pin=pin_boundary(prepare, "old-main"))
        assert old.side and old.side.forked_continuation_id == "old-main"
        await waiting.wait()
        with pytest.raises(HarnessUiError, match="still running"):
            await manager.open("main", "new question", pin=unexpected_pin, fresh=True)
        revealed = await manager.open("main", None, pin=unexpected_pin)
        assert not revealed.accepted and revealed.side and revealed.side.side_id == old.side.side_id
        assert revealed.side.forked_continuation_id == "old-main"
        release.set()
        while (event := await queue.get()).kind != "side" or event.side.turn_id is not None:
            pass
        replacement = asyncio.create_task(manager.open("main", None, pin=pin_boundary(prepare, "new-main"), fresh=True))
        try:
            await closing.wait()
            assert not replacement.done() and queue.empty()
        finally:
            closed.set()
        fresh = await replacement
        assert fresh.accepted and fresh.side and fresh.side.side_id != old.side.side_id
        assert fresh.side.forked_continuation_id == "new-main" and not fresh.side.messages
        event = await queue.get()
        assert event.kind == "side" and event.accepted and event.side == fresh.side and queue.empty()
    await manager.shutdown()


@pytest.mark.anyio
async def test_idle_side_expiry_and_parent_deletion_publish_close(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    monkeypatch.setattr(side_module, "_IDLE_SECONDS", 0.05)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        thread = await app.create_thread(title="Parent")
        root = thread.thread_id
        async with asyncio.timeout(5), aclosing(app.side_events(root)) as events:
            assert (await anext(events)).side is None
            await app.open_side(root)
            assert (await anext(events)).side is not None
            assert (await anext(events)).side is None
            assert (await app.get_thread(root)).thread.thread_id == root
            monkeypatch.setattr(side_module, "_IDLE_SECONDS", 1800)
            await app.open_side(root)
            assert (await anext(events)).side is not None
            await app.delete_thread(thread_id=root, expected_version=thread.metadata_version)
            assert (await anext(events)).side is None


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["ordinary", "coordinator", "worker"])
async def test_warm_side_cancels_independently_and_cold_side_uses_saved_history(tmp_path, monkeypatch, role):
    path = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    main_started, side_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    observed = []

    async def stream(messages, info):
        wire = ModelMessagesTypeAdapter.dump_json(messages).decode()
        last = ModelMessagesTypeAdapter.dump_json(messages[-1:]).decode()
        observed.append((wire, info))
        if "side cancel me" in last:
            yield "Partial"
            side_started.set()
            await asyncio.Event().wait()
        elif "cold side question" in last:
            yield "Cold side answer"
        else:
            yield "Main partial"
            main_started.set()
            await release.wait()
            yield " settled answer"

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(settings, configuration_path=path, instrumentation=None) as app:
        root = (await interactive_thread(app, role)).thread_id
        receipt = await app.submit_thread(thread_id=root, prompt="main question")
        async with asyncio.timeout(5):
            await main_started.wait()
            active_prefix = app._root_executor._side_prefix(root)
            assert active_prefix is not None and active_prefix.snapshot.model is None
            opened = await app.open_side(root, "side cancel me")
            await side_started.wait()
            side = opened.side
            assert side and side.turn_id
            await app.cancel_side(root, side.side_id, side.turn_id)
        assert await app.active_root_operation(root) is not None
        assert (await settled(app, root)).messages[-1].text == "Partial"
        assert "main question" in observed[-1][0] and "reference only" in observed[-1][0]
        release.set()
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        before = await app.get_thread(root)
        assert before.continuation_id is not None and side.forked_continuation_id != before.continuation_id
        with create_pipe_input(), create_app_session(output=DummyOutput()):
            shell = CliShell(CliRequest(), directory=tmp_path)
            shell.backend = SessionBackend(app, shell.request, tmp_path, shell.status)
            shell.backend.thread_id = root
            shell.ready = True
            try:
                await shell.command(shell.registry.parse("/btw", busy=False))
                async with asyncio.timeout(5):
                    while "Main updated" not in shell._side_footer():
                        await asyncio.sleep(0.01)
                assert shell.side_view.side.side_id == side.side_id
                await shell._act_on_side("fresh")
                assert shell.side_view.side.forked_continuation_id == before.continuation_id
                assert "Main finished" in shell._side_footer()
            finally:
                shell._detach_side()
        assert (await app.thread_usage(thread_id=root)).combined.model_requests == 1

    async with open_harness_ui_app(settings, configuration_path=path, instrumentation=None) as app:
        await app.open_side(root, "cold side question")
        side = await settled(app, root)
        assert side.error is None
        assert side.messages[-1].text == "Cold side answer"
        assert "settled answer" in observed[-1][0] and "main question" in observed[-1][0]
        assert "Prepare the side question boundary" not in observed[-1][0]
        assert (await app.get_thread(root)).continuation_id == before.continuation_id
        assert len(observed) == 3, "cold preparation must not dispatch a model request"


@pytest.mark.anyio
@pytest.mark.parametrize("quota_exhausted", [False, True])
async def test_warm_side_prefers_pinned_account_but_falls_back_when_unavailable(tmp_path, monkeypatch, quota_exhausted):
    path = _write_configuration(tmp_path)
    calls = []
    side_models = []
    contexts = []

    class TrackedModel(FunctionModel):
        async def __aenter__(self):
            contexts.append("enter")
            return await super().__aenter__()

        async def __aexit__(self, *exc):
            contexts.append("exit")
            return await super().__aexit__(*exc)

    async def stream(messages, info):
        yield "Answer"

    async def resolve(self, model_id, **kwargs):
        if kwargs.get("notify_selection") is False:
            calls.append(kwargs)
        if kwargs.get("prediction_account") is not None and quota_exhausted:
            raise ModelResolutionError("Previous account unavailable", code="subscription_group_unavailable")
        if kwargs.get("notify_selection") is False:
            model = TrackedModel(stream_function=stream)
            side_models.append(ref(model))
            return model
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path, instrumentation=None) as app:
        root = (await app.create_thread(title="Parent")).thread_id
        receipt = await app.submit_thread(thread_id=root, prompt="Parent question")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        executor = app._root_executor
        warm = executor._side_prefix(root)
        assert warm is not None and warm.resolver is not None
        assert warm.snapshot.model is None
        assert warm.snapshot.messages[-1].parts[0].content == "Answer"
        # Give the cache sole ownership so this assertion is independent of Run teardown.
        model = FunctionModel(stream_function=stream)
        model_ref = ref(model)
        executor._remember_side_prefix(root, replace(warm, snapshot=replace(warm.snapshot, model=model)))
        del model
        gc.collect()
        assert model_ref() is None
        account = MainAccountSelection(
            model_id=warm.snapshot.model_id,
            group_id="subscription-group",
            account_id="acct-previous",
            account_name="Previous account",
            reason="test",
        )
        executor._remember_side_prefix(root, replace(warm, account=account))
        await app.open_side(root, "Side question")
        view = await settled(app, root)
        assert view.messages[-1].text == "Answer"
        (side_model_ref,) = side_models
        assert side_model_ref() is not None
        assert contexts == ["enter", "exit"]
        # Keep the disposed session itself alive, as a settled turn could.
        session = app._sides._parents[root].side
        await app.close_side(root, view.side_id)
        gc.collect()
        assert side_model_ref() is None
        assert session.runner is None
        assert calls == [
            {
                "thread_id": root,
                "prediction": True,
                "prediction_account": account.account_id,
                "notify_selection": False,
            },
            *([{"thread_id": root, "notify_selection": False}] if quota_exhausted else []),
        ]
        if not quota_exhausted:
            now = 1.0
            size = root_execution._prefix_size(warm.snapshot)
            monkeypatch.setattr(root_execution, "monotonic", lambda: now)
            monkeypatch.setattr(root_execution, "_SIDE_PREFIX_BYTES", 2 * size)
            executor.forget_side_prefix(root)
            executor._remember_side_prefix("one", warm)
            executor._remember_side_prefix("two", warm)
            assert executor._side_prefix("one") is warm
            executor._remember_side_prefix("three", warm)
            assert executor._side_prefix("two") is None
            assert executor._side_prefix("one") is executor._side_prefix("three") is warm
            now += root_execution._SIDE_PREFIX_TTL
            executor.prune_side_prefixes()
            assert executor._side_prefix("one") is None and executor._side_prefix_bytes == 0


async def interactive_thread(app, role):
    if role == "worker":
        owner = await app.create_thread(coordinator=True)
        return await app.create_thread(coordinator_thread_id=owner.thread_id)
    return await app.create_thread(coordinator=role == "coordinator")


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["ordinary", "coordinator", "worker"])
async def test_side_tool_calls_are_not_executed_and_do_not_poison_followups(tmp_path, monkeypatch, role):
    path = _write_configuration(tmp_path, workspace_name="project")
    calls = []

    async def stream(messages, info):
        wire = ModelMessagesTypeAdapter.dump_json(messages).decode()
        calls.append(wire)
        tool_names = {tool.name for tool in info.function_tools}
        collaboration_tool = {"worker": "send_thread_message", "coordinator": "create_worker"}.get(role)
        assert "note_write" in tool_names
        if collaboration_tool:
            assert collaboration_tool in tool_names
        if "tool attempt" in ModelMessagesTypeAdapter.dump_json(messages[-1:]).decode():
            yield {
                0: DeltaToolCall(name="note_write", json_args='{"key":"bad","value":"side"}', tool_call_id="side-tool"),
                **(
                    {1: DeltaToolCall(name=collaboration_tool, json_args="{}", tool_call_id="side-collaboration")}
                    if collaboration_tool
                    else {}
                ),
            }
        else:
            yield "Follow-up"

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path, host_mode="webui") as app:
        parent = await interactive_thread(app, role)
        root = parent.thread_id
        assert parent.role == role
        before = await app._threads.get(root)
        thread_count = (await app.list_threads()).total
        await app.open_side(root, "tool attempt")
        side = await settled(app, root)
        assert "Local tools were not run" in side.messages[-1].text
        assert (await app.thread_notes(thread_id=root)).total == 0
        await app.send_side(root, side.side_id, "another question")
        assert (await settled(app, root)).messages[-1].text == "Follow-up"
        assert "side-tool" not in calls[-1] and len(calls) == 2
        await app.close_side(root, side.side_id)
        assert await app._threads.get(root) == before
        assert (await app.list_threads()).total == thread_count


def receive_side(socket):
    for _ in range(10):
        message = socket.receive_json()
        if message.get("channel") == "side":
            return message["frame"]
        if message.get("kind") == "ping":
            socket.send_json({"version": 1, "kind": "pong"})
    raise AssertionError("No side observation")


def subscribe_side(socket, root, key=None):
    socket.send_json({"api_key": key} if key else {})
    socket.send_json({"version": 1, "kind": "subscribe", "channel": "side", "stream": "side", "root_thread_id": root})


def test_websocket_side_late_join_stream_detach_and_explicit_close(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    held = {}
    first, finish = Event(), Event()

    async def stream(messages, info):
        if not await asyncio.to_thread(first.wait, 5):
            raise AssertionError("side turn was not observed")
        yield "First chunk"
        if not await asyncio.to_thread(finish.wait, 5):
            raise AssertionError("side delta was not observed")

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)

    @asynccontextmanager
    async def factory():
        async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
            root = held["root"] = (await app.create_thread(title="Parent")).thread_id
            held["guest"] = await app.sharing.create(ShareCreate(scope="thread", target_id=root, permission="prompt"))
            yield app

    with TestClient(create_webui(factory, api_key=None), base_url="http://127.0.0.1") as client:
        root = held["root"]
        url = f"/api/threads/{root}/side"
        with client.websocket_connect(
            "ws://127.0.0.1/api/realtime/connect", headers={"Origin": "http://127.0.0.1"}
        ) as left:
            subscribe_side(left, root)
            assert receive_side(left)["side"] is None
            response = client.post(url, json={})
            assert response.status_code == 200, response.text
            left_frame = receive_side(left)
            assert response.json()["side"] == left_frame["side"]
        with client.websocket_connect(
            "ws://127.0.0.1/api/realtime/connect", headers={"Origin": "http://127.0.0.1"}
        ) as right:
            subscribe_side(right, root)
            late = receive_side(right)
            assert late == left_frame
            side = late["side"]["side_id"]
            guest = held["guest"]
            with client.websocket_connect(
                f"ws://127.0.0.1/api/shared/{guest.grant.share_id}/realtime/connect",
                headers={"Origin": "http://127.0.0.1"},
            ) as shared:
                subscribe_side(shared, root, guest.key)
                refused = receive_side(shared)
                assert refused["kind"] == "reset" and refused["reason"] == "share_forbidden"
            with client.websocket_connect(
                "ws://127.0.0.1/api/realtime/connect", headers={"Origin": "http://127.0.0.1"}
            ) as other:
                subscribe_side(other, root)
                assert receive_side(other) == late
                try:
                    response = client.post(f"{url}/{side}/turns", json={"question": "Side only"})
                    assert response.status_code == 200, response.text
                    started = receive_side(right)
                    assert started == receive_side(other)
                    assert started["side"]["turn_id"] is not None
                    conflict = client.post(url, json={"question": "Fresh", "fresh": True})
                    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "side_turn_conflict"
                    first.set()
                    delta = receive_side(right)
                    assert delta == receive_side(other)
                    assert delta["kind"] == "side_delta" and delta["text"] == "First chunk"
                    assert delta["base_revision"] == started["revision"]
                finally:
                    first.set()
                    finish.set()
                for socket in (right, other):
                    settled_frame = receive_side(socket)
                    assert settled_frame["side"]["turn_id"] is None
                    assert settled_frame["side"]["messages"][-1]["text"] == "First chunk"
                fresh = client.post(url, json={"fresh": True})
                assert fresh.status_code == 200 and fresh.json()["accepted"]
                opened = receive_side(right)
                assert opened == receive_side(other) and opened["accepted"]
                assert opened["side"]["side_id"] != side and not opened["side"]["messages"]
                assert client.delete(f"{url}/{opened['side']['side_id']}").status_code == 204
                closed = receive_side(right)
                assert closed == receive_side(other)
                assert closed["side"] is None and closed["revision"] > settled_frame["revision"]


@pytest.mark.anyio
@pytest.mark.parametrize("busy", [False, True])
async def test_terminal_viewport_does_not_replace_main_draft_or_session(tmp_path, busy):
    path = _write_configuration(tmp_path)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        await _assert_terminal_viewport_preserves_parent(path, tmp_path, busy)


async def _assert_terminal_viewport_preserves_parent(path, tmp_path, busy):
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread(title="Parent")).thread_id
        shell = CliShell(CliRequest(), directory=tmp_path)
        shell.backend = SessionBackend(app, shell.request, tmp_path, shell.status)
        shell.backend.thread_id = root
        shell.ready = True
        work = asyncio.Event()
        if busy:
            shell.job = asyncio.create_task(work.wait())
        draft = Document("Unsent main draft", 4)
        shell.composer.buffer.document = draft
        try:
            await shell.command(shell.registry.parse("/btw", busy=busy))
            assert shell._show_side()
            assert shell.app.layout.has_focus(shell.side_view.composer)
            assert shell.backend.thread_id == root
            assert shell.side_view.composer.buffer is not shell.composer.buffer
            assert ("Main running" if busy else "Main finished") in shell._side_footer()
            await shell._act_on_side("close")
            assert not shell._show_side() and shell.composer.buffer.document == draft
            assert shell.app.layout.has_focus(shell.composer)
        finally:
            shell._detach_side()
            work.set()
            if shell.job:
                await shell.job


@pytest.mark.anyio
async def test_terminal_side_keys_own_only_side_turn_and_buffer(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    answer_started = asyncio.Event()

    async def stream(messages, info):
        yield "Side answer"
        answer_started.set()
        await asyncio.Event().wait()

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    async def until(predicate):
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(0.01)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread(title="Parent")).thread_id
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            shell = CliShell(CliRequest(), directory=tmp_path)
            shell.backend = SessionBackend(app, shell.request, tmp_path, shell.status)
            shell.backend.thread_id = root
            shell.ready = True
            work = asyncio.Event()
            shell.job = asyncio.create_task(work.wait())
            draft = Document("Preserved parent draft", 5)
            shell.composer.buffer.document = draft
            started = asyncio.Event()
            terminal = asyncio.create_task(
                shell.app.run_async(pre_run=started.set, set_exception_handler=False, handle_sigint=False)
            )
            try:
                async with asyncio.timeout(5):
                    await started.wait()
                await shell.command(shell.registry.parse("/btw Side question", busy=True))
                await until(lambda: answer_started.is_set() and shell.side_view.side.messages[-1].text == "Side answer")
                buffer = shell.side_view.composer.buffer
                pipe.send_text("/co")
                await until(lambda: buffer.complete_state is not None)
                pipe.send_text("\x1b")
                await until(lambda: buffer.complete_state is None)
                assert shell._show_side()
                buffer.text = "/new"
                pipe.send_text("\r")
                await until(
                    lambda: any(
                        "Stop the current" in block.source
                        for block in shell.side_view.renderer.transcript.blocks.values()
                    )
                )
                assert shell.side_view.side.turn_id is not None
                buffer.text = "/co"
                pipe.send_text("\x1b")
                await until(lambda: shell.side_view.side.turn_id is None)
                assert not shell.job.done() and buffer.text == "/co"
                shell.interaction = DecisionInteraction(
                    DecisionBatchView(
                        continuation_id="a" * 64,
                        requests=(ApprovalRequestView(request_id="approval-one", tool_name="test", arguments={}),),
                    )
                )
                shell.app.invalidate()
                assert "Main needs approval" in shell._side_footer() and shell._show_side()
                assert shell._side_entry_blocked()
                pipe.send_text("?")
                await until(lambda: buffer.text == "/co?")
                assert shell.app.layout.has_focus(shell.side_view.composer)
                shell.interaction = None
                shell.app.invalidate()
                buffer.text = "/copy"
                pipe.send_text("\r")
                await until(lambda: not buffer.text)
                assert shell.clipboard.get_data().text == "Side answer"
                buffer.text = "/help"
                pipe.send_text("\r")
                await until(lambda: not buffer.text)
                assert any("/back" in block.source for block in shell.side_view.renderer.transcript.blocks.values())
                old_side = shell.side_view.side.side_id
                buffer.text = "/new"
                pipe.send_text("\r")
                await until(lambda: shell.side_view.side.side_id != old_side)
                assert not shell.side_view.side.messages
                assert shell.app.layout.has_focus(shell.side_view.composer)
                await until(lambda: shell._side_action.done())
                old_side = shell.side_view.side.side_id
                buffer = shell.side_view.composer.buffer
                buffer.text = "/btw Fresh question"
                pipe.send_text("\r")
                await until(lambda: shell.side_view.side.side_id != old_side)
                assert shell.side_view.side.messages[0].text == "Fresh question"
                await until(lambda: shell._side_action.done())
                pipe.send_text("\x03")
                await until(lambda: shell.side_view.side.turn_id is None)
                buffer = shell.side_view.composer.buffer
                buffer.document = Document("xy", 0)
                pipe.send_text("\x04")
                await until(lambda: buffer.text == "y")
                assert shell._show_side()
                buffer.reset()
                pipe.send_text("\x04")
                await until(lambda: not shell._show_side())
                assert shell.composer.buffer.document == draft
                assert shell.app.layout.has_focus(shell.composer) and not shell.job.done()
                # The close frame can arrive before the command has released its action slot.
                await until(lambda: shell._side_action is None or shell._side_action.done())
                await shell.command(shell.registry.parse("/btw", busy=True))
                pipe.send_text("\x1b")
                await until(lambda: not shell._show_side())
            finally:
                shell._detach_side()
                work.set()
                await shell.job
                try:
                    if shell.app.is_running and not shell.app.is_done:
                        shell.app.exit()
                    async with asyncio.timeout(5):
                        await terminal
                finally:
                    shell.renderer.transcript.close()


@pytest.mark.anyio
async def test_side_rejects_reserved_and_archived_threads(tmp_path):
    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        archived = await app.create_thread()
        await app.update_thread_metadata(
            thread_id=archived.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=archived.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        with pytest.raises(HarnessUiError) as error:
            await app.open_side(archived.thread_id)
        assert error.value.code == "side_parent_archived"

        source = await app._threads.get(archived.thread_id)
        child = await app._store.threads.create(
            thread_id="thread_child",
            parent_thread_id=source.thread_id,
            configuration=source.configuration.model_copy(update={"working_directory_mode": "custom"}),
            initial_state=source.initial_state,
        )
        app_thread = await app.create_thread(app_id="app-fixture", app_key="side-test")
        memory = await app._threads.memory_thread(scope="global", project_id=None, model_id="model-main")
        bot = await app._threads.bot_thread()
        scheduled = await app._store.threads.create(
            thread_id="thread_scheduled",
            configuration=source.configuration,
            initial_state=source.initial_state,
            schedule_id="schedule-side-test",
        )
        live = await app._threads.live_thread(configuration_root=tmp_path)
        for thread in (child, app_thread, memory, bot, scheduled, live):
            with pytest.raises(HarnessUiError) as error:
                await app.open_side(thread.thread_id)
            assert error.value.code == "side_parent_unsupported"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("role", "mode"),
    [
        ("ordinary", "fork"),
        ("ordinary", "new"),
        ("ordinary", "late-options"),
        ("ordinary", "dependent-option"),
        ("ordinary", "busy"),
        ("ordinary", "unsupported-method"),
        ("ordinary", "missing-peer-session"),
        ("ordinary", "auth-error"),
        ("coordinator", "fork"),
        ("coordinator", "new"),
        ("worker", "fork"),
        ("worker", "new"),
    ],
)
async def test_acp_side_keeps_the_selected_parent_session(tmp_path, monkeypatch, role, mode):
    from .acp_execution_support import _ui_peer_config

    flags = ("close-session", "unique-session")
    flags += ("null-model", "delayed-model") if mode == "late-options" else ("option-defaults",)
    if mode not in {"new", "late-options", "dependent-option"}:
        flags += ("fork-session",)
    if role != "ordinary":
        _write_configuration(tmp_path)
    if mode == "late-options":
        # Restore the production grace: the autouse fixture otherwise shortens it below the peer's delay.
        monkeypatch.setattr(acp_sessions, "MODEL_OPTION_GRACE_SECONDS", 0.5)
    path = _ui_peer_config(tmp_path, *flags, default_options={"model": "a"})
    if role != "ordinary":
        with path.open("a", encoding="utf-8") as config:
            config.write("  project: project-main\n")
    fork_sources, new_sessions, side_contexts, closed = [], [], [], []
    busy = asyncio.Event()
    fork_session = AcpSessionRuntime.fork_session
    open_session = AcpSessionRuntime.open_session
    prompt = AcpSessionRuntime.prompt
    close_session = AcpSessionRuntime.close_session
    writes = []
    set_config_option = AcpSessionRuntime.set_config_option

    async def observe_write(runtime, key, value):
        if runtime._host_server is None:
            writes.append((key, value))
        return await set_config_option(runtime, key, value)

    async def fork(runtime, source, setup):
        assert not setup.mcp_servers and runtime._host_server is None
        fork_sources.append(source)
        if mode == "unsupported-method":
            raise RequestError.method_not_found("session/fork")
        if mode == "missing-peer-session":
            raise RequestError.resource_not_found(source)
        if mode == "auth-error":
            raise RequestError.auth_required()
        return await fork_session(runtime, source, setup)

    async def open_new(runtime, setup, **kwargs):
        session_id = await open_session(runtime, setup, **kwargs)
        if runtime._host_server is None:
            assert not setup.mcp_servers and not kwargs
            new_sessions.append(session_id)
        return session_id

    async def capture_prompt(runtime, content, *, binding, **kwargs):
        if runtime._host_server is None:
            assert not binding.files_enabled and not binding.terminals_enabled
            assert binding.environment is None and binding.permission is None and binding.host_tools is None
            side_contexts.append((runtime.session_id, kwargs["context"]))
        elif any(isinstance(block, schema.TextContentBlock) and block.text == "cancel-me" for block in content):
            original_update = binding.on_update

            async def update(event):
                if isinstance(event, schema.AgentMessageChunk):
                    busy.set()
                assert original_update is not None
                await original_update(event)

            binding = replace(binding, on_update=update)
        return await prompt(runtime, content, binding=binding, **kwargs)

    async def close(runtime):
        session_id = runtime.session_id
        result = await close_session(runtime)
        if runtime._host_server is None:
            assert result
            closed.append(session_id)
        return result

    monkeypatch.setattr(AcpSessionRuntime, "fork_session", fork)
    monkeypatch.setattr(AcpSessionRuntime, "open_session", open_new)
    monkeypatch.setattr(AcpSessionRuntime, "prompt", capture_prompt)
    monkeypatch.setattr(AcpSessionRuntime, "close_session", close)
    monkeypatch.setattr(AcpSessionRuntime, "set_config_option", observe_write)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        parent = await interactive_thread(app, role)
        root = parent.thread_id
        assert parent.role == role
        admission = await app.submit_thread(thread_id=root, prompt="parent question")
        assert (await app.wait_root_operation(admission.receipt_id)).status is RootOperationStatus.completed
        await app.acp_options(root, AcpOptionChange(id="model", value="b"))
        if mode == "dependent-option":
            await app.acp_options(root, AcpOptionChange(id="reasoning_effort", value="high"))
        active = None
        if mode == "busy":
            active = await app.submit_thread(thread_id=root, prompt="cancel-me")
            async with asyncio.timeout(5):
                await busy.wait()
        before = await app._threads.get(root)
        thread_count = (await app.list_threads()).total
        original = await app._root_executor._read_acp_state(root)
        assert original is not None and original.session_id is not None and original.options["model"] == "b"
        forked = mode == "fork"
        question = "side question" if forked or mode == "auth-error" else "verify-restored-model"
        await app.open_side(root, question)
        side = await settled(app, root)
        if mode == "auth-error":
            assert side.error == "Sign in to the external ACP Agent."
            assert not new_sessions and not side_contexts and not closed
        else:
            assert side.error is None, (writes, side_contexts)
            if mode == "dependent-option":
                assert writes == [("model", "b"), ("reasoning_effort", "high")]
            assert side.messages[-1].text == ("done:side question" if forked else "Model B restored")
            ((side_session, context),) = side_contexts
            assert side_session != original.session_id
            assert context[0] == side_module.SIDE_BOUNDARY
            if forked:
                assert not new_sessions and len(context) == 1
            else:
                assert new_sessions == [side_session]
                assert "User: parent question" in context[1] and "Assistant: done:parent question" in context[1]
                assert "HIDDEN ECHO" not in context[1]
            await app.send_side(root, side.side_id, "side follow-up")
            assert (await settled(app, root)).messages[-1].text == "done:side follow-up"
            assert side_contexts[-1] == (side_session, ())
            await app.close_side(root, side.side_id)
            assert closed == [side_session]
        assert fork_sources == (
            [original.session_id]
            if mode in {"fork", "unsupported-method", "missing-peer-session", "auth-error"}
            else []
        )
        assert await app._threads.get(root) == before
        assert await app._root_executor._read_acp_state(root) == original
        assert (await app.list_threads()).total == thread_count
        if active is not None:
            current = await app.active_root_operation(root)
            assert current is not None and current.receipt.receipt_id == active.receipt_id
            await app.cancel_root_operation(active.receipt_id)
            await app.wait_root_operation(active.receipt_id)


@pytest.mark.anyio
async def test_acp_side_before_first_main_session_uses_disposable_scratch(tmp_path, monkeypatch):
    from .acp_execution_support import _ui_peer_config

    path = _ui_peer_config(tmp_path, "close-session", "fork-session", "unique-session")
    opened = []
    open_session = AcpSessionRuntime.open_session

    async def open_new(runtime, setup, **kwargs):
        opened.append(Path(setup.cwd))
        return await open_session(runtime, setup, **kwargs)

    monkeypatch.setattr(AcpSessionRuntime, "open_session", open_new)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id
        before = await app._threads.get(root)
        scratch = app._thread_files.directory(root) / "tmp"
        assert not scratch.exists()
        await app.open_side(root, "first side question")
        side = await settled(app, root)
        assert side.error is None and side.messages[-1].text == "done:first side question"
        (directory,) = opened
        assert directory.is_dir() and directory != scratch
        await app.close_side(root, side.side_id)
        assert not directory.exists() and not scratch.exists()
        assert await app._threads.get(root) == before
        assert await app._root_executor._read_acp_state(root) is None


@pytest.mark.anyio
@pytest.mark.parametrize("acp", [False, True], ids=["native-cold", "acp"])
async def test_empty_side_pins_history_before_main_advances(tmp_path, monkeypatch, acp):
    from .acp_execution_support import _ui_peer_config

    path = _ui_peer_config(tmp_path, "unique-session", "fork-session") if acp else _write_configuration(tmp_path)
    observed = []

    async def stream(messages, info):
        if "side boundary probe" in ModelMessagesTypeAdapter.dump_json(messages[-1:]).decode():
            observed.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
        yield "Native reply"

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    prompt = AcpSessionRuntime.prompt

    async def capture_prompt(runtime, content, **kwargs):
        if runtime._host_server is None:
            observed.append("\n".join(kwargs["context"]))
        return await prompt(runtime, content, **kwargs)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    monkeypatch.setattr(AcpSessionRuntime, "prompt", capture_prompt)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id

        async def main(text):
            receipt = await app.submit_thread(thread_id=root, prompt=text)
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status is RootOperationStatus.completed, result
            return (await app.get_thread(root)).continuation_id

        boundary = await main("Selected revision alpha")
        app._root_executor.forget_side_prefix(root)
        opened = await app.open_side(root)
        assert opened.side.forked_continuation_id == boundary and not opened.side.messages
        final = await main("Unselected revision beta")
        assert final != boundary
        await app.send_side(root, opened.side.side_id, "side boundary probe")
        side = await settled(app, root)
        assert side.error is None
        assert side.messages[-1].text == ("done:side boundary probe" if acp else "Native reply")
        assert side.forked_continuation_id == boundary
        (context,) = observed
        assert "Selected revision alpha" in context
        assert "Unselected revision beta" not in context
        assert (await app.get_thread(root)).continuation_id == final


@pytest.mark.anyio
async def test_cold_native_side_after_acp_switch_does_not_join_parent_restart(tmp_path, monkeypatch):
    from .acp_execution_support import _ui_peer_config

    _write_configuration(tmp_path)
    path = _ui_peer_config(tmp_path, "unique-session")
    seen = []

    async def stream(messages, info):
        seen.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
        yield "Native side reply"

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    def forbidden_restart(*args, **kwargs):
        raise AssertionError("Side preparation attached a restart checkpoint capability to the main Thread")

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=root, prompt="Prior ACP turn")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status is RootOperationStatus.completed, result
        original = await app._threads.get(root)
        await app.update_thread_configuration(
            thread_id=root,
            mutation=ThreadConfigurationMutation(
                expected_version=original.configuration.version,
                patch=ThreadConfigurationPatch(agent_source=AgentResourceSource(id="agent-assistant")),
            ),
        )
        assert (await app._configurations.current()).document.tools.execution.mode == "auto"
        with monkeypatch.context() as patch:
            patch.setattr(app._root_executor, "_restart", SimpleNamespace(enabled=True))
            patch.setattr(root_execution, "RestartPauseCapability", forbidden_restart)
            await app.open_side(root, "Ask the new Native Agent")
            side = await settled(app, root)
        assert side.error is None and side.messages[-1].text == "Native side reply"
        assert len(seen) == 1 and "done:Prior ACP turn" in seen[0]
        assert (await app._threads.get(root)).continuation == original.continuation


@pytest.mark.anyio
async def test_acp_side_prepares_current_coordinator_after_promotion(tmp_path, monkeypatch):
    from .acp_execution_support import _ui_peer_config

    _write_configuration(tmp_path)
    path = _ui_peer_config(tmp_path, "unique-session", "fork-session")
    with path.open("a", encoding="utf-8") as config:
        config.write("  project: project-main\n")
    prepared = []
    build_turn = root_execution.RootRunExecutor._acp_turn
    prompt = AcpSessionRuntime.prompt

    def capture_turn(executor, composition, *args, **kwargs):
        prepared.append(composition.role)
        return build_turn(executor, composition, *args, **kwargs)

    side_contexts = []

    async def capture_prompt(runtime, content, **kwargs):
        if runtime._host_server is None:
            side_contexts.extend(kwargs["context"])
        return await prompt(runtime, content, **kwargs)

    monkeypatch.setattr(root_execution.RootRunExecutor, "_acp_turn", capture_turn)
    monkeypatch.setattr(AcpSessionRuntime, "prompt", capture_prompt)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=root, prompt="Prior ordinary turn")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status is RootOperationStatus.completed, result
        assert (await app.promote_coordinator(root)).role == "coordinator"
        prepared.clear()
        await app.open_side(root, "Coordinator side question")
        side = await settled(app, root)
        assert side.error is None and side.messages[-1].text == "done:Coordinator side question"
        assert prepared == ["coordinator"]
        assert "Prior ordinary turn" in side_contexts[1]


@pytest.mark.anyio
@pytest.mark.parametrize("forced_cancel", [True, False], ids=["force-cancel", "peer-disconnect"])
async def test_disconnected_acp_side_reconnects_same_side(tmp_path, monkeypatch, forced_cancel):
    from .acp_execution_support import _ui_peer_config

    path = _ui_peer_config(tmp_path, "close-session", "unique-session", "ignore-steer-cancel")
    monkeypatch.setattr(side_module, "_CANCEL_GRACE_SECONDS", 0.05)
    sessions = []
    open_session = AcpSessionRuntime.open_session

    async def record_connection(runtime, setup, **kwargs):
        session = await open_session(runtime, setup, **kwargs)
        sessions.append((runtime, session))
        return session

    monkeypatch.setattr(AcpSessionRuntime, "open_session", record_connection)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id
        before = await app._threads.get(root)
        if forced_cancel:
            async with asyncio.timeout(6), aclosing(app.side_events(root)) as events:
                current = await anext(events)
                opened = await app.open_side(root, "cancel-me")
                while current.side is None or not current.side.messages[-1].text:
                    current = apply_side_event(current, await anext(events))
                assert current.side.messages[-1].text == "partial reply"
                stopped = await app.cancel_side(root, opened.side.side_id, opened.side.turn_id)
                assert stopped.side.turn_id is None
        else:
            opened = await app.open_side(root, "disconnect-prompt")
            assert (await settled(app, root)).error is not None
        assert not sessions[0][0].connected
        await app.send_side(root, opened.side.side_id, "Try again")
        side = await settled(app, root)
        assert side.side_id == opened.side.side_id
        assert side.error is None and side.messages[-1].text == "done:Try again"
        assert len(sessions) == 2 and sessions[0][1] != sessions[1][1]
        assert await app._threads.get(root) == before


@pytest.mark.anyio
async def test_acp_side_keeps_peer_value_when_default_option_is_rejected(tmp_path, caplog):
    from .acp_execution_support import _ui_peer_config

    path = _ui_peer_config(
        tmp_path,
        "unique-session",
        "option-defaults",
        "reject-mode-option",
        default_options={"model": "b", "mode": "plan"},
    )
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id
        await app.open_side(root, "verify-restored-model")
        side = await settled(app, root)
        assert side.error is None and side.messages[-1].text == "Model B restored"
        assert "could not apply option 'mode'; using the peer's current value" in caplog.text


@pytest.mark.anyio
async def test_new_side_retries_when_selected_main_checkpoint_has_changed(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    side_inputs = []

    async def stream(messages, info):
        if "Pin probe" in ModelMessagesTypeAdapter.dump_json(messages[-1:]).decode():
            side_inputs.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
        yield "Answer"

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id
        checkpoints = []
        for question in ("First checkpoint", "Latest checkpoint"):
            receipt = await app.submit_thread(thread_id=root, prompt=question)
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status is RootOperationStatus.completed, result
            checkpoints.append(await app._threads.get(root))
        app._root_executor.forget_side_prefix(root)
        first, latest = checkpoints
        read_source = app._threads.side_source
        selections = []

        async def source(thread_id):
            # Simulate reading the Thread row just before the newer checkpoint was committed.
            selected = first if not selections else await read_source(thread_id)
            selections.append(selected.continuation)
            return selected

        monkeypatch.setattr(app._threads, "side_source", source)
        opened = await app.open_side(root, "Pin probe")
        assert selections[:2] == [first.continuation, latest.continuation]
        assert opened.side.forked_continuation_id == latest.continuation.logical_digest
        assert (await settled(app, root)).error is None
        assert "Latest checkpoint" in side_inputs[0]


@pytest.mark.anyio
async def test_acp_option_write_timeout_fails_within_session_setup(tmp_path, monkeypatch):
    from .acp_execution_support import _ui_peer_config

    path = _ui_peer_config(tmp_path, "close-session", "option-defaults", default_options={"model": "b"})
    active_budget = None
    session_budget = None
    open_session = AcpSessionRuntime.open_session
    close_session = AcpSessionRuntime.close_session
    closed = []

    @asynccontextmanager
    async def track_setup_budget():
        nonlocal active_budget
        async with acp_sessions.acp_session_deadline():
            active_budget = object()
            try:
                yield
            finally:
                active_budget = None

    async def open_in_budget(runtime, setup, **kwargs):
        nonlocal session_budget
        session_budget = active_budget
        return await open_session(runtime, setup, **kwargs)

    async def stall_option(runtime, key, value):
        assert session_budget is not None and active_budget is session_budget
        await asyncio.Event().wait()

    async def record_close(runtime):
        closed.append(runtime.session_id)
        return await close_session(runtime)

    monkeypatch.setattr(root_execution, "acp_session_deadline", track_setup_budget)
    monkeypatch.setattr(acp_sessions, "ACP_RPC_SECONDS", 0.05)
    monkeypatch.setattr(AcpSessionRuntime, "open_session", open_in_budget)
    monkeypatch.setattr(AcpSessionRuntime, "set_config_option", stall_option)
    monkeypatch.setattr(AcpSessionRuntime, "close_session", record_close)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread()).thread_id
        await app.open_side(root, "Do not send this prompt")
        side = await settled(app, root)
        assert side.error == "The ACP Agent started but did not open a session in time. Try again."
        assert side.messages[-1].text == "" and len(closed) == 1

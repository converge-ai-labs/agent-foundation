"""Temporary side turns use a separate model boundary and no root admission."""

import asyncio
from contextlib import aclosing, asynccontextmanager
from dataclasses import replace
from threading import Event

import pytest
from a13n_harness.errors import ModelResolutionError
from a13n_harness_ui import side as side_module
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.interactive.backend import SessionBackend
from a13n_harness_ui.interactive.decisions import DecisionInteraction
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.model_accounts.models import MainAccountSelection
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.share_models import ShareCreate
from a13n_harness_ui.side import SideFrame, SideRunner, SideSessionManager, apply_side_event
from a13n_harness_ui.surfaces import ApprovalRequestView, DecisionBatchView, RootOperationStatus
from a13n_harness_ui.webui import create_webui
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
        return await manager.open("main", question, prepare=prepare)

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
        opened = await manager.open("main", "first", prepare=prepare)
        assert opened.side is not None
        old_id = opened.side.side_id
        async with manager.subscribe("main") as (initial, queue):
            if initial.side.turn_id is not None:
                while (frame := await queue.get()).kind != "side" or frame.side.turn_id is not None:
                    pass
        closing = asyncio.create_task(manager.close("main", old_id))
        try:
            await close_started.wait()
            reopening = asyncio.create_task(manager.open("main", "after close", prepare=prepare))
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

    async with asyncio.timeout(5), manager.subscribe("main") as (_, queue):
        old = await manager.open("main", "old question", prepare=prepare, forked_continuation_id="old-main")
        assert old.side and old.side.forked_continuation_id == "old-main"
        await waiting.wait()
        with pytest.raises(HarnessUiError, match="still running"):
            await manager.open("main", "new question", prepare=prepare, fresh=True)
        revealed = await manager.open("main", None, prepare=prepare, forked_continuation_id="new-main")
        assert not revealed.accepted and revealed.side and revealed.side.side_id == old.side.side_id
        assert revealed.side.forked_continuation_id == "old-main"
        release.set()
        while (event := await queue.get()).kind != "side" or event.side.turn_id is not None:
            pass
        replacement = asyncio.create_task(
            manager.open("main", None, prepare=prepare, fresh=True, forked_continuation_id="new-main")
        )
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
async def test_warm_side_cancels_independently_and_cold_side_uses_saved_history(tmp_path, monkeypatch):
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
        root = (await app.create_thread(title="Parent")).thread_id
        receipt = await app.submit_thread(thread_id=root, prompt="main question")
        async with asyncio.timeout(5):
            await main_started.wait()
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

    async def stream(messages, info):
        yield "Answer"

    async def resolve(self, model_id, **kwargs):
        if kwargs.get("notify_selection") is False:
            calls.append(kwargs)
        if kwargs.get("prediction_account") is not None and quota_exhausted:
            raise ModelResolutionError("Previous account unavailable", code="subscription_group_unavailable")
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path, instrumentation=None) as app:
        root = (await app.create_thread(title="Parent")).thread_id
        receipt = await app.submit_thread(thread_id=root, prompt="Parent question")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        executor = app._root_executor
        warm = executor._side_prefix(root)
        assert warm is not None
        account = MainAccountSelection(
            model_id=warm.snapshot.model_id,
            group_id="subscription-group",
            account_id="acct-previous",
            account_name="Previous account",
            reason="test",
        )
        executor._remember_side_prefix(root, replace(warm, account=account))
        await app.open_side(root, "Side question")
        assert (await settled(app, root)).messages[-1].text == "Answer"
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
            from a13n_harness_ui import root_execution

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


@pytest.mark.anyio
async def test_side_tool_calls_are_not_executed_and_do_not_poison_followups(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path, workspace_name="project")
    calls = []

    async def stream(messages, info):
        wire = ModelMessagesTypeAdapter.dump_json(messages).decode()
        calls.append(wire)
        assert any(tool.name == "note_write" for tool in info.function_tools)
        if "tool attempt" in ModelMessagesTypeAdapter.dump_json(messages[-1:]).decode():
            yield {
                0: DeltaToolCall(name="note_write", json_args='{"key":"bad","value":"side"}', tool_call_id="side-tool")
            }
        else:
            yield "Follow-up"

    async def resolve(*args, **kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread(title="Parent")).thread_id
        await app.open_side(root, "tool attempt")
        side = await settled(app, root)
        assert "Local tools were not run" in side.messages[-1].text
        assert (await app.thread_notes(thread_id=root)).total == 0
        await app.send_side(root, side.side_id, "another question")
        assert (await settled(app, root)).messages[-1].text == "Follow-up"
        assert "side-tool" not in calls[-1] and len(calls) == 2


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
            terminal = asyncio.create_task(shell.app.run_async())
            try:
                await until(lambda: shell.app.is_running)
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
                await shell.command(shell.registry.parse("/btw", busy=True))
                pipe.send_text("\x1b")
                await until(lambda: not shell._show_side())
            finally:
                shell._detach_side()
                work.set()
                await shell.job
                shell.app.exit()
                await terminal
                shell.renderer.transcript.close()


@pytest.mark.anyio
@pytest.mark.parametrize("supported", [True, False])
async def test_acp_side_fork_keeps_the_selected_parent_session(tmp_path, supported):
    from .test_acp_execution import _ui_peer_config

    flags = ("fork-session", "close-session", "unique-session") if supported else ("unique-session",)
    path = _ui_peer_config(tmp_path, *flags)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path) as app:
        root = (await app.create_thread(title="External parent")).thread_id
        admission = await app.submit_thread(thread_id=root, prompt="parent question")
        parent = await app.wait_root_operation(admission.receipt_id)
        assert parent.status is RootOperationStatus.completed
        original = await app._root_executor._read_acp_state(root)
        assert original is not None and original.session_id is not None
        await app.open_side(root, "side question")
        side = await settled(app, root)
        if supported:
            assert side.error is None
            assert "side question" in side.messages[-1].text
        else:
            assert side.error and "does not support session forks" in side.error
        assert side.forked_continuation_id == (await app.get_thread(root)).continuation_id
        if supported:
            runner = app._sides._parents[root].side.runner
            assert runner and runner.close
            replacement = await app.open_side(root, "another question", fresh=True)
            assert replacement.accepted and replacement.side and replacement.side.side_id != side.side_id
            side = await settled(app, root)
            assert side.error is None and "another question" in side.messages[-1].text
        await app.close_side(root, side.side_id)
        assert (await app._root_executor._read_acp_state(root)).session_id == original.session_id

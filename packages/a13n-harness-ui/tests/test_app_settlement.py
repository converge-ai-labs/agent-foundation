"""App-owned draft locks and root operation notification lifetime."""

from pathlib import Path

import pytest
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.errors import AppStateError
from a13n_harness_ui.surfaces import RootOperationStatus
from a13n_harness_ui.thread_capability import ThreadToolController
from a13n_harness_ui.voice import VoiceController
from anyio import CancelScope, Event, create_task_group, fail_after, wait_all_tasks_blocked

from .test_app import _CompletedReconstructor, _settings, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_new_draft_lock_retains_waiters_through_cancellation(tmp_path: Path) -> None:
    async with open_harness_ui_app(_settings(tmp_path / "data")) as app:
        draft_id = "draft_" + "a" * 32
        waiting = CancelScope()
        entered = Event()
        cancelled = Event()
        finished = Event()

        async def cancelled_waiter() -> None:
            with waiting:
                async with app._new_draft_lock(draft_id):
                    pytest.fail("Cancelled waiter should not enter")
            cancelled.set()

        async def remaining_waiter() -> None:
            async with app._new_draft_lock(draft_id):
                entered.set()
                await finished.wait()

        with fail_after(5):
            async with create_task_group() as group:
                async with app._new_draft_lock(draft_id):
                    entry = app._new_draft_locks[draft_id]
                    group.start_soon(cancelled_waiter)
                    group.start_soon(remaining_waiter)
                    await wait_all_tasks_blocked()
                    assert entry.users == 3 and not entered.is_set()
                    waiting.cancel()
                    await cancelled.wait()
                    assert app._new_draft_locks[draft_id] is entry
                    assert entry.users == 2 and not entered.is_set()
                await entered.wait()
                assert app._new_draft_locks[draft_id] is entry and entry.users == 1
                finished.set()
            assert app._new_draft_locks == {}


async def test_missing_new_draft_editors_do_not_leave_locks(tmp_path: Path) -> None:
    async with open_harness_ui_app(_settings(tmp_path / "data")) as app:
        for index in range(64):
            with pytest.raises(AppStateError) as failure:
                async with app.new_draft_editor(f"draft_{index:032x}"):
                    pytest.fail("Missing draft should not open an editor")
            assert failure.value.code == "draft_missing"
        assert app._new_draft_locks == {}


async def test_worker_notification_failure_does_not_skip_voice_or_title(tmp_path: Path, monkeypatch) -> None:
    calls = []
    titled = Event()
    spoke = Event()

    async def worker_admitted(self, admission, operation):
        calls.append(("worker_admitted", operation.receipt.thread_id))
        raise RuntimeError("worker admission storage failed")

    async def title(self, admission):
        calls.append(("title", admission.thread.thread_id))
        titled.set()

    async def worker_settled(self, project_id, operation):
        calls.append(("worker_settled", operation.receipt.thread_id))
        raise RuntimeError("worker settlement storage failed")

    async def voice(self, operation):
        calls.append(("voice", operation.receipt.thread_id))
        spoke.set()

    monkeypatch.setattr(ThreadToolController, "notify_worker_admitted", worker_admitted)
    monkeypatch.setattr(HarnessUiApp, "_title_new_chat", title)
    monkeypatch.setattr(ThreadToolController, "on_operation_settled", worker_settled)
    monkeypatch.setattr(VoiceController, "executor_settled", voice)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Summarize the meeting")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        with fail_after(5):
            await titled.wait()
            await spoke.wait()
        assert sorted(calls) == sorted(
            (callback, thread.thread_id) for callback in ("worker_admitted", "title", "worker_settled", "voice")
        )
        assert calls.index(("worker_admitted", thread.thread_id)) < calls.index(("title", thread.thread_id))
        assert calls.index(("worker_settled", thread.thread_id)) < calls.index(("voice", thread.thread_id))

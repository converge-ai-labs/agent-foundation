"""Ownerless execution state, owner access, and model continuation through the UI App."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
import pytest
from a13n_harness import ExternalExecutionState, StoredToolExecution, ToolExecutionRecord
from a13n_harness.acp import AcpError, AcpSessionRuntime
from a13n_harness.tool_execution import ToolExecutionAdmissionRejected
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.live import RootStreamEvent
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.question_receipts import question_receipts_from_metadata
from a13n_harness_ui.share_models import ShareCreate
from a13n_harness_ui.sharing import GuestToolEvents, guest_transcript
from a13n_harness_ui.storage import open_local_store, tool_executions
from a13n_harness_ui.storage.database import short_session, transaction
from a13n_harness_ui.storage.models import ThreadRecord, ToolExecutionHeadRecord
from a13n_harness_ui.storage.tool_executions import MAX_OPEN_EXTERNAL
from a13n_harness_ui.surfaces import (
    ExternalToolResult,
    RootOperationStatus,
    ThreadDeferredResponse,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
    ToolExecutionResponse,
)
from a13n_harness_ui.thread_files import ComposerInput
from a13n_harness_ui.webui import create_webui
from acp import schema
from anyio import Event, fail_after, sleep
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .test_acp_execution import _ui_peer_config
from .test_app import _settings, _write_configuration
from .test_thread_edit import selection_for

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

QUESTION = "Which private setting should we choose?"
QUERIES = {
    "questions": [
        {
            "header": "Mode",
            "question": QUESTION,
            "options": [
                {"label": "First", "description": "Private option one"},
                {"label": "Second", "description": "Private option two"},
            ],
        }
    ]
}
ANSWER = {"status": "succeeded", "value": {"answers": {QUESTION: "Private answer"}}}


def settings(tmp_path):
    return _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})


async def admit(app, thread_id, call_id="question-1"):
    return await app._tool_executions.runtime.admit_external(
        ExternalExecutionState(
            kind="ask_user_question", tool_identity="interaction.ask_user_question_async", arguments=QUERIES
        ),
        thread_id=thread_id,
        run_id="run-external",
        tool_call_id=call_id,
        tool_name="ask_user_question_async",
        tool_call_id_verified=True,
    )


async def wait_until(check):
    with fail_after(8):
        while not (result := await check()):
            await sleep(0.01)
    return result


async def delivery_finished(app, thread_id):
    return thread_id not in app._tool_executions._scheduled


def bind_model(monkeypatch, stream):
    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)


async def answer(app, thread_id, execution_id):
    return await app.respond_tool_execution(thread_id, execution_id, ToolExecutionResponse.model_validate(ANSWER))


async def complete_regular_execution(app, thread_id):
    record = ToolExecutionRecord(
        execution_id="exec-regular",
        thread_id=thread_id,
        run_id="run-external",
        tool_call_id="regular-call",
        tool_name="lookup",
        status="succeeded",
        result_available=True,
        foreground_released=True,
    )
    await app._store.tool_executions.save(StoredToolExecution(record, "Regular result payload"))
    return record.execution_id


async def test_open_requests_survive_app_restart_admission_retry_and_cap(tmp_path):
    config = _write_configuration(tmp_path)
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, instrumentation=None) as app:
        thread_id = (await app.create_thread()).thread_id
        first = await admit(app, thread_id)
        stored = await app._store.tool_executions.get(thread_id, first.execution_id)
        assert stored.external.arguments["questions"][0]["question"] == QUESTION
        # Same identity cannot replace the original request, even with changed arguments.
        changed = stored.external.model_copy(update={"arguments": {"questions": []}})
        await app._store.tool_executions.save(replace(stored, external=changed))
        assert (await app._store.tool_executions.get(thread_id, first.execution_id)).external == stored.external
        assert await app._store.tool_executions.active() == ()
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, instrumentation=None) as app:
        assert (await app.tool_executions(thread_id, kind="external", active=True))[0].status == "running"
        assert (await admit(app, thread_id)).execution_id == first.execution_id
        results = await asyncio.gather(
            *(admit(app, thread_id, f"other-{i}") for i in range(MAX_OPEN_EXTERNAL)), return_exceptions=True
        )
        rejected = [item for item in results if isinstance(item, Exception)]
        assert len(rejected) == 1 and isinstance(rejected[0], ToolExecutionAdmissionRejected)
        assert len(await app.tool_executions(thread_id, active=True)) == MAX_OPEN_EXTERNAL
        cancelled = await app.cancel_tool_execution(thread_id, first.execution_id)
        assert cancelled.status == "cancelled" and not cancelled.external.awaiting_response
        assert await app._store.tool_executions.pending(thread_id) == ()
        assert await app.active_root_operation(thread_id) is None
        # Retrying a verified admission returns the existing cancelled outcome.
        assert (await admit(app, thread_id)).status == "cancelled"
        await admit(app, thread_id, "capacity-free")


async def test_response_http_authority_concurrent_cas_and_archive(tmp_path):
    config = _write_configuration(tmp_path)
    opened = None

    @asynccontextmanager
    async def factory():
        nonlocal opened
        async with open_harness_ui_app(
            settings(tmp_path), configuration_path=config, host_mode="webui", instrumentation=None
        ) as app:
            opened = app
            yield app

    server = create_webui(factory, api_key="test-owner-key", no_update_check=True)
    async with server.router.lifespan_context(server):
        app = opened
        thread = await app.create_thread()
        thread_id = thread.thread_id
        grant = await app.sharing.create(ShareCreate(scope="thread", target_id=thread_id, permission="prompt"))
        record = await admit(app, thread_id)
        base = f"/api/threads/{thread_id}/tool-executions"
        path = f"{base}/{record.execution_id}/respond"
        owner = {"Authorization": "Bearer test-owner-key"}
        guest = {"Authorization": f"Bearer {grant.key}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://127.0.0.1") as client:
            assert (await client.post(path, json=ANSWER, headers=guest)).status_code in {401, 403, 404}
            assert (
                await client.post(
                    path.replace("/api/", f"/api/shared/{grant.grant.share_id}/"), json=ANSWER, headers=guest
                )
            ).status_code == 404
            listed = await client.get(base, params={"kind": "external", "active": "true"}, headers=owner)
            assert listed.json()[0]["external"]["arguments"]["questions"][0]["question"] == QUESTION
            assert (
                await client.post(path, json={"status": "succeeded", "value": {}}, headers=owner)
            ).status_code == 422
            winner, loser = await asyncio.gather(
                client.post(path, json=ANSWER, headers=owner),
                client.post(path, json={"status": "failed", "error": "User could not answer"}, headers=owner),
            )
            assert {winner.status_code, loser.status_code} == {200, 409}
            replay = ANSWER if winner.status_code == 200 else {"status": "failed", "error": "User could not answer"}
            assert (await client.post(path, json=replay, headers=owner)).status_code == 200
            second = await admit(app, thread_id, "archived")
            await app.update_thread_metadata(
                thread_id=thread_id,
                mutation=ThreadMetadataMutation(
                    expected_version=thread.metadata_version,
                    patch=ThreadMetadataPatch(archived=True),
                ),
            )
            assert (
                await client.post(f"{base}/{second.execution_id}/respond", json=ANSWER, headers=owner)
            ).status_code == 409
            assert (await app._store.tool_executions.get(thread_id, second.execution_id)).external.awaiting_response
            assert await app.active_root_operation(thread_id) is None


async def test_exact_concurrent_external_response_observes_other_apps_committed_result(tmp_path, monkeypatch):
    config = _write_configuration(tmp_path)
    async with (
        open_harness_ui_app(settings(tmp_path), configuration_path=config, instrumentation=None) as app,
        open_local_store(settings(tmp_path).storage) as other,
    ):
        thread_id = (await app.create_thread()).thread_id
        record = await admit(app, thread_id)
        first, second = app._store.tool_executions, other.tool_executions
        published, resume = Event(), Event()
        publish = first._publish

        @asynccontextmanager
        async def independent_processes(*_):
            yield  # The two repositories share SQLite but not a local checkpoint lock.

        async def paused(execution):
            reference = await publish(execution)
            published.set()
            await resume.wait()
            return reference

        monkeypatch.setattr(tool_executions, "checkpoint_lock", independent_processes)
        monkeypatch.setattr(first, "_publish", paused)

        async def settle(repository):
            return await repository.settle_external(thread_id, record.execution_id, **ANSWER)

        pending = asyncio.create_task(settle(first))
        try:
            with fail_after(5):
                await published.wait()
                winner = await settle(second)
        finally:
            resume.set()
        assert await pending == winner


async def test_external_response_wakes_idle_thread_and_delivers_once(tmp_path, monkeypatch):
    seen = []

    async def stream(messages, info):
        seen.append(str(messages[-1].parts))
        yield "Ready."

    bind_model(monkeypatch, stream)
    async with open_harness_ui_app(
        settings(tmp_path), configuration_path=_write_configuration(tmp_path), instrumentation=None
    ) as app:
        for status in ("completed", "failed", "cancelled", "mixed"):
            seen.clear()
            thread_id = (await app.create_thread()).thread_id
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Start")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            thread = await app._threads.get(thread_id)
            async with transaction(app._store.database.sessions) as session:
                head = await session.get(ThreadRecord, thread_id)
                terminal_status = "completed" if status == "mixed" else status
                head.last_execution_json = thread.last_execution.model_copy(
                    update={"status": terminal_status}
                ).model_dump_json()
            record = await admit(app, thread_id)
            regular_id = await complete_regular_execution(app, thread_id) if status == "mixed" else None
            wakes = asyncio.Queue()
            submit = app._root_runs.submit_prompt

            async def capture_wake(_submit=submit, _wakes=wakes, **kwargs):
                result = await _submit(**kwargs)
                _wakes.put_nowait(result.receipt_id)
                return result

            with monkeypatch.context() as observe:
                observe.setattr(app._root_runs, "submit_prompt", capture_wake)
                await answer(app, thread_id, record.execution_id)
                with fail_after(8):
                    wake_receipt = await wakes.get()
                result = await app.wait_root_operation(wake_receipt, timeout_seconds=8)
                assert result.status is RootOperationStatus.completed, result.failure
            assert not await app._store.tool_executions.pending(thread_id)
            assert await app.active_root_operation(thread_id) is None
            assert "<external_tool_completion>" in seen[-1] and "Private answer" in seen[-1]
            assert (await app._store.tool_executions.get(thread_id, record.execution_id)).record.delivery_acknowledged
            page = await app.get_thread_transcript(thread_id=thread_id)
            receipts = [
                item
                for entry in page.entries
                for part in entry.parts
                for item in question_receipts_from_metadata(part.metadata)
            ]
            assert [item.execution_id for item in receipts] == [record.execution_id]
            assert receipts[0].questions[0].answers[0].label == "Private answer"
            assert "Private answer" not in guest_transcript(page).model_dump_json()
            assert len(page.turns) == 1
            assert page.turns[0].steering_count == 0
            await answer(app, thread_id, record.execution_id)
            assert len(seen) == 2
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Continue")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert len(seen) == 3
            assert record.execution_id not in seen[-1]
            if regular_id is None:
                assert "finished, result available" not in seen[-1]
            else:
                assert regular_id in seen[1] and "Regular result payload" not in seen[1]
                assert not (await app._store.tool_executions.get(thread_id, regular_id)).record.delivery_acknowledged
                assert f"{regular_id} | lookup | finished, result available" in seen[-1]


async def test_acp_external_answer_delivery(tmp_path, monkeypatch):
    from a13n_harness_ui.acp_execution import _prior_conversation
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.surfaces import NewThreadDefaults

    from .test_acp_execution import _PEER, _resource

    modes = (
        "idle",
        "native",
        "queued",
        "queued_stop",
        "queued_rejected",
        "idle_failed",
        "idle_unoffered",
        "idle_unknown",
        "unknown",
    )
    config = _ui_peer_config(tmp_path)
    gates = {}
    journals = {}
    for mode in modes:
        slug = mode.replace("_", "-")
        native = mode in {"native", "unknown"}
        gate = tmp_path / f"settle-{mode}"
        journal = tmp_path / f"prompts-{mode}.jsonl"
        gates[mode] = gate
        journals[mode] = journal
        flags = [f"steer-journal={journal}", f"steer-gate={gate}"]
        flags += ["standard-steer", "steer-late-injected"] if native else ["no-steering"]
        resource = _resource().model_copy(
            update={
                "id": f"acp-fixture-{slug}",
                "name": f"Fixture {slug}",
                "args": (str(_PEER), "ui", "use-http", *flags),
            }
        )
        (tmp_path / f"acp_agents/fixture-{slug}.yaml").write_text(resource.model_dump_json(exclude_none=True))

    original_steer = AcpSessionRuntime.steer
    original_prompt = AcpSessionRuntime.prompt
    current_mode = ""
    current_thread_id = ""
    current_record = None
    reject_once = False

    async def state(execution_id):
        async with short_session(app._store.database.sessions) as session:
            row = await session.get(ToolExecutionHeadRecord, execution_id)
            return row.completion_state, row.delivery_acknowledged

    async def steer_with_malformed_ack(self, content):
        await original_steer(self, content)
        raise ValueError("Transport returned a malformed steering acknowledgement")

    async def prompt(self, content, *, binding, context=(), epilogue=()):
        nonlocal reject_once
        if "<external_tool_completion>" in str(content):
            # A crash from this boundary onward must not make this offer replayable.
            assert current_record is not None
            assert await state(current_record.execution_id) == ("uncertain", False)
            if current_mode == "idle_unoffered":

                def closed_session():
                    raise AcpError("acp_connection_closed", "Recover the session on a new ACP connection.")

                with monkeypatch.context() as patch:
                    patch.setattr(self, "_idle_session", closed_session)
                    return await original_prompt(self, content, binding=binding, context=context, epilogue=epilogue)
            # The test peer echoes the last block unless it is a fixture command.
            instruction = {
                "idle_failed": "fail-after-progress",
                "idle_unknown": "disconnect-prompt",
            }.get(current_mode, "Received completion")
            if reject_once:
                reject_once = False
                instruction = "fail-steering-prompt"
            content = [*content, schema.TextContentBlock(text=instruction)]
        return await original_prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", prompt)
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, host_mode="webui") as app:
        offers = []
        original_deliver = app._tool_executions.deliver

        async def deliver(*args):
            outcome = await original_deliver(*args)
            if args[0] == current_thread_id:
                offers.append((args[2], outcome))
            return outcome

        app._tool_executions.deliver = deliver
        repository = app._store.tool_executions

        for mode in modes:
            current_mode = mode
            idle = mode.startswith("idle")
            reject_once = mode == "queued_rejected"
            gate = gates[mode]
            journal = journals[mode]

            with monkeypatch.context() as patch:
                if mode == "unknown":
                    patch.setattr(AcpSessionRuntime, "steer", steer_with_malformed_ack)

                thread_id = (
                    await app.create_thread(
                        defaults=NewThreadDefaults(agent_id=f"acp-fixture-{mode.replace('_', '-')}")
                    )
                ).thread_id
                current_thread_id = thread_id
                offers.clear()
                receipt = await app.submit_thread(thread_id=thread_id, prompt="Start" if idle else "wait-steer")
                if idle:
                    assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                else:

                    async def waiting(_journal=journal):
                        return _journal.exists() and "wait-steer" in _journal.read_text()

                    await wait_until(waiting)

                record = await admit(app, thread_id)
                current_record = record
                regular_id = await complete_regular_execution(app, thread_id) if mode == "queued" else None
                await answer(app, thread_id, record.execution_id)

                async def offered():
                    return offers

                await wait_until(offered)
                assert offers[0][1] == ("unknown" if mode == "unknown" else True)
                if mode in {"queued", "queued_stop", "queued_rejected"}:
                    assert {item.execution_id for item in await repository.pending(thread_id)} == set(offers[0][0])
                    if mode == "queued_stop":
                        assert (await app.cancel_root_operation(receipt.receipt_id)).accepted
                    else:
                        gate.touch()

                expected = RootOperationStatus.completed
                if mode in {"idle_failed", "idle_unoffered", "idle_unknown", "queued_rejected"}:
                    expected = RootOperationStatus.failed
                elif mode == "queued_stop":
                    expected = RootOperationStatus.cancelled
                if idle:

                    async def successor_settled(_thread_id=thread_id, _expected=expected, _mode=mode, _journal=journal):
                        thread = await app._store.threads.get(_thread_id)
                        return (
                            thread.last_execution.status == _expected.value
                            and await app.active_root_operation(_thread_id) is None
                            and (_mode == "idle_unoffered" or "Private answer" in _journal.read_text())
                        )

                    await wait_until(successor_settled)
                else:
                    result = await app.wait_root_operation(receipt.receipt_id)
                    assert result.status is expected, result.failure
                    # Cancellation or a native reply can settle without opening the peer's gate.
                    gate.touch()

                if mode in {"queued_stop", "idle_unoffered"}:
                    assert await state(record.execution_id) == ("pending", False)
                    assert "Private answer" not in journal.read_text()
                    page = await app.get_thread_transcript(thread_id=thread_id)
                    assert not [
                        item
                        for entry in page.entries
                        for part in entry.parts
                        for item in question_receipts_from_metadata(part.metadata)
                    ]
                    continue
                if mode == "queued_rejected":
                    # The peer reported rejection before any progress; only the successful retry consumes it.
                    async def retried(_record=record, _thread_id=thread_id):
                        return (
                            len(offers) == 2
                            and await state(_record.execution_id) == ("consumed", True)
                            and await app.active_root_operation(_thread_id) is None
                        )

                    await wait_until(retried)
                unknown = mode in {"unknown", "idle_unknown"}
                assert await state(record.execution_id) == (("uncertain", False) if unknown else ("consumed", True))
                if regular_id is not None:
                    assert set(offers[0][0]) == {record.execution_id, regular_id}
                    assert await state(regular_id) == ("consumed", False)
                    assert "Regular result payload" not in journal.read_text()
                    await app._tool_executions.runtime.acknowledge_delivery(thread_id, regular_id)
                    assert await state(regular_id) == ("consumed", True)
                page = await app.get_thread_transcript(thread_id=thread_id)
                assert "Private answer" not in guest_transcript(page).model_dump_json()
                receipts = [
                    item
                    for entry in page.entries
                    for part in entry.parts
                    for item in question_receipts_from_metadata(part.metadata)
                ]
                assert [item.execution_id for item in receipts] == ([] if unknown else [record.execution_id])
                assert len(page.turns) == 1
                assert page.turns[0].steering_count == 0
                thread = await app._store.threads.get(thread_id)
                saved = await app._store.read_continuation(thread_id, thread.continuation)
                history = saved.harness_state.message_history
                prompt_text = "\n".join(str(part.content) for message in history for part in message.parts)
                assert prompt_text.count("Private answer") == int(not unknown)
                assert "Private answer" not in str(_prior_conversation(history, AcpSessionState(digest="fresh")))
                app._tool_executions.run_settled(thread_id)
                receipt = await app.submit_thread(thread_id=thread_id, prompt="Continue")
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                app._tool_executions.run_settled(thread_id)

                async def settled(_thread_id=thread_id):
                    return await delivery_finished(app, _thread_id)

                await wait_until(settled)
                attempts = 2 if mode == "queued_rejected" else 1
                assert len(offers) == attempts
                assert journal.read_text().count("Private answer") == attempts


async def test_context_changes_supersede_open_and_undelivered_requests(tmp_path, monkeypatch):
    async def stream(messages, info):
        yield "Done."

    bind_model(monkeypatch, stream)
    async with open_harness_ui_app(
        settings(tmp_path), configuration_path=_write_configuration(tmp_path), instrumentation=None
    ) as app:
        app._tool_executions.deliver = None
        for action in ("clear", "rewind"):
            chat = await app.create_thread()
            thread_id = chat.thread_id
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Initial prompt")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            pending = await admit(app, thread_id)
            answered = await admit(app, thread_id, "answered")
            await answer(app, thread_id, answered.execution_id)
            if action == "clear":
                fork = await app.fork_thread(thread_id)
                assert await app.tool_executions(fork.thread_id, kind="external") == ()
                detail = await app.get_thread(thread_id)
                await app.clear_thread_context(thread_id=thread_id, expected_continuation_id=detail.continuation_id)
            else:
                await app.edit_thread_message(
                    thread_id=thread_id,
                    selection=await selection_for(app, thread_id, 0),
                    prompt=ComposerInput(("Replacement",)),
                )
            assert await app.tool_executions(thread_id, active=True, kind="external") == ()
            assert await app._store.tool_executions.pending(thread_id) == ()
            for item in (pending, answered):
                with pytest.raises(ThreadError, match="superseded"):
                    await answer(app, thread_id, item.execution_id)


async def test_native_question_mode_and_shared_transcript(tmp_path, monkeypatch):
    advertised = []
    current_mode = ["default"]

    async def stream(messages, info):
        advertised.append({tool.name for tool in info.function_tools})
        if len(advertised) == 1 and current_mode[0] == "default":
            yield {
                0: DeltaToolCall(
                    name="ask_user_question_async", json_args=json.dumps(QUERIES), tool_call_id="open-question"
                )
            }
        else:
            yield "Ordinary response"

    bind_model(monkeypatch, stream)
    config = _write_configuration(tmp_path)
    base_config = config.read_text()
    opened = None

    @asynccontextmanager
    async def factory():
        nonlocal opened
        async with open_harness_ui_app(
            settings(tmp_path), configuration_path=config, host_mode="webui", instrumentation=None
        ) as app:
            opened = app
            yield app

    server = create_webui(factory, api_key="test-owner-key", no_update_check=True)
    async with server.router.lifespan_context(server):
        app = opened
        for mode in ("default", "sync", "disabled"):
            current_mode[0] = mode
            advertised.clear()
            if mode == "default":
                config.write_text(base_config)
            elif mode == "sync":
                config.write_text(base_config + "tools: {ask_user_question_mode: sync}\n")
            else:
                config.write_text(base_config + "tools: {enable_ask_user_question: false}\n")
            await app.reload_configuration()
            thread_id = (await app.create_thread()).thread_id
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Start")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert ("ask_user_question_async" in advertised[0]) is (mode == "default")
            assert ("ask_user_question" in advertised[0]) is (mode == "sync")
            if mode != "default":
                assert await app.tool_executions(thread_id, kind="external") == ()
                continue
            (record,) = await app.tool_executions(thread_id, kind="external", active=True)
            assert record.tool_call_id == "open-question"
            assert QUESTION in (await app.get_thread_transcript(thread_id=thread_id)).model_dump_json()
            grant = await app.sharing.create(ShareCreate(scope="thread", target_id=thread_id, permission="view"))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server), base_url="http://127.0.0.1"
            ) as client:
                response = await client.get(
                    f"/api/shared/{grant.grant.share_id}/threads/{thread_id}/transcript",
                    headers={"Authorization": f"Bearer {grant.key}"},
                )
                assert response.status_code == 200, response.text
                assert QUESTION not in response.text and "Private option one" not in response.text
                assert "ask_user_question_async" in response.text


async def test_external_answer_is_delivered_to_the_active_run(tmp_path, monkeypatch):
    opened = Event()
    release = Event()
    seen = []

    async def stream(messages, info):
        seen.append(str(messages[-1].parts))
        if len(seen) == 1:
            opened.set()
            await release.wait()
        yield "Continuing."

    bind_model(monkeypatch, stream)
    async with open_harness_ui_app(
        settings(tmp_path), configuration_path=_write_configuration(tmp_path), instrumentation=None
    ) as app:
        thread_id = (await app.create_thread()).thread_id
        record = await admit(app, thread_id)
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Start")
        with fail_after(8):
            await opened.wait()
        queued = Event()
        deliver = app._tool_executions.deliver
        assert deliver is not None

        async def observe_delivery(*args):
            accepted = await deliver(*args)
            if accepted is True:
                queued.set()
            return accepted

        # Keep the provider blocked until production has accepted queued steering.
        monkeypatch.setattr(app._tool_executions, "deliver", observe_delivery)
        try:
            await answer(app, thread_id, record.execution_id)
            with fail_after(8):
                await queued.wait()
        finally:
            release.set()
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert not await app._store.tool_executions.pending(thread_id)
        assert len(seen) == 2
        assert "Private answer" in seen[1]
        page = await app.get_thread_transcript(thread_id=thread_id)
        receipts = [
            item
            for entry in page.entries
            for part in entry.parts
            for item in question_receipts_from_metadata(part.metadata)
        ]
        assert [item.execution_id for item in receipts] == [record.execution_id]
        assert "Private answer" not in guest_transcript(page).model_dump_json()
        assert len(page.turns) == 1
        assert page.turns[0].steering_count == 0


@pytest.mark.parametrize("grouped", [False, True])
async def test_legacy_question_resumes_after_switch_and_holds_external_results(tmp_path, monkeypatch, grouped):
    offered = []
    history = []

    async def stream(messages, info):
        offered.append({tool.name for tool in info.function_tools})
        history.append(str(messages))
        if len(offered) == 1:
            name, args = (
                ("call_tool", {"group": "questions", "tool": "ask_user_question", "arguments": QUERIES})
                if grouped
                else ("ask_user_question", QUERIES)
            )
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id="legacy")}
        else:
            yield "Continuing."

    bind_model(monkeypatch, stream)
    config = _write_configuration(tmp_path)
    config.write_text(config.read_text() + "tools: {ask_user_question_mode: sync}\n")
    if grouped:
        path = tmp_path / "agents/assistant.yaml"
        path.write_text(
            path.read_text()
            + "tool_search:\n  groups:\n    questions:\n      description: User questions\n      capabilities: [user_interaction]\n"
        )
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, instrumentation=None) as app:
        thread_id = (await app.create_thread()).thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Start")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.suspended
        detail = await app.get_thread(thread_id)
        assert detail.continuation_id is not None
        (decision,) = detail.deferred_requests
        external = await admit(app, thread_id)
        await answer(app, thread_id, external.execution_id)
        # The failed offer must stay pending, and must not create a successor
        # while the legacy blocking result is still owed.
        await wait_until(lambda: delivery_finished(app, thread_id))
        assert (await app.get_thread(thread_id)).continuation_id == detail.continuation_id
        assert await app.active_root_operation(thread_id) is None
        assert await app._store.tool_executions.pending(thread_id)
        assert len(offered) == 1

        config.write_text(config.read_text().replace("ask_user_question_mode: sync", "ask_user_question_mode: async"))
        await app.reload_configuration()
        resumed = await app.respond_thread(
            thread_id=thread_id,
            response=ThreadDeferredResponse(
                expected_continuation_id=detail.continuation_id,
                responses=(
                    ExternalToolResult(request_id=decision.request_id, result={"answers": {QUESTION: "First"}}),
                ),
            ),
        )
        result = await app.wait_root_operation(resumed.receipt_id)
        assert result.status is RootOperationStatus.completed, result.failure
        assert "deferred_surface_mismatch" not in history[1]
        assert "'First'" in history[1]
        assert "ask_user_question" not in offered[1]
        assert ("call_tool" if grouped else "ask_user_question_async") in offered[1]


async def test_unknown_delivery_is_durable_and_is_not_reoffered(tmp_path):
    config = _write_configuration(tmp_path)
    offered = []

    async def unknown(*args):
        offered.append(args)
        return "unknown"

    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, instrumentation=None) as app:
        thread_id = (await app.create_thread()).thread_id
        app._tool_executions.deliver = unknown
        record = await admit(app, thread_id)
        await answer(app, thread_id, record.execution_id)

        async def uncertain():
            async with short_session(app._store.database.sessions) as session:
                return (await session.get(ToolExecutionHeadRecord, record.execution_id)).completion_state == "uncertain"

        await wait_until(uncertain)
        await answer(app, thread_id, record.execution_id)
        assert len(offered) == 1
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, instrumentation=None) as app:
        assert await app._store.tool_executions.pending(thread_id) == ()
        assert (await app._store.tool_executions.get(thread_id, record.execution_id)).result == ANSWER["value"]


def test_guest_event_redaction_covers_resumed_tool_chunks_and_host_notice():
    projection = GuestToolEvents()

    def event(kind, payload):
        return projection.event(
            "run-a", RootStreamEvent(index=0, event_type=kind, payload=payload, payload_omitted=False)
        )

    assert (
        event("TOOL_CALL_START", {"toolCallName": "ask_user_question_async", "toolCallId": "private"}).payload
        is not None
    )
    assert event("TOOL_CALL_ARGS", {"toolCallId": "private", "delta": QUESTION}).payload is None
    assert event("TOOL_CALL_RESULT", {"toolCallId": "prefix-unavailable", "content": "Private answer"}).payload is None
    assert (
        event("CUSTOM", {"metadata": {"source_id": "tool_execution.completion"}, "value": "Private answer"}).payload
        is None
    )
    assert event("TOOL_CALL_START", {"toolCallName": "public", "toolCallId": "public"}).payload is not None
    assert event("TOOL_CALL_ARGS", {"toolCallId": "public", "delta": "public data"}).payload is not None


async def test_acp_question_tool_catalog_respects_root_mode(tmp_path):
    from .test_acp_execution import _latest_reply_text, _ui_peer_config

    config = _ui_peer_config(tmp_path)
    base_config = config.read_text()
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, host_mode="webui") as app:
        for mode in ("async", "sync", "disabled"):
            if mode == "async":
                config.write_text(base_config)
            elif mode == "sync":
                config.write_text(base_config + "tools: {ask_user_question_mode: sync}\n")
            else:
                config.write_text(base_config + "tools: {enable_ask_user_question: false}\n")
            await app.reload_configuration()
            thread = await app.create_thread()
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status is RootOperationStatus.completed, result.failure
            tools = json.loads(await _latest_reply_text(app, thread.thread_id))["tools"]
            assert ("ask_user_question_async" in tools) is (mode == "async")
            assert ("ask_user_question" in tools) is (mode == "sync")


@pytest.mark.parametrize("role", ["worker", "bot", "unattended", "subagent"])
async def test_questions_do_not_mount_outside_interactive_roots(tmp_path, monkeypatch, role):
    from a13n_harness import RunBindings
    from a13n_harness_ui.bot_models import BotSubmit
    from a13n_harness_ui.composition import ThreadCompositionSelection
    from a13n_harness_ui.composition.reconstruction import AgentReconstructor

    from .test_bot import _write_configuration as bot_configuration
    from .test_bot import consumed, ready

    catalogs = []

    async def stream(messages, info):
        if "Inspect the tools" in str(messages) or "inspect tools" in str(messages):
            catalogs.append({tool.name for tool in info.function_tools})
        yield "Ready."

    bind_model(monkeypatch, stream)
    config = (bot_configuration if role == "bot" else _write_configuration)(tmp_path)
    base_config = config.read_text()
    config.write_text(base_config + "tools: {ask_user_question_mode: async}\n")
    async with open_harness_ui_app(
        settings(tmp_path), configuration_path=config, host_mode="webui", unattended=role == "unattended"
    ) as app:
        for mode in ("async", "sync"):
            catalogs.clear()
            if mode == "sync":
                config.write_text(base_config + "tools: {ask_user_question_mode: sync}\n")
                await app.reload_configuration()
            if role == "bot":
                bot = await ready(app)
                input_id = f"question-tools-{mode}"
                await bot.submit(BotSubmit(input_id=input_id, text="Inspect the tools"))
                assert (await consumed(app, input_id)).state == "completed"
            elif role == "subagent":
                thread = await app.create_thread()
                stored = await app._threads.get(thread.thread_id)
                source = await app.current_configuration()
                configuration = await app._threads.effective_configuration(stored, generation=source)
                selection = ThreadCompositionSelection.from_thread(stored, configuration=configuration)
                composition = app._mcp_app_owners.resolver.resolve_run(source, selection)
                reconstructed = AgentReconstructor(configuration_root=tmp_path).reconstruct(
                    composition, subagent_operator=None, subagent=True
                )
                result = await reconstructed.executable.run(
                    "inspect tools", bindings=RunBindings.embedded(model_resolver=reconstructed.model_resolver)
                )
                assert result.status == "completed"
            else:
                coordinator_id = (await app.create_thread(coordinator=True)).thread_id if role == "worker" else None
                thread = await app.create_thread(coordinator_thread_id=coordinator_id)
                receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Inspect the tools")
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert catalogs
            assert not ({"ask_user_question_async", "ask_user_question"} & catalogs[0])


async def test_terminal_questions_command_lists_answers_and_dismisses(tmp_path):
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status

    async with open_harness_ui_app(settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread_id = (await app.create_thread()).thread_id
        backend = SessionBackend(app, CliRequest(thread_id=thread_id), tmp_path, Status())
        first = await admit(app, thread_id, "one")
        second = await admit(app, thread_id, "two")
        listing = await backend.questions(("list",))
        assert QUESTION in listing and f'/questions answer {first.execution_id} ["First"]' in listing
        assert await backend.questions(("answer", first.execution_id, '["Second"]')) == "Answer sent."
        assert await backend.questions(("dismiss", second.execution_id)) == "Question dismissed."
        assert await backend.questions(("list",)) == "No open questions."
        assert (await app._store.tool_executions.get(thread_id, first.execution_id)).result == {
            "answers": {QUESTION: "Second"}
        }


def test_guest_replay_and_transcript_remove_forwarded_arguments_results_and_acp_metadata():
    from datetime import UTC, datetime

    from a13n_harness.content import ContentMetadata
    from a13n_harness_ui.live import _RootStream
    from a13n_harness_ui.sharing import guest_transcript
    from a13n_harness_ui.surfaces import TranscriptEntry, TranscriptPage, TranscriptPart
    from a13n_stream_protocol.display import Item

    projection = GuestToolEvents()

    def event(kind, payload):
        return projection.event("r", RootStreamEvent(index=0, event_type=kind, payload=payload, payload_omitted=False))

    call = "acp-question"
    event("TOOL_CALL_START", {"toolCallName": "mcp__harness-host__ask_user_question_async", "toolCallId": call})
    assert (
        event("CUSTOM", {"name": "a13n.acp.tool", "value": {"toolCallId": call, "content": "private-acp"}}).payload
        is None
    )

    result = TranscriptPart(
        kind="tool_result", tool_name="other_proxy_name", tool_call_id="call", value={"secret": "private-answer"}
    )
    call_part = TranscriptPart(
        kind="tool_call",
        tool_name="other_proxy_name",
        tool_call_id="call",
        value={"tool": "tool_execution_result"},
        metadata=ContentMetadata.model_validate({"acp": {"content": "private-acp"}}),
    )
    lines = tuple(
        TranscriptEntry(position=i, message_kind="request", parts=(part,)) for i, part in enumerate((call_part, result))
    )
    for entries in (lines, lines[1:]):
        projected = guest_transcript(TranscriptPage(entries=entries, total=2)).model_dump_json()
        assert "private-answer" not in projected and "private-acp" not in projected

    private = "private-fragment-" * 6_000
    item = Item(
        id="tool",
        ordinal=1,
        kind="tool_call",
        state="completed",
        first_stream_id="1",
        last_stream_id="2",
        started_at=datetime.now(UTC),
        content={"toolCallName": "other_proxy_name", "arguments": '{"tool":"tool_execution_result"}', "value": private},
    )
    stream = _RootStream("t", "r", None, items={item.id: item})
    assert any("private-fragment" in frame.model_dump_json() for batch in stream.capture().batches() for frame in batch)
    assert not any(
        "private-fragment" in frame.model_dump_json()
        for batch in stream.capture(guest=True).batches()
        for frame in batch
    )


async def test_stop_holds_preexisting_answers_but_allows_a_new_answer_to_wake(tmp_path, monkeypatch):
    opened = Event()
    never = Event()
    seen = []

    async def stream(messages, info):
        seen.append(str(messages[-1].parts))
        if len(seen) == 1:
            opened.set()
            await never.wait()
        yield "Continuing."

    bind_model(monkeypatch, stream)
    async with open_harness_ui_app(settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread_id = (await app.create_thread()).thread_id
        prior = await admit(app, thread_id, "prior")
        next_question = await admit(app, thread_id, "after-stop")
        started = await app.submit_thread(thread_id=thread_id, prompt="Start")
        with fail_after(8):
            await opened.wait()
        await answer(app, thread_id, prior.execution_id)

        async def offered():
            return bool(app._tool_executions._offered.get(thread_id))

        await wait_until(offered)
        assert (await app.cancel_root_operation(started.receipt_id)).accepted
        stopped = await app.wait_root_operation(started.receipt_id)
        assert stopped.status is RootOperationStatus.cancelled
        await wait_until(lambda: delivery_finished(app, thread_id))
        assert await app.active_root_operation(thread_id) is None
        assert [item.execution_id for item in await app._store.tool_executions.pending(thread_id)] == [
            prior.execution_id
        ]
        await answer(app, thread_id, next_question.execution_id)

        async def both_delivered():
            return len(seen) == 2 and not await app._store.tool_executions.pending(thread_id)

        assert await wait_until(both_delivered)
        assert prior.execution_id in seen[-1] and next_question.execution_id in seen[-1]


async def test_acp_non_progress_update_before_reject_emits_no_ghost_receipt(tmp_path, monkeypatch):
    gate = tmp_path / "settle"
    journal = tmp_path / "prompts.jsonl"
    config = _ui_peer_config(tmp_path, f"steer-journal={journal}", f"steer-gate={gate}", "no-steering")
    original_prompt = AcpSessionRuntime.prompt
    reject_once = True
    usage_injected = False

    async def prompt(self, content, *, binding, context=(), epilogue=()):
        nonlocal reject_once, usage_injected
        if "<external_tool_completion>" in str(content) and reject_once:
            reject_once = False
            channel = self._wire.channel
            original_receive = channel.receive

            async def receive_with_usage():
                nonlocal usage_injected
                if not usage_injected:
                    usage_injected = True
                    return {
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": self._wire.session_id,
                            "update": {"sessionUpdate": "usage_update", "used": 10, "size": 100},
                        },
                    }
                return await original_receive()

            with monkeypatch.context() as patch:
                patch.setattr(channel, "receive", receive_with_usage)
                return await original_prompt(
                    self,
                    [*content, schema.TextContentBlock(text="fail-steering-prompt")],
                    binding=binding,
                    context=context,
                    epilogue=epilogue,
                )
        if "<external_tool_completion>" in str(content):
            content = [*content, schema.TextContentBlock(text="Received completion")]
        return await original_prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", prompt)
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        offers = []
        allow_retry = Event()
        original_deliver = app._tool_executions.deliver

        async def deliver(*args):
            if len(offers) == 1:
                await allow_retry.wait()
            outcome = await original_deliver(*args)
            offers.append((args[2], outcome))
            return outcome

        app._tool_executions.deliver = deliver
        receipt = await app.submit_thread(thread_id=thread_id, prompt="wait-steer")

        async def waiting():
            return journal.exists() and "wait-steer" in journal.read_text()

        await wait_until(waiting)

        record = await admit(app, thread_id)
        await answer(app, thread_id, record.execution_id)

        async def offered_once():
            return len(offers) == 1

        await wait_until(offered_once)
        gate.touch()

        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status is RootOperationStatus.failed
        assert usage_injected is True

        # Non-progress usage_update before rejection must not emit a ghost receipt.
        page_before_retry = await app.get_thread_transcript(thread_id=thread_id)
        assert not [
            item
            for entry in page_before_retry.entries
            for part in entry.parts
            for item in question_receipts_from_metadata(part.metadata)
        ]

        allow_retry.set()

        async def retry_settled():
            return (
                len(offers) == 2
                and not await app._store.tool_executions.pending(thread_id)
                and await app.active_root_operation(thread_id) is None
            )

        await wait_until(retry_settled)
        page = await app.get_thread_transcript(thread_id=thread_id)
        receipts = [
            item
            for entry in page.entries
            for part in entry.parts
            for item in question_receipts_from_metadata(part.metadata)
        ]
        assert [item.execution_id for item in receipts] == [record.execution_id]


@pytest.mark.parametrize("reject", [False, True])
async def test_acp_queued_mixed_completion_and_human_steer_preserves_order(tmp_path, monkeypatch, reject):
    gate = tmp_path / "settle"
    journal = tmp_path / "prompts.jsonl"
    config = _ui_peer_config(tmp_path, f"steer-journal={journal}", f"steer-gate={gate}", "no-steering")
    original_prompt = AcpSessionRuntime.prompt
    reject_once = reject

    async def prompt(self, content, *, binding, context=(), epilogue=()):
        nonlocal reject_once
        if "<external_tool_completion>" in str(content):
            if reject_once:
                reject_once = False
                content = [*content, schema.TextContentBlock(text="fail-steering-prompt")]
            else:
                content = [*content, schema.TextContentBlock(text="Received mixed")]
        return await original_prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", prompt)
    async with open_harness_ui_app(settings(tmp_path), configuration_path=config, host_mode="webui") as app:
        thread_id = (await app.create_thread()).thread_id
        offers = []
        allow_retry = Event()
        original_deliver = app._tool_executions.deliver

        async def deliver(*args):
            if reject and len(offers) == 1:
                await allow_retry.wait()
            outcome = await original_deliver(*args)
            offers.append((args[2], outcome))
            return outcome

        app._tool_executions.deliver = deliver
        receipt = await app.submit_thread(thread_id=thread_id, prompt="wait-steer")

        async def waiting():
            return journal.exists() and "wait-steer" in journal.read_text()

        await wait_until(waiting)

        # Queue the completion FIRST, then a human steer AFTER it on the same active ACP run.
        record = await admit(app, thread_id)
        await answer(app, thread_id, record.execution_id)

        async def offered_once():
            return len(offers) == 1

        await wait_until(offered_once)
        steered = await app.steer_root_operation(receipt_id=receipt.receipt_id, message="Follow-up human note")
        assert steered.accepted
        gate.touch()

        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status is (RootOperationStatus.failed if reject else RootOperationStatus.completed)

        if reject:
            # Rejected attempt keeps the human steer visible without a ghost receipt.
            rejected_page = await app.get_thread_transcript(thread_id=thread_id)
            assert any(
                part.kind == "user" and part.text == "Follow-up human note"
                for entry in rejected_page.entries
                for part in entry.parts
            )
            assert not [
                item
                for entry in rejected_page.entries
                for part in entry.parts
                for item in question_receipts_from_metadata(part.metadata)
            ]
            allow_retry.set()

            async def retry_done():
                return (
                    len(offers) == 2
                    and not await app._store.tool_executions.pending(thread_id)
                    and await app.active_root_operation(thread_id) is None
                )

            await wait_until(retry_done)
            final_page = await app.get_thread_transcript(thread_id=thread_id)
            receipts = [
                item
                for entry in final_page.entries
                for part in entry.parts
                for item in question_receipts_from_metadata(part.metadata)
            ]
            assert [item.execution_id for item in receipts] == [record.execution_id]
            return

        # Confirmed mixed batch preserves exact source order: receipt before trailing human steer.
        page = await app.get_thread_transcript(thread_id=thread_id)
        receipt_positions = [
            entry.position
            for entry in page.entries
            for part in entry.parts
            if question_receipts_from_metadata(part.metadata)
        ]
        human_steer_positions = [
            entry.position
            for entry in page.entries
            for part in entry.parts
            if part.kind == "user" and part.text == "Follow-up human note"
        ]
        assert len(receipt_positions) == 1
        assert len(human_steer_positions) == 1
        assert receipt_positions[0] < human_steer_positions[0]
        assert len(page.turns) == 1
        assert page.turns[0].steering_count == 1

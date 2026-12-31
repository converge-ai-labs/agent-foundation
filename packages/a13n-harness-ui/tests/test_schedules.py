"""Schedule admission with real App storage and a deterministic native Agent."""

from pathlib import Path

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.schedules.models import ExistingThread, NewThread, ScheduleCreate, ScheduleRead
from a13n_harness_ui.schedules.rules import IntervalRule
from a13n_harness_ui.surfaces import RootOperationStatus

from .test_app import _CompletedReconstructor, _settings, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("generated", [False, True])
async def test_run_now_settles_origin_without_consuming_timer(tmp_path: Path, generated: bool) -> None:
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        thread = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Morning brief",
                prompt="Tell me what changed",
                target=NewThread() if generated else ExistingThread(thread_id=thread.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
                max_runs=3,
            )
        )
        dispatched = await controller.run_now(schedule.schedule_id)
        assert dispatched.receipt_id is not None
        operation = await app.wait_root_operation(dispatched.receipt_id)
        assert operation.status is RootOperationStatus.completed
        assert operation.schedule_origin == dispatched.origin
        occurrence = await controller.repository.occurrence(schedule.schedule_id, dispatched.occurrence_id)
        assert occurrence.status == "succeeded"
        assert occurrence.finished_at is not None
        assert occurrence.thread_id is not None
        updated = await controller.repository.get(schedule.schedule_id)
        assert updated.next_at == schedule.next_at
        assert updated.run_count == 0
        saved = await app._store.threads.get(occurrence.thread_id)
        assert saved is not None
        assert saved.hidden is generated
        assert saved.schedule_id == (schedule.schedule_id if generated else None)
        if generated:
            assert not saved.unread
        summary = await controller.repository.summary()
        assert summary.running_count == 0
        assert summary.unread_count == 1
        await controller.repository.mark_read(
            (ScheduleRead(occurrence_id=occurrence.occurrence_id, revision=occurrence.revision),)
        )
        assert (await controller.repository.summary()).unread_count == 0


async def test_exact_deferred_resume_crosses_host_mode(tmp_path: Path) -> None:
    from a13n_harness_ui.errors import ThreadError
    from a13n_harness_ui.surfaces import DecisionResponseBatch, ExternalToolResult

    from .test_app import _DeferredReconstructor

    config = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        app._root_runs._executor._agents = _DeferredReconstructor()
        thread = await app.create_thread()
        schedule = await app.schedules().create(
            ScheduleCreate(
                name="Check delivery",
                prompt="Check delivery",
                target=ExistingThread(thread_id=thread.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        claimed = await app.schedules().run_now(schedule.schedule_id)
        assert claimed.receipt_id is not None
        assert (await app.wait_root_operation(claimed.receipt_id)).status is RootOperationStatus.suspended
        occurrence = await app.schedules().repository.occurrence(schedule.schedule_id, claimed.occurrence_id)
        assert occurrence.status == "suspended" and occurrence.finished_at is None
        assert occurrence.continuation_digest is not None
        with pytest.raises(ThreadError, match="Resolve the scheduled decision"):
            await app.clear_thread_context(
                thread_id=thread.thread_id, expected_continuation_id=occurrence.continuation_digest
            )
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        app._root_runs._executor._agents = _DeferredReconstructor()
        resumed = await app.respond_decisions(
            thread_id=thread.thread_id,
            response=DecisionResponseBatch(
                expected_continuation_id=occurrence.continuation_digest,
                responses=(ExternalToolResult(request_id="deferred-1", result="ready"),),
            ),
        )
        operation = await app.wait_root_operation(resumed.receipt_id)
        assert operation.schedule_origin == claimed.origin
        assert operation.status is RootOperationStatus.completed
        settled = await app._store.schedules.occurrence(schedule.schedule_id, occurrence.occurrence_id)
        assert settled.status == "succeeded" and settled.receipt_id == resumed.receipt_id
        assert settled.continuation_digest is None and settled.finished_at is not None
        later = await app.submit_thread(thread_id=thread.thread_id, prompt="Continue with independent work")
        assert (await app.wait_root_operation(later.receipt_id)).schedule_origin is None


def test_calendar_preserves_both_folds_and_skips_missing_local_time() -> None:
    from datetime import UTC, datetime

    from a13n_harness_ui.schedules.rules import CronRule, preview

    _, fall = preview(
        CronRule(kind="cron", expression="30 1 * * *", timezone="America/New_York"),
        now=datetime(2026, 11, 1, tzinfo=UTC),
    )
    assert fall[:2] == (datetime(2026, 11, 1, 5, 30, tzinfo=UTC), datetime(2026, 11, 1, 6, 30, tzinfo=UTC))
    _, spring = preview(
        CronRule(kind="cron", expression="30 2 * * *", timezone="America/New_York"),
        now=datetime(2026, 3, 8, tzinfo=UTC),
    )
    assert spring[0] == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)


async def test_timer_maximum_coalescing_and_failure_pause(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    from a13n_harness_ui.schedules.models import ScheduleError

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        repository = app._store.schedules
        thread = await app.create_thread()
        start = datetime(2030, 1, 1, tzinfo=UTC)
        command = ScheduleCreate(
            name="Check timer",
            prompt="Check timer",
            target=ExistingThread(thread_id=thread.thread_id),
            rule=IntervalRule(kind="interval", interval_seconds=60),
            max_runs=1,
        )
        schedule = await repository.save(command, now=start, created_via="webui")
        claim = await repository.claim_timer(schedule, start + timedelta(seconds=187))
        assert claim is not None and claim.due_at == start + timedelta(seconds=180)
        assert claim.covered_from_at == start + timedelta(seconds=60)
        assert await repository.claim_timer(schedule, start + timedelta(seconds=187)) is None
        await repository.admit(
            claim.origin, thread_id=thread.thread_id, receipt_id="test-timer", now=start + timedelta(seconds=187)
        )
        complete = await repository.get(schedule.schedule_id)
        assert (complete.status, complete.reason, complete.run_count) == ("completed", "max_runs", 1)
        await repository.settle(
            claim.origin, receipt_id="test-timer", outcome="failed", now=start + timedelta(seconds=210)
        )
        with pytest.raises(ScheduleError) as error:
            await repository.claim_manual(schedule.schedule_id, start + timedelta(seconds=211))
        assert error.value.code == "schedule_busy"
        repeated = await repository.save(command.model_copy(update={"max_runs": None}), now=start, created_via="webui")
        for number in range(5):
            _, item = await repository.claim_manual(repeated.schedule_id, start + timedelta(seconds=number))
            await repository.settle(
                item.origin, receipt_id=None, outcome="failed", now=start + timedelta(seconds=number)
            )
        paused = await repository.get(repeated.schedule_id)
        assert (paused.status, paused.reason, paused.failure_streak) == ("paused", "consecutive_failures", 5)
        expiring = await repository.save(
            command.model_copy(update={"status": "paused", "expires_at": start + timedelta(seconds=10)}),
            now=start,
            created_via="webui",
        )
        assert await repository.expire(start + timedelta(seconds=10)) == (expiring.schedule_id,)
        assert (await repository.get(expiring.schedule_id)).reason == "expired"


async def test_scheduled_question_reply_keeps_exact_authority(tmp_path: Path, monkeypatch) -> None:
    import json

    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import DecisionResponseBatch, QuestionResponse
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    async def model(messages, info):
        names = {tool.name for tool in info.function_tools}
        assert "ask_user_question" in names and "ask_user_question_async" not in names
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            yield "Question answered"
            return
        yield {
            0: DeltaToolCall(
                name="ask_user_question",
                json_args=json.dumps(
                    {
                        "questions": [
                            {
                                "question": "Which release?",
                                "header": "Release",
                                "options": [
                                    {"label": "Stable", "description": "Use the stable release"},
                                    {"label": "Preview", "description": "Use the preview release"},
                                ],
                            }
                        ]
                    }
                ),
                tool_call_id="release-question",
            )
        }

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        thread = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Release check",
                prompt="Ask which release to check",
                target=ExistingThread(thread_id=thread.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        claimed = await controller.run_now(schedule.schedule_id)
        assert claimed.receipt_id is not None
        assert (await app.wait_root_operation(claimed.receipt_id)).status is RootOperationStatus.suspended
        pending = await app.thread_decisions(thread_id=thread.thread_id)
        assert pending is not None and len(pending.requests) == 1
        resumed = await app.respond_decisions(
            thread_id=thread.thread_id,
            response=DecisionResponseBatch(
                expected_continuation_id=pending.continuation_id,
                responses=(QuestionResponse(request_id=pending.requests[0].request_id, response="Stable"),),
            ),
        )
        outcome = await app.wait_root_operation(resumed.receipt_id)
        assert outcome.status is RootOperationStatus.completed and outcome.schedule_origin == claimed.origin
        assert (
            await controller.repository.occurrence(schedule.schedule_id, claimed.occurrence_id)
        ).status == "succeeded"


async def test_bot_schedule_quietly_delivers_its_own_envelope(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness_ui.bot_models import BOT_THREAD_ID
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from anyio import fail_after
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from .test_bot import _write_configuration as write_bot_configuration
    from .test_bot import consumed, ready

    async def resolve(self, model_id, *, thread_id):
        async def model(messages, info):
            assert "Inspect schedule delivery" in str(messages)
            assert "Do not include this envelope" not in str(messages)
            assert "list_schedules" in {tool.name for tool in info.function_tools}
            yield {0: DeltaToolCall(name="finish_silently", json_args="{}", tool_call_id="quiet-schedule")}

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=write_bot_configuration(tmp_path), host_mode="webui"
    ) as app:
        await ready(app)
        before = await app._threads.bot_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Silent Bot check",
                prompt="Inspect schedule delivery",
                target=ExistingThread(thread_id=BOT_THREAD_ID),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        await app._store.bot_inbox.retain_schedule("occ_leftover", "Do not include this envelope")
        assert not await app._store.bot_inbox.pending()
        async with app._summary_hub.subscribe() as subscription:
            item = await controller.run_now(schedule.schedule_id)
            assert item.receipt_id is not None
            operation = await app.wait_root_operation(item.receipt_id)
            assert operation.status is RootOperationStatus.completed
            assert operation.outcome is not None and operation.outcome.execution.output is None
            assert (await consumed(app, item.occurrence_id)).state == "completed"
            # Read invalidations through a marker on the same summary stream.
            app._summary_hub.publish_nowait(kind="schedule", schedule_id="sentinel")
            with fail_after(5):
                async for event in subscription:
                    if event.schedule_id == "sentinel":
                        break
                    assert event.notice is None or event.notice.receipt_id != item.receipt_id
        occurrence = await controller.repository.occurrence(schedule.schedule_id, item.occurrence_id)
        assert occurrence.status == "quiet"
        after = await app._threads.bot_thread()
        assert after.touched_at == before.touched_at
        assert after.completion == before.completion and after.unread == before.unread
        assert (await controller.repository.summary()).unread_count == 0
        assert not await app._store.bot_inbox.pending()


async def test_acp_schedule_tool_scope_follows_each_root_admission(tmp_path: Path) -> None:
    import json

    from .acp_execution_support import _latest_reply_text, _ui_peer_config

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_ui_peer_config(tmp_path), host_mode="webui"
    ) as app:
        thread = await app.create_thread()
        controller = app.schedules()
        command = ScheduleCreate(
            name="Scheduled ACP work",
            prompt="probe-schedule-create",
            target=ExistingThread(thread_id=thread.thread_id),
            rule=IntervalRule(kind="interval", interval_seconds=3600),
        )
        first = await controller.create(command)
        second = await controller.create(command.model_copy(update={"name": "Other attached schedule"}))
        # Prewarm the root without granting any Schedule authority to the setup call.
        assert await app.acp_options(thread.thread_id)
        human = await app.submit_thread(thread_id=thread.thread_id, prompt="list-schedules")
        assert (await app.wait_root_operation(human.receipt_id)).status is RootOperationStatus.completed
        reply = json.loads(await _latest_reply_text(app, thread.thread_id))
        assert {item["schedule_id"] for item in reply["schedules"]["items"]} == {first.schedule_id, second.schedule_id}

        occurrence = await controller.run_now(first.schedule_id)
        assert occurrence.receipt_id is not None
        scheduled = await app.wait_root_operation(occurrence.receipt_id)
        assert scheduled.status is RootOperationStatus.completed and scheduled.schedule_origin == occurrence.origin
        reply = json.loads(await _latest_reply_text(app, thread.thread_id))
        assert [item["schedule_id"] for item in reply["schedules"]["items"]] == [first.schedule_id]
        assert reply["create"]["error_code"] == "schedule_mutation_disallowed_in_scheduled_run"

        automatic = await app._root_runs.submit_prompt(
            thread_id=thread.thread_id, prompt="echo-tools", ingress="system"
        )
        assert (await app.wait_root_operation(automatic.receipt_id)).status is RootOperationStatus.completed
        reply = json.loads(await _latest_reply_text(app, thread.thread_id))
        assert not ({"list_schedules", "create_schedule", "update_schedule", "delete_schedule"} & set(reply["tools"]))

        human = await app.submit_thread(thread_id=thread.thread_id, prompt="list-schedules")
        assert (await app.wait_root_operation(human.receipt_id)).status is RootOperationStatus.completed
        reply = json.loads(await _latest_reply_text(app, thread.thread_id))
        assert {item["schedule_id"] for item in reply["schedules"]["items"]} == {first.schedule_id, second.schedule_id}


@pytest.mark.real_acp_transport
async def test_acp_schedule_quiet_guidance_does_not_leak_to_human_prompt(tmp_path: Path) -> None:
    import json

    from .acp_execution_support import _latest_reply_text, _ui_peer_config

    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, "unique-session", f"steer-journal={journal}")
    # Use the same question mode for both admissions to keep the peer tool catalog resident.
    config.write_text(config.read_text() + "tools:\n  ask_user_question_mode: sync\n")
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Silent ACP check",
                prompt="quiet-scheduled-wake",
                target=ExistingThread(thread_id=thread.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )

        dispatched = await controller.run_now(schedule.schedule_id)
        assert dispatched.receipt_id is not None
        scheduled = await app.wait_root_operation(dispatched.receipt_id)
        assert scheduled.status is RootOperationStatus.completed
        assert scheduled.outcome is not None and scheduled.outcome.execution.output is None
        occurrence = await controller.repository.occurrence(schedule.schedule_id, dispatched.occurrence_id)
        assert occurrence.status == "quiet"

        human = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-tools")
        reply = await app.wait_root_operation(human.receipt_id)
        assert reply.status is RootOperationStatus.completed
        human_reply = json.loads(await _latest_reply_text(app, thread.thread_id))

        frames = [json.loads(line) for line in journal.read_text().splitlines()]
        assert [frame["kind"] for frame in frames if frame["kind"] in {"session/new", "session/resume"}] == [
            "session/new"
        ]
        first, second = [frame for frame in frames if frame["kind"] == "session/prompt"]
        assert first["sessionId"] == second["sessionId"] == human_reply["session"]
        assert "[FINISH_SILENTLY]" not in json.dumps(second["prompt"])


@pytest.mark.parametrize(
    ("wake", "scheduled", "inherits"),
    [
        ("worker-report", False, True),
        ("worker-report", True, False),
        ("worker-settlement", False, True),
        ("worker-settlement", True, False),
        ("peer-report", False, False),
        ("tool-completion", False, True),
        ("tool-completion", True, False),
        ("consumed-tool-completion", False, False),
        ("browser-handback", False, True),
        ("browser-handback", True, False),
        ("async-subagent", False, False),
    ],
)
async def test_schedule_authority_on_idle_wakeup(tmp_path: Path, monkeypatch, wake, scheduled, inherits) -> None:
    import json

    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from anyio import Event, fail_after
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from .test_tool_execution_retention import execution

    lead_id = ""
    waking = False
    lead_tools: list[set[str]] = []
    worker_tools: list[set[str]] = []
    worker_settled, wake_settled = Event(), Event()
    prior_receipts: set[str] = set()

    async def resolve(self, context, model_id):
        async def model(messages, info):
            tools = {tool.name for tool in info.function_tools}
            if context.deps.thread_id != lead_id:
                worker_tools.append(tools)
            elif waking:
                lead_tools.append(tools)
                if "create_schedule" in tools and not any(
                    isinstance(part, ToolReturnPart) for part in messages[-1].parts
                ):
                    yield {
                        0: DeltaToolCall(
                            name="create_schedule",
                            json_args=json.dumps(
                                {
                                    "name": "Follow up",
                                    "prompt": "Check again",
                                    "rule": {"kind": "once", "in_minutes": 15},
                                }
                            ),
                            tool_call_id="create-followup",
                        )
                    }
                    return
            yield "Done"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    with fail_after(15):
        async with open_harness_ui_app(
            settings, configuration_path=_write_configuration(tmp_path), host_mode="webui"
        ) as app:
            lead = await app.create_thread(coordinator=True)
            lead_id = lead.thread_id
            await app.set_auto_followup(lead_id, False)
            worker = await app.create_thread(coordinator_thread_id=lead_id)
            previous_settled = app._root_runs._on_settled
            assert previous_settled is not None

            async def on_settled(project_id, operation):
                await previous_settled(project_id, operation)
                if operation.receipt.thread_id == worker.thread_id:
                    worker_settled.set()
                if (
                    operation.receipt.thread_id == lead_id
                    and operation.receipt.receipt_id not in prior_receipts
                    and waking
                ):
                    wake_settled.set()

            monkeypatch.setattr(app._root_runs, "_on_settled", on_settled)
            human = await app.submit_thread(thread_id=lead_id, prompt="Coordinate")
            prior_receipts.add(human.receipt_id)
            assert (await app.wait_root_operation(human.receipt_id)).status is RootOperationStatus.completed
            if wake.startswith("worker-"):
                # Even direct human input to an owned worker cannot enable Schedule tools.
                worker_run = await app.submit_thread(thread_id=worker.thread_id, prompt="Carry out the task")
                assert (await app.wait_root_operation(worker_run.receipt_id)).status is RootOperationStatus.completed
                await worker_settled.wait()
                assert worker_tools

            schedules = app.schedules()
            if scheduled:
                origin = await schedules.create(
                    ScheduleCreate(
                        name="Scheduled check",
                        prompt="Check progress",
                        target=ExistingThread(thread_id=lead_id),
                        rule=IntervalRule(kind="interval", interval_seconds=3600),
                    )
                )
                submit_prompt = app._root_runs.submit_prompt

                async def request_inheritance_for_schedule(**kwargs):
                    if kwargs.get("schedule_origin") is not None:
                        kwargs["inherit_interactive_schedules"] = True
                    return await submit_prompt(**kwargs)

                # Exercise the guard while the previous human Run still has recorded eligibility.
                monkeypatch.setattr(app._root_runs, "submit_prompt", request_inheritance_for_schedule)
                occurrence = await schedules.run_now(origin.schedule_id)
                assert occurrence.receipt_id is not None
                prior_receipts.add(occurrence.receipt_id)
                result = await app.wait_root_operation(occurrence.receipt_id)
                assert result.status is RootOperationStatus.completed and result.schedule_origin == occurrence.origin

            waking = True
            if wake == "worker-settlement":
                await app.set_auto_followup(lead_id, True)
                run = await app.submit_thread(thread_id=worker.thread_id, prompt="Finish the follow-up")
                assert (await app.wait_root_operation(run.receipt_id)).status is RootOperationStatus.completed
            elif wake in {"worker-report", "peer-report"}:
                source = worker if wake == "worker-report" else await app.create_thread()
                delivery = await app._thread_tools.send_thread_message(
                    source_thread_id=source.thread_id, thread_id=lead_id, message="The task is done", kind="report"
                )
                assert delivery["ok"] and delivery["mode"] == "run"
            elif wake in {"tool-completion", "consumed-tool-completion"}:
                app._tool_executions.deliver = None  # Exercise this exact offer without the dispatcher's sweep.
                repo = app._store.tool_executions
                completed = execution(identity="exec-completed", thread_id=lead_id)
                await repo.save(completed)
                if wake == "consumed-tool-completion":
                    await repo.acknowledge_delivery(lead_id, completed.record.execution_id)
                accepted = await app._deliver_tool_completion(
                    lead_id, "Background tool completed", (completed.record.execution_id,)
                )
                if wake == "consumed-tool-completion":
                    assert accepted is False and not lead_tools
                    return
                assert accepted is True
            elif wake == "async-subagent":
                assert await app._deliver_subagent_input(lead_id, "Subagent completed", ())
            else:
                assert await app._deliver_browser_handback(lead_id, "Browser handed back", lambda: True)

            await wake_settled.wait()
            followup = await app._root_runs.latest(lead_id)
            assert followup is not None and followup.status is RootOperationStatus.completed
            assert followup.schedule_origin is None
            schedule_tools = {"create_schedule", "list_schedules", "update_schedule", "delete_schedule"}
            assert lead_tools and all(
                (tools & schedule_tools) == (schedule_tools if inherits else set()) for tools in lead_tools
            )
            assert all(schedule_tools.isdisjoint(tools) for tools in worker_tools)
            page = await schedules.repository.list(thread_id=lead_id)
            assert any(schedule.name == "Follow up" for schedule in page.items) is inherits


async def test_generated_retention_and_active_self_deletion(tmp_path: Path, monkeypatch) -> None:
    import json

    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.schedules.models import ScheduleError
    from anyio import Event, fail_after
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    requested, release = Event(), Event()
    deleting = False
    schedule_id = ""

    async def resolve(self, context, model_id):
        async def model(messages, info):
            if not deleting:
                yield "Run retained"
                return
            returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
            if not returns:
                yield {0: DeltaToolCall(name="list_schedules", json_args="{}", tool_call_id="self-list")}
                return
            if returns[-1].tool_name == "delete_schedule":
                assert returns[-1].content == {"schedule_id": schedule_id, "deletion_requested": True}
                requested.set()
                await release.wait()
                yield "Deleted the Schedule"
                return
            (definition,) = returns[-1].content["items"]
            assert definition["schedule_id"] == schedule_id
            yield {
                0: DeltaToolCall(
                    name="delete_schedule",
                    json_args=json.dumps({"schedule_id": schedule_id, "expected_version": definition["version"]}),
                    tool_call_id="self-delete",
                )
            }

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Generated retention",
                prompt="Run once for testing",
                target=NewThread(),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        schedule_id = schedule.schedule_id
        generated: list[str] = []
        for _ in range(2):
            occurrence = await controller.run_now(schedule_id)
            assert occurrence.receipt_id is not None and occurrence.thread_id is not None
            assert (await app.wait_root_operation(occurrence.receipt_id)).status is RootOperationStatus.completed
            generated.append(occurrence.thread_id)
        await controller._clean(schedule_id, limit=1)
        assert await app._store.threads.get(generated[0]) is None
        assert await app._store.threads.get(generated[1]) is not None
        deleting = True
        active = await controller.run_now(schedule_id)
        assert active.receipt_id is not None and active.thread_id is not None
        try:
            with fail_after(5):
                await requested.wait()
            tombstone = await controller.repository.get(schedule_id)
            assert tombstone.delete_requested_at is not None and tombstone.status == "completed"
            with pytest.raises(ScheduleError) as error:
                await controller.run_now(schedule_id)
            assert error.value.code == "schedule_not_found"
            await controller._clean(schedule_id)
            assert await app._store.threads.get(active.thread_id) is not None
        finally:
            release.set()
        assert (await app.wait_root_operation(active.receipt_id)).status is RootOperationStatus.completed
        await controller._clean(schedule_id)
        assert await app._store.threads.get(active.thread_id) is None
        assert await app._store.threads.get(generated[1]) is None
        with pytest.raises(ScheduleError) as error:
            await controller.repository.get(schedule_id)
        assert error.value.code == "schedule_not_found"


async def test_schedule_http_owner_and_worker_boundary(tmp_path: Path) -> None:
    from .app_test_support import asgi_app

    async with asgi_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (client, app):
        app._root_runs._executor._agents = _CompletedReconstructor()
        assert (await client.get("/api/schedules", headers={"Authorization": "Bearer rejected"})).status_code == 401
        coordinator = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=coordinator.thread_id)
        rule = {"kind": "interval", "interval_seconds": 3600}
        command = {
            "name": "Check progress",
            "prompt": "Review progress",
            "target": {"mode": "thread", "thread_id": worker.thread_id},
            "rule": rule,
        }
        preview = await client.post("/api/schedules/preview", json={"rule": rule})
        assert preview.status_code == 200 and len(preview.json()["fire_times"]) == 3
        denied = await client.post("/api/schedules", json=command)
        assert denied.json()["error"]["code"] == "schedule_target_ineligible"
        command["target"] = {"mode": "thread", "thread_id": coordinator.thread_id}
        created = await client.post("/api/schedules", json=command)
        assert created.status_code == 201
        schedule = created.json()
        path = f"/api/schedules/{schedule['schedule_id']}"
        conflict = await client.patch(path, json={"expected_version": schedule["version"] + 1, "status": "paused"})
        assert conflict.status_code == 409
        dispatched = await client.post(f"{path}/run-now")
        assert dispatched.status_code == 202
        claim = dispatched.json()
        assert claim["thread_id"] == coordinator.thread_id
        assert (await app.wait_root_operation(claim["receipt_id"])).status is RootOperationStatus.completed
        history = await client.get(f"{path}/occurrences")
        occurrence = history.json()["items"][0]
        assert occurrence["status"] == "succeeded"
        marked = await client.post(
            "/api/schedules/mark-read",
            json={"occurrences": [{"occurrence_id": occurrence["occurrence_id"], "revision": occurrence["revision"]}]},
        )
        assert marked.status_code == 204
        summary = await client.get("/api/schedules/summary")
        assert summary.json()["unread_count"] == 0
        assert (await client.delete(path)).status_code == 204
        assert await app._store.threads.get(coordinator.thread_id) is not None


async def test_agent_new_thread_resolves_cross_project_and_rechecks_policy(tmp_path: Path) -> None:
    from a13n_harness_ui.errors import HarnessUiError, ThreadError
    from a13n_harness_ui.schedules.controller import ScheduleActor
    from a13n_harness_ui.share_models import ShareCreate

    root = _write_configuration(tmp_path, allow_agent_creation=True)
    other_root = tmp_path / "other-workspace"
    other_root.mkdir()
    (root.parent / "projects" / "other.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-other\nname: Other\nroots:\n  - path: {other_root}\n'
    )
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        coordinator = await app.create_thread(coordinator=True)
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Cross-project report",
                prompt="Summarize the other project",
                target=NewThread(project_id="project-other"),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
                max_runs=5,
            ),
            actor=ScheduleActor(coordinator.thread_id, coordinator.configuration.project_id),
        )
        assert schedule.target == NewThread(
            project_id="project-other", agent_id="agent-assistant", model_id="model-primary"
        )
        claim = await controller.run_now(schedule.schedule_id)
        assert claim.receipt_id is not None and claim.thread_id is not None
        assert (await app.wait_root_operation(claim.receipt_id)).status is RootOperationStatus.completed
        detail = (await app.get_thread(thread_id=claim.thread_id)).thread
        assert detail.hidden and detail.role == "ordinary" and detail.coordinator_thread_id is None
        assert detail.configuration.project_id == "project-other"
        assert claim.thread_id not in {item.thread_id for item in (await app.list_threads()).threads}
        assert not (await app.list_threads(query="Cross-project report")).threads
        assert not (await app.list_threads(unread=True)).threads
        share = await app.sharing.create(ShareCreate(scope="project", target_id="project-other"))
        with pytest.raises(HarnessUiError) as error:
            await app.sharing.thread(share.grant.share_id, claim.thread_id)
        assert error.value.code == "share_unavailable"
        with pytest.raises(ThreadError) as note_error:
            await app._store.bot_notes.read(caller=claim.thread_id, thread_id=claim.thread_id)
        assert note_error.value.code == "bot_note_target_invalid"
        with pytest.raises(ThreadError) as deletion_error:
            await app.delete_thread(thread_id=claim.thread_id, expected_version=detail.metadata_version)
        assert deletion_error.value.code == "schedule_thread_owned"
        root.write_text(
            root.read_text().replace(
                "agent_creation: {allowed_models: [model-primary], default_model: model-primary}",
                "agent_creation: {allowed_models: []}",
            )
        )
        assert await app.reload_configuration() is not None
        rejected = await controller.run_now(schedule.schedule_id)
        assert rejected.status == "failed" and rejected.reason == "target_invalid"
        assert rejected.error_code == "creation_model_not_allowed" and rejected.thread_id is None
        assert (await controller.repository.get(schedule.schedule_id)).status == "paused"


async def test_once_manual_does_not_consume_automatic_slot_even_when_timer_overlaps(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    from a13n_harness_ui.schedules.models import ScheduleError
    from a13n_harness_ui.schedules.rules import OnceRule, preview

    start = datetime(2030, 1, 1, tzinfo=UTC)
    due = start + timedelta(minutes=30)
    rule = OnceRule(kind="once", run_at=due)
    assert preview(rule, now=start) == (rule, (due,))
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        repository = app._store.schedules
        thread = await app.create_thread()
        schedule = await repository.save(
            ScheduleCreate(
                name="One check", prompt="Check", target=ExistingThread(thread_id=thread.thread_id), rule=rule
            ),
            now=start,
            created_via="webui",
        )
        _, manual = await repository.claim_manual(schedule.schedule_id, start)
        assert manual.trigger == "manual"
        unchanged = await repository.get(schedule.schedule_id)
        assert unchanged.status == "enabled" and unchanged.next_at == due and unchanged.run_count == 0
        automatic = await repository.claim_timer(unchanged, due)
        assert automatic is not None and automatic.trigger == "timer"
        assert automatic.status == "skipped" and automatic.reason == "overlap" and automatic.finished_at == due
        completed = await repository.get(schedule.schedule_id)
        assert (completed.status, completed.reason, completed.next_at, completed.run_count) == (
            "completed",
            "once_elapsed",
            None,
            0,
        )
        with pytest.raises(ScheduleError) as error:
            await repository.claim_manual(schedule.schedule_id, due)
        assert error.value.code == "schedule_busy"


@pytest.mark.parametrize("generated", [False, True])
async def test_target_mode_immutable_in_repository(tmp_path: Path, generated: bool) -> None:
    from datetime import UTC, datetime

    from a13n_harness_ui.schedules.models import ScheduleError, ScheduleUpdate

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        thread = await app.create_thread(title="Release reliability")
        controller = app.schedules()
        existing = ExistingThread(thread_id=thread.thread_id)
        command = ScheduleCreate(
            name="Immutable target",
            prompt="Check the release",
            target=NewThread() if generated else existing,
            rule=IntervalRule(kind="interval", interval_seconds=3600),
        )
        saved = await controller.create(command)
        replacement = existing if generated else NewThread()
        with pytest.raises(ScheduleError) as service_error:
            await controller.update(
                saved.schedule_id, ScheduleUpdate(expected_version=saved.version, target=replacement)
            )
        assert service_error.value.code == "schedule_target_mode_immutable"
        with pytest.raises(ScheduleError) as store_error:
            await controller.repository.save(
                command.model_copy(update={"target": replacement}),
                now=datetime.now(UTC),
                schedule_id=saved.schedule_id,
                expected_version=saved.version,
            )
        assert store_error.value.code == "schedule_target_mode_immutable"
        (listed,) = (await controller.repository.list()).items
        assert listed.target.mode == command.target.mode
        assert listed.thread_title == (None if generated else "Release reliability")


def _approval_agent(model, tool):
    from pydantic_ai import Tool
    from pydantic_ai.capabilities import Capability

    from .test_app import _reconstructed

    class ApprovalAgent:
        def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
            capability = Capability(id="schedule-regression-approval", tools=[Tool(tool, requires_approval=True)])
            return _reconstructed(model, (*root_capabilities, capability))

    return ApprovalAgent()


@pytest.mark.parametrize("generated", [False, True])
async def test_delete_requires_stop_and_closes_exact_suspended_schedule(tmp_path: Path, generated: bool) -> None:
    from a13n_harness_ui.schedules.models import ScheduleError
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall

    from .app_test_support import asgi_app

    async def change() -> str:
        pytest.fail("Deletion must not execute the pending tool")

    async def model(messages, info):
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            yield "The conversation can continue"
        else:
            yield {0: DeltaToolCall(name="change", json_args="{}", tool_call_id="call_delete_pending")}

    async with asgi_app(tmp_path, configuration_path=_write_configuration(tmp_path)) as (client, app):
        app._root_runs._executor._agents = _approval_agent(model, change)
        chat = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Wait for approval",
                prompt="Request a tool approval",
                target=NewThread() if generated else ExistingThread(thread_id=chat.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        occurrence = await controller.run_now(schedule.schedule_id)
        assert occurrence.receipt_id and occurrence.thread_id
        assert (await app.wait_root_operation(occurrence.receipt_id)).status is RootOperationStatus.suspended
        assert await app.thread_decisions(thread_id=occurrence.thread_id)
        url = f"/api/schedules/{schedule.schedule_id}"
        blocked = await client.delete(url)
        assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "schedule_active"
        assert (await controller.repository.get(schedule.schedule_id)).delete_requested_at is None
        stopped = await client.delete(url, params={"stop_active": "true"})
        assert stopped.status_code == 204, stopped.text
        with pytest.raises(ScheduleError) as missing:
            await controller.repository.get(schedule.schedule_id)
        assert missing.value.code == "schedule_not_found"
        assert await app._store.threads.get(chat.thread_id) is not None
        target = await app._store.threads.get(occurrence.thread_id)
        if generated:
            assert target is None
        else:
            assert target is not None
            assert await app.thread_decisions(thread_id=occurrence.thread_id) is None
            next_run = await app.submit_thread(thread_id=occurrence.thread_id, prompt="Continue the discussion")
            assert (await app.wait_root_operation(next_run.receipt_id)).status is RootOperationStatus.completed


@pytest.mark.parametrize("human_input", [False, True])
async def test_bot_approval_resume_keeps_original_schedule_authority(tmp_path: Path, human_input: bool) -> None:
    from a13n_harness_ui.bot_models import BOT_THREAD_ID
    from a13n_harness_ui.surfaces import ApprovalDecision, ThreadDeferredResponse
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall

    from .test_bot import _write_configuration as write_bot_configuration

    effects: list[str] = []
    ads: list[bool] = []

    async def change() -> str:
        effects.append("changed once")
        return effects[-1]

    async def model(messages, info):
        ads.append("list_schedules" in {tool.name for tool in info.function_tools})
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            yield "Done"
        else:
            yield {0: DeltaToolCall(name="change", json_args="{}", tool_call_id="call_bot_approval")}

    root = write_bot_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        await app._threads.bot_thread()
        app._root_runs._executor._agents = _approval_agent(model, change)
        receipt = await app._root_runs.submit_prompt(
            thread_id=BOT_THREAD_ID,
            prompt="Make one approved change",
            human_input=human_input,
            bot_input=True,
            ingress=None if human_input else "connector",
        )
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.suspended
        detail = await app.get_thread(BOT_THREAD_ID)
        assert detail.continuation_id is not None

    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        app._root_runs._executor._agents = _approval_agent(model, change)
        resumed = await app.respond_thread(
            thread_id=BOT_THREAD_ID,
            response=ThreadDeferredResponse(
                expected_continuation_id=detail.continuation_id,
                responses=(ApprovalDecision(request_id="call_bot_approval", approved=True),),
            ),
        )
        assert (await app.wait_root_operation(resumed.receipt_id)).status is RootOperationStatus.completed
    assert effects == ["changed once"]
    assert ads == [human_input, human_input]


@pytest.mark.parametrize("delete_before_steer", [False, True])
async def test_busy_bot_steer_settles_schedule_without_taking_receipt(
    tmp_path: Path, monkeypatch, delete_before_steer: bool
) -> None:
    from datetime import timedelta

    from a13n_harness_ui.bot_models import BOT_THREAD_ID
    from anyio import Event, create_task_group, fail_after

    from .test_app import _reconstructed
    from .test_bot import _write_configuration as write_bot_configuration

    running, finish = Event(), Event()
    seen: list[str] = []

    async def model(messages, info):
        seen.append(str(messages))
        if len(seen) == 1:
            running.set()
            await finish.wait()
        yield "Run complete"

    class Reconstructor:
        def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
            return _reconstructed(model, root_capabilities)

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=write_bot_configuration(tmp_path), host_mode="webui"
    ) as app:
        await app._threads.bot_thread()
        app._root_runs._executor._agents = Reconstructor()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Bot progress",
                prompt="Inspect release progress",
                target=ExistingThread(thread_id=BOT_THREAD_ID),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
                max_runs=1,
            )
        )
        receipt = await app._root_runs.submit_prompt(
            thread_id=BOT_THREAD_ID, prompt="Review the plan", human_input=True
        )
        try:
            with fail_after(5):
                await running.wait()
            assert schedule.next_at is not None
            due = schedule.next_at + timedelta(seconds=1)
            if delete_before_steer:
                delivering = Event()
                original_deliver = app._bot.deliver_schedule

                async def observe_delivery(*args, **kwargs):
                    delivering.set()
                    await original_deliver(*args, **kwargs)

                monkeypatch.setattr(app._bot, "deliver_schedule", observe_delivery)
                async with create_task_group() as group:
                    async with app._bot._lock:
                        group.start_soon(controller.sweep, due)
                        with fail_after(5):
                            await delivering.wait()
                        await controller.delete(schedule.schedule_id, stop_active=True)
            else:
                await controller.sweep(due)
                (occurrence,) = (await controller.repository.history(schedule.schedule_id)).items
                assert (occurrence.status, occurrence.reason, occurrence.receipt_id) == ("succeeded", "steered", None)
                assert occurrence.thread_id == BOT_THREAD_ID
                saved = await controller.repository.get(schedule.schedule_id)
                assert saved.status == "completed" and saved.run_count == 1
            active = await app.active_root_operation(BOT_THREAD_ID)
            assert active is not None and active.receipt == receipt and active.schedule_origin is None
        finally:
            finish.set()
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert any("Inspect release progress" in request for request in seen[1:]) is not delete_before_steer


async def test_sweep_reconciles_transient_settlement_failure_without_replay(tmp_path: Path, monkeypatch) -> None:
    from datetime import UTC, datetime

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        chat = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Recover outcome",
                prompt="Check the release",
                target=ExistingThread(thread_id=chat.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        settle = controller.repository.settle
        fail = True

        async def transient(*args, **kwargs):
            if fail:
                raise OSError("Injected settlement write failure")
            return await settle(*args, **kwargs)

        monkeypatch.setattr(controller.repository, "settle", transient)
        occurrence = await controller.run_now(schedule.schedule_id)
        assert occurrence.receipt_id is not None
        operation = await app.wait_root_operation(occurrence.receipt_id)
        assert operation.status is RootOperationStatus.completed
        assert (
            await controller.repository.occurrence(schedule.schedule_id, occurrence.occurrence_id)
        ).status == "running"
        fail = False
        await controller.sweep(datetime.now(UTC))
        (recovered,) = (await controller.repository.history(schedule.schedule_id)).items
        assert recovered.status == "succeeded" and recovered.receipt_id == occurrence.receipt_id
        assert recovered.reason == "recovered"
        await controller.sweep(datetime.now(UTC))
        assert (await controller.repository.history(schedule.schedule_id)).items == (recovered,)


@pytest.mark.parametrize("stop", [False, True])
async def test_recovery_and_stop_of_live_schedule_resume_in_another_app(tmp_path: Path, stop: bool) -> None:
    from datetime import UTC, datetime

    from a13n_harness_ui.surfaces import ApprovalDecision, ThreadDeferredResponse
    from anyio import Event, fail_after
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall

    started, finish = Event(), Event()

    async def change() -> str:
        started.set()
        await finish.wait()
        return "Changed"

    async def model(messages, info):
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            yield "Done"
        else:
            yield {0: DeltaToolCall(name="change", json_args="{}", tool_call_id="call_shared_receipt")}

    root = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as owner:
        owner._root_runs._executor._agents = _approval_agent(model, change)
        chat = await owner.create_thread()
        controller = owner.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Check shared receipt",
                prompt="Make one approved change",
                target=ExistingThread(thread_id=chat.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        first = await controller.run_now(schedule.schedule_id)
        assert first.receipt_id is not None
        assert (await owner.wait_root_operation(first.receipt_id)).status is RootOperationStatus.suspended
        suspended = await controller.repository.occurrence(schedule.schedule_id, first.occurrence_id)
        assert suspended.continuation_digest is not None
        async with open_harness_ui_app(settings, configuration_path=root) as other:
            other._root_runs._executor._agents = _approval_agent(model, change)
            resumed = await other.respond_thread(
                thread_id=chat.thread_id,
                response=ThreadDeferredResponse(
                    expected_continuation_id=suspended.continuation_digest,
                    responses=(ApprovalDecision(request_id="call_shared_receipt", approved=True),),
                ),
            )
            try:
                with fail_after(5):
                    await started.wait()
                assert await owner.active_root_operation(chat.thread_id) is None
                await controller.sweep(datetime.now(UTC))
                running = await controller.repository.occurrence(schedule.schedule_id, first.occurrence_id)
                assert running.status == "running" and running.receipt_id == resumed.receipt_id
                if stop:
                    # Only the App that owns the resumed receipt can perform the cancellation.
                    await controller.delete(schedule.schedule_id, stop_active=True)
                    with fail_after(5):
                        assert (
                            await other.wait_root_operation(resumed.receipt_id)
                        ).status is RootOperationStatus.cancelled
                    assert await owner._store.threads.get(chat.thread_id) is not None
            finally:
                finish.set()
            if not stop:
                assert (await other.wait_root_operation(resumed.receipt_id)).status is RootOperationStatus.completed
        if not stop:
            assert (
                await controller.repository.occurrence(schedule.schedule_id, first.occurrence_id)
            ).status == "succeeded"


async def test_recovery_preserves_decision_selected_before_terminal_receipt_write(tmp_path: Path, monkeypatch) -> None:
    from datetime import UTC, datetime

    from a13n_harness_ui.surfaces import ApprovalDecision, ThreadDeferredResponse
    from anyio import fail_after, sleep
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall

    async def change() -> str:
        return "Changed"

    async def model(messages, info):
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            yield "Done"
        else:
            yield {0: DeltaToolCall(name="change", json_args="{}", tool_call_id="call_saved_decision")}

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        app._root_runs._executor._agents = _approval_agent(model, change)
        chat = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Recover saved decision",
                prompt="Make one approved change",
                target=ExistingThread(thread_id=chat.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        persist = app._root_runs._persist_execution

        async def fail_terminal(operation):
            if operation.status is RootOperationStatus.suspended:
                raise OSError("Injected terminal receipt write failure")
            return await persist(operation)

        monkeypatch.setattr(app._root_runs, "_persist_execution", fail_terminal)
        first = await controller.run_now(schedule.schedule_id)
        assert first.receipt_id is not None
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.failed
        saved = await app._store.threads.get(chat.thread_id)
        assert saved is not None and saved.last_execution is not None and saved.last_execution.status == "running"
        assert saved.continuation is not None
        with fail_after(5):
            while True:
                await controller.sweep(datetime.now(UTC))
                recovered = await controller.repository.occurrence(schedule.schedule_id, first.occurrence_id)
                if recovered.status != "running":
                    break
                await sleep(0.025)
        assert recovered.status == "suspended" and recovered.continuation_digest == saved.continuation.logical_digest
        resumed = await app.respond_thread(
            thread_id=chat.thread_id,
            response=ThreadDeferredResponse(
                expected_continuation_id=recovered.continuation_digest,
                responses=(ApprovalDecision(request_id="call_saved_decision", approved=True),),
            ),
        )
        assert (await app.wait_root_operation(resumed.receipt_id)).status is RootOperationStatus.completed
        finished = await controller.repository.occurrence(schedule.schedule_id, first.occurrence_id)
        assert finished.status == "succeeded" and finished.receipt_id == resumed.receipt_id


async def test_graceful_restart_adopts_exact_scheduled_receipt(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness_ui.storage import open_local_store
    from anyio import Event, create_task_group, fail_after, sleep
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

    from .test_restart_recovery import install_model, release_during_shutdown, wait_for_recovered_completion

    started, release = Event(), Event()
    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await release.wait()
            return ModelResponse(parts=[ToolCallPart("store", {"key": "ready", "value": True})])
        return ModelResponse(parts=[TextPart("Schedule finished after restart")])

    install_model(monkeypatch, model)
    root = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with (
        create_task_group() as group,
        open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app,
    ):
        chat = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Continue on restart",
                prompt="Check the release",
                target=ExistingThread(thread_id=chat.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        first = await controller.run_now(schedule.schedule_id)
        assert first.receipt_id is not None
        with fail_after(5):
            await started.wait()
        group.start_soon(release_during_shutdown, app, release, first.receipt_id)
    async with open_local_store(settings.storage) as store:
        batch = await store.restarts.get()
        assert batch is not None and batch.state == "ready" and batch.items[0].cause == "graceful"
        saved = await store.threads.get(chat.thread_id)
        assert saved is not None and saved.last_execution is not None and saved.last_execution.status == "cancelled"
        pending = await store.schedules.occurrence(schedule.schedule_id, first.occurrence_id)
        assert pending.status == "running" and pending.receipt_id == first.receipt_id
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        await wait_for_recovered_completion(app, chat.thread_id)
        report = await app._store.restarts.get()
        assert report is not None and report.results[0].state == "restored"
        with fail_after(5):
            while True:
                (finished,) = (await app.schedules().repository.history(schedule.schedule_id)).items
                if finished.finished_at is not None:
                    break
                await sleep(0.025)
        assert finished.status == "succeeded" and finished.receipt_id != first.receipt_id
        saved = await app._store.threads.get(chat.thread_id)
        assert saved is not None and saved.last_execution is not None
        assert saved.last_execution.execution_id == finished.receipt_id
        assert saved.last_execution.schedule_origin == first.origin
        assert calls == 2


_SCHEDULE_CALLS = {"list_schedules", "create_schedule", "update_schedule", "delete_schedule", "inspect_schedule_runs"}
_SCHEDULE_DENIED = "schedule_mutation_disallowed_in_scheduled_run"


def _schedule_tools(controller, thread, *, origin=None, spill=None):
    from types import SimpleNamespace

    from a13n_harness_ui.schedules.capability import ScheduleCapability
    from a13n_harness_ui.schedules.controller import ScheduleActor

    actor = ScheduleActor(thread.thread_id, thread.configuration.project_id, origin)
    tools = ScheduleCapability(controller, actor).get_toolset().tools
    ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=thread.thread_id, _spill_tool_result=spill))

    async def call(tool_name, **arguments):
        schema = tools[tool_name].function_schema
        return await schema.call(schema.validator.validate_python(arguments), ctx)

    return call


async def test_interactive_schedule_targets_include_other_roots_and_bot(tmp_path: Path) -> None:
    from a13n_harness_ui.bot_models import BOT_THREAD_ID
    from a13n_harness_ui.surfaces import ThreadMetadataMutation, ThreadMetadataPatch

    root = _write_configuration(tmp_path, allow_agent_creation=True)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        source = await app.create_thread()
        other = await app.create_thread()
        coordinator = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=coordinator.thread_id)
        archived = await app.create_thread()
        await app.update_thread_metadata(
            thread_id=archived.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=archived.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        live = await app._threads.live_thread(configuration_root=root.parent)
        memory = await app._threads.memory_thread(scope="global", project_id=None, model_id="model-primary")
        app_chat = await app.create_thread(app_id="fixture")
        hidden = await app.create_thread(hidden=True)
        record = await app._threads.get(source.thread_id)
        generated = await app._threads._create(
            configuration=record.configuration,
            title="Generated",
            hidden=True,
            schedule_id="sch_fixture",
            schedule_occurrence_id="occ_fixture",
        )
        child = await app._store.threads.create(
            thread_id="thread_" + "a" * 32,
            configuration=record.configuration.model_copy(
                update={"working_directory_mode": "custom", "local_roots": (str(tmp_path),)}
            ),
            initial_state=record.initial_state,
            parent_thread_id=source.thread_id,
        )
        call = _schedule_tools(app.schedules(), source)
        command = {"name": "Check", "prompt": "Summarize", "rule": {"kind": "once", "in_minutes": 60}}
        for target, thread_id in (
            ("self", source.thread_id),
            (other.thread_id, other.thread_id),
            (coordinator.thread_id, coordinator.thread_id),
            (BOT_THREAD_ID, BOT_THREAD_ID),
        ):
            result = await call("create_schedule", **command, target=target)
            assert result["target"] == {"mode": "thread", "thread_id": thread_id}
        new = await call("create_schedule", **command, target="new")
        assert new["target"] == {
            "mode": "new_thread",
            "project_id": "project-main",
            "agent_id": "agent-assistant",
            "model_id": "model-primary",
        }
        for target in (worker, live, memory, app_chat, child, generated, hidden):
            assert (await call("create_schedule", **command, target=target.thread_id))[
                "error_code"
            ] == "schedule_target_ineligible"
        assert (await call("create_schedule", **command, target=archived.thread_id))["error_code"] == "target_archived"
        assert (await call("create_schedule", **command, target="thread_missing"))[
            "error_code"
        ] == "schedule_target_ineligible"
        for override in ({"project_id": None}, {"agent_id": "agent-assistant"}, {"model_id": "model-primary"}):
            assert (await call("create_schedule", **command, target=other.thread_id, **override))[
                "error_code"
            ] == "schedule_target_ineligible"
        assert len((await call("list_schedules"))["items"]) == 5


async def test_schedule_list_is_paginated_filtered_disclosed_and_occurrence_scoped(tmp_path: Path) -> None:
    import json

    from a13n_harness.toolsets.output import tool_output_size
    from a13n_harness_ui.schedules.models import ScheduleUpdate
    from a13n_harness_ui.thread_service import RootThreadDefaults

    root = _write_configuration(tmp_path)
    (root.parent / "projects" / "other.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-other\nname: Other\nroots:\n  - path: {tmp_path}\n'
    )
    files = {}

    async def spill(data: bytes, *, suffix: str):
        files["/schedules.json"] = data
        return {"alias": "fixture", "path": "/schedules.json"}

    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        source = await app.create_thread()
        target = await app.create_thread(defaults=RootThreadDefaults(project_id="project-other"))
        controller = app.schedules()
        call = _schedule_tools(controller, source, spill=spill)
        command = ScheduleCreate(
            name="Attached elsewhere",
            prompt="Small",
            target=ExistingThread(thread_id=target.thread_id),
            rule=IntervalRule(kind="interval", interval_seconds=3600),
        )
        attached = await controller.create(command)
        generated = await controller.create(
            command.model_copy(
                update={
                    "name": "Generated elsewhere",
                    "target": NewThread(project_id="project-other"),
                    "status": "paused",
                }
            )
        )
        large = await controller.create(command.model_copy(update={"name": "Large", "prompt": "x" * 65_536}))
        page = await call("list_schedules", limit=1)
        assert page["next_cursor"] and tool_output_size(page) <= 12_000
        assert not page["items"]
        assert json.loads(files[page["disclosure"]["output_file"]["path"]])["items"][0]["prompt"] == large.prompt
        older = await call("list_schedules", limit=2, cursor=page["next_cursor"])
        assert [item["schedule_id"] for item in older["items"]] == [generated.schedule_id, attached.schedule_id]
        assert older["next_cursor"] is None
        await controller.update(large.schedule_id, ScheduleUpdate(expected_version=large.version, prompt="Short"))
        for filters, expected in (
            ({"status": "paused"}, [generated.schedule_id]),
            ({"thread_id": target.thread_id}, [large.schedule_id, attached.schedule_id]),
            ({"project_id": "project-other"}, [large.schedule_id, generated.schedule_id, attached.schedule_id]),
            ({"project_id": "project-main"}, []),
            (
                {"project_id": "project-other", "status": "enabled", "thread_id": target.thread_id},
                [large.schedule_id, attached.schedule_id],
            ),
        ):
            items = (await call("list_schedules", **filters))["items"]
            assert [item["schedule_id"] for item in items] == expected

        app._root_runs._executor._agents = _CompletedReconstructor()
        occurrence = await controller.run_now(attached.schedule_id)
        assert (await app.wait_root_operation(occurrence.receipt_id)).status is RootOperationStatus.completed
        scheduled = _schedule_tools(controller, target, origin=occurrence.origin)
        page = await scheduled("list_schedules")
        assert [item["schedule_id"] for item in page["items"]] == [attached.schedule_id]
        assert page["next_cursor"] is None
        for filter_ in (
            {"status": "enabled"},
            {"thread_id": target.thread_id},
            {"project_id": "project-other"},
            {"cursor": "next"},
        ):
            assert (await scheduled("list_schedules", **filter_))["error_code"] == _SCHEDULE_DENIED
        assert (
            await scheduled(
                "update_schedule", schedule_id=large.schedule_id, expected_version=large.version, state="paused"
            )
        )["error_code"] == _SCHEDULE_DENIED
        assert (
            await scheduled(
                "update_schedule",
                schedule_id=attached.schedule_id,
                expected_version=attached.version,
                state="paused",
                name="Rejected",
            )
        )["error_code"] == _SCHEDULE_DENIED
        own = await scheduled(
            "update_schedule", schedule_id=attached.schedule_id, expected_version=attached.version, state="paused"
        )
        assert own["status"] == "paused"
        assert (await scheduled("inspect_schedule_runs", schedule_id=attached.schedule_id))[
            "error_code"
        ] == _SCHEDULE_DENIED
        for other_id in (large.schedule_id, "sch_missing"):
            assert (await scheduled("delete_schedule", schedule_id=other_id, expected_version=1))[
                "error_code"
            ] == _SCHEDULE_DENIED


async def test_interactive_schedule_edit_and_delete_across_projects(tmp_path: Path) -> None:
    from a13n_harness_ui.schedules.controller import ScheduleActor
    from a13n_harness_ui.schedules.models import ScheduleError
    from a13n_harness_ui.thread_service import RootThreadDefaults

    root = _write_configuration(tmp_path, allow_agent_creation=True)
    (root.parent / "projects" / "other.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-other\nname: Other\nroots:\n  - path: {tmp_path}\n'
    )
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        source = await app.create_thread(defaults=RootThreadDefaults(project_id="project-other"))
        target = await app.create_thread()
        controller = app.schedules()
        call = _schedule_tools(controller, source)
        command = ScheduleCreate(
            name="Other Project",
            prompt="Work",
            target=ExistingThread(thread_id=target.thread_id),
            rule=IntervalRule(kind="interval", interval_seconds=3600),
        )
        definition = await controller.create(command)
        paused = await call(
            "update_schedule", schedule_id=definition.schedule_id, expected_version=definition.version, state="paused"
        )
        assert paused["status"] == "paused" and paused["max_runs"] is None
        for edit in ({"state": "enabled"}, {"name": "Edited"}):
            denied = await call(
                "update_schedule", schedule_id=definition.schedule_id, expected_version=paused["version"], **edit
            )
            assert denied["error_code"] == "schedule_interval_bound_required"
        edited = await call(
            "update_schedule",
            schedule_id=definition.schedule_id,
            expected_version=paused["version"],
            state="enabled",
            max_runs=1,
        )
        assert edited["status"] == "enabled" and edited["target"] == paused["target"]
        stale = await call("delete_schedule", schedule_id=definition.schedule_id, expected_version=paused["version"])
        assert stale["error_code"] == "schedule_version_conflict"
        assert (await controller.repository.get(definition.schedule_id)).delete_requested_at is None
        with pytest.raises(ScheduleError) as denied:
            await controller.delete(
                definition.schedule_id,
                expected_version=edited["version"],
                stop_active=True,
                actor=ScheduleActor(source.thread_id, source.configuration.project_id),
            )
        assert denied.value.code == "schedule_stop_not_allowed"
        assert (await call("delete_schedule", schedule_id=definition.schedule_id, expected_version=edited["version"]))[
            "deletion_requested"
        ]
        assert await app._store.threads.get(target.thread_id) is not None
        with pytest.raises(ScheduleError) as missing:
            await controller.repository.get(definition.schedule_id)
        assert missing.value.code == "schedule_not_found"

        generated = await controller.create(
            command.model_copy(update={"target": NewThread(project_id="project-main"), "max_runs": 5})
        )
        updated = await call(
            "update_schedule", schedule_id=generated.schedule_id, expected_version=generated.version, name="Renamed"
        )
        assert updated["created_via"] == "webui" and updated["target"]["project_id"] == "project-main"
        root.write_text(
            root.read_text().replace(
                "agent_creation: {allowed_models: [model-primary], default_model: model-primary}",
                "agent_creation: {allowed_models: []}",
            )
        )
        assert await app.reload_configuration() is not None
        denied = await call(
            "update_schedule", schedule_id=generated.schedule_id, expected_version=updated["version"], name="Blocked"
        )
        assert denied["error_code"] == "creation_model_not_allowed"
        paused = await call(
            "update_schedule", schedule_id=generated.schedule_id, expected_version=updated["version"], state="paused"
        )
        assert paused["status"] == "paused" and paused["created_via"] == "webui"
        denied = await call(
            "update_schedule", schedule_id=generated.schedule_id, expected_version=paused["version"], state="enabled"
        )
        assert denied["error_code"] == "creation_model_not_allowed"
        assert (await controller.repository.get(generated.schedule_id)).status == "paused"


async def test_schedule_run_inspection_projects_saved_history_without_marking_read(tmp_path: Path, monkeypatch) -> None:
    import json
    from datetime import timedelta

    from a13n_harness.toolsets.output import tool_output_size
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic import ValidationError
    from pydantic_ai.models.function import FunctionModel

    calls = []
    files = {}
    reply = "Follow-up result " * 6_000

    async def spill(data: bytes, *, suffix: str):
        files["/run-history.json"] = data
        return {"alias": "fixture", "path": "/run-history.json"}

    async def model(messages, info):
        calls.append({tool.name for tool in info.function_tools})
        yield reply if len(calls) == 3 else "Scheduled result"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        source = await app.create_thread()
        controller = app.schedules()
        call = _schedule_tools(controller, source, spill=spill)
        command = ScheduleCreate(
            name="Retained projection",
            prompt="Check",
            target=NewThread(),
            rule=IntervalRule(kind="interval", interval_seconds=3600),
        )
        definition = await controller.create(command)
        first = await controller.run_now(definition.schedule_id)
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        latest = await controller.run_now(definition.schedule_id)
        assert (await app.wait_root_operation(latest.receipt_id)).status is RootOperationStatus.completed
        assert _SCHEDULE_CALLS <= calls[0] and _SCHEDULE_CALLS <= calls[1]

        followup = await app.submit_thread(thread_id=latest.thread_id, prompt="Follow-up from operator")
        assert (await app.wait_root_operation(followup.receipt_id)).status is RootOperationStatus.completed
        assert not (_SCHEDULE_CALLS & calls[2])
        generated = await app._threads.get(latest.thread_id)
        no_authority = _schedule_tools(controller, generated)
        assert (await no_authority("list_schedules"))["error_code"] == "schedule_target_ineligible"

        page = await call("inspect_schedule_runs", schedule_id=definition.schedule_id, limit=1)
        assert [item["occurrence_id"] for item in page["items"]] == [latest.occurrence_id]
        assert page["next_cursor"] is not None
        tail = await call("inspect_schedule_runs", schedule_id=definition.schedule_id, cursor=page["next_cursor"])
        assert [item["occurrence_id"] for item in tail["items"]] == [first.occurrence_id]
        assert tail["next_cursor"] is None
        for invalid in ({"limit": 0}, {"limit": 101}):
            with pytest.raises(ValidationError):
                await call("inspect_schedule_runs", schedule_id=definition.schedule_id, **invalid)
            with pytest.raises(ValidationError):
                await call("list_schedules", **invalid)
        with pytest.raises(ValidationError):
            await call("list_schedules", cursor="x" * 181)
        assert (await call("inspect_schedule_runs", schedule_id=definition.schedule_id, cursor="x" * 181))[
            "error_code"
        ] == "schedule_invalid_cursor"

        detail = await call(
            "inspect_schedule_runs", schedule_id=definition.schedule_id, occurrence_id=latest.occurrence_id, limit=1
        )
        assert detail["thread_id"] == latest.thread_id and detail["transcript_unavailable_reason"] is None
        cursor = detail["transcript"]["next_cursor"]
        assert cursor and len(cursor) > 180
        assert tool_output_size(detail) <= 12_000 and not detail["disclosure"]["content_complete"]
        saved = files[detail["disclosure"]["output_file"]["path"]]
        assert reply[:10_000] in saved.decode()
        older = await call(
            "inspect_schedule_runs",
            schedule_id=definition.schedule_id,
            occurrence_id=latest.occurrence_id,
            cursor=cursor,
        )
        assert "Follow-up from operator" in json.dumps(older["transcript"])
        wrong_thread = await call(
            "inspect_schedule_runs",
            schedule_id=definition.schedule_id,
            occurrence_id=first.occurrence_id,
            cursor=cursor,
        )
        assert wrong_thread["error_code"] == "thread_history_cursor_mismatch"
        malformed = await call(
            "inspect_schedule_runs",
            schedule_id=definition.schedule_id,
            occurrence_id=latest.occurrence_id,
            cursor="x" * 240,
        )
        assert malformed["error_code"] == "thread_history_cursor_invalid"
        same = await controller.repository.occurrence(definition.schedule_id, latest.occurrence_id)
        assert same.read_revision == page["items"][0]["read_revision"] < same.revision

        attached = await controller.create(
            command.model_copy(update={"target": ExistingThread(thread_id=source.thread_id)})
        )
        occurrence = await controller.run_now(attached.schedule_id)
        assert (await app.wait_root_operation(occurrence.receipt_id)).status is RootOperationStatus.completed
        link = await call(
            "inspect_schedule_runs", schedule_id=attached.schedule_id, occurrence_id=occurrence.occurrence_id
        )
        assert link["thread_id"] == source.thread_id and link["transcript"] is None
        assert link["transcript_unavailable_reason"] == "existing_thread"
        mismatch = await call(
            "inspect_schedule_runs", schedule_id=attached.schedule_id, occurrence_id=latest.occurrence_id
        )
        assert mismatch["error_code"] == "schedule_occurrence_not_found"

        await controller._clean(definition.schedule_id, limit=1)
        pruned = await call(
            "inspect_schedule_runs", schedule_id=definition.schedule_id, occurrence_id=first.occurrence_id
        )
        assert pruned["thread_id"] is None and pruned["transcript"] is None
        assert pruned["transcript_unavailable_reason"] == "thread_unavailable"
        current = await controller.repository.get(definition.schedule_id)
        assert current.next_at is not None
        skipped = await controller.repository.claim_timer(current, current.next_at + timedelta(seconds=301))
        assert skipped is not None and skipped.status == "skipped"
        detail = await call(
            "inspect_schedule_runs", schedule_id=definition.schedule_id, occurrence_id=skipped.occurrence_id
        )
        assert detail["transcript"] is None and detail["transcript_unavailable_reason"] == "skipped"


@pytest.mark.parametrize("grouped", [False, True])
async def test_schedule_tool_allowlist_respects_each_root_admission(tmp_path: Path, monkeypatch, grouped: bool) -> None:
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.models.function import FunctionModel

    observed = []
    controls = {"discover_tools", "list_tools", "describe_tool", "call_tool", "list_tool_groups"}

    async def model(messages, info):
        observed.append({tool.name for tool in info.function_tools} & (_SCHEDULE_CALLS | controls))
        yield "Completed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    root = _write_configuration(tmp_path)
    with (tmp_path / "agents" / "assistant.yaml").open("a") as resource:
        tools = sorted(f"cron__{name}" for name in _SCHEDULE_CALLS) if grouped else sorted(_SCHEDULE_CALLS)
        resource.write(f"tools: [{', '.join(tools)}]\n")
        if grouped:
            resource.write("tool_search: {groups: {cron: {description: Manage schedules, host: schedules}}}\n")
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        chat = await app.create_thread()
        coordinator = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=coordinator.thread_id)
        for thread, ingress, expected in (
            (chat, "owner_browser", controls if grouped else _SCHEDULE_CALLS),
            (chat, "guest_prompt", set()),
            (chat, "app", set()),
            (worker, "owner_browser", set()),
        ):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Check tool scope", ingress=ingress)
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert observed[-1] == expected
        system = await app._root_runs.submit_prompt(thread_id=chat.thread_id, prompt="Automatic", ingress="system")
        assert (await app.wait_root_operation(system.receipt_id)).status is RootOperationStatus.completed
        assert observed[-1] == set()


@pytest.mark.parametrize("schedule_origin", [False, True])
async def test_guest_and_app_cannot_resume_pending_schedule_authority(tmp_path: Path, schedule_origin: bool) -> None:
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.surfaces import DecisionResponseBatch
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall

    async def change() -> str:
        pytest.fail("No approval was supplied")

    async def model(messages, info):
        assert _SCHEDULE_CALLS <= {tool.name for tool in info.function_tools}
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            yield "Closed by owner"
        else:
            yield {0: DeltaToolCall(name="change", json_args="{}", tool_call_id="call_owner_only_decision")}

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        app._root_runs._executor._agents = _approval_agent(model, change)
        chat = await app.create_thread()
        if schedule_origin:
            definition = await app.schedules().create(
                ScheduleCreate(
                    name="Owner-only scheduled approval",
                    prompt="Needs approval",
                    target=ExistingThread(thread_id=chat.thread_id),
                    rule=IntervalRule(kind="interval", interval_seconds=3600),
                )
            )
            occurrence = await app.schedules().run_now(definition.schedule_id)
            receipt_id = occurrence.receipt_id
        else:
            receipt_id = (await app.submit_thread(thread_id=chat.thread_id, prompt="Needs approval")).receipt_id
        assert (await app.wait_root_operation(receipt_id)).status is RootOperationStatus.suspended
        pending = await app.thread_decisions(thread_id=chat.thread_id)
        assert pending is not None
        for ingress in ("guest_prompt", "app"):
            with pytest.raises(HarnessUiError) as denied:
                await app.submit_thread(thread_id=chat.thread_id, prompt="Try to continue", ingress=ingress)
            assert denied.value.code == "thread_deferred_pending"
            unchanged = await app.thread_decisions(thread_id=chat.thread_id)
            assert unchanged is not None and unchanged.continuation_id == pending.continuation_id
            assert [request.request_id for request in unchanged.requests] == [
                request.request_id for request in pending.requests
            ]
        resumed = await app.respond_decisions(
            thread_id=chat.thread_id,
            response=DecisionResponseBatch(expected_continuation_id=pending.continuation_id, responses=()),
        )
        result = await app.wait_root_operation(resumed.receipt_id)
        assert result.status is RootOperationStatus.completed
        assert bool(result.schedule_origin) is schedule_origin


async def test_schedule_inspection_keeps_historical_target_after_owner_rebinds(tmp_path: Path) -> None:
    from a13n_harness_ui.schedules.models import ScheduleUpdate

    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path), host_mode="webui"
    ) as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        first = await app.create_thread()
        second = await app.create_thread()
        controller = app.schedules()
        schedule = await controller.create(
            ScheduleCreate(
                name="Rebound Schedule",
                prompt="Original target",
                target=ExistingThread(thread_id=first.thread_id),
                rule=IntervalRule(kind="interval", interval_seconds=3600),
            )
        )
        run = await controller.run_now(schedule.schedule_id)
        assert (await app.wait_root_operation(run.receipt_id)).status is RootOperationStatus.completed
        await controller.update(
            schedule.schedule_id,
            ScheduleUpdate(
                expected_version=schedule.version,
                target=ExistingThread(thread_id=second.thread_id),
            ),
        )
        call = _schedule_tools(controller, second)
        selection = {"schedule_id": schedule.schedule_id, "occurrence_id": run.occurrence_id}
        historic = await call("inspect_schedule_runs", **selection)
        assert historic["thread_id"] == first.thread_id
        assert historic["transcript_unavailable_reason"] == "existing_thread"
        current = await app._threads.get(first.thread_id)
        await app.delete_thread(thread_id=first.thread_id, expected_version=current.metadata_version)
        historic = await call("inspect_schedule_runs", **selection)
        assert historic["thread_id"] is None and historic["transcript"] is None
        assert historic["transcript_unavailable_reason"] == "thread_unavailable"

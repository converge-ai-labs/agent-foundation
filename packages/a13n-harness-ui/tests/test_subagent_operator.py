from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import a13n_harness_ui.subagent_operator as subagent_module
import pytest
from a13n_harness_ui.errors import RunCoordinationError
from a13n_harness_ui.external_context import ExternalContext
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import ChildExecutionHead, CompactChildDisplay, ObjectKind, ObjectRef, open_local_store
from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
from anyio import Event

pytestmark = pytest.mark.anyio


async def test_subagent_operator_owns_bounded_lifecycle_and_parent_scoped_queries(tmp_path: Path) -> None:
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        unavailable = cast(Any, object())
        operator = HarnessUiSubagentOperator(
            store=store,
            configurations=unavailable,
            compositions=unavailable,
            agent_reconstructor=unavailable,
            environment_service=unavailable,
        )
        await operator.start()
        with pytest.raises(RunCoordinationError) as duplicate:
            await operator.start()
        assert duplicate.value.code == "subagent_operator_started"

        with pytest.raises(RunCoordinationError) as missing:
            await operator.query_child_executions(
                parent_thread_id="thread-parent",
                execution_id="execution-missing",
            )
        assert missing.value.code == "subagent_execution_unavailable"

        for timeout in (-1.0, float("inf"), float("nan")):
            with pytest.raises(RunCoordinationError) as invalid_wait:
                await operator.wait_child_executions(
                    parent_thread_id="thread-parent",
                    timeout_seconds=timeout,
                )
            assert invalid_wait.value.code == "child_wait_invalid"

        await operator.stop_admission()
        await operator.close(timeout_seconds=1)


async def test_saved_children_with_retired_composition_fields_remain_inspectable(tmp_path: Path) -> None:
    from a13n_harness_ui.composition import AgentCompositionResolver, ResolvedRunComposition
    from a13n_harness_ui.configuration import load_harness_ui_configuration

    from .test_composition import _catalog, _selection, _write_source
    from .test_thread_repository import _configuration, _initial

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    payload = composition.model_dump(mode="json")
    # Before Provider consolidation, every captured environment carried this field.
    payload["environment_profile"]["provider_schema_version"] = "1"
    payload["retired_capture_field"] = {"opaque": True}
    async with open_local_store(StorageSettings(data_root=tmp_path / "state")) as store:
        envelope = await store.objects.publish(
            object_kind=ObjectKind.run_composition, object_schema_version="1", payload=payload
        )
        await store.threads.create(thread_id="thread-parent", configuration=_configuration(), initial_state=_initial())
        await store.threads.create(
            thread_id=composition.thread_id,
            parent_thread_id="thread-parent",
            configuration=_configuration(),
            initial_state=_initial(),
        )
        await store.child_executions.create(
            execution_id="execution-legacy",
            parent_thread_id="thread-parent",
            child_thread_id=composition.thread_id,
            child_run_id="run-legacy",
            run_composition=envelope.ref,
        )
        unavailable = cast(Any, object())
        operator = HarnessUiSubagentOperator(
            store=store,
            configurations=unavailable,
            compositions=unavailable,
            agent_reconstructor=unavailable,
            environment_service=unavailable,
        )
        page = await operator.query_child_executions(parent_thread_id="thread-parent")
        assert len(page.executions) == 1
        child = page.executions[0]
        assert child.subagent_name == composition.root.roster_name
        assert child.child_thread_id == composition.thread_id
        assert child.model is not None and child.model.name == composition.root.model.model_id
        detail = await operator.query_child_executions(
            parent_thread_id="thread-parent", execution_id=child.execution_id
        )
        assert detail.executions[0].activity is not None
        restored = await store.objects.read_model(envelope.ref, ResolvedRunComposition)
        assert restored.environment_profile.provider_key == composition.environment_profile.provider_key
        assert restored.model_dump(mode="json") == composition.model_dump(mode="json")
        assert await store.objects.read(envelope.ref) == envelope


async def test_latest_child_pages_keep_current_segments_ahead_of_older_history(tmp_path: Path, monkeypatch) -> None:
    from weakref import ref

    from a13n_harness import HarnessState
    from a13n_harness_ui.composition import AgentCompositionResolver, ResolvedRunComposition
    from a13n_harness_ui.configuration import load_harness_ui_configuration
    from a13n_harness_ui.storage.contracts import StoredChildCheckpoint

    from .test_composition import _catalog, _selection, _write_source
    from .test_thread_repository import _configuration, _initial

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with open_local_store(StorageSettings(data_root=tmp_path / "state")) as store:
        await store.threads.create(thread_id="thread_parent", configuration=_configuration(), initial_state=_initial())
        references = {}
        # The oldest child is still running; the second is resumed after 100 newer children finish.
        for index in range(102):
            child_thread_id = f"thread_child{index:03}"
            await store.threads.create(
                thread_id=child_thread_id,
                parent_thread_id="thread_parent",
                configuration=_configuration(),
                initial_state=_initial(),
            )
            reference = references[child_thread_id] = (
                await store.objects.publish_model(
                    object_kind=ObjectKind.run_composition,
                    value=composition.model_copy(update={"thread_id": child_thread_id}),
                )
            ).ref
            head = await store.child_executions.create(
                execution_id=f"execution-{index:03}",
                parent_thread_id="thread_parent",
                child_thread_id=child_thread_id,
                child_run_id=f"run-{index:03}",
                run_composition=reference,
                created_at=start + timedelta(seconds=index),
            )
            if index == 0:
                continue
            checkpoint = StoredChildCheckpoint(
                harness_release="test",
                execution_id=head.execution_id,
                child_thread_id=head.child_thread_id,
                child_run_id=head.child_run_id,
                segment_index=0,
                run_composition=reference,
                harness_state=HarnessState.new(thread_id=head.child_thread_id),
                display=CompactChildDisplay(),
                terminal=True,
                created_at=start,
            )
            await store.child_executions.finish(
                execution_id=head.execution_id,
                status="succeeded",
                expected_checkpoint=None,
                checkpoint=(
                    await store.objects.publish_model(object_kind=ObjectKind.child_checkpoint, value=checkpoint)
                ).ref,
            )
        await store.child_executions.resume(
            previous_execution_id="execution-001",
            execution_id="execution-resumed",
            child_run_id="run-resumed",
            run_composition=references["thread_child001"],
            created_at=start + timedelta(seconds=200),
        )
        unavailable = cast(Any, object())
        operator = HarnessUiSubagentOperator(
            store=store,
            configurations=unavailable,
            compositions=unavailable,
            agent_reconstructor=unavailable,
            environment_service=unavailable,
        )
        first_for_children = store.child_executions.first_for_children
        batches = []

        async def batch(child_ids):
            ids = tuple(child_ids)
            batches.append(ids)
            return await first_for_children(ids)

        monkeypatch.setattr(store.child_executions, "first_for_children", batch)
        read_model = type(store.objects).read_model
        composition_refs = []

        async def watch_compositions(objects, reference, model_type, *args, **kwargs):
            value = await read_model(objects, reference, model_type, *args, **kwargs)
            if model_type is ResolvedRunComposition:
                assert all(previous() is None for previous in composition_refs)
                composition_refs.append(ref(value))
            return value

        monkeypatch.setattr(type(store.objects), "read_model", watch_compositions)
        history = await operator.query_child_executions(parent_thread_id="thread_parent", limit=100)
        assert "execution-resumed" not in {item.execution_id for item in history.executions}
        assert len(batches) == 1 and len(batches[0]) == 100
        assert len(composition_refs) == 100
        assert await operator.query_child_executions(parent_thread_id="thread_parent", limit=100) == history
        assert batches[-1] == ()

        first = await operator.query_child_executions(parent_thread_id="thread_parent", limit=100, latest=True)
        second = await operator.query_child_executions(
            parent_thread_id="thread_parent", cursor=first.next_cursor, limit=100, latest=True
        )
        first_ids = [item.execution_id for item in first.executions]
        assert first.total == 102
        assert first_ids[:3] == ["execution-resumed", "execution-000", "execution-101"]
        assert "execution-001" not in first_ids
        assert [item.execution_id for item in second.executions] == ["execution-003", "execution-002"]
        assert second.next_cursor is None
        for cursor, latest in ((first.next_cursor, False), (history.next_cursor, True)):
            with pytest.raises(RunCoordinationError) as mismatch:
                await operator.query_child_executions(parent_thread_id="thread_parent", cursor=cursor, latest=latest)
            assert mismatch.value.code == "child_cursor_mismatch"


async def test_model_subagent_boundary_preserves_programming_integrity_and_cancellation_errors() -> None:
    from anyio import get_cancelled_exc_class

    errors = [
        RuntimeError("programming defect"),
        RunCoordinationError("corrupt checkpoint", code="subagent_checkpoint_incompatible"),
        get_cancelled_exc_class()(),
    ]

    @subagent_module._subagent_tool
    async def operation(error: BaseException) -> None:
        raise error

    for error in errors:
        with pytest.raises(type(error)) as raised:
            await operation(error)
        assert raised.value is error


async def test_terminal_child_projection_does_not_expose_stale_local_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unavailable = cast(Any, object())
    operator = HarnessUiSubagentOperator(
        store=unavailable,
        configurations=unavailable,
        compositions=unavailable,
        agent_reconstructor=unavailable,
        environment_service=unavailable,
    )
    reference = ObjectRef(
        object_kind=ObjectKind.run_composition,
        object_schema_version="1",
        logical_digest="1" * 64,
    )
    now = datetime.now(UTC)
    head = ChildExecutionHead(
        execution_id="execution-1",
        parent_thread_id="thread-parent",
        child_thread_id="thread-child",
        child_run_id="run-child",
        segment_index=0,
        run_composition=reference,
        status="succeeded",
        selected_checkpoint=None,
        resumed_from=None,
        failure=None,
        created_at=now,
        updated_at=now,
        completed_at=now,
    )
    operator._active[head.execution_id] = subagent_module._ActiveSegment(
        execution_id=head.execution_id,
        parent_thread_id=head.parent_thread_id,
        stream=unavailable,
        done=Event(),
        display=CompactChildDisplay(),
    )

    async def unreadable_checkpoint(_head: ChildExecutionHead):
        pytest.fail("list and locally active inspection must not deserialize checkpoints")

    async def child_thread(_head: ChildExecutionHead) -> Any:
        return unavailable

    async def root_thread_id(_thread: Any) -> str:
        return "thread-root"

    async def execution_identity(_head: ChildExecutionHead) -> subagent_module._ChildIdentity:
        return subagent_module._ChildIdentity(
            name="worker",
            definition_id="a13n-harness-ui:agent:worker",
            source="declared",
            model=subagent_module.ChildExecutionModel(name="Main", identity="openai:gpt-5", thinking="High"),
        )

    monkeypatch.setattr(operator, "_execution_identity", execution_identity)
    monkeypatch.setattr(operator, "_read_checkpoint", unreadable_checkpoint)
    monkeypatch.setattr(operator, "_require_child_thread", child_thread)
    monkeypatch.setattr(operator, "_root_thread_id", root_thread_id)

    projection = await operator._execution_projection(head)

    assert projection.persisted_status == "succeeded"
    assert projection.local_status == "unavailable"
    assert projection.available_actions == ()
    assert projection.activity is None
    active_head = head.model_copy(
        update={
            "status": "running",
            "selected_checkpoint": ObjectRef(
                object_kind=ObjectKind.child_checkpoint, logical_digest="2" * 64, object_schema_version="1"
            ),
        }
    )
    inspected = await operator._execution_projection(active_head, include_activity=True)
    assert inspected.activity is not None
    assert inspected.available_actions == ("wait", "steer", "cancel")


@pytest.mark.parametrize("finalization_failure", [None, "cleanup", "publication"])
async def test_child_finalization_failure_preserves_checkpoint_without_success(
    monkeypatch: pytest.MonkeyPatch, finalization_failure: str | None
) -> None:
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from a13n_harness import AgentIdentityRef, HarnessBuilder, HarnessState
    from a13n_harness_ui.composition import ReconstructedAgent
    from a13n_harness_ui.environment_runtime import EnvironmentFinalization
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from opentelemetry.trace import INVALID_SPAN
    from pydantic_ai.agent.spec import AgentSpec
    from pydantic_ai.models.test import TestModel

    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=TestModel(custom_output_text="child answer")
    )
    state = HarnessState.new()
    stream = executable.stream("work", previous_state=state)
    checkpoint = ObjectRef(object_kind=ObjectKind.child_checkpoint, object_schema_version="1", logical_digest="2" * 64)
    finish = AsyncMock()
    store = SimpleNamespace(child_executions=SimpleNamespace(finish=finish), usage=SimpleNamespace(observe=AsyncMock()))
    unavailable = cast(Any, object())
    operator = HarnessUiSubagentOperator(
        store=cast(Any, store),
        configurations=unavailable,
        compositions=unavailable,
        agent_reconstructor=unavailable,
        environment_service=unavailable,
    )

    @asynccontextmanager
    async def bind_parent_run(**kwargs):
        yield

    publish = AsyncMock(return_value=checkpoint)
    monkeypatch.setattr(operator, "bind_parent_run", bind_parent_run)
    monkeypatch.setattr(operator, "_publish_checkpoint_object", publish)
    monkeypatch.setattr(operator, "_publish_summary", AsyncMock())
    monkeypatch.setattr(operator, "_publish_summary_by_execution", AsyncMock())
    now = datetime.now(UTC)
    head = ChildExecutionHead(
        execution_id="execution-1",
        parent_thread_id="thread-parent",
        child_thread_id=state.thread_id,
        child_run_id=stream.run_id,
        segment_index=0,
        run_composition=ObjectRef(
            object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="1" * 64
        ),
        status="running",
        selected_checkpoint=None,
        resumed_from=None,
        failure=None,
        created_at=now,
        updated_at=now,
        completed_at=None,
    )
    finalized = EnvironmentFinalization(
        cleanup_errors=(RuntimeError("cleanup failed"),) if finalization_failure == "cleanup" else (),
        state_publications=(cast(Any, SimpleNamespace(status="failed")),)
        if finalization_failure == "publication"
        else (),
    )
    prepared = subagent_module._PreparedSegment(
        head=head,
        scope=cast(
            Any,
            SimpleNamespace(
                agent_instance_id="parent-agent",
                composition=SimpleNamespace(),
            ),
        ),
        composition=unavailable,
        reconstructed=ReconstructedAgent(executable, HarnessUiModelResolver({}), frozenset()),
        input="work",
        usage_limits=None,
        identity=AgentIdentityRef(issuer="test", subject="child"),
        state=state,
        environment=cast(Any, SimpleNamespace(finalization=finalized)),
        stream=stream,
        external_context=ExternalContext(),
        agent_instance_id="child-agent",
        display=CompactChildDisplay(),
    )
    active = subagent_module._ActiveSegment(
        execution_id=head.execution_id,
        parent_thread_id=head.parent_thread_id,
        stream=stream,
        done=Event(),
        display=CompactChildDisplay(),
    )
    observer = subagent_module.HarnessAguiStreamObserver
    observed = []

    def capture_observer(**kwargs):
        result = observer(**kwargs)
        observed.append(result)
        return result

    monkeypatch.setattr(subagent_module, "HarnessAguiStreamObserver", capture_observer)
    await operator._execute_segment(prepared, active, INVALID_SPAN)
    assert len(observed) == 1 and observed[0].event_count == 0
    finish.assert_awaited_once()
    outcome = finish.await_args.kwargs
    assert outcome["checkpoint"] == checkpoint
    assert "child answer" in str(publish.await_args.kwargs["state"].message_history)
    assert active.done.is_set()
    if finalization_failure is None:
        assert outcome["status"] == "succeeded"
        assert active.cleanup_succeeded
    else:
        assert outcome["status"] == "failed"
        assert outcome["failure"].code == "subagent_finalization_failed"
        assert not active.cleanup_succeeded


@pytest.mark.parametrize("recovery", [False, True])
async def test_child_deferred_recovery_preserves_new_resume_prompt(recovery: bool, tmp_path: Path) -> None:
    from types import SimpleNamespace

    from a13n_harness import (
        AgentIdentityRef,
        DeferredToolCall,
        DeferredToolRequests,
        DeferredToolResume,
        HarnessBuilder,
        HarnessRunResultEvent,
        HarnessState,
        RunBindings,
    )
    from a13n_harness_ui.composition import ReconstructedAgent
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.agent.spec import AgentSpec
    from pydantic_ai.exceptions import ToolFailed
    from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, UserPromptPart
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.tools import DeferredToolResults

    observed = []

    async def model(messages, info):
        observed.extend(
            part.content
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart)
        )
        yield "done"

    call = ToolCallPart("lookup", {}, "call_external")
    state = HarnessState.new(message_history=[ModelResponse(parts=[call])])
    accepted = DeferredToolResume(
        DeferredToolRequests(calls=[DeferredToolCall(call, call, "tool/test/" + call.tool_name) for call in [call]]),
        DeferredToolResults(calls={call.tool_call_id: ToolFailed("external input unavailable")}),
        recovery=recovery,
    )
    from unittest.mock import AsyncMock, Mock

    unavailable = cast(Any, object())
    reporter = SimpleNamespace(report=AsyncMock())
    usage = SimpleNamespace(reporter=Mock(return_value=reporter))
    operator = HarnessUiSubagentOperator(
        store=cast(
            Any,
            SimpleNamespace(
                usage=usage,
                threads=SimpleNamespace(external_context=AsyncMock(return_value=ExternalContext())),
                settings=StorageSettings(data_root=tmp_path),
            ),
        ),
        configurations=unavailable,
        compositions=unavailable,
        agent_reconstructor=unavailable,
        environment_service=unavailable,
    )
    reconstructed = ReconstructedAgent(
        executable=HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=model)),
        model_resolver=HarnessUiModelResolver({}),
        definition_capability_ids=frozenset(),
    )
    stream, _ = await operator._new_stream(
        reconstructed=reconstructed,
        input="new continuation instruction",
        usage_limits=None,
        identity=AgentIdentityRef(issuer="test", subject="child"),
        state=state,
        environment=cast(
            Any,
            SimpleNamespace(
                runtime=RunBindings.embedded().environment,
                instruction_reference_root=None,
                tool_result_directory=None,
            ),
        ),
        execution_id="execution_test",
        parent=cast(
            Any,
            SimpleNamespace(
                agent_instance_id="parent-agent",
                composition=SimpleNamespace(),
            ),
        ),
        agent_instance_id="child-agent",
        deferred_resume=accepted,
    )
    async with stream:
        async for item in stream:
            if isinstance(item, HarnessRunResultEvent):
                assert item.result.status == "completed"
    assert ("new continuation instruction" in str(observed)) is recovery


@pytest.mark.parametrize("streamed", [True, False])
async def test_child_completion_keeps_one_bounded_reply_per_segment(streamed: bool) -> None:
    from ag_ui.core import TextMessageContentEvent, TextMessageEndEvent, TextMessageStartEvent

    output = "".join(f"{index:05d}|" for index in range(6000))
    tail = output[-32768:]
    assert tail != output[:32768]

    def text_events(id: str, *, scope: str | None = None):
        return (
            TextMessageStartEvent(message_id=id, role="assistant", subagent_run_id=scope),
            TextMessageContentEvent(message_id=id, delta=output[:20000], subagent_run_id=scope),
            TextMessageContentEvent(message_id=id, delta=output[20000:], subagent_run_id=scope),
            TextMessageEndEvent(message_id=id, subagent_run_id=scope),
        )

    initial = CompactChildDisplay()
    first = subagent_module._DisplayCompactor(initial)
    if streamed:
        first.observe(text_events("first"))
    saved = subagent_module._with_completion(first.snapshot(), initial=initial, output=output)
    assert [(item.kind, item.text) for item in saved.activities] == [("text", tail), ("completion", None)]
    assert saved.final_answer == output

    second = subagent_module._DisplayCompactor(saved)
    if streamed:
        second.observe(text_events("second"))
    # A matching nested reply is not evidence that the child streamed its own answer.
    second.observe(text_events("nested", scope="nested-run"))
    resumed = subagent_module._with_completion(second.snapshot(), initial=saved, output=output)
    assert resumed.activities[:2] == saved.activities
    assert [item.text for item in resumed.activities if item.kind == "text" and item.subagent_run_id is None] == [
        tail,
        tail,
    ]
    assert [item.text for item in resumed.activities if item.subagent_run_id == "nested-run"] == [tail]
    assert resumed.final_answer == output

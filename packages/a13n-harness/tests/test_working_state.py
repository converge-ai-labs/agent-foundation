from __future__ import annotations

import json
from collections.abc import AsyncIterator

import pytest
from a13n_harness import (
    DefinitionError,
    HarnessBuilder,
    HarnessState,
    RunBindings,
)
from a13n_harness.capabilities import (
    CreateTask,
    EmbeddedTaskStateCell,
    ProviderTaskCursor,
    TaskMutation,
    TaskStateBinding,
    TaskStateError,
    WorkingState,
    WorkingStateCapability,
    WorkingStateConfiguration,
)
from a13n_harness.capabilities.working_state import (
    WORKING_STATE_CAPABILITY_ID,
)
from a13n_harness.model_context import user_prompt_content
from a13n_harness.state import (
    AgentContextStateSnapshot,
    CapabilityState,
)
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("tasks_enabled", "notes_enabled"),
    [(True, False), (False, True), (False, False)],
)
async def test_working_state_instructions_follow_enabled_tool_groups(
    tasks_enabled: bool,
    notes_enabled: bool,
) -> None:
    captured: list[AgentInfo] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        captured.append(info)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            WorkingStateCapability(
                WorkingStateConfiguration(
                    tasks_enabled=tasks_enabled,
                    notes_enabled=notes_enabled,
                )
            ),
        ),
    )
    result = await executable.run("inspect", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "done"
    assert len(captured) == 1
    names = {tool.name for tool in captured[0].function_tools}
    instructions = captured[0].instructions or ""
    assert ({"task_create", "task_get", "task_list", "task_update"} <= names) is tasks_enabled
    assert ({"note_write", "note_delete", "note_get"} <= names) is notes_enabled
    assert ("<tool-name>working-state</tool-name>" in instructions) is (tasks_enabled or notes_enabled)
    assert ("<task-manager>" in instructions) is tasks_enabled
    assert ("`task_list()`" in instructions) is tasks_enabled
    assert ("<note>" in instructions) is notes_enabled
    assert ("`note_get()`" in instructions) is notes_enabled
    if notes_enabled:
        note_write = next(tool for tool in captured[0].function_tools if tool.name == "note_write")
        assert set(note_write.parameters_json_schema["required"]) == {"key", "value"}


async def test_embedded_task_cell_linearizes_claims_dependencies_and_allocator() -> None:
    changed = []

    async def on_change(state) -> None:
        changed.append(state)

    root = EmbeddedTaskStateCell(owner="root", on_change=on_change)
    child = root.bind("child-1")
    first = await root.create(CreateTask(subject="First", description="First task"))
    second = await root.create(CreateTask(subject="Second", description="Second task", blocked_by=(first.id,)))

    with pytest.raises(TaskStateError) as blocked:
        await child.claim(second.id, second.version)
    assert blocked.value.code == "task_blocked"

    current_first = (await root.snapshot()).tasks[first.id]
    claimed = await root.claim(first.id, current_first.version)
    repeated = await root.claim(first.id, current_first.version)
    assert repeated == claimed
    assert repeated.owner == "root"

    with pytest.raises(TaskStateError) as owner_conflict:
        await child.claim(first.id)
    assert owner_conflict.value.code == "task_owner_conflict"

    completed = await root.update(
        first.id,
        TaskMutation(status="completed"),
        expected_version=claimed.version,
    )
    with pytest.raises(TaskStateError) as cycle:
        await root.update(
            first.id,
            TaskMutation(add_blocked_by=(second.id,)),
            expected_version=completed.version,
        )
    assert cycle.value.code == "task_dependency_invalid"

    child_claim = await child.claim(second.id, second.version)
    assert child_claim.owner == "child-1"
    assert child_claim.status == "in_progress"

    third = await root.create(CreateTask(subject="Third", description="Third task"))
    assert third.id == "task-3"
    snapshot = await root.snapshot()
    detached = snapshot.tasks
    detached.pop(first.id)
    assert first.id in (await root.snapshot()).tasks
    assert changed[-1].version == (await root.snapshot()).version


async def test_embedded_task_cell_mutation_is_atomic_and_owner_bound() -> None:
    fail_changes = False

    async def on_change(state) -> None:
        del state
        if fail_changes:
            raise RuntimeError("checkpoint unavailable")

    root = EmbeddedTaskStateCell(owner="root", on_change=on_change)
    child = root.bind("child")
    first = await root.create(CreateTask(subject="First", description="First task"))
    second = await root.create(CreateTask(subject="Second", description="Second task", blocked_by=(first.id,)))
    before_invalid = await root.snapshot()

    with pytest.raises(TaskStateError) as invalid:
        await root.mutate(
            first.id,
            TaskMutation(status="completed", add_blocked_by=(second.id,)),
            before_invalid.tasks[first.id].version,
            claim=True,
        )
    assert invalid.value.code == "task_dependency_invalid"
    assert await root.snapshot() == before_invalid

    claimed = await root.claim(first.id, before_invalid.tasks[first.id].version)
    before_owner_conflict = await root.snapshot()
    with pytest.raises(TaskStateError) as owner_conflict:
        await child.update(
            first.id,
            TaskMutation(description="cross-owner mutation"),
            claimed.version,
        )
    assert owner_conflict.value.code == "task_owner_conflict"
    assert await root.snapshot() == before_owner_conflict

    fail_changes = True
    with pytest.raises(RuntimeError, match="checkpoint unavailable"):
        await root.mutate(
            first.id,
            TaskMutation(status="completed", description="must roll back"),
            claimed.version,
            claim=True,
        )
    assert await root.snapshot() == before_owner_conflict


async def test_working_state_tools_persist_and_refresh_bounded_context() -> None:
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        calls.append((messages, info))
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            task_update = next(tool for tool in info.function_tools if tool.name == "task_update")
            assert "owner" not in task_update.parameters_json_schema["properties"]
            assert "expected_version" not in task_update.parameters_json_schema["properties"]
            assert "clear_active_form" not in task_update.parameters_json_schema["properties"]
            assert "task_claim" not in {tool.name for tool in info.function_tools}
            yield {
                0: DeltaToolCall(
                    name="task_create",
                    json_args=json.dumps(
                        {
                            "subject": "Review <unsafe>",
                            "description": "Review the implementation",
                            "active_form": "Reviewing",
                        }
                    ),
                    tool_call_id="task-create-1",
                )
            }
            return
        result = returns[-1].content
        assert isinstance(result, dict)
        if len(returns) == 1:
            task = result["task"]
            yield {
                0: DeltaToolCall(
                    name="task_update",
                    json_args=json.dumps({"task_id": task["id"], "status": "in_progress"}),
                    tool_call_id="task-start-1",
                )
            }
        elif len(returns) == 2:
            task = result["task"]
            yield {
                0: DeltaToolCall(
                    name="task_update",
                    json_args=json.dumps(
                        {
                            "task_id": task["id"],
                            "status": "completed",
                        }
                    ),
                    tool_call_id="task-update-1",
                )
            }
        elif len(returns) == 3:
            yield {
                0: DeltaToolCall(
                    name="note_write",
                    json_args=json.dumps({"key": "review<&", "value": "Remember details"}),
                    tool_call_id="note-write-1",
                )
            }
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(WorkingStateCapability(),),
    )
    first = await executable.run("Coordinate work", bindings=RunBindings.embedded())

    assert first.output_or_raise() == "done"
    assert first.state is not None
    state_data = first.state.agent_context_state.entries[WORKING_STATE_CAPABILITY_ID].data
    restored = WorkingState.model_validate(state_data)
    task = restored.tasks.tasks["task-1"] if restored.tasks is not None else None
    assert task is not None
    assert task.status == "completed"
    assert task.owner == "root"
    assert restored.notes == {"review<&": "Remember details"}

    resumed_messages: list[ModelMessage] = []

    async def resume_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        resumed_messages.extend(messages)
        yield "resumed"

    resumed = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=resume_stream),
        capabilities=(WorkingStateCapability(),),
    )
    result = await resumed.run(
        "Continue",
        bindings=RunBindings.embedded(),
        previous_state=first.state,
    )

    assert result.output_or_raise() == "resumed"
    historical_context = "\n".join(
        item.content
        for message in resumed_messages[:-1]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
    )
    latest_request = resumed_messages[-1]
    assert isinstance(latest_request, ModelRequest)
    current_context = "\n".join(
        item.content
        for part in latest_request.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
    )
    assert '<task id="task-1"' not in historical_context
    assert "Review &lt;unsafe&gt;" not in historical_context
    assert '<task id="task-1"' not in current_context
    assert "Review &lt;unsafe&gt;" not in current_context
    assert '<notes source="a13n-harness">' in current_context
    assert '<note-key key="review&lt;&amp;" />' in current_context
    assert "Remember details" not in current_context
    assert "<note-ref" not in current_context


async def test_provider_mode_requires_fresh_binding_and_discards_mismatched_cursor() -> None:
    capability = WorkingStateCapability(WorkingStateConfiguration(task_mode="provider"))
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=lambda messages, info: _text("done")),
        capabilities=(capability,),
    )
    previous = HarnessState.new(
        agent_context_state=AgentContextStateSnapshot(
            entries={
                WORKING_STATE_CAPABILITY_ID: CapabilityState(
                    version="1",
                    data=WorkingState(
                        task_mode="provider",
                        provider_cursor=ProviderTaskCursor(
                            provider_type="old-provider",
                            state_version="old-version",
                            observed_version=9,
                        ),
                    ).model_dump(mode="json"),
                )
            }
        )
    )

    with pytest.raises(DefinitionError) as missing:
        await executable.run(
            "Continue",
            bindings=RunBindings.embedded(),
            previous_state=previous,
        )
    assert missing.value.code == "task_state_binding_missing"

    result = await executable.run(
        "Continue",
        bindings=RunBindings.embedded(
            task_state=TaskStateBinding(
                source="provider",
                cell=EmbeddedTaskStateCell(),
                provider_type="current-provider",
                state_version="2",
            )
        ),
        previous_state=previous,
    )
    assert result.state is not None
    restored = WorkingState.model_validate(result.state.agent_context_state.entries[WORKING_STATE_CAPABILITY_ID].data)
    assert restored.provider_cursor == ProviderTaskCursor(
        provider_type="current-provider",
        state_version="2",
        observed_version=1,
    )


async def test_task_attachment_without_working_state_owner_fails_closed() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=lambda messages, info: _text("done")),
    )

    with pytest.raises(DefinitionError) as exc_info:
        await executable.run(
            "Continue",
            bindings=RunBindings.embedded(task_state=TaskStateBinding(source="provider", cell=EmbeddedTaskStateCell())),
        )
    assert exc_info.value.code == "task_state_owner_missing"


async def _text(value: str) -> AsyncIterator[str]:
    yield value


@pytest.mark.parametrize("observer_fails", [True])
async def test_work_observations_publish_restored_baseline_and_committed_mutations(observer_fails: bool) -> None:
    observations = []
    calls = 0

    def observe(value) -> None:
        observations.append(value)
        if observer_fails:
            raise RuntimeError("Observer failure must not break state commits")

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal calls
        calls += 1
        if calls == 1:
            assert len(observations) == 1
            assert observations[0].tasks is not None and not observations[0].tasks.tasks
            yield {
                0: DeltaToolCall(
                    name="task_create",
                    json_args=json.dumps({"subject": "Keep", "description": "Restored task"}),
                    tool_call_id="create-task",
                ),
                1: DeltaToolCall(
                    name="note_write",
                    json_args=json.dumps({"key": "note", "value": "private"}),
                    tool_call_id="write-note",
                ),
            }
        elif calls == 2:
            assert observations[-1].state.notes == {"note": "private"}
            assert observations[-1].tasks is not None and len(observations[-1].tasks.tasks) == 1
            yield {0: DeltaToolCall(name="note_delete", json_args='{"key":"note"}', tool_call_id="delete-note")}
        else:
            assert observations[-1].state.notes == {}
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(WorkingStateCapability(),),
    )
    first = await executable.run("Work", bindings=RunBindings.embedded(working_state_observer=observe))
    assert first.output_or_raise() == "done"
    assert first.state is not None
    assert [item.revision for item in observations] == [1, 2, 3, 4]
    assert observations[-1].notes_version == 3
    # Earlier snapshots cannot be changed by later notes/tasks mutations.
    assert observations[0].state.notes == {}
    count = len(observations)
    second = await executable.run(
        "Continue without changing the task",
        previous_state=first.state,
        bindings=RunBindings.embedded(working_state_observer=observe),
    )
    assert second.output_or_raise() == "done"
    assert len(observations) == count + 1
    baseline = observations[-1]
    assert baseline.run_id != observations[0].run_id
    assert baseline.revision == 1
    assert baseline.tasks is not None and len(baseline.tasks.tasks) == 1
    assert baseline.tasks == observations[count - 1].tasks

"""Root-only Goal continuation policy and checkpointed progress.

The Agent audits its own work. A completion marker is a protocol result, not an
independent verifier's certification. Ordinary output and native execution remain
owned by Harness and Pydantic AI.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any, Literal
from uuid import uuid4

from a13n_harness import HarnessState
from a13n_harness.capabilities.context import ContextRestoredEvent
from a13n_harness.context import AgentContext
from a13n_harness.environment.models import EnvironmentAction
from a13n_harness.environment.providers import BoundEnvironment
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextHistory,
    ModelContextNext,
    ModelContextPlacement,
    ModelContextProjection,
    ModelContextProjectionRequest,
)
from a13n_harness.state import AgentContextStateSnapshot, CapabilityState
from a13n_harness.usage import RunUsageSummary, UsageSnapshot
from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import RunContext
from pydantic_ai.messages import AgentStreamEvent, ModelRequest, ModelResponse, TextContent, UserPromptPart
from pydantic_ai.models import ModelRequestContext

from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.goal_prompts import (
    activation_guidance,
    goal_check_prompt,
    goal_reference,
    goal_update_prompt,
    has_blocked_marker,
    has_completion_marker,
    post_restore_audit_prompt,
)
from a13n_harness_ui.thread_files import ThreadFiles

GOAL_CAPABILITY_ID = "a13n.harness-ui.goal"
GOAL_STATE_VERSION = "1"
_GOAL_GUIDANCE_SOURCE = "a13n-harness-ui.goal-guidance"
_GOAL_UPDATE_SOURCE = "a13n-harness-ui.goal-update"
GoalMode = Literal["normal", "goal"]
GoalStatus = Literal[
    "working",
    "checking",
    "auditing",
    "suspended",
    "waiting",
    "verified",
    "blocked",
    "max_iterations",
    "cancelled",
    "error",
    "unverified_stop",
]


class GoalView(BaseModel):
    """Detached Goal progress; saved progress alone never proves live execution."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    objective: str = Field(min_length=1)
    goal_id: str | None = None
    revision: int = Field(default=1, ge=1)
    delivered_revision: int = Field(default=0, ge=0)
    goal_file_path: str | None = None
    iteration: int = Field(default=0, ge=0)
    max_iterations: int = 10
    status: GoalStatus = "working"
    needs_restore_audit: bool = False
    restore_source: str | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    usage_id: str | None = None
    usage_input_base: int = Field(default=0, ge=0)
    usage_output_base: int = Field(default=0, ge=0)

    @property
    def active(self) -> bool:
        return self.status in {"working", "checking", "auditing", "suspended", "waiting"}


class GoalState(GoalView):
    """Checkpoint-only diff baseline; public GoalView serialization excludes it."""

    delivered_objective: str | None = None

    def public_view(self) -> GoalView:
        return GoalView.model_validate(self.model_dump(exclude={"delivered_objective"}))


def revised_goal(goal: GoalState, objective: str, *, expected_revision: int, expected_goal_id: str | None) -> GoalState:
    if (
        not goal.active
        or expected_revision != goal.revision
        or (expected_goal_id is None and goal.status in {"working", "checking", "auditing"})
        or (expected_goal_id is not None and goal.goal_id != expected_goal_id)
    ):
        raise StoreConflictError("The Goal changed. Reload it before saving.", code="goal_edit_conflict")
    return goal.model_copy(
        update={
            "goal_id": goal.goal_id or f"goal_{uuid4().hex}",
            "objective": objective,
            "revision": goal.revision + 1,
        }
    )


async def project_goal(goal: GoalState, files: ThreadFiles, thread_id: str) -> GoalState:
    goal_id = goal.goal_id or f"goal_{uuid4().hex}"
    path = await files.project_goal(thread_id, goal_id, goal.revision, goal.objective)
    return goal.model_copy(update={"goal_id": goal_id, "goal_file_path": path})


def saved_goal(state: HarnessState) -> GoalState | None:
    entry = state.agent_context_state.get(GOAL_CAPABILITY_ID)
    if entry is None:
        return None
    if entry.version != GOAL_STATE_VERSION:
        raise ValueError("Unsupported Goal state version")
    return GoalState.model_validate(entry.data)


def with_goal(state: HarnessState, goal: GoalView | None) -> HarnessState:
    """Replace only the Goal namespace, preserving messages and other owners."""
    entries = state.agent_context_state.entries
    if goal is None:
        entries.pop(GOAL_CAPABILITY_ID, None)
    else:
        entries[GOAL_CAPABILITY_ID] = CapabilityState(version=GOAL_STATE_VERSION, data=goal.model_dump(mode="json"))
    return state.model_copy(update={"agent_context_state": AgentContextStateSnapshot(entries=entries)})


@dataclass(frozen=True, slots=True)
class GoalContinuation:
    prompt: str
    revision: int
    audit_epoch: int | None = None
    counts_iteration: bool = True


class GoalCapability(AbstractModelContextCapability):
    """Enqueue native continuations only at the outer Run's final text boundary."""

    id = GOAL_CAPABILITY_ID

    def __init__(
        self,
        goal: GoalView | None,
        *,
        changed: Callable[[GoalView], Awaitable[None]] | None = None,
        should_wait_for_workers: Callable[[], Awaitable[bool]] | None = None,
        initial_input: bool = False,
        files: ThreadFiles | None = None,
        thread_id: str | None = None,
    ) -> None:
        self.goal = goal if isinstance(goal, GoalState) or goal is None else GoalState.model_validate(goal.model_dump())
        self._initial_input = initial_input or (goal is not None and goal.goal_id is None and goal.revision == 1)
        self._files = files
        self._thread_id = thread_id
        self._file_root: str | None = None
        self.view_enabled = False
        self.acp_reads_host_files = False
        self._editing_closed = False
        self._offered_goal: GoalState | None = None
        self._reply_revision = 0
        self._audit_epoch = self._request_audit_epoch = 0
        self._changed = changed
        self._should_wait_for_workers = should_wait_for_workers
        self._active_run_id: str | None = None
        self._completion_candidate = False
        self._input_base = goal.input_tokens if goal is not None else 0
        self._output_base = goal.output_tokens if goal is not None else 0

    async def configure_file_access(self, environment: BoundEnvironment) -> None:
        if self._files is None or self._thread_id is None:
            return
        root = self._files.directory(self._thread_id).as_posix()
        if self.acp_reads_host_files:
            self._file_root = root
        elif self.view_enabled and any(
            mount.name == "thread-files"
            and {EnvironmentAction.FILE_READ_TEXT, EnvironmentAction.FILE_STAT} <= mount.permission_ceiling.operations
            for mount in environment.snapshot.mounts
        ):
            await environment.resolve_files(root, alias="thread-files")
            self._file_root = root

    def readable_path(self, goal: GoalView) -> str | None:
        if self._file_root is None or goal.goal_file_path is None:
            return None
        path = f"{self._file_root}/{goal.goal_file_path}"
        return path if self.acp_reads_host_files else f'{path} (view alias="thread-files")'

    async def edit(self, objective: str, *, expected_revision: int, expected_goal_id: str | None) -> GoalState:
        current = self.offered_goal()
        if current is None or self._editing_closed or current.status not in {"working", "checking", "auditing"}:
            raise StoreConflictError("The active Goal is no longer editable.", code="goal_edit_conflict")
        updated = revised_goal(
            current, objective, expected_revision=expected_revision, expected_goal_id=expected_goal_id
        )
        if self._files is not None and self._thread_id is not None:
            updated = await project_goal(updated, self._files, self._thread_id)
        # File I/O can overlap model progress; preserve the current phase, usage and audit.
        current = self.offered_goal()
        if current is None or self._editing_closed or current.status not in {"working", "checking", "auditing"}:
            raise StoreConflictError("The active Goal is no longer editable.", code="goal_edit_conflict")
        self._completion_candidate = False
        accepted = current.model_copy(
            update={
                "goal_id": updated.goal_id,
                "revision": updated.revision,
                "objective": updated.objective,
                "goal_file_path": updated.goal_file_path,
            }
        )
        self.goal = accepted
        if self._changed is not None:
            await self._changed(accepted.public_view())
        return accepted

    def request_blocks(
        self, history: ModelContextHistory, offered: GoalState | None, *, fresh_session: bool = False
    ) -> tuple[ModelContextBlock, ...]:
        blocks: list[ModelContextBlock] = []
        if offered is not None or history.has_identity(_GOAL_GUIDANCE_SOURCE, None):
            guidance = ModelContextBlock(
                source_id=_GOAL_GUIDANCE_SOURCE,
                placement=ModelContextPlacement.REQUEST_EPILOGUE,
                content=activation_guidance(coordinator=self._should_wait_for_workers is not None)
                if offered is not None
                else "Goal mode is inactive.",
            )
            if not history.matches_latest(guidance):
                blocks.append(guidance)
        if offered is not None and (fresh_session or offered.delivered_revision < offered.revision):
            path = self.readable_path(offered)
            initial = self._initial_input and offered.revision == 1
            if not initial or path is not None:
                text = (
                    f"The current objective is {goal_reference(offered.revision, path)}."
                    if initial
                    else goal_update_prompt(
                        offered.objective,
                        offered.revision,
                        path,
                        offered.delivered_revision,
                        None if fresh_session else offered.delivered_objective,
                    )
                )
                blocks.append(
                    ModelContextBlock(
                        source_id=_GOAL_UPDATE_SOURCE,
                        placement=ModelContextPlacement.REQUEST_EPILOGUE,
                        content=text,
                    )
                )
        return tuple(blocks)

    def offered_goal(self) -> GoalState | None:
        return self.goal if self.goal is not None and self.goal.active else None

    async def wrap_model_context(
        self, ctx: RunContext[AgentContext], request: ModelContextProjectionRequest, handler: ModelContextNext
    ) -> ModelContextProjection:
        projection = await handler(request)
        if ctx.run_id != self._active_run_id:
            return projection
        self._offered_goal = self.offered_goal()
        return replace(
            projection, blocks=(*projection.blocks, *self.request_blocks(request.history, self._offered_goal))
        )

    def confirm_reply(self, offered: GoalState | None, audit_epoch: int) -> None:
        """Advance only the watermark belonging to the settled request's objective."""
        if offered is None or self.goal is None or not self.goal.active:
            return
        self._initial_input = False
        self._reply_revision = offered.revision
        if offered.revision > self.goal.delivered_revision:
            self.goal = self.goal.model_copy(
                update={
                    "delivered_revision": offered.revision,
                    "delivered_objective": offered.objective if audit_epoch == self._audit_epoch else None,
                }
            )

    @property
    def audit_epoch(self) -> int:
        return self._audit_epoch

    async def wrap_run(self, ctx: RunContext[AgentContext], *, handler: Callable[[], Awaitable[Any]]) -> Any:
        if self._active_run_id is not None:
            return await handler()
        self._active_run_id = ctx.run_id
        try:
            if self.goal is not None and self.goal.active:
                if self.goal.status == "suspended":
                    self.goal = self.goal.model_copy(update={"status": "working"})
                await self.configure_file_access(ctx.deps.environment)
                snapshot = ctx.deps.usage_snapshot
                self._usage(snapshot.summary, snapshot.usage_id)
                await self._publish(ctx)
            result = await handler()
            self._editing_closed = True
            if self._completion_candidate and self.goal is not None:
                self.goal = self.goal.model_copy(update={"status": "verified"})
                await self._publish(ctx)
            return result
        finally:
            self._editing_closed = True
            self._active_run_id = None

    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if ctx.run_id == self._active_run_id:
            self._editing_closed = False
            goal = self.offered_goal()
            self._offered_goal = goal if self._initial_input and goal is not None and goal.revision == 1 else None
            self._request_audit_epoch = self._audit_epoch
        await self.before_reply(ctx)
        return request_context

    async def after_model_request(
        self,
        ctx: RunContext[AgentContext],
        *,
        request_context: ModelRequestContext,
        response: ModelResponse,
    ) -> ModelResponse:
        del request_context
        if ctx.run_id == self._active_run_id and self.goal is not None and self.goal.active:
            if self._offered_goal is not None:
                previous = self.goal
                self.confirm_reply(self._offered_goal, self._request_audit_epoch)
                if self.goal != previous:
                    snapshot = ctx.deps.usage_snapshot
                    self._usage(snapshot.summary, snapshot.usage_id)
                    await self._publish(ctx)
                    return response
            await self.save_progress(ctx)
        return response

    async def before_reply(self, ctx: RunContext[AgentContext]) -> None:
        if ctx.run_id == self._active_run_id and self.goal is not None:
            # A later request invalidates a final text candidate without consuming Goal budget.
            if self._completion_candidate or self.goal.status == "waiting":
                self._completion_candidate = False
                self.goal = self.goal.model_copy(update={"status": "working"})
                await self._publish(ctx)
            await self.save_progress(ctx)

    async def save_progress(self, ctx: RunContext[AgentContext]) -> None:
        """Retain active progress and accrued usage at a continuation boundary."""
        previous = self.goal
        snapshot = ctx.deps.usage_snapshot
        self._usage(snapshot.summary, snapshot.usage_id)
        if self.goal != previous:
            await self._publish(ctx)
        else:
            await self._save(ctx)

    async def on_event(self, ctx: RunContext[AgentContext], *, event: AgentStreamEvent) -> None:
        if isinstance(event, ContextRestoredEvent):
            await self.observe_restore(ctx, event.source)

    async def observe_restore(self, ctx: RunContext[AgentContext], source: str) -> None:
        if ctx.run_id == self._active_run_id and self.goal is not None and self.goal.active:
            self._audit_epoch += 1
            self.goal = self.goal.model_copy(
                update={
                    "needs_restore_audit": True,
                    "restore_source": source,
                    "delivered_objective": None,
                }
            )
            await self._publish(ctx)

    async def after_output_process(self, ctx: RunContext[AgentContext], *, output_context: Any, output: Any) -> Any:
        # Plain text bypasses native validate hooks. The process hook is the
        # final output boundary shared with ordinary Agent output validators.
        del output_context
        if ctx.run_id == self._active_run_id and not ctx.partial_output and isinstance(output, str):
            enqueued = False

            def enqueue(plan: GoalContinuation) -> None:
                nonlocal enqueued
                enqueued = True
                continuation = TextContent(plan.prompt, metadata={"display": False, "source_id": GOAL_CAPABILITY_ID})
                if ctx.enqueue(ModelRequest(parts=[UserPromptPart([continuation])]), priority="asap") is None:
                    raise RuntimeError("Goal continuation could not be enqueued")
                self.commit_continuation(plan)

            await self.after_reply(ctx, output, enqueue)
            if not enqueued and (plan := self.revision_retry()) is not None:
                enqueue(plan)
            if not enqueued:
                # A later hook can await before the Run settles. This reply can no
                # longer schedule another request for an edit accepted in that gap.
                self._editing_closed = True
        return output

    def revision_retry(self) -> GoalContinuation | None:
        goal = self.offered_goal()
        if goal is not None and self._reply_revision < goal.revision:
            return GoalContinuation("Continue with the revised Goal.", goal.revision, counts_iteration=False)
        return None

    def commit_continuation(self, plan: GoalContinuation) -> None:
        if not plan.counts_iteration or self.goal is None or not self.goal.active:
            return
        audit = plan.audit_epoch is not None
        satisfies_audit = audit and plan.audit_epoch == self._audit_epoch and plan.revision == self.goal.revision
        self.goal = self.goal.model_copy(
            update={
                "iteration": self.goal.iteration + 1,
                "status": "auditing" if audit else "checking",
                "needs_restore_audit": False if satisfies_audit else self.goal.needs_restore_audit,
                "restore_source": None if satisfies_audit else self.goal.restore_source,
            }
        )

    async def after_reply(
        self, ctx: RunContext[AgentContext], output: str, continue_with: Callable[[GoalContinuation], None]
    ) -> None:
        """Plan a continuation; the caller owns whether the prompt is actually sent."""
        goal = self.offered_goal()
        if ctx.run_id != self._active_run_id or goal is None:
            return
        marker = has_completion_marker(output)
        blocked = has_blocked_marker(output)
        workers = (
            not (marker or blocked)
            and self._should_wait_for_workers is not None
            and await self._should_wait_for_workers()
        )
        goal = self.offered_goal()
        if goal is None:
            return
        if self._reply_revision < goal.revision:
            # An edit superseded this reply. The next request carries the latest objective.
            self._completion_candidate = False
            continue_with(GoalContinuation("Continue with the revised Goal.", goal.revision, counts_iteration=False))
        elif blocked:
            self._completion_candidate = False
            self.goal = goal.model_copy(update={"status": "blocked"})
        elif marker and not goal.needs_restore_audit:
            self._completion_candidate = True
            self.goal = goal.model_copy(update={"status": "checking"})
        elif workers:
            self._completion_candidate = False
            self.goal = goal.model_copy(update={"status": "waiting"})
        elif goal.iteration >= goal.max_iterations:
            self.goal = goal.model_copy(update={"status": "max_iterations"})
        else:
            audit = marker and goal.needs_restore_audit
            prompt = (
                post_restore_audit_prompt(goal.objective, goal.restore_source, goal.revision, self.readable_path(goal))
                if audit
                else goal_check_prompt(goal.objective, goal.revision, self.readable_path(goal))
            )
            continue_with(GoalContinuation(prompt, goal.revision, self._audit_epoch if audit else None))
        self._usage(ctx.deps.usage_snapshot.summary, ctx.deps.usage_snapshot.usage_id)
        await self._publish(ctx)

    async def finish(
        self,
        state: HarnessState,
        *,
        status: Literal["completed", "suspended", "cancelled", "failed"],
        usage: RunUsageSummary | None = None,
    ) -> HarnessState:
        """Finalize the portable candidate before the Host publishes its head."""
        self._editing_closed = True
        if self.goal is None:
            return await to_thread.run_sync(with_goal, state, None)
        snapshot = await to_thread.run_sync(UsageSnapshot.from_state, state)
        if snapshot is not None:
            self._usage(snapshot.summary, snapshot.usage_id)
        elif usage is not None:
            self._usage(usage)
        if self.goal.active or (self.goal.status == "verified" and status in {"failed", "cancelled"}):
            terminal: dict[str, GoalStatus] = {
                "completed": "waiting" if self.goal.status == "waiting" else "unverified_stop",
                "suspended": "suspended",
                "cancelled": "cancelled",
                "failed": "error",
            }
            self.goal = self.goal.model_copy(update={"status": terminal[status]})
        if self._changed is not None:
            await self._changed(self.goal.public_view())
        return await to_thread.run_sync(with_goal, state, self.goal)

    def _usage(self, usage: RunUsageSummary, usage_id: str | None = None) -> None:
        if self.goal is None:
            return
        input_base, output_base = self._input_base, self._output_base
        if usage_id is not None:
            if self.goal.usage_id == usage_id:
                input_base, output_base = self.goal.usage_input_base, self.goal.usage_output_base
            else:
                input_base, output_base = self.goal.input_tokens, self.goal.output_tokens
        self.goal = self.goal.model_copy(
            update={
                "input_tokens": input_base + usage.input_tokens,
                "output_tokens": output_base + usage.output_tokens,
                "usage_id": usage_id,
                "usage_input_base": input_base,
                "usage_output_base": output_base,
            }
        )

    async def _save(self, ctx: RunContext[AgentContext]) -> None:
        if self.goal is not None:
            await ctx.deps.state.write(GOAL_CAPABILITY_ID, self.goal, version=GOAL_STATE_VERSION)

    async def _publish(self, ctx: RunContext[AgentContext]) -> None:
        await self._save(ctx)
        if self.goal is not None and self._changed is not None:
            await self._changed(self.goal.public_view())

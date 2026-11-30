"""Opt-in controls for independent conversations, using the normal execution use cases."""

from datetime import datetime
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from a13n_service.infra.http import IdempotencyValue
from a13n_service.infra.ids import ObjectId
from a13n_service.infra.labels import Labels
from a13n_service.platform_tools import ToolContext as PlatformContext
from a13n_service.platform_tools import definition
from a13n_service.runs import runs, submit
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import (
    Delivery,
    EntryStatus,
    InitialMounts,
    Message,
    MessagePayload,
    NewThread,
    RunStatus,
    SessionCreate,
    SessionTitle,
    Submitted,
    TextPart,
)

type ToolContext = PlatformContext[Runtime]


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: ObjectId
    agent_revision_id: ObjectId | None = None
    message: Annotated[str, Field(min_length=1, max_length=65536)]
    idempotency_key: IdempotencyValue

    def payload(self) -> MessagePayload:
        return MessagePayload(content=(TextPart(type="text", text=self.message),))


class CreateThread(MessageInput):
    session_id: ObjectId | None = None
    title: SessionTitle | None = None
    labels: Labels = Field(default_factory=dict)
    environments: InitialMounts = ()

    @model_validator(mode="after")
    def new_or_existing_session(self) -> Self:
        if self.session_id is not None and (self.title is not None or self.labels):
            raise ValueError("title and labels describe a new session and cannot be combined with session_id")
        return self


class SendMessage(MessageInput):
    thread_id: ObjectId
    delivery: Delivery = "steer"


class SubmissionReceipt(BaseModel):
    session_id: str
    thread_id: str
    entry_id: str
    entry_status: EntryStatus
    run_id: str | None
    run_status: RunStatus | None

    @classmethod
    def of(cls, submitted: Submitted) -> Self:
        return cls(
            session_id=submitted.thread.session_id,
            thread_id=submitted.thread.id,
            entry_id=submitted.entry.id,
            entry_status=submitted.entry.status,
            run_id=submitted.run.id if submitted.run else None,
            run_status=submitted.run.status if submitted.run else None,
        )


class InterruptionReceipt(BaseModel):
    run_id: str
    thread_id: str
    status: RunStatus
    cancel_requested_at: datetime | None


async def create_thread(ctx: ToolContext, *, body: CreateThread) -> SubmissionReceipt:
    """Create an independent thread and submit its first text message using the selected Agent.

    Omit session_id to create a session with optional title and labels. environments selects existing
    initial mounts; otherwise the Agent's normal environment defaults apply. No caller history,
    headers or subagent relationship is copied. Keep idempotency_key unchanged when retrying the
    same request. The receipt means submission, not completion; run_id may be null while queued.
    Use get_thread, get_run and list_run_items to follow progress and read results.
    """
    result, _ = await submit.create_thread(
        ctx.runtime,
        ctx.actor,
        ctx.workspace_id,
        NewThread(
            agent_id=body.agent_id,
            agent_revision_id=body.agent_revision_id,
            payload=body.payload(),
            session_id=body.session_id,
            session=SessionCreate(title=body.title, labels=body.labels)
            if body.title is not None or body.labels
            else None,
            environments=body.environments,
        ),
        request_key=body.idempotency_key,
    )
    return SubmissionReceipt.of(result)


async def send_thread_message(ctx: ToolContext, *, body: SendMessage) -> SubmissionReceipt:
    """Submit text to an existing thread using the selected Agent and normal inbox rules.

    steer may join a compatible active Run; next_run queues for a later Run. A waiting Run still
    needs its normal resolution. Reuse idempotency_key only for the same request. A receipt confirms
    submission, not completion; run_id may be null. Read the entry and thread to follow queued work.
    """
    result, _ = await submit.submit_message(
        ctx.runtime,
        ctx.actor,
        ctx.workspace_id,
        body.thread_id,
        Message(
            agent_id=body.agent_id,
            agent_revision_id=body.agent_revision_id,
            payload=body.payload(),
            delivery=body.delivery,
        ),
        request_key=body.idempotency_key,
    )
    return SubmissionReceipt.of(result)


async def interrupt_run(ctx: ToolContext, *, run_id: ObjectId) -> InterruptionReceipt:
    """Cancel an accepted Run or request that a running Run stop at a safe boundary.

    Repeating an interruption is harmless; other sealed outcomes, including waiting, conflict.
    This does not archive the thread: later explicit input may start another Run. Use get_run
    to confirm cancellation; cancel_requested_at alone means the stop was requested.
    """
    result = await runs.interrupt(ctx.runtime, ctx.actor, ctx.workspace_id, run_id)
    return InterruptionReceipt(
        run_id=result.id,
        thread_id=result.thread_id,
        status=result.status,
        cancel_requested_at=result.cancel_requested_at,
    )


TOOLS = (
    definition(create_thread, group="execution_control", effect="write"),
    definition(send_thread_message, group="execution_control", effect="write"),
    definition(interrupt_run, group="execution_control", effect="write"),
)

"""A thread's queued input: append under capacity, pending-only edits, steer assignment and disposition.

Writes run inside the caller's transaction with the thread lock held. Input usage
is the count and bytes of pending plus assigned entries; `_overflow` is the only place that compares it with
the thread's limits.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from a13n_harness.configuration import RunConfiguration
from pydantic import BaseModel, JsonValue
from sqlalchemy import Select, and_, case, exists, func, or_, select, text, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from a13n_service.execution_policy import matches
from a13n_service.infra.db import after_commit, now
from a13n_service.infra.errors import IDEMPOTENCY_KEY_REUSED, ServiceError, conflict, invalid, not_found, rate_limited
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.telemetry import meter
from a13n_service.resources.agents import stored
from a13n_service.runs.schemas import (
    EntryUpdate,
    EntryView,
    Failure,
    Message,
    RequestContext,
    RunOptions,
    RunOptionsInput,
    canonical_json,
)
from a13n_service.runs.tables import InboxEntryRow, RunRow, ThreadRow, ToolExecutionRow
from a13n_service.settings import Control
from a13n_service.tenancy.authorize import ExecutionAuthority, same_authority

type RequestKind = Literal["thread", "message", "fork", "child_message"]

OUTSTANDING = ("pending", "assigned")
PAUSED_RUN_STATUSES = ("failed", "cancelled")
WAIT = meter.create_histogram(
    "a13n.inbox.wait",
    unit="s",
    description="Entry creation to each committed assignment, including business blocking and reassignments",
    explicit_bucket_boundaries_advisory=(0.1, 1, 5, 15, 60, 300, 1800, 3600, 14400, 86400),
)


@dataclass(frozen=True, slots=True)
class Request:
    """Replay evidence for an idempotent message command, stored on the entry it creates."""

    key: str
    kind: RequestKind
    target: str
    digest: str

    @classmethod
    def of(cls, key: str, kind: RequestKind, target: str, body: BaseModel) -> "Request":
        # Keep the digest encoding stable for existing idempotency keys across wire schema changes.
        fields = body.model_dump(mode="json")
        if isinstance(body, Message):
            fields["payload"] = fields.pop("input")
        digest = hashlib.sha256(canonical_json([kind, target, fields])).hexdigest()
        return cls(key=key, kind=kind, target=target, digest=digest)

    @classmethod
    def for_child_message(cls, run_id: str, call_id: str, thread_id: str, payload: dict[str, JsonValue]) -> "Request":
        # Public Idempotency-Key headers are printable ASCII without spaces, so only Service can use this namespace.
        key = "child message " + hashlib.sha256(canonical_json([run_id, call_id])).hexdigest()
        digest = hashlib.sha256(canonical_json(payload)).hexdigest()
        return cls(key, "child_message", thread_id, digest)


def payload_size(payload: dict[str, JsonValue]) -> int:
    return len(canonical_json(payload))


async def _overflow(
    session: AsyncSession, thread_id: str, control: Control, *, adding: int, growth: int
) -> dict[str, int] | None:
    """The thread's input usage when `adding` entries and `growth` bytes would exceed its limits, else None."""
    count, size = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(InboxEntryRow.size), 0)).where(
                InboxEntryRow.thread_id == thread_id, InboxEntryRow.status.in_(OUTSTANDING)
            )
        )
    ).one()
    if count + adding <= control.inbox_count and size + growth <= control.inbox_bytes:
        return None
    return {"count": int(count), "bytes": int(size)}


async def has_room(session: AsyncSession, thread_id: str, control: Control, *, adding: int, growth: int) -> bool:
    return await _overflow(session, thread_id, control, adding=adding, growth=growth) is None


async def require_capacity(
    session: AsyncSession, thread_id: str, control: Control, *, adding: int, growth: int
) -> None:
    if (usage := await _overflow(session, thread_id, control, adding=adding, growth=growth)) is not None:
        limits = {"limit_count": control.inbox_count, "limit_bytes": control.inbox_bytes}
        raise rate_limited("Thread inbox is full", 1, {**usage, **limits})


async def find_request(session: AsyncSession, workspace_id: str, principal_id: str, key: str) -> InboxEntryRow | None:
    return await session.scalar(
        select(InboxEntryRow).where(
            InboxEntryRow.workspace_id == workspace_id,
            InboxEntryRow.principal_id == principal_id,
            InboxEntryRow.request_key == key,
        )
    )


def check_replay(entry: InboxEntryRow, request: Request) -> None:
    """A reused key must name the same operation, target and canonical body; pending edits never change it."""
    if (entry.request_kind, entry.request_target, entry.request_digest) != (
        request.kind,
        request.target,
        request.digest,
    ):
        raise conflict("request", request.key, IDEMPOTENCY_KEY_REUSED)


async def _next_position(session: AsyncSession, thread_id: str) -> int:
    highest = await session.scalar(select(func.max(InboxEntryRow.position)).where(InboxEntryRow.thread_id == thread_id))
    return (highest or 0) + 1


async def append_message(
    session: AsyncSession,
    thread: ThreadRow,
    message: Message,
    *,
    principal_id: str,
    authority: ExecutionAuthority,
    request: Request | None,
    control: Control,
    schedule_occurrence_id: str | None = None,
    app_id: str | None = None,
) -> InboxEntryRow:
    payload = message.input.model_dump(mode="json")
    size = payload_size(payload)
    await require_capacity(session, thread.id, control, adding=1, growth=size)
    entry = InboxEntryRow(
        id=new_object_id("inb"),
        organization_id=thread.organization_id,
        workspace_id=thread.workspace_id,
        thread_id=thread.id,
        schedule_occurrence_id=schedule_occurrence_id,
        app_id=app_id,
        kind="message",
        delivery=message.delivery,
        position=await _next_position(session, thread.id),
        principal_id=principal_id,
        authority=authority.model_dump(mode="json"),
        input=payload,
        size=size,
        agent_id=message.agent_id,
        agent_revision_id=message.agent_revision_id,
        options=message.options.model_dump(mode="json"),
        request_key=request.key if request else None,
        request_digest=request.digest if request else None,
        request_kind=request.kind if request else None,
        request_target=request.target if request else None,
        status="pending",
    )
    session.add(entry)
    await session.flush()
    return entry


def child_result(child_thread: ThreadRow, child_run: RunRow) -> dict[str, JsonValue]:
    """What the spawning thread reads about one of its sealed child runs, and the edge that delegated it."""
    return {
        "child_run_id": child_run.id,
        "subagent": child_thread.subagent,
        "status": child_run.status,
        "output": child_run.output,
        "failure": child_run.failure,
    }


async def append_child_result(
    session: AsyncSession, thread: ThreadRow, child_run: RunRow, origin_run: RunRow, payload: dict[str, JsonValue]
) -> InboxEntryRow:
    """The one result entry of a sealed child run; the caller found room for `payload` under the thread lock."""
    entry = InboxEntryRow(
        id=new_object_id("inb"),
        organization_id=thread.organization_id,
        workspace_id=thread.workspace_id,
        thread_id=thread.id,
        kind="child_result",
        delivery="steer",
        position=await _next_position(session, thread.id),
        principal_id=origin_run.principal_id,
        authority=origin_run.authority,
        input=payload,
        size=payload_size(payload),
        options={},
        child_run_id=child_run.id,
        origin_run_id=origin_run.id,
        status="pending",
    )
    session.add(entry)
    await session.flush()
    return entry


async def append_child_message(
    session: AsyncSession,
    thread: ThreadRow,
    origin: RunRow,
    payload: dict[str, JsonValue],
    request: Request,
    control: Control,
) -> InboxEntryRow:
    await require_capacity(session, thread.id, control, adding=1, growth=payload_size(payload))
    return await _append_notice(session, thread, origin, payload, kind="child_message", request=request)


async def append_tool_result(
    session: AsyncSession, thread: ThreadRow, origin: RunRow, payload: dict[str, JsonValue]
) -> InboxEntryRow:
    """Append a completion hint after the caller reserves capacity under the Thread lock."""
    return await _append_notice(session, thread, origin, payload, kind="tool_result")


async def append_browser_handback(
    session: AsyncSession, thread: ThreadRow, origin: RunRow, payload: dict[str, JsonValue]
) -> InboxEntryRow:
    return await _append_notice(session, thread, origin, payload, kind="browser_handback")


async def append_desktop_handback(
    session: AsyncSession, thread: ThreadRow, origin: RunRow, payload: dict[str, JsonValue]
) -> InboxEntryRow:
    return await _append_notice(session, thread, origin, payload, kind="desktop_handback")


async def _append_notice(
    session: AsyncSession,
    thread: ThreadRow,
    origin: RunRow,
    payload: dict[str, JsonValue],
    *,
    kind: Literal["tool_result", "browser_handback", "desktop_handback", "child_message"],
    request: Request | None = None,
) -> InboxEntryRow:
    entry = InboxEntryRow(
        id=new_object_id("inb"),
        organization_id=thread.organization_id,
        workspace_id=thread.workspace_id,
        thread_id=thread.id,
        kind=kind,
        delivery="steer",
        position=await _next_position(session, thread.id),
        principal_id=origin.principal_id,
        authority=origin.authority,
        input=payload,
        size=payload_size(payload),
        options={},
        origin_run_id=origin.id,
        request_key=request.key if request else None,
        request_digest=request.digest if request else None,
        request_kind=request.kind if request else None,
        request_target=request.target if request else None,
        status="pending",
    )
    session.add(entry)
    await session.flush()
    return entry


async def get_entry(session: AsyncSession, thread: ThreadRow, entry_id: str, *, lock: bool = False) -> InboxEntryRow:
    query = select(InboxEntryRow).where(InboxEntryRow.thread_id == thread.id, InboxEntryRow.id == entry_id)
    entry = await session.scalar(query.with_for_update() if lock else query)
    if entry is None:
        raise not_found("inbox_entry", entry_id)
    return entry


def _require_pending(entry: InboxEntryRow) -> None:
    if entry.status != "pending":
        raise conflict("inbox_entry", entry.id, f"entry_{entry.status}")


async def editable_entry(session: AsyncSession, thread: ThreadRow, entry_id: str, *, editor_id: str) -> InboxEntryRow:
    """The locked pending message, when `editor_id` submitted it.

    An entry runs under its submitter's frozen authority, so only that principal may change what it asks for.
    """
    entry = await get_entry(session, thread, entry_id, lock=True)
    _require_pending(entry)
    if entry.kind != "message":
        raise conflict("inbox_entry", entry.id, "not_a_message")
    if entry.principal_id != editor_id:
        raise ServiceError("forbidden", "Only the principal that submitted an entry can edit it", {"id": entry.id})
    return entry


def edited(entry: InboxEntryRow, change: EntryUpdate, *, previous_options: RunOptionsInput) -> Message:
    """The message a pending entry becomes with `change` applied; an explicit null revision unpins it."""
    return Message.model_validate(
        {
            "delivery": entry.delivery,
            "input": entry.input,
            "agent_id": entry.agent_id,
            "agent_revision_id": entry.agent_revision_id,
            "options": previous_options,
            **change.model_dump(),
        }
    )


async def edit_entry(
    session: AsyncSession, thread: ThreadRow, entry: InboxEntryRow, message: Message, *, control: Control
) -> None:
    """Replace an editable entry's content with `message`; its payload bytes are rechecked against capacity."""
    payload = message.input.model_dump(mode="json")
    size = payload_size(payload)
    await require_capacity(session, thread.id, control, adding=0, growth=size - entry.size)
    entry.input, entry.size, entry.delivery = payload, size, message.delivery
    entry.agent_revision_id, entry.options = message.agent_revision_id, message.options.model_dump(mode="json")
    await session.flush()


async def withdraw_entry(session: AsyncSession, thread: ThreadRow, entry_id: str, *, at: datetime) -> InboxEntryRow:
    """Withdrawal keeps a tombstone, so the request key can never be reused for different input."""
    entry = await get_entry(session, thread, entry_id, lock=True)
    _require_pending(entry)
    entry.status, entry.finished_at = "withdrawn", at
    await session.flush()
    return entry


async def withdraw_pending(session: AsyncSession, thread: ThreadRow, *, at: datetime) -> None:
    await session.execute(
        update(InboxEntryRow)
        .where(InboxEntryRow.thread_id == thread.id, InboxEntryRow.status == "pending")
        .values(status="withdrawn", finished_at=at)
    )


async def reorder(session: AsyncSession, thread: ThreadRow, entry_ids: Sequence[str]) -> None:
    """The order names exactly the pending entries; they keep their set of positions in the new order."""
    pending = (
        await session.scalars(
            select(InboxEntryRow)
            .where(InboxEntryRow.thread_id == thread.id, InboxEntryRow.status == "pending")
            .order_by(InboxEntryRow.position)
            .with_for_update()
        )
    ).all()
    if {entry.id for entry in pending} != set(entry_ids) or len(pending) != len(entry_ids):
        raise invalid("entry_ids", "must list exactly the pending entries")
    positions = [entry.position for entry in pending]
    by_id = {entry.id: entry for entry in pending}
    await session.execute(text("SET CONSTRAINTS uq_inbox_entries_thread_id_position DEFERRED"))
    for position, entry_id in zip(positions, entry_ids, strict=True):
        by_id[entry_id].position = position
    await session.flush()


BACKGROUND_NOTICES = frozenset({"tool_result", "child_result", "child_message", "desktop_handback"})


def auto_startable():
    return ~and_(
        InboxEntryRow.kind.in_(BACKGROUND_NOTICES),
        exists().where(RunRow.id == InboxEntryRow.origin_run_id, RunRow.trigger == "realtime"),
    )


def external_response():
    return and_(InboxEntryRow.kind == "tool_result", InboxEntryRow.input["external_notice"].as_string().is_not(None))


def entry_view_query() -> Select[InboxEntryRow, str | None]:
    # An active Run occupies the Thread normally. Only an idle waiting or paused Run blocks its inbox.
    previous = aliased(RunRow)
    blocker = case(
        (
            and_(
                InboxEntryRow.status == "pending",
                ThreadRow.archived_at.is_(None),
                ThreadRow.current_run_id.is_(None),
                or_(
                    previous.status == "waiting",
                    and_(previous.status.in_(PAUSED_RUN_STATUSES), ~and_(auto_startable(), external_response())),
                ),
            ),
            previous.id,
        ),
        else_=None,
    )
    return (
        select(InboxEntryRow, blocker)
        .join(ThreadRow, ThreadRow.id == InboxEntryRow.thread_id)
        .outerjoin(previous, previous.id == ThreadRow.last_run_id)
        .execution_options(populate_existing=True)
    )


def entry_view(entry: InboxEntryRow, blocked_by_run_id: str | None) -> EntryView:
    return stored.read(EntryView, entry, kind="inbox_entry", id=entry.id).model_copy(
        update={"blocked_by_run_id": blocked_by_run_id}
    )


async def read_entry_view(session: AsyncSession, thread_id: str, entry_id: str) -> EntryView:
    query = entry_view_query().where(InboxEntryRow.thread_id == thread_id, InboxEntryRow.id == entry_id)
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise not_found("inbox_entry", entry_id)
    entry, blocker = row
    return entry_view(entry, blocker)


async def pending_entries(
    session: AsyncSession,
    thread_id: str,
    *,
    limit: int,
    kinds: frozenset[str] | None = None,
    auto_start: bool = False,
    external_only: bool = False,
) -> Sequence[InboxEntryRow]:
    """The first `limit` eligible pending entries in position order."""
    query = select(InboxEntryRow).where(InboxEntryRow.thread_id == thread_id, InboxEntryRow.status == "pending")
    if auto_start:
        query = query.where(auto_startable())
    if kinds is not None:
        query = query.where(InboxEntryRow.kind.in_(kinds))
    if external_only:
        query = query.where(external_response())
    return (await session.scalars(query.order_by(InboxEntryRow.position).limit(limit).with_for_update())).all()


def fail(entry: InboxEntryRow, failure: Failure, *, at: datetime) -> None:
    entry.status, entry.failure, entry.finished_at = "failed", failure.model_dump(), at


async def fail_assigned(session: AsyncSession, run_id: str, entry_id: str, failure: Failure, *, at: datetime) -> None:
    """Fail one entry assigned to the run; entries its checkpoints consumed are unaffected."""
    await session.execute(
        update(InboxEntryRow)
        .where(
            InboxEntryRow.id == entry_id,
            InboxEntryRow.assigned_run_id == run_id,
            InboxEntryRow.status == "assigned",
        )
        .values(status="failed", failure=failure.model_dump(), finished_at=at)
    )


def assign(session: AsyncSession, entry: InboxEntryRow, run: RunRow, *, at: datetime) -> None:
    entry.status, entry.assigned_run_id = "assigned", run.id
    seconds = max(0, (at - entry.created_at).total_seconds())

    async def recorded() -> None:
        WAIT.record(seconds)

    after_commit(session, recorded)


def steers_into(entry: InboxEntryRow, run: RunRow, origin: RunRow | None) -> bool:
    """A steer can retain, but never change, accepted configuration and request context.

    A steer that gives no options (the defaults) joins whatever options the run started with. Options it gives
    compare as submitted on ordinary Runs. Snapshot Runs use their resolved options, including inherited limits.
    """
    if entry.kind in {"browser_handback", "desktop_handback"}:
        return (
            origin is not None
            and (origin.id == run.id or origin.sealed_at is not None)
            and origin.principal_id == run.principal_id
            and same_authority(origin.authority, run.authority)
            and (
                any(
                    item.get("browser_id") == entry.input["browser_id"] and item in run.frozen_browser_bindings
                    for item in origin.frozen_browser_bindings
                )
                if entry.kind == "browser_handback"
                else (origin.trigger == "realtime") == (run.trigger == "realtime")
                and entry.input["mount"] in origin.environment_mounts
                and entry.input["mount"] in run.environment_mounts
            )
        )
    if entry.kind in {"child_result", "child_message", "tool_result"}:
        # The origin must be this run or a sealed one this run continues: its spawning call was committed before the
        # child could exist, so it is in the origin's last checkpoint.
        return origin is not None and (origin.id == run.id or origin.sealed_at is not None)
    options = stored.require(RunOptionsInput, entry.options, kind="inbox_entry", id=entry.id)
    accepted = stored.require(RunOptions, run.options, kind="run", id=run.id)
    return compatible_steer(entry, options, run, accepted)


def compatible_steer(
    entry: InboxEntryRow | Message, options: RunOptionsInput, run: RunRow, accepted: RunOptions
) -> bool:
    """Use the same submitted choices to select the receiving Run at validation and assignment."""
    configuration = accepted.configuration or RunConfiguration()
    requested_output = options.overrides.output_spec if options.overrides else None
    accepted_output = accepted.overrides.output_spec if accepted.overrides else None
    # Default steer options may inherit execution settings but cannot change how a message completes.
    if requested_output != accepted_output:
        return False
    return (
        entry.delivery == "steer"
        and entry.agent_id == run.agent_id
        and entry.agent_revision_id in {None, run.agent_revision_id}
        and (
            options.configuration is None
            or options.configuration.resolve(configuration.private_network_access) == configuration
        )
        and matches(accepted.execution, options.execution)
        and (options.context is None or options.context == (accepted.context or RequestContext()))
        and (
            options.model_copy(update={"configuration": None, "execution": None, "context": None}) == type(options)()
            or options.digest() == run.options_digest
        )
    )


async def assign_steers(
    session: AsyncSession,
    thread: ThreadRow,
    run: RunRow,
    *,
    max_count: int,
    max_bytes: int,
    scan: int,
    kinds: frozenset[str] | None = None,
    at: datetime | None = None,
) -> list[InboxEntryRow]:
    """A bounded FIFO batch of compatible pending entries for the next model request of `run`.

    Incompatible entries stay pending for a later run and take no part in the batch's budget.
    """
    candidates = await pending_entries(session, thread.id, limit=scan, kinds=kinds)
    if not candidates:
        return []
    origins = await _origins(session, candidates)
    chosen: list[InboxEntryRow] = []
    size = 0
    current = at if at is not None else await now(session)
    for entry in candidates:
        if not steers_into(entry, run, origins.get(entry.origin_run_id or "")):
            continue
        # A deployment can lower its steering budget after a message was admitted. Do not block later steers.
        if entry.kind == "child_message" and entry.size > max_bytes:
            fail(
                entry,
                Failure(code="steer_too_large", message="The subagent message exceeds the steering byte limit"),
                at=current,
            )
            continue
        if len(chosen) == max_count or size + entry.size > max_bytes:
            break
        assign(session, entry, run, at=current)
        chosen.append(entry)
        size += entry.size
    await session.flush()
    return chosen


async def _origins(session: AsyncSession, entries: Sequence[InboxEntryRow]) -> dict[str, RunRow]:
    ids = {entry.origin_run_id for entry in entries if entry.origin_run_id is not None}
    if not ids:
        return {}
    return {run.id: run for run in await session.scalars(select(RunRow).where(RunRow.id.in_(ids)))}


async def assigned_entries(session: AsyncSession, run_id: str) -> Sequence[InboxEntryRow]:
    return (
        await session.scalars(
            select(InboxEntryRow)
            .where(InboxEntryRow.assigned_run_id == run_id, InboxEntryRow.status == "assigned")
            .order_by(InboxEntryRow.position)
        )
    ).all()


async def consume(
    session: AsyncSession,
    run_id: str,
    entry_ids: Sequence[str],
    *,
    checkpoint_seq: int,
    at: datetime,
    result_retention_seconds: int,
) -> None:
    if not entry_ids:
        return
    consumed = await session.execute(
        update(InboxEntryRow)
        .where(
            InboxEntryRow.assigned_run_id == run_id,
            InboxEntryRow.status == "assigned",
            InboxEntryRow.id.in_(entry_ids),
        )
        .values(status="consumed", incorporated_checkpoint_seq=checkpoint_seq, finished_at=at)
        .returning(InboxEntryRow.thread_id, InboxEntryRow.kind, InboxEntryRow.input)
    )
    results = [(thread_id, payload["execution_id"]) for thread_id, kind, payload in consumed if kind == "tool_result"]
    if results:
        # Enqueueing a hint is not consumption. Its checkpoint incorporation and
        # the result's short reread deadline commit in this same transaction.
        await session.execute(
            update(ToolExecutionRow)
            .where(
                tuple_(ToolExecutionRow.thread_id, ToolExecutionRow.id).in_(results),
                ToolExecutionRow.completed_at.is_not(None),
                ToolExecutionRow.first_delivered_at.is_(None),
            )
            .values(
                first_delivered_at=at,
                expires_at=func.least(ToolExecutionRow.expires_at, at + timedelta(seconds=result_retention_seconds)),
            )
        )


async def release_assigned(session: AsyncSession, thread: ThreadRow, run: RunRow, *, at: datetime) -> None:
    """Seal disposition of the entries assigned to `run` and not incorporated: completed/waiting return them to
    pending, or withdraw them like the rest of an archived thread's pending input; failure fails them.

    Consumed entries stay consumed either way: they record committed incorporation, not successful work.
    """
    values: dict[str, object]
    if run.trigger == "realtime" and run.status in {"failed", "cancelled"}:
        notices = update(InboxEntryRow).where(
            InboxEntryRow.assigned_run_id == run.id,
            InboxEntryRow.status == "assigned",
            InboxEntryRow.kind.in_(BACKGROUND_NOTICES),
        )
        await session.execute(
            notices.values(status="pending", assigned_run_id=None)
            if thread.archived_at is None
            else notices.values(status="withdrawn", finished_at=at)
        )
    if run.status in {"completed", "waiting"}:
        values = (
            {"status": "pending", "assigned_run_id": None}
            if thread.archived_at is None
            else {"status": "withdrawn", "finished_at": at}
        )
    else:
        values = {
            "status": "failed",
            "finished_at": at,
            "failure": Failure(code="run_ended", message=f"The assigned run was {run.status}").model_dump(),
        }
    await session.execute(
        update(InboxEntryRow)
        .where(InboxEntryRow.assigned_run_id == run.id, InboxEntryRow.status == "assigned")
        .values(**values)
    )

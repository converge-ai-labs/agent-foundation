"""Authorized, versioned Schedule configuration and durable recurring delegation."""

import hashlib
from datetime import datetime
from typing import Literal

from pydantic import ValidationError
from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_provenance import AppProvenance
from a13n_service.infra.db import advisory_lock, assign, now, short_session, transaction
from a13n_service.infra.errors import IDEMPOTENCY_KEY_REUSED, ServiceError, conflict, invalid, rate_limited
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.agents import stored
from a13n_service.resources.agents.validation import validate_config
from a13n_service.resources.memories.schemas import SessionMemorySettings
from a13n_service.resources.memories.service import resolve_memory
from a13n_service.resources.rows import audit_row, copy_name
from a13n_service.runs.accept import run_revision
from a13n_service.runs.inbox import payload_size
from a13n_service.runs.memories.mounts import mount_memories
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schedules import lifecycle, queries, webhooks
from a13n_service.runs.schedules.calendar import Calendar
from a13n_service.runs.schedules.schemas import (
    OnceSchedule,
    Schedule,
    ScheduleConfig,
    ScheduleCreate,
    ScheduleDuplicate,
    ScheduleInvocation,
    SchedulePreview,
    SchedulePreviewRequest,
    ScheduleRule,
    ScheduleTarget,
    ScheduleTime,
    ScheduleUpdate,
)
from a13n_service.runs.schedules.tables import ScheduleRow
from a13n_service.runs.schemas import canonical_json
from a13n_service.runs.sessions import find_session, new_session, require_conversation
from a13n_service.runs.threads import get_thread, new_thread, require_open
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, WorkspaceScope, authorize, execution_authority


def request_digest(command: str, target: str, body: object) -> str:
    return hashlib.sha256(canonical_json([command, target, body])).hexdigest()


def require_owner(row: ScheduleRow, actor: Principal) -> None:
    if row.created_by_id != actor.id:
        raise ServiceError(
            "forbidden", "Only the Schedule creator may start or change its work", {"reason": "schedule_owner_required"}
        )


def require_editable(row: ScheduleRow) -> None:
    if row.state in {"archived", "completed"}:
        raise conflict("schedule", row.id, row.state)


def time_values(rule: ScheduleRule) -> dict[str, object]:
    if isinstance(rule, OnceSchedule):
        return {"schedule_type": "once", "run_at": rule.run_at, "cron_expression": None, "timezone": None}
    return {
        "schedule_type": "cron",
        "run_at": None,
        "cron_expression": Calendar.parse(rule.expression, rule.timezone).expression,
        "timezone": rule.timezone,
    }


def first_fire(rule: ScheduleRule, after: datetime) -> datetime:
    if isinstance(rule, OnceSchedule):
        if rule.run_at <= after:
            raise invalid("schedule.run_at", "must_be_in_future")
        return rule.run_at
    return Calendar.parse(rule.expression, rule.timezone).next(after)


async def validate_invocation(
    session: AsyncSession,
    runtime: Runtime,
    actor: Principal,
    scope: WorkspaceScope,
    invocation: ScheduleInvocation,
    authority: ExecutionAuthority,
) -> None:
    authorize(actor, scope, "run", authority=authority)
    revision, overrides = await run_revision(
        session,
        runtime,
        actor,
        scope,
        invocation.agent_id,
        invocation.agent_revision_id,
        invocation.options.overrides,
        authority=authority,
    )
    # Overrides already pass the complete configuration validator in run_revision.
    if overrides is None:
        await validate_config(
            session,
            actor,
            scope,
            revision.agent_id,
            revision.config,
            registry=runtime.registry,
            plugins=runtime.plugins,
            max_agent_skills=runtime.settings.control.max_agent_skills,
            verb="run",
            authority=authority,
            held=revision.config,
            pin_connection_tools=False,
        )
    if payload_size(invocation.payload.model_dump(mode="json")) > runtime.settings.control.inbox_bytes:
        raise invalid("invocation.payload", "inbox_bytes_exceeded")
    if len(invocation.memories) > runtime.settings.memory.mounts_per_thread:
        raise invalid("invocation.memories", "memory_mount_limit")
    for mount in invocation.memories:
        await resolve_memory(
            session, actor, scope, mount.memory_id, verb="run", authority=authority, registry=runtime.registry
        )


def _require_invocation_target(invocation: ScheduleInvocation, *, new_thread: bool) -> None:
    if not new_thread:
        if invocation.environments:
            raise invalid("invocation.environments", "requires_new_thread_target")
        if invocation.browser_binding is not None or invocation.browser_bindings:
            field = "browser_binding" if invocation.browser_binding is not None else "browser_bindings"
            raise invalid(f"invocation.{field}", "requires_new_thread_target")


async def resolve_target(
    session: AsyncSession,
    runtime: Runtime,
    actor: Principal,
    scope: WorkspaceScope,
    target: ScheduleTarget,
    invocation: ScheduleInvocation,
    *,
    provenance: AppProvenance | None = None,
) -> tuple[str, str | None]:
    _require_invocation_target(invocation, new_thread=target.mode == "new_thread")
    if target.thread_id is not None:
        thread = await get_thread(session, scope.workspace_id, target.thread_id)
        require_open(thread)
        if provenance and not provenance.matches_owner(thread):
            raise conflict("thread", thread.id, "app_owner_mismatch")
        if target.session_id is not None and target.session_id != thread.session_id:
            raise invalid("target.session_id", "thread_session_mismatch")
        return thread.session_id, thread.id
    if target.session_id is not None:
        owner = await find_session(session, scope.workspace_id, target.session_id)
        require_conversation(owner)
        if not (provenance.matches_owner(owner) if provenance else owner.app_id is None):
            raise conflict("session", owner.id, "app_managed_session" if provenance is None else "app_owner_mismatch")
    else:
        owner = new_session(scope.organization_id, scope.workspace_id, actor.id, provenance=provenance)
        owner.memory = SessionMemorySettings(enabled=False).model_dump(mode="json")
        session.add(owner)
        await session.flush()
    if target.mode == "new_thread":
        return owner.id, None
    thread = new_thread(owner, mcp_headers={})
    session.add(thread)
    await session.flush()
    await mount_memories(
        session, thread, invocation.memories, limit=runtime.settings.memory.mounts_per_thread, registry=runtime.registry
    )
    return owner.id, thread.id


async def create(
    runtime: Runtime, actor: Principal, workspace_id: str, body: ScheduleCreate, *, request_key: str
) -> tuple[Schedule, bool]:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        return await create_in_transaction(session, runtime, actor, scope, body, request_key=request_key)


async def duplicate(
    runtime: Runtime, actor: Principal, workspace_id: str, schedule_id: str, body: ScheduleDuplicate
) -> Schedule:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        authorize(actor, scope, "read")
        row = await queries.find(session, scope.workspace_id, schedule_id)
        if row.state == "archived":
            raise conflict(row.KIND, row.id, "archived")
        source = queries.view(row)
        try:
            copy = ScheduleCreate(
                name=body.name or copy_name(source.name, 128),
                description=body.description if "description" in body.model_fields_set else source.description,
                labels=source.labels if body.labels is None else body.labels,
                schedule=source.schedule,
                max_lateness_seconds=source.max_lateness_seconds,
                invocation=source.invocation,
                target=body.target or source.target,
                state="paused",
            )
        except ValidationError as error:
            raise invalid("schedule", error.errors(include_input=False)[0]["msg"]) from None
        result, _ = await create_in_transaction(
            session, runtime, actor, scope, copy, request_key=new_object_id("sch"), source_id=row.id
        )
        return result


async def create_in_transaction(
    session: AsyncSession,
    runtime: Runtime,
    actor: Principal,
    scope: WorkspaceScope,
    body: ScheduleCreate,
    *,
    request_key: str,
    source_id: str | None = None,
    provenance: AppProvenance | None = None,
) -> tuple[Schedule, bool]:
    authority = execution_authority(actor, scope)
    digest = request_digest(
        "schedule.create" if source_id is None else "schedule.duplicate",
        source_id or scope.workspace_id,
        body.model_dump(mode="json"),
    )
    # Both the quota and replay arbitration belong to this workspace. No tentative Session is needed by a loser.
    await advisory_lock(session, "schedules", scope.workspace_id)
    found = await session.scalar(
        select(ScheduleRow).where(
            ScheduleRow.workspace_id == scope.workspace_id,
            ScheduleRow.created_by_id == actor.id,
            ScheduleRow.create_request_key == request_key,
        )
    )
    if found is not None:
        if found.create_request_digest != digest or (found.app_id, found.app_context) != (
            (provenance.app_id, provenance.app_context) if provenance else (None, None)
        ):
            raise conflict("request", request_key, IDEMPOTENCY_KEY_REUSED)
        return queries.view(found), False
    count = await session.scalar(
        select(func.count())
        .select_from(ScheduleRow)
        .where(
            ScheduleRow.workspace_id == scope.workspace_id,
            ScheduleRow.state != "archived",
        )
    )
    if (count or 0) >= runtime.settings.schedules.max_per_workspace:
        raise rate_limited(
            "Workspace Schedule limit reached",
            60,
            {"kind": "schedule_limit", "limit": runtime.settings.schedules.max_per_workspace},
        )
    await validate_invocation(session, runtime, actor, scope, body.invocation, authority)
    current = await now(session)
    # A paused copy of a one-time Schedule can be retimed before enabling it.
    future = (
        None
        if source_id is not None and isinstance(body.schedule, OnceSchedule)
        else first_fire(body.schedule, current)
    )
    session_id, thread_id = await resolve_target(
        session, runtime, actor, scope, body.target, body.invocation, provenance=provenance
    )
    row = ScheduleRow(
        id=new_object_id("sch"),
        app_id=provenance.app_id if provenance else None,
        app_context=provenance.app_context if provenance else None,
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        session_id=session_id,
        thread_id=thread_id,
        name=body.name,
        description=body.description,
        labels=dict(body.labels),
        state=body.state,
        pause_reason="manual" if body.state == "paused" else None,
        **time_values(body.schedule),
        max_lateness_seconds=body.max_lateness_seconds,
        invocation=body.invocation.model_dump(mode="json"),
        principal_id=actor.id,
        authority=authority.model_dump(mode="json"),
        created_by_id=actor.id,
        updated_by_id=actor.id,
        create_request_key=request_key,
        create_request_digest=digest,
        next_fire_at=future if body.state == "enabled" else None,
    )
    session.add(row)
    if source_id is None:
        audit_row(session, actor, row, "create", {"session_id": session_id})
    else:
        audit_row(session, actor, row, "duplicate", {"source_id": source_id, "session_id": session_id})
    await session.flush()
    if row.state == "enabled":
        await webhooks.schedule_changed(session, runtime, row, current)
    return queries.view(row), True


async def update(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    schedule_id: str,
    body: ScheduleUpdate,
    *,
    if_match: str | None,
) -> Schedule:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await queries.find(session, scope.workspace_id, schedule_id, lock=True)
        require_owner(row, actor)
        authority = ExecutionAuthority.model_validate(row.authority)
        authorize(actor, scope, "write", authority=authority)
        authorize(actor, scope, "run", authority=authority)
        require_match(if_match, row.id, row.version)
        require_editable(row)
        config = stored.require(
            ScheduleConfig,
            {
                **queries.view(row).model_dump(mode="json", include=set(ScheduleConfig.model_fields)),
                **body.model_dump(mode="json", exclude_unset=True, exclude={"target"}),
            },
            kind="schedule",
            id=row.id,
        )
        await validate_invocation(session, runtime, actor, scope, config.invocation, authority)
        current = await now(session)
        values = {
            "name": config.name,
            "description": config.description,
            "labels": dict(config.labels),
            **time_values(config.schedule),
            "max_lateness_seconds": config.max_lateness_seconds,
            "invocation": config.invocation.model_dump(mode="json"),
        }
        if body.target is not MISSING:
            if row.app_id is not None:
                raise conflict("schedule", row.id, "app_managed_schedule_target")
            session_id, thread_id = await resolve_target(
                session,
                runtime,
                actor,
                scope,
                body.target,
                config.invocation,
            )
            values.update(session_id=session_id, thread_id=thread_id)
        else:
            _require_invocation_target(config.invocation, new_thread=row.thread_id is None)
        changed = [name for name, value in values.items() if getattr(row, name) != value]
        if not changed:
            return queries.view(row)
        timing_changed = bool(
            set(changed)
            & {"schedule_type", "run_at", "cron_expression", "timezone", "max_lateness_seconds", "invocation"}
        )
        if timing_changed:
            after = max(current, row.last_processed_fire_at) if row.last_processed_fire_at else current
            first_fire(config.schedule, after)
            await lifecycle.cancel_pending(session, runtime, row, current, "schedule_changed")
            await lifecycle.close_due(session, runtime, row, current, "schedule_changed")
        assign(row, values)
        if timing_changed:
            row.next_fire_at = lifecycle.next_fire(row, current) if row.state == "enabled" else None
        row.updated_by_id = actor.id
        audit_row(session, actor, row, "update", {"session_id": row.session_id, "fields": list(changed)})
        await session.flush()
        return queries.view(row)


async def transition(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    schedule_id: str,
    command: Literal["enable", "pause", "archive"],
    *,
    if_match: str | None,
) -> Schedule:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        row = await queries.find(session, scope.workspace_id, schedule_id, lock=True)
        authority = ExecutionAuthority.model_validate(row.authority)
        if command == "enable":
            require_owner(row, actor)
            authorize(actor, scope, "write", authority=authority)
            authorize(actor, scope, "run", authority=authority)
        require_match(if_match, row.id, row.version)
        if row.state == "archived" and command == "archive":
            return queries.view(row)
        if command != "archive":
            require_editable(row)
        current = await now(session)
        previous_state = (row.state, row.pause_reason)
        cancelled = None
        if command == "enable":
            await validate_invocation(
                session,
                runtime,
                actor,
                scope,
                stored.require(ScheduleInvocation, row.invocation, kind="schedule", id=row.id),
                authority,
            )
            if row.state == "enabled":
                return queries.view(row)
            after = max(current, row.last_processed_fire_at) if row.last_processed_fire_at else current
            row.next_fire_at = first_fire(lifecycle.rule(row), after)
            row.state, row.pause_reason = "enabled", None
        else:
            reason = "schedule_paused" if command == "pause" else "schedule_archived"
            cancelled = await lifecycle.cancel_pending(session, runtime, row, current, reason)
            await lifecycle.close_due(session, runtime, row, current, reason)
            row.next_fire_at = None
            row.state = "paused" if command == "pause" else "archived"
            row.pause_reason = "manual" if command == "pause" else None
            row.archived_at = current if command == "archive" else None
        row.updated_by_id = actor.id
        if previous_state != (row.state, row.pause_reason):
            await webhooks.schedule_changed(session, runtime, row, current)
        audit_row(session, actor, row, command, {"session_id": row.session_id, "cancelled_occurrence_id": cancelled})
        await session.flush()
        return queries.view(row)


async def preview(
    runtime: Runtime, actor: Principal, workspace_id: str, body: SchedulePreviewRequest
) -> SchedulePreview:
    async with short_session(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "read")
    if isinstance(body.schedule, OnceSchedule):
        instant = body.schedule.run_at
        return SchedulePreview(items=[ScheduleTime(utc=instant, local=instant)] if instant > body.after else [])
    calendar = Calendar.parse(body.schedule.expression, body.schedule.timezone)
    current, items = body.after, []
    for _ in range(body.count):
        current = calendar.next(current)
        items.append(ScheduleTime(utc=current, local=current.astimezone(calendar.timezone)))
    return SchedulePreview(items=items)

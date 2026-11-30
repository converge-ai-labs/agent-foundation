"""Source evidence and Inbox input remain atomic across cancellation and uncertain commit responses."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from a13n_service.infra.db import short_session
from a13n_service.runs import submit
from a13n_service.runs.connector_events import dispatch as events
from a13n_service.runs.connector_events.tables import EventRow
from a13n_service.runs.connector_events.triggers.operations import perform
from a13n_service.runs.schedules import dispatch as schedules
from a13n_service.runs.schedules.tables import OccurrenceRow
from a13n_service.runs.tables import InboxEntryRow, ThreadRow
from sqlalchemy import func, select

from .test_connector_events import create, new_thread_target, receive
from .test_connector_events import source as source
from .test_schedule_dispatch import schedule_for, trigger

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("kind", ["schedule", "event"])
@pytest.mark.parametrize("failure", ["cancel", "commit_response_lost"])
async def test_submission_recovers_without_duplicate_input(
    source, scripted_model, runs_kit, monkeypatch, kind, failure
):
    service = source.service
    if kind == "schedule":
        schedule, _ = await schedule_for(service, scripted_model, runs_kit)
        occurrence = await trigger(service, schedule, runs_kit)
        owner, row_type, row_id = schedules, OccurrenceRow, occurrence["id"]

        async def deliver():
            await schedules.process(service.runtime, schedule["id"])

        prepare_owner, prepare_name = schedules, "prepare_thread"
    else:
        target = await new_thread_target(source, runs_kit, scripted_model)
        subscription = await create(source, target=target)
        await perform(service.runtime, subscription["id"])
        owner, row_type, row_id = events, EventRow, await receive(source)

        async def deliver():
            await events.deliver(service.runtime, row_id)

        prepare_owner, prepare_name = submit, "create_thread_in_transaction"

    if failure == "cancel":
        original = getattr(prepare_owner, prepare_name)

        async def cancelled(*args, **kwargs):
            await original(*args, **kwargs)
            raise asyncio.CancelledError

        with monkeypatch.context() as patch:
            patch.setattr(prepare_owner, prepare_name, cancelled)
            with pytest.raises(asyncio.CancelledError):
                await deliver()
        async with short_session(service.runtime.storage) as session:
            row = await session.get_one(row_type, row_id)
            if isinstance(row, EventRow):
                assert row.state == "pending" and row.attempts == 0 and row.inbox_id is None
            else:
                assert row.status == "pending" and row.dispatch_attempts == 0 and row.entry_id is None
            assert await session.scalar(select(func.count()).select_from(InboxEntryRow)) == 0
            assert await session.scalar(select(func.count()).select_from(ThreadRow)) == 0
        await deliver()
    else:
        original_transaction = owner.transaction
        first = True

        @asynccontextmanager
        async def lost_response(storage):
            nonlocal first
            async with original_transaction(storage) as session:
                yield session
            if first:
                first = False
                raise TimeoutError("commit response lost")

        with monkeypatch.context() as patch:
            patch.setattr(owner, "transaction", lost_response)
            await deliver()

    # Replays and later scans see the durable receipt, even if the last commit acknowledgement was lost.
    await deliver()
    async with short_session(service.runtime.storage) as session:
        row = await session.get_one(row_type, row_id)
        if isinstance(row, EventRow):
            assert row.state == "submitted" and row.failure is None and row.attempts == 0
        else:
            assert row.status == "submitted" and row.last_error is None and row.dispatch_attempts == 1
        assert await session.scalar(select(func.count()).select_from(InboxEntryRow)) == 1
        assert await session.scalar(select(func.count()).select_from(ThreadRow)) == 1

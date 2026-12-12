"""Schedule and Occurrence state added to the ordinary Session stream."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from a13n_service.runs.schedules.lifecycle import rule
from a13n_service.runs.schedules.schemas import OccurrenceSummary, ScheduleRule, ScheduleState
from a13n_service.runs.schedules.tables import OccurrenceRow, ScheduleRow
from a13n_service.runs.session_state import Scope


class Configuration(BaseModel):
    id: str
    session_id: str
    name: str
    state: ScheduleState
    pause_reason: str | None
    version: int
    principal_id: str
    schedule: ScheduleRule
    max_lateness_seconds: int


class Progress(BaseModel):
    next_fire_at: datetime | None
    pending_occurrence_id: str | None
    last_occurrence_id: str | None


class ScheduleEvent(BaseModel):
    session_id: str
    schedule_id: str
    configuration: Configuration
    progress: Progress


class OccurrenceEvent(BaseModel):
    session_id: str
    schedule_id: str
    occurrence: OccurrenceSummary


@dataclass(frozen=True, slots=True)
class Snapshot:
    schedules: list[ScheduleEvent]
    occurrences: list[OccurrenceEvent]
    occurrence_versions: dict[str, int] = field(default_factory=dict)


async def snapshots(
    session: AsyncSession,
    scopes: Sequence[Scope],
    *,
    known: Mapping[Scope, Mapping[str, int]] | None = None,
) -> dict[Scope, Snapshot]:
    """Read compact state in one snapshot; on refresh, expand only new or changed Occurrences."""
    pairs = [(scope.workspace_id, scope.session_id) for scope in scopes]
    schedules = await session.scalars(
        select(ScheduleRow)
        .options(defer(ScheduleRow.invocation), defer(ScheduleRow.authority))
        .where(tuple_(ScheduleRow.workspace_id, ScheduleRow.session_id).in_(pairs))
    )
    scope_filter = tuple_(OccurrenceRow.workspace_id, OccurrenceRow.session_id).in_(pairs)
    order = (OccurrenceRow.created_at, OccurrenceRow.id)
    occurrence_query = select(OccurrenceRow).options(defer(OccurrenceRow.snapshot), defer(OccurrenceRow.authority))
    result = {scope: Snapshot(schedules=[], occurrences=[]) for scope in scopes}
    if known is None:
        occurrences = await session.scalars(occurrence_query.where(scope_filter).order_by(*order))
    else:
        versions = await session.execute(
            select(OccurrenceRow.workspace_id, OccurrenceRow.session_id, OccurrenceRow.id, OccurrenceRow.version)
            .where(scope_filter)
            .order_by(*order)
        )
        changed = []
        for workspace_id, session_id, occurrence_id, version in versions:
            scope = Scope(workspace_id, session_id)
            result[scope].occurrence_versions[occurrence_id] = version
            if known.get(scope, {}).get(occurrence_id) != version:
                changed.append(occurrence_id)
        occurrences = await session.scalars(occurrence_query.where(OccurrenceRow.id.in_(changed))) if changed else ()
    for item in occurrences:
        snapshot = result[Scope(item.workspace_id, item.session_id)]
        snapshot.occurrence_versions[item.id] = item.version
        snapshot.occurrences.append(
            OccurrenceEvent(
                session_id=item.session_id,
                schedule_id=item.schedule_id,
                occurrence=OccurrenceSummary.model_validate(item),
            )
        )
    for row in schedules:
        result[Scope(row.workspace_id, row.session_id)].schedules.append(
            ScheduleEvent(
                session_id=row.session_id,
                schedule_id=row.id,
                configuration=Configuration.model_validate(
                    dict(
                        id=row.id,
                        name=row.name,
                        state=row.state,
                        pause_reason=row.pause_reason,
                        version=row.version,
                        session_id=row.session_id,
                        principal_id=row.principal_id,
                        schedule=rule(row),
                        max_lateness_seconds=row.max_lateness_seconds,
                    )
                ),
                progress=Progress(
                    next_fire_at=row.next_fire_at,
                    pending_occurrence_id=row.pending_occurrence_id,
                    last_occurrence_id=row.last_occurrence_id,
                ),
            )
        )
    return {scope: snapshot for scope, snapshot in result.items() if snapshot.schedules or snapshot.occurrence_versions}

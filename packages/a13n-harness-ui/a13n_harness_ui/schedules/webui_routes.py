"""Owner-only Schedule commands and projections on the WebUI listener."""

from collections.abc import Callable
from typing import Annotated

from fastapi import FastAPI, Query, Response

from .controller import ScheduleController
from .models import (
    OccurrencePage,
    OccurrenceView,
    PreviewRequest,
    PreviewView,
    ScheduleCreate,
    SchedulePage,
    ScheduleReadBatch,
    ScheduleStatus,
    ScheduleSummary,
    ScheduleUpdate,
    ScheduleView,
)


def register_schedule_routes(server: FastAPI, schedules: Callable[[], ScheduleController]) -> None:
    @server.get("/api/schedules", response_model=SchedulePage)
    async def list_schedules(
        status: ScheduleStatus | None = None,
        thread_id: str | None = None,
        project_id: str | None = None,
        cursor: Annotated[str | None, Query(max_length=180)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> SchedulePage:
        return await schedules().repository.list(
            status=status, thread_id=thread_id, project_id=project_id, cursor=cursor, limit=limit
        )

    @server.post("/api/schedules", response_model=ScheduleView, status_code=201)
    async def create_schedule(command: ScheduleCreate) -> ScheduleView:
        return await schedules().create(command)

    @server.get("/api/schedules/summary", response_model=ScheduleSummary)
    async def schedule_summary() -> ScheduleSummary:
        return await schedules().repository.summary()

    @server.post("/api/schedules/preview", response_model=PreviewView)
    async def preview_schedule(command: PreviewRequest) -> PreviewView:
        return await schedules().preview(command.rule)

    @server.post("/api/schedules/mark-read", status_code=204)
    async def mark_schedule_occurrences_read(command: ScheduleReadBatch) -> Response:
        controller = schedules()
        await controller.repository.mark_read(command.occurrences)
        controller.changed()
        return Response(status_code=204)

    @server.get("/api/schedules/{schedule_id}", response_model=ScheduleView)
    async def schedule(schedule_id: str) -> ScheduleView:
        return await schedules().repository.get(schedule_id)

    @server.patch("/api/schedules/{schedule_id}", response_model=ScheduleView)
    async def update_schedule(schedule_id: str, command: ScheduleUpdate) -> ScheduleView:
        return await schedules().update(schedule_id, command)

    @server.delete("/api/schedules/{schedule_id}", status_code=204)
    async def delete_schedule(schedule_id: str, stop_active: bool = False) -> Response:
        await schedules().delete(schedule_id, stop_active=stop_active)
        return Response(status_code=204)

    @server.post("/api/schedules/{schedule_id}/run-now", response_model=OccurrenceView, status_code=202)
    async def run_schedule_now(schedule_id: str) -> OccurrenceView:
        return await schedules().run_now(schedule_id)

    @server.get("/api/schedules/{schedule_id}/occurrences", response_model=OccurrencePage)
    async def schedule_occurrences(
        schedule_id: str,
        cursor: Annotated[str | None, Query(max_length=180)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> OccurrencePage:
        return await schedules().repository.history(schedule_id, cursor=cursor, limit=limit)

    @server.get("/api/schedules/{schedule_id}/occurrences/{occurrence_id}", response_model=OccurrenceView)
    async def schedule_occurrence(schedule_id: str, occurrence_id: str) -> OccurrenceView:
        return await schedules().repository.occurrence(schedule_id, occurrence_id)

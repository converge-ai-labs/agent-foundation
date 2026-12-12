"""The runs HTTP surface: sessions and their stream, threads, their inbox and stream, and runs."""

import asyncio
from collections.abc import AsyncGenerator
from typing import Annotated, Literal

from a13n_harness.mcp_inputs import McpInputResponse
from a13n_stream_protocol.display import ItemKind, ItemState
from a13n_stream_protocol.interactions import McpElicitation
from fastapi import APIRouter, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.types import Message as ASGIMessage
from starlette.types import Receive, Scope, Send

from a13n_service.infra import reads
from a13n_service.infra.errors import ServiceError, invalid
from a13n_service.infra.http import (
    NO_SAFE_READ_RETRY,
    IdempotencyKey,
    IfMatch,
    PageLimit,
    etag_responses,
    mcp_operation,
    tagged,
)
from a13n_service.resources.agents import read_views as agent_reads
from a13n_service.runs import (
    archive,
    authors,
    entries,
    item_reads,
    listings,
    read_views,
    resume,
    runs,
    sessions,
    stream,
    submit,
    threads,
)
from a13n_service.runs import thread_stream as thread_streams
from a13n_service.runs.display import StreamPosition
from a13n_service.runs.mcp_apps import service as mcp_apps
from a13n_service.runs.mcp_apps.schemas import AppResource, AppResourceRead, AppToolCall, AppToolResult, OpenedApp
from a13n_service.runs.requests import CurrentRuntime
from a13n_service.runs.schemas import (
    Attempts,
    AttemptView,
    EntryKind,
    EntryPage,
    EntryStatus,
    EntryUpdate,
    EntryView,
    Fork,
    InboxOrder,
    Message,
    MessageAuthorQuery,
    MessageAuthors,
    NewThread,
    Resume,
    RunAgent,
    RunContent,
    RunItems,
    RunLabels,
    RunPage,
    RunQuery,
    RunSummary,
    RunSummaryQuery,
    RunView,
    SessionCreate,
    SessionPage,
    SessionQuery,
    SessionUpdate,
    SessionView,
    Submitted,
    ThreadDetail,
    ThreadNavigationPage,
    ThreadPage,
    ThreadRunPage,
    ThreadUpdate,
    ThreadView,
    context_response,
)
from a13n_service.runs.tool_executions import mcp as mcp_inputs
from a13n_service.tenancy.requests import Actor, Credential, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["runs"])
STREAM_SEND_SECONDS = 15


class _SendTimeout(Exception):
    pass


class _StreamResponse(StreamingResponse):
    def __init__(self, events: AsyncGenerator[str]):
        super().__init__(
            events,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
        self.events = events

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_bounded(message: ASGIMessage) -> None:
            try:
                async with asyncio.timeout(STREAM_SEND_SECONDS):
                    await send(message)
            except TimeoutError as error:
                raise _SendTimeout from error

        try:
            await super().__call__(scope, receive, send_bounded)
        except* _SendTimeout:
            # Older ASGI servers run send and disconnect handling in a task group.
            pass
        finally:
            await self.events.aclose()


def _created(response: Response, result: tuple[Submitted, bool]) -> Submitted:
    """201 when this call created the entry, 200 when it replayed an earlier call with the same key."""
    receipt, created = result
    response.status_code = 201 if created else 200
    tagged(response, receipt.thread)
    return receipt


# Sessions


@router.get(
    "/sessions",
    response_model=SessionPage | read_views.SessionSummaryPage,
    openapi_extra=mcp_operation("read"),
)
async def list_sessions(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    query: Annotated[SessionQuery, Query()],
) -> SessionPage | read_views.SessionSummaryPage:
    return await sessions.list_sessions(runtime.storage, actor, workspace_id, query)


@router.post("/sessions", response_model=SessionView, status_code=201, responses=etag_responses(201))
async def create_session(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, body: SessionCreate, actor: Actor
) -> SessionView:
    return tagged(response, await sessions.create_session(runtime.storage, actor, workspace_id, body))


@router.get(
    "/sessions/{session_id}",
    response_model=SessionView,
    openapi_extra=mcp_operation("read"),
    responses=etag_responses(),
)
async def get_session(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, session_id: str, actor: Actor
) -> SessionView:
    return tagged(response, await sessions.get_session(runtime.storage, actor, workspace_id, session_id))


@router.patch("/sessions/{session_id}", response_model=SessionView, responses=etag_responses())
async def update_session(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    session_id: str,
    body: SessionUpdate,
    actor: Actor,
    if_match: IfMatch = None,
) -> SessionView:
    result = await sessions.update_session(runtime.storage, actor, workspace_id, session_id, body, if_match=if_match)
    return tagged(response, result)


@router.get(
    "/sessions/{session_id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
    openapi_extra=NO_SAFE_READ_RETRY,
)
async def session_stream(
    request: Request,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    session_id: str,
    credential: Credential,
) -> StreamingResponse:
    """The session's threads and the live output of their runs over SSE: `thread`, `items`, `delta` and `gap`
    frames, plus `schedule` and `occurrence` state scoped to this session. Every connection starts from a snapshot."""
    reader = await stream.open_stream(runtime, credential, workspace_id, session_id)
    return _StreamResponse(stream.frames(request.app.state.session_hub, reader))


@router.get(
    "/sessions/{session_id}/message-authors",
    response_model=MessageAuthors,
    openapi_extra=mcp_operation("read"),
)
async def get_message_authors(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    session_id: str,
    actor: Actor,
    query: Annotated[MessageAuthorQuery, Query()],
) -> MessageAuthors:
    """Get message senders' current display names, emails, account kinds, status and avatar URLs.

    Supply the session ID and 1 to 100 entry IDs from the thread inbox. Requires workspace read permission;
    only message entries in that session are returned. This is not an arbitrary user or member-directory lookup.
    Use returned names to identify senders in answers; retain IDs when needed for precise references.
    """
    return await authors.message_authors(runtime.storage, actor, workspace_id, session_id, query)


# Threads


@router.get("/sessions/{session_id}/threads", openapi_extra=mcp_operation("read"))
async def list_session_threads(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    session_id: str,
    actor: Actor,
    origin: Annotated[list[Literal["new", "fork", "child"]] | None, Query(max_length=3)] = None,
    thread_id: Annotated[list[str] | None, Query(max_length=100)] = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> ThreadNavigationPage:
    """Lightweight Session navigation, oldest first, with stable per-origin positions and parent references."""
    return await threads.navigation(
        runtime.storage,
        actor,
        workspace_id,
        session_id,
        origins=origin or [],
        thread_ids=thread_id or [],
        limit=limit,
        cursor=cursor,
    )


@router.get(
    "/threads",
    response_model=ThreadPage | read_views.ThreadSummaryPage,
    openapi_extra=mcp_operation("read"),
)
async def list_threads(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    view: reads.View = "detailed",
    q: Annotated[
        str | None, Query(min_length=1, max_length=72, description="Exact Thread ID, or an ID prefix within session_id")
    ] = None,
    event_target: bool = False,
    session_id: str | None = None,
    occurrence_id: str | None = None,
    origin: Annotated[list[Literal["new", "fork", "child"]] | None, Query(max_length=3)] = None,
    origin_run_id: str | None = None,
    text_query: Annotated[str | None, Query(max_length=1024)] = None,
    label: Annotated[list[str] | None, Query()] = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> ThreadPage | read_views.ThreadSummaryPage:
    return await threads.list_threads(
        runtime.storage,
        actor,
        workspace_id,
        view=view,
        q=q,
        event_target=event_target,
        session_id=session_id,
        occurrence_id=occurrence_id,
        origins=origin or [],
        origin_run_id=origin_run_id,
        text_query=text_query,
        label=label or [],
        limit=limit,
        cursor=cursor,
    )


@router.post(
    "/threads",
    response_model=Submitted,
    status_code=201,
    responses=etag_responses(
        201, responses={200: {"model": Submitted, "description": "The replayed submission in its current state"}}
    ),
)
async def create_thread(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    body: NewThread,
    actor: Actor,
    key: IdempotencyKey,
) -> Submitted:
    """Create a thread (and its session unless one is named) with its first message."""
    return _created(response, await submit.create_thread(runtime, actor, workspace_id, body, request_key=key))


@router.get(
    "/threads/{thread_id}", response_model=ThreadDetail, openapi_extra=mcp_operation("read"), responses=etag_responses()
)
async def get_thread(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, thread_id: str, actor: Actor
) -> ThreadDetail:
    return tagged(response, await threads.get(runtime.storage, actor, workspace_id, thread_id))


@router.patch("/threads/{thread_id}", response_model=ThreadView, responses=etag_responses())
async def update_thread(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    body: ThreadUpdate,
    actor: Actor,
    if_match: IfMatch = None,
) -> ThreadView:
    result = await threads.update(runtime.storage, actor, workspace_id, thread_id, body, if_match=if_match)
    return tagged(response, result)


@router.post("/threads/{thread_id}/archive", response_model=ThreadView, responses=etag_responses())
async def archive_thread(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    actor: Actor,
    if_match: IfMatch = None,
) -> ThreadView:
    result = await archive.archive(runtime, actor, workspace_id, thread_id, if_match=if_match)
    return tagged(response, result)


@router.get(
    "/threads/{thread_id}/runs",
    response_model=ThreadRunPage,
    openapi_extra=mcp_operation("read"),
)
async def list_thread_runs(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    thread_id: str,
    actor: Actor,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
    anchor: Annotated[str | None, Query(max_length=72)] = None,
    sort: Literal["cost", "calls", "duration"] | None = None,
    direction: Literal["asc", "desc"] = "desc",
) -> ThreadRunPage:
    """Page chronological history from an anchor, or rank all Thread runs by a recorded metric."""
    return await listings.list_thread_runs(
        runtime.storage,
        actor,
        workspace_id,
        thread_id,
        limit=limit,
        cursor=cursor,
        anchor=anchor,
        sort=sort,
        direction=direction,
    )


@router.get(
    "/threads/{thread_id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
    openapi_extra=NO_SAFE_READ_RETRY,
)
async def thread_stream(
    request: Request,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    thread_id: str,
    credential: Credential,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID", pattern=thread_streams.EVENT_ID)] = None,
    run: str | None = None,
    position: Annotated[str | None, Query(pattern=thread_streams.POSITION)] = None,
) -> StreamingResponse:
    """Live output of one thread's runs over SSE: `delta` and `boundary` frames with `changed`, `reset`, `gap`.
    Resumes from `Last-Event-ID` or a run's `position`; the session stream suits clients that do not track them."""
    if (run is None) != (position is None):
        raise invalid("position", "run and position must be provided together")
    resume = None
    if run is not None and position is not None:
        attempt, sequence = map(int, position.split("-"))
        resume = thread_streams.Resume(run, StreamPosition(attempt=attempt, sequence=sequence))
    reader = await thread_streams.open_stream(runtime, credential, workspace_id, thread_id, resume)
    return _StreamResponse(thread_streams.frames(request.app.state.thread_hub, reader, last_event_id, resume))


# Inbox


@router.get(
    "/threads/{thread_id}/inbox",
    response_model=EntryPage | read_views.EntrySummaryPage,
    openapi_extra=mcp_operation("read"),
)
async def list_inbox(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    thread_id: str,
    actor: Actor,
    status: Annotated[list[EntryStatus] | None, Query()] = None,
    view: reads.View = "detailed",
    kind: EntryKind | None = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: str | None = None,
) -> EntryPage | read_views.EntrySummaryPage:
    """In inbox order."""
    result = await entries.list_entries(
        runtime.storage,
        actor,
        workspace_id,
        thread_id,
        status=status or [],
        limit=reads.page_limit(view, limit),
        cursor=cursor,
        view=view,
        kind=kind,
    )
    return context_response(result)


@router.post(
    "/threads/{thread_id}/inbox",
    response_model=Submitted,
    status_code=201,
    responses=etag_responses(
        201, responses={200: {"model": Submitted, "description": "The replayed submission in its current state"}}
    ),
)
async def submit_message(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    body: Message,
    actor: Actor,
    key: IdempotencyKey,
) -> Submitted:
    """Append a message; it starts a run at once when the thread can accept it, or steers the active run."""
    return _created(
        response,
        await submit.submit_message(runtime, actor, workspace_id, thread_id, body, request_key=key),
    )


@router.get(
    "/threads/{thread_id}/inbox/{entry_id}",
    response_model=EntryView | read_views.EntrySummary | reads.TextRead,
    openapi_extra=mcp_operation("read"),
)
async def get_inbox_entry(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    thread_id: str,
    entry_id: str,
    actor: Actor,
    view: reads.View = "detailed",
    section: Literal["input", "options", "failure"] | None = None,
    offset: reads.Offset = 0,
    limit: reads.TextLimit = 4000,
    version: reads.Version = None,
    query: reads.Search = None,
) -> EntryView | read_views.EntrySummary | reads.TextRead:
    """One entry and its disposition; edits name the thread's ETag."""
    value = context_response(await entries.get_entry(runtime.storage, actor, workspace_id, thread_id, entry_id))
    if section is not None:
        return reads.read_value(
            getattr(value, section),
            source=f"inbox/{entry_id}/{section}",
            offset=offset,
            limit=limit,
            version=version,
            query=query,
        )
    if offset or version or query:
        raise invalid("section", "Select a section for fragment or search parameters")
    return read_views.entry_summary(value) if view == "compact" else value


@router.patch("/threads/{thread_id}/inbox/{entry_id}", response_model=Submitted, responses=etag_responses())
async def edit_entry(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    entry_id: str,
    body: EntryUpdate,
    actor: Actor,
    if_match: IfMatch = None,
) -> Submitted:
    result = await entries.edit(runtime, actor, workspace_id, thread_id, entry_id, body, if_match=if_match)
    tagged(response, result.thread)
    return result


@router.delete("/threads/{thread_id}/inbox/{entry_id}", response_model=Submitted, responses=etag_responses())
async def withdraw_entry(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    entry_id: str,
    actor: Actor,
    if_match: IfMatch = None,
) -> Submitted:
    """Withdraw a pending entry; its tombstone keeps the request key."""
    result = await entries.withdraw(runtime.storage, actor, workspace_id, thread_id, entry_id, if_match=if_match)
    tagged(response, result.thread)
    return result


@router.put("/threads/{thread_id}/inbox/order", response_model=ThreadView, responses=etag_responses())
async def reorder_inbox(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    body: InboxOrder,
    actor: Actor,
    if_match: IfMatch = None,
) -> ThreadView:
    result = await entries.reorder(runtime.storage, actor, workspace_id, thread_id, body, if_match=if_match)
    return tagged(response, result)


# Runs


@router.get("/runs", response_model=RunPage, openapi_extra=mcp_operation("read"))
async def list_runs(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[RunQuery, Query()]
) -> RunPage:
    return await listings.list_runs(runtime.storage, actor, workspace_id, query)


@router.get("/runs/summary", response_model=RunSummary, openapi_extra=mcp_operation("read"))
async def summarize_runs(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    query: Annotated[RunSummaryQuery, Query()],
) -> RunSummary:
    """Summarize started, ended non-Finding Runs by Agent revision in a seal-time window."""
    return await listings.summarize_runs(runtime.storage, actor, workspace_id, query)


@router.get(
    "/runs/{run_id}",
    response_model=RunView | read_views.RunCompact | reads.TextRead,
    openapi_extra=mcp_operation("read"),
    responses=etag_responses(),
)
async def get_run(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    run_id: str,
    actor: Actor,
    view: reads.View = "detailed",
    section: Literal[
        "input",
        "output",
        "failure",
        "resume",
        "pending",
        "options",
        "environment_mounts",
        "browser_binding",
        "browser_bindings",
        "memory_mounts",
        "usage_at_seal",
        "labels",
    ]
    | None = None,
    offset: reads.Offset = 0,
    limit: reads.TextLimit = 4000,
    version: reads.Version = None,
    query: reads.Search = None,
) -> RunView | read_views.RunCompact | reads.TextRead:
    value = context_response(tagged(response, await runs.get(runtime.storage, actor, workspace_id, run_id)))
    if section is not None:
        return reads.read_value(
            getattr(value, section),
            source=f"runs/{run_id}/{section}",
            offset=offset,
            limit=limit,
            version=version,
            query=query,
        )
    if offset or version or query:
        raise invalid("section", "Select a section for fragment or search parameters")
    return await runs.compact_view(runtime.storage, value) if view == "compact" else value


@router.patch("/runs/{run_id}", response_model=RunView, responses=etag_responses())
async def update_run(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    run_id: str,
    body: RunLabels,
    actor: Actor,
    if_match: IfMatch = None,
) -> RunView:
    """Labels only."""
    result = await runs.update_labels(runtime.storage, actor, workspace_id, run_id, body, if_match=if_match)
    return tagged(response, result)


@router.post("/runs/{run_id}/cancel", response_model=RunView, responses=etag_responses())
async def cancel_run(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, run_id: str, actor: Actor
) -> RunView:
    return tagged(response, await runs.interrupt(runtime, actor, workspace_id, run_id))


@router.post(
    "/runs/{run_id}/fork",
    response_model=Submitted,
    status_code=201,
    responses=etag_responses(
        201, responses={200: {"model": Submitted, "description": "The replayed submission in its current state"}}
    ),
)
async def fork_run(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    run_id: str,
    body: Fork,
    actor: Actor,
    key: IdempotencyKey,
) -> Submitted:
    """A new thread in the run's session that continues from this run's committed history."""
    return _created(response, await submit.fork(runtime, actor, workspace_id, run_id, body, request_key=key))


@router.post(
    "/runs/{run_id}/resume",
    response_model=RunView,
    status_code=201,
    responses=etag_responses(
        201, responses={200: {"model": RunView, "description": "The existing successor run in its current state"}}
    ),
)
async def resume_run(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    run_id: str,
    body: Resume,
    actor: Actor,
    key: IdempotencyKey,
) -> RunView:
    """Answer the exact waiting run's approvals, client tools and user questions; the successor continues from them."""
    successor, created = await resume.resume(runtime, actor, workspace_id, run_id, body, request_key=key)
    response.status_code = 201 if created else 200
    return tagged(response, successor)


@router.get("/runs/{run_id}/mcp-inputs", response_model=list[McpElicitation])
async def list_mcp_inputs(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    run_id: str,
    credential: Credential,
) -> list[McpElicitation]:
    """List pending human input for this run's retained MCP tool executions."""
    if credential.platform is not None or credential.principal.kind != "user":
        raise ServiceError("forbidden", "MCP input requires a human credential.")
    return await mcp_inputs.list_inputs(runtime, credential.principal, workspace_id, run_id)


@router.post("/runs/{run_id}/mcp-inputs/{request_id}/response", status_code=204)
async def respond_to_mcp_input(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    run_id: str,
    request_id: str,
    body: McpInputResponse,
    credential: Credential,
) -> None:
    """Send one answer to the originating MCP task, without resuming the run."""
    if credential.platform is not None or credential.principal.kind != "user":
        raise ServiceError("forbidden", "MCP input requires a human credential.")
    await mcp_inputs.respond(runtime, credential.principal, workspace_id, run_id, request_id, body)


@router.get(
    "/runs/{run_id}/items",
    response_model=RunItems | item_reads.ItemPage,
    openapi_extra=mcp_operation("read"),
)
async def list_run_items(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    run_id: str,
    actor: Actor,
    before: Annotated[int | None, Query(ge=1, description="Return the items just before this ordinal")] = None,
    after: Annotated[int | None, Query(ge=0, description="Return the items just after this ordinal")] = None,
    limit: Annotated[int | None, Query(ge=1, le=500)] = None,
    view: reads.View = "detailed",
    kind: ItemKind | None = None,
    state: ItemState | None = None,
    tool_name: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
) -> RunItems | item_reads.ItemPage:
    """A run's committed display items by ordinal. Detailed unfiltered reads default to the newest items and full tail.
    Compact or filtered reads start at the oldest ordinal and strictly honor limit. Use exclusive before/after
    positions, then follow next_before/next_after even when a filtered page is empty."""
    if view == "compact" or any((kind, state, tool_name)):
        return await item_reads.list_items(
            runtime,
            actor,
            workspace_id,
            run_id,
            view=view,
            before=before,
            after=after,
            limit=reads.page_limit(view, limit, runs.NEWEST_ITEMS),
            kind=kind,
            state=state,
            tool_name=tool_name,
        )
    return await runs.items(
        runtime,
        actor,
        workspace_id,
        run_id,
        before=before,
        after=after,
        limit=reads.page_limit(view, limit, runs.NEWEST_ITEMS),
    )


@router.get(
    "/runs/{run_id}/agent",
    response_model=RunAgent | agent_reads.RunAgentSummary | reads.TextRead,
    openapi_extra=mcp_operation("read"),
)
async def get_run_agent(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    run_id: str,
    actor: Actor,
    view: reads.View = "detailed",
    section: Literal["original", "effective", "overrides"] | None = None,
    part: agent_reads.ConfigSection = "all",
    offset: reads.Offset = 0,
    limit: reads.TextLimit = 4000,
    version: reads.Version = None,
    query: reads.Search = None,
) -> RunAgent | agent_reads.RunAgentSummary | reads.TextRead:
    """The frozen revision and effective configuration. Section reads are versioned fragments, never writable configs."""
    value = await runs.agent(runtime.storage, actor, workspace_id, run_id)
    if section is not None:
        if section == "overrides":
            if part != "all":
                raise invalid("part", "overrides reads use part=all")
            run = await runs.get(runtime.storage, actor, workspace_id, run_id)
            selected = run.options.overrides
        else:
            selected = agent_reads.config_section(
                value.original_config if section == "original" else value.config,
                part,
            )
        return reads.read_value(
            selected,
            source=f"runs/{run_id}/agent/{section}/{part}",
            offset=offset,
            limit=limit,
            version=version,
            query=query,
        )
    if part != "all" or offset or version or query:
        raise invalid("section", "Select original, effective or overrides for a partial read")
    return agent_reads.run_agent_summary(value.revision, value.config) if view == "compact" else value


@router.get(
    "/runs/{run_id}/lineage",
    response_model=RunPage,
    openapi_extra=mcp_operation("read"),
)
async def get_run_lineage(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    run_id: str,
    actor: Actor,
    cursor: str | None = None,
    limit: PageLimit = 50,
) -> RunPage:
    """The run and its ancestors, nearest first, across fork origins."""
    return await listings.lineage(runtime.storage, actor, workspace_id, run_id, cursor=cursor, limit=limit)


@router.get(
    "/runs/{run_id}/contents/{content_id}",
    response_model=RunContent | read_views.ContentSummary | reads.TextRead,
    openapi_extra=mcp_operation("read"),
)
async def get_run_content(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    run_id: str,
    content_id: str,
    actor: Actor,
    response: Response,
    view: reads.View = "detailed",
    offset: Annotated[int | None, Query(ge=0)] = None,
    limit: reads.TextLimit = 4000,
    version: reads.Version = None,
    query: reads.Search = None,
) -> RunContent | read_views.ContentSummary | reads.TextRead:
    """The complete value behind a committed display reference."""
    response.headers["Cache-Control"] = "no-store"
    value = await runs.content(runtime, actor, workspace_id, run_id, content_id)
    if offset is not None or query is not None:
        return reads.read_value(
            value.value,
            source=f"runs/{run_id}/contents/{content_id}",
            offset=offset or 0,
            limit=limit,
            version=version,
            query=query,
            source_truncated=value.truncated,
        )
    if version is not None:
        raise invalid("offset", "Provide offset=0 for a fragment")
    return read_views.content_summary(value) if view == "compact" else value


@router.get("/runs/{run_id}/attempts", response_model=Attempts, openapi_extra=mcp_operation("read"))
async def list_run_attempts(runtime: CurrentRuntime, workspace_id: WorkspaceId, run_id: str, actor: Actor) -> Attempts:
    return await runs.list_attempts(runtime.storage, actor, workspace_id, run_id)


@router.get(
    "/runs/{run_id}/images/{image_id}",
    response_class=Response,
    responses={
        200: {
            "content": {
                "image/png": {"schema": {"type": "string", "format": "binary"}},
                "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
            }
        }
    },
)
async def run_image(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, run_id: str, image_id: str, actor: Actor
) -> Response:
    """Read a retained screenshot from committed Run history. Binary media is not an MCP query endpoint."""
    data, media_type = await runs.image(runtime, actor, workspace_id, run_id, image_id)
    return Response(
        data, media_type=media_type, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    )


@router.get(
    "/runs/{run_id}/attempts/{attempt_id}",
    response_model=AttemptView,
    openapi_extra=mcp_operation("read"),
)
async def get_run_attempt(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, run_id: str, attempt_id: str
) -> AttemptView:
    return await runs.get_attempt(runtime.storage, actor, workspace_id, run_id, attempt_id)


@router.get(
    "/runs/{run_id}/items/{item_id}/content",
    response_model=reads.TextRead,
    openapi_extra=mcp_operation("read"),
)
async def read_run_item_content(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    run_id: str,
    item_id: str,
    actor: Actor,
    ordinal: Annotated[int, Query(ge=1, description="Ordinal returned with this item ID; both must match")],
    field: Literal["all", "text", "arguments", "result", "value", "result_parts", "metadata", "failure"] = "all",
    offset: reads.Offset = 0,
    limit: reads.TextLimit = 4000,
    version: reads.Version = None,
    query: reads.Search = None,
) -> reads.TextRead:
    """Read one display field or follow its retained content reference, under the run's existing authorization."""
    return await item_reads.content(
        runtime,
        actor,
        workspace_id,
        run_id,
        item_id,
        ordinal=ordinal,
        field=field,
        offset=offset,
        limit=limit,
        version=version,
        query=query,
    )


# Browser App bridge operations stay outside the agent-facing management MCP surface.
@router.post("/runs/{run_id}/apps/{app_id}/open", response_model=OpenedApp)
async def open_run_app(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    run_id: str,
    app_id: str,
) -> OpenedApp:
    """Open a saved MCP App with freshly read HTML and its original tool result."""
    return await mcp_apps.open_app(runtime, actor, workspace_id, run_id, app_id)


@router.post("/runs/{run_id}/apps/{app_id}/tools/call", response_model=AppToolResult)
async def call_run_app_tool(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    run_id: str,
    app_id: str,
    body: AppToolCall,
) -> AppToolResult:
    """Call an App-visible tool on the saved connection without starting a Run."""
    return await mcp_apps.call_tool(runtime, actor, workspace_id, run_id, app_id, body)


@router.post("/runs/{run_id}/apps/{app_id}/resources/read", response_model=AppResource)
async def read_run_app_resource(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    run_id: str,
    app_id: str,
    body: AppResourceRead,
) -> AppResource:
    """Read the HTML resource bound to a saved MCP App."""
    return await mcp_apps.read_resource(runtime, actor, workspace_id, run_id, app_id, body.uri)

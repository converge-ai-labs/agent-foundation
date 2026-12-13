"""Explicit execution platform tools, independent of HTTP operation admission."""

from typing import Annotated, Literal, get_args

from pydantic import AwareDatetime
from pydantic import Field as Path
from pydantic import Field as Query

from a13n_service.infra import reads
from a13n_service.infra.ids import ObjectId
from a13n_service.platform_tools import ToolContext as PlatformContext
from a13n_service.platform_tools import definition
from a13n_service.providers.traces import SpanPage
from a13n_service.runs import content_tools as content
from a13n_service.runs import trace_reads, trace_search, traces
from a13n_service.runs.findings import analysis
from a13n_service.runs.runtime import Runtime

type ToolContext = PlatformContext[Runtime]

TraceId = Annotated[str, Path(pattern="^[0-9a-f]{32}$")]
IdFilter = Annotated[ObjectId | None, Query()]


async def list_attempt_spans(
    ctx: ToolContext,
    *,
    run_id: str,
    attempt_id: str,
    status: Literal["ok", "error"] | None = None,
    kind: Annotated[str | None, Query(max_length=64)] = None,
    tool_name: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: str | None = None,
) -> SpanPage | trace_reads.SpanReadPage:
    """The attempt's spans, including its inline child runs."""
    return await traces.list_attempt_spans(
        ctx.runtime.storage,
        ctx.runtime.traces,
        ctx.actor,
        ctx.workspace_id,
        run_id,
        attempt_id,
        limit=reads.page_limit("compact", limit),
        cursor=cursor,
        selection=trace_reads.Selection(view="compact", status=status, kind=kind, tool_name=tool_name),
    )


async def list_traces(
    ctx: ToolContext,
    *,
    session_id: IdFilter = None,
    thread_id: IdFilter = None,
    run_id: IdFilter = None,
    agent_id: Annotated[ObjectId | None, Query(description=traces.AGENT_FILTER_DESCRIPTION)] = None,
    skill_available: Annotated[
        str | None, Query(min_length=1, max_length=256, description=traces.SKILL_AVAILABLE_DESCRIPTION)
    ] = None,
    skill_accessed: Annotated[
        str | None, Query(min_length=1, max_length=256, description=traces.SKILL_ACCESSED_DESCRIPTION)
    ] = None,
    attribute: Annotated[list[str] | None, Query(description="key:value, an exact root span attribute")] = None,
    started_after: AwareDatetime | None = None,
    started_before: AwareDatetime | None = None,
    status: Literal["ok", "error"] | None = None,
    kind: Annotated[str | None, Query(max_length=64)] = None,
    tool_name: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: str | None = None,
) -> SpanPage | trace_reads.SpanReadPage:
    """Trace root spans, one per attempt. A cursor keeps the window of the first page."""
    return await traces.list_traces(
        ctx.runtime.storage,
        ctx.runtime.traces,
        ctx.actor,
        ctx.workspace_id,
        session_id=session_id,
        thread_id=thread_id,
        run_id=run_id,
        agent_id=agent_id,
        skill_available=skill_available,
        skill_accessed=skill_accessed,
        attributes=attribute or (),
        started_after=started_after,
        started_before=started_before,
        limit=reads.page_limit("compact", limit),
        cursor=cursor,
        selection=trace_reads.Selection(view="compact", status=status, kind=kind, tool_name=tool_name),
    )


async def search_traces(
    ctx: ToolContext, *, filters: Annotated[trace_search.TraceSearch, Query()]
) -> trace_search.TraceSearchPage:
    """Rank traces in a time window. Scope filters intersect: use session_id across Threads, thread_id across Runs,
    run_id across attempts, or agent_id for the recorded Agent identity. Apply the requested metric bounds and
    order_by (duration or cost) before paging. Keep filters fixed with the cursor. Costs sum reported span costs.
    """
    return await trace_search.search(ctx.runtime, ctx.actor, ctx.workspace_id, filters)


async def get_trace(ctx: ToolContext, *, trace_id: TraceId) -> content.ContentView[trace_reads.SpanSummary]:
    """Read the trace root summary. Use read_content or search_content on a returned content field for its detail."""
    span = await traces.get_trace(ctx.runtime.storage, ctx.runtime.traces, ctx.actor, ctx.workspace_id, trace_id)
    await analysis.record_read(ctx.runtime, ctx.actor, ctx.workspace_id, ctx.origin, trace_id)
    return content.ContentView(
        summary=trace_reads.summary(span),
        content={
            section: content.value_reference(
                ctx,
                content.SpanSource(trace_id=trace_id, span_id=span.id, section=section),
                span if section == "all" else getattr(span, section),
            )
            for section in get_args(content.SpanSection)
        },
    )


async def list_trace_spans(
    ctx: ToolContext,
    *,
    trace_id: TraceId,
    status: Literal["ok", "error"] | None = None,
    kind: Annotated[str | None, Query(max_length=64)] = None,
    tool_name: Annotated[str | None, Query(max_length=256)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: str | None = None,
) -> SpanPage | trace_reads.SpanReadPage:
    """List compact spans within a selected trace, optionally filtered by status, kind or tool name.

    Continue with the returned cursor; use get_trace_span for content references to a selected span.
    """
    page = await traces.list_trace_spans(
        ctx.runtime.storage,
        ctx.runtime.traces,
        ctx.actor,
        ctx.workspace_id,
        trace_id,
        limit=reads.page_limit("compact", limit),
        cursor=cursor,
        selection=trace_reads.Selection(view="compact", status=status, kind=kind, tool_name=tool_name),
    )
    if page.items:
        await analysis.record_read(ctx.runtime, ctx.actor, ctx.workspace_id, ctx.origin, trace_id)
    return page


async def get_trace_span(
    ctx: ToolContext, *, trace_id: TraceId, span_id: Annotated[str, Path(pattern="^[0-9a-f]{16}$")]
) -> content.ContentView[trace_reads.SpanSummary]:
    """Read one span summary. Its content fields are references for read_content or search_content."""
    span = await traces.get_trace_span(
        ctx.runtime.storage, ctx.runtime.traces, ctx.actor, ctx.workspace_id, trace_id, span_id
    )
    await analysis.record_read(ctx.runtime, ctx.actor, ctx.workspace_id, ctx.origin, trace_id)
    return content.ContentView(
        summary=trace_reads.summary(span),
        content={
            section: content.value_reference(
                ctx,
                content.SpanSource(trace_id=trace_id, span_id=span.id, section=section),
                span if section == "all" else getattr(span, section),
            )
            for section in get_args(content.SpanSection)
        },
    )


async def get_trace_backend(ctx: ToolContext) -> traces.TraceBackend:
    """The backend trace queries read, and how far back they find a trace."""
    return await traces.describe_backend(ctx.runtime.storage, ctx.runtime.traces, ctx.actor, ctx.workspace_id)


TOOLS = (
    definition(list_attempt_spans, group="execution", effect="read"),
    definition(list_traces, group="execution", effect="read"),
    definition(search_traces, group="execution", effect="read"),
    definition(get_trace, group="execution", effect="read"),
    definition(list_trace_spans, group="execution", effect="read"),
    definition(get_trace_span, group="execution", effect="read"),
    definition(get_trace_backend, group="execution", effect="read"),
)

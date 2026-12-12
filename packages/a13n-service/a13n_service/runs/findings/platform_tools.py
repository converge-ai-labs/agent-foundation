"""Explicit execution platform tools, independent of HTTP operation admission."""

from typing import Annotated

from pydantic import Field

from a13n_service.infra.http import PageLimit
from a13n_service.infra.ids import ObjectId
from a13n_service.platform_tools import ToolContext as PlatformContext
from a13n_service.platform_tools import definition
from a13n_service.runs.findings import analysis, recurrences, service
from a13n_service.runs.findings.schemas import (
    AnalysisPage,
    Assessment,
    Category,
    Evidence,
    Finding,
    FindingCreate,
    FindingPage,
    RecurrenceResult,
    Severity,
)
from a13n_service.runs.runtime import Runtime

type ToolContext = PlatformContext[Runtime]


async def list_finding_analyses(ctx: ToolContext, *, limit: PageLimit = 50, cursor: str | None = None) -> AnalysisPage:
    """List recent finding-analysis runs and their investigation scope; continue with the returned cursor."""
    return await analysis.list_analyses(ctx.runtime, ctx.actor, ctx.workspace_id, limit=limit, cursor=cursor)


async def create_finding(ctx: ToolContext, *, body: FindingCreate) -> Finding:
    """Record an unconfirmed finding with evidence and a suggestion; a stable source_key makes a retry safe.
    A Run's own submission names that Run as its source; an analysis cites workspace traces it has read."""
    return await service.create_finding(ctx.runtime, ctx.actor, ctx.workspace_id, body, source_run_id=ctx.origin)


async def list_findings(
    ctx: ToolContext,
    *,
    agent_id: str | None = None,
    category: Category | None = None,
    severity: Severity | None = None,
    assessment: Assessment | None = None,
    closed: bool | None = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> FindingPage:
    """Find recorded findings by agent, category, severity, assessment or closed state; continue with the returned cursor."""
    return await service.list_findings(
        ctx.runtime.storage,
        ctx.actor,
        ctx.workspace_id,
        agent_id=agent_id,
        category=category,
        severity=severity,
        assessment=assessment,
        closed=closed,
        limit=limit,
        cursor=cursor,
    )


async def get_finding(ctx: ToolContext, *, finding_id: str) -> Finding:
    """Read one recorded finding, including its evidence, suggestion and assessment."""
    return await service.get_finding(ctx.runtime.storage, ctx.actor, ctx.workspace_id, finding_id)


async def record_finding_recurrence(
    ctx: ToolContext,
    *,
    finding_id: ObjectId,
    evidence: Evidence,
    note: Annotated[str, Field(max_length=4096)] = "",
    reopen: bool = False,
) -> RecurrenceResult:
    """Attach a newly verified Run to an existing Finding of the same Agent revision.

    First read the evidence trace. Use a different, ended Run not already cited by the original Finding.
    Request reopen only for confirmed, closed Findings with evidence after closure. The analysis policy and
    the live human review decide whether reopening is allowed; the response explains a skipped reopen.
    """
    return await recurrences.record_recurrence(
        ctx.runtime,
        ctx.actor,
        ctx.workspace_id,
        finding_id,
        evidence,
        note=note,
        reopen=reopen,
        source_run_id=ctx.origin,
    )


TOOLS = (
    definition(list_finding_analyses, group="execution", effect="read"),
    definition(create_finding, group="execution", effect="write"),
    definition(record_finding_recurrence, group="execution", effect="write"),
    definition(list_findings, group="execution", effect="read"),
    definition(get_finding, group="execution", effect="read"),
)

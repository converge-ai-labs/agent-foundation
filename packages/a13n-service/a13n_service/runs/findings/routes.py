"""Findings, managed analyst preparation, and bounded analysis commands."""

from fastapi import APIRouter, Response

from a13n_service.infra.http import IdempotencyKey, IfMatch, PageLimit, tagged
from a13n_service.infra.platform import platform_operation
from a13n_service.resources.agents import presets
from a13n_service.resources.agents.schemas import Agent
from a13n_service.runs.findings import analysis, preset, service
from a13n_service.runs.findings.schemas import (
    Analysis,
    AnalysisCreate,
    AnalysisPage,
    AnalysisPreview,
    Assessment,
    Category,
    Finding,
    FindingCreate,
    FindingPage,
    FindingUpdate,
    Severity,
)
from a13n_service.runs.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, OriginRun, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["findings"])


@router.post("/finding-agent", response_model=Agent)
async def prepare_finding_agent(
    response: Response, runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor
) -> Agent:
    result = await presets.prepare(
        runtime.storage,
        actor,
        workspace_id,
        kind="finding",
        name=preset.NAME,
        description=preset.DESCRIPTION,
        configuration=preset.configuration,
        preferred=(),
        registry=runtime.registry,
        plugins=runtime.plugins,
    )
    return tagged(response, result)


@router.post(
    "/finding-analyses/preview",
    response_model=AnalysisPreview,
    openapi_extra=platform_operation("execution", "read"),
)
async def preview_finding_analysis(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, body: AnalysisCreate
) -> AnalysisPreview:
    """Preview bounded analysis targets without starting an analysis Run."""
    return await analysis.preview(runtime, actor, workspace_id, body)


@router.post("/finding-analyses", response_model=Analysis, status_code=201)
async def start_analysis(
    response: Response,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    body: AnalysisCreate,
    key: IdempotencyKey,
) -> Analysis:
    result, created = await analysis.start(runtime, actor, workspace_id, body, request_key=key)
    response.status_code = 201 if created else 200
    return result


@router.get("/finding-analyses", response_model=AnalysisPage, openapi_extra=platform_operation("execution", "read"))
async def list_finding_analyses(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, limit: PageLimit = 20, cursor: str | None = None
) -> AnalysisPage:
    return await analysis.list_analyses(runtime, actor, workspace_id, limit=limit, cursor=cursor)


@router.post(
    "/findings", response_model=Finding, status_code=201, openapi_extra=platform_operation("execution", "write")
)
async def create_finding(
    response: Response,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    origin: OriginRun,
    body: FindingCreate,
) -> Finding:
    """Record an unconfirmed finding with evidence and a suggestion; a stable source_key makes a retry safe.
    A Run's own submission names that Run as its source; an analysis cites traces it has read."""
    return tagged(response, await service.create_finding(runtime, actor, workspace_id, body, source_run_id=origin))


@router.get("/findings", response_model=FindingPage, openapi_extra=platform_operation("execution", "read"))
async def list_findings(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    agent_id: str | None = None,
    category: Category | None = None,
    severity: Severity | None = None,
    assessment: Assessment | None = None,
    closed: bool | None = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> FindingPage:
    return await service.list_findings(
        runtime.storage,
        actor,
        workspace_id,
        agent_id=agent_id,
        category=category,
        severity=severity,
        assessment=assessment,
        closed=closed,
        limit=limit,
        cursor=cursor,
    )


@router.get("/findings/{finding_id}", response_model=Finding, openapi_extra=platform_operation("execution", "read"))
async def get_finding(
    response: Response, runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, finding_id: str
) -> Finding:
    return tagged(response, await service.get_finding(runtime.storage, actor, workspace_id, finding_id))


@router.patch("/findings/{finding_id}", response_model=Finding)
async def update_finding(
    response: Response,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    finding_id: str,
    body: FindingUpdate,
    if_match: IfMatch = None,
) -> Finding:
    return tagged(
        response,
        await service.update_finding(runtime.storage, actor, workspace_id, finding_id, body, if_match=if_match),
    )

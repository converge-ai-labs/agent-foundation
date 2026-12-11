"""Workspace model usage, daily trends and grouped consumption."""

from typing import Annotated

from fastapi import APIRouter, Query

from a13n_service.infra.http import mcp_operation
from a13n_service.runs.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, WorkspaceId
from a13n_service.usage import service
from a13n_service.usage.context import read_context_usage
from a13n_service.usage.schemas import (
    AgentUsagePage,
    BreakdownQuery,
    ContextUsage,
    ContextUsageQuery,
    MemberUsagePage,
    ModelRequestMetrics,
    ModelUsagePage,
    OverviewQuery,
    RunUsagePage,
    RunUsageQuery,
    SessionUsagePage,
    SessionUsageQuery,
    UsageFilter,
    UsageOverview,
    UsageSummary,
)

router = APIRouter(prefix="/api/v1/usage", tags=["usage"])


@router.get("", openapi_extra=mcp_operation("read"))
async def summarize_usage(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, where: Annotated[UsageFilter, Query()]
) -> UsageSummary:
    return await service.summarize(runtime.storage, actor, workspace_id, where)


@router.get("/runs", openapi_extra=mcp_operation("read"))
async def list_run_usage(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[RunUsageQuery, Query()]
) -> RunUsagePage:
    """One page of Run usage; Run numbers include all Runs in each Thread, including those without usage."""
    return await service.run_usage(runtime.storage, actor, workspace_id, query)


@router.get("/overview", openapi_extra=mcp_operation("read"))
async def usage_overview(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[OverviewQuery, Query()]
) -> UsageOverview:
    return await service.overview(runtime.storage, actor, workspace_id, query)


@router.get("/agents", openapi_extra=mcp_operation("read"))
async def usage_agents(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[BreakdownQuery, Query()]
) -> AgentUsagePage:
    return await service.agents(runtime.storage, actor, workspace_id, query)


@router.get("/members", openapi_extra=mcp_operation("read"))
async def list_usage_members(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[BreakdownQuery, Query()]
) -> MemberUsagePage:
    return await service.members(runtime.storage, actor, workspace_id, query)


@router.get("/sessions", openapi_extra=mcp_operation("read"))
async def list_session_usage(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[SessionUsageQuery, Query()]
) -> SessionUsagePage:
    """Sessions ranked by recorded cost for one Agent within the selected window."""
    return await service.sessions(runtime.storage, actor, workspace_id, query)


@router.get("/models", openapi_extra=mcp_operation("read"))
async def usage_models(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[BreakdownQuery, Query()]
) -> ModelUsagePage:
    return await service.models(runtime.storage, actor, workspace_id, query)


@router.get("/records/{record_id}/metrics", openapi_extra=mcp_operation("read"))
async def model_request_metrics(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, record_id: str
) -> ModelRequestMetrics:
    return await service.request_metrics(runtime.storage, actor, workspace_id, record_id)


@router.get("/context", openapi_extra=mcp_operation("read"))
async def context_usage(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, query: Annotated[ContextUsageQuery, Query()]
) -> ContextUsage | None:
    return await read_context_usage(runtime.storage, actor, workspace_id, query)

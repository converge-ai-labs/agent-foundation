"""Declarative tool permissions shared by embedded and hosted Agents."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering, ToolSearch
from pydantic_ai.capabilities._deferred_capability_loader import DeferredCapabilityLoader
from pydantic_ai.models import ModelRequestContext, ModelResolutionContext
from pydantic_ai.native_tools import AbstractNativeTool, WebFetchTool, WebSearchTool
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset

from a13n_harness._timeouts import context_free_timeout
from a13n_harness._tool_selectors import match_selector as match_selector
from a13n_harness._tool_selectors import validate_selector
from a13n_harness.capabilities.tool_review import (
    AgentToolReviewer,
    ToolReviewAssessment,
    ToolReviewConfig,
    ToolReviewDecisionKind,
    ToolReviewer,
    ToolReviewError,
    ToolReviewPolicy,
    ToolReviewRequest,
    ToolReviewResult,
)
from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.metering import ModelUsageBinding
from a13n_harness.tools.identity import ToolIdentity, ToolPermissionMode, identify_tool, tool_identity

TOOL_PERMISSIONS_CAPABILITY_ID = "a13n.tool-permissions"
type ToolPermissionSetting = ToolPermissionMode | Literal["inherit"]


def mcp_annotation_risk(identity: ToolIdentity, annotations: object = None) -> Literal["low", "high"] | None:
    """Classify explicit server hints for a tool in the trusted MCP namespace."""
    if not identity.tool_id.startswith("mcp/") or not isinstance(annotations, Mapping):
        return None
    if annotations.get("readOnlyHint") is True:
        return "low"
    if annotations.get("destructiveHint") is True:
        return "high"
    return None


class ToolPermissions(BaseModel):
    """Portable configuration. Inherit resolves a tool default, never an execution decision."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    default: ToolPermissionSetting = "inherit"
    respect_mcp_annotations: bool = False
    rules: dict[str, ToolPermissionSetting] = Field(default_factory=dict, max_length=1024)

    @field_validator("rules")
    @classmethod
    def _validate_rules(cls, rules: dict[str, ToolPermissionSetting]) -> dict[str, ToolPermissionSetting]:
        for selector in rules:
            validate_selector(selector)
        return rules

    def setting_for(self, identity: ToolIdentity) -> ToolPermissionSetting:
        """Select the authored setting without erasing an explicit inheritance choice."""
        return match_selector(self.rules, identity.tool_id) or self.default

    def _effective_setting(self, identity: ToolIdentity, annotations: object) -> ToolPermissionSetting:
        setting = self.setting_for(identity)
        if setting == "inherit" and self.default == "inherit" and self.respect_mcp_annotations:
            risk = mcp_annotation_risk(identity, annotations)
            if risk == "low":
                return "allow"
            if risk == "high":
                return "ask"
        return setting

    def resolve(self, identity: ToolIdentity, *, annotations: object = None) -> ToolPermissionMode:
        setting = self._effective_setting(identity, annotations)
        return identity.default_mode if setting == "inherit" else setting


@dataclass(init=False)
class ToolPermissionsCapability(AbstractCapability[AgentContext]):
    """Own invocation permissions and optional review without replacing Host authorization."""

    id = TOOL_PERMISSIONS_CAPABILITY_ID

    def __init__(
        self,
        permissions: ToolPermissions | None = None,
        *,
        review: ToolReviewConfig | None = None,
        reviewer: ToolReviewer | None = None,
        reviewers: Mapping[str, ToolReviewer] | None = None,
        policy: ToolReviewPolicy | None = None,
        review_capabilities: Sequence[AbstractCapability[ToolReviewRequest]] = (),
    ) -> None:
        self.permissions = (permissions or ToolPermissions()).model_copy(deep=True)
        self.config = review.model_copy(deep=True) if review is not None else None
        if review is not None and policy is not None:
            raise ValueError("Configure review policy through review or policy, not both")
        self.policy = (policy or review or ToolReviewPolicy()).model_copy(deep=True)
        self.review_capabilities = tuple(review_capabilities)
        self._reviewer = reviewer
        self._reviewers = dict(reviewers or {})
        for selector, implementation in self._reviewers.items():
            validate_selector(selector)
            if not isinstance(implementation, ToolReviewer):
                raise TypeError("reviewers must implement ToolReviewer")
        if reviewer is not None and not isinstance(reviewer, ToolReviewer):
            raise TypeError("reviewer must implement ToolReviewer")
        self._context: AgentContext | None = None

    def get_ordering(self) -> CapabilityOrdering:
        from a13n_harness.tools.surface import ToolSurfaceCapability

        return CapabilityOrdering(
            position="outermost",
            wraps=(ToolSearch, DeferredCapabilityLoader),
            wrapped_by=(ToolSurfaceCapability,),
        )

    def get_wrapper_toolset(self, toolset: AbstractToolset[AgentContext]) -> AbstractToolset[AgentContext]:
        return _ToolPermissionsToolset(toolset, self.permissions)

    def check_native_tool(self, tool: AbstractNativeTool) -> None:
        for operation, native_type in (("web.search", WebSearchTool), ("web.scrape", WebFetchTool)):
            if isinstance(tool, native_type) and self.permissions.resolve(ToolIdentity(operation, "allow")) != "allow":
                raise DefinitionError(
                    f"{operation} permissions require Host execution.", code="tool_permission_unsupported"
                )

    @classmethod
    def from_spec(
        cls,
        *,
        default: ToolPermissionSetting = "inherit",
        rules: dict[str, ToolPermissionSetting] | None = None,
        review: ToolReviewConfig | None = None,
        respect_mcp_annotations: bool = False,
    ) -> ToolPermissionsCapability:
        return cls(
            ToolPermissions(default=default, rules=rules or {}, respect_mcp_annotations=respect_mcp_annotations),
            review=ToolReviewConfig.model_validate(review) if review is not None else None,
        )

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        existing = ctx.deps._run_capability(TOOL_PERMISSIONS_CAPABILITY_ID)
        if existing is not None:
            if not isinstance(existing, ToolPermissionsCapability):
                raise DefinitionError("Incompatible tool reviewer.", code="capability_type_mismatch")
            return existing
        owner_type = ToolPermissionsCapability if ctx.realtime else _GraphToolPermissions
        replacement = owner_type(
            self.permissions,
            review=self.config,
            reviewer=self._reviewer,
            review_capabilities=self.review_capabilities,
            reviewers=self._reviewers,
            policy=self.policy if self.config is None else None,
        )
        replacement._context = ctx.deps
        if replacement._reviewer is None and self.config is not None:
            if ctx.agent is None:
                raise DefinitionError("Review model resolution is unavailable.", code="model_resolution_failed")
            model = await ctx.deps._model_inference(
                ModelResolutionContext(agent=ctx.agent, deps=ctx.deps), self.config.model
            )
            replacement._reviewer = AgentToolReviewer(model, self.config, capabilities=self.review_capabilities)
        ctx.deps._record_run_capability(TOOL_PERMISSIONS_CAPABILITY_ID, replacement)
        return replacement

    def decision_for(self, tool_id: str, assessment: ToolReviewAssessment) -> ToolReviewDecisionKind:
        return self.policy.decision_for(tool_id, assessment.risk)

    def has_reviewer(self, tool_id: str) -> bool:
        return match_selector(self._reviewers, tool_id) is not None or self._reviewer is not None

    async def review(self, request: ToolReviewRequest, *, context: AgentContext) -> ToolReviewResult | None:
        if self._context is not context:
            raise DefinitionError("Tool review is not bound to this run.", code="capability_scope_invalid")
        reviewer = match_selector(self._reviewers, request.tool_id) or self._reviewer
        if reviewer is None:
            return None
        if isinstance(reviewer, AgentToolReviewer):
            return ToolReviewResult.model_validate(
                await reviewer.review(
                    request,
                    context=context,
                    usage=ModelUsageBinding.for_context(
                        context, source="tool.review", tool_id=request.tool_id, tool_call_id=request.tool_call_id
                    ),
                )
            )
        try:
            async with context_free_timeout(self.config.timeout_seconds if self.config is not None else 120):
                return ToolReviewResult.model_validate(await reviewer.review(request, context=context))
        except asyncio.CancelledError:
            raise
        except TimeoutError as exc:
            raise ToolReviewError("tool_review_timeout") from exc
        except ToolReviewError:
            raise
        except Exception as exc:
            raise ToolReviewError("tool_review_failed") from exc


class _GraphToolPermissions(ToolPermissionsCapability):
    async def before_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        for tool in request_context.model_request_parameters.native_tools:
            self.check_native_tool(tool)
        return request_context


@dataclass
class _ToolPermissionsToolset(WrapperToolset[AgentContext]):
    """Apply runtime approval overrides before surface filtering and execution preparation."""

    permissions: ToolPermissions

    async def get_tools(self, ctx: RunContext[AgentContext]) -> dict[str, ToolsetTool[AgentContext]]:
        tools = await self.wrapped.get_tools(ctx)
        prepared: dict[str, ToolsetTool[AgentContext]] = {}
        for name, tool in tools.items():
            if tool.tool_def.kind == "unapproved":
                identified = identify_tool(tool)
                annotations = (identified.tool_def.metadata or {}).get("annotations")
                if self.permissions._effective_setting(tool_identity(identified.tool_def), annotations) != "inherit":
                    # Keep the source Tool and its prepared definition reusable by other Runs/Hosts.
                    tool = replace(identified, tool_def=replace(identified.tool_def, kind="function"))
            prepared[name] = tool
        return prepared

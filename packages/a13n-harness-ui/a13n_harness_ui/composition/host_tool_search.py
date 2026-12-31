"""Bind Host Tool Search presentation to the current native Run's tools."""

from collections.abc import Mapping

from a13n_harness.capabilities.browser import BrowserUseCapability
from a13n_harness.context import AgentContext
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextNext,
    ModelContextPlacement,
    ModelContextProjection,
    ModelContextProjectionRequest,
)
from a13n_harness.tools.tool_search import (
    ProxyToolSearchConfig,
    grouped_tool_name,
    proxy_control,
    proxy_control_groups,
    proxy_membership,
)
from pydantic_ai import RunContext

from a13n_harness_ui.configuration.models import AgentToolSearch, HostToolDomain
from a13n_harness_ui.schedules.capability import ScheduleCapability

HOST_TOOL_GROUP_CONTEXT_ID = "a13n.ui.host-tool-groups"
HOST_TOOL_SOURCES = {"browser": BrowserUseCapability, "schedules": ScheduleCapability}


def host_tool_names(domain: HostToolDomain, group: str) -> frozenset[str]:
    return frozenset(grouped_tool_name(group, name) for name in HOST_TOOL_SOURCES[domain].local_tool_names)


def child_tool_allowlist(tools: tuple[str, ...] | None, plan: AgentToolSearch | None) -> tuple[str, ...] | None:
    if tools is None or plan is None or not plan.enabled:
        return tools
    root_only = {
        canonical
        for name, group in plan.groups.items()
        if group.host is not None
        for canonical in host_tool_names(group.host, name)
    }
    return tuple(name for name in tools if name not in root_only)


class HostToolGroupContext(AbstractModelContextCapability):
    id = HOST_TOOL_GROUP_CONTEXT_ID

    def __init__(self, groups: Mapping[str, HostToolDomain], config: ProxyToolSearchConfig | None) -> None:
        self.groups = dict(groups)
        self.controls = (
            {"search": config.search_name, "list": config.list_name, "call": config.call_name} if config else {}
        )

    async def wrap_model_context(
        self, ctx: RunContext[AgentContext], request: ModelContextProjectionRequest, handler: ModelContextNext
    ) -> ModelContextProjection:
        projection = await handler(request)
        tools = ctx.tool_manager.tools if ctx.tool_manager is not None else None
        active: set[str] = set()
        controls: dict[str, dict[str, str]] = {}
        for tool in (tools or {}).values():
            definition = tool.tool_def
            if (
                (member := proxy_membership(definition)) is not None
                and (domain := self.groups.get(member.group)) is not None
                and member.tool in HOST_TOOL_SOURCES[domain].local_tool_names
            ):
                active.add(member.group)
            if (operation := proxy_control(definition)) is not None and self.controls.get(operation) == definition.name:
                for group in (proxy_control_groups(definition) or frozenset()) & self.groups.keys():
                    controls.setdefault(group, {})[operation] = definition.name

        lines: list[str] = []
        for group in sorted(active):
            names = controls.get(group, {})
            if not {"search", "list", "call"} <= names.keys():
                continue
            domain = self.groups[group]
            description = (
                "browser automation; `browser_*` names are operation IDs"
                if domain == "browser"
                else "schedule management; schedule tool names are operation IDs"
            )
            lines.append(
                f'{group} — {description}. Use {names["search"]} or {names["list"]}(group="{group}", '
                f'detail="full"), then {names["call"]}(group="{group}", tool=..., arguments=...).'
            )
        if not lines and not request.history.has_identity(HOST_TOOL_GROUP_CONTEXT_ID, None):
            return projection
        block = ModelContextBlock(
            source_id=HOST_TOOL_GROUP_CONTEXT_ID,
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content="<host-tool-groups>\n"
            + ("\n".join(lines) or "No Host tools are currently grouped.")
            + "\n</host-tool-groups>",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))

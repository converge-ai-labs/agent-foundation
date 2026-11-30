"""The OSS artifact's explicit internal tool contributions."""

from dataclasses import replace

from a13n_service.platform_tools import Definition, ToolContext, validate_catalog
from a13n_service.runs.memories.organization_history import authorize_tool
from a13n_service.runs.runtime import Runtime


def _history_scope(tool: Definition) -> Definition:
    async def call(ctx: ToolContext[Runtime], **arguments):
        await authorize_tool(ctx.runtime, ctx.actor, ctx.workspace_id, ctx.origin, tool.name, arguments)
        return await tool.handler(ctx, **arguments)

    return replace(tool, handler=call)


def catalog() -> tuple[Definition, ...]:
    from a13n_service.resources.agents.platform_tools import TOOLS as agents
    from a13n_service.resources.connections.platform_tools import TOOLS as connections
    from a13n_service.resources.connector_providers.platform_tools import TOOLS as connectors
    from a13n_service.resources.egress_credentials.platform_tools import TOOLS as credentials
    from a13n_service.resources.environment_templates.platform_tools import TOOLS as templates
    from a13n_service.resources.models.platform_tools import TOOLS as models
    from a13n_service.resources.providers.platform_tools import TOOLS as providers
    from a13n_service.resources.skills.platform_tools import TOOLS as skills
    from a13n_service.resources.subscriptions.platform_tools import TOOLS as subscriptions
    from a13n_service.runs.content_tools import TOOLS as content
    from a13n_service.runs.environments.egress.platform_tools import TOOLS as credential_sessions
    from a13n_service.runs.environments.platform_tools import TOOLS as environments
    from a13n_service.runs.findings.platform_tools import TOOLS as findings
    from a13n_service.runs.platform_commands import TOOLS as commands
    from a13n_service.runs.platform_queries import TOOLS as runs
    from a13n_service.runs.schedules.platform_tools import TOOLS as schedules
    from a13n_service.runs.tool_executions.platform_tools import TOOLS as executions
    from a13n_service.runs.trace_tools import TOOLS as traces
    from a13n_service.usage.platform_tools import TOOLS as usage

    result = (
        *usage,
        *subscriptions,
        *credentials,
        *credential_sessions,
        *agents,
        *models,
        *skills,
        *templates,
        *environments,
        *connections,
        *connectors,
        *providers,
        *schedules,
        *runs,
        *commands,
        *traces,
        *executions,
        *findings,
        *content,
    )
    validate_catalog(result)
    return tuple(_history_scope(tool) for tool in result)

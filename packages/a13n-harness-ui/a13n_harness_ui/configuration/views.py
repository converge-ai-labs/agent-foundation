"""Detached views of accepted configuration sources, never raw credential stores."""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

from a13n_harness_ui.errors import ConfigurationError

from .models import (
    DEFAULT_CAPABILITY_KEYS,
    HOST_TOOL_DOMAINS,
    AgentResource,
    AgentToolSearch,
    CapabilitySelection,
    LoadedHarnessUiConfiguration,
)
from .mutation import ConfigurationMutationResult, _select_target


class ConfigurationSourceInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    relative_path: str
    source_digest: str
    resource_kind: str
    resource_ids: tuple[str, ...]
    writable: bool
    content_available: bool


class ConfigurationSourceCatalog(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    generation_digest: str | None
    sources: tuple[ConfigurationSourceInfo, ...]


class ToolSearchSourceView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    resource_id: str
    name: str
    kind: Literal["mcp_server", "harness_plugin", "capability", "host"]
    enabled: bool | None
    group: str | None
    presentation: Literal["active", "dormant", "direct", "disabled", "run_conditional"]


class AgentToolSearchView(BaseModel):
    """Static source membership; never connects to MCP or discovers tools."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    agent_id: str
    tool_search: AgentToolSearch
    sources: tuple[ToolSearchSourceView, ...]


class ConfigurationSourceView(ConfigurationSourceInfo):
    generation_digest: str
    content: str | None
    upgraded_capabilities: tuple[CapabilitySelection, ...] | None = None


class ConfigurationValidation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    candidate_digest: str


class ConfigurationPublication(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    action: Literal["created", "updated", "deleted", "unchanged"]
    relative_path: str
    source_digest: str | None
    generation_digest: str

    @classmethod
    def from_result(cls, result: ConfigurationMutationResult) -> "ConfigurationPublication":
        return cls(
            action=result.action,
            relative_path=result.relative_path,
            source_digest=result.source_digest,
            generation_digest=result.configuration.source_digest,
        )


def source_catalog(source: LoadedHarnessUiConfiguration | None, configuration_path: Path) -> ConfigurationSourceCatalog:
    if source is None:
        return ConfigurationSourceCatalog(generation_digest=None, sources=())
    entries: list[ConfigurationSourceInfo] = []
    for item in source.sources:
        try:
            _select_target(configuration_path, item.relative_path, False)
            writable = True
        except ConfigurationError:
            writable = False
        entries.append(
            ConfigurationSourceInfo(
                relative_path=item.relative_path,
                source_digest=item.source_digest,
                resource_kind=item.resource_kind,
                resource_ids=item.indexed_resource_ids,
                writable=writable,
                content_available=item.resource_kind != "mcp_server",
            )
        )
    return ConfigurationSourceCatalog(generation_digest=source.source_digest, sources=tuple(entries))


def source_view(
    source: LoadedHarnessUiConfiguration | None, configuration_path: Path, relative_path: str
) -> ConfigurationSourceView:
    catalog = source_catalog(source, configuration_path)
    for info in catalog.sources:
        if info.relative_path == relative_path:
            assert source is not None
            content = source.source(relative_path).content if info.content_available else None
            upgraded = None
            if info.resource_kind == "agent" and content is not None:
                agent = source.agents[info.resource_ids[0]]
                original = tuple(
                    CapabilitySelection.model_validate(item)
                    for item in ((yaml.safe_load(content) or {}).get("capabilities") or ())
                )
                if original != agent.capabilities:
                    upgraded = agent.capabilities
            return ConfigurationSourceView(
                **info.model_dump(),
                generation_digest=source.source_digest,
                content=content,
                upgraded_capabilities=upgraded,
            )
    raise ConfigurationError("The accepted configuration source does not exist.", code="configuration_source_not_found")


def agent_tool_search_view(
    source: LoadedHarnessUiConfiguration,
    agent: AgentResource,
    *,
    mcp_server_ids: tuple[str, ...] | None = None,
    harness_plugin_ids: tuple[str, ...] | None = None,
) -> AgentToolSearchView:
    proxy = agent.tool_search or AgentToolSearch()
    owners = {
        resource_id: name
        for name, group in proxy.groups.items()
        if proxy.enabled
        for resource_id in (*group.mcp_servers, *group.harness_plugins, *group.capabilities)
    }
    selected = {
        *(source.selected_mcp_servers(agent) if mcp_server_ids is None else mcp_server_ids),
        *(source.selected_plugins(agent) if harness_plugin_ids is None else harness_plugin_ids),
    }
    sources = []
    for resource in (*source.mcp_servers.values(), *source.harness_plugins.values()):
        group = owners.get(resource.id)
        enabled = resource.id in selected
        sources.append(
            ToolSearchSourceView(
                resource_id=resource.id,
                name=resource.name,
                kind=resource.kind,
                enabled=enabled,
                group=group,
                presentation=("active" if enabled else "dormant") if group else ("direct" if enabled else "disabled"),
            )
        )
    capabilities = {item.capability for item in agent.capabilities}
    enabled_capabilities = capabilities | set(DEFAULT_CAPABILITY_KEYS)
    if not source.document.tools.enable_codeact:
        enabled_capabilities.discard("codeact")
    if source.document.tools.question_mode is None:
        enabled_capabilities.discard("user_interaction")
    for name in sorted(capabilities | {item for group in proxy.groups.values() for item in group.capabilities}):
        group = owners.get(name)
        enabled = name in enabled_capabilities
        sources.append(
            ToolSearchSourceView(
                resource_id=name,
                name=name,
                kind="capability",
                enabled=enabled,
                group=group,
                presentation=("active" if enabled else "dormant") if group else ("direct" if enabled else "disabled"),
            )
        )
    host_owners = {group.host: name for name, group in proxy.groups.items() if proxy.enabled and group.host is not None}
    sources.extend(
        ToolSearchSourceView(
            resource_id=domain,
            name=domain,
            kind="host",
            enabled=None,
            group=host_owners.get(domain),
            presentation="run_conditional",
        )
        for domain in HOST_TOOL_DOMAINS
    )
    return AgentToolSearchView(agent_id=agent.id, tool_search=proxy, sources=tuple(sources))

"""The parts of a Harness definition compiled from configuration alone: output type and tool permissions.

Revision validation compiles them once to refuse what the builder could not compile, so a stored revision
always builds.
"""

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any, cast

from a13n_harness import AgentContext
from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection
from a13n_harness.output_schema import structured_output_type
from a13n_harness.plugin_factories import HarnessPluginFactoryCatalog, HarnessPluginFactoryContext
from a13n_harness.tools import ToolPermissions, ToolPermissionSetting, source_tool_id, source_tool_prefix
from a13n_harness.tools.client import ClientToolsetDefinition
from a13n_harness.tools.client_output import client_output_tool
from a13n_harness.tools.prefix import normalize_prefix_key
from a13n_harness.toolsets.interaction import ASK_USER_QUESTION_ASYNC_TOOL_NAME
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.output import ToolOutput
from referencing import Registry, Resource
from referencing.exceptions import CannotDetermineSpecification, Unresolvable
from referencing.jsonschema import DRAFT202012

from a13n_service.infra.errors import invalid
from a13n_service.infra.platform import PlatformGroup
from a13n_service.resources.agents import toolsets
from a13n_service.resources.agents.schemas import (
    AgentConfig,
    ClientOutputAlternative,
    JsonObject,
    NativeToolSearch,
    OutputSpec,
    StructuredOutputAlternative,
    ToolSearch,
    ToolSearchGroup,
)
from a13n_service.resources.connections.schemas import ConnectionSelection

CLIENT_TOOLSET_ID = "a13n-service-client"
QUESTION_TOOL = "ask_user_question"
_MAX_REFERENCE_EXPANSIONS = 1024


def _finish_silently() -> None:
    """Complete without a final reply."""


def agent_output_type(
    config: AgentConfig,
    plugins: HarnessPluginFactoryCatalog,
    *,
    enabled: Callable[[str], bool] | None = None,
) -> Any:
    def server_tool(ref: str) -> ToolOutput[Any]:
        if ref == "builtin.finish_silently":
            return ToolOutput(_finish_silently, name="finish_silently")
        instance, _, key = ref.rpartition(":")
        selected = next((item for item in config.plugins if item.instance_name == instance), None)
        if selected is not None and (enabled is None or enabled(selected.plugin_key)):
            factory = plugins.require(selected.plugin_key)
            context = HarnessPluginFactoryContext(
                plugin_key=selected.plugin_key, plugin_id=instance, configuration=selected.config, extensions={}
            )
            tool = factory.output_tools(context).get(key)
            if tool is not None and tool.name is not None:
                return tool
        raise ValueError(f"Unavailable server output tool: {ref}")

    function_tools = toolsets.model_names(config.toolsets) | {tool.name for tool in config.client_tools}
    if config.user_questions:
        function_tools |= {QUESTION_TOOL}
    if config.async_user_questions:
        function_tools |= {ASK_USER_QUESTION_ASYNC_TOOL_NAME}
    return output_type(config.output_spec, server_tool=server_tool, function_tools=function_tools)


def output_type(
    spec: OutputSpec | None,
    *,
    server_tool: Callable[[str], ToolOutput[Any]] | None = None,
    function_tools: frozenset[str] = frozenset(),
) -> Any:
    """`str`, one structured output type, or a tuple of them for variants; `$ref`s are inlined.

    Raises `invalid_argument` at `output_spec` for a schema the Harness cannot enforce.
    """
    if spec is None:
        return str
    try:
        if spec.alternatives is not None:
            alternatives: list[Any] = []
            names: set[str] = set()
            for item in spec.alternatives:
                if item == "text":
                    if str in alternatives:
                        raise ValueError("Only one text alternative is allowed")
                    alternatives.append(str)
                    continue
                if isinstance(item, str):
                    if server_tool is None:
                        raise ValueError("Server output tools require the Agent's plugin configuration")
                    tool = server_tool(item)
                elif isinstance(item, ClientOutputAlternative):
                    tool = client_output_tool(item.name, _inline(item.schema_, item.resources), item.description)
                else:
                    assert isinstance(item, StructuredOutputAlternative)
                    tool = ToolOutput(
                        structured_output_type(_inline(item.schema_, item.resources)),
                        name=item.name,
                        description=item.description,
                    )
                assert tool.name is not None
                if tool.name in names or tool.name in function_tools:
                    raise ValueError(f"Duplicate output tool name: {tool.name}")
                names.add(tool.name)
                alternatives.append(tool)
            return tuple(alternatives)
        if spec.schema_ is None and spec.variants is None:
            return str
        if spec.schema_ is not None:
            schema = _inline(spec.schema_, spec.resources)
            return structured_output_type(schema, name=spec.name, description=spec.description)
        return tuple(
            structured_output_type(
                _inline(variant.schema_, variant.resources), name=variant.name, description=variant.description
            )
            for variant in spec.variants or ()
        )
    except Exception as error:
        # Schema checks raise their own exception types, whose messages can quote the whole schema.
        reason = str(error) if isinstance(error, ValueError) else "the schema is not a valid JSON Schema"
        raise invalid("output_spec", reason) from None


def _inline(schema: JsonObject, resources: Mapping[str, JsonObject]) -> dict[str, Any]:
    """The schema with every `$ref` replaced by its target, because model providers accept no references."""
    try:
        root = DRAFT202012.create_resource(deepcopy(schema))
        registry = Registry().with_resources(
            (name, DRAFT202012.create_resource(deepcopy(resource))) for name, resource in resources.items()
        )
        return _expand(root.contents, registry.resolver_with_root(root), frozenset(), [0])
    except CannotDetermineSpecification:
        raise ValueError("a resource declares an unknown $schema") from None
    except Unresolvable as error:
        raise ValueError(f"unresolvable reference {error.ref!r}") from None


def _expand(value: Any, resolver: Any, active: frozenset[int], expansions: list[int]) -> Any:
    if isinstance(value, list):
        return [_expand(item, resolver, active, expansions) for item in value]
    if not isinstance(value, Mapping):
        return deepcopy(value)
    reference = value.get("$ref")
    if isinstance(reference, str):
        expansions[0] += 1
        if expansions[0] > _MAX_REFERENCE_EXPANSIONS:
            raise ValueError("the schema expands too many references")
        resolved = resolver.lookup(reference)
        if id(resolved.contents) in active:
            raise ValueError("the schema is recursive")
        target = _expand(resolved.contents, resolved.resolver, active | {id(resolved.contents)}, expansions)
        siblings = {key: item for key, item in value.items() if key != "$ref"}
        if not siblings:
            return target
        # A `$ref` with sibling keywords applies both; the target's type stays visible at the top.
        combined: dict[str, Any] = {"allOf": [target, _expand(siblings, resolver, active, expansions)]}
        if isinstance(target, Mapping) and isinstance(target.get("type"), str):
            combined["type"] = target["type"]
        return combined
    nested = resolver.in_subresource(Resource.from_contents(dict(value), default_specification=DRAFT202012))
    return {key: _expand(item, nested, active, expansions) for key, item in value.items()}


def client_toolset(config: AgentConfig) -> ClientToolsetDefinition | None:
    if not config.client_tools:
        return None
    return ClientToolsetDefinition(toolset_id=CLIENT_TOOLSET_ID, tools=config.client_tools)


def tool_permissions(config: AgentConfig, connection_types: Mapping[str, str]) -> ToolPermissions:
    """Every permission the configuration sets, as rules keyed by the tool identities the Harness assigns.

    `connection_types` maps each selected connection to its type: MCP servers identify their tools under the
    `mcp` kind, connector toolsets under the plain `tool` kind.
    """
    rules = toolsets.permission_rules(config.toolsets)
    for selection in config.connection_tools:
        source, kind = selection.connection_id, "mcp" if connection_types[selection.connection_id] == "mcp" else "tool"
        if selection.tools is None:
            rules[source_tool_prefix(source, kind=kind) + "*"] = selection.permission
            rules.update(
                (source_tool_id(source, name, kind=kind), mode) for name, mode in selection.permissions.items()
            )
        else:
            rules.update(
                (source_tool_id(source, name, kind=kind), selection.permissions.get(name, selection.permission))
                for name in selection.tools
            )
    rules.update((source_tool_id(CLIENT_TOOLSET_ID, tool.name), tool.permission) for tool in config.client_tools)
    return ToolPermissions(rules=rules, respect_mcp_annotations=config.respect_mcp_annotations)


def discovered_connections(config: AgentConfig, connections: Mapping[str, toolsets.ConnectionInfo]) -> frozenset[str]:
    """Connection IDs whose tools reach the model through Tool Search rather than directly."""
    selected = config.tool_search
    if selected is None:
        return frozenset()
    active = frozenset(item.connection_id for item in config.connection_tools if item.tools != ())
    if isinstance(selected, NativeToolSearch):
        if not selected.sources.connections:
            return frozenset()
        return active - frozenset(selected.sources.exclude_connections)
    return frozenset(
        selection.connection_id
        for selection in config.connection_tools
        if _proxy_connection_group(config, selection, connections) is not None
    )


def _proxy_connection_group(
    config: AgentConfig, selection: ConnectionSelection, connections: Mapping[str, toolsets.ConnectionInfo]
) -> str | None:
    search = config.tool_search
    if not isinstance(search, ToolSearch) or selection.tools == ():
        return None
    if (automatic := search.automatic) is not None:
        if (
            automatic.connections
            and selection.connection_id not in automatic.exclude_connections
            and connections[selection.connection_id].authority == "operator"
        ):
            return toolsets.connection_group_name(selection.connection_id, selection.tool_prefix)
        return None
    return next((name for name, group in search.groups.items() if selection.connection_id in group.connections), None)


def _local_connection_prefix(config: AgentConfig, selection: ConnectionSelection, group: str | None) -> str | None:
    prefix = selection.tool_prefix
    if not isinstance(prefix, str):
        return None
    if group is None:
        return prefix
    if (
        (isinstance(config.tool_search, ToolSearch) and config.tool_search.automatic is not None)
        or selection.tool_prefix_explicit is False
        or normalize_prefix_key(prefix) == normalize_prefix_key(group)
    ):
        return None
    return prefix


def connection_tool_prefixes(config: AgentConfig, connections: Mapping[str, toolsets.ConnectionInfo]) -> dict[str, str]:
    """The local prefix for each selected source before any proxy grouping."""
    return {
        selection.connection_id: prefix
        for selection in config.connection_tools
        if (
            prefix := _local_connection_prefix(
                config, selection, _proxy_connection_group(config, selection, connections)
            )
        )
        is not None
    }


def _automatic_builtin_groups(
    config: AgentConfig, automatic: toolsets.AutomaticToolSearch
) -> dict[str, ToolSearchGroup]:
    groups: dict[str, ToolSearchGroup] = {}
    for source in toolsets.discovery_sources({}):
        if source.group_name is None:
            continue
        if source.kind == "capabilities" and source.id in automatic.capabilities:
            groups[source.group_name] = ToolSearchGroup(description=source.description, capabilities=(source.id,))
        elif source.kind == "platform" and not automatic.exclude_platform:
            platform_group = cast(PlatformGroup, source.id)
            if toolsets.enabled_tools(config.toolsets, platform_group):
                groups[source.group_name] = ToolSearchGroup(
                    description=source.description, platform_groups=(platform_group,)
                )
    return groups


def validate_tool_search_connections(config: AgentConfig, connections: Mapping[str, toolsets.ConnectionInfo]) -> None:
    search = config.tool_search
    if not isinstance(search, ToolSearch) or search.automatic is not None:
        return
    for group, selection in search.groups.items():
        for index, connection_id in enumerate(selection.connections):
            if connections[connection_id].authority != "operator":
                raise invalid(
                    f"tool_search.groups.{group}.connections.{index}",
                    "Proxy Tool Search requires operator authority; leave this MCP connection outside the group",
                )


def validate_connection_tool_prefixes(config: AgentConfig, connections: Mapping[str, toolsets.ConnectionInfo]) -> None:
    search = config.tool_search
    automatic = search.automatic if isinstance(search, ToolSearch) else None
    automatic_groups = (
        {normalize_prefix_key(name): name for name in _automatic_builtin_groups(config, automatic)}
        if automatic is not None
        else {}
    )
    prefixed: dict[tuple[str | None, str], str] = {}
    for index, selection in enumerate(config.connection_tools):
        if selection.tools == ():
            continue
        field = f"connection_tools.{index}.tool_prefix"
        group = _proxy_connection_group(config, selection, connections)
        if automatic is not None and group is not None:
            key = normalize_prefix_key(group)
            if key in automatic_groups:
                raise invalid(field, f"Tool Search group {group!r} conflicts with {automatic_groups[key]!r}")
            automatic_groups[key] = selection.connection_id
        if (prefix := _local_connection_prefix(config, selection, group)) is not None:
            namespace = group, normalize_prefix_key(prefix)
            if namespace in prefixed:
                raise invalid(field, f"Tool prefix {prefix!r} conflicts with {prefixed[namespace]!r}")
            prefixed[namespace] = selection.connection_id


def tool_search(
    config: AgentConfig,
    sources: Mapping[str, AbstractCapability[AgentContext]],
    connections: Mapping[str, toolsets.ConnectionInfo],
) -> ToolSearchPlan | None:
    """Bind presentation to the same source instances the host contributes to this agent."""
    selected = config.tool_search
    if not isinstance(selected, ToolSearch):
        return None
    groups = selected.groups
    if (automatic := selected.automatic) is not None:
        groups = _automatic_builtin_groups(config, automatic)
        for selection in config.connection_tools:
            if (group := _proxy_connection_group(config, selection, connections)) is not None:
                source_id = selection.connection_id
                source = toolsets.connection_discovery(source_id, connections[source_id].name)
                groups[group] = ToolSearchGroup(description=source.description, connections=(source_id,))
    return ToolSearchPlan(
        config=selected.config,
        groups={name: _search_selection(config, group, sources) for name, group in groups.items()},
    )


def _search_selection(
    config: AgentConfig, group: ToolSearchGroup, sources: Mapping[str, AbstractCapability[AgentContext]]
) -> ToolSearchSelection:
    capabilities = [sources[key] for key in group.connections]
    tools: dict[str, frozenset[str]] = {}
    for key, names in toolsets.discovery_members(config.toolsets, group.capabilities).items():
        if (source := sources.get(key)) is None:
            continue
        capabilities.append(source)
        if names is not None:
            assert source.id is not None
            tools[source.id] = names
    if group.platform and "platform" in sources:
        capabilities.append(sources["platform"])
    elif (
        group.platform_groups
        and (source := sources.get("platform")) is not None
        and (names := toolsets.platform_group_tools(config.toolsets, group.platform_groups))
    ):
        assert source.id is not None
        capabilities.append(source)
        tools[source.id] = names
    return ToolSearchSelection(
        description=group.description, capabilities=tuple(capabilities), plugins=group.plugins, tools=tools
    )


def declared_permissions(config: AgentConfig) -> set[ToolPermissionSetting]:
    """The permission values the configuration uses anywhere, regardless of tool identities."""
    return {
        *toolsets.permission_rules(config.toolsets).values(),
        *(selection.permission for selection in config.connection_tools),
        *(mode for selection in config.connection_tools for mode in selection.permissions.values()),
    }

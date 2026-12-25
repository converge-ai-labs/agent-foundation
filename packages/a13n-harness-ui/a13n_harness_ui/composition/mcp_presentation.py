"""Shared model-facing MCP names for a captured Agent composition."""

from dataclasses import dataclass

from a13n_harness.tools.prefix import normalize_prefix_key, prefixed_tool_name
from a13n_harness.tools.tool_search import grouped_tool_name

from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedAgentNode, ResolvedMcpRecipe
from a13n_harness_ui.errors import CompositionError


@dataclass(frozen=True, slots=True)
class McpPresentation:
    group: str | None = None
    prefix: str | None = None

    def canonical_name(self, native_name: str) -> str:
        local_name = prefixed_tool_name(self.prefix, native_name) if self.prefix is not None else native_name
        return grouped_tool_name(self.group, local_name) if self.group is not None else local_name

    @property
    def namespace(self) -> str:
        # A bounded prefix fits in the compacted stem, so this also matches shortened names.
        local_namespace = f"{self.prefix}_" if self.prefix is not None else ""
        return grouped_tool_name(self.group, local_namespace) if self.group is not None else local_namespace


def mcp_presentation(node: ResolvedAgentNode | ResolvedAcpNode, recipe: ResolvedMcpRecipe) -> McpPresentation:
    search = node.tool_search
    if search is not None and search.enabled:
        for group_name, group in search.groups.items():
            if recipe.server_id in group.mcp_servers:
                if recipe.authority != "operator":
                    raise CompositionError(
                        f"Proxy Tool Search group {group_name!r} requires operator authority; "
                        f"leave MCP server {recipe.server_id!r} outside the group.",
                        code="tool_search_invalid",
                        details={"group": group_name, "server_id": recipe.server_id},
                    )
                prefix = recipe.tool_prefix
                if not recipe.tool_prefix_explicit or (
                    prefix is not None and normalize_prefix_key(prefix) == normalize_prefix_key(group_name)
                ):
                    prefix = None
                return McpPresentation(group_name, prefix)
    return McpPresentation(prefix=recipe.tool_prefix)


def validate_mcp_prefixes(node: ResolvedAgentNode | ResolvedAcpNode) -> None:
    seen: dict[tuple[str | None, str], str] = {}
    for recipe in node.mcp_servers:
        presentation = mcp_presentation(node, recipe)
        if presentation.prefix is None:
            continue
        key = presentation.group, normalize_prefix_key(presentation.prefix)
        other = seen.get(key)
        if other is not None:
            raise CompositionError(
                f"MCP servers {other!r} and {recipe.server_id!r} share tool prefix {presentation.prefix!r}.",
                code="mcp_tool_prefix_conflict",
                details={"server_ids": [other, recipe.server_id], "tool_prefix": presentation.prefix},
            )
        seen[key] = recipe.server_id

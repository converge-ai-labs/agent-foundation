"""Model-facing materialization for externally executed client tools."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from typing import TYPE_CHECKING, Any

from pydantic_ai.tools import Tool, ToolDefinition
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset

from a13n_harness.context import AgentContext
from a13n_harness.guidance import GuidanceFragment, ToolGuidance
from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity, source_tool_id

from ._instructions import InstructionExternalToolset
from .async_deferred import AsyncDeferredToolset, external_admission_tool

if TYPE_CHECKING:
    from a13n_harness.tools.client import ClientToolsetDefinition


class ClientToolsToolset:
    """Own native model schemas for one effective client-tool surface."""

    def __init__(self, toolsets: tuple[ClientToolsetDefinition, ...]) -> None:
        self._toolsets = tuple(deepcopy(toolsets))

    def get_toolset(self) -> AbstractToolset[AgentContext] | None:
        from a13n_harness.tools.client import CLIENT_TOOL_MARKER_KEY

        native: list[AbstractToolset[AgentContext]] = []
        for toolset in self._toolsets:
            definitions: list[ToolDefinition] = []
            async_tools: list[Tool[AgentContext]] = []
            for tool in toolset.tools:
                identity = ToolIdentity(
                    source_tool_id(toolset.toolset_id, tool.name),
                    "allow" if tool.permission == "inherit" else tool.permission,
                )
                if tool.mode == "async":
                    # Keep the client permission identity while using a bounded, reserved managed ID.
                    digest = sha256(identity.tool_id.encode()).hexdigest()
                    async_tools.append(
                        external_admission_tool(
                            kind="client_tool",
                            identity=identity,
                            managed_id=f"a13n.client-tool.{digest}",
                            name=tool.name,
                            description=tool.description,
                            parameters_json_schema=deepcopy(tool.parameters_json_schema),
                        )
                    )
                    continue
                metadata: dict[str, Any] = deepcopy(tool.metadata)
                metadata[TOOL_IDENTITY_KEY] = identity
                metadata[CLIENT_TOOL_MARKER_KEY] = {
                    "declared_name": tool.name,
                    "toolset_id": toolset.toolset_id,
                }
                definitions.append(
                    ToolDefinition(
                        name=tool.name,
                        description=tool.description,
                        parameters_json_schema=deepcopy(tool.parameters_json_schema),
                        # External schemas need not satisfy provider strict-mode constraints.
                        strict=False,
                        metadata=metadata,
                    )
                )
            fragments = tuple(
                GuidanceFragment(text=f"Client tool `{tool.name}`: {tool.instruction}", all_of=(tool.name,))
                for tool in toolset.tools
                if tool.instruction is not None
            )
            guidance = ToolGuidance(None, fragments) if fragments else None
            if definitions:
                native.append(InstructionExternalToolset(definitions, id=toolset.toolset_id, guidance=guidance))
            if async_tools:
                native.append(
                    AsyncDeferredToolset(tools=async_tools, id=f"async:{toolset.toolset_id}", guidance=guidance)
                )
        if not native:
            return None
        if len(native) == 1:
            return native[0]
        return CombinedToolset(native)


__all__ = ["ClientToolsToolset"]

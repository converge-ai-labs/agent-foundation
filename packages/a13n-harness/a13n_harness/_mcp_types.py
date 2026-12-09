"""MCP type checks that keep optional transports off the cold path."""

from __future__ import annotations

from sys import modules
from typing import TYPE_CHECKING, Any, TypeIs

if TYPE_CHECKING:
    from pydantic_ai.mcp import MCPToolset


def is_mcp_toolset(value: object) -> TypeIs[MCPToolset[Any]]:
    module = modules.get("pydantic_ai.mcp")
    toolset_type = getattr(module, "MCPToolset", None)
    return toolset_type is not None and isinstance(value, toolset_type)


def is_exact_mcp_server(value: object) -> bool:
    module = modules.get("a13n_harness.mcp")
    return type(value) is getattr(module, "MCPServer", None)

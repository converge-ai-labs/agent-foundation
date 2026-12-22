"""Harness client foundation for Agent Client Protocol sessions."""

from typing import TYPE_CHECKING, Any

from .tool_identity import acp_host_tool_name, acp_host_tool_turn_id, acp_wrapped_host_tool
from .transport import (
    AcpChannel,
    AcpError,
    AcpTransport,
    LocalStdioTransport,
    StreamChannel,
)

if TYPE_CHECKING:
    from .client import AcpEnvironmentClient, AcpRunBinding, AcpUpdate, ConfigOption
    from .mcp import AcpHostToolBridge, AcpHostToolScope
    from .session import AcpSessionRuntime, AcpSessionSetup, PromptBlock, SteeringOutcome, connect_streams


def __getattr__(name: str) -> Any:
    # Import the SDK only when a session, client, or Host tool bridge is needed.
    if name in {"AcpEnvironmentClient", "AcpRunBinding", "AcpUpdate", "ConfigOption"}:
        from . import client

        return getattr(client, name)
    if name in {"AcpHostToolBridge", "AcpHostToolScope"}:
        from . import mcp

        return getattr(mcp, name)
    if name in {"AcpSessionRuntime", "AcpSessionSetup", "PromptBlock", "SteeringOutcome", "connect_streams"}:
        from . import session

        return getattr(session, name)
    raise AttributeError(name)


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))


__all__ = [
    "AcpChannel",
    "AcpEnvironmentClient",
    "AcpError",
    "AcpHostToolBridge",
    "AcpHostToolScope",
    "AcpRunBinding",
    "AcpSessionRuntime",
    "AcpSessionSetup",
    "AcpTransport",
    "AcpUpdate",
    "ConfigOption",
    "LocalStdioTransport",
    "PromptBlock",
    "SteeringOutcome",
    "StreamChannel",
    "acp_host_tool_name",
    "acp_host_tool_turn_id",
    "acp_wrapped_host_tool",
    "connect_streams",
]

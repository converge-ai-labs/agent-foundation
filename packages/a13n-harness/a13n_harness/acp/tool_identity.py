"""Host tool identifiers shared by ACP execution and history projection."""

SERVER_NAME = "harness-host"
SERVER_PREFIXES = (f"mcp__{SERVER_NAME}__", f"mcp_{SERVER_NAME}_", f"{SERVER_NAME}/", f"{SERVER_NAME}.")
UNANCHORED_CALL_PREFIX = "acp-host:"


def acp_host_tool_name(name: str) -> str:
    """Return the canonical name for a qualified harness-host tool."""
    for prefix in SERVER_PREFIXES:
        if name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix) :]
    return name


def acp_host_tool_turn_id(tool_call_id: str | None) -> str | None:
    """Return the Run's input identity for a host call without a peer anchor."""
    if tool_call_id is None or not tool_call_id.startswith(UNANCHORED_CALL_PREFIX):
        return None
    run_id, _, _ = tool_call_id.removeprefix(UNANCHORED_CALL_PREFIX).rpartition(":")
    return run_id or None

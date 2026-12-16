"""Managed invocation, deferred continuation, and client-tool contracts."""
# ruff: noqa: F401  # `_EXPORTS` owns the surface; these imports serve type checkers.

from typing import TYPE_CHECKING, Any

from a13n_harness._exports import exported_names, load_export

if TYPE_CHECKING:
    from a13n_harness.tools.approval import (
        APPROVAL_PRESENTATION_KEY,
        ApprovalPresentation,
        ToolApprovalContext,
    )
    from a13n_harness.tools.client import (
        ClientToolDefinition,
        ClientToolsCapability,
        ClientToolsetDefinition,
        ClientToolsSpec,
    )
    from a13n_harness.tools.deferred import DeferredToolResume
    from a13n_harness.tools.identity import (
        ToolIdentity,
        ToolIdentityToolset,
        ToolPermissionMode,
        source_tool_id,
        source_tool_prefix,
    )
    from a13n_harness.tools.invocation import InvocationScope, ToolInvocationContext, current_invocation_scope
    from a13n_harness.tools.metadata import (
        HARNESS_TOOL_METADATA_KEY,
        RECOVERY_RETRY_SAFE_METADATA_KEY,
        HarnessTool,
        HarnessToolMetadata,
        ToolOutputPolicy,
        recovery_retryable,
    )
    from a13n_harness.tools.permissions import ToolPermissions, ToolPermissionsCapability, ToolPermissionSetting
    from a13n_harness.tools.prefix import (
        MAX_ACP_EXPORT_TOOL_NAME_LENGTH,
        MAX_FLAT_TOOL_NAME_LENGTH,
        MAX_TOOL_PREFIX_LENGTH,
        RESERVED_TOOL_PREFIXES,
        BoundedPrefixToolset,
        ToolPrefix,
        compact_tool_name,
        derive_tool_prefix,
        normalize_prefix_key,
        prefixed_tool_name,
    )

_EXPORTS = {
    "a13n_harness.tools.approval": (
        "APPROVAL_PRESENTATION_KEY",
        "ApprovalPresentation",
        "ToolApprovalContext",
    ),
    "a13n_harness.tools.client": (
        "ClientToolDefinition",
        "ClientToolsCapability",
        "ClientToolsSpec",
        "ClientToolsetDefinition",
    ),
    "a13n_harness.tools.deferred": ("DeferredToolResume",),
    "a13n_harness.tools.identity": (
        "ToolIdentity",
        "ToolIdentityToolset",
        "ToolPermissionMode",
        "source_tool_id",
        "source_tool_prefix",
    ),
    "a13n_harness.tools.invocation": (
        "InvocationScope",
        "ToolInvocationContext",
        "current_invocation_scope",
    ),
    "a13n_harness.tools.metadata": (
        "HARNESS_TOOL_METADATA_KEY",
        "HarnessTool",
        "HarnessToolMetadata",
        "RECOVERY_RETRY_SAFE_METADATA_KEY",
        "ToolOutputPolicy",
        "recovery_retryable",
    ),
    "a13n_harness.tools.prefix": (
        "MAX_ACP_EXPORT_TOOL_NAME_LENGTH",
        "MAX_FLAT_TOOL_NAME_LENGTH",
        "MAX_TOOL_PREFIX_LENGTH",
        "RESERVED_TOOL_PREFIXES",
        "BoundedPrefixToolset",
        "ToolPrefix",
        "compact_tool_name",
        "derive_tool_prefix",
        "normalize_prefix_key",
        "prefixed_tool_name",
    ),
    "a13n_harness.tools.permissions": (
        "ToolPermissionSetting",
        "ToolPermissions",
        "ToolPermissionsCapability",
    ),
}


def __getattr__(name: str) -> Any:
    return load_export(__name__, globals(), _EXPORTS, name)


__all__ = exported_names(_EXPORTS)

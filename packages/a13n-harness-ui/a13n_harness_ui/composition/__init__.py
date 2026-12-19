"""Harness UI accepted-generation resolution and per-Run composition."""

from typing import TYPE_CHECKING, Any

from .models import (
    DependencyProvenance,
    ResolvedAgentNode,
    ResolvedCapabilityRecipe,
    ResolvedContentPlugin,
    ResolvedEnvironmentProfile,
    ResolvedMcpRecipe,
    ResolvedModelRecipe,
    ResolvedPluginRecipe,
    ResolvedRunComposition,
    ResolvedRunExtensionRecipe,
    ResolvedSubagent,
)
from .resolver import (
    IMPLICIT_NATIVE_PROFILE,
    PACKAGE_PROMPT_REVISION,
    PACKAGE_SYSTEM_PROMPT,
    AgentCompositionResolver,
    ThreadCompositionSelection,
)
from .service import (
    AcceptedComposition,
    CompositionAcceptanceService,
    PublishedRunComposition,
    RunCompositionService,
)

if TYPE_CHECKING:
    from .reconstruction import AgentReconstructor, ReconstructedAgent


def __getattr__(name: str) -> Any:
    if name in {"AgentReconstructor", "ReconstructedAgent"}:
        from . import reconstruction

        return getattr(reconstruction, name)
    raise AttributeError(name)


__all__ = [
    "IMPLICIT_NATIVE_PROFILE",
    "PACKAGE_PROMPT_REVISION",
    "PACKAGE_SYSTEM_PROMPT",
    "AcceptedComposition",
    "AgentCompositionResolver",
    "AgentReconstructor",
    "CompositionAcceptanceService",
    "DependencyProvenance",
    "PublishedRunComposition",
    "ReconstructedAgent",
    "ResolvedAgentNode",
    "ResolvedCapabilityRecipe",
    "ResolvedContentPlugin",
    "ResolvedEnvironmentProfile",
    "ResolvedMcpRecipe",
    "ResolvedModelRecipe",
    "ResolvedPluginRecipe",
    "ResolvedRunComposition",
    "ResolvedRunExtensionRecipe",
    "ResolvedSubagent",
    "RunCompositionService",
    "ThreadCompositionSelection",
]

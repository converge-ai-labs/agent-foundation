"""Creation-time tool choices, not a runtime compatibility or fallback engine.

Upstream owns transport support and native tool validation. These suggestions
also account for the Host function tools in the coding Agent starter template.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from pydantic import JsonValue

from a13n_harness_ui.model_presets import API_MODEL_SUGGESTIONS, API_PROVIDER_BY_ROUTE

NATIVE_TOOLS_DOCS = "https://pydantic.dev/docs/ai/tools-toolsets/native-tools/"


@dataclass(frozen=True, slots=True)
class ToolChoice:
    key: str
    label: str
    description: str
    recommended: bool = False


_CITATIONS = ToolChoice("citations", "Citations", "Ask the provider for reply citations.", True)

_NATIVE_CHOICES = (
    ToolChoice("x_search", "X Search · native", "Search X posts through xAI; separate from general web search."),
    ToolChoice(
        "image_generation",
        "Image Generation · native",
        "Save generated images to Thread tmp; return file paths. Uses image quota.",
        True,
    ),
    ToolChoice(
        "code_execution",
        "Code Execution · native",
        "Provider sandbox, not your workspace shell; files stay with the provider.",
    ),
    ToolChoice(
        "mcp_server",
        "Remote MCP · provider-hosted",
        "Requires a public remote server URL and label; provider connects, not the Host.",
    ),
    ToolChoice(
        "file_search",
        "File Search · native",
        "Requires provider stores; no local uploads. Google: deselect other native tools first.",
    ),
    ToolChoice(
        "advisor", "Advisor · native", "Requires an advisor model ID; additional model usage is billed by the provider."
    ),
)


def tool_choices(
    route: str, *, authentication: str | None = None, base_url: str | None = None
) -> tuple[ToolChoice, ...]:
    """Offer adapter candidates; preselect only reviewed coding-Agent connections."""
    provider, _, model = route.partition(":")
    kinds: set[str] = set()
    known = authentication in {"codex_subscription", "grok_subscription"} or model in API_MODEL_SUGGESTIONS.get(
        provider, ()
    )
    if authentication == "codex_subscription":
        kinds = {"image_generation"}
    elif authentication == "grok_subscription":
        kinds = set()
    else:
        preset = API_PROVIDER_BY_ROUTE.get(provider)
        official = preset is not None and (base_url is None or base_url.rstrip("/") == preset.base_url.rstrip("/"))
        # A custom endpoint is unverified, not evidence of missing adapter support.
        # Offer explicit choices, but preselect only reviewed official connections.
        known = known and official
        # Import only the selected adapter: loading unrelated SDKs makes the
        # first options preview expensive even for routes with no native tools.
        model_type = None
        if provider == "openai-responses":
            from pydantic_ai.models.openai import OpenAIResponsesModel

            model_type = OpenAIResponsesModel
        elif provider == "anthropic":
            from pydantic_ai.models.anthropic import AnthropicModel

            model_type = AnthropicModel
        elif provider == "google":
            from pydantic_ai.models.google import GoogleModel

            model_type = GoogleModel
        elif provider == "openrouter":
            from pydantic_ai.models.openrouter import OpenRouterModel

            model_type = OpenRouterModel
        elif provider == "xai":
            from pydantic_ai.models.xai import XaiModel

            model_type = XaiModel
        if model_type is not None:
            kinds = {tool.kind for tool in model_type.supported_native_tools()}
        if provider == "anthropic":
            from pydantic_ai.profiles.anthropic import anthropic_model_profile

            profile_tools = (anthropic_model_profile(model) or {}).get("supported_native_tools")
            if profile_tools is not None:
                kinds &= {tool.kind for tool in profile_tools}
        if provider == "google":
            from pydantic_ai.profiles.google import google_model_profile

            profile = google_model_profile(model) or {}
            if not profile.get("google_supports_tool_combination", False) or not profile.get("supports_tools", True):
                kinds.clear()
            # Gemini image-only models cannot use the starter's function tools.
            kinds.discard("image_generation")
    choices = _NATIVE_CHOICES
    if provider in {"anthropic", "bedrock", "xai"} or authentication == "grok_subscription":
        choices = (*choices, _CITATIONS)
        kinds.add(_CITATIONS.key)
        known = known or (provider == "bedrock" and base_url is None)
    return tuple(
        replace(
            choice,
            recommended=choice.recommended
            and known
            and not (authentication == "codex_subscription" and choice.key == "image_generation"),
        )
        for choice in choices
        if choice.key in kinds
    )


def starter_web_capability(
    route: str, *, authentication: str | None = None, base_url: str | None = None
) -> dict[str, JsonValue]:
    provider, _, model = route.partition(":")
    preset = API_PROVIDER_BY_ROUTE.get(provider)
    official = preset is not None and (not base_url or base_url.rstrip("/") == preset.base_url.rstrip("/"))
    reviewed = official and model in API_MODEL_SUGGESTIONS.get(provider, ())
    codex = authentication == "codex_subscription"
    native_scrape = reviewed and provider in {"anthropic", "google"}
    native_search = (
        codex or authentication == "grok_subscription" or native_scrape or (reviewed and provider == "openai-responses")
    )
    search: dict[str, JsonValue] = {"backends": ["native", "default"] if native_search else ["default"]}
    if codex:
        search["native"] = {"external_web_access": True}
    return {
        "capability": "web",
        "configuration": {
            "search": search,
            "scrape": {"backends": ["native", "default"] if native_scrape else ["default"]},
        },
    }


def selected_tool_capabilities(
    selected: tuple[str, ...],
    *,
    parameters: Mapping[str, Mapping[str, JsonValue]] | None = None,
) -> list[dict[str, JsonValue]]:
    """Materialize ordinary Capability selections; upstream validates native options."""
    from pydantic_ai.capabilities import NativeTool

    parameters = parameters or {}
    capabilities: list[dict[str, JsonValue]] = []
    for key in selected:
        if key == _CITATIONS.key:
            capabilities.append({"capability": "Citations", "configuration": dict(parameters.get(key, {}))})
            continue
        options: dict[str, Any] = {"kind": key, **parameters.get(key, {})}
        if key not in {choice.key for choice in _NATIVE_CHOICES}:
            raise ValueError(f"Unknown model tool: {key}")
        NativeTool.from_spec(**options)
        capabilities.append(
            {
                "capability": "native_image_generation",
                "configuration": {k: v for k, v in options.items() if k != "kind"},
            }
            if key == "image_generation"
            else {"capability": "NativeTool", "configuration": options}
        )
    return capabilities

"""Compose request-only prompt caching defaults for native Model routes."""

from a13n_harness.providers.model.routes import ROUTE_ALIASES
from pydantic import JsonValue

from a13n_harness_ui.configuration.models import AutoPromptCacheConfiguration

ANTHROPIC_BLOCK_CACHE_KEYS = (
    "anthropic_cache_instructions",
    "anthropic_cache_tool_definitions",
    "anthropic_cache_messages",
)
OPENROUTER_BLOCK_CACHE_KEYS = (
    "openrouter_cache_instructions",
    "openrouter_cache_tool_definitions",
    "openrouter_cache_messages",
)


def apply_prompt_cache_defaults(
    route: str, settings: dict[str, JsonValue], policy: AutoPromptCacheConfiguration
) -> dict[str, JsonValue]:
    provider, _, model = route.partition(":")
    provider = ROUTE_ALIASES.get(provider, provider)
    openrouter_anthropic = provider == "openrouter" and model.startswith("anthropic/")
    override = None
    if provider == "anthropic" or openrouter_anthropic:
        override = policy.anthropic
    elif provider in {"openai", "openai-responses", "openai-chat"}:
        override = policy.openai
    resolved = policy.default if override is None else override
    if resolved is False or "cache" in settings or (provider == "anthropic" and "anthropic_cache" in settings):
        return settings
    effective = {**settings, "cache": resolved}
    if provider == "anthropic" or openrouter_anthropic:
        ttl = True if resolved is True else "5m" if resolved in {"5m", "30m"} else "1h"
        effective["cache"] = ttl
        keys = OPENROUTER_BLOCK_CACHE_KEYS if openrouter_anthropic else ANTHROPIC_BLOCK_CACHE_KEYS
        for key in keys:
            effective.setdefault(key, ttl)
    return effective

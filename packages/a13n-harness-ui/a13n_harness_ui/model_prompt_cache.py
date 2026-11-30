"""Compose request-only prompt caching defaults for native Model routes."""

from a13n_harness.providers.model.routes import ROUTE_ALIASES
from pydantic import JsonValue

from a13n_harness_ui.configuration.models import AutoPromptCache

ANTHROPIC_BLOCK_CACHE_KEYS = (
    "anthropic_cache_instructions",
    "anthropic_cache_tool_definitions",
    "anthropic_cache_messages",
)
ANTHROPIC_CACHE_KEYS = frozenset(("anthropic_cache", *ANTHROPIC_BLOCK_CACHE_KEYS))


def apply_prompt_cache_defaults(
    route: str, settings: dict[str, JsonValue], mode: AutoPromptCache
) -> dict[str, JsonValue]:
    provider, _, model = route.partition(":")
    provider = ROUTE_ALIASES.get(provider, provider)
    if mode == "off" or "cache" in settings:
        return settings
    if mode == "anthropic" and not (
        provider == "anthropic" or (provider == "openrouter" and model.startswith("anthropic/"))
    ):
        return settings
    effective = {**settings, "cache": True}
    if provider == "anthropic" and not ANTHROPIC_CACHE_KEYS.intersection(settings):
        effective.update(dict.fromkeys(ANTHROPIC_BLOCK_CACHE_KEYS, True))
    return effective

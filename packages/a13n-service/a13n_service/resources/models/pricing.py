"""Resolve an exact metered channel, independently of the public model directory."""

from collections.abc import Mapping
from urllib.parse import urlsplit

from a13n_harness.pricing import ModelPricingEntry, PricingCatalog, get_current_pricing_catalog
from anyio import to_thread

from a13n_service.providers.realtime import PROTOCOLS
from a13n_service.resources.models.schemas import ModelConfig, PricingMode, PricingStatus

# Catalog namespace is a billing identity, not a provider name or a list of picker channels.
# A namespace can be known even when Harness does not yet have an entry in it.
_CHANNELS = {
    "anthropic": "anthropic",
    "azure_openai": "azure",
    "cerebras": "cerebras",
    "cloudflare_ai_gateway": "cloudflare-ai-gateway",
    "deepseek": "deepseek",
    "fireworks": "fireworks",
    "google_gemini": "google",
    "google_vertex": "google-vertex",
    "minimax": "minimax",
    "openai": "openai",
    "openrouter": "openrouter",
    "sambanova": "sambanova",
    "together": "together",
    "typesafe": "typesafe",
    "vercel": "vercel",
    "xai": "x-ai",
}
_REGIONAL_TYPES = frozenset({"alibaba_model_studio", "aws_bedrock", "moonshot", "zhipu"})


def default_pricing_mode(provider_type: str) -> PricingMode:
    """Metered provider types follow their channel. Subscriptions, Ollama and unknown types opt out."""
    return "catalog" if provider_type in _CHANNELS or provider_type in _REGIONAL_TYPES else "none"


async def current_catalog() -> PricingCatalog:
    """Capture the current in-process price snapshot outside database sessions and off the event loop."""
    return await to_thread.run_sync(get_current_pricing_catalog)


def _channel(provider_type: str, config: Mapping[str, object], model_api: str) -> str | None:
    if provider_type == "alibaba_model_studio":
        match config.get("domain_type"):
            case "mainland_china":
                return "alibaba-cn"
            case "international":
                return "alibaba"
            case _:
                return None
    if provider_type == "aws_bedrock":
        region = config.get("region")
        if model_api == "bedrock.converse" and isinstance(region, str) and region and not region.startswith("cn-"):
            return "aws"
        return None
    if provider_type in ("moonshot", "zhipu"):
        base_url = config.get("base_url")
        # Configured endpoints are validated when the provider is saved. An explicit
        # URL without a hostname cannot select the default regional channel.
        host = None
        if isinstance(base_url, str):
            try:
                host = urlsplit(base_url).hostname
            except ValueError:
                return None
            if host is None:
                return None
        if provider_type == "moonshot":
            return {None: "moonshotai-cn", "api.moonshot.cn": "moonshotai-cn", "api.moonshot.ai": "moonshotai"}.get(
                host
            )
        return {None: "zhipuai", "open.bigmodel.cn": "zhipuai", "api.z.ai": "zai"}.get(host)
    return _CHANNELS.get(provider_type)


def catalog_price(
    catalog: PricingCatalog, provider_type: str, provider_config: Mapping[str, object], model: ModelConfig
) -> ModelPricingEntry | None:
    if model.model_api in PROTOCOLS:
        return None
    channel = _channel(provider_type, provider_config, model.model_api)
    return catalog.get(f"{channel}:{model.model_name}") if channel is not None else None


def pricing_status(mode: PricingMode, price: ModelPricingEntry | None) -> PricingStatus:
    if mode == "none":
        return "off"
    return "priced" if price is not None else "missing"

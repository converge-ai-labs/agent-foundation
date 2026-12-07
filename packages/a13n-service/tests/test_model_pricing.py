"""Runtime pricing uses the configured channel and exact upstream ID."""

import pytest
from a13n_harness.pricing import ModelPricingEntry, PricingCatalog
from a13n_service.resources.models.pricing import catalog_price, default_pricing_mode
from a13n_service.resources.models.schemas import ModelConfig

from .test_models import price


def entry(channel: str, model: str, *, rate: str = "5", revision: str = "r1") -> ModelPricingEntry:
    return ModelPricingEntry.model_validate(
        {**price(model, input_mtok=rate), "provider": channel, "source": "test", "source_revision": revision}
    )


@pytest.mark.parametrize(
    ("provider_type", "config", "api", "channel"),
    [
        ("alibaba_model_studio", {"domain_type": "international"}, "openai.chat_completions", "alibaba"),
        ("anthropic", {}, "anthropic.messages", "anthropic"),
        ("aws_bedrock", {"region": "us-east-1"}, "bedrock.converse", "aws"),
        ("azure_openai", {}, "openai.responses", "azure"),
        ("cerebras", {}, "openai.chat_completions", "cerebras"),
        ("cloudflare_ai_gateway", {}, "openai.chat_completions", "cloudflare-ai-gateway"),
        ("deepseek", {}, "openai.chat_completions", "deepseek"),
        ("fireworks", {}, "openai.chat_completions", "fireworks"),
        ("google_gemini", {}, "google.generate_content", "google"),
        ("google_vertex", {}, "google.generate_content", "google-vertex"),
        ("minimax", {}, "anthropic.messages", "minimax"),
        ("moonshot", {}, "openai.chat_completions", "moonshotai-cn"),
        ("ollama", {}, "openai.chat_completions", None),
        ("openai", {"base_url": "https://gateway.example/v1"}, "openai.responses", "openai"),
        ("openai_chatgpt", {}, "openai.responses", None),
        ("openrouter", {}, "openrouter.chat_completions", "openrouter"),
        ("sambanova", {}, "openai.chat_completions", "sambanova"),
        ("together", {}, "openai.chat_completions", "together"),
        ("typesafe", {}, "openai.chat_completions", "typesafe"),
        ("vercel", {}, "openai.chat_completions", "vercel"),
        ("xai", {}, "openai.chat_completions", "x-ai"),
        ("zhipu", {}, "openai.chat_completions", "zhipuai"),
        ("extension", {}, "openai.chat_completions", None),
    ],
)
def test_exact_channel_and_provider_default(provider_type, config, api, channel):
    model = ModelConfig(model_name="org/model-v1", model_api=api)
    candidates = [entry(value, "org/model-v1") for value in ("openai", "google", "aws", "cloudflare-workers-ai")]
    expected = entry(channel, model.model_name) if channel else None
    if expected is not None:
        candidates.append(expected)
    catalog = PricingCatalog({value.key: value for value in candidates})
    assert default_pricing_mode(provider_type) == ("catalog" if channel else "none")
    assert catalog_price(catalog, provider_type, config, model) is expected
    assert catalog_price(catalog, provider_type, config, model.model_copy(update={"model_name": "model-v1"})) is None
    assert (
        catalog_price(catalog, provider_type, config, model.model_copy(update={"model_name": "org/model-V1"})) is None
    )


@pytest.mark.parametrize(
    ("provider_type", "config", "api", "channel"),
    [
        ("alibaba_model_studio", {"domain_type": "mainland_china"}, "openai.chat_completions", "alibaba-cn"),
        ("alibaba_model_studio", {"domain_type": "unknown"}, "openai.chat_completions", None),
        ("aws_bedrock", {"region": "cn-north-1"}, "bedrock.converse", None),
        ("aws_bedrock", {"region": "us-east-1"}, "bedrock.mantle", None),
        ("moonshot", {"base_url": "https://api.moonshot.ai/v1"}, "openai.chat_completions", "moonshotai"),
        ("moonshot", {"base_url": "https://api.moonshot.cn/v1"}, "openai.chat_completions", "moonshotai-cn"),
        ("moonshot", {"base_url": "https://api.moonshot.ai.example/v1"}, "openai.chat_completions", None),
        ("zhipu", {"base_url": "https://api.z.ai/api/paas/v4"}, "openai.chat_completions", "zai"),
        ("zhipu", {"base_url": "https://open.bigmodel.cn/api/paas/v4"}, "openai.chat_completions", "zhipuai"),
        ("zhipu", {"base_url": "https://proxy.example/"}, "openai.chat_completions", None),
        ("cloudflare_ai_gateway", {}, "openai.chat_completions", None),
        ("google_vertex", {}, "google.generate_content", None),
        ("sambanova", {}, "openai.chat_completions", None),
        ("vercel", {}, "openai.chat_completions", None),
    ],
)
def test_no_substitute_for_region_api_or_gateway(provider_type, config, api, channel):
    entries = [
        entry(name, "test")
        for name in (
            "alibaba",
            "alibaba-cn",
            "aws",
            "moonshotai",
            "moonshotai-cn",
            "zai",
            "zhipuai",
            "google",
            "cloudflare-workers-ai",
            "openai",
            "anthropic",
        )
    ]
    catalog = PricingCatalog({value.key: value for value in entries})
    assert default_pricing_mode(provider_type) == "catalog"
    assert catalog_price(catalog, provider_type, config, ModelConfig(model_name="test", model_api=api)) is (
        catalog[f"{channel}:test"] if channel is not None else None
    )

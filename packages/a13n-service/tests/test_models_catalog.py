"""The models.dev model catalog: reading its document, refreshing it from a real HTTP server, and its route."""

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any

import anyio
import httpx2
import pytest
from a13n_harness import ModelCapability, RunConfiguration
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.model.builtins import BUILT_IN_MODEL_PROVIDERS
from a13n_harness.providers.model.openrouter import supports_catalog_audio
from a13n_harness.spec import HarnessModelCharacteristics
from a13n_service.resources.models import catalog as catalog_module
from a13n_service.resources.models.catalog import (
    MAX_BYTES,
    REFRESH_SECONDS,
    RETRY_SECONDS,
    ModelsDevCatalog,
    catalog_channels,
)
from a13n_service.resources.models.models_dev import (
    MAX_MODELS,
    MAX_PROVIDERS,
    UNSUPPORTED_PRICING,
    parse_catalog,
)
from a13n_service.resources.models.schemas import CatalogModel, CatalogRef, ModelCatalog
from fastapi import FastAPI, Response
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider

CHANNELS = frozenset({"openai", "anthropic", "amazon-bedrock", "google-vertex", "openrouter"})
LOOPBACK = EndpointPolicy()


def model(**changes: Any) -> dict[str, Any]:
    return {
        "name": "Future",
        "release_date": "2026-04-23",
        "last_updated": "2026-05-01",
        "modalities": {"input": ["text", "image"], "output": ["text"]},
        "limit": {"context": 100000},
        "cost": {"input": 5, "output": 30},
        **changes,
    }


def document(providers: dict[str, Any], models: dict[str, Any] | None = None) -> bytes:
    return json.dumps({"providers": providers, "models": models or {}}).encode()


def one(cost: object) -> CatalogModel:
    [item] = parse_catalog(document({"openai": {"models": {"future": model(cost=cost)}}}), CHANNELS)
    return item


def test_the_catalog_offers_recent_text_models_of_served_channels() -> None:
    items = parse_catalog(
        document(
            {
                "openai": {
                    "name": "OpenAI",
                    "models": {
                        "future": model(id="future-model"),
                        "gpt-realtime-2.1": model(
                            type="realtime",
                            modalities={"input": ["text", "audio", "image"], "output": ["text", "audio"]},
                        ),
                        "old": model(release_date="2026-04-22"),
                        "undated": model(release_date=""),
                        "images": model(modalities={"input": ["text"], "output": ["image"]}),
                        "broken": {"release_date": "2026-04-23", "modalities": None},
                    },
                },
                "heroku": {"name": "Heroku", "models": {"elsewhere": model()}},
            }
        ),
        CHANNELS,
    )
    item, realtime = items
    assert realtime.ref == CatalogRef(provider="openai", model="gpt-realtime-2.1")
    assert realtime.model_api == "openai.realtime"
    assert item.ref == CatalogRef(provider="openai", model="future-model")
    assert (item.identity, item.name, item.provider_name) == ("openai/future-model", "Future", "OpenAI")
    assert item.characteristics.context_window_tokens == 100000
    assert item.characteristics.capabilities == {ModelCapability.IMAGE_UNDERSTANDING}


@pytest.mark.parametrize(
    ("provider", "name", "api"),
    [("azure", "gpt-realtime-2.1", "azure.realtime"), ("google", "gemini-3.1-flash-live-preview", "google.realtime")],
)
def test_catalog_routes_native_live_models(provider, name, api):
    payload = document(
        {
            provider: {
                "models": {
                    name: model(
                        type="realtime",
                        modalities={"input": ["audio", "image"], "output": ["audio"]},
                    )
                }
            }
        }
    )
    [item] = parse_catalog(payload, frozenset({provider}))
    assert item.model_api == api
    assert ModelCapability.IMAGE_UNDERSTANDING in item.characteristics.capabilities


def test_input_modalities_declare_the_understanding_capabilities() -> None:
    inputs = {"input": ["text", "image", "audio", "video", "pdf"], "output": ["text"]}
    [item] = parse_catalog(document({"openai": {"models": {"omni": model(modalities=inputs)}}}), CHANNELS)
    assert item.characteristics.capabilities == {
        ModelCapability.IMAGE_UNDERSTANDING,
        ModelCapability.AUDIO_UNDERSTANDING,
        ModelCapability.VIDEO_UNDERSTANDING,
        ModelCapability.DOCUMENT_UNDERSTANDING,
    }


def test_the_catalog_channels_are_those_the_registered_types_serve() -> None:
    channels = catalog_channels(BUILT_IN_MODEL_PROVIDERS)
    assert {
        "openai",
        "openrouter",
        "amazon-bedrock",
        "google-vertex",
        "azure",
        "fireworks-ai",
        "togetherai",
        "cloudflare-ai-gateway",
    } <= channels
    assert "volcengine" not in channels


def test_a_document_beyond_its_bounds_is_refused() -> None:
    with pytest.raises(ValueError, match="provider limit"):
        parse_catalog(document({f"p{index}": {} for index in range(MAX_PROVIDERS + 1)}), CHANNELS)
    with pytest.raises(ValueError, match="model limit"):
        parse_catalog(document({"openai": {"models": {f"m{index}": {} for index in range(MAX_MODELS + 1)}}}), CHANNELS)
    with pytest.raises(ValueError, match="no providers"):
        parse_catalog(b"[]", CHANNELS)


def test_copies_of_one_model_share_its_identity_without_collapsing_versions() -> None:
    directory = {
        "anthropic/claude-opus-4-8": {"name": "Claude Opus 4.8"},
        "anthropic/claude-opus-5": {"name": "Claude Opus 5"},
        "a/model-1": {"name": "Same"},
        "b/model-1": {"name": "Same"},
    }
    offered = {
        "anthropic": ["claude-opus-4-8", "claude-opus-4-8-20260101", "claude-opus-5"],
        "amazon-bedrock": ["au.anthropic.claude-opus-4-8", "global.anthropic.claude-opus-4-8"],
        "openrouter": ["anthropic/claude-opus-4.8", "model-1"],
        "google-vertex": ["claude-opus-4-8@default"],
    }
    providers = {
        channel: {"models": {name: model(id=name, name="Channel name") for name in names}}
        for channel, names in offered.items()
    }
    identities = {
        f"{item.ref.provider}:{item.ref.model}": (item.identity, item.name)
        for item in parse_catalog(document(providers, directory), CHANNELS)
    }
    opus = ("anthropic/claude-opus-4-8", "Claude Opus 4.8")
    for key in (
        "anthropic:claude-opus-4-8",
        "amazon-bedrock:au.anthropic.claude-opus-4-8",
        "amazon-bedrock:global.anthropic.claude-opus-4-8",
        "openrouter:anthropic/claude-opus-4.8",
        "google-vertex:claude-opus-4-8@default",
    ):
        assert identities[key] == opus
    assert identities["anthropic:claude-opus-5"] == ("anthropic/claude-opus-5", "Claude Opus 5")
    assert identities["anthropic:claude-opus-4-8-20260101"][0] == "anthropic/claude-opus-4-8-20260101"
    # A model ID two labs publish is ambiguous, so it keeps its own identity rather than a guessed one.
    assert identities["openrouter:model-1"] == ("openrouter/model-1", "Channel name")


def test_context_tiers_become_complete_price_tiers() -> None:
    item = one(
        {
            "input": 5,
            "output": 30,
            "cache_read": 0.5,
            "tiers": [{"tier": {"type": "context", "size": 200000}, "input": 10, "output": 45}],
            "context_over_200k": {"input": 10, "output": 45},
        }
    )
    assert item.pricing is not None and item.pricing_warning is None
    assert (item.pricing.provider, item.pricing.model) == ("openai", "future")
    assert (item.pricing.source, item.pricing.source_revision) == ("models.dev", "2026-05-01")
    [rule] = item.pricing.rules
    prices = {
        price.price_key: (price.price, [(tier.start, tier.price) for tier in price.tiers]) for price in rule.prices
    }
    assert prices == {
        "input_mtok": (Decimal(5), [(200000, Decimal(10))]),
        "output_mtok": (Decimal(30), [(200000, Decimal(45))]),
        # A tier that leaves a price unchanged still states it.
        "cache_read_mtok": (Decimal("0.5"), [(200000, Decimal("0.5"))]),
    }


def test_audio_prices_are_kept_and_a_reasoning_price_equal_to_output_is_already_charged() -> None:
    item = one({"input": 1, "output": 2, "reasoning": 2, "input_audio": 3, "output_audio": 4})
    assert item.pricing is not None
    [rule] = item.pricing.rules
    assert {price.price_key for price in rule.prices} == {
        "input_mtok",
        "output_mtok",
        "input_audio_mtok",
        "output_audio_mtok",
    }
    assert (one(None).pricing, one(None).pricing_warning) == (None, None)


@pytest.mark.parametrize(
    "cost",
    [
        {"input": -1},
        {"input": float("nan")},
        {"input": "free"},
        {"input": 1, "output": 2, "reasoning": 3},
        {"input": 1, "context_over_200k": {"input": 2}},
        {"input": 1, "tiers": [{"tier": {"type": "time", "size": 200}, "input": 2}]},
        {"input": 1, "tiers": [{"tier": {"type": "context", "size": 200}, "cache_read": 2}]},
        [1, 2],
    ],
)
def test_prices_a_pricing_entry_cannot_express_are_withheld_with_a_warning(cost: object) -> None:
    item = one(cost)
    assert (item.pricing, item.pricing_warning) == (None, UNSUPPORTED_PRICING)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ModelsDev:
    """A stand-in for models.dev answering with `answer`, once `gate` opens; `arrived` is set by each request."""

    def __init__(self) -> None:
        self.url = ""
        self.requests = 0
        self.answer = Response(document({"openai": {"name": "OpenAI", "models": {"future": model()}}}))
        self.gate = asyncio.Event()
        self.gate.set()
        self.arrived = asyncio.Event()
        self.app = FastAPI()
        self.app.get("/catalog.json")(self.serve)

    async def serve(self) -> Response:
        self.requests += 1
        self.arrived.set()
        await self.gate.wait()
        return self.answer

    def hold(self) -> None:
        self.gate.clear()
        self.arrived.clear()


@pytest.fixture
async def models_dev(listen: Any) -> AsyncIterator[ModelsDev]:
    server = ModelsDev()
    async with listen(server.app) as url:
        server.url = f"{url}/catalog.json"
        yield server
        server.gate.set()


@asynccontextmanager
async def running(catalog: ModelsDevCatalog) -> AsyncGenerator[ModelsDevCatalog]:
    """The catalog with its refresh task running, as the app lifespan runs it."""
    async with anyio.create_task_group() as group:
        group.start_soon(catalog.run)
        yield catalog
        group.cancel_scope.cancel()


async def revalidated(catalog: ModelsDevCatalog) -> ModelCatalog:
    """Read the catalog, which never waits once there is one, then wait for the refresh the read asked for."""
    ended = catalog.refreshed
    served = await asyncio.wait_for(catalog.read(), 1)
    await asyncio.wait_for(ended.wait(), 5)
    return served


@pytest.mark.anyio
async def test_a_failed_refresh_serves_the_last_catalog_as_stale_until_one_succeeds(models_dev: ModelsDev) -> None:
    clock = Clock()
    async with running(ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url, clock=clock)) as catalog:
        ready = await catalog.read()
        assert ready.status == "ready" and [item.ref.model for item in ready.items] == ["future"]
        assert await catalog.read() is ready and models_dev.requests == 1

        clock.now = REFRESH_SECONDS
        models_dev.answer = Response(status_code=503)
        # The old catalog is served at once while it is revalidated.
        assert await revalidated(catalog) is ready
        stale = await catalog.read()
        assert stale.status == "stale" and stale.items == ready.items
        # A failure is retried only after its delay.
        clock.now += RETRY_SECONDS - 1
        assert (await catalog.read()).status == "stale" and models_dev.requests == 2

        clock.now += 1
        models_dev.answer = Response(document({"openai": {"models": {"newer": model()}}}))
        assert await revalidated(catalog) is stale
        refreshed = await catalog.read()
        assert refreshed.status == "ready" and [item.ref.model for item in refreshed.items] == ["newer"]


@pytest.mark.anyio
async def test_the_catalog_is_unavailable_until_a_refresh_first_succeeds(models_dev: ModelsDev) -> None:
    models_dev.answer = Response(b"not json")
    async with running(ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url)) as catalog:
        unavailable = await catalog.read()
        assert (unavailable.status, unavailable.items) == ("unavailable", [])
    # The document is fetched under the supplied endpoint policy, including an explicit deny-all host set.
    refused = ModelsDevCatalog(
        CHANNELS, EndpointPolicy(configuration=RunConfiguration(allowed_hosts=set())), url=models_dev.url
    )
    async with running(refused):
        assert (await refused.read()).status == "unavailable"
    assert models_dev.requests == 1


@pytest.mark.anyio
async def test_one_refresh_runs_at_a_time_and_only_the_first_is_waited_for(models_dev: ModelsDev) -> None:
    clock = Clock()
    async with running(ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url, clock=clock)) as catalog:
        models_dev.hold()
        # With no catalog yet, concurrent reads wait for the one refresh; a reader that gives up aborts nothing.
        abandoned = asyncio.create_task(catalog.read())
        first = [asyncio.create_task(catalog.read()) for _ in range(5)]
        await models_dev.arrived.wait()
        abandoned.cancel()
        models_dev.gate.set()
        results = await asyncio.gather(*first)
        assert models_dev.requests == 1 and all(result.status == "ready" for result in results)

        clock.now = REFRESH_SECONDS
        models_dev.hold()
        ended = catalog.refreshed
        assert await asyncio.wait_for(catalog.read(), 1) is results[0]
        await models_dev.arrived.wait()
        assert await asyncio.wait_for(catalog.read(), 1) is results[0]
        models_dev.gate.set()
        await asyncio.wait_for(ended.wait(), 5)
        assert (await catalog.read()).status == "ready" and models_dev.requests == 2


@pytest.mark.anyio
async def test_oversize_and_slow_responses_fail_the_refresh(
    models_dev: ModelsDev, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = Clock()
    async with running(ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url, clock=clock)) as catalog:
        ready = await catalog.read()

        clock.now = REFRESH_SECONDS
        models_dev.answer = Response(b" " * (MAX_BYTES + 1))
        await revalidated(catalog)
        assert (await catalog.read()).status == "stale"

        monkeypatch.setattr(catalog_module, "FETCH_SECONDS", 0.2)
        clock.now += RETRY_SECONDS
        models_dev.hold()
        await revalidated(catalog)
        stale = await catalog.read()
        assert stale.status == "stale" and stale.items == ready.items and models_dev.requests == 3


@pytest.mark.anyio
async def test_the_route_serves_the_catalog_to_signed_in_principals(service: Any, models_dev: ModelsDev) -> None:
    channels = catalog_channels(service.runtime.registry.models.values())
    catalog = ModelsDevCatalog(channels, service.runtime.endpoint_policy, url=models_dev.url)
    service.app.state.model_catalog = catalog
    async with running(catalog):
        response = await service.client.get("/api/v1/model-catalog")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ready"
    assert [(item["ref"], item["identity"]) for item in body["items"]] == [
        ({"provider": "openai", "model": "future"}, "openai/future")
    ]
    assert body["items"][0]["pricing"]["model"] == "future"

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=service.app), base_url="https://service.test"
    ) as anonymous:
        assert (await anonymous.get("/api/v1/model-catalog")).status_code == 401
    assert models_dev.requests == 1

    # Each model type names the channels listing its own model IDs, which clients filter the catalog by.
    types = (await service.client.get("/api/v1/provider-types/model")).json()["items"]
    served = {described["type"]: described["catalog_providers"] for described in types}
    assert served["openrouter"] == ["openrouter"] and served["ollama"] == []
    assert set().union(*served.values()) == channels


@pytest.mark.parametrize(
    ("provider_type", "channel", "model_id"),
    [
        ("cerebras", "cerebras", "gpt-oss-120b"),
        ("sambanova", "sambanova", "DeepSeek-R1"),
        ("vercel", "vercel", "anthropic/claude-sonnet-4.6"),
        ("xai", "xai", "grok-4"),
        ("xai", "x-ai", "grok-4"),
        ("fireworks", "fireworks-ai", "accounts/fireworks/models/llama-v3p3-70b-instruct"),
        ("together", "togetherai", "meta-llama/Llama-3.3-70B-Instruct-Turbo"),
    ],
)
def test_hosted_open_model_providers_offer_their_catalog_channels(provider_type, channel, model_id):
    definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == provider_type)
    [item] = parse_catalog(
        document({channel: {"models": {model_id: model()}}}),
        catalog_channels([definition]),
    )
    assert item.ref == CatalogRef(provider=channel, model=model_id)


@pytest.mark.parametrize("status", ["ready", "stale"])
def test_discovery_metadata_uses_exact_channel_and_live_facts_before_bundled(status) -> None:
    from a13n_service.resources.models.catalog import model_characteristics

    items = parse_catalog(
        document(
            {
                "openai": {
                    "models": {
                        "gpt-6.1-sol": model(
                            limit={"context": 123456}, modalities={"input": ["text", "pdf"], "output": ["text"]}
                        ),
                        "text-only": model(modalities={"input": ["text"], "output": ["text"]}),
                    }
                }
            }
        ),
        CHANNELS,
    )
    catalog = ModelCatalog(items=items, status=status)
    facts = model_characteristics(("openai",), "gpt-6.1-sol", catalog)
    assert facts is not None
    assert facts.context_window_tokens == 123456
    # Metadata remains factual; authoring policy, not this source, makes PDF opt-in.
    assert facts.capabilities == {ModelCapability.DOCUMENT_UNDERSTANDING}
    assert model_characteristics(("other",), "gpt-6.1-sol", catalog) is None
    assert model_characteristics(("openai",), "GPT-6.1-SOL", catalog) is None
    assert model_characteristics(("openai",), "gpt-6.1-sol-custom", catalog) is None
    text = model_characteristics(("openai",), "text-only", catalog)
    assert text is not None and not text.capabilities
    assert "capabilities" in text.model_fields_set


def test_discovery_metadata_fills_missing_context_without_overwriting_explicit_empty_capabilities() -> None:
    from a13n_service.resources.models.catalog import model_characteristics

    items = parse_catalog(
        document(
            {
                "openai": {
                    "models": {
                        "gpt-6.1-sol": model(limit={}, modalities={"input": ["text"], "output": ["text"]}),
                    }
                }
            }
        ),
        CHANNELS,
    )
    facts = model_characteristics(("openai",), "gpt-6.1-sol", ModelCatalog(items=items, status="ready"))
    assert facts is not None
    assert facts.context_window_tokens == 1050000
    assert not facts.capabilities


@pytest.mark.anyio
async def test_optional_metadata_read_never_waits_for_the_first_fetch() -> None:
    from a13n_service.resources.models.catalog import model_characteristics

    catalog = ModelsDevCatalog(CHANNELS, LOOPBACK)
    with anyio.fail_after(0.1):
        snapshot = await catalog.read(wait=False)
    assert snapshot.status == "unavailable" and snapshot.items == []
    assert catalog.due.is_set()
    facts = model_characteristics(("openai",), "gpt-6.1-sol", snapshot)
    assert facts is not None
    assert facts.context_window_tokens == 1050000
    assert facts.capabilities == {ModelCapability.IMAGE_UNDERSTANDING}
    assert model_characteristics(("openai",), "unlisted", snapshot) is None


@pytest.mark.anyio
async def test_discovery_metadata_resolves_cold_catalog_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    from threading import get_ident

    from a13n_harness.spec import HarnessModelCharacteristics
    from a13n_service.resources.providers.discovery import ModelMetadata

    catalog = ModelsDevCatalog(CHANNELS, LOOPBACK)
    metadata: ModelMetadata = catalog
    loop_thread = get_ident()
    resolved = []

    def resolve(channels: tuple[str, ...], model: str, snapshot: ModelCatalog) -> HarnessModelCharacteristics | None:
        assert get_ident() != loop_thread
        assert snapshot.status == "unavailable"
        assert channels == ("openai",)
        resolved.append(model)
        return HarnessModelCharacteristics(context_window_tokens=12345) if model == "known" else None

    monkeypatch.setattr(catalog_module, "model_characteristics", resolve)
    with anyio.fail_after(1):
        definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == "openai")
        facts = await metadata.characteristics(definition, ("known", "unknown"))
    assert resolved == ["known", "unknown"]
    assert catalog.due.is_set()
    assert facts["known"] is not None and facts["known"].context_window_tokens == 12345
    assert facts["unknown"] is None


@pytest.mark.parametrize(
    ("channel", "model_id"),
    [
        ("google", "gemini-3.8-flash"),
        ("xai", "grok-4.7"),
        ("x-ai", "grok-4.7"),
        ("fireworks-ai", "accounts/fireworks/models/ember-1"),
    ],
)
def test_official_fallback_normalizes_catalog_channel_names(channel, model_id):
    facts = catalog_module.model_characteristics((channel,), model_id, ModelCatalog(items=[], status="unavailable"))
    assert facts is not None
    assert ModelCapability.IMAGE_UNDERSTANDING in facts.capabilities


@pytest.mark.anyio
async def test_official_catalog_fetch_uses_service_outbound_policy(monkeypatch):
    from a13n_harness import model_catalog_updates

    calls = []

    @asynccontextmanager
    async def open_client(policy, **limits):
        calls.append((policy, limits))
        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=b"official document"))
        ) as client:
            yield client

    async def run(fetch):
        assert await fetch() == b"official document"

    monkeypatch.setattr(catalog_module, "open_http", open_client)
    monkeypatch.setattr(model_catalog_updates, "run_official_model_updates", run)
    await catalog_module.run_official_catalog(LOOPBACK)
    assert calls == [
        (LOOPBACK, {"timeout": model_catalog_updates.FETCH_SECONDS, "max_bytes": model_catalog_updates.MAX_BYTES})
    ]


def test_together_fallback_preserves_undeclared_hosted_media():
    facts = catalog_module.model_characteristics(
        ("togetherai",), "moonshotai/Kimi-K3", ModelCatalog(items=[], status="unavailable")
    )
    assert facts is not None
    assert facts.context_window_tokens == 1048576
    assert "capabilities" not in facts.model_fields_set


@pytest.mark.parametrize("status", ["ready", "stale"])
@pytest.mark.parametrize("first_channel_live", [False, True])
def test_discovery_checks_all_live_channels_before_official_fallback(status, first_channel_live):
    definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == "xai")
    assert definition.catalog_providers == ("xai", "x-ai")
    providers = {
        "x-ai": {
            "models": {"grok-4.7": model(limit={"context": 123456}, modalities={"input": ["text"], "output": ["text"]})}
        }
    }
    if first_channel_live:
        providers["xai"] = {
            "models": {"grok-4.7": model(limit={"context": 654321}, modalities={"input": ["text"], "output": ["text"]})}
        }
    catalog = ModelCatalog(items=parse_catalog(document(providers), catalog_channels([definition])), status=status)
    facts = catalog_module.model_characteristics(definition.catalog_providers, "grok-4.7", catalog)
    assert facts is not None
    assert facts.context_window_tokens == (654321 if first_channel_live else 123456)
    assert not facts.capabilities
    assert "capabilities" in facts.model_fields_set


@pytest.fixture
async def catalog_api(service):
    """Run the workspace-scoped catalog using real request authentication and workspace scope."""
    yield service.app, service.client


@pytest.mark.anyio
async def test_filtered_reads_share_full_refreshes_and_preserve_status(catalog_api, models_dev):
    app, http = catalog_api
    clock = Clock()
    models_dev.answer = Response(
        document(
            {
                "openai": {"models": {"lab/Future": model(cost={"input": 1, "output": 2})}},
                "openrouter": {
                    "models": {
                        "lab/Future": model(cost={"input": 3, "output": 4}),
                        "lab/Future-plus": model(),
                    }
                },
            }
        )
    )
    catalog = ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url, clock=clock)
    app.state.model_catalog = catalog
    expected = [("openai", "lab/Future"), ("openrouter", "lab/Future"), ("openrouter", "lab/Future-plus")]
    cases = [
        ({"provider": "openrouter", "model": "lab/Future"}, expected[1:2]),
        ({"provider": "openrouter"}, expected[1:]),
        ({"model": "lab/Future"}, expected[:2]),
        ({"model": "lab/future"}, []),
        ({"model": "Future"}, []),
        ({"provider": "missing"}, []),
        ({"provider": "openai", "model": "lab/Future-plus"}, []),
        ({}, expected),
    ]
    async with running(catalog):
        for params, refs in cases:
            response = await http.get("/api/v1/model-catalog", params=params)
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "ready"
            assert [(item["ref"]["provider"], item["ref"]["model"]) for item in body["items"]] == refs
            for item in body["items"]:
                source = next(entry for entry in catalog.catalog.items if entry.ref.model_dump() == item["ref"])
                assert item["pricing"] == source.pricing.model_dump(mode="json", by_alias=True)
        assert models_dev.requests == 1
        assert len(catalog.catalog.items) == 3

        clock.now = REFRESH_SECONDS
        models_dev.answer = Response(status_code=503)
        ended = catalog.refreshed
        assert (await http.get("/api/v1/model-catalog", params=cases[0][0])).json()["status"] == "ready"
        await asyncio.wait_for(ended.wait(), 5)
        stale = (await http.get("/api/v1/model-catalog", params=cases[0][0])).json()
        assert stale["status"] == "stale" and len(stale["items"]) == 1
        assert len(catalog.catalog.items) == 3 and models_dev.requests == 2
        missing = (await http.get("/api/v1/model-catalog", params={"provider": "missing"})).json()
        assert missing == {"items": [], "status": "stale"}

    cold = ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url)
    app.state.model_catalog = cold
    async with running(cold):
        unavailable = (await http.get("/api/v1/model-catalog", params=cases[0][0])).json()
        assert unavailable == {"items": [], "status": "unavailable"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    "params",
    [
        {"provider": ""},
        {"provider": "OpenRouter"},
        {"provider": "a/b"},
        {"provider": "a" * 129},
        {"model": ""},
        {"model": "a" * 257},
    ],
)
async def test_catalog_filters_reject_invalid_input_before_fetching(catalog_api, models_dev, params):
    app, http = catalog_api
    catalog = ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url)
    app.state.model_catalog = catalog
    response = await http.get("/api/v1/model-catalog", params=params)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "invalid_argument"
    assert not catalog.due.is_set() and models_dev.requests == 0


@pytest.mark.anyio
async def test_mcp_can_discover_and_invoke_catalog_filters(catalog_api, models_dev, service):
    from a13n_service.api_tools import tool_name

    from .mcp_support import call, client, key, rpc

    app, _ = catalog_api
    credential = await key(service)
    models_dev.answer = Response(
        document(
            {
                "openai": {"models": {"lab/Future": model(cost={"input": 1, "output": 2})}},
                "openrouter": {"models": {"lab/Future": model(cost={"input": 3, "output": 4})}},
            }
        )
    )
    catalog = ModelsDevCatalog(CHANNELS, LOOPBACK, url=models_dev.url)
    app.state.model_catalog = catalog
    operation = app.openapi()["paths"]["/api/v1/model-catalog"]["get"]
    async with client(service, credential) as http, running(catalog):
        listed = (await rpc(http, "tools/list")).json()["result"]["tools"]
        tool = next(item for item in listed if item["name"] == tool_name(operation["operationId"]))
        schema = tool["inputSchema"]
        assert {"provider", "model"} <= schema["properties"].keys()
        assert not {"provider", "model"} & set(schema.get("required", []))
        value = await call(http, service, "GET", "/model-catalog", provider="openrouter", model="lab/Future")
        assert value["status"] == 200 and value["body"]["status"] == "ready"
        [item] = value["body"]["items"]
        assert item["ref"] == {"provider": "openrouter", "model": "lab/Future"}
        assert item["pricing"]["provider"] == "openrouter"
        prices = {price["price_key"]: Decimal(str(price["price"])) for price in item["pricing"]["rules"][0]["prices"]}
        assert prices == {"input_mtok": Decimal(3), "output_mtok": Decimal(4)}
        assert len(catalog.catalog.items) == 2 and models_dev.requests == 1


def test_cloudflare_catalog_keeps_gateway_model_names_and_prices():
    channels = catalog_channels(BUILT_IN_MODEL_PROVIDERS)
    [item] = parse_catalog(document({"cloudflare-ai-gateway": {"models": {"openai/gpt-5.4": model()}}}), channels)
    assert item.ref.provider == "cloudflare-ai-gateway"
    assert item.ref.model == "openai/gpt-5.4"
    assert item.pricing is not None
    assert item.characteristics.context_window_tokens == 100000


@pytest.mark.parametrize(
    "name", ["gpt-4o-transcribe", "gpt-audio-mini-transcribe-2026-10-01", "openai/whisper-large-v3"]
)
def test_catalog_excludes_transcription_only_models_with_text_output(name):
    inputs = {"input": ["audio"], "output": ["text"]}
    payload = document({"openai": {"models": {name: model(modalities=inputs), "audio-chat": model(modalities=inputs)}}})
    [item] = parse_catalog(payload, CHANNELS)
    assert item.ref.model == "audio-chat"
    assert item.characteristics.capabilities == {ModelCapability.AUDIO_UNDERSTANDING}


def test_vertex_cold_catalog_uses_official_gemini_facts():
    empty = ModelCatalog(items=[], status="unavailable")
    facts = catalog_module.model_characteristics(("google-vertex",), "gemini-4-neon", empty)
    assert facts is not None and facts.context_window_tokens == 1048576
    assert facts.capabilities == {
        ModelCapability.AUDIO_UNDERSTANDING,
        ModelCapability.IMAGE_UNDERSTANDING,
        ModelCapability.VIDEO_UNDERSTANDING,
    }


@pytest.mark.anyio
@pytest.mark.parametrize("channel", ["alibaba", "alibaba-cn"])
async def test_alibaba_live_catalog_preserves_official_audio_budget_without_replacing_live_context_or_price(
    channel, catalog_api, models_dev
):
    model_id = "qwen3.8-omni-flash"
    payload = document(
        {
            channel: {
                "models": {
                    model_id: model(
                        limit={"context": 900000},
                        cost={"input": 1, "output": 2},
                        modalities={"input": ["text", "image", "audio", "video"], "output": ["text"]},
                    )
                }
            }
        }
    )
    [entry] = parse_catalog(payload, frozenset({channel}))
    snapshot = ModelCatalog(items=[entry], status="ready")
    facts = catalog_module.model_characteristics((channel,), model_id, snapshot)
    assert facts is not None and facts.audio_input.max_audio_bytes == 9999996
    assert facts.context_window_tokens == 900000
    assert entry.pricing is not None
    app, http = catalog_api
    models_dev.answer = Response(payload)
    catalog = ModelsDevCatalog(frozenset({channel}), LOOPBACK, url=models_dev.url)
    app.state.model_catalog = catalog
    async with running(catalog):
        response = await http.get("/api/v1/model-catalog", params={"provider": channel, "model": model_id})
    assert response.status_code == 200, response.text
    [public_entry] = response.json()["items"]
    assert public_entry["characteristics"]["capabilities"] == ["audio_understanding", "image_understanding"]
    assert public_entry["characteristics"]["audio_input"] == {"max_audio_bytes": 9999996}
    assert public_entry["characteristics"]["context_window_tokens"] == 900000
    assert public_entry["pricing"] == entry.pricing.model_dump(mode="json", by_alias=True)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "channel,name,expected_media",
    [
        ("openai", "gpt-audio-1.5", {"audio_understanding"}),
        ("openai", "gpt-6.2-sol", set()),
        ("minimax", "MiniMax-M3.1-Flash", set()),
        ("openrouter", "meta/muse-ember", {"audio_understanding", "video_understanding"}),
        ("openrouter", "openrouter/auto", {"video_understanding"}),
        ("openrouter", "malformed", set()),
        ("amazon-bedrock", "us.moonshotai.kimi-k3", set()),
        ("amazon-bedrock", "qwen.qwen3-vl-235b-a22b", set()),
        ("amazon-bedrock", "amazon.nova-lite-v1:0", {"video_understanding"}),
        ("cloudflare-ai-gateway", "google/gemini-3.8-flash", set()),
        ("google", "gemini-4-neon", {"audio_understanding", "video_understanding"}),
        ("google-vertex", "gemini-4-neon", {"audio_understanding", "video_understanding"}),
        ("openai", "gpt-realtime-2.1", {"audio_understanding", "video_understanding"}),
    ],
)
async def test_catalog_authoring_media_defaults_follow_available_calling_apis(
    catalog_api, channel, name, expected_media
):
    app, http = catalog_api
    realtime = name == "gpt-realtime-2.1"
    entry = model(
        modalities={"input": ["text", "audio", "image", "video"], "output": ["audio" if realtime else "text"]}
    )
    if realtime:
        entry["type"] = "realtime"
    snapshot = parse_catalog(document({channel: {"models": {name: entry}}}), frozenset({channel}))
    catalog = ModelsDevCatalog(frozenset({channel}), LOOPBACK)
    catalog.catalog = ModelCatalog(items=snapshot, status="ready")
    catalog.refresh_after = float("inf")
    app.state.model_catalog = catalog

    response = await http.get("/api/v1/model-catalog", params={"provider": channel, "model": name})
    assert response.status_code == 200, response.text
    [item] = response.json()["items"]
    assert set(item["characteristics"]["capabilities"]) == expected_media | {"image_understanding"}
    assert item["characteristics"]["context_window_tokens"] == 100000
    assert item["model_api"] == ("openai.realtime" if realtime else None)
    assert catalog.catalog.items[0].characteristics.capabilities == {
        "audio_understanding",
        "image_understanding",
        "video_understanding",
    }


@pytest.mark.anyio
@pytest.mark.parametrize("channel,simulate_audio", [("openai", False), ("openrouter", False), ("openai", True)])
async def test_astra_catalog_and_discovery_audio_defaults_follow_sdk(catalog_api, monkeypatch, channel, simulate_audio):
    app, http = catalog_api
    name = "gpt-6.3-astra" if channel == "openai" else "openai/gpt-6.3-astra"
    [entry] = parse_catalog(
        document(
            {channel: {"models": {name: model(modalities={"input": ["text", "audio", "image"], "output": ["text"]})}}}
        ),
        frozenset({channel}),
    )
    if channel == "openai":
        # Exercise the official facts when the live entry omits capabilities.
        entry = entry.model_copy(update={"characteristics": HarnessModelCharacteristics()})
    catalog = ModelsDevCatalog(frozenset({channel}), LOOPBACK)
    catalog.catalog = ModelCatalog(items=[entry], status="ready")
    catalog.refresh_after = float("inf")
    app.state.model_catalog = catalog

    if simulate_audio:
        model_profile = OpenAIProvider.model_profile

        def with_responses_audio(model_id):
            profile = model_profile(model_id)
            if model_id == name:
                return {**(profile or {}), "openai_responses_supports_audio_input": True}
            return profile

        monkeypatch.setattr(OpenAIProvider, "model_profile", staticmethod(with_responses_audio))
        monkeypatch.setattr(
            OpenAIResponsesModel, "_unsupported_file_inputs", OpenAIResponsesModel._unsupported_file_inputs - {"audio"}
        )
        audio = True
    elif channel == "openai":
        profile = OpenAIResponsesModel(name, provider=OpenAIProvider(api_key="offline-test")).profile
        audio = (
            profile.get("supports_audio_file_input") is True
            and profile.get("supported_audio_media_types") != frozenset()
        )
    else:
        audio = supports_catalog_audio(name)
    expected = {ModelCapability.IMAGE_UNDERSTANDING}
    if audio:
        expected.add(ModelCapability.AUDIO_UNDERSTANDING)

    response = await http.get("/api/v1/model-catalog", params={"provider": channel, "model": name})
    assert response.status_code == 200, response.text
    [item] = response.json()["items"]
    assert set(item["characteristics"]["capabilities"]) == expected

    definition = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == channel)
    discovered = (await catalog.characteristics(definition, (name,)))[name]
    assert discovered is not None and discovered.capabilities == expected


def test_authoring_provider_rejection_does_not_hide_other_applicable_apis():
    from dataclasses import replace

    from pydantic_ai.exceptions import UserError

    def rejects(_model):
        raise UserError("The provider does not serve this ID")

    openai = next(item for item in BUILT_IN_MODEL_PROVIDERS if item.type == "openai")
    other = replace(openai, type="other", model_profile=rejects)
    facts = HarnessModelCharacteristics(capabilities={ModelCapability.AUDIO_UNDERSTANDING})
    narrow = catalog_module._narrow_provider_characteristics
    assert not narrow(facts, "gpt-audio-1.5", (other,)).capabilities
    assert narrow(facts, "gpt-audio-1.5", (other, openai)).capabilities == facts.capabilities

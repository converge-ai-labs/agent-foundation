from __future__ import annotations

import json
from copy import deepcopy
from decimal import Decimal
from functools import lru_cache
from importlib.resources import files

import httpx2
import pytest
import yaml
from a13n_harness import AgentSpec, HarnessBuilder, _official_data, pricing
from a13n_harness import model_catalog_updates as updates
from a13n_harness.model_catalog import get_official_model_catalog
from genai_prices.data_snapshot import DataSnapshot, get_snapshot, set_custom_snapshot
from genai_prices.types import ClauseEquals, ModelInfo, ModelPrice, Provider


@pytest.fixture(autouse=True)
def isolated_catalogs(monkeypatch):
    previous = get_snapshot()
    set_custom_snapshot(None)
    monkeypatch.setattr(_official_data, "_current", None)
    monkeypatch.setattr(updates, "_state", updates._RefreshState())
    monkeypatch.setattr(updates, "uniform", lambda low, high: high)
    monkeypatch.setattr(updates, "monotonic", lambda: 100.0)
    yield
    set_custom_snapshot(previous)


@lru_cache(maxsize=1)
def _bundled_raw_bytes() -> bytes:
    return files("a13n_harness").joinpath("data/official-models.yaml").read_bytes()


@lru_cache(maxsize=1)
def _bundled_document():
    return yaml.safe_load(_bundled_raw_bytes())


@lru_cache(maxsize=1)
def _bundled_parsed():
    return _official_data.parse_official_data(_bundled_raw_bytes())


def document():
    return deepcopy(_bundled_document())


def small_document():
    bundled = _bundled_document()
    return {
        "schema_version": bundled["schema_version"],
        "models": {"openai:gpt-5.5": deepcopy(bundled["models"]["openai:gpt-5.5"])},
    }


def payload(value=None):
    if value is None:
        return _bundled_raw_bytes()
    return json.dumps(value, default=str).encode()


@pytest.mark.anyio
async def test_refresh_publishes_both_views_and_keeps_old_capabilities_and_bundled_snapshot():
    old_facts = get_official_model_catalog()
    bundled = pricing.get_default_pricing_catalog()
    old_cost = pricing.CatalogModelCostCapability()
    changed = small_document()
    model = changed["models"]["openai:gpt-5.5"]
    model["characteristics"]["context_window_tokens"] = 123456
    model["pricing"]["rules"][0]["prices"][0]["price"] = 123

    async def fetch():
        return payload(changed)

    await updates._refresh(fetch)
    assert get_official_model_catalog()["openai:gpt-5.5"].characteristics.context_window_tokens == 123456
    assert pricing.get_current_pricing_catalog()["openai:gpt-5.5"].rules[0].prices[0].price == 123
    assert old_facts["openai:gpt-5.5"].characteristics.context_window_tokens == 1050000
    assert old_cost.catalog["openai:gpt-5.5"].rules[0].prices[0].price != 123
    assert pricing.get_default_pricing_catalog() is bundled
    revision = pricing.get_current_pricing_catalog().revision
    updates._state.next_attempt = 0
    await updates._refresh(fetch)
    assert pricing.get_current_pricing_catalog().revision == revision


@pytest.mark.anyio
async def test_upstream_standard_prices_win_but_official_tiers_refresh_and_host_override_wins():
    set_custom_snapshot(
        DataSnapshot(
            [
                Provider(
                    id="openai",
                    name="OpenAI",
                    api_pattern="https://api.openai.com/.*",
                    models=[
                        ModelInfo(
                            id="gpt-5.5",
                            match=ClauseEquals(equals="gpt-5.5"),
                            prices=ModelPrice(input_mtok=Decimal(99)),
                        )
                    ],
                )
            ],
            from_auto_update=True,
        )
    )
    changed = small_document()
    model = changed["models"]["openai:gpt-5.5"]
    priority = next(rule for rule in model["pricing"]["rules"] if rule.get("service_tier") == "priority")
    priority["prices"][0]["price"] = 123
    _official_data.publish_official_data(_official_data.parse_official_data(payload(changed)))
    current = pricing.get_current_pricing_catalog()
    assert current["openai:gpt-5.5"].rules[0].prices[0].price == 99
    assert (
        next(rule for rule in current["openai:gpt-5.5"].rules if rule.service_tier == "priority").prices[0].price == 123
    )
    explicit = pricing.get_default_pricing_catalog()["openai:gpt-5.5"]
    cost = pricing.CatalogModelCostCapability(pricing_updates={explicit.key: explicit})
    assert cost.catalog[explicit.key] == explicit
    # A new complete official document can remove a supplement; do not retain old tiers.
    del changed["models"]["openai:gpt-5.5"]["pricing"]
    _official_data.publish_official_data(_official_data.parse_official_data(payload(changed)))
    assert not any(rule.service_tier for rule in pricing.get_current_pricing_catalog()[explicit.key].rules)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("failure", "published"),
    [("network", False), ("schema", True), ("pricing", True), ("duplicate", False), ("size", True)],
)
async def test_fail_open_keeps_whole_snapshot(failure, published):
    if published:
        _official_data.publish_official_data(_bundled_parsed())
    before = _official_data.current_official_data()
    value = small_document() if failure in {"schema", "pricing"} else None
    if failure == "schema":
        value["schema_version"] = 1
    elif failure == "pricing":
        value["models"]["openai:gpt-5.5"]["pricing"]["rules"] = []
    calls = 0

    async def fetch():
        nonlocal calls
        calls += 1
        if failure == "network":
            raise httpx2.ConnectError("offline")
        if failure == "duplicate":
            return b"schema_version: 2\nschema_version: 2\nmodels: {}"
        if failure == "size":
            return b"x" * (updates.MAX_BYTES + 1)
        return payload(value)

    await updates._refresh(fetch)
    assert _official_data.current_official_data() is before
    assert updates._state.next_attempt == 160
    assert calls == 1


def test_default_enabled_and_reads_and_builds_never_start_downloader(monkeypatch):
    monkeypatch.delenv("A13N_OFFICIAL_MODELS_AUTO_UPDATE", raising=False)
    assert updates.official_model_updates_enabled()
    monkeypatch.setattr(httpx2, "AsyncClient", lambda *args, **kwargs: pytest.fail("unexpected network"))
    get_official_model_catalog()
    pricing.get_current_pricing_catalog()
    HarnessBuilder().build(AgentSpec(model="test"), output_type=str)


@pytest.mark.anyio
@pytest.mark.parametrize("tls_setting,verify", [(None, True), ("false", False)])
async def test_real_http_fetcher_uses_fixed_url_and_tls_policy(monkeypatch, tls_setting, verify):
    client_type = httpx2.AsyncClient
    if tls_setting is None:
        monkeypatch.delenv("A13N_OUTBOUND_TLS_VERIFY", raising=False)
    else:
        monkeypatch.setenv("A13N_OUTBOUND_TLS_VERIFY", tls_setting)

    def serve(request):
        assert str(request.url) == updates.OFFICIAL_MODELS_URL
        return httpx2.Response(200, content=payload(small_document()))

    def client(**kwargs):
        assert kwargs["verify"] is verify
        return client_type(transport=httpx2.MockTransport(serve), **kwargs)

    monkeypatch.setattr(httpx2, "AsyncClient", client)
    await updates._refresh(updates._fetch)
    assert _official_data._current is not None

"""Expiry reclaims untouched values without evicting live entries."""

from a13n_service.infra import ttl_cache


def test_reads_and_writes_sweep_out_of_order_expiry(monkeypatch):
    now = 0
    monkeypatch.setattr(ttl_cache, "monotonic", lambda: now)
    cache = ttl_cache.TTLCache[str, str](maxsize=2, ttl=10)
    cache.put("long", "live")
    cache.put("short", "expired", ttl=1)
    now = 1
    cache.put("new", "live")
    assert cache.get("long") == "live"
    assert list(cache._entries) == ["long", "new"]

    now = 10
    assert cache.get("new") == "live"
    assert list(cache._entries) == ["new"]

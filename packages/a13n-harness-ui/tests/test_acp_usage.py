"""Antigravity CLI quota probing, caching, error sanitization, and WebUI access rules."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from a13n_harness_ui.acp_usage import (
    AcpAgentUsage,
    AcpUsageBucket,
    AcpUsageCache,
    AcpUsageGroup,
    parse_acp_usage,
    probe_acp_usage,
)
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.configuration.models import AcpAgentResource
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.webui import create_webui

pytestmark = pytest.mark.usefixtures("migrated_databases")


def _write_fake_agy(directory: Path, body: str) -> Path:
    script = directory / ("fake-agy.cmd" if os.name == "nt" else "fake-agy")
    if os.name == "nt":
        py_script = directory / "fake_agy_impl.py"
        py_script.write_text(body, encoding="utf-8")
        script.write_text(f'@"{sys.executable}" "{py_script}" %*\r\n', encoding="utf-8")
    else:
        script.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def _agy_resource(command: str, agent_id: str = "acp-antigravity") -> AcpAgentResource:
    return AcpAgentResource(
        schema_version="1",
        kind="acp_agent",
        id=agent_id,
        name="Google Antigravity",
        preset="antigravity",
        command=command,
    )


def test_parse_acp_usage_maps_real_agy_schema_and_normalizes_reset_times() -> None:
    now = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)
    result = parse_acp_usage(
        {
            "conversation_id": "",
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "description": "Within each group, models share a weekly limit and a 5-hour limit.",
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "description": "Models within this group: Gemini 4 Neon, Gemini 4 Carbon",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "window": "weekly",
                                    "remaining_fraction": 0.78636,
                                    "reset_time": "2026-12-13T02:16:39Z",
                                },
                                {
                                    "id": "gemini-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "window": "5h",
                                    "remaining_fraction": 1.25,
                                    "reset_time": "1970-01-01T00:00:00Z",
                                },
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {
                                    "id": "3p-weekly",
                                    "name": "Weekly Limit Remaining",
                                    "window": "weekly",
                                    "remaining_fraction": -0.2,
                                    "reset_time": "",
                                },
                                {
                                    "id": "3p-5h",
                                    "name": "Five Hour Limit Remaining",
                                    "window": "5h",
                                    "remaining_fraction": 1,
                                },
                            ],
                        },
                    ],
                },
            },
        },
        now=now,
    )
    assert result.status == "ready"
    assert result.observed_at == now
    assert result.checked_at == now
    assert result.description == "Within each group, models share a weekly limit and a 5-hour limit."
    assert len(result.groups) == 2
    gemini, third_party = result.groups
    assert gemini.name == "Gemini Models"
    assert gemini.buckets[0].label == "Weekly Limit Remaining"
    assert gemini.buckets[0].remaining_percent == 78.64
    assert gemini.buckets[0].reset_at == datetime(2026, 12, 13, 2, 16, 39, tzinfo=UTC)
    assert gemini.buckets[1].label == "Five Hour Limit Remaining"
    assert gemini.buckets[1].remaining_percent == 100.0
    assert gemini.buckets[1].reset_at is None
    assert third_party.buckets[0].remaining_percent == 0.0
    assert third_party.buckets[0].reset_at is None
    assert third_party.buckets[1].remaining_percent == 100.0
    assert third_party.buckets[1].reset_at is None


def test_parse_acp_usage_classifies_error_envelope_without_raw_leak() -> None:
    result = parse_acp_usage(
        {
            "status": "ERROR",
            "error": "Eligibility check failed: verify your account at https://accounts.google.com/secret-token",
        }
    )
    assert result.status == "auth_required"
    assert result.groups == ()
    assert result.error is not None
    assert "secret-token" not in result.error
    assert "accounts.google.com" not in result.error


@pytest.mark.anyio
async def test_probe_rejects_non_antigravity_preset(tmp_path: Path) -> None:
    resource = AcpAgentResource(
        schema_version="1",
        kind="acp_agent",
        id="acp-custom",
        name="Custom",
        preset="custom",
        command="definitely-not-executed",
    )
    with pytest.raises(HarnessUiError) as exc:
        await probe_acp_usage(resource, str(tmp_path))
    assert exc.value.code == "acp_usage_unsupported"


@pytest.mark.anyio
async def test_probe_runs_usage_json_with_devnull_log(tmp_path: Path) -> None:
    args_file = tmp_path / "argv.json"
    fake = _write_fake_agy(
        tmp_path,
        f"""
import json, sys
with open({str(args_file)!r}, "w", encoding="utf-8") as fh:
    json.dump(sys.argv[1:], fh)
print(json.dumps({{
    "status": "SUCCESS",
    "command": {{
        "name": "usage",
        "data": {{
            "groups": [{{
                "name": "Gemini Models",
                "buckets": [{{"id": "gemini-5h", "name": "Five Hour Limit Remaining", "window": "5h", "remaining_fraction": 0.65, "reset_time": "2026-12-10T06:57:38Z"}}]
            }}]
        }}
    }}
}}))
""",
    )
    result = await probe_acp_usage(_agy_resource(str(fake)), str(tmp_path))
    assert result.status == "ready"
    assert result.groups[0].buckets[0].remaining_percent == 65.0
    assert json.loads(args_file.read_text(encoding="utf-8")) == ["--log-file", os.devnull, "usage", "--json"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("exit_code", "stderr_text", "expected_status", "forbidden_fragment"),
    [
        (
            2,
            "Usage is not available with GEMINI_API_KEY. Check https://aistudio.google.com/usage",
            "api_key",
            "GEMINI_API_KEY",
        ),
        (
            1,
            "Error: Eligibility check failed. Please verify your account: https://accounts.google.com/v3/signin/continue?plt=secret",
            "auth_required",
            "plt=secret",
        ),
        (1, 'Error: unknown command "usage" for "agy"', "unsupported", "unknown command"),
        (1, "internal backend 503 trace=abc123", "unavailable", "trace=abc123"),
    ],
)
async def test_probe_classifies_and_sanitizes_errors(
    tmp_path: Path, exit_code: int, stderr_text: str, expected_status: str, forbidden_fragment: str
) -> None:
    fake = _write_fake_agy(
        tmp_path,
        f"import sys\nsys.stderr.write({stderr_text!r})\nsys.exit({exit_code})\n",
    )
    result = await probe_acp_usage(_agy_resource(str(fake)), str(tmp_path))
    assert result.status == expected_status
    assert result.groups == ()
    assert result.error is not None
    assert forbidden_fragment not in result.error


@pytest.mark.anyio
async def test_probe_handles_missing_invalid_and_oversized_output(tmp_path: Path) -> None:
    missing = await probe_acp_usage(_agy_resource(str(tmp_path / "does-not-exist")), str(tmp_path))
    assert missing.status == "executable_missing"

    bad_json = _write_fake_agy(tmp_path, "print('not-json')\n")
    invalid = await probe_acp_usage(_agy_resource(str(bad_json)), str(tmp_path))
    assert invalid.status == "unavailable"

    huge = _write_fake_agy(tmp_path, "import sys\nsys.stdout.write('x' * (300 * 1024))\n")
    oversized = await probe_acp_usage(_agy_resource(str(huge)), str(tmp_path))
    assert oversized.status == "unavailable"
    assert oversized.error == "Antigravity quota response was too large."


@pytest.mark.anyio
async def test_probe_timeout_closes_output_pipes_and_reaps_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loop = asyncio.get_running_loop()
    subprocess_exec = loop.subprocess_exec
    opened: list[asyncio.SubprocessTransport] = []

    async def track_transport(*args, **kwargs):
        transport, protocol = await subprocess_exec(*args, **kwargs)
        opened.append(transport)
        return transport, protocol

    monkeypatch.setattr(loop, "subprocess_exec", track_transport)
    monkeypatch.setattr("a13n_harness_ui.acp_usage.ACP_USAGE_TIMEOUT_SECONDS", 1)
    # The launcher exits, but its child keeps both output handles open.
    release = tmp_path / "release-child"
    child = (
        "from pathlib import Path; import time\n"
        f"release = Path({str(release)!r})\n"
        "deadline = time.monotonic() + 5\n"
        "while not release.exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
    )
    launcher = _write_fake_agy(
        tmp_path, f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {child!r}])\n"
    )
    try:
        timed_out = await probe_acp_usage(_agy_resource(str(launcher)), str(tmp_path))
    finally:
        release.touch()
    assert timed_out.status == "unavailable"
    assert timed_out.error == "Antigravity quota check timed out."
    (transport,) = opened
    assert transport.get_returncode() is not None
    for fd in (1, 2):
        pipe = transport.get_pipe_transport(fd)
        assert pipe is not None and pipe.is_closing()


@pytest.mark.anyio
async def test_cache_ttl_debounce_single_flight_stale_and_invalidation() -> None:
    now_clock = [1000.0]
    cache = AcpUsageCache(ttl_seconds=180.0, debounce_seconds=10.0, clock=lambda: now_clock[0])
    calls = 0
    gate = asyncio.Event()

    def _ready(percent: float) -> AcpAgentUsage:
        ts = datetime.now(UTC)
        return AcpAgentUsage(
            status="ready",
            groups=(
                AcpUsageGroup(
                    name="Gemini Models",
                    buckets=(
                        AcpUsageBucket(id="gemini-5h", label="Five Hour", window="5h", remaining_percent=percent),
                    ),
                ),
            ),
            observed_at=ts,
            checked_at=ts,
        )

    async def probe_slow() -> AcpAgentUsage:
        nonlocal calls
        calls += 1
        await gate.wait()
        return _ready(80.0)

    # Single-flight coalescing across concurrent callers.
    first_task = asyncio.create_task(cache.get("/bin/agy", probe_slow))
    second_task = asyncio.create_task(cache.get("/bin/agy", probe_slow))
    await asyncio.sleep(0)
    gate.set()
    r1, r2 = await asyncio.gather(first_task, second_task)
    assert calls == 1
    assert r1.groups[0].buckets[0].remaining_percent == 80.0
    assert r2 == r1

    # Within TTL (180s), non-forced GET returns cached snapshot.
    now_clock[0] += 60.0
    r3 = await cache.get("/bin/agy", lambda: asyncio.sleep(0, result=_ready(50.0)))
    assert r3.groups[0].buckets[0].remaining_percent == 80.0

    # Forced refresh within 10s debounce (from 1000.0 -> still 60s elapsed, so forced succeeds).
    r4 = await cache.get("/bin/agy", lambda: asyncio.sleep(0, result=_ready(72.0)), force=True)
    assert r4.groups[0].buckets[0].remaining_percent == 72.0

    # Immediate second forced refresh within 10s debounce returns cached 72.0.
    now_clock[0] += 5.0
    r5 = await cache.get("/bin/agy", lambda: asyncio.sleep(0, result=_ready(40.0)), force=True)
    assert r5.groups[0].buckets[0].remaining_percent == 72.0

    # Stale-while-error: transient unavailable preserves prior groups & observed_at and respects TTL.
    now_clock[0] += 200.0
    ts_fail = datetime.now(UTC)
    r6 = await cache.get(
        "/bin/agy",
        lambda: asyncio.sleep(
            0,
            result=AcpAgentUsage(status="unavailable", checked_at=ts_fail, error="Antigravity quota timed out."),
        ),
    )
    assert r6.status == "unavailable"
    assert r6.groups[0].buckets[0].remaining_percent == 72.0
    assert r6.observed_at == r4.observed_at
    assert r6.error == "Antigravity quota timed out."

    # Subsequent GET within TTL returns cached stale-while-error without hammering probe.
    probe_ran = False

    async def fail_if_called() -> AcpAgentUsage:
        nonlocal probe_ran
        probe_ran = True
        return _ready(10.0)

    r7 = await cache.get("/bin/agy", fail_if_called)
    assert not probe_ran
    assert r7 == r6

    # Auth required clears stale groups.
    now_clock[0] += 20.0
    r8 = await cache.get(
        "/bin/agy",
        lambda: asyncio.sleep(
            0,
            result=AcpAgentUsage(status="auth_required", checked_at=datetime.now(UTC), error="Sign in"),
        ),
        force=True,
    )
    assert r8.status == "auth_required"
    assert r8.groups == ()

    # Invalidation while an in-flight probe is running prevents stale writeback.
    gate2 = asyncio.Event()
    started = asyncio.Event()

    async def inflight_probe() -> AcpAgentUsage:
        started.set()
        await gate2.wait()
        return _ready(99.0)

    now_clock[0] += 200.0
    stale_task = asyncio.create_task(cache.get("/bin/agy", inflight_probe))
    await started.wait()
    cache.invalidate("/bin/agy")
    gate2.set()
    await stale_task
    r9 = await cache.get("/bin/agy", lambda: asyncio.sleep(0, result=_ready(55.0)))
    assert r9.groups[0].buckets[0].remaining_percent == 55.0


@pytest.mark.anyio
async def test_webui_acp_usage_endpoints_and_owner_boundary(tmp_path: Path) -> None:
    fake = _write_fake_agy(
        tmp_path,
        """
import json
print(json.dumps({
    "status": "SUCCESS",
    "command": {
        "name": "usage",
        "data": {
            "groups": [{
                "name": "Gemini Models",
                "buckets": [
                    {"id": "gemini-5h", "name": "Five Hour Limit Remaining", "window": "5h", "remaining_fraction": 0.91, "reset_time": "2026-12-10T06:57:38Z"},
                    {"id": "gemini-weekly", "name": "Weekly Limit Remaining", "window": "weekly", "remaining_fraction": 0.79, "reset_time": "2026-12-13T02:16:39Z"}
                ]
            }]
        }
    }
}))
""",
    )
    config_dir = tmp_path / "configuration"
    acp_dir = config_dir / "acp_agents"
    acp_dir.mkdir(parents=True)
    (config_dir / "config.yaml").write_text('schema_version: "1"\n', encoding="utf-8")
    (acp_dir / "agy.yaml").write_text(
        f'schema_version: "1"\nkind: acp_agent\nid: acp-antigravity\nname: Google Antigravity\npreset: antigravity\ncommand: {json.dumps(str(fake))}\n',
        encoding="utf-8",
    )
    (acp_dir / "custom.yaml").write_text(
        'schema_version: "1"\nkind: acp_agent\nid: acp-other\nname: Other\npreset: custom\ncommand: echo\n',
        encoding="utf-8",
    )
    server = create_webui(
        lambda: open_harness_ui_app(
            HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False),
            configuration_path=config_dir / "config.yaml",
        ),
        api_key="owner-secret",
    )
    async with server.router.lifespan_context(server):
        transport = httpx2.ASGITransport(app=server)
        async with httpx2.AsyncClient(transport=transport, base_url="http://localhost") as client:
            # Unauthenticated / guest requests are rejected.
            unauth_get = await client.get("/api/acp-agents/acp-antigravity/usage")
            assert unauth_get.status_code == 401
            unauth_post = await client.post("/api/acp-agents/acp-antigravity/usage/refresh")
            assert unauth_post.status_code == 401

            headers = {"Authorization": "Bearer owner-secret"}
            res = await client.get("/api/acp-agents/acp-antigravity/usage", headers=headers)
            assert res.status_code == 200
            body = res.json()
            assert body["status"] == "ready"
            assert body["groups"][0]["buckets"][0]["remaining_percent"] == 91.0

            refreshed = await client.post("/api/acp-agents/acp-antigravity/usage/refresh", headers=headers)
            assert refreshed.status_code == 200
            assert refreshed.json()["status"] == "ready"

            unsupported = await client.get("/api/acp-agents/acp-other/usage", headers=headers)
            assert unsupported.status_code == 400
            assert unsupported.json()["error"]["code"] == "acp_usage_unsupported"

"""Exercise App Plugin admission and the real listener with fixture contributions."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256
from importlib.metadata import EntryPoint
from pathlib import Path
from typing import cast

import pytest
from a13n_harness.plugin_factories import HarnessPluginFactory, HarnessPluginFactoryContext
from a13n_harness.plugins import AbstractHarnessPlugin
from a13n_harness_ui import app_plugins
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.app_plugin_types import (
    AppOptions,
    AppPluginConfiguration,
    AppPluginDefinition,
    AttachRule,
    AttachSelector,
    AttachTarget,
)
from a13n_harness_ui.app_plugin_web import AppBackend, AppExport, AppPluginContext, AppRouter
from a13n_harness_ui.app_plugins import AppPluginCatalog
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.webui import create_webui
from anyio import Event, fail_after, sleep
from fastapi import Request, WebSocket
from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError
from starlette.responses import Response
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from .app_test_support import _write_configuration

pytestmark = pytest.mark.usefixtures("migrated_databases")
_SECRET = "test-owner-key"
_OWNER = {"Authorization": "Bearer " + _SECRET}


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    number: int = 1


class MarkerPlugin(AbstractHarnessPlugin):
    def __init__(self, plugin_id: str) -> None:
        self._plugin_id = plugin_id

    @property
    def plugin_id(self) -> str:
        return self._plugin_id


class MarkerFactory(HarnessPluginFactory):
    configuration_model = Options

    @classmethod
    def plugin_key(cls) -> str:
        return "test.marker"

    def create_plugin(self, context: HarnessPluginFactoryContext) -> AbstractHarnessPlugin:
        _factory_extensions.append(dict(context.extensions))
        return MarkerPlugin(context.plugin_id)


_factory_extensions: list[dict[str, JsonValue]] = []
_seen: list[AttachTarget] = []


def _filter(target: AttachTarget) -> bool:
    _seen.append(target)
    if target.source_id == "broken-filter":
        raise RuntimeError("fixture filter failure")
    return target.source_id != "not-this-one"


runtime = (
    AttachRule(attachment_id="normal", factory=MarkerFactory, filter=_filter),
    AttachRule(
        attachment_id="guest", factory=MarkerFactory, selector=AttachSelector(ingresses=frozenset({"guest_prompt"}))
    ),
    AttachRule(
        attachment_id="memory",
        factory=MarkerFactory,
        selector=AttachSelector(purposes=frozenset({"memory_organization"})),
    ),
)
metadata = AppPluginDefinition(app_id="installed", name="Installed", version="1", runtime_ref=f"{__name__}:runtime")


def backend(ctx: AppPluginContext) -> AppBackend:
    router = AppRouter()
    crash = Event()
    crashed = Event()
    background_call_done = Event()
    background_call_status = "pending"
    assert isinstance(ctx.host, HarnessUiApp)

    async def echo(payload: JsonValue) -> JsonValue:
        return payload

    async def fail(payload: JsonValue) -> JsonValue:
        raise RuntimeError("fixture failure")

    async def reentrant(payload: JsonValue) -> JsonValue:
        assert isinstance(payload, dict) and isinstance(payload["from"], str)
        await sleep(0)
        return [
            (await ctx.peer.call("early-2", "echo", 1, payload)).status,
            (await ctx.peer.call(payload["from"], "echo", 1, payload)).status,
            (await ctx.peer.call(ctx.app_id, "echo", 1, payload)).status,
        ]

    async def detached(payload: JsonValue) -> JsonValue:
        assert isinstance(payload, dict) and isinstance(payload["from"], str)
        caller = payload["from"]

        async def runner() -> None:
            nonlocal background_call_status
            background_call_status = (await ctx.peer.call(caller, "echo", 1, None)).status
            background_call_done.set()

        ctx.start_soon(runner)
        return None

    @router.get("/background-call")
    async def background_call() -> str:
        with fail_after(2):
            await background_call_done.wait()
        return background_call_status

    @asynccontextmanager
    async def lifespan(context: AppPluginContext) -> AsyncIterator[None]:
        async def runner() -> None:
            await crash.wait()
            crashed.set()
            raise RuntimeError("fixture background failure")

        context.start_soon(runner)
        if context.app_id == "early-2":
            crash.set()
            await crashed.wait()
        (context.data_root / "started").write_text(context.app_id)
        try:
            yield
        finally:
            await sleep(0)
            (context.data_root / "closed").write_text(context.app_id)

    @router.get("/hello")
    async def hello() -> dict[str, str]:
        return {"app": ctx.app_id}

    @router.get("/path")
    async def path(request: Request) -> dict[str, str]:
        return {"hello": request.url_for("hello").path}

    @router.get("/event")
    async def sse():
        from starlette.responses import StreamingResponse

        async def events():
            yield "data: hello\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @router.get("/peer/{app_id}/{name}/{major}")
    async def peer(app_id: str, name: str, major: int):
        return await ctx.peer.call(app_id, name, major, {"from": ctx.app_id})

    @router.post("/crash")
    async def crash_task():
        crash.set()
        await crashed.wait()
        return {"ok": True}

    @router.post("/inbox/{thread_id}")
    async def inbox(thread_id: str):
        return await ctx.post_inbox(thread_id, kind="result", title="App result", message="Done")

    @router.websocket("/socket")
    async def socket(ws: WebSocket) -> None:
        await ws.accept()
        await ws.send_text(ctx.app_id + ":" + await ws.receive_text())
        await ws.close()

    return AppBackend(
        router,
        lifespan,
        (
            AppExport("echo", 1, echo),
            AppExport("boom", 1, fail),
            AppExport("loop", 1, reentrant),
            AppExport("detached", 1, detached),
        ),
    )


def broken_router(ctx: AppPluginContext) -> AppBackend:
    router = AppRouter()
    router.mount("/escape", AppRouter())
    return AppBackend(router)


def broken_lifespan(ctx: AppPluginContext) -> AppBackend:
    @asynccontextmanager
    async def lifespan(context: AppPluginContext) -> AsyncIterator[None]:
        if context.app_id == "bad-life":
            raise RuntimeError("fixture lifespan failure")
        yield

    return AppBackend(lifespan=lifespan)


def _manifest(
    root: Path,
    app_id: str,
    *,
    native: str | None = None,
    web: str | None = None,
    assets: bool = False,
    claims: tuple[str, ...] = (),
) -> Path:
    app = root / "app-plugins" / app_id
    app.mkdir(parents=True)
    document = f'app_id = "{app_id}"\nname = "{app_id}"\nversion = "1"\n'
    if native:
        document += f'runtime_ref = "{native}"\n'
    if web:
        document += f'web_ref = "{web}"\n'
    if assets:
        document += f'[frontend]\ndirectory = "web"\nsurfaces = {json.dumps(claims)}\n'
        (app / "web").mkdir()
        (app / "web" / "index.js").write_text("export const ok = true;")
    (app / "app.toml").write_text(document)
    return app


def test_discovery_selectors_and_fail_soft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setitem(sys.modules, "app_plugin_fixture", sys.modules[__name__])
    monkeypatch.setattr(
        app_plugins,
        "entry_points",
        lambda **_: [
            EntryPoint("installed", "app_plugin_fixture:metadata", "a13n_harness_ui.app_plugins"),
            EntryPoint("broken-entry", "absent_app_module:manifest", "a13n_harness_ui.app_plugins"),
        ],
    )
    ref = f"{__name__}:runtime"
    _manifest(tmp_path, "on", native=ref)
    _manifest(tmp_path, "off", native="must_not_import:runtime")
    _manifest(tmp_path, "web-only", native="must_not_import:runtime")
    _manifest(tmp_path, "bad-import", native="absent_app_module:runtime")
    _manifest(tmp_path, "bad-config", native=ref)
    _manifest(tmp_path, "duplicate", native=ref)
    extra = tmp_path / "extra"
    other = _manifest(extra, "duplicate", native=ref)
    invalid = _manifest(tmp_path, "bad-manifest")
    (invalid / "app.toml").write_text("not-valid-toml")
    catalog = AppPluginCatalog.discover(
        AppPluginConfiguration(
            paths=(str(other),),
            apps={
                "off": AppOptions(enabled=False),
                "web-only": AppOptions(harness_plugin=False),
                "bad-config": AppOptions(configuration={"number": "not-int"}),
            },
        ),
        configuration_root=tmp_path,
        host="terminal",
    )
    assert set(catalog.installations) == {"installed", "on", "off", "web-only", "bad-import", "bad-config"}
    assert {(item.app_id, item.code) for item in catalog.diagnostics} == {
        ("duplicate", "duplicate_app_id"),
        ("bad-config", "attachment_invalid"),
        ("bad-import", "runtime_invalid"),
        ("bad-manifest", "manifest_invalid"),
        ("broken-entry", "entry_point_invalid"),
    }
    _seen.clear()
    base = {
        "host": "terminal",
        "ingress": "terminal",
        "purpose": "conversation",
        "role": "ordinary",
        "source_kind": "agent",
        "source_id": "source",
        "thread_id": "thread",
        "root_thread_id": "root",
    }
    for role in ("ordinary", "coordinator", "worker", "subagent"):
        for purpose in ("conversation", "bot", "live_executor"):
            active = catalog.select(AttachTarget(**cast(dict, {**base, "purpose": purpose, "role": role})))
            assert {item.rule.attachment_id for item in active} == {"normal"}
    assert len(_seen) == 24
    active = catalog.select(AttachTarget(**cast(dict, {**base, "ingress": "guest_prompt"})))
    assert {item.rule.attachment_id for item in active} == {"guest"}
    active = catalog.select(AttachTarget(**cast(dict, {**base, "purpose": "memory_organization"})))
    assert {item.rule.attachment_id for item in active} == {"memory"}
    assert len(_seen) == 24
    assert not catalog.select(AttachTarget(**cast(dict, {**base, "source_id": "not-this-one"})))
    assert len(_seen) == 26
    assert not catalog.select(AttachTarget(**cast(dict, {**base, "source_id": "broken-filter"})))
    assert {
        (vars(record).get("app_id"), vars(record).get("layer"), vars(record).get("code"))
        for record in caplog.records
        if record.exc_info
    } >= {
        ("broken-entry", "discovery", "entry_point_invalid"),
        ("bad-manifest", "discovery", "manifest_invalid"),
        ("bad-import", "harness", "runtime_invalid"),
        ("bad-config", "harness", "attachment_invalid"),
        ("installed", "harness", "filter_failed"),
    }
    assert "fixture filter failure" in caplog.text
    assert all("fixture filter failure" not in item.message for item in catalog.diagnostics)


def test_terminal_does_not_import_web_contribution(tmp_path: Path, migrated_database_template: bytes) -> None:
    config = _write_configuration(tmp_path)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "metadata.sqlite3").write_bytes(migrated_database_template)
    _manifest(tmp_path, "sentinel", web="app_web_sentinel:backend")
    (tmp_path / "app_web_sentinel.py").write_text("raise AssertionError('Web App import in terminal')\n")
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio, importlib.metadata, os, sys
from pathlib import Path
os.fsync = lambda fd: None
_EPS = importlib.metadata.entry_points()
def _cached_ep(**params):
    return _EPS.select(**params) if params else _EPS
importlib.metadata.entry_points = _cached_ep
from a13n_harness_ui import app_plugins
from a13n_harness_ui.connectors import catalog as _conn_catalog
from a13n_harness_ui.model_providers import catalog as _mp_catalog
from a13n_harness_ui.storage import database as _db_mod
app_plugins.entry_points = _cached_ep
_conn_catalog.entry_points = _cached_ep
_mp_catalog.entry_points = _cached_ep
class _NoopMigrator:
    def __init__(self, path, *, busy_timeout_seconds=5.0): pass
    def upgrade(self): pass
    def verify_current(self): pass
_db_mod.DatabaseMigrator = _NoopMigrator
_db_mod._run_protected = lambda path, op: None
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
async def main():
    settings = HarnessUiSettings(storage=StorageSettings(data_root=Path(sys.argv[2])), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=Path(sys.argv[1]), app_host='terminal', instrumentation=None) as app:
        assert set(app.app_plugins.installations) == {'sentinel'}
        assert app.app_plugins.diagnostics == ()
        assert app.app_runtime is None
        assert 'app_web_sentinel' not in sys.modules
        assert 'a13n_harness_ui.app_plugin_web' not in sys.modules
        assert 'fastapi' not in sys.modules
asyncio.run(main())
""",
            str(config),
            str(tmp_path / "data"),
        ],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr


def test_owner_web_runtime_routes_peer_assets_and_degradation(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    config = _write_configuration(tmp_path)
    app = _manifest(tmp_path, "example", web=f"{__name__}:backend", assets=True, claims=("home",))
    _manifest(tmp_path, "other", web=f"{__name__}:backend", assets=True, claims=("home", "notification_presenter"))
    _manifest(tmp_path, "early-2", web=f"{__name__}:backend")
    _manifest(tmp_path, "bad-life", web=f"{__name__}:broken_lifespan")
    _manifest(tmp_path, "bad-router", web=f"{__name__}:broken_router")
    _manifest(tmp_path, "bad-backend", web="absent_app_module:backend")
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><head></head><div id='root'></div>")
    exact_map = b'{"imports":{"@a13n/harness-ui":"/assets/app-bridge.js"}}\n'
    (static / "app-importmap.json").write_bytes(exact_map)

    def factory():
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        return open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None)

    server = create_webui(factory, api_key=_SECRET, static_root=static, no_update_check=True)
    asset = "/api/app-plugins/example/assets/1/index.js"
    endpoint = "/api/apps/example"
    with TestClient(server, base_url="http://localhost") as client:
        from a13n_harness_ui.app_plugin_web import import_map_csp

        shell = client.get("/apps/example/page")
        assert shell.status_code == 200
        assert b'<script type="importmap">' + exact_map + b"</script>" in shell.content
        assert "script-src 'self' " + import_map_csp(exact_map) in shell.headers["content-security-policy"]
        guest_shell = client.get("/share/fixture")
        assert b"importmap" not in guest_shell.content
        assert import_map_csp(exact_map) not in guest_shell.headers["content-security-policy"]
        assert client.get("/settings/apps/example").status_code == 200
        assert client.get("/apps/example").status_code == 404
        created = client.post("/api/threads", json={"title": "Shared"}, headers=_OWNER)
        assert created.status_code == 200, created.text
        thread = created.json()["thread_id"]
        grant = client.post(
            "/api/shares", json={"scope": "thread", "target_id": thread, "permission": "prompt"}, headers=_OWNER
        )
        assert grant.status_code == 200, grant.text
        guest = {"Authorization": "Bearer " + grant.json()["key"]}
        for headers in ({}, guest):
            for path in (asset, "/api/app-plugins", endpoint + "/hello", endpoint + "/event"):
                assert client.get(path, headers=headers).status_code == 401
        for key in ("", grant.json()["key"]):
            for target in (endpoint, "/api/apps/not-installed"):
                with client.websocket_connect("ws://localhost" + target + "/socket") as ws:
                    ws.send_json({"api_key": key})
                    with pytest.raises(WebSocketDisconnect) as closed:
                        ws.receive_text()
                    assert closed.value.code == 4401
        response = client.get("/api/app-plugins", headers=_OWNER)
        assert response.status_code == 200, response.text
        assert all(
            token in response.headers["set-cookie"].lower()
            for token in ("httponly", "samesite=strict", "path=/api/app-plugins/")
        )
        inventory = response.json()
        repeated = client.get("/api/app-plugins", headers=_OWNER)
        assert repeated.json() == inventory and "set-cookie" not in repeated.headers
        assert inventory["surfaces"] == {
            "home": "core",
            "notification_presenter": "other",
            "notification_urgent": "core",
            "theme": "core",
        }
        assert {item["app_id"]: item["backend"] for item in inventory["apps"]} == {
            "bad-life": "failed",
            "bad-router": "failed",
            "bad-backend": "failed",
            "example": "ready",
            "early-2": "degraded",
            "other": "ready",
        }
        example = next(item for item in inventory["apps"] if item["app_id"] == "example")
        assert example["origin"] == str(app / "app.toml")
        assert example["source"] == "local" and example["surfaces"] == ["home"]
        update = client.put(
            "/api/configuration/sources/" + config.name,
            headers=_OWNER,
            json={
                "content": config.read_text()
                + "\napp_plugins:\n  surfaces: {notification_urgent: presenter}\n  apps: {example: {enabled: false}}\n"
            },
        )
        assert update.status_code == 200, update.text
        after = client.get("/api/app-plugins/", headers=_OWNER).json()
        assert after["surfaces"]["notification_urgent"] == "presenter"
        assert after["apps"] == inventory["apps"]  # Installed contributions stay cold-bound.
        assert client.get(asset).text == "export const ok = true;"
        assert client.head(asset).headers["cache-control"] == "private, no-store"
        assert client.get(asset).headers["x-content-type-options"] == "nosniff"
        assert client.get(asset.replace("index.js", "%2e%2e/app.toml")).status_code == 404
        assert (
            client.get(
                endpoint + "/hello", headers={"Cookie": response.headers["set-cookie"].split(";", 1)[0]}
            ).status_code
            == 401
        )
        assert client.get(endpoint + "/hello", headers=_OWNER).json() == {"app": "example"}
        assert client.get(endpoint + "/path", headers=_OWNER).json()["hello"] == endpoint + "/hello"
        redirect = client.get(endpoint + "/hello/", headers=_OWNER, follow_redirects=False)
        assert redirect.status_code == 307 and redirect.headers["location"].endswith(endpoint + "/hello")
        assert client.get(endpoint + "/event", headers=_OWNER).text == "data: hello\n\n"
        with client.websocket_connect("ws://localhost" + endpoint + "/socket") as ws:
            ws.send_json({"api_key": _SECRET})
            ws.send_text("payload")
            assert ws.receive_text() == "example:payload"
        for variant, state in {
            "other/echo/1": "ok",
            "other/echo/2": "incompatible",
            "other/none/1": "missing",
            "missing/echo/1": "missing",
            "bad-life/echo/1": "unavailable",
            "other/boom/1": "failed",
            "other/loop/1": "ok",
            "example/echo/1": "failed",
        }.items():
            peer = client.get(f"{endpoint}/peer/{variant}", headers=_OWNER).json()
            assert peer["status"] == state
            if variant == "other/loop/1":
                assert peer["value"] == ["ok", "failed", "failed"]
        assert client.get(f"{endpoint}/peer/other/detached/1", headers=_OWNER).json()["status"] == "ok"
        assert client.get("/api/apps/other/background-call", headers=_OWNER).json() == "ok"
        result = client.post(f"{endpoint}/inbox/{thread}", headers=_OWNER)
        assert result.status_code == 200, result.text
        assert result.json()["sender_app_id"] == "example" and result.json()["tool_call_id"] is None
        assert client.post("/api/app-plugins/session/clear", headers=_OWNER).status_code == 204
        assert client.get(asset, headers={"Cookie": response.headers["set-cookie"].split(";", 1)[0]}).status_code == 401
        assert client.post(endpoint + "/crash", headers=_OWNER).status_code == 200
        updated = client.get("/api/app-plugins", headers=_OWNER).json()
        assert ("example", "background_failed") in {(item["app_id"], item["code"]) for item in updated["diagnostics"]}
        assert next(item["backend"] for item in updated["apps"] if item["app_id"] == "example") == "degraded"
        assert client.get(endpoint + "/hello", headers=_OWNER).status_code == 200
        assert client.get("/api/apps/early-2/hello", headers=_OWNER).status_code == 200
        assert client.get("/api/apps/other/peer/example/echo/1", headers=_OWNER).json()["status"] == "ok"
        assert client.get("/api/apps/other/hello", headers=_OWNER).status_code == 200
    assert (tmp_path / "data/app-plugins/other/closed").read_text() == "other"
    assert (tmp_path / "data/app-plugins/example/closed").read_text() == "example"
    assert {
        (vars(record).get("app_id"), vars(record).get("layer"), vars(record).get("code"))
        for record in caplog.records
        if record.exc_info
    } >= {
        ("bad-backend", "backend", "backend_invalid"),
        ("bad-life", "backend", "lifespan_failed"),
        ("example", "backend", "background_failed"),
        ("other", "backend", "peer_failed"),
    }
    assert "fixture lifespan failure" in caplog.text
    assert "fixture lifespan failure" not in json.dumps(updated["diagnostics"])


@pytest.mark.anyio
async def test_app_asset_rejects_symlink_outside_root(tmp_path: Path) -> None:
    from .app_test_support import asgi_app

    config = _write_configuration(tmp_path)
    app = _manifest(tmp_path, "example", assets=True)
    outside = tmp_path / "outside.js"
    outside.write_text("forbidden")
    try:
        (app / "web" / "outside.js").symlink_to(outside)
    except OSError:
        if sys.platform == "win32":
            pytest.skip("Creating a symlink on this Windows host requires additional privileges")
        raise
    async with asgi_app(tmp_path, configuration_path=config) as (client, _):
        assert (await client.get("/api/app-plugins/")).status_code == 200
        base = "/api/app-plugins/example/assets/1/"
        assert (await client.get(base + "index.js")).status_code == 200
        assert (await client.get(base + "outside.js")).status_code == 404


@pytest.mark.anyio
async def test_run_composition_captures_native_and_child_attachment(tmp_path: Path) -> None:
    from a13n_harness_ui.composition.app_attachments import reconstruct_app_attachments, retain_deferred_app_attachments
    from a13n_harness_ui.errors import CompositionError

    config = _write_configuration(tmp_path)
    _manifest(tmp_path, "native", native=f"{__name__}:runtime")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(
        settings, configuration_path=config, app_host="terminal", instrumentation=None
    ) as app:
        thread = await app.create_thread(title="Capture")
        executor = app._root_runs._executor
        _seen.clear()
        capture = await executor.capture(thread_id=thread.thread_id, prompt="Root")
        normal = capture.published.value
        assert normal.app_ingress == "terminal" and normal.app_host == "terminal"
        assert [recipe.plugin_id for recipe in normal.require_native_root().harness_plugins] == ["app.native.normal"]
        assert any(item.app_version == "1" for item in normal.dependencies)
        assert len(_seen) == 1
        (source,) = reconstruct_app_attachments(app.app_plugins, normal)
        source.factory()
        assert _factory_extensions[-1] == {"app_id": "native", "host": "terminal", "ingress": "terminal"}
        assert len(_seen) == 1
        guest = await executor.capture(thread_id=thread.thread_id, prompt="Guest", ingress="guest_prompt")
        assert [recipe.plugin_id for recipe in guest.published.value.require_native_root().harness_plugins] == [
            "app.native.guest"
        ]
        child = await executor._compositions.derive_child(
            parent=normal,
            root=normal.require_native_root().model_copy(
                update={"source_kind": "dynamic", "source_id": "subagent-fixture"}
            ),
            thread_id="thread_child",
            root_thread_id=thread.thread_id,
        )
        assert _seen[-1].role == "subagent" and _seen[-1].parent_thread_id == thread.thread_id
        assert _seen[-1].root_thread_id == thread.thread_id and _seen[-1].thread_id == "thread_child"
        assert child.app_ingress == "terminal" and len(reconstruct_app_attachments(app.app_plugins, child)) == 1
        disabled = AppPluginCatalog.discover(
            AppPluginConfiguration(apps={"native": AppOptions(enabled=False)}),
            configuration_root=tmp_path,
            host="terminal",
        )
        with pytest.raises(CompositionError) as checkpoint:
            reconstruct_app_attachments(disabled, normal)
        assert checkpoint.value.code == "app_attachment_incompatible"
        with pytest.raises(CompositionError) as deferred:
            retain_deferred_app_attachments(disabled, normal, normal)
        assert deferred.value.code == "deferred_surface_mismatch"


@pytest.mark.anyio
async def test_broken_app_factory_is_skipped_only_for_fresh_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from a13n_harness.errors import PluginError
    from a13n_harness_ui.composition.app_attachments import reconstruct_app_attachments
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.models.function import FunctionModel

    async def stream(*_args, **_kwargs):
        yield "The conversation still works."

    async def resolve(*_args, **_kwargs):
        return FunctionModel(stream_function=stream)

    original = MarkerFactory.create_plugin
    fail = False

    def create_plugin(self, context):
        if fail and context.extensions["app_id"] == "broken":
            raise RuntimeError("fixture factory failure")
        return original(self, context)

    monkeypatch.setattr(MarkerFactory, "create_plugin", create_plugin)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    config = _write_configuration(tmp_path)
    for name in ("healthy", "broken"):
        _manifest(tmp_path, name, native=f"{__name__}:runtime")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        executor = app._root_runs._executor
        earlier = (await executor.capture(thread_id=thread.thread_id, prompt="Before the failure")).published.value
        fail = True
        sources = reconstruct_app_attachments(app.app_plugins, earlier)
        with pytest.raises(PluginError, match="Harness plugin factory failed"):
            next(source for source in sources if source.plugin_id == "app.broken.normal").factory()

        capture = (await executor.capture(thread_id=thread.thread_id, prompt="After the failure")).published.value
        assert [recipe.plugin_id for recipe in capture.require_native_root().harness_plugins] == ["app.healthy.normal"]
        assert [item.key for item in capture.dependencies if item.kind == "app_attachment"] == ["app.healthy.normal"]
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Continue with the healthy App")
        settled = await app.wait_root_operation(receipt.receipt_id)
        assert settled.status is RootOperationStatus.completed, settled.failure
        (issue,) = app.app_plugins.diagnostics
        assert (issue.app_id, issue.layer, issue.code) == ("broken", "harness", "attachment_failed")
        assert "fixture factory failure" not in issue.message
        assert "fixture factory failure" in caplog.text


@pytest.mark.anyio
async def test_app_card_live_saved_cutover_and_guest_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app_cards import AppCard, AppCardAnchor
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.sharing import GuestToolEvents, guest_transcript
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.models.function import FunctionModel

    config = _write_configuration(tmp_path)
    model_waiting = Event()
    finish = Event()

    async def stream(messages, info):
        model_waiting.set()
        await finish.wait()
        yield "Done"

    async def resolve(*_args, **_kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        thread = await app.create_thread(title="Card example")
        async with app.live_events(root_thread_id=thread.thread_id) as events:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Wait for card")
            with fail_after(10):
                await model_waiting.wait()
                operation = await app.get_root_operation(receipt.receipt_id)
                assert operation.run_id is not None
                card = AppCard.create(
                    app_id="example",
                    kind="metric",
                    schema_version=1,
                    key="current",
                    anchor=AppCardAnchor(thread_id=thread.thread_id, run_id=operation.run_id),
                    payload={"result": "private card bytes" + "𝄞" * 3000},
                )
                # Re-emitting the same stable key does not append another display row.
                await app.emit_app_card(card)
                await app.emit_app_card(card)
                async for event in events:
                    if event.app_card is not None:
                        assert event.app_card == card
                        assert event.item is not None
                        guest = GuestToolEvents().event(operation.run_id, event)
                        assert guest.app_card is guest.payload is guest.item is None
                        break
                finish.set()
                settled = await app.wait_root_operation(receipt.receipt_id)
                assert settled.status is RootOperationStatus.completed
        saved = await app.get_thread_transcript(thread_id=thread.thread_id)
        cards = [part.app_card for entry in saved.entries for part in entry.parts if part.app_card is not None]
        assert cards == [card]
        guest = guest_transcript(saved)
        assert "private card bytes" not in guest.model_dump_json()
        assert "private card bytes" in saved.model_dump_json()


@pytest.mark.anyio
async def test_app_event_sdk_observes_outbound_acp_without_native_attachment(tmp_path: Path) -> None:
    from contextlib import aclosing

    from a13n_harness_ui.app_plugin_web import AppEventReady, AppEvents
    from a13n_harness_ui.live import LiveEvent
    from a13n_harness_ui.surfaces import RootOperationStatus

    from .test_acp_execution import _ui_peer_config

    config = _ui_peer_config(tmp_path)
    _manifest(tmp_path, "native", native=f"{__name__}:runtime")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        thread = await app.create_thread()
        _seen.clear()
        async with aclosing(AppEvents(app).detailed(thread.thread_id)) as events:
            with fail_after(15):
                assert isinstance(await anext(events), AppEventReady)
                receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="hello")
                async for event in events:
                    if isinstance(event, LiveEvent) and event.payload and "done:hello" in str(event.payload):
                        assert event.root_thread_id == thread.thread_id
                        break
                status = await app.wait_root_operation(receipt.receipt_id)
                assert status.status is RootOperationStatus.completed, status.failure
        assert not _seen


@pytest.mark.anyio
async def test_memory_organization_opens_only_explicit_native_attachment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.models.function import FunctionModel

    from .test_memory import _seed, _settle

    config, source, _, _ = await _seed(tmp_path)
    _manifest(tmp_path, "native", native=f"{__name__}:runtime")
    loaded = []

    def create(self, context: HarnessPluginFactoryContext) -> AbstractHarnessPlugin:
        loaded.append(context.plugin_id)
        return MarkerPlugin(context.plugin_id)

    async def stream(messages, info):
        yield "Organized."

    async def resolve(*_args, **_kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    monkeypatch.setattr(MarkerFactory, "create_plugin", create)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        organizer = app._memory_organizer
        assert organizer is not None
        organizer.offer(None)
        try:
            await _settle(organizer, timeout=20)
            assert organizer.status(source).last_outcome == "completed"
        finally:
            organizer.stop()
        assert loaded and set(loaded) == {"app.native.memory"}


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["disable-app", "switch-to-acp"])
async def test_pending_native_app_tool_blocks_guest_and_retains_its_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    from a13n_harness_ui.configuration.models import AcpAgentResource
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import (
        DecisionResponseBatch,
        RootOperationStatus,
        ThreadConfigurationMutationInput,
        ThreadConfigurationPatch,
    )
    from pydantic_ai import Tool
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    effects = []

    async def app_change() -> str:
        effects.append("ran")
        return "changed"

    def capabilities(self):
        return (Capability(id="app-marker", tools=[Tool(app_change, requires_approval=True)]),)

    async def stream(messages, info):
        yield {0: DeltaToolCall(name="app_change", json_args="{}", tool_call_id="pending-app-approval")}

    async def resolve(*_args, **_kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(MarkerPlugin, "get_capabilities", capabilities)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    config = _write_configuration(tmp_path)
    _manifest(tmp_path, "native", native=f"{__name__}:runtime")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Start")
        stalled = await app.wait_root_operation(receipt.receipt_id)
        assert stalled.status is RootOperationStatus.suspended, stalled.failure
        detail = await app.get_thread(thread.thread_id)
        assert detail.continuation_id is not None and detail.deferred_requests
        with pytest.raises(HarnessUiError) as guest:
            await app.submit_thread(thread_id=thread.thread_id, prompt="Guest", ingress="guest_prompt")
        assert guest.value.code == "thread_deferred_pending"
        assert (await app.get_thread(thread.thread_id)).continuation_id == detail.continuation_id
    if change == "disable-app":
        with config.open("a") as document:
            document.write("app_plugins: {apps: {native: {harness_plugin: false}}}\n")
    else:
        acp = AcpAgentResource(
            schema_version="1", kind="acp_agent", id="acp-fixture", name="Fixture", command=sys.executable
        )
        resources = tmp_path / "acp_agents"
        resources.mkdir()
        (resources / "fixture.yaml").write_text(acp.model_dump_json(exclude_none=True))
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        if change == "switch-to-acp":
            switched = await app.patch_thread_configuration(
                thread_id=thread.thread_id,
                mutation=ThreadConfigurationMutationInput(
                    expected_version=detail.thread.configuration.version,
                    patch=ThreadConfigurationPatch(agent_id="acp-fixture"),
                ),
            )
            assert switched.configuration.agent_source.kind == "acp_agent"
        with pytest.raises(HarnessUiError) as blocked:
            await app.respond_decisions(
                thread_id=thread.thread_id,
                response=DecisionResponseBatch(expected_continuation_id=detail.continuation_id, responses=()),
            )
        assert blocked.value.code == "deferred_surface_mismatch"
        preserved = await app.get_thread(thread.thread_id)
        assert preserved.continuation_id == detail.continuation_id
        assert preserved.deferred_requests == detail.deferred_requests
    assert not effects


@pytest.mark.parametrize(
    "app_id", ["2-a", "a_", "a--b", "UPPER", "core", "con", "aux", "nul", "prn", "com1", "lpt9", "a" * 65]
)
def test_app_id_segments_and_reserved_name(app_id: str) -> None:
    assert AppPluginDefinition(app_id="a9-2_22", name="Valid", version="1").app_id == "a9-2_22"
    with pytest.raises(ValidationError):
        AppPluginDefinition(app_id=app_id, name="Invalid", version="1")


def test_asset_session_renews_existing_token_only_below_half_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui import app_plugin_web as web

    now = 10.0

    # Do not patch the shared time module; other schedulers use its clock.
    class Clock:
        def monotonic(self):
            return now

    monkeypatch.setattr(web, "time", Clock())
    assets = web.AppAssetSessions()

    def issue(cookie: str = "") -> Response:
        request = Request(
            {
                "type": "http",
                "scheme": "https",
                "server": ("localhost", 443),
                "path": "/api/app-plugins/",
                "headers": [(b"cookie", cookie.encode())],
            }
        )
        response = Response()
        assets.issue(request, response)
        return response

    first = issue().headers["set-cookie"]
    original = first.split(";", 1)[0]
    assert "Secure" in first
    assert "Max-Age=86400" in first
    now += web._ASSET_TTL / 2
    assert "set-cookie" not in issue(original).headers
    now += 1
    extended = issue(original).headers["set-cookie"]
    assert extended.split(";", 1)[0] == original
    now += web._ASSET_TTL / 2
    load = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/app-plugins/fixture/assets/1/index.js",
            "headers": [(b"cookie", original.encode())],
        }
    )
    assert assets.admits(load)
    now += web._ASSET_TTL / 2
    assert not assets.admits(load)
    assert issue(original).headers["set-cookie"].split(";", 1)[0] != original


def test_built_app_bridge_csp_and_owner_asset_tree(tmp_path: Path) -> None:
    static = Path(__file__).resolve().parents[3] / "frontend" / "apps" / "a13n-harness-ui" / "dist"
    if not (static / "app-importmap.json").is_file():
        pytest.skip("Build a13n-harness-ui-webui first to exercise its built static root")
    declarations = (static / "app-sdk-v1.d.ts").read_text(encoding="utf-8")
    assert 'type AppIconName = "puzzle"' in declarations
    assert "type AppIcon = AppIconName | ComponentType" in declarations
    assert "declare function HostIcon(" in declarations
    assert "declare const hostIconNames:" in declarations
    config = _write_configuration(tmp_path)
    installation = _manifest(tmp_path, "fixture", assets=True)
    (installation / "app.toml").write_text((installation / "app.toml").read_text() + 'styles = ["screen.css"]\n')
    web = installation / "web"
    sources = {
        "index.js": b'import { defineApp } from "@a13n/harness-ui"; import "./chunks/relative.mjs"; export default defineApp({});',
        "chunks/relative.mjs": b'export const title = "App fixture";',
        "screen.css": b"div[data-fixture-ready] { color: rgb(0, 70, 110); }",
        "data.json": b"{}",
        "binary.wasm": b"\x00asm\x01\x00\x00\x00",
        "icon.svg": b'<svg xmlns="http://www.w3.org/2000/svg"/>',
    }
    (web / "chunks").mkdir()
    for name, content in sources.items():
        (web / name).write_bytes(content)

    def factory():
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        return open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None)

    server = create_webui(factory, api_key=_SECRET, static_root=static, no_update_check=True)
    with TestClient(server, base_url="http://localhost") as client:
        actual = (static / "app-importmap.json").read_bytes()
        bridge = json.loads(actual)["imports"]["@a13n/harness-ui"]
        assert bridge.startswith("/assets/app-bridge-v1-") and bridge.endswith(".js")
        digest = base64.b64encode(sha256(actual).digest()).decode()
        shell = client.get("/apps/fixture/screen")
        assert shell.status_code == 200
        assert b'<script type="importmap">' + actual + b"</script>" in shell.content
        script_policy = next(
            item
            for item in shell.headers["content-security-policy"].split(";")
            if item.strip().startswith("script-src")
        )
        assert script_policy.split() == ["script-src", "'self'", f"'sha256-{digest}'"]
        assert client.get(bridge).status_code == 200
        assert b"importmap" not in client.get("/share/fixture").content
        root = "/api/app-plugins/fixture/assets/1/"
        thread = client.post("/api/threads", headers=_OWNER, json={"title": "Share test"}).json()["thread_id"]
        key = client.post(
            "/api/shares", headers=_OWNER, json={"scope": "thread", "target_id": thread, "permission": "prompt"}
        ).json()["key"]
        for name in sources:
            assert client.get(root + name).status_code == 401
            assert client.get(root + name, headers={"Authorization": "Bearer " + key}).status_code == 401
        inventory = client.get("/api/app-plugins/", headers=_OWNER)
        entry = inventory.json()["apps"][0]
        assert entry["entry_url"] == root + "index.js" and entry["styles"] == [root + "screen.css"]
        for (name, content), media in zip(
            sources.items(),
            ("text/javascript", "text/javascript", "text/css", "application/json", "application/wasm", "image/svg+xml"),
            strict=True,
        ):
            response = client.get(root + name)
            assert response.content == content
            assert response.headers["content-type"].split(";", 1)[0] == media
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["cache-control"] == "private, no-store"
        cookie = inventory.headers["set-cookie"].split(";", 1)[0]
        assert client.post("/api/app-plugins/session/clear", headers=_OWNER).status_code == 204
        assert client.get(root + "index.js", headers={"Cookie": cookie}).status_code == 401


owned_runtime = (
    *runtime,
    AttachRule(
        attachment_id="companion",
        factory=MarkerFactory,
        selector=AttachSelector(purposes=frozenset({"app_thread"})),
        filter=_filter,
    ),
)


@pytest.mark.anyio
async def test_keyed_app_threads_are_concurrent_and_isolated(tmp_path: Path) -> None:
    from a13n_harness_ui.app_plugin_web import AppWebRuntime
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.surfaces import ThreadSummary
    from anyio import create_task_group

    config = _write_configuration(tmp_path)
    for app_id in ("companion", "other"):
        _manifest(tmp_path, app_id)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with (
        open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app,
        create_task_group() as tasks,
    ):
        web = AppWebRuntime(app, api_key=None, configuration_root=tmp_path)
        companion = AppPluginContext(web, web.apps["companion"], tasks)
        other = AppPluginContext(web, web.apps["other"], tasks)
        release = Event()
        results: list[ThreadSummary] = []

        async def ensure(number: int) -> None:
            await release.wait()
            results.append(
                await companion.ensure_thread(
                    "room/key", project_id="project-main", title=f"Search example {number}", hidden=number % 2 == 0
                )
            )

        async with create_task_group() as writers:
            for index in range(12):
                writers.start_soon(ensure, index)
            release.set()
        assert len(results) == 12
        assert len({(item.thread_id, item.title, item.hidden) for item in results}) == 1
        (winner,) = (await companion.list_threads()).threads
        assert winner.thread_id == results[0].thread_id
        assert winner.configuration.agent_source.kind == "app"
        assert (
            await companion.ensure_thread("room/key", project_id="not-a-project", title="ignored")
        ).title == winner.title
        other_root = await other.ensure_thread("room/key")
        assert other_root.thread_id != winner.thread_id
        ordinary = await companion.create_thread(title="Search example ordinary")
        assert ordinary.app_id is None
        with pytest.raises(HarnessUiError) as foreign:
            await other.submit(winner.thread_id, "Forbidden")
        assert foreign.value.code == "thread_missing"
        hidden = await companion.update_thread(
            winner.thread_id, expected_metadata_version=winner.metadata_version, hidden=True
        )
        assert hidden.hidden
        assert (await companion.get_thread(winner.thread_id)).thread.hidden
        assert (await companion.list_threads(include_hidden=False)).total == 0
        assert {item.thread_id for item in (await app.list_threads(query="Search example")).threads} == {
            ordinary.thread_id
        }
        visible = await companion.update_thread(
            hidden.thread_id, expected_metadata_version=hidden.metadata_version, hidden=False
        )
        assert (await app.list_threads(query="Search example")).total == 2
        assert (await companion.list_threads(include_hidden=False)).total == 1
        tools = app.thread_tools()
        listed = await tools.list_threads(
            source_thread_id=ordinary.thread_id, query="Search example", cursor=None, limit=20
        )
        assert [item["thread_id"] for item in listed["threads"]] == [ordinary.thread_id]
        with pytest.raises(HarnessUiError) as direct:
            await tools.get_thread(
                source_thread_id=ordinary.thread_id, thread_id=visible.thread_id, history_cursor=None, history_limit=5
            )
        assert direct.value.code == "thread_access_denied"
        with pytest.raises(HarnessUiError) as copy:
            await app.fork_thread(visible.thread_id)
        assert copy.value.code == "thread_fork_unsupported"
        with pytest.raises(HarnessUiError) as promotion:
            await app.promote_coordinator(visible.thread_id)
        assert promotion.value.code == "app_thread_role"
        await companion.delete_thread(visible.thread_id, expected_metadata_version=visible.metadata_version)
        recreated = await companion.ensure_thread("room/key", title="New", hidden=True)
        assert recreated.thread_id != visible.thread_id
        assert recreated.title == "New"


@pytest.mark.anyio
async def test_app_profile_and_attachment_capture_follow_current_configuration(tmp_path: Path) -> None:
    from a13n_harness_ui.thread_service import RootThreadDefaults

    config = _write_configuration(tmp_path, instructions="Native persona stays out.")
    for app_id in ("companion", "other"):
        manifest = _manifest(tmp_path, app_id, native=f"{__name__}:owned_runtime") / "app.toml"
        with manifest.open("a") as file:
            file.write('[model_profile]\ndefault_instructions = "Companion defaults."\n')
    (tmp_path / "models" / "secondary.yaml").write_text(
        (tmp_path / "models" / "primary.yaml").read_text().replace("model-primary", "model-secondary")
    )
    original = config.read_text()
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        thread = await app.create_thread(
            defaults=RootThreadDefaults(project_id="project-main"), app_id="companion", app_key="chat", hidden=True
        )
        executor = app._root_runs._executor
        _seen.clear()
        first = (await executor.capture(thread_id=thread.thread_id, prompt="Start")).published.value
        root = first.require_native_root()
        assert root.source_kind == "app" and root.source_id == "companion"
        assert root.model.model_id == "model-primary" and root.base_agent_id is None
        assert root.instructions == ("Companion defaults.",)
        assert not root.capabilities and not root.mcp_servers
        assert [recipe.plugin_id for recipe in root.harness_plugins] == ["app.companion.companion"]
        child = await executor._compositions.derive_child(
            parent=first,
            root=root.model_copy(update={"source_kind": "dynamic", "source_id": "draft"}),
            thread_id="thread_child",
            root_thread_id=thread.thread_id,
        )
        assert child.owner_app_id == "companion" and child.app_key == "chat"
        assert [recipe.plugin_id for recipe in child.require_native_root().harness_plugins] == [
            "app.companion.companion"
        ]
        assert [(item.role, item.purpose, item.owner_app_id, item.app_key) for item in _seen] == [
            ("ordinary", "app_thread", "companion", "chat"),
            ("subagent", "app_thread", "companion", "chat"),
        ]
        config.write_text(
            original + "app_plugins: {apps: {companion: {agent: agent-assistant, instructions: 'Owner addition.'}}}\n"
        )
        await app.reload_configuration()
        second = (
            await executor.capture(thread_id=thread.thread_id, prompt="Next")
        ).published.value.require_native_root()
        assert second.model.model_id == "model-primary" and second.base_agent_id == "agent-assistant"
        assert second.instructions == ("Companion defaults.", "Owner addition.")
        config.write_text(
            original + "app_plugins: {apps: {companion: {agent: agent-assistant, model: model-secondary}}}\n"
        )
        await app.reload_configuration()
        third = (
            await executor.capture(thread_id=thread.thread_id, prompt="Next")
        ).published.value.require_native_root()
        assert third.model.model_id == "model-secondary" and third.base_agent_id == "agent-assistant"
        assert (await app.get_thread(thread.thread_id)).thread.configuration.agent_source.kind == "app"
        assert first.require_native_root().model.model_id == "model-primary"


@pytest.mark.anyio
async def test_deferred_app_run_keeps_profile_and_activity_across_hot_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import (
        ApprovalDecision,
        BranchRequest,
        DecisionResponseBatch,
        MessageEditSelection,
        RootOperationStatus,
    )
    from a13n_harness_ui.thread_files import ComposerInput
    from a13n_harness_ui.thread_service import RootThreadDefaults
    from pydantic_ai import Tool
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    entered, release = Event(), Event()
    model_ids: list[str] = []
    prompts: list[str] = []
    effects: list[str] = []

    async def confirm() -> str:
        effects.append("approved")
        return "confirmed"

    def capabilities(self):
        return (Capability(id="app-approval", tools=[Tool(confirm, requires_approval=True)]),)

    async def stream(messages, _info):
        prompts.append(str(messages))
        if len(prompts) == 1:
            entered.set()
            await release.wait()
            yield {0: DeltaToolCall(name="confirm", json_args="{}", tool_call_id="companion-approval")}
        else:
            yield "Done."

    async def resolve(self, _context, model_id):
        model_ids.append(self.configured_models[model_id].model_id)
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(MarkerPlugin, "get_capabilities", capabilities)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    config = _write_configuration(tmp_path)
    original = config.read_text()
    config.write_text(original + "app_plugins: {apps: {companion: {instructions: 'Original companion profile.'}}}\n")
    _manifest(tmp_path, "companion", native=f"{__name__}:owned_runtime")
    (tmp_path / "models" / "secondary.yaml").write_text(
        (tmp_path / "models" / "primary.yaml").read_text().replace("model-primary", "model-secondary")
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        thread = await app.create_thread(
            defaults=RootThreadDefaults(project_id="project-main"), app_id="companion", app_key="approval", hidden=True
        )
        assert (await app.host_activity()).state == "idle"
        run = await app.submit_thread(thread_id=thread.thread_id, prompt="Request approval")
        try:
            with fail_after(10):
                await entered.wait()
            busy = await app.host_activity()
            assert (busy.state, busy.running_count, busy.running_threads) == ("busy", 1, (thread.thread_id,))
        finally:
            release.set()
        stopped = await app.wait_root_operation(run.receipt_id, timeout_seconds=10)
        assert stopped.status is RootOperationStatus.suspended, stopped.failure
        waiting = await app.host_activity()
        assert (waiting.state, waiting.waiting_count, waiting.waiting_threads) == ("waiting", 1, (thread.thread_id,))
        config.write_text(
            original
            + "app_plugins: {apps: {companion: {model: model-secondary, instructions: 'New companion profile.'}}}\n"
        )
        await app.reload_configuration()
        detail = await app.get_thread(thread.thread_id)
        assert detail.continuation_id is not None
        resumed = await app.respond_decisions(
            thread_id=thread.thread_id,
            response=DecisionResponseBatch(
                expected_continuation_id=detail.continuation_id,
                responses=(ApprovalDecision(request_id="companion-approval", approved=True),),
            ),
        )
        done = await app.wait_root_operation(resumed.receipt_id, timeout_seconds=10)
        assert done.status is RootOperationStatus.completed, done.failure
        assert (await app.host_activity()).state == "idle"
        latest = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt=ComposerInput(("Next independent prompt",), source_id="input_" + "f" * 32),
        )
        done = await app.wait_root_operation(latest.receipt_id, timeout_seconds=10)
        assert done.status is RootOperationStatus.completed, done.failure
        assert model_ids == ["model-primary", "model-primary", "model-secondary"]
        assert effects == ["approved"]
        assert all("New companion profile." not in prompt for prompt in prompts[:2])
        assert "New companion profile." in prompts[-1]
        points = await app.branch_points(thread.thread_id)
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        turn_key = transcript.turns[-1].turn_id
        assert points.points[turn_key].edit
        assert not any(point.branch for point in points.points.values())
        with pytest.raises(HarnessUiError) as fork:
            await app.branch_thread(
                thread.thread_id,
                BranchRequest(expected_continuation_id=points.edit_source, turn_key=turn_key, side="after"),
            )
        assert fork.value.code == "thread_fork_unsupported"
        edited = await app.edit_thread_message(
            thread_id=thread.thread_id,
            selection=MessageEditSelection(expected_source=points.edit_source, turn_key=turn_key),
            prompt=ComposerInput(("Corrected companion prompt",)),
        )
        edited_run = await app.wait_root_operation(edited.receipt.receipt_id, timeout_seconds=10)
        assert edited_run.status is RootOperationStatus.completed, edited_run.failure
        updated = await app.get_thread(thread.thread_id)
        assert updated.thread.app_id == "companion" and updated.thread.hidden
        assert "Corrected companion prompt" in prompts[-1]


@pytest.mark.anyio
async def test_missing_app_profile_references_do_not_block_other_saves(tmp_path: Path) -> None:
    from a13n_harness_ui.configuration import ResourceMutationRequest
    from a13n_harness_ui.errors import HarnessUiError

    config = _write_configuration(tmp_path)
    with config.open("a") as source:
        source.write("app_plugins: {apps: {bad-agent: {agent: agent-missing}, bad-model: {model: model-missing}}}\n")
    for app_id in ("bad-agent", "bad-model"):
        _manifest(tmp_path, app_id)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        relative_path = "projects/main.yaml"
        content = (tmp_path / relative_path).read_text().replace("name: Main", "name: Renamed")
        await app.mutate_configuration(relative_path=relative_path, request=ResourceMutationRequest(content=content))
        assert (await app.projects())[0].name == "Renamed"
        for app_id, code in (("bad-agent", "app_agent_missing"), ("bad-model", "app_model_required")):
            thread = await app.create_thread(app_id=app_id, hidden=True)
            with pytest.raises(HarnessUiError) as rejected:
                await app._root_runs._executor.capture(thread_id=thread.thread_id, prompt="Start")
            assert rejected.value.code == code


@pytest.mark.anyio
async def test_bare_profile_only_exposes_its_explicit_app_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai import Tool
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import FunctionModel

    async def companion_tool() -> str:
        return "companion"

    def capabilities(self):
        return (Capability(id="companion-test", tools=[Tool(companion_tool)]),)

    visible_tools: list[set[str]] = []

    async def stream(_messages, info):
        visible_tools.append({tool.name for tool in info.function_tools})
        yield "Done."

    async def resolve(*_args, **_kwargs):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(MarkerPlugin, "get_capabilities", capabilities)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    config = _write_configuration(tmp_path)
    with config.open("a") as source:
        source.write("subagents: {include: [explorer], dynamic: {enabled: true}}\n")
    _manifest(tmp_path, "companion", native=f"{__name__}:owned_runtime")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None) as app:
        thread = await app.create_thread(app_id="companion", hidden=True)
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Hello")
        done = await app.wait_root_operation(receipt.receipt_id)
        assert done.status is RootOperationStatus.completed, done.failure
        assert visible_tools == [{"companion_tool"}]


def test_theme_manifest_validation() -> None:
    from a13n_harness_ui.app_plugin_types import AppSurfaces, AppThemeDefinition, FrontendAssets
    from pydantic import ValidationError

    pure_skin = FrontendAssets(
        directory="themes",
        themes=(
            AppThemeDefinition(
                id="mocha",
                label={"en": "Mocha", "zh-CN": "摩卡"},
                appearance="dark",
                stylesheet="mocha.css",
                preview=("#1e1e2e", "#cba6f7"),
                title="Mocha Studio",
                logo="logo.svg",
                favicon="favicon.svg",
            ),
        ),
    )
    assert pure_skin.entry is None

    legacy_js = FrontendAssets(directory="dist")
    assert legacy_js.entry == "index.js"

    with pytest.raises(ValidationError, match="Duplicate theme ID"):
        FrontendAssets(
            directory="themes",
            themes=(
                AppThemeDefinition(id="dup", label="One", stylesheet="a.css"),
                AppThemeDefinition(id="dup", label="Two", stylesheet="b.css"),
            ),
        )

    with pytest.raises(ValidationError, match="entry module"):
        FrontendAssets(
            directory="themes",
            surfaces=("home",),
            themes=(AppThemeDefinition(id="mocha", label="Mocha", stylesheet="mocha.css"),),
        )

    with pytest.raises(ValidationError, match="entry module"):
        FrontendAssets(
            directory="themes",
            styles=("extra.css",),
            themes=(AppThemeDefinition(id="mocha", label="Mocha", stylesheet="mocha.css"),),
        )

    with pytest.raises(ValidationError, match="Theme title"):
        AppThemeDefinition(id="blank-title", label="Blank", stylesheet="a.css", title="   ")

    with pytest.raises(ValidationError, match=r"\.css"):
        AppThemeDefinition(id="bad", label="Bad", stylesheet="theme.js")

    assert AppSurfaces(theme="core").theme == "core"
    assert AppSurfaces(theme="skins:mocha").theme == "skins:mocha"
    with pytest.raises(ValidationError):
        AppSurfaces(theme="invalid theme ref")


def test_theme_only_plugin_inventory_assets_and_live_default_surface(tmp_path: Path) -> None:
    config = _write_configuration(tmp_path)
    plugin_dir = tmp_path / "app-plugins" / "skins"
    themes_dir = plugin_dir / "themes"
    (themes_dir / "fonts").mkdir(parents=True)
    (themes_dir / "mocha.css").write_text(":root { --background: #1e1e2e; }\n")
    (themes_dir / "latte.css").write_text(":root { --background: #eff1f5; }\n")
    (themes_dir / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>")
    (themes_dir / "favicon.ico").write_bytes(b"\x00\x00\x01\x00")
    (themes_dir / "fonts" / "custom.woff2").write_bytes(b"wOF2")
    (plugin_dir / "app.toml").write_text(
        'app_id = "skins"\n'
        'name = "Skins"\n'
        'version = "1"\n\n'
        "[frontend]\n"
        'directory = "themes"\n\n'
        "[[frontend.themes]]\n"
        'id = "mocha"\n'
        'appearance = "dark"\n'
        'stylesheet = "mocha.css"\n'
        'preview = ["#1e1e2e", "#cba6f7"]\n'
        'title = "Mocha Studio"\n'
        'logo = "logo.svg"\n'
        'favicon = "favicon.ico"\n'
        "[frontend.themes.label]\n"
        'en = "Mocha"\n'
        'zh-CN = "摩卡"\n\n'
        "[[frontend.themes]]\n"
        'id = "latte"\n'
        'label = "Latte"\n'
        'appearance = "light"\n'
        'stylesheet = "latte.css"\n',
        encoding="utf-8",
    )
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><head></head><div id='root'></div>")

    def factory():
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        return open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None)

    server = create_webui(factory, api_key=_SECRET, static_root=static, no_update_check=True)
    with TestClient(server, base_url="http://localhost") as client:
        response = client.get("/api/app-plugins/", headers=_OWNER)
        assert response.status_code == 200
        inventory = response.json()
        assert inventory["surfaces"]["theme"] == "core"
        skins = next(item for item in inventory["apps"] if item["app_id"] == "skins")
        assert skins["entry_url"] is None
        assert len(skins["themes"]) == 2
        mocha = skins["themes"][0]
        assert mocha["id"] == "mocha"
        assert mocha["label"] == {"en": "Mocha", "zh-CN": "摩卡"}
        assert mocha["appearance"] == "dark"
        assert mocha["stylesheet_url"] == "/api/app-plugins/skins/assets/1/mocha.css"
        assert mocha["logo_url"] == "/api/app-plugins/skins/assets/1/logo.svg"
        assert mocha["favicon_url"] == "/api/app-plugins/skins/assets/1/favicon.ico"
        assert mocha["title"] == "Mocha Studio"

        css_res = client.get(mocha["stylesheet_url"])
        assert css_res.status_code == 200
        assert css_res.headers["content-type"].startswith("text/css")
        font_res = client.get("/api/app-plugins/skins/assets/1/fonts/custom.woff2")
        assert font_res.status_code == 200
        assert font_res.headers["content-type"] == "font/woff2"
        assert font_res.headers["x-content-type-options"] == "nosniff"
        ico_res = client.get(mocha["favicon_url"])
        assert ico_res.status_code == 200
        assert ico_res.headers["content-type"] == "image/x-icon"

        base_config = config.read_text()
        live_set = client.put(
            "/api/configuration/sources/" + config.name,
            headers=_OWNER,
            json={"content": base_config + "\napp_plugins:\n  surfaces:\n    theme: skins:mocha\n"},
        )
        assert live_set.status_code == 200, live_set.text
        after_set = client.get("/api/app-plugins/", headers=_OWNER).json()
        assert after_set["surfaces"]["theme"] == "skins:mocha"
        assert not any(d["code"] == "theme_unavailable" for d in after_set["diagnostics"])

        live_missing = client.put(
            "/api/configuration/sources/" + config.name,
            headers=_OWNER,
            json={"content": base_config + "\napp_plugins:\n  surfaces:\n    theme: skins:missing\n"},
        )
        assert live_missing.status_code == 200, live_missing.text
        after_missing = client.get("/api/app-plugins/", headers=_OWNER).json()
        assert after_missing["surfaces"]["theme"] == "core"
        assert any(d["code"] == "theme_unavailable" for d in after_missing["diagnostics"])

        live_reset = client.put(
            "/api/configuration/sources/" + config.name,
            headers=_OWNER,
            json={"content": base_config + "\napp_plugins:\n  surfaces:\n    theme: core:dracula\n"},
        )
        assert live_reset.status_code == 200, live_reset.text
        after_dracula = client.get("/api/app-plugins/", headers=_OWNER).json()
        assert after_dracula["surfaces"]["theme"] == "core:dracula"
        assert not any(d["code"] == "theme_unavailable" for d in after_dracula["diagnostics"])

        live_core = client.put(
            "/api/configuration/sources/" + config.name,
            headers=_OWNER,
            json={"content": base_config + "\napp_plugins:\n  surfaces:\n    theme: core\n"},
        )
        assert live_core.status_code == 200, live_core.text
        after_reset = client.get("/api/app-plugins/", headers=_OWNER).json()
        assert after_reset["surfaces"]["theme"] == "core"
        assert not any(d["code"] == "theme_unavailable" for d in after_reset["diagnostics"])


def test_theme_plugin_missing_asset_and_disabled_state(tmp_path: Path) -> None:
    config = _write_configuration(tmp_path)
    with config.open("a") as stream:
        stream.write(
            "\napp_plugins:\n"
            "  apps:\n"
            "    disabled-skin:\n"
            "      enabled: false\n"
            "  surfaces:\n"
            "    theme: disabled-skin:dark\n"
        )
    broken = tmp_path / "app-plugins" / "broken-skin"
    (broken / "themes").mkdir(parents=True)
    (broken / "app.toml").write_text(
        'app_id = "broken-skin"\n'
        'name = "Broken"\n'
        'version = "1"\n'
        "[frontend]\n"
        'directory = "themes"\n'
        "[[frontend.themes]]\n"
        'id = "missing"\n'
        'label = "Missing"\n'
        'stylesheet = "../outside.css"\n'
    )
    disabled = tmp_path / "app-plugins" / "disabled-skin"
    (disabled / "themes").mkdir(parents=True)
    (disabled / "themes" / "dark.css").write_text(":root { --background: #111; }\n")
    (disabled / "app.toml").write_text(
        'app_id = "disabled-skin"\n'
        'name = "Disabled"\n'
        'version = "1"\n'
        "[frontend]\n"
        'directory = "themes"\n'
        "[[frontend.themes]]\n"
        'id = "dark"\n'
        'label = "Dark"\n'
        'stylesheet = "dark.css"\n'
    )
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><head></head><div id='root'></div>")

    def factory():
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        return open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None)

    server = create_webui(factory, api_key=_SECRET, static_root=static, no_update_check=True)
    with TestClient(server, base_url="http://localhost") as client:
        inventory = client.get("/api/app-plugins/", headers=_OWNER).json()
        assert inventory["surfaces"]["theme"] == "core"
        codes = {(d["app_id"], d["code"]) for d in inventory["diagnostics"]}
        assert ("broken-skin", "assets_invalid") in codes
        assert ("disabled-skin", "theme_unavailable") in codes
        disabled_entry = next(item for item in inventory["apps"] if item["app_id"] == "disabled-skin")
        assert disabled_entry["enabled"] is False
        assert disabled_entry["themes"] == []


def test_builtin_and_system_default_theme_refs_in_yaml(tmp_path: Path) -> None:
    config = _write_configuration(tmp_path)
    base_config = config.read_text()
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><head></head><div id='root'></div>")

    def factory():
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        return open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None)

    server = create_webui(factory, api_key=_SECRET, static_root=static, no_update_check=True)
    with TestClient(server, base_url="http://localhost") as client:
        for ref in ("system", "core:light", "core:dark", "core:nord", "core:github-light"):
            updated = client.put(
                "/api/configuration/sources/" + config.name,
                headers=_OWNER,
                json={"content": base_config + f"\napp_plugins:\n  surfaces:\n    theme: {ref}\n"},
            )
            assert updated.status_code == 200, updated.text
            inventory = client.get("/api/app-plugins/", headers=_OWNER).json()
            assert inventory["surfaces"]["theme"] == ref
            assert not any(d["code"] == "theme_unavailable" for d in inventory["diagnostics"])

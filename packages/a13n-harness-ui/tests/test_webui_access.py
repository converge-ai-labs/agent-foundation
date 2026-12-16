"""Configured public addresses extend admission, not authentication or same-origin access."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx
import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.webui import create_webui
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from .protocol_test_support import listener_with_app

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]
PUBLIC = "https://anui.wh1isper.top:8090"
AUTH = {"Authorization": "Bearer test-only-key"}


def configuration(tmp_path: Path, origins: list[str]) -> Path:
    path = tmp_path / "a13n-harness-ui.yaml"
    path.write_text(json.dumps({"schema_version": "1", "webui": {"allowed_origins": origins}}))
    return path


@asynccontextmanager
async def webui(
    tmp_path: Path,
    origins: list[str],
    *,
    api_key: str | None = "test-only-key",
    host: str = "127.0.0.1",
    share_computer: bool = False,
    static_root: Path | None = None,
):
    path = configuration(tmp_path, origins)
    opened = None

    @asynccontextmanager
    async def factory():
        nonlocal opened
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
        async with open_harness_ui_app(
            settings, configuration_path=path, host_mode="webui", instrumentation=None, share_computer=share_computer
        ) as app:
            opened = app
            yield app

    server = create_webui(factory, api_key=api_key, host=host, **({"static_root": static_root} if static_root else {}))
    async with server.router.lifespan_context(server):
        assert opened is not None
        yield server, opened


async def test_spa_deep_links_serve_the_same_shell_without_swallowing_api_errors(tmp_path: Path) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "index.html").write_text('<!doctype html><div id="root"></div>')
    async with webui(tmp_path, [PUBLIC], static_root=assets) as (server, _):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url=PUBLIC) as client:
            for path in (
                "/",
                "/bot",
                "/bot?refresh=1",
                "/computer",
                "/settings/computer",
                "/settings/diagnostics",
                "/threads/thread-example",
                "/share/share-example",
            ):
                response = await client.get(path)
                assert response.status_code == 200, response.text
                assert response.headers["content-type"].startswith("text/html")
                assert response.headers["cache-control"] == "no-cache"
                assert response.text == (assets / "index.html").read_text()
            assert (await client.get("/api/bot")).status_code == 401
            assert (await client.get("/api/bot", headers=AUTH)).status_code == 200
            for path in ("/api/unknown", "/bot/unknown", "/assets/missing.js"):
                response = await client.get(path, headers=AUTH)
                assert response.status_code == 404
                assert response.json()["error"]["code"] == "not_found"


async def test_install_assets_are_public_allowlisted_and_keep_deep_links(tmp_path: Path) -> None:
    from shutil import copyfile, copytree
    from struct import unpack

    source = Path(__file__).resolve().parents[3] / "frontend/apps/a13n-harness-ui"
    assets = tmp_path / "static"
    copytree(source / "public", assets)
    copyfile(source / "index.html", assets / "index.html")
    (assets / "assets").mkdir()
    (assets / "assets/fixture-123.js").write_text("// immutable fixture", encoding="utf-8")
    (assets / "private.txt").write_text("not a public asset", encoding="utf-8")
    async with (
        webui(tmp_path, [], static_root=assets) as (server, _),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost") as client,
    ):
        response = await client.get("/manifest.webmanifest")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/manifest+json")
        assert response.headers["cache-control"] == "no-cache"
        manifest = response.json()
        assert {key: manifest[key] for key in ("id", "start_url", "scope", "display", "name")} == {
            "id": "/",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "name": "Harness UI",
        }
        assert manifest["display_override"] == ["window-controls-overlay"]
        assert {(icon["sizes"], icon["purpose"]) for icon in manifest["icons"]} >= {
            ("192x192", "any"),
            ("512x512", "any"),
            ("512x512", "maskable"),
        }
        for icon in [*manifest["icons"], {"src": "/icons/apple-touch-icon.png", "sizes": "180x180"}]:
            image = await client.get(icon["src"])
            assert image.status_code == 200
            assert image.headers["content-type"] == "image/png"
            assert image.headers["cache-control"] == "no-cache"
            assert image.content.startswith(b"\x89PNG\r\n\x1a\n")
            assert "x".join(map(str, unpack(">II", image.content[16:24]))) == icon["sizes"]
            assert image.content == (assets / icon["src"].lstrip("/")).read_bytes()
        worker = await client.get("/sw.js")
        assert worker.status_code == 200
        assert worker.headers["content-type"].startswith("text/javascript")
        assert worker.headers["cache-control"] == "no-cache"
        assert worker.content == (assets / "sw.js").read_bytes()
        assert (await client.get("/api/status")).status_code == 401
        for path in ("/", "/new?project=project-one", "/settings/notifications", "/threads/thread-fixture"):
            response = await client.get(path)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"
            assert "default-src 'self'" in response.headers["content-security-policy"]
            assert 'rel="manifest"' in response.text and 'href="/manifest.webmanifest"' in response.text
            assert 'crossorigin="use-credentials"' in response.text
            assert 'rel="apple-touch-icon" href="/icons/apple-touch-icon.png"' in response.text
        hashed = await client.get("/assets/fixture-123.js")
        assert hashed.headers["cache-control"] == "public, max-age=31536000, immutable"
        missing_public_assets = ("/manifest.webmanifest", "/icons/icon-192.png")
        for path in missing_public_assets:
            (assets / path.lstrip("/")).unlink()
        for path in (
            *missing_public_assets,
            "/new/thread_" + "a" * 32,
            "/icons/unknown.png",
            "/private.txt",
            "/api/unknown",
            "/assets/missing.js",
        ):
            response = await client.get(path, headers=AUTH)
            assert response.status_code == 404 and response.headers["content-type"].startswith("application/json")


async def test_exact_public_origin_authentication_and_same_origin(tmp_path: Path) -> None:
    async with webui(tmp_path, [PUBLIC + "/", "https://other.example"]) as (server, _):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), headers=AUTH) as client:
            for address in (PUBLIC, "http://localhost", "http://127.0.0.1", "http://[::1]"):
                assert (await client.get(address + "/api/status", headers={"Origin": address})).status_code == 200
            for address in (
                "http://anui.wh1isper.top:8090",
                "https://anui.wh1isper.top",
                "https://anui.wh1isper.top:8091",
                "https://anui.wh1isper.top.attacker.invalid:8090",
            ):
                response = await client.get(address + "/api/status")
                assert response.status_code == 400
                assert response.json()["error"]["code"] == "host_rejected"
            for incoming_origin in ("https://other.example", "https://anui.wh1isper.top:8091", PUBLIC + "/", "null"):
                response = await client.get(PUBLIC + "/api/status", headers={"Origin": incoming_origin})
                assert response.status_code == 403
                assert response.json()["error"]["code"] == "origin_rejected"
            for key in ("", "Bearer wrong"):
                response = await client.get(PUBLIC + "/api/status", headers={"Authorization": key})
                assert response.status_code == 401
            assert (await client.get(PUBLIC + "/healthz", headers={"Authorization": ""})).status_code == 200


@pytest.mark.parametrize("host, ip_status", [("127.0.0.1", 400), ("0.0.0.0", 200), ("::", 200)])
async def test_default_host_admission_is_unchanged(tmp_path: Path, host: str, ip_status: int) -> None:
    async with webui(tmp_path, [], host=host) as (server, _):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), headers=AUTH) as client:
            assert (await client.get(PUBLIC + "/api/status")).status_code == 400
            assert (await client.get("http://192.0.2.1/api/status")).status_code == ip_status
            assert (await client.get("http://localhost/api/status")).status_code == 200


@pytest.mark.parametrize("api_key", ["test-only-key", None])
async def test_wildcard_only_relaxes_address_admission(tmp_path: Path, api_key: str | None) -> None:
    async with webui(tmp_path, ["*"], api_key=api_key) as (server, _):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server)) as client:
            for address in (PUBLIC, "http://another.example:9080"):
                response = await client.get(address + "/api/status")
                assert response.status_code == (401 if api_key else 200)
                response = await client.get(address + "/api/status", headers={**AUTH, "Origin": address})
                assert response.status_code == 200
                response = await client.get(
                    address + "/api/status", headers={**AUTH, "Origin": "https://attacker.invalid"}
                )
                assert response.status_code == 403


async def test_origins_are_captured_at_listener_startup(tmp_path: Path) -> None:
    async with webui(tmp_path, [PUBLIC]) as (server, app):
        configuration(tmp_path, ["https://replacement.example"])
        loaded = await app.reload_configuration()
        assert loaded is not None
        assert loaded.document.webui.allowed_origins == ("https://replacement.example",)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), headers=AUTH) as client:
            assert (await client.get(PUBLIC + "/api/status")).status_code == 200
            assert (await client.get("https://replacement.example/api/status")).status_code == 400
    # The same adapter captures the new configuration on a new lifespan.
    async with server.router.lifespan_context(server):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), headers=AUTH) as client:
            assert (await client.get(PUBLIC + "/api/status")).status_code == 400
            assert (await client.get("https://replacement.example/api/status")).status_code == 200


async def test_https_forwarding_requires_a_trusted_proxy(tmp_path: Path) -> None:
    async with webui(tmp_path, [PUBLIC]) as (server, _):
        proxy = ProxyHeadersMiddleware(server, trusted_hosts="192.0.2.10")
        for peer, expected in (("192.0.2.10", 200), ("192.0.2.11", 400)):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=proxy, client=(peer, 1234)),
                headers={**AUTH, "X-Forwarded-Proto": "https", "Origin": PUBLIC},
            ) as client:
                response = await client.get("http://anui.wh1isper.top:8090/api/status")
                assert response.status_code == expected


@pytest.mark.parametrize("origins", [[PUBLIC + "/"], ["*"]])
async def test_public_websocket_admission_preserves_auth_and_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origins: list[str]
) -> None:
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")
    async with listener_with_app(tmp_path, configuration_path=configuration(tmp_path, origins)) as (_, ws, _):
        port = urlsplit(ws).port
        path = "ws://anui.wh1isper.top:8090/api/host/terminals/missing/connect"
        options = {
            "host": "127.0.0.1",
            "port": port,
            "proxy": None,
            "additional_headers": {"X-Forwarded-Proto": "https"},
        }
        async with connect(path, origin=PUBLIC, **options) as client:
            await client.send('{"api_key":"wrong"}')
            with pytest.raises(ConnectionClosed) as failure:
                await client.recv()
            assert failure.value.rcvd.code == 4401
        async with connect(path, origin=PUBLIC, **options) as client:
            await client.send('{"api_key":"test-only-key"}')
            error = json.loads(await client.recv())
            expected = "host_terminal_not_found" if os.name == "posix" else "host_terminal_unavailable"
            assert error["error"]["code"] == expected
        with pytest.raises(InvalidStatus) as failure:
            async with connect(path, origin="https://attacker.invalid", **options):
                pass
        assert failure.value.response.status_code == 403
        if origins != ["*"]:
            for rejected_path, proto in ((path.replace(":8090/", ":8091/"), "https"), (path, "http")):
                with pytest.raises(InvalidStatus) as failure:
                    async with connect(
                        rejected_path, **{**options, "additional_headers": {"X-Forwarded-Proto": proto}}
                    ):
                        pass
                assert failure.value.response.status_code == 403


async def test_browser_lease_routes_parse_and_forward_requests(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import AsyncMock

    from a13n_harness_ui.browser import BrowserAccessRequest, BrowserControl, BrowserHandbackRequest, BrowserState

    async with webui(tmp_path, [], api_key=None) as (server, app):
        renew = AsyncMock(return_value=BrowserState(session_id="session", control="human", control_episode=7))
        handback = AsyncMock(return_value=BrowserControl(state=BrowserState(session_id="session"), control_token=""))
        monkeypatch.setattr(app, "renew_browser_control", renew)
        monkeypatch.setattr(app, "control_browser", handback)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost") as client:
            prefix = "/api/threads/thread-a/browser/"
            response = await client.post(
                prefix + "renew-control", json={"session_id": "session", "control_token": "token"}
            )
            assert response.status_code == 200
            assert response.json()["control_episode"] == 7
            renew.assert_awaited_once_with(
                "thread-a", BrowserAccessRequest(session_id="session", control_token="token")
            )

            response = await client.post(prefix + "handback", json={"session_id": "session"})
            assert response.status_code == 400
            handback.assert_not_awaited()
            response = await client.post(prefix + "handback", json={"session_id": "session", "control_episode": 7})
            assert response.status_code == 200
            handback.assert_awaited_once_with(
                "thread-a", BrowserHandbackRequest(session_id="session", control_episode=7), human=False
            )


@pytest.mark.parametrize("is_folder", [False, True], ids=["file", "folder"])
@pytest.mark.parametrize("has_system_root", [False, True])
async def test_reveal_uses_host_manager_only_for_local_shared_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_folder: bool, has_system_root: bool
) -> None:
    import a13n_harness_ui.host_file_manager as manager

    target = tmp_path / "two words"
    if is_folder:
        target.mkdir()
    else:
        target.touch()
    async with webui(tmp_path, [PUBLIC], share_computer=True) as (server, _):
        monkeypatch.setattr(manager, "sys", SimpleNamespace(platform="win32"))
        if has_system_root:
            monkeypatch.setenv("SystemRoot", str(tmp_path))
        else:
            monkeypatch.delenv("SystemRoot", raising=False)
        launch = AsyncMock()
        monkeypatch.setattr(manager.asyncio, "create_subprocess_exec", launch)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://localhost", headers=AUTH
        ) as client:
            for address, headers in [(PUBLIC, {}), ("http://localhost", {"X-Forwarded-For": "192.0.2.1"})]:
                assert (await client.get(address + "/api/status", headers=headers)).json()["features"][
                    "file_manager"
                ] is None
                assert (
                    await client.post(address + "/api/host/files/reveal", params={"path": str(target)}, headers=headers)
                ).status_code == 403
            launch.assert_not_called()
            assert (await client.get("/api/status")).json()["features"]["file_manager"] == "explorer"
            assert (await client.post("/api/host/files/reveal", params={"path": str(target)})).status_code == 204
            system_root = tmp_path if has_system_root else Path("C:/Windows")
            launch.assert_awaited_once_with(str(system_root / "explorer.exe"), "/select,", str(target))


async def test_pick_host_directory_accepts_only_local_shared_requests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import a13n_harness_ui.host_file_manager as manager

    run = AsyncMock(
        side_effect=[
            SimpleNamespace(returncode=0, stdout=b"/tmp/two words/\n"),
            SimpleNamespace(returncode=0, stdout=b"\n"),
        ]
    )
    monkeypatch.setattr(manager, "run_process", run)
    monkeypatch.setattr(manager, "sys", SimpleNamespace(platform="darwin"))
    async with webui(tmp_path, [PUBLIC], share_computer=True) as (server, _):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://localhost", headers=AUTH
        ) as client:
            path = "/api/host/files/pick-directory"
            assert (await client.post(PUBLIC + path)).status_code == 403
            assert (await client.post(path, headers={"X-Forwarded-For": "192.0.2.1"})).status_code == 403
            run.assert_not_awaited()
            assert (await client.post(path)).json() == str(Path("/tmp/two words"))
            assert (await client.post(path)).json() is None


async def test_windows_folder_picker_has_system_root_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import a13n_harness_ui.host_file_manager as manager

    run = AsyncMock(return_value=SimpleNamespace(returncode=0, stdout=b"C:/work"))
    monkeypatch.setattr(manager, "run_process", run)
    monkeypatch.setattr(manager, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.delenv("SystemRoot", raising=False)
    async with webui(tmp_path, [PUBLIC], share_computer=True) as (server, _):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server), base_url="http://localhost", headers=AUTH
        ) as client:
            response = await client.post("/api/host/files/pick-directory")
    assert response.status_code == 200 and response.json() == str(Path("C:/work"))
    assert run.await_args.args[0][0] == str(Path("C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"))

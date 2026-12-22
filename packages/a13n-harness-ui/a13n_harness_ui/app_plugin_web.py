"""WebUI-only App Plugin contribution contracts and process lifecycle."""

from __future__ import annotations

import base64
import hmac
import mimetypes
import re
import secrets
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, ExitStack, asynccontextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from importlib.resources import as_file, files
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict, Unpack, cast
from urllib.parse import quote

from a13n_logging import get_logger
from anyio import TASK_STATUS_IGNORED, CancelScope, Event, create_task_group, current_time, move_on_after, to_thread
from anyio.abc import TaskStatus
from fastapi import APIRouter, FastAPI, Request, WebSocket
from fastapi.routing import APIRoute, APIWebSocketRoute
from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter
from starlette.requests import HTTPConnection
from starlette.responses import FileResponse, Response
from starlette.routing import get_route_path
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from a13n_harness_ui.app_cards import AppCard, AppCardAnchor
from a13n_harness_ui.app_plugin_types import (
    BUILTIN_THEME_REFS,
    AppModelProfile,
    AppPluginDiagnostic,
    AppSurface,
    AppText,
    AppThemeAppearance,
)
from a13n_harness_ui.app_plugins import AppInstallation, load_app_reference
from a13n_harness_ui.errors import LivePresentationError, ThreadError
from a13n_harness_ui.inbox_models import InboxItem, InboxKind, InboxMessage, InboxTitle
from a13n_harness_ui.interactive_transport import authenticate_interactive
from a13n_harness_ui.live import LiveCursor, LiveEvent, SummaryCursor, SummaryInvalidation
from a13n_harness_ui.surfaces import (
    HostActivitySnapshot,
    ProjectSummary,
    RootControlResult,
    RootOperationView,
    RootRunReceipt,
    ThreadDetail,
    ThreadMetadataMutation,
    ThreadMetadataPatch,
    ThreadPage,
    ThreadSummary,
    TranscriptPage,
)
from a13n_harness_ui.thread_service import RootThreadDefaults

if TYPE_CHECKING:
    from anyio.abc import TaskGroup

    from a13n_harness_ui.app import HarnessUiApp

_COOKIE = "a13n_app_assets"
_COOKIE_PATH = "/api/app-plugins/"
_ASSET_ROUTE = re.compile(r"/api/app-plugins/[^/]+/assets/[^/]+/.+")
_ASSET_TTL = 86400
_ASSET_MEDIA_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".wasm": "application/wasm",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
}
_JSON = TypeAdapter(JsonValue)
_PEER_PATH: ContextVar[frozenset[str]] = ContextVar("a13n_app_peer", default=frozenset())


class AppThemeInventoryEntry(BaseModel):
    id: str
    label: AppText
    description: AppText | None = None
    appearance: AppThemeAppearance = "both"
    stylesheet_url: str
    preview: tuple[str, ...] = ()
    title: str | None = None
    logo_url: str | None = None
    favicon_url: str | None = None


class AppInventoryEntry(BaseModel):
    app_id: str
    name: str
    version: str
    enabled: bool
    harness_plugin: bool
    origin: str
    source: Literal["package", "local"]
    surfaces: tuple[AppSurface, ...] = ()
    native_attachments: int
    backend: Literal["starting", "ready", "degraded", "failed", "disabled", "absent"]
    entry_url: str | None = None
    styles: tuple[str, ...] = ()
    themes: tuple[AppThemeInventoryEntry, ...] = ()
    bridge: Literal[1] = 1
    model_profile: AppModelProfile | None = None


class AppInventory(BaseModel):
    apps: tuple[AppInventoryEntry, ...]
    surfaces: dict[str, str]
    diagnostics: tuple[AppPluginDiagnostic, ...]


class AppPeerResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "missing", "unavailable", "incompatible", "failed"]
    value: JsonValue = None


@dataclass(frozen=True, slots=True)
class AppExport:
    capability: str
    major_version: int
    handler: Callable[[JsonValue], Awaitable[JsonValue]]


class AppRouter(APIRouter):
    """Only route declarations are consumed; mount and lifecycle overrides are not."""


@dataclass(frozen=True, slots=True)
class AppBackend:
    router: AppRouter = field(default_factory=AppRouter)
    lifespan: Callable[[AppPluginContext], AbstractAsyncContextManager[None]] | None = None
    exports: tuple[AppExport, ...] = ()


@dataclass(slots=True)
class _App:
    installation: AppInstallation
    status: Literal["starting", "ready", "degraded", "failed", "disabled", "absent"] = "absent"
    handler: ASGIApp | None = None
    assets: Path | None = None
    entry_url: str | None = None
    styles: tuple[str, ...] = ()
    themes: tuple[AppThemeInventoryEntry, ...] = ()
    exports: dict[tuple[str, int], AppExport] = field(default_factory=dict)
    stop: Event = field(default_factory=Event)
    closed: Event = field(default_factory=Event)


class AppPeer:
    def __init__(self, runtime: AppWebRuntime, caller: _App) -> None:
        self._runtime = runtime
        self._caller = caller

    async def call(self, app_id: str, capability: str, major_version: int, payload: JsonValue) -> AppPeerResult:
        path = _PEER_PATH.get() | {self._caller.installation.definition.app_id}
        if app_id in path:
            return AppPeerResult(status="failed")
        if self._caller.handler is None:
            return AppPeerResult(status="unavailable")
        app = self._runtime.apps.get(app_id)
        if app is None:
            return AppPeerResult(status="missing")
        if app.handler is None:
            return AppPeerResult(status="unavailable")
        export = app.exports.get((capability, major_version))
        if export is None:
            status = "incompatible" if any(key == capability for key, _ in app.exports) else "missing"
            return AppPeerResult(status=status)
        token = _PEER_PATH.set(path | {app_id})
        try:
            request = _JSON.validate_json(_JSON.dump_json(payload))
            result = await export.handler(request)
            result = _JSON.validate_json(_JSON.dump_json(result))
            return AppPeerResult(status="ok", value=result)
        except Exception:
            get_logger(__name__).warning(
                "An App peer call failed.",
                extra={"app_id": app_id, "layer": "backend", "code": "peer_failed"},
                exc_info=True,
            )
            return AppPeerResult(status="failed")
        finally:
            _PEER_PATH.reset(token)


@dataclass(frozen=True, slots=True)
class AppEventReady:
    """An installed subscription and its first replay or live cursor."""

    cursor: SummaryCursor | LiveCursor


@dataclass(frozen=True, slots=True)
class AppEventGap:
    """Discard prior delivery assumptions and refetch the current host projection."""

    code: str


class AppEvents:
    def __init__(self, host: HarnessUiApp) -> None:
        self._host = host

    async def summary(
        self, *, after: SummaryCursor | None = None
    ) -> AsyncGenerator[SummaryInvalidation | AppEventReady | AppEventGap]:
        try:
            async with self._host.summary_events(after=after) as events:
                yield AppEventReady(events.cursor)
                async for event in events:
                    yield event
        except LivePresentationError as exc:
            yield AppEventGap(exc.code)

    async def detailed(
        self, root_thread_id: str, *, after: LiveCursor | None = None
    ) -> AsyncGenerator[LiveEvent | AppEventReady | AppEventGap]:
        thread = await self._host.get_thread(root_thread_id)
        if thread.thread.parent_thread_id is not None:
            raise ValueError("Detail subscriptions require a root Thread ID")
        try:
            async with self._host.live_events(root_thread_id=root_thread_id, after=after) as events:
                yield AppEventReady(events.cursor)
                async for event in events:
                    yield event
        except LivePresentationError as exc:
            yield AppEventGap(exc.code)


class _AppThreadPatch(TypedDict, total=False):
    title: str | None
    archived: bool
    hidden: bool


class AppPluginContext:
    """Owner-installed App access to the WebUI runtime and its typed helpers."""

    def __init__(self, runtime: AppWebRuntime, app: _App, tasks: TaskGroup) -> None:
        self._host = runtime.host
        self._runtime = runtime
        self._tasks = tasks
        self._app = app
        self.app_id = app.installation.definition.app_id
        self.data_root = self._host.data_root / "app-plugins" / self.app_id
        self.events = AppEvents(self._host)
        self.peer = AppPeer(runtime, app)

    @property
    def host(self) -> HarnessUiApp:
        return self._host

    @property
    def configuration(self) -> Mapping[str, JsonValue]:
        return self._app.installation.options.model_copy(deep=True).configuration

    def start_soon(self, task: Callable[[], Awaitable[None]]) -> None:
        async def supervise() -> None:
            token = _PEER_PATH.set(frozenset())
            try:
                await task()
            except Exception:
                self._runtime.background_failed(self._app)
            finally:
                _PEER_PATH.reset(token)

        self._tasks.start_soon(supervise)

    async def projects(self) -> tuple[ProjectSummary, ...]:
        return await self._host.projects()

    async def threads(self, *, project_id: str | None = None, cursor: str | None = None, limit: int = 20) -> ThreadPage:
        return await self._host.list_threads(project_id=project_id, cursor=cursor, limit=limit)

    async def thread(self, thread_id: str) -> ThreadDetail:
        return await self._host.get_thread(thread_id)

    async def ensure_thread(
        self, key: str, *, project_id: str | None = None, title: str | None = None, hidden: bool = True
    ) -> ThreadSummary:
        return await self._host.create_thread(
            defaults=RootThreadDefaults(project_id=project_id),
            title=title,
            app_id=self.app_id,
            app_key=key,
            hidden=hidden,
        )

    async def create_thread(
        self, *, project_id: str | None = None, title: str | None = None, hidden: bool | None = None
    ) -> ThreadSummary:
        defaults = RootThreadDefaults(project_id=project_id) if project_id is not None else None
        return await self._host.create_thread(
            defaults=defaults,
            title=title,
            app_id=self.app_id if hidden is not None else None,
            hidden=bool(hidden),
        )

    async def list_threads(
        self, *, include_hidden: bool = True, cursor: str | None = None, limit: int = 20
    ) -> ThreadPage:
        return await self._host.list_threads(
            app_id=self.app_id, include_hidden=include_hidden, include_archived=True, cursor=cursor, limit=limit
        )

    async def get_thread(self, thread_id: str) -> ThreadDetail:
        detail = await self._host.get_thread(thread_id)
        if detail.thread.app_id != self.app_id:
            raise ThreadError("This App Thread is unavailable.", code="thread_missing")
        return detail

    async def get_transcript(
        self,
        thread_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
        expected_continuation_id: str | None = None,
        turn_id: str | None = None,
    ) -> TranscriptPage:
        await self.get_thread(thread_id)
        return await self._host.get_thread_transcript(
            thread_id=thread_id,
            cursor=cursor,
            limit=limit,
            expected_continuation_id=expected_continuation_id,
            turn_id=turn_id,
        )

    async def update_thread(
        self, thread_id: str, *, expected_metadata_version: int, **changes: Unpack[_AppThreadPatch]
    ) -> ThreadSummary:
        await self.get_thread(thread_id)
        return await self._host.update_thread_metadata(
            thread_id=thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=expected_metadata_version, patch=ThreadMetadataPatch(**changes)
            ),
        )

    async def clear_context(self, thread_id: str, *, expected_continuation_id: str) -> ThreadDetail:
        await self.get_thread(thread_id)
        return await self._host.clear_thread_context(
            thread_id=thread_id, expected_continuation_id=expected_continuation_id
        )

    async def delete_thread(
        self, thread_id: str, *, expected_metadata_version: int, stop_active: bool = False
    ) -> tuple[str, ...]:
        await self.get_thread(thread_id)
        return await self._host.delete_thread(
            thread_id=thread_id, expected_version=expected_metadata_version, stop_active=stop_active
        )

    async def cancel(self, receipt_id: str) -> RootControlResult:
        operation = await self._host.get_root_operation(receipt_id)
        await self.get_thread(operation.receipt.thread_id)
        return await self._host.cancel_root_operation(receipt_id)

    async def activity(self) -> HostActivitySnapshot:
        return await self._host.host_activity()

    async def submit(self, thread_id: str, prompt: str) -> RootRunReceipt:
        detail = await self._host.get_thread(thread_id)
        if detail.thread.app_id not in (None, self.app_id):
            raise ThreadError("This App Thread is unavailable.", code="thread_missing")
        return await self._host.submit_thread(thread_id=thread_id, prompt=prompt, ingress="app")

    async def operation(self, receipt_id: str) -> RootOperationView:
        return await self._host.get_root_operation(receipt_id)

    async def post_inbox(self, thread_id: str, *, kind: InboxKind, title: str, message: str) -> InboxItem:
        thread = await self.thread(thread_id)
        if thread.thread.parent_thread_id is not None:
            raise ValueError("App Inbox items require a root Thread ID")
        return await self._host.inbox().post(
            thread_id=thread_id,
            tool_call_id=None,
            sender_app_id=self.app_id,
            kind=TypeAdapter(InboxKind).validate_python(kind),
            title=TypeAdapter(InboxTitle).validate_python(title),
            message=TypeAdapter(InboxMessage).validate_python(message),
        )

    async def emit_app_card(
        self,
        *,
        anchor: AppCardAnchor,
        key: str,
        kind: str,
        schema_version: int,
        payload: JsonValue,
    ) -> AppCard:
        card = AppCard.create(
            app_id=self.app_id, anchor=anchor, key=key, kind=kind, schema_version=schema_version, payload=payload
        )
        await self._host.emit_app_card(card)
        return card


class AppAssetSessions:
    """One listener's finite, expiring read-only browser asset authorizations."""

    def __init__(self) -> None:
        self._sessions: dict[str, float] = {}

    def admits(self, request: HTTPConnection) -> bool:
        return (
            request.scope.get("method") in {"GET", "HEAD"}
            and _ASSET_ROUTE.fullmatch(request.scope["path"]) is not None
            and self._sessions.get(request.cookies.get(_COOKIE, ""), 0.0) > time.monotonic()
        )

    def issue(self, request: Request, response: Response) -> None:
        now = time.monotonic()
        token = request.cookies.get(_COOKIE, "")
        remaining = self._sessions.get(token, now) - now
        if remaining >= _ASSET_TTL / 2:
            return
        if remaining <= 0:
            self._sessions = {key: deadline for key, deadline in self._sessions.items() if deadline > now}
            if len(self._sessions) >= 4096:
                del self._sessions[next(iter(self._sessions))]
            token = secrets.token_urlsafe(32)
        self._sessions[token] = now + _ASSET_TTL
        response.set_cookie(
            _COOKIE,
            token,
            path=_COOKIE_PATH,
            max_age=_ASSET_TTL,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )

    def clear(self, request: Request, response: Response) -> None:
        self._sessions.pop(request.cookies.get(_COOKIE, ""), None)
        response.delete_cookie(
            _COOKIE,
            path=_COOKIE_PATH,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )

    def revoke_all(self) -> None:
        self._sessions.clear()


def import_map_csp(exact_json: bytes) -> str:
    """For the exact UTF-8 bytes between the host's importmap script tags."""
    return "'sha256-" + base64.b64encode(sha256(exact_json).digest()).decode("ascii") + "'"


def _asset_path(root: Path, value: str) -> Path | None:
    if not value or "\\" in value or any(part in {"", ".", ".."} for part in value.split("/")):
        return None
    try:
        path = (root / value).resolve(strict=True)
        return path if path.is_relative_to(root) and path.is_file() else None
    except (OSError, RuntimeError, ValueError):
        return None


class AppWebRuntime:
    def __init__(self, host: HarnessUiApp, *, api_key: str | None, configuration_root: Path | None) -> None:
        self.host = host
        self._api_key = api_key
        self._configuration_root = configuration_root
        self.apps = {app_id: _App(app) for app_id, app in host.app_plugins.installations.items()}

    @asynccontextmanager
    async def open(self) -> AsyncIterator[AppWebRuntime]:
        with ExitStack() as assets:
            for app in self.apps.values():
                if not app.installation.options.enabled:
                    app.status = "disabled"
                    continue
                self._load_assets(app, assets)
            active = tuple(
                app
                for app in self.apps.values()
                if app.installation.options.enabled and app.installation.definition.web_ref is not None
            )
            async with create_task_group() as group:
                async with create_task_group() as starters:

                    async def start(app: _App) -> None:
                        await group.start(self._serve, app)

                    for app in active:
                        starters.start_soon(start, app)
                try:
                    yield self
                finally:
                    for app in active:
                        app.stop.set()
                    with move_on_after(10, shield=True):
                        for app in active:
                            await app.closed.wait()
                    group.cancel_scope.cancel()

    def _load_assets(self, app: _App, stack: ExitStack) -> None:
        installation = app.installation
        frontend = installation.definition.frontend
        if frontend is None:
            return
        try:
            override = installation.options.development_assets
            if override is not None:
                root = Path(override).expanduser()
                if not root.is_absolute() and self._configuration_root is not None:
                    root = self._configuration_root / root
                if not root.is_absolute():
                    raise ValueError("Relative development assets require a configuration root")
            elif frontend.package is not None:
                if Path(frontend.directory).is_absolute() or ".." in Path(frontend.directory).parts:
                    raise ValueError("The package asset directory must be package relative")
                root = stack.enter_context(as_file(files(frontend.package).joinpath(frontend.directory)))
            elif installation.manifest_root is not None:
                root = installation.manifest_root / frontend.directory
                if not root.resolve().is_relative_to(installation.manifest_root):
                    raise ValueError("Local assets must be inside the manifest directory")
            else:
                raise ValueError("Installed package assets require a package resource")
            root = root.resolve(strict=True)
            required_assets: list[str] = [*frontend.styles]
            if frontend.entry is not None:
                required_assets.append(frontend.entry)
            for theme in frontend.themes:
                required_assets.append(theme.stylesheet)
                if theme.logo is not None:
                    required_assets.append(theme.logo)
                if theme.favicon is not None:
                    required_assets.append(theme.favicon)
            if not root.is_dir() or any(_asset_path(root, item) is None for item in required_assets):
                raise ValueError("The App's frontend files are missing")
            app.assets = root
            prefix = f"{_COOKIE_PATH}{installation.definition.app_id}/assets/{installation.definition.version}/"
            app.entry_url = prefix + quote(frontend.entry, safe="/") if frontend.entry is not None else None
            app.styles = tuple(prefix + quote(item, safe="/") for item in frontend.styles)
            app.themes = tuple(
                AppThemeInventoryEntry(
                    id=theme.id,
                    label=theme.label,
                    description=theme.description,
                    appearance=theme.appearance,
                    stylesheet_url=prefix + quote(theme.stylesheet, safe="/"),
                    preview=theme.preview,
                    title=theme.title,
                    logo_url=prefix + quote(theme.logo, safe="/") if theme.logo is not None else None,
                    favicon_url=prefix + quote(theme.favicon, safe="/") if theme.favicon is not None else None,
                )
                for theme in frontend.themes
            )
        except Exception:
            self._diagnose(app, "frontend", "assets_invalid", "Cannot load the App's frontend assets.", exc_info=True)

    async def _serve(self, app: _App, *, task_status: TaskStatus[None] = TASK_STATUS_IGNORED) -> None:
        app.status = "starting"
        started = False
        phase = "backend_invalid"
        try:
            reference = app.installation.definition.web_ref
            assert reference is not None
            contribution = await to_thread.run_sync(load_app_reference, reference)
            async with create_task_group() as tasks:
                ctx = AppPluginContext(self, app, tasks)
                if callable(contribution):
                    contribution = cast(Callable[[AppPluginContext], object], contribution)(ctx)
                if not isinstance(contribution, AppBackend) or not isinstance(contribution.router, AppRouter):
                    raise TypeError("Expected an AppBackend with an AppRouter")
                if any(not isinstance(route, (APIRoute, APIWebSocketRoute)) for route in contribution.router.routes):
                    raise TypeError("AppRouter supports only HTTP and WebSocket endpoints")
                handler = FastAPI(
                    openapi_url=None,
                    docs_url=None,
                    redoc_url=None,
                    telemetry={"metrics": False, "tracing": False, "logs": False, "auto_configure": False},
                )
                handler.router.routes.extend(contribution.router.routes)
                app.exports = {(item.capability, item.major_version): item for item in contribution.exports}
                if len(app.exports) != len(contribution.exports) or any(
                    not name or major < 1 for name, major in app.exports
                ):
                    raise ValueError("Invalid or duplicate App peer export")
                await to_thread.run_sync(lambda: ctx.data_root.mkdir(parents=True, exist_ok=True))
                phase = "lifespan_failed"
                lifecycle = contribution.lifespan(ctx) if contribution.lifespan is not None else nullcontext()
                with CancelScope(deadline=current_time() + 10) as startup:
                    try:
                        async with lifecycle:
                            startup.deadline = float("inf")
                            app.handler = handler
                            if app.status == "starting":
                                app.status = "ready"
                            started = True
                            task_status.started()
                            phase = "teardown_failed"
                            try:
                                await app.stop.wait()
                            finally:
                                app.handler = None
                                app.status = "absent"
                    finally:
                        tasks.cancel_scope.cancel()
                if startup.cancel_called:
                    raise TimeoutError("App lifespan startup timed out")
        except Exception:
            app.status = "failed"
            self._diagnose(
                app,
                "backend",
                phase,
                "The App backend is unavailable. Inspect its implementation and restart WebUI.",
                exc_info=True,
            )
        finally:
            app.closed.set()
            if not started:
                task_status.started()

    def background_failed(self, app: _App) -> None:
        if app.status in {"starting", "ready"}:
            app.status = "degraded"
        self._diagnose(
            app,
            "backend",
            "background_failed",
            "A managed App task failed; the backend is still running.",
            exc_info=True,
        )

    def _diagnose(
        self,
        app: _App,
        layer: Literal["backend", "frontend", "surface"],
        code: str,
        message: str,
        *,
        exc_info: bool = False,
    ) -> None:
        self.host.app_plugins.diagnose(
            AppPluginDiagnostic(
                app_id=app.installation.definition.app_id,
                origin=app.installation.origin,
                layer=layer,
                code=code,
                message=message,
            ),
            exc_info=exc_info,
        )

    async def inventory(self) -> AppInventory:
        catalog = self.host.app_plugins
        current = await self.host.current_configuration()
        live_config = current.document.app_plugins if current is not None else catalog.configuration
        surfaces = {
            "home": "core",
            "notification_presenter": "core",
            "notification_urgent": live_config.surfaces.notification_urgent,
            "theme": "core",
        }
        extra_diagnostics: list[AppPluginDiagnostic] = []
        available_themes = (
            BUILTIN_THEME_REFS
            | {"system"}
            | {
                f"{app_id}:{theme.id}"
                for app_id, app in self.apps.items()
                if app.installation.options.enabled
                for theme in app.themes
            }
        )
        configured_theme = live_config.surfaces.theme
        if configured_theme in available_themes and configured_theme is not None:
            surfaces["theme"] = configured_theme
        elif configured_theme not in {None, "core"}:
            assert configured_theme is not None
            extra_diagnostics.append(
                AppPluginDiagnostic(
                    app_id=configured_theme.partition(":")[0],
                    origin="app_plugins.surfaces",
                    layer="surface",
                    code="theme_unavailable",
                    message="The configured default theme is unavailable; using core.",
                )
            )
        for surface in ("home", "notification_presenter"):
            configured = getattr(catalog.configuration.surfaces, surface)
            claimants = [
                app
                for app in self.apps.values()
                if app.entry_url is not None
                and app.installation.definition.frontend is not None
                and surface in app.installation.definition.frontend.surfaces
            ]
            ids = {app.installation.definition.app_id for app in claimants}
            if configured is None and len(ids) == 1:
                surfaces[surface] = next(iter(ids))
            elif configured in ids:
                surfaces[surface] = configured
            elif configured is None and len(ids) > 1:
                for app in claimants:
                    self._diagnose(app, "surface", f"{surface}_conflict", f"Multiple Apps claim {surface}; using core.")
            elif configured not in {None, "core"}:
                catalog.diagnose(
                    AppPluginDiagnostic(
                        app_id=configured,
                        origin="app_plugins.surfaces",
                        layer="surface",
                        code=f"{surface}_unavailable",
                        message=f"The configured App does not supply {surface}; using core.",
                    )
                )
        return AppInventory(
            apps=tuple(
                AppInventoryEntry(
                    app_id=app_id,
                    name=app.installation.definition.name,
                    version=app.installation.definition.version,
                    origin=app.installation.origin,
                    source="package" if app.installation.manifest_root is None else "local",
                    surfaces=(
                        app.installation.definition.frontend.surfaces
                        if app.installation.options.enabled and app.installation.definition.frontend is not None
                        else ()
                    ),
                    enabled=app.installation.options.enabled,
                    harness_plugin=app.installation.options.harness_plugin,
                    native_attachments=sum(item.app is app.installation for item in catalog.attachments.values()),
                    backend=app.status,
                    model_profile=app.installation.definition.model_profile,
                    entry_url=app.entry_url,
                    styles=app.styles,
                    themes=app.themes,
                )
                for app_id, app in self.apps.items()
            ),
            surfaces=surfaces,
            diagnostics=(*catalog.diagnostics, *extra_diagnostics),
        )

    def asset(self, app_id: str, version: str, filename: str) -> Response:
        app = self.apps.get(app_id)
        if app is None or app.assets is None or version != app.installation.definition.version:
            return Response(status_code=404)
        path = _asset_path(app.assets, filename)
        if path is None:
            return Response(status_code=404)
        mime = _ASSET_MEDIA_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path)[0]
        return FileResponse(
            path,
            media_type=mime or "application/octet-stream",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def dispatch(self, scope: Scope, receive: Receive, send: Send) -> None:
        connection = HTTPConnection(scope)
        path = get_route_path(scope).lstrip("/")
        app_id, separator, _ = path.partition("/")
        app = self.apps.get(app_id)
        selected = app.handler if app is not None and separator else None
        root_path = f"{scope.get('root_path', '')}/{app_id}"
        routed_scope = {**scope, "root_path": root_path, "app_root_path": root_path}
        routed_scope.pop("router", None)
        if scope["type"] == "websocket":
            socket = WebSocket(scope, receive=receive, send=send)
            if not await authenticate_interactive(socket, self._api_key):
                return
            # Resolve readiness again after the authentication frame. The first frame can take time.
            selected = app.handler if app is not None and separator else None
            if selected is None:
                await socket.close(code=4404, reason="App not available")
                return
            pending_connect = True

            async def admitted_receive() -> Message:
                nonlocal pending_connect
                if pending_connect:
                    pending_connect = False
                    return {"type": "websocket.connect"}
                return await receive()

            async def admitted_send(message: Message) -> None:
                if message["type"] != "websocket.accept":
                    await send(message)

            await selected(routed_scope, admitted_receive, admitted_send)
            return
        if self._api_key is not None and not hmac.compare_digest(
            connection.headers.get("authorization", "").encode(), f"Bearer {self._api_key}".encode()
        ):
            await Response(status_code=401)(scope, receive, send)
        elif selected is None:
            await Response(status_code=404)(scope, receive, send)
        else:
            await selected(routed_scope, receive, send)

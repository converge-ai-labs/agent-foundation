"""Organization App policy and HTTP admission before any App dependency executes."""

from collections.abc import Callable, Coroutine, Mapping
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import (
    BUILTIN_THEME_REFS,
    ORG_THEME_SETTING_KEY,
    AppCatalog,
    AppPolicy,
    ThemeAppearance,
    ThemeText,
)
from a13n_service.infra.audit import record
from a13n_service.infra.db import lock, short_session
from a13n_service.infra.errors import ServiceError, invalid
from a13n_service.infra.http import IfMatch, etag_responses, require_match, tagged
from a13n_service.providers.registry import ProviderTypeRef
from a13n_service.tenancy.access import OrganizationPath, administering, resolve_organization, workspace_scope
from a13n_service.tenancy.authorize import Principal, Scope, allowed_verbs, authorize
from a13n_service.tenancy.requests import (
    Actor,
    CurrentRuntime,
    current_credential,
    current_workspace,
    limit_app_webhook,
)
from a13n_service.tenancy.tables import OrganizationRow


class ThemeView(BaseModel):
    id: str
    label: ThemeText
    description: ThemeText | None = None
    appearance: ThemeAppearance = "both"
    stylesheet_url: str
    preview: list[str] = Field(default_factory=list)
    title: str | None = None
    logo_url: str | None = None
    favicon_url: str | None = None


class FrontendView(BaseModel):
    bridge: int
    entry: str | None = None
    styles: list[str]
    themes: list[ThemeView] = Field(default_factory=list)


class AppView(BaseModel):
    app_id: str
    name: str
    distribution: str
    version: str
    enabled: bool
    factory_keys: list[str]
    provider_types: list[ProviderTypeRef]
    frontend: FrontendView | None


class AppPlugins(BaseModel):
    # The policy's precondition is the ordinary organization ETag.
    id: str
    version: int
    permissions: list[str]
    default_theme: str | None = None
    items: list[AppView]


class AppUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class AppThemeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_theme: str | MISSING | None = MISSING


def policy(settings: Mapping[str, JsonValue]) -> AppPolicy:
    return AppPolicy.model_validate(settings.get("app_plugins", {}))


def _available_themes(enabled: set[str], catalog: AppCatalog) -> set[str]:
    return (
        set(BUILTIN_THEME_REFS)
        | {"system"}
        | {
            f"{app.app_id}:{theme.id}"
            for app in catalog.apps
            if app.app_id in enabled and app.frontend is not None
            for theme in app.frontend.themes
        }
    )


def _stored_default_theme(settings: Mapping[str, JsonValue]) -> str | None:
    value = settings.get(ORG_THEME_SETTING_KEY)
    return value if isinstance(value, str) else None


def view(row: OrganizationRow, actor: Principal, catalog: AppCatalog) -> AppPlugins:
    selected = policy(row.settings)
    enabled_set = set(selected.enabled)
    stored_theme = _stored_default_theme(row.settings)
    default_theme = stored_theme if stored_theme in _available_themes(enabled_set, catalog) else None
    return AppPlugins(
        id=row.id,
        version=row.version,
        permissions=sorted(allowed_verbs(actor, Scope(row.id))),
        default_theme=default_theme,
        items=[
            AppView(
                app_id=app.app_id,
                name=app.name,
                distribution=app.distribution,
                version=app.version,
                enabled=app.app_id in enabled_set,
                factory_keys=sorted(app.factory_keys),
                provider_types=list(app.provider_types),
                frontend=FrontendView(
                    bridge=app.frontend.bridge,
                    entry=app.asset_url(app.frontend.entry) if app.frontend.entry is not None else None,
                    styles=[app.asset_url(path) for path in app.frontend.styles],
                    themes=[
                        ThemeView(
                            id=theme.id,
                            label=theme.label,
                            description=theme.description,
                            appearance=theme.appearance,
                            stylesheet_url=app.asset_url(theme.stylesheet),
                            preview=list(theme.preview),
                            title=theme.title,
                            logo_url=app.asset_url(theme.logo) if theme.logo is not None else None,
                            favicon_url=app.asset_url(theme.favicon) if theme.favicon is not None else None,
                        )
                        for theme in app.frontend.themes
                    ],
                )
                if app.app_id in enabled_set and app.frontend is not None
                else None,
            )
            for app in catalog.apps
        ],
    )


async def readable(session: AsyncSession, actor: Principal, organization_id: str) -> OrganizationRow:
    row = await resolve_organization(session, actor, organization_id)
    authorize(actor, Scope(row.id), "read")
    return row


async def update(
    runtime: CurrentRuntime, actor: Principal, organization_id: str, app_id: str, enabled: bool, if_match: str | None
) -> AppPlugins:
    action = "app_plugin.update"
    async with administering(
        runtime.storage, runtime.access, actor, OrganizationPath(organization_id), action=action
    ) as (
        session,
        scope,
    ):
        row = await lock(session, OrganizationRow, scope.organization_id)
        assert row is not None
        require_match(if_match, row.id, row.version)
        current = policy(row.settings)
        selected = set(current.enabled)
        if enabled or app_id not in selected:
            runtime.apps.require(app_id)
        if (app_id in selected) != enabled:
            if enabled:
                selected.add(app_id)
            else:
                selected.discard(app_id)
            next_settings = {
                **row.settings,
                "app_plugins": AppPolicy(enabled=tuple(sorted(selected))).model_dump(mode="json"),
            }
            if not enabled:
                stored_theme = _stored_default_theme(row.settings)
                if stored_theme is not None and stored_theme.startswith(f"{app_id}:"):
                    next_settings.pop(ORG_THEME_SETTING_KEY, None)
            row.settings = next_settings
            await session.flush()
            record(
                session,
                scope,
                actor_id=actor.id,
                action=action,
                target_kind="app_plugin",
                target_id=app_id,
                details={"enabled": enabled},
            )
        return view(row, actor, runtime.apps)


async def update_default_theme(
    runtime: CurrentRuntime, actor: Principal, organization_id: str, body: AppThemeUpdate, if_match: str | None
) -> AppPlugins:
    action = "app_plugin.theme.update"
    async with administering(
        runtime.storage, runtime.access, actor, OrganizationPath(organization_id), action=action
    ) as (
        session,
        scope,
    ):
        row = await lock(session, OrganizationRow, scope.organization_id)
        assert row is not None
        require_match(if_match, row.id, row.version)
        if body.default_theme is MISSING:
            return view(row, actor, runtime.apps)
        normalized = None if body.default_theme in (None, "", "core") else body.default_theme
        current = policy(row.settings)
        if normalized is not None and normalized not in _available_themes(set(current.enabled), runtime.apps):
            raise invalid("default_theme", "The requested default theme is not available for this organization")
        previous = _stored_default_theme(row.settings)
        if previous != normalized:
            next_settings = dict(row.settings)
            if normalized is None:
                next_settings.pop(ORG_THEME_SETTING_KEY, None)
            else:
                next_settings[ORG_THEME_SETTING_KEY] = normalized
            row.settings = next_settings
            await session.flush()
            record(
                session,
                scope,
                actor_id=actor.id,
                action=action,
                target_kind="organization",
                target_id=row.id,
                details={"default_theme": normalized},
            )
        return view(row, actor, runtime.apps)


router = APIRouter(prefix="/api/v1/organizations", tags=["app-plugins"])


@router.get("/{organization_id}/app-plugins", response_model=AppPlugins, responses=etag_responses())
async def list_app_plugins(
    organization_id: str, response: Response, actor: Actor, runtime: CurrentRuntime
) -> AppPlugins:
    """Organization administration is intentionally outside the MCP management surface."""
    async with short_session(runtime.storage) as session:
        result = view(await readable(session, actor, organization_id), actor, runtime.apps)
    return tagged(response, result)


@router.patch("/{organization_id}/app-plugins", response_model=AppPlugins, responses=etag_responses())
async def update_app_plugin_defaults(
    organization_id: str,
    body: AppThemeUpdate,
    response: Response,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> AppPlugins:
    """Update organization-level App plugin preferences (default Console theme); outside MCP."""
    return tagged(response, await update_default_theme(runtime, actor, organization_id, body, if_match))


@router.put("/{organization_id}/app-plugins/{app_id}", response_model=AppPlugins, responses=etag_responses())
async def update_app_plugin(
    organization_id: str,
    app_id: str,
    body: AppUpdate,
    response: Response,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> AppPlugins:
    return tagged(response, await update(runtime, actor, organization_id, app_id, body.enabled, if_match))


class AppRoute(APIRoute):
    """Owner-closed route classes survive FastAPI include/compilation. The gate wraps dependency resolution."""

    app_plugin_id: str

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()
        app_id = self.app_plugin_id

        async def guarded(request: Request) -> Response:
            runtime = request.app.state.runtime
            runtime.apps.require(app_id)
            credential = await current_credential(request, runtime)
            workspace_id = await current_workspace(credential.principal, request.headers.get("X-Workspace-ID"))
            async with short_session(runtime.storage) as session:
                scope = await workspace_scope(session, credential.principal, workspace_id, "read")
                organization = await session.get_one(OrganizationRow, scope.organization_id)
                enabled = app_id in policy(organization.settings).enabled
            if not enabled:
                raise ServiceError("disabled", "App plugin is disabled for this organization", {"app_id": app_id})
            return await handler(request)

        return guarded


def app_router(app_id: str) -> APIRouter:
    """Declare business endpoints below a literal App namespace; the installed catalog verifies ownership."""

    class OwnedRoute(AppRoute):
        app_plugin_id = app_id

    return APIRouter(
        prefix=f"/api/v1/apps/{app_id}",
        route_class=OwnedRoute,
        tags=[f"app:{app_id}"],
        dependencies=[Depends(current_credential)],
    )


class AppWebhookRoute(APIRoute):
    """Unauthenticated third-party webhook route owned by one installed App.

    The host verifies App installation and applies per-client-address rate limiting; the App handler
    verifies third-party signatures, resolves tenant scope, and checks organization enablement.
    """

    app_plugin_id: str

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()
        app_id = self.app_plugin_id

        async def guarded(request: Request) -> Response:
            runtime = request.app.state.runtime
            runtime.apps.require(app_id)
            await limit_app_webhook(request, runtime, app_id)
            response = await handler(request)
            response.headers.setdefault("Cache-Control", "no-store")
            return response

        return guarded


def app_webhook_router(app_id: str) -> APIRouter:
    """Declare third-party webhook endpoints below a literal App webhook namespace."""

    class OwnedWebhookRoute(AppWebhookRoute):
        app_plugin_id = app_id

    return APIRouter(
        prefix=f"/api/v1/app-webhooks/{app_id}",
        route_class=OwnedWebhookRoute,
        tags=[f"app-webhook:{app_id}"],
    )

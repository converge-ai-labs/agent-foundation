"""Assembly: one application per process role, built from one distribution.

`all` serves the API and the bundled Console, runs control sweeps and executes runs; `control` omits execution;
`worker` executes runs only and never migrates.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from functools import partial
from importlib.metadata import version
from pathlib import Path
from typing import Any, get_args

from a13n_harness import HarnessTraceContent
from a13n_harness.plugin_factories import build_harness_plugin_factory_catalog
from a13n_harness.providers.environment.modal.pool import TransportPool
from anyio.to_thread import run_sync
from fastapi import FastAPI, Request
from fastapi.dependencies.models import Dependant
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute, APIRouter
from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from sqlalchemy import text
from starlette.routing import get_route_path
from starlette.types import ASGIApp, Receive, Scope, Send

from a13n_service.api_access import CredentialAccess, connector_callback
from a13n_service.app_definitions import InstalledApp, app_databases, discover_apps
from a13n_service.app_plugin_runtime import (
    app_environment_events,
    app_routers,
    app_run_seals,
    app_sweeps,
    app_webhook_routers,
    open_assets,
)
from a13n_service.app_plugin_runtime import router as app_assets_router
from a13n_service.app_plugins import AppCatalog
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra.crypto import FILE_KEY_ID, KeyRing, file_key
from a13n_service.infra.db import Storage, short_session
from a13n_service.infra.http import (
    DEVICE_CREDENTIAL_HEADER,
    LOGIN_SESSION_ONLY_KEY,
    document_errors,
    document_operation_metadata,
    install_error_envelope,
)
from a13n_service.infra.ingress import BodyLimit
from a13n_service.infra.objects.interface import ObjectStore
from a13n_service.infra.objects.local import LocalObjects
from a13n_service.infra.objects.s3 import open_s3
from a13n_service.infra.openapi_precision import preserve_integer_schema_bounds
from a13n_service.infra.sweeps import require_unique, run_sweeps
from a13n_service.infra.tasks import Tasks
from a13n_service.infra.telemetry import open_instrumentation
from a13n_service.mcp import WorkspaceKey, build_mcp, build_platform_mcp
from a13n_service.migrations import apps as app_migrations
from a13n_service.migrations.run_objects import require_current
from a13n_service.migrations.runner import heads, upgrade
from a13n_service.platform_artifact import validate_artifact_catalog
from a13n_service.providers.environments import offered
from a13n_service.providers.metrics import Queries
from a13n_service.providers.registry import ProviderTypeRef, Registry
from a13n_service.providers.secret_stores.definition import SecretStoreRegistry
from a13n_service.provisioning.service import Initializer
from a13n_service.resources.models.catalog import ModelsDevCatalog, catalog_channels, run_official_catalog
from a13n_service.resources.secret_stores.backends import SecretStores
from a13n_service.resources.secret_stores.resolver import SecretResolver
from a13n_service.runs.environments.clients.routing import Routing
from a13n_service.runs.environments.clients.tables import ClientSettingsRow
from a13n_service.runs.environments.egress.synchronization import Synchronizer as CredentialSynchronizer
from a13n_service.runs.environments.egress.tables import SessionCredentialRow
from a13n_service.runs.environments.monitoring.proxy import Proxy
from a13n_service.runs.environments.monitoring.pull import run as run_collector
from a13n_service.runs.execute import execute
from a13n_service.runs.platform_files import open_platform_files
from a13n_service.runs.platform_tokens import RunAuthenticator
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.stream import SessionHub
from a13n_service.runs.thread_stream import ThreadHub
from a13n_service.runs.worker import Worker
from a13n_service.settings import Database, Encryption, Objects, ProcessRole, Settings, load_settings
from a13n_service.tenancy.app_plugins import AppWebhookRoute
from a13n_service.tenancy.app_plugins import router as app_policy_router
from a13n_service.tenancy.authenticate import COOKIE_NAME, CSRF_HEADER, HTTP_COOKIE_NAME, SAFE_METHODS
from a13n_service.tenancy.requests import current_credential
from a13n_service.update_notices import UpdateChecker

# The Console's production build, placed here for packaging; absent in a source checkout, where the Console
# development server serves it instead.
CONSOLE = Path(__file__).parent / "static"

EXEMPT_ROUTES = frozenset(
    {
        ("GET", "/healthz"),
        ("GET", "/readyz"),
        ("GET", "/api/v1/openapi.json"),
        ("GET", "/api/v1/docs"),
        ("GET", "/api/v1/docs/oauth2-redirect"),
    }
)


# How the local authenticator's credentials appear in the HTTP contract.
SECURITY_SCHEMES = {
    "apiKey": {"type": "http", "scheme": "bearer", "description": "A workspace API key (`a13n_...`)"},
    "loginSession": {
        "type": "apiKey",
        "in": "cookie",
        "name": COOKIE_NAME,
        "description": f"A browser login session; `{HTTP_COOKIE_NAME}` when the public URL is plain HTTP",
    },
    "csrf": {
        "type": "apiKey",
        "in": "header",
        "name": CSRF_HEADER,
        "description": "The login session's CSRF token, sent with it on every unsafe method",
    },
}


def _dependency_calls(dependant: Dependant) -> Iterator[Callable[..., Any] | None]:
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from _dependency_calls(dependency)


def operation_id(route: APIRoute) -> str:
    """The route name: one short name for the operation and its MCP tool."""
    return route.name


def contract(app: FastAPI, *, locally_authenticated: Sequence[APIRouter]) -> dict[str, Any]:
    """The HTTP contract: FastAPI's document, with failures as the Service sends them, and how each authenticated
    operation of `locally_authenticated` (the routers the local authenticator protects) proves its caller."""
    if app.openapi_schema is not None:
        return app.openapi_schema
    document = FastAPI.openapi(app)  # FastAPI's own document, which it caches; completed in place
    try:
        preserve_integer_schema_bounds(app, document)
    except Exception:
        # FastAPI cached the intermediate document before bounds were restored.
        app.openapi_schema = None
        raise
    ids = [operation["operationId"] for operations in document["paths"].values() for operation in operations.values()]
    if duplicates := sorted({name for name in ids if ids.count(name) > 1}):
        raise ValueError(f"Operation names must be unique: {', '.join(duplicates)}")
    document_errors(document)
    document_operation_metadata(document)
    schemes = document.setdefault("components", {}).setdefault("securitySchemes", {})
    if locally_authenticated:
        schemes.update(SECURITY_SCHEMES)
    login_only = set()
    for operations in document["paths"].values():
        for operation in operations.values():
            if operation.pop(LOGIN_SESSION_ONLY_KEY, False):
                login_only.add(operation["operationId"])
            if any("deviceCredential" in requirement for requirement in operation.get("security", ())):
                schemes["deviceCredential"] = {
                    "type": "apiKey",
                    "in": "header",
                    "name": DEVICE_CREDENTIAL_HEADER,
                    "description": "A native device credential, sent as `Bearer <token>` over HTTPS.",
                }
    if not schemes:
        document["components"].pop("securitySchemes")
    for router in locally_authenticated:
        for route in router.routes:
            if (
                not isinstance(route, APIRoute)
                or isinstance(route, AppWebhookRoute)
                or not route.include_in_schema
                or current_credential not in _dependency_calls(route.dependant)
            ):
                continue
            for method in route.methods or ():
                session = {"loginSession": []} if method in SAFE_METHODS else {"loginSession": [], "csrf": []}
                operation = document["paths"][route.path_format][method.lower()]
                operation["security"] = (
                    [session] if operation["operationId"] in login_only else [{"apiKey": []}, session]
                )
    return document


async def check_schema(storage: Storage, expected: tuple[str, ...]) -> None:
    async with short_session(storage) as session:
        actual = tuple(
            (await session.execute(text("SELECT version_num FROM alembic_version ORDER BY version_num"))).scalars()
        )
    if actual != tuple(sorted(expected)) or not expected:
        raise RuntimeError("Database schema is incompatible; run a13n-service migrate")


async def open_objects(stack: AsyncExitStack, config: Objects) -> ObjectStore:
    if config.backend == "local":
        return LocalObjects(config.root, max_bytes=config.max_bytes, timeout=config.timeout)
    assert config.bucket is not None
    return await stack.enter_async_context(
        open_s3(
            bucket=config.bucket,
            prefix=config.prefix,
            region=config.region,
            endpoint_url=config.endpoint_url,
            addressing_style=config.effective_addressing_style,
            access_key_id=config.access_key_id.get_secret_value() if config.access_key_id else None,
            secret_access_key=config.secret_access_key.get_secret_value() if config.secret_access_key else None,
            max_bytes=config.max_bytes,
            timeout=config.timeout,
            max_pool_connections=config.max_pool_connections,
        )
    )


def open_storage(config: Database) -> Storage:
    """The process's database pool; the caller closes it."""
    return Storage(
        config.url.get_secret_value(),
        pool_size=config.pool_size,
        connect_timeout=config.connect_timeout,
        statement_timeout=config.statement_timeout,
    )


async def open_runtime(
    stack: AsyncExitStack,
    distribution: Distribution,
    config: Settings,
    *,
    executes: bool,
    maintains: bool = True,
    apps: tuple[InstalledApp, ...] = (),
    app_heads: dict[str, tuple[str, ...]] | None = None,
    registry: Registry | None = None,
) -> Runtime:
    from a13n_service.runs.search import initialize

    if registry is None:
        apps = tuple(app.bind_settings(config) for app in apps)
        registry = _app_registry(distribution, config, apps)
    catalog = AppCatalog(tuple(app.manifest for app in apps))
    platform_definitions = tuple(tool for contribute in distribution.platform_tools for tool in contribute())
    validate_artifact_catalog(platform_definitions)
    if executes:
        await asyncio.to_thread(initialize)
    storage = open_storage(config.database)
    stack.push_async_callback(storage.close)
    supervisor_storage = None
    if executes:
        supervisor_storage = open_storage(config.database.model_copy(update={"pool_size": 2}))
        stack.push_async_callback(supervisor_storage.close)
    databases = app_databases(apps)
    if databases:
        async with asyncio.timeout(config.server.readiness_timeout):
            await check_schema(storage, heads(distribution))
            await app_migrations.require_current(storage, databases, expected=app_heads)
    redis = Redis.from_url(
        config.redis.url.get_secret_value(),
        socket_timeout=config.redis.timeout,
        socket_connect_timeout=config.redis.timeout,
        decode_responses=True,
    )
    stack.push_async_callback(redis.aclose)
    from a13n_service.runs.realtime_transport import Bridge

    realtime_redis = Redis.from_pool(
        BlockingConnectionPool.from_url(
            config.redis.url.get_secret_value(),
            max_connections=128,
            timeout=config.redis.timeout,
            decode_responses=False,
            socket_timeout=config.redis.timeout,
            socket_connect_timeout=config.redis.timeout,
            retry=Retry(NoBackoff(), 0),
        )
    )
    stack.push_async_callback(realtime_redis.aclose)
    bridge = Bridge(realtime_redis)
    stack.push_async_callback(bridge.close)
    client_routing = Routing(config.redis, config.client_environments)
    stack.push_async_callback(client_routing.close)
    telemetry = config.telemetry
    traces = telemetry.trace_config(config.providers.endpoint_policy)
    instrumentation = await stack.enter_async_context(
        open_instrumentation(
            traces if executes else None,
            metered=telemetry.metrics_port is not None,
            content=HarnessTraceContent(telemetry.trace_content),
            environment=telemetry.trace_environment,
            release=telemetry.trace_release,
        )
    )
    platform_files = await stack.enter_async_context(open_platform_files(registry, config))
    objects = await open_objects(stack, config.objects)
    cleanup_objects = None
    if maintains and config.objects.backend == "s3":
        cleanup_objects = await open_objects(
            stack,
            config.objects.model_copy(update={"max_pool_connections": config.objects.cleanup_max_pool_connections}),
        )
    modal_transports = TransportPool()
    modal_transports.start()
    stack.push_async_callback(modal_transports.close)
    tasks = Tasks()
    # App resources outlive task drain, including each in-flight callback's final cleanup.
    app_resources = await stack.enter_async_context(AsyncExitStack())
    # HTTP connection drain stays bounded by server.shutdown_timeout. Lifespan cleanup must also allow
    # the worker's natural-completion and finalization windows before closing its shared clients.
    shutdown_seconds = config.server.shutdown_timeout
    if executes:
        shutdown_seconds += (
            config.worker.drain_seconds
            + config.tool_executions.shutdown_grace_seconds
            + config.tool_executions.finalization_seconds
        )
    metrics_queries = Queries(
        concurrency=config.monitoring.query_concurrency,
        timeout=config.monitoring.query_seconds,
        max_bytes=config.monitoring.query_bytes,
    )
    stack.push_async_callback(metrics_queries.close)
    keys = _key_ring(config.encryption)
    secret_stores = SecretStores(SecretStoreRegistry.from_factories(distribution.secret_stores), config.secrets)
    secret_resolver = SecretResolver(keys, config.secrets.burst_cache_seconds, config.secrets.operation_seconds)
    stack.push_async_callback(secret_resolver.aclose)
    stack.push_async_callback(tasks.close, timeout=shutdown_seconds)
    access = distribution.access()
    runtime = Runtime(
        secret_stores=secret_stores,
        secret_resolver=secret_resolver,
        storage=storage,
        supervisor_storage=supervisor_storage,
        objects=objects,
        cleanup_objects=cleanup_objects,
        tasks=tasks,
        redis=redis,
        client_routing=client_routing,
        keys=keys,
        settings=config,
        registry=registry,
        platform_mounts=platform_files.mounts,
        platform_writes={tool.name: tool for tool in platform_definitions if tool.effect == "write"},
        builtin_skills=platform_files.skills,
        modal_transports=modal_transports,
        metrics_queries=metrics_queries,
        access=replace(access, authenticator=RunAuthenticator(access.authenticator)),
        plugins=build_harness_plugin_factory_catalog(
            plugin_keys=tuple(dict.fromkeys((*config.plugins.keys, *catalog.factory_keys)))
        ),
        apps=catalog,
        environment_hooks=tuple((app.app_id, hook) for app in apps for hook in app.definition.environment_hooks),
        environment_run_hooks=tuple(
            (app.app_id, hook) for app in apps for hook in app.definition.environment_run_hooks
        ),
        has_environment_subscribers=any(app.definition.environment_events for app in apps),
        admission=distribution.admission,
        instrumentation=instrumentation,
        # Backends hold no connection between queries, so the query side needs no lifecycle.
        traces=traces,
        realtime_bridge=bridge,
    )
    runtime = replace(runtime, metrics_proxy=Proxy(runtime))
    for app in apps:
        if app.definition.startup is not None:
            await app.definition.startup(runtime, app_resources)
    return runtime


def _key_ring(encryption: Encryption) -> KeyRing:
    if encryption.key_file is None:
        return KeyRing(active_key_id=encryption.active_key_id, keys=encryption.keys)
    return KeyRing(active_key_id=FILE_KEY_ID, keys={FILE_KEY_ID: file_key(encryption.key_file)})


def _app_registry(distribution: Distribution, config: Settings, apps: tuple[InstalledApp, ...]) -> Registry:
    if any(app.providers for app in apps):
        return _registry(distribution, config, apps=apps)
    return _registry(distribution, config)


def _registry(distribution: Distribution, config: Settings, *, apps: tuple[InstalledApp, ...] = ()) -> Registry:
    from a13n_service.providers.browser.builtins import builtins

    environments = config.environments
    reserved = ()
    if apps:
        reserved = (
            ProviderTypeRef(kind="connector", type="mcp"),
            *(
                ProviderTypeRef.of(definition)
                for definition in (
                    *OSS.providers,
                    *distribution.providers,
                    *builtins(config.browsers, config.providers.response_bytes, include_unconfigured=True),
                )
            ),
        )
    return Registry.of(
        offered(
            (*distribution.providers, *builtins(config.browsers, config.providers.response_bytes)),
            allow_local=config.provisioning.local.enabled,
            docker_host=environments.docker_host,
            docker_mount_roots=environments.docker_mount_roots,
            kubernetes_clusters=environments.kubernetes_clusters,
        ),
        auto_prompt_cache=config.providers.auto_prompt_cache.policy(),
        app_providers=((app.app_id, definition) for app in apps for definition in app.providers),
        reserved=reserved,
    )


def console_fallback(root: Path, otherwise: ASGIApp) -> ASGIApp:
    """Answers what no route matched from the Console build at `root`: content-hashed assets cached for good, and
    any other browser path the uncached index, since the Console routes in the browser. API paths and other methods
    get `otherwise`, the router's own not-found answer, so the API behaves the same with or without a Console."""
    assets = (root / "assets").resolve()

    async def fallback(scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope["path"]
        answer = otherwise
        if scope["type"] == "http" and scope["method"] in {"GET", "HEAD"}:
            if path.startswith("/assets/"):
                asset = (root / path.removeprefix("/")).resolve()
                if asset.is_relative_to(assets) and asset.is_file():
                    answer = FileResponse(asset, headers={"Cache-Control": "public, max-age=31536000, immutable"})
            elif path != "/api" and not path.startswith("/api/"):
                answer = FileResponse(root / "index.html", headers={"Cache-Control": "no-store"})
        await answer(scope, receive, send)

    return fallback


def compose_apps(distribution: Distribution, apps: tuple[InstalledApp, ...]) -> Distribution:
    """Validate and project App registrations into existing assembly facilities, without runtime I/O."""
    AppCatalog(tuple(app.manifest for app in apps))
    app_databases(apps)
    for installed in apps:
        distribution = distribution.extend(Distribution(name=distribution.name, settings=installed.definition.settings))
    return replace(
        distribution,
        routers=(
            *distribution.routers,
            app_policy_router,
            app_assets_router,
            *app_routers(apps),
            *app_webhook_routers(apps),
        ),
    )


def build_app(
    distribution: Distribution = OSS,
    *,
    role: ProcessRole = "all",
    settings: Settings | None = None,
    console: Path = CONSOLE,
    dev_app: str | None = None,
    dev_assets: Path | None = None,
    apps: tuple[InstalledApp, ...] | None = None,
) -> FastAPI:
    apps = discover_apps() if apps is None else apps
    distribution = compose_apps(distribution, apps)
    config = settings or load_settings(extensions=distribution.settings)
    if role not in get_args(ProcessRole):
        raise ValueError(f"Unknown process role: {role}")
    # Invalid providers or roles fail here, before anything is served.
    apps = tuple(app.bind_settings(config) for app in apps)
    registry = _app_registry(distribution, config, apps)
    access = distribution.access()
    oidc = config.auth.oidc
    policies = [
        oidc.defaults,
        *(grant for provider in oidc.providers.values() for grant in (provider.defaults or [], provider.role_rules)),
    ]
    for policy in policies:
        for grant in policy:
            if grant.role not in access.roles:
                raise ValueError(f"OIDC grant uses unregistered role {grant.role!r}")
    expected = heads(distribution)
    databases = app_databases(apps)
    app_heads = {database.app_id: app_migrations.heads(database) for database in databases}
    serves_api, executes = role != "worker", role != "control"
    service_version = version("a13n-service")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        if role != "worker" and config.database.auto_migrate:
            await run_sync(partial(upgrade, config.database, distribution))
            if config.database.auto_migrate_apps:
                for database in databases:
                    await run_sync(partial(app_migrations.upgrade, config.database, distribution, database))
        async with AsyncExitStack() as stack:
            runtime = await open_runtime(
                stack,
                distribution,
                config,
                executes=executes,
                maintains=serves_api,
                apps=apps,
                app_heads=app_heads,
                registry=registry,
            )
            app.state.app_assets = (
                await asyncio.to_thread(open_assets, stack, runtime.apps, dev_app, dev_assets) if serves_api else {}
            )
            app.state.dev_app = dev_app
            app.state.runtime = runtime
            app.state.started = False
            app.state.background = runtime.tasks.services
            try:
                async with asyncio.timeout(config.server.readiness_timeout):
                    await check_schema(runtime.storage, expected)
                    await require_current(runtime.storage)
                if role == "all":
                    initializer = Initializer(
                        runtime.storage,
                        runtime.registry,
                        runtime.keys,
                        runtime.tasks,
                        config.provisioning,
                        runtime.endpoint_policy,
                    )
                    runtime = replace(runtime, workspace_created=initializer)
                    app.state.runtime = runtime
                    await initializer.existing()
                runtime.tasks.start(run_official_catalog(runtime.endpoint_policy), name="official-model-catalog")
                if SessionCredentialRow in distribution.tables:
                    runtime.tasks.start(CredentialSynchronizer(runtime).run(), name="session-credentials", service=True)
                if serves_api:
                    checker = UpdateChecker(service_version)
                    app.state.update_checker = checker
                    if config.control.update_notices_enabled:
                        runtime.tasks.start(checker.run(runtime.endpoint_policy), name="update-notices")
                    if ClientSettingsRow in distribution.tables:
                        runtime.tasks.start(
                            runtime.client_sessions.serve(), name="client-environment-sessions", service=True
                        )
                    if config.monitoring.enabled:
                        assert runtime.metrics_proxy is not None
                        runtime.tasks.start(runtime.metrics_proxy.run(), name="environment-monitoring", service=True)
                        for kind, collector in config.monitoring.collectors.items():
                            if collector.writer:
                                runtime.tasks.start(
                                    run_collector(runtime, kind), name=f"collector-{kind}", service=True
                                )
                    await stack.enter_async_context(mcp.lifespan(mcp))
                    await stack.enter_async_context(platform_mcp.lifespan(platform_mcp))
                    catalog = ModelsDevCatalog(
                        catalog_channels(runtime.registry.models.values()), runtime.endpoint_policy
                    )
                    app.state.model_catalog = catalog
                    runtime.tasks.start(catalog.run(), name="model-catalog", service=True)
                    app.state.session_hub = SessionHub(runtime)
                    runtime.tasks.start(app.state.session_hub.run(), name="session-hub", service=True)
                    app.state.thread_hub = ThreadHub(runtime)
                    runtime.tasks.start(app.state.thread_hub.run(), name="thread-hub", service=True)
                    sweeps = [*[factory(runtime) for factory in distribution.sweeps], *app_sweeps(runtime, apps)]
                    require_unique(sweeps)
                    runtime.tasks.start(run_sweeps(sweeps), name="control-sweeps", service=True)
                    if any(app.definition.run_seals for app in apps):
                        runtime.tasks.start(app_run_seals(runtime, apps), name="app-run-seals", service=True)
                    if any(app.definition.environment_events for app in apps):
                        runtime.tasks.start(
                            app_environment_events(runtime, apps), name="app-environment-events", service=True
                        )
                if executes:
                    runtime.tasks.start(Worker(runtime, execute).run(), name="worker", service=True)
                app.state.started = True
                yield
            finally:
                app.state.started = False

    app = FastAPI(
        title="a13n Service",
        # Service owns request observations and provider setup. FastAPI otherwise records the same requests
        # through the process-wide providers, outside Service's telemetry field and exception policy.
        telemetry={"metrics": False, "tracing": False, "logs": False, "auto_configure": False},
        version=service_version,
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json" if serves_api else None,
        docs_url="/api/v1/docs" if serves_api else None,
        swagger_ui_oauth2_redirect_url="/api/v1/docs/oauth2-redirect" if serves_api else None,
        redoc_url=None,
        generate_unique_id_function=operation_id,
    )
    general_request_bytes = config.server.request_bytes
    upload_request_bytes = config.objects.upload_request_bytes

    def request_limit(scope: Scope) -> int:
        if connector_callback(scope):
            return min(config.connector_events.body_bytes, general_request_bytes)
        if scope["method"] == "POST" and get_route_path(scope) == "/api/v1/uploads":
            return upload_request_bytes
        return general_request_bytes

    app.add_middleware(
        BodyLimit,
        max_bytes=max(general_request_bytes, upload_request_bytes),
        timeout=config.server.request_timeout,
        limit_for=request_limit,
    )
    from a13n_service.runs.realtime import router as realtime_router

    documented = (*distribution.routers, realtime_router) if serves_api and distribution.authenticator is None else ()
    app.openapi = partial(contract, app, locally_authenticated=documented)

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok", "role": role}

    @app.get("/readyz")
    async def ready(request: Request) -> JSONResponse:
        """Ready while started and the database holds a usable schema. Redis only speeds work up, so losing it
        is reported as degraded rather than taking the replica out of service."""
        # FastAPI caches each endpoint function process-wide, so a closure over `app` would keep every application
        # built in the process alive; the request names its own.
        state = request.app.state
        dependency = "runtime"
        try:
            if not getattr(state, "started", False) or any(task.done() for task in state.background):
                raise RuntimeError("not started")
            runtime: Runtime = state.runtime
            dependency = "database"
            async with asyncio.timeout(config.server.readiness_timeout):
                await check_schema(runtime.storage, expected)
                await app_migrations.require_current(runtime.storage, databases, expected=app_heads)
        except Exception:
            return JSONResponse({"status": "unavailable", "dependency": dependency}, status_code=503)
        body: dict[str, object] = {"status": "ready", "role": role}
        try:
            async with asyncio.timeout(config.server.readiness_timeout):
                await runtime.redis.ping()
        except Exception:
            body["degraded"] = ["redis"]
        return JSONResponse(body)

    seen = set(EXEMPT_ROUTES)
    api_routes: list[APIRoute] = []
    for router in distribution.routers:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                raise ValueError("Distribution routers must declare direct HTTP API routes")
            api_routes.append(route)
            for method in route.methods or ():
                if (method, route.path) in seen:
                    raise ValueError(f"Duplicate route: {method} {route.path}")
                seen.add((method, route.path))
        if serves_api:
            app.include_router(router)
    if serves_api:
        from a13n_service.runs.realtime import CONNECT_PATH
        from a13n_service.runs.realtime import connect as connect_realtime

        app.include_router(realtime_router)
        app.add_api_websocket_route(CONNECT_PATH, connect_realtime)
        from a13n_service.runs.browsers.tables import BrowserRow
        from a13n_service.runs.browsers.viewer import relay as browser_viewer_relay
        from a13n_service.runs.devices.tables import DeviceRow
        from a13n_service.runs.devices.transport import install as install_device_transport
        from a13n_service.runs.environments.clients.transport import connect as connect_client_environment

        if DeviceRow in distribution.tables:
            install_device_transport(app)
        if ClientSettingsRow in distribution.tables:
            app.add_api_websocket_route("/api/v1/environments/{environment_id}/connect", connect_client_environment)
            app.add_api_websocket_route(
                "/api/v1/client-environments/{environment_id}/connect", connect_client_environment
            )
        if BrowserRow in distribution.tables:
            app.add_api_websocket_route(
                "/api/v1/browsers/{browser_id}/viewer/connect", browser_viewer_relay, name="browser_viewer_connect"
            )
        app.add_middleware(CredentialAccess)
        mcp = build_mcp(app, config, api_routes)
        app.mount("/api/v1/mcp", WorkspaceKey(mcp))
        definitions = tuple(tool for contribute in distribution.platform_tools for tool in contribute())
        platform_mcp = build_platform_mcp(app, config, definitions)
        app.mount("/api/v1/platform-tools", WorkspaceKey(platform_mcp, internal=True))
    if serves_api and (console / "index.html").is_file():
        app.router.default = console_fallback(console, app.router.default)
    install_error_envelope(app)
    return app

"""Shared test infrastructure: one PostgreSQL and one Redis per session, a fresh database per test.

The schema is built once from metadata plus table rules into a template database; each test clones it with
`CREATE DATABASE ... TEMPLATE`, which takes milliseconds. `test_migrations.py` proves the generated
revisions build the same schema, so tests using the template exercise the migrated schema too.
"""

import asyncio
import base64
import json
import os
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self
from uuid import uuid4

import httpx2
import pytest
from a13n_service import api_tools as api_tools_module
from a13n_service import app as app_module
from a13n_service.api_access import CredentialAccess
from a13n_service.app import build_app, open_runtime, open_storage
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra.db import Storage, transaction
from a13n_service.infra.http import install_error_envelope
from a13n_service.mcp import WorkspaceKey
from a13n_service.migrations.runner import heads
from a13n_service.runs import checkpoints
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.checkpoints import TailPointer
from a13n_service.runs.claim import claim
from a13n_service.runs.display import Tail
from a13n_service.runs.execute import execute
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.stream import stream_key
from a13n_service.runs.tables import RunRow
from a13n_service.settings import Database, LocalProvisioning, ProcessRole, Provisioning, Settings
from a13n_service.tenancy import credentials
from a13n_service.tenancy.bootstrap import BootstrapInput, Bootstrapped, bootstrap
from a13n_service.tenancy.routes import router as auth_router
from anyio import create_task_group
from anyio.abc import TaskGroup, TaskStatus
from argon2 import PasswordHasher
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from fastmcp.server.http import StarletteWithLifespan
from fastmcp.utilities.openapi import HTTPRoute
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from starlette.datastructures import URLPath
from starlette.routing import BaseRoute, Match
from starlette.types import Receive, Scope, Send
from testcontainers.core.config import testcontainers_config
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

from .http_support import serve_http

# Real collector interoperability owns explicit native/container prerequisites.
# Opt in before collection so the ordinary Service suite retains its no-skips contract.
collect_ignore = [] if os.environ.get("A13N_COLLECTOR_TEST") == "1" else ["test_monitoring_collectors_live.py"]
if os.environ.get("A13N_MONITORING_TEST") != "1":
    collect_ignore.append("test_monitoring_bundle_live.py")
# Cloud tests are selected before collection and never read credentials in ordinary runs.
_CLOUD_LIVE_FILES = {"test_browser_cloud_live.py", "test_browser_cloud_adapter_live.py"}

if not os.environ.get("A13N_CLOUD_BROWSER_TEST"):
    collect_ignore.extend(sorted(_CLOUD_LIVE_FILES))


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Explicit file arguments (used by CI sharding) bypass collect_ignore.
    if os.environ.get("A13N_CLOUD_BROWSER_TEST"):
        return
    deselected = [item for item in items if item.path.name in _CLOUD_LIVE_FILES]
    if deselected:
        items[:] = [item for item in items if item.path.name not in _CLOUD_LIVE_FILES]
        config.hook.pytest_deselected(items=deselected)


def cloud_test_setting(key: str) -> str:
    from dotenv import dotenv_values

    value = os.environ.get(key)
    if value is None:
        value = dotenv_values(Path(__file__).resolve().parents[3] / ".env", interpolate=False).get(key)
    if not value:
        raise pytest.UsageError(f"Set {key} in the environment or this checkout's .env for cloud tests")
    return value


@pytest.fixture(scope="session")
def cloud_browser_credentials() -> tuple[str, SecretStr]:
    """Load only the selected provider's credential without changing the environment."""
    provider = os.environ.get("A13N_CLOUD_BROWSER_TEST")
    keys = {
        "browserbase": "BROWSERBASE_API_KEY",
        "kernel": "KERNEL_API_KEY",
        "browser_use": "BROWSER_USE_API_KEY",
        "cloudflare": "CLOUDFLARE_API_TOKEN",
    }
    if provider not in keys:
        raise pytest.UsageError("Set A13N_CLOUD_BROWSER_TEST to browserbase, kernel, browser_use or cloudflare")
    return provider, SecretStr(cloud_test_setting(keys[provider]))


TEMPLATE = "a13n_template"
EMAIL = "admin@example.com"
PASSWORD = "test-password-1234"

# Check container readiness every 0.1 s instead of every second, within the same two-minute budget.
testcontainers_config.sleep_time = 0.1
testcontainers_config.max_tries = 1200


@pytest.fixture(autouse=True)
def no_official_model_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("A13N_OFFICIAL_MODELS_AUTO_UPDATE", "0")


def database_url(base: str, name: str) -> str:
    return make_url(base).set(database=name).render_as_string(hide_password=False)


def _admin(base: str) -> Engine:
    return create_engine(database_url(base, "postgres"), isolation_level="AUTOCOMMIT")


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    container = (
        PostgresContainer("postgres:17-alpine", driver="psycopg")
        # `DROP DATABASE` waits until every backend acknowledges a barrier, and a backend left in password
        # authentication by a cancelled connect acknowledges it only at `authentication_timeout` (60 s).
        .with_env("POSTGRES_HOST_AUTH_METHOD", "trust")
        # A disposable cluster needs no crash safety; skipping fsync starts it seconds sooner.
        .with_env("POSTGRES_INITDB_ARGS", "--no-sync")
        .with_kwargs(tmpfs={"/var/lib/postgresql/data": "rw,size=1g"})
        .with_command("postgres -c fsync=off")
    )
    with container as postgres:
        yield postgres.get_connection_url()


@pytest.fixture(scope="session")
def postgres_admin(postgres_url: str) -> Iterator[Engine]:
    engine = _admin(postgres_url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def template_database(postgres_url: str, postgres_admin: Engine) -> str:
    with postgres_admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{TEMPLATE}"'))
    engine = create_engine(database_url(postgres_url, TEMPLATE))
    with engine.begin() as connection:
        OSS.metadata().create_all(connection)
        for statement in OSS.rules():
            connection.execute(text(statement))
        # The application checks the recorded head before serving; the template is at head by construction.
        connection.execute(text("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)"))
        for head in heads(OSS):
            connection.execute(text("INSERT INTO alembic_version VALUES (:head)"), {"head": head})
    engine.dispose()
    return TEMPLATE


def _scratch_database(postgres_url: str, admin: Engine, template: str | None) -> Iterator[Database]:
    name = f"t_{uuid4().hex}"
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"' + (f' TEMPLATE "{template}"' if template else "")))
    try:
        yield Database(url=SecretStr(database_url(postgres_url, name)), auto_migrate=False)
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture
def empty_database(postgres_url: str, postgres_admin: Engine) -> Iterator[Database]:
    """A database without schema, for migration tests."""
    yield from _scratch_database(postgres_url, postgres_admin, None)


@pytest.fixture
def database(postgres_url: str, postgres_admin: Engine, template_database: str) -> Iterator[Database]:
    yield from _scratch_database(postgres_url, postgres_admin, template_database)


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    # One Redis for the session; fixtures that use it flush it first.
    with RedisContainer("redis:8-alpine") as redis:
        yield f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session", autouse=True)
def _cheap_password_hashing() -> Iterator[None]:
    """Minimal Argon2 cost: a default-cost hash takes tens of milliseconds of CPU, and most tests log in."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(credentials, "_HASHER", PasswordHasher(time_cost=1, memory_cost=8, parallelism=1))
        yield


@pytest.fixture
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Removes inherited `A13N_` variables, which loading settings refuses, such as the impact recorder's."""
    for name in list(os.environ):
        if name.startswith("A13N_"):
            monkeypatch.delenv(name)


@pytest.fixture
def settings(database: Database, redis_url: str, tmp_path: Path) -> Settings:
    return Settings(
        database=database,
        redis={"url": redis_url},
        objects={"root": tmp_path / "objects"},
        encryption={"active_key_id": "test", "keys": {"test": base64.b64encode(b"k" * 32).decode()}},
        providers={"require_https": False},
        # On a loaded machine an application's first connection can take longer than the default 2 s startup check.
        server={"readiness_timeout": 30},
    )


async def _flush_redis(settings: Settings) -> None:
    # Test isolation is setup, not a best-effort application operation. Clear the database before starting
    # background consumers, with the same loaded-runner budget as the fixture's startup check.
    async with Redis.from_url(
        settings.redis.url.get_secret_value(), socket_timeout=30, socket_connect_timeout=30
    ) as redis:
        await redis.flushdb()


@pytest.fixture
async def runtime(settings: Settings) -> AsyncIterator[Runtime]:
    await _flush_redis(settings)
    async with AsyncExitStack() as stack:
        runtime = await open_runtime(stack, OSS, settings, executes=False)
        yield runtime


@pytest.fixture
async def tenant(runtime: Runtime) -> Bootstrapped:
    return await bootstrap(runtime.storage, BootstrapInput(email=EMAIL, password=SecretStr(PASSWORD)))


class _MatchedRouter(BaseRoute):
    """Avoid compiling an included router until a request can match one of its declared paths.

    OSS routers contain direct HTTP routes and are included without a prefix or added dependencies. Their
    public matchers can reject unrelated requests before FastAPI compiles the app-local dependency graph.
    Positive and partial matches still use the original included router, including its dependency overrides.
    """

    def __init__(self, route: BaseRoute, declared: Sequence[APIRoute]) -> None:
        self.route = route
        self.declared = declared

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if any(route.matches(scope)[0] != Match.NONE for route in self.declared):
            return self.route.matches(scope)
        return Match.NONE, {}

    def url_path_for(self, name: str, /, **path_params: Any) -> URLPath:
        return self.route.url_path_for(name, **path_params)

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.route.handle(scope, receive, send)


def _include_individual_routes(
    app: FastAPI, router: APIRouter, include: Callable[[FastAPI, APIRouter], None]
) -> dict[int, Sequence[APIRoute]]:
    """Keep the original router lifecycle, but give each HTTP route its own include context."""
    start = len(app.routes)
    include(app, router)
    lifespan = app.router.lifespan_context
    del app.router.routes[start:]
    included: dict[int, Sequence[APIRoute]] = {}
    for declared in router.routes:
        assert isinstance(declared, APIRoute), "OSS fixtures require direct HTTP routes"
        single = APIRouter(
            routes=[declared],
            default_response_class=router.default_response_class,
            generate_unique_id_function=router.generate_unique_id_function,
            strict_content_type=router.strict_content_type,
        )
        start = len(app.routes)
        include(app, single)
        for route in app.routes[start:]:
            included[id(route)] = (declared,)
    # The original include already registered lifecycle handlers exactly once. Single-route containers
    # contribute only their dispatch definitions, not hundreds of redundant default lifespans.
    app.router.lifespan_context = lifespan
    return included


class _LazyMCP:
    """Start the real mounted server in a task owned by the parent lifespan."""

    def __init__(self, build: Callable[[], StarletteWithLifespan], *, internal: bool = False) -> None:
        self._build = build
        self._internal = internal
        self._tasks: TaskGroup | None = None
        self._app: WorkspaceKey | None = None

    @asynccontextmanager
    async def lifespan(self, _app: Self) -> AsyncIterator[None]:
        self._lock = asyncio.Lock()
        self._stop = asyncio.Event()
        async with create_task_group() as tasks:
            self._tasks = tasks
            try:
                yield
            finally:
                self._tasks = None
                self._app = None
                self._stop.set()

    async def _serve(self, *, task_status: TaskStatus[WorkspaceKey]) -> None:
        mcp = self._build()
        # FastMCP opens an AnyIO task group: startup and shutdown must happen in the same task.
        async with mcp.lifespan(mcp):
            task_status.started(WorkspaceKey(mcp, internal=self._internal))
            await self._stop.wait()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        tasks = self._tasks
        assert tasks is not None, "Enter the Service fixture lifespan before making MCP requests"
        async with self._lock:
            if self._app is None:
                self._app = await tasks.start(self._serve)
            app = self._app
        await app(scope, receive, send)


@pytest.fixture(scope="session")
def service_app() -> Callable[..., FastAPI]:
    """Compile fixed OSS definitions once per worker.

    JSON snapshots restore independent OpenAPI and parsed MCP schemas without repeatedly compiling them.
    Each MCP mount starts its real server on its first request. Individual include contexts and
    public-path prefilters compile only the HTTP routes a test uses. Extensions and direct build_app
    calls still use the unpatched production builders.
    """
    schema: str | None = None
    operations: list[str] | None = None
    expected = heads(OSS)

    def build(
        distribution: Distribution = OSS,
        *,
        role: ProcessRole = "control",
        settings: Settings,
        console: Path = app_module.CONSOLE,
    ) -> FastAPI:
        if distribution is not OSS or role == "worker":
            return build_app(distribution, role=role, settings=settings, console=console)
        apps = app_module.discover_apps()
        if apps:
            return build_app(distribution, role=role, settings=settings, console=console, apps=apps)

        build_mcp = app_module.build_mcp
        build_platform_mcp = app_module.build_platform_mcp

        def assemble(app: FastAPI, config: Settings, routes: Sequence[APIRoute]) -> StarletteWithLifespan:
            parse = api_tools_module.parse_openapi_to_http_routes

            def parsed(document: dict[str, Any]) -> list[HTTPRoute]:
                nonlocal operations
                if operations is None:
                    operations = [route.model_dump_json(by_alias=True) for route in parse(document)]
                return [HTTPRoute.model_validate_json(route) for route in operations]

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(api_tools_module, "parse_openapi_to_http_routes", parsed)
                return build_mcp(app, config, routes)

        included: dict[int, Sequence[APIRoute]] = {}
        include = FastAPI.include_router

        def include_router(app: FastAPI, router: APIRouter) -> None:
            included.update(_include_individual_routes(app, router, include))

        # Assembly is synchronous: restore the production builders before entering any asynchronous lifespan.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(app_module, "build_mcp", lambda *args: _LazyMCP(partial(assemble, *args)))
            patch.setattr(
                app_module,
                "build_platform_mcp",
                lambda *args: _LazyMCP(partial(build_platform_mcp, *args), internal=True),
            )
            patch.setattr(app_module, "WorkspaceKey", lambda mount, **_: mount)
            patch.setattr(app_module, "heads", lambda _: expected)
            patch.setattr(FastAPI, "include_router", include_router)
            app = build_app(distribution, role=role, settings=settings, console=console, apps=apps)
        original_routes = app.router.routes
        original_openapi = app.openapi

        def openapi() -> dict[str, Any]:
            nonlocal schema
            if app.openapi_schema is None:
                if schema is not None:
                    app.openapi_schema = json.loads(schema)
                else:
                    # Contract generation needs the real FastAPI routes; the wrappers are dispatch-only.
                    dispatch = app.router.routes
                    app.router.routes = original_routes
                    try:
                        schema = json.dumps(original_openapi())
                    finally:
                        app.router.routes = dispatch
            assert app.openapi_schema is not None
            return app.openapi_schema

        app.openapi = openapi
        app.router.routes = [
            _MatchedRouter(route, included[id(route)]) if id(route) in included else route for route in original_routes
        ]
        return app

    return build


@asynccontextmanager
async def _signed_in(app: FastAPI, runtime: Runtime) -> AsyncGenerator[SimpleNamespace]:
    tenant = await bootstrap(
        runtime.storage,
        BootstrapInput(email=EMAIL, password=SecretStr(PASSWORD)),
        on_created=runtime.workspace_created,
    )
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="https://service.test") as client:
        response = await client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
        assert response.status_code == 200, response.text
        client.headers["x-csrf-token"] = response.json()["csrf_token"]
        client.headers["x-workspace-id"] = tenant.workspace_id
        yield SimpleNamespace(
            app=app,
            runtime=runtime,
            client=client,
            tenant=tenant,
            api="/api/v1",
            workspace=f"/api/v1/workspaces/{tenant.workspace_id}",
            organization=f"/api/v1/organizations/{tenant.organization_id}",
        )


@asynccontextmanager
async def domain_http(runtime: Runtime, *routers: APIRouter) -> AsyncGenerator[SimpleNamespace]:
    """Exercise selected production routers with real session authentication, without Service background loops."""
    app = FastAPI()
    app.state.runtime = runtime
    app.state.background = runtime.tasks.services
    app.add_middleware(CredentialAccess)
    install_error_envelope(app)
    for router in (auth_router, *routers):
        app.include_router(router)
    async with _signed_in(app, runtime) as served:
        yield served


@pytest.fixture
async def storage(database: Database) -> AsyncIterator[Storage]:
    storage = open_storage(database)
    try:
        yield storage
    finally:
        await storage.close()


@pytest.fixture
async def stored_tenant(storage: Storage) -> Bootstrapped:
    return await bootstrap(storage, BootstrapInput(email=EMAIL, password=SecretStr(PASSWORD)))


@asynccontextmanager
async def _serve(
    settings: Settings, role: ProcessRole, service_app: Callable[..., FastAPI], distribution: Distribution = OSS
) -> AsyncGenerator[SimpleNamespace]:
    app = service_app(distribution, role=role, settings=settings)
    await _flush_redis(settings)
    async with app.router.lifespan_context(app), _signed_in(app, app.state.runtime) as served:
        yield served


@pytest.fixture
async def service(settings: Settings, service_app: Callable[..., FastAPI]) -> AsyncIterator[SimpleNamespace]:
    """The control-role application with a bootstrapped tenant and a logged-in administrator."""
    async with _serve(settings, "control", service_app) as served:
        yield served


@pytest.fixture
def serve(
    settings: Settings, service_app: Callable[..., FastAPI]
) -> Callable[..., AbstractAsyncContextManager[SimpleNamespace]]:
    """`service` for another `distribution` or other `settings`, entered by the test."""
    return partial(_serve, settings=settings, role="control", service_app=service_app)


@pytest.fixture
async def executing(settings: Settings, service_app: Callable[..., FastAPI]) -> AsyncIterator[SimpleNamespace]:
    """The all-role application: `service` plus a worker executing runs, polling at test speed."""
    worker = settings.worker.model_copy(update={"scan_seconds": 0.05, "authority_seconds": 0.05})
    control = settings.control.model_copy(update={"scan_seconds": 0.05, "stream_refresh_seconds": 0.1})
    fast = settings.model_copy(update={"worker": worker, "control": control})
    async with _serve(fast, "all", service_app) as served:
        yield served


@asynccontextmanager
async def _skill_service(settings: Settings, service_app: Callable[..., FastAPI], role: ProcessRole):
    """Opt-in real primary environments for tests whose custom agents read builtin skills."""
    settings = settings.model_copy(
        update={
            "provisioning": Provisioning(
                local=LocalProvisioning(
                    enabled=True,
                    root=settings.objects.root.parent / "skill-environments",
                )
            ),
            "worker": settings.worker.model_copy(update={"scan_seconds": 0.05, "authority_seconds": 0.05}),
            "control": settings.control.model_copy(update={"scan_seconds": 0.05, "stream_refresh_seconds": 0.1}),
        }
    )
    async with _serve(settings, role, service_app) as served:
        provider = await served.client.post(
            f"{served.api}/environment-providers",
            json={"type": "local", "name": "Skill files"},
        )
        assert provider.status_code == 201, provider.text
        template = await served.client.post(
            f"{served.api}/environment-templates",
            json={
                "name": "Skill files",
                "provider_id": provider.json()["id"],
                "config": {"recipe": {"root": {"path": str(settings.provisioning.local.root)}}},
            },
        )
        assert template.status_code == 201, template.text
        served.skill_template_id = template.json()["id"]
        yield served


@pytest.fixture
async def skill_service(settings: Settings, service_app: Callable[..., FastAPI]) -> AsyncIterator[SimpleNamespace]:
    async with _skill_service(settings, service_app, "control") as served:
        yield served


@pytest.fixture
async def skill_executing(settings: Settings, service_app: Callable[..., FastAPI]) -> AsyncIterator[SimpleNamespace]:
    async with _skill_service(settings, service_app, "all") as served:
        yield served


class ScriptedModel:
    """An OpenAI-compatible Chat Completions endpoint answering each request with the next scripted turn.

    Runs execute through the real provider adapter, HTTP client and endpoint policy. `requests` receives each
    request body as it arrives; a turn with a `gate` answers only once the test sets it. A turn scripted `to` a
    marker answers only a request whose body contains it, so concurrent agents each get their own turns. A reply
    said in several pieces streams them as separate chunks; `chunk_gate` holds the chunks after the first.
    """

    def __init__(self) -> None:
        self.turns: list[dict[str, Any]] = []
        self.scripted = asyncio.Event()
        self.requests: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.url = ""
        app = FastAPI()
        app.state.scripted_model = self
        # FastAPI caches endpoint classification; a bound method would retain this test's model.
        app.post("/v1/chat/completions", response_model=None)(self._endpoint)
        self.app = app

    @staticmethod
    async def _endpoint(request: Request) -> StreamingResponse | JSONResponse:
        model: ScriptedModel = request.app.state.scripted_model
        return await model._complete(request)

    def say(
        self,
        *pieces: str,
        gate: asyncio.Event | None = None,
        to: str | None = None,
        chunk_gate: asyncio.Event | None = None,
    ) -> None:
        deltas = [{"content": piece} for piece in pieces]
        self._script({"deltas": deltas, "chunk_gate": chunk_gate, "finish": "stop", "gate": gate, "to": to})

    def call(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        call_id: str,
        gate: asyncio.Event | None = None,
        to: str | None = None,
    ) -> None:
        function = {"name": name, "arguments": json.dumps(arguments)}
        delta = {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": function}]}
        self._script({"deltas": [delta], "chunk_gate": None, "finish": "tool_calls", "gate": gate, "to": to})

    async def request(self) -> dict[str, Any]:
        return await asyncio.wait_for(self.requests.get(), timeout=10)

    def _script(self, turn: dict[str, Any]) -> None:
        self.turns.append(turn)
        self.scripted.set()

    async def _next(self, body: str) -> dict[str, Any]:
        async with asyncio.timeout(10):
            while True:
                for turn in self.turns:
                    if turn["to"] is None or turn["to"] in body:
                        self.turns.remove(turn)
                        return turn
                self.scripted.clear()
                await self.scripted.wait()

    async def _complete(self, request: Request) -> StreamingResponse | JSONResponse:
        body = await request.json()
        self.requests.put_nowait(body)
        turn = await self._next(json.dumps(body))
        if turn["gate"] is not None:
            await turn["gate"].wait()
        base = {"id": "chatcmpl-scripted", "object": "chat.completion.chunk", "created": 0, "model": "scripted"}
        deltas = [{"role": "assistant", **turn["deltas"][0]}, *turn["deltas"][1:]]
        if not body.get("stream", False):
            message: dict[str, Any] = {
                "role": "assistant",
                "content": "".join(delta.get("content", "") for delta in deltas),
            }
            calls = [call for delta in deltas for call in delta.get("tool_calls", [])]
            if calls:
                message["tool_calls"] = [
                    {"id": call["id"], "type": "function", "function": call["function"]} for call in calls
                ]
            return JSONResponse(
                {
                    **base,
                    "object": "chat.completion",
                    "choices": [{"index": 0, "message": message, "finish_reason": turn["finish"]}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
                }
            )

        async def stream() -> AsyncIterator[str]:
            for index, delta in enumerate(deltas):
                if index and turn["chunk_gate"] is not None:
                    await turn["chunk_gate"].wait()
                yield f"data: {json.dumps({**base, 'choices': [{'index': 0, 'delta': delta}]})}\n\n"
            ending = [
                {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": turn["finish"]}]},
                {**base, "choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}},
            ]
            yield "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in ending) + "data: [DONE]\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")


@asynccontextmanager
async def listening(app: Any) -> AsyncGenerator[str]:
    """Serve an ASGI app on a loopback port, for clients that need a real socket (streams, provider adapters).

    Responses still streaming when the block exits, such as a gated model turn, are cancelled after 0.1 s.
    """
    async with serve_http(app, lifespan="off") as url:
        yield url


@pytest.fixture
def listen() -> Any:
    return listening


@asynccontextmanager
async def platform_runtime(service: SimpleNamespace, runtime: Runtime | None = None) -> AsyncGenerator[Runtime]:
    """`runtime`, by default the service's, whose runs reach their platform tools at the service served on loopback."""
    base = runtime or service.runtime
    async with listening(service.app) as url:
        server = base.settings.server.model_copy(update={"control_url": url})
        yield replace(base, settings=base.settings.model_copy(update={"server": server}))


@pytest.fixture
async def scripted_model() -> AsyncIterator[ScriptedModel]:
    model = ScriptedModel()
    async with listening(model.app) as url:
        model.url = f"{url}/v1"
        yield model


# Runs: helpers the test_runs*.py modules share through the `runs_kit` fixture.

SEALED = frozenset({"waiting", "completed", "failed", "cancelled"})
# A question for `ask_user_question`, the only tool of a question-only wait.
QUESTION = {
    "question": "Which color?",
    "header": "Color",
    "options": [{"label": "red", "description": "Red"}, {"label": "blue", "description": "Blue"}],
    "multiSelect": False,
}


# All Agents read built-in guides from the host read-only mount.
GUIDE = "/platform-skills/platform-operations/SKILL.md"
LOOKUP: dict[str, Any] = {
    "builtin_skills": ["platform-operations"],
    "toolsets": {"files": {"enabled": True}, "shell": {"enabled": False}},
}


def lookup(model: ScriptedModel, *, call_id: str, gate: asyncio.Event | None = None, to: str | None = None) -> None:
    """Script a call that reads the builtin platform guide, the tool an agent configured with `LOOKUP` has."""
    model.call("view", {"file_path": GUIDE}, call_id=call_id, gate=gate, to=to)


async def create_model(service: SimpleNamespace, model: ScriptedModel) -> str:
    """The scripted model's key."""
    provider = await service.client.post(
        f"{service.api}/model-providers",
        json={
            "type": "openai",
            "name": "Scripted",
            "config": {"base_url": model.url},
            "credential": {"api_key": "sk-scripted"},
        },
    )
    assert provider.status_code == 201, provider.text
    created = await service.client.post(
        f"{service.api}/models",
        json={
            "provider_id": provider.json()["id"],
            "key": "scripted",
            "name": "Scripted",
            "config": {"model_name": "scripted", "model_api": "openai.chat_completions"},
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["key"]


async def add_agent(service: SimpleNamespace, name: str, model: str, **config: Any) -> dict[str, Any]:
    if hasattr(service, "skill_template_id"):
        config.setdefault("default_environment_template_id", service.skill_template_id)
    agent = await service.client.post(
        f"{service.api}/agents", json={"name": name.title(), "config": {"model": model, **config}}
    )
    assert agent.status_code == 201, agent.text
    return agent.json()


async def create_agent(service: SimpleNamespace, model: ScriptedModel, **config: Any) -> dict[str, Any]:
    return await add_agent(service, "helper", await create_model(service, model), **config)


async def delegating(service: SimpleNamespace, model: ScriptedModel, mode: str, **config: Any) -> dict[str, Any]:
    """A coordinator delegating to a worker; each agent's requests carry its own role marker.

    `config` extends the coordinator's; `worker` and `edge` in it configure the worker agent and its edge.
    """
    key = await create_model(service, model)
    worker_config = config.pop("worker", {})
    edge = config.pop("edge", {})
    worker = await add_agent(service, "worker", key, instructions="Role: worker", **worker_config)
    return await add_agent(
        service,
        "coordinator",
        key,
        instructions="Role: coordinator",
        subagents={
            "mode": mode,
            "named": {"helper": {"agent_id": worker["id"], "description": "Computes answers", **edge}},
        },
        **config,
    )


def message(agent: dict[str, Any], text: str, **fields: Any) -> dict[str, Any]:
    return {"agent_id": agent["id"], "input": {"content": [{"type": "text", "text": text}]}, **fields}


def fresh_key() -> dict[str, str]:
    return {"idempotency-key": uuid4().hex}


def if_match(resource: dict[str, Any]) -> dict[str, str]:
    """The ETag of a view: its ID and version, or its key and version for a model."""
    identifier = resource["id"] if "id" in resource else resource["key"]
    return {"if-match": f'"{identifier}:{resource["version"]}"'}


async def start_thread(service: SimpleNamespace, agent: dict[str, Any], text: str, **fields: Any) -> dict[str, Any]:
    response = await service.client.post(
        f"{service.api}/threads", json=message(agent, text, **fields), headers=fresh_key()
    )
    assert response.status_code == 201, response.text
    return response.json()


async def submit(service: SimpleNamespace, thread_id: str, body: dict[str, Any]) -> httpx2.Response:
    return await service.client.post(f"{service.api}/threads/{thread_id}/inbox", json=body, headers=fresh_key())


async def get_thread(service: SimpleNamespace, thread_id: str) -> dict[str, Any]:
    response = await service.client.get(f"{service.api}/threads/{thread_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def inbox(service: SimpleNamespace, thread_id: str) -> list[dict[str, Any]]:
    """The thread's entries in inbox order."""
    response = await service.client.get(f"{service.api}/threads/{thread_id}/inbox")
    assert response.status_code == 200, response.text
    return response.json()["items"]


async def get_run(service: SimpleNamespace, run_id: str) -> dict[str, Any]:
    response = await service.client.get(f"{service.api}/runs/{run_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def sealed(service: SimpleNamespace, run_id: str) -> dict[str, Any]:
    async with asyncio.timeout(20):
        while (run := await get_run(service, run_id))["status"] not in SEALED:
            await asyncio.sleep(0.05)
    return run


async def streamed_text(runtime: Runtime, thread_id: str, text: str) -> None:
    """Wait for an actual text delta, including output already published before subscribing."""
    key, after = stream_key(thread_id), "0-0"
    async with asyncio.timeout(10):
        while True:
            for _, entries in await runtime.redis.xread({key: after}, count=128, block=500):
                for entry_id, fields in entries:
                    after = entry_id
                    if "event" in fields and json.loads(fields["event"]).get("delta") == text:
                        return


async def checkpointed(service: SimpleNamespace, run_id: str) -> None:
    """Wait until the run committed its first checkpoint: the one before its first model call."""
    async with asyncio.timeout(10):
        while True:
            async with transaction(service.runtime.storage) as session:
                run = await session.get(RunRow, run_id)
                if run is not None and run.checkpoint is not None:
                    return
            await asyncio.sleep(0.02)


async def items(service: SimpleNamespace, run_id: str) -> dict[str, Any]:
    response = await service.client.get(f"{service.api}/runs/{run_id}/items")
    assert response.status_code == 200, response.text
    return response.json()


async def tail(service: SimpleNamespace, run_id: str) -> Tail:
    """The run's committed display tail: the stream position it covers and its Redis resume hint."""
    async with transaction(service.runtime.storage) as session:
        run = await session.get_one(RunRow, run_id)
        pointer = TailPointer.model_validate(run.tail) if run.tail is not None else None
    return await checkpoints.load_tail(service.runtime.objects, pointer)


def texts(listing: dict[str, Any]) -> list[tuple[str | None, str]]:
    return [
        (item["content"].get("role"), item["content"]["text"])
        for item in listing["items"]
        if item["kind"] == "text_message"
        and "text" in item["content"]
        and item["content"].get("metadata", {}).get("display", True)
    ]


def user_texts(request: dict[str, Any]) -> list[str]:
    return [message["content"] for message in request["messages"] if message["role"] == "user"]


async def attempt(
    service: SimpleNamespace, *, runtime: Runtime | None = None, handoff: bool = False
) -> asyncio.Task[None]:
    """Claim the next due run as a worker would and execute it in a task; `runtime` replaces the service's."""
    runtime = runtime or service.runtime
    async with asyncio.timeout(10):
        while not (leases := await claim(runtime, worker_id="worker-test", worker_build="test", limit=1)):
            await asyncio.sleep(0.05)
    control = AttemptControl(deadline=asyncio.get_running_loop().time() + runtime.settings.worker.lease_seconds)
    if handoff:
        control.handoff.set()
    return asyncio.create_task(execute(runtime, leases[0], control))


async def pause_sweeps(service: SimpleNamespace) -> None:
    """Stop the control sweeps, so the test alone drives acceptance, lease expiry and outbox delivery."""
    (sweeps,) = [task for task in service.app.state.background if task.get_name() == "control-sweeps"]
    sweeps.cancel()
    await asyncio.gather(sweeps, return_exceptions=True)


async def bearer(service: SimpleNamespace) -> dict[str, str]:
    issued = await service.client.post(
        "/api/v1/users/me/keys", json={"name": "stream", "workspace_id": service.tenant.workspace_id}
    )
    assert issued.status_code == 201, issued.text
    return {"authorization": f"Bearer {issued.json()['secret']}"}


type Frame = tuple[str, str | None, Any]


@asynccontextmanager
async def frames(url: str, headers: dict[str, str]) -> AsyncGenerator[AsyncIterator[Frame]]:
    """SSE frames as (event, id, data)."""
    async with httpx2.AsyncClient(timeout=20) as client, client.stream("GET", url, headers=headers) as response:
        assert response.status_code == 200

        async def parse() -> AsyncIterator[Frame]:
            event, entry_id, data = "", None, ""
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    event = line.removeprefix("event: ")
                elif line.startswith("id: "):
                    entry_id = line.removeprefix("id: ")
                elif line.startswith("data: "):
                    data = line.removeprefix("data: ")
                elif line == "" and event:
                    yield event, entry_id, json.loads(data)
                    event, entry_id, data = "", None, ""

        yield parse()


async def until(stream: AsyncIterator[Frame], wanted: Callable[[Frame], bool]) -> list[Frame]:
    seen = []
    async with asyncio.timeout(20):
        async for frame in stream:
            seen.append(frame)
            if wanted(frame):
                return seen
    raise AssertionError("stream ended early")


@pytest.fixture
def runs_kit() -> SimpleNamespace:
    """Helpers for runs tests: agents on the scripted model, threads and their inbox, attempts and waits on runs."""
    return SimpleNamespace(
        SEALED=SEALED,
        QUESTION=QUESTION,
        GUIDE=GUIDE,
        LOOKUP=LOOKUP,
        lookup=lookup,
        create_model=create_model,
        add_agent=add_agent,
        create_agent=create_agent,
        delegating=delegating,
        message=message,
        fresh_key=fresh_key,
        if_match=if_match,
        start_thread=start_thread,
        submit=submit,
        get_thread=get_thread,
        inbox=inbox,
        get_run=get_run,
        sealed=sealed,
        checkpointed=checkpointed,
        items=items,
        tail=tail,
        texts=texts,
        user_texts=user_texts,
        attempt=attempt,
        platform_runtime=platform_runtime,
        pause_sweeps=pause_sweeps,
        streamed_text=streamed_text,
        bearer=bearer,
        frames=frames,
        until=until,
    )

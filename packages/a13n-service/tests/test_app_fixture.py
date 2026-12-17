"""Test-only contract reuse preserves production assembly and per-application isolation."""

import asyncio
import gc
import weakref
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx2
import pytest
from a13n_service import api_tools as api_tools_module
from a13n_service import app as app_module
from a13n_service import mcp as mcp_module
from a13n_service.app import build_app
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra.db import Storage
from a13n_service.infra.http import mcp_operation
from a13n_service.mcp import build_mcp
from a13n_service.runs.claim import claim
from a13n_service.runs.platform_tokens import issue
from a13n_service.runs.runtime import Runtime
from a13n_service.settings import Settings
from a13n_service.tenancy.authenticate import LocalAuthenticator
from fastapi import APIRouter, Depends, FastAPI
from fastmcp.server.http import StarletteWithLifespan
from fastmcp.tools import Tool
from fastmcp.utilities.openapi import HTTPRoute
from redis.asyncio import BlockingConnectionPool, Redis
from sqlalchemy import text
from starlette.routing import Match

from . import mcp_support, platform_support
from .conftest import ScriptedModel, _include_individual_routes, _LazyMCP, _MatchedRouter, _serve
from .test_mcp import assert_mcp_schema_and_tools


@pytest.mark.anyio
async def test_scripted_model_is_collectible_after_serving_a_request() -> None:
    async def serve() -> tuple[weakref.ReferenceType, weakref.ReferenceType]:
        model = ScriptedModel()
        model.say("done")
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=model.app), base_url="https://model.test"
        ) as client:
            response = await client.post("/v1/chat/completions", json={"messages": []})
            assert response.json()["choices"][0]["message"]["content"] == "done"
        return weakref.ref(model), weakref.ref(model.app)

    model, app = await serve()
    gc.collect()
    assert model() is None
    assert app() is None


@pytest.mark.anyio
async def test_service_fixture_clears_redis_before_starting_the_runtime(
    settings: Settings, service_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    open_runtime = app_module.open_runtime
    started = False
    async with Redis.from_url(settings.redis.url.get_secret_value()) as redis:
        await redis.set("previous-test", "leftover")

        async def checked(*args: Any, **kwargs: Any):
            nonlocal started
            assert await redis.get("previous-test") is None
            runtime = await open_runtime(*args, **kwargs)
            assert runtime.settings.redis.timeout == 2
            started = True
            return runtime

        monkeypatch.setattr(app_module, "open_runtime", checked)
        async with _serve(settings, "control", service_app):
            assert started


@pytest.mark.anyio
@pytest.mark.real_storage_lifecycle
async def test_storage_close_disposes_its_own_pool(database) -> None:
    url = database.url.get_secret_value()
    first, second = Storage(url, pool_size=1), Storage(url, pool_size=1)
    first_pool, second_pool = first.engine.pool, second.engine.pool
    try:
        assert first_pool is not second_pool
        async with first.engine.connect() as connection:
            assert await connection.scalar(text("SELECT 1")) == 1
        assert first_pool.checkedin() == 1
    finally:
        await first.close()
        await second.close()
    assert first.engine.pool is not first_pool
    assert first_pool.checkedin() == 0


@pytest.mark.anyio
async def test_realtime_uses_a_separate_bounded_redis_pool(runtime: Runtime) -> None:
    bridge = runtime.realtime_bridge
    assert bridge is not None
    pool = bridge.redis.connection_pool
    assert isinstance(pool, BlockingConnectionPool)
    assert pool is not runtime.redis.connection_pool
    assert pool.max_connections == 128
    assert pool.timeout == runtime.settings.redis.timeout
    assert pool.connection_kwargs["decode_responses"] is False
    assert await bridge.redis.ping()


@pytest.mark.anyio
async def test_service_apps_copy_the_contract_without_recompiling_it(
    settings: Settings, service_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    created_tools: list[list[Tool]] = []
    api_tools = mcp_module.api_tools

    def capture(*args: Any, **kwargs: Any) -> list[Tool]:
        tools = api_tools(*args, **kwargs)
        created_tools.append(tools)
        return tools

    monkeypatch.setattr(mcp_module, "api_tools", capture)
    expected = build_app(role="control", settings=settings).openapi()
    expected_tools = [tool.model_dump() for tool in created_tools[-1]]
    original = FastAPI.openapi
    parse = api_tools_module.parse_openapi_to_http_routes
    heads = app_module.heads
    generated = parsed = declared = 0

    def counted(app: FastAPI) -> dict[str, Any]:
        nonlocal generated
        generated += 1
        return original(app)

    def counted_routes(document: dict[str, Any]) -> list[HTTPRoute]:
        nonlocal parsed
        parsed += 1
        return parse(document)

    def counted_heads(distribution: Distribution) -> tuple[str, ...]:
        nonlocal declared
        declared += 1
        return heads(distribution)

    monkeypatch.setattr(FastAPI, "openapi", counted)
    monkeypatch.setattr(api_tools_module, "parse_openapi_to_http_routes", counted_routes)
    monkeypatch.setattr(app_module, "heads", counted_heads)
    async with _serve(settings, "control", service_app) as first:
        assert first.app.openapi() == expected
        assert len(created_tools) == 1  # Only the direct production build above.
        assert_mcp_schema_and_tools(expected, created_tools[0])
        response = await first.client.post(mcp_support.MCP)
        assert response.status_code == 401
        assert [tool.model_dump() for tool in created_tools[-1]] == expected_tools
        # Mutating one application's public tool schemas must not corrupt the cached definitions.
        for tool in created_tools[-1]:
            tool.parameters.clear()
            assert tool.output_schema is not None
            for body in tool.output_schema["properties"]["body"]["anyOf"]:
                body.clear()
        first.app.openapi()["paths"].clear()
        first.app.openapi()["components"]["schemas"].clear()
    warm_counts = generated, parsed, declared
    # A fresh database is not needed: start the second app without signing in or bootstrapping again.
    second = service_app(role="control", settings=settings)
    assert second is not first.app
    async with (
        second.router.lifespan_context(second),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=second), base_url="https://service.test") as http,
    ):
        response = await http.post(mcp_support.MCP)
        assert response.status_code == 401
        assert second.openapi() == expected
        assert (generated, parsed, declared) == warm_counts
        assert len(created_tools) == 3
        assert [tool.model_dump() for tool in created_tools[-1]] == expected_tools
    assert app_module.build_mcp is build_mcp
    assert api_tools_module.parse_openapi_to_http_routes is counted_routes
    assert app_module.heads is counted_heads

    # The fixture must not patch ordinary construction or hide changes from contract tests.
    from a13n_service.infra import http as http_module

    probe = APIRouter(prefix="/api/v1/direct-probe")

    @probe.get("/ok", operation_id="direct_probe_ok", openapi_extra=mcp_operation("read"))
    async def direct_probe_ok() -> dict[str, bool]:
        return {"ok": True}

    minimal = Distribution(name="direct-probe", routers=(probe,), migrations=OSS.migrations)
    with monkeypatch.context() as patch:
        patch.setattr(http_module, "_RATE_LIMITED", set())
        patch.setattr(http_module, "_SAFE_REPEAT_POSTS", set())
        direct = build_app(minimal, role="control", settings=settings)
    assert (generated, parsed, declared) == tuple(count + 1 for count in warm_counts)
    assert "/api/v1/direct-probe/ok" in direct.openapi()["paths"]


@pytest.mark.anyio
@pytest.mark.parametrize("internal", [False, True])
async def test_service_mcp_mount_starts_once_on_concurrent_first_requests(
    settings: Settings,
    service_app: Callable[..., FastAPI],
    monkeypatch: pytest.MonkeyPatch,
    internal: bool,
    scripted_model: ScriptedModel,
    runs_kit: Any,
) -> None:
    first_entered = asyncio.Event()
    second_entered = asyncio.Event()
    finish_startup = asyncio.Event()
    calls = 0
    dispatch = _LazyMCP.__call__

    async def track_requests(self, scope, receive, send):
        nonlocal calls
        calls += 1
        if calls == 2:
            second_entered.set()
        await dispatch(self, scope, receive, send)

    monkeypatch.setattr(_LazyMCP, "__call__", track_requests)
    events: list[str] = []
    builder = "build_platform_mcp" if internal else "build_mcp"
    real_build = app_module.build_platform_mcp if internal else app_module.build_mcp

    def instrument(*args: Any) -> StarletteWithLifespan:
        events.append("build")
        server = real_build(*args)
        real_lifespan = server.lifespan

        @asynccontextmanager
        async def lifespan(app):
            async with real_lifespan(app):
                events.append("start")
                first_entered.set()
                await finish_startup.wait()
                yield
            events.append("stop")

        server.router.lifespan_context = lifespan
        return server

    def unexpected(*args: Any) -> StarletteWithLifespan:
        pytest.fail("An unused mount must not be built")

    other = "build_mcp" if internal else "build_platform_mcp"
    monkeypatch.setattr(app_module, builder, instrument)
    monkeypatch.setattr(app_module, other, unexpected)
    async with _serve(settings, "control", service_app) as service:
        assert events == []
        if internal:
            agent = await runs_kit.create_agent(service, scripted_model)
            await runs_kit.start_thread(service, agent, "List platform tools")
            (lease,) = await claim(service.runtime, worker_id="fixture-test", worker_build="test", limit=1)
            credential = {"secret": await issue(service.runtime, lease, frozenset({"agents"}))}
        else:
            credential = await mcp_support.key(service)
        rpc = platform_support.rpc if internal else mcp_support.rpc
        async with mcp_support.client(service, credential) as http:
            async with asyncio.timeout(30), asyncio.TaskGroup() as tasks:
                first = tasks.create_task(rpc(http, "tools/list"))
                await first_entered.wait()
                second = tasks.create_task(rpc(http, "tools/list"))
                await second_entered.wait()
                assert not first.done() and not second.done()
                finish_startup.set()
            for task in (first, second):
                response = task.result()
                assert response.status_code == 200, response.text
                assert response.json()["result"]["tools"]
            assert events == ["build", "start"]
    assert events == ["build", "start", "stop"]


def test_service_apps_compile_extensions_and_preserve_worker_roles(
    service_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings()
    service_app(settings=settings)  # Assemble OSS before introducing another API composition.
    router = APIRouter(prefix="/api/v1/fixture")

    @router.get("/extension", operation_id="fixture_extension", openapi_extra=mcp_operation("read"))
    async def extension() -> dict[str, str]:
        return {"name": "extension"}

    distribution = OSS.extend(Distribution(name="fixture", routers=(router,), authenticator=LocalAuthenticator()))
    extended = service_app(distribution, settings=settings)
    assert "/api/v1/fixture/extension" in extended.openapi()["paths"]
    assert "/api/v1/fixture/extension" not in service_app(settings=settings).openapi()["paths"]

    def unexpected(*args: Any, **kwargs: Any) -> None:
        pytest.fail("Worker construction must not assemble MCP")

    monkeypatch.setattr(app_module, "build_mcp", unexpected)
    worker = service_app(role="worker", settings=settings)
    assert worker.openapi_schema is None
    assert {route.path for route in worker.routes} == {"/healthz", "/readyz"}


@pytest.mark.anyio
@pytest.mark.parametrize("root_path", ["", "/mounted"])
async def test_router_prefilter_preserves_dispatch_and_app_local_overrides(root_path: str) -> None:
    events: list[str] = []

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        events.append("start")
        yield
        events.append("stop")

    router = APIRouter(prefix="/prefix", lifespan=lifespan)

    def value() -> str:
        return "original"

    @router.get("/items/special")
    async def special() -> dict[str, str]:
        return {"item": "special"}

    @router.get("/items/{item_id:int}")
    async def item(item_id: int, dependency: Annotated[str, Depends(value)]) -> dict:
        return {"item": item_id, "value": dependency}

    @router.post("/files/{path:path}")
    async def file(path: str, body: dict[str, int]) -> dict:
        return {"path": path, "body": body}

    @router.post("/items/{item_id:int}")
    async def update(item_id: int) -> dict:
        return {"updated": item_id}

    direct, filtered = FastAPI(), FastAPI()
    direct.include_router(router)
    included = _include_individual_routes(filtered, router, FastAPI.include_router)
    assert filtered.openapi() == direct.openapi()
    for app in (direct, filtered):
        app.dependency_overrides[value] = lambda: "overridden"
    filtered.router.routes[:] = [
        _MatchedRouter(route, included[id(route)]) if id(route) in included else route for route in filtered.routes
    ]
    assert filtered.url_path_for("item", item_id=7) == direct.url_path_for("item", item_id=7)
    cases = [
        ("GET", "/items/special", None, 200),
        ("GET", "/items/7", None, 200),
        ("POST", "/items/7", None, 200),
        ("GET", "/items/7/", None, 307),
        ("DELETE", "/items/7", None, 405),
        ("GET", "/items/not-an-int", None, 404),
        ("GET", "/unknown", None, 404),
        ("POST", "/files/a/b.txt", {"count": 1}, 200),
        ("POST", "/files/a/b.txt", {"count": "invalid"}, 422),
    ]
    async with (
        direct.router.lifespan_context(direct),
        filtered.router.lifespan_context(filtered),
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=direct, root_path=root_path), base_url="https://service.test"
        ) as expected,
        httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=filtered, root_path=root_path), base_url="https://service.test"
        ) as actual,
    ):
        for method, path, body, status in cases:
            left = await expected.request(method, root_path + "/prefix" + path, json=body)
            right = await actual.request(method, root_path + "/prefix" + path, json=body)
            assert right.status_code == left.status_code == status
            assert right.content == left.content
            assert dict(right.headers) == dict(left.headers)
        filtered.dependency_overrides[value] = lambda: "second"
        assert (await actual.get(root_path + "/prefix/items/7")).json()["value"] == "second"
        assert (await expected.get(root_path + "/prefix/items/7")).json()["value"] == "overridden"
        assert events == ["start", "start"]
    assert events == ["start", "start", "stop", "stop"]


def test_router_prefilter_does_not_enter_unmatched_routers(monkeypatch: pytest.MonkeyPatch) -> None:
    router = APIRouter()

    @router.get("/items/{item_id}")
    async def item(item_id: str) -> dict:
        return {"id": item_id}

    app = FastAPI()
    app.include_router(router)
    included = app.routes[-1]
    filtered = _MatchedRouter(included, tuple(router.routes))
    calls = []
    original = included.matches

    def matches(scope):
        calls.append(scope["path"])
        return original(scope)

    monkeypatch.setattr(included, "matches", matches)
    scope = {"type": "http", "root_path": "", "method": "GET", "path": "/elsewhere"}
    assert filtered.matches(scope) == (Match.NONE, {})
    assert calls == []
    assert filtered.matches({**scope, "path": "/items/one"})[0] == Match.FULL
    assert filtered.matches({**scope, "path": "/items/one", "method": "DELETE"})[0] == Match.PARTIAL
    assert calls == ["/items/one", "/items/one"]


def test_individual_routes_leave_unrequested_siblings_uncompiled(monkeypatch: pytest.MonkeyPatch) -> None:
    router = APIRouter()

    @router.get("/first")
    async def first() -> dict:
        return {}

    @router.get("/second")
    async def second() -> dict:
        return {}

    app = FastAPI()
    included = _include_individual_routes(app, router, FastAPI.include_router)
    first_route, second_route = app.routes[-2:]

    def unexpected(scope):
        pytest.fail("Matching the first route must not enter its sibling's include context")

    monkeypatch.setattr(second_route, "matches", unexpected)
    scope = {"type": "http", "root_path": "", "method": "GET", "path": "/first"}
    assert _MatchedRouter(first_route, included[id(first_route)]).matches(scope)[0] == Match.FULL
    assert _MatchedRouter(second_route, included[id(second_route)]).matches(scope) == (Match.NONE, {})

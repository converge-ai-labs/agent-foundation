"""Shared test infrastructure: one PostgreSQL and one Redis per session, a fresh database per test.

The schema is built once from metadata plus table rules into a template database; each test clones it with
`CREATE DATABASE ... TEMPLATE`, which takes milliseconds. `test_migrations.py` proves the generated
revisions build the same schema, so tests using the template exercise the migrated schema too.
"""

import asyncio
import base64
import json
import os
import threading
import weakref
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any, Self
from uuid import uuid4

import httpx2
import pytest
import redis as sync_redis
from a13n_service import api_tools as api_tools_module
from a13n_service import app as app_module
from a13n_service.api_access import CredentialAccess, connector_callback
from a13n_service.app import build_app, open_runtime, open_storage
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra import db as db_module
from a13n_service.infra.db import Storage, transaction
from a13n_service.infra.http import install_error_envelope
from a13n_service.infra.ingress import BodyLimit
from a13n_service.mcp import WorkspaceKey
from a13n_service.migrations.runner import heads
from a13n_service.resources.agents.toolsets import catalog as toolset_catalog
from a13n_service.resources.providers.service import list_provider_types
from a13n_service.resources.skills.builtin import PACKAGE_ROOT, load_packages
from a13n_service.runs import checkpoints
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.checkpoints import TailPointer
from a13n_service.runs.claim import claim
from a13n_service.runs.display import Tail
from a13n_service.runs.execute import execute
from a13n_service.runs.platform_files import INSTANCE_ROOT, PlatformFiles, _mount
from a13n_service.runs.platform_tokens import RunAuthenticator
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.stream import stream_key
from a13n_service.runs.tables import RunRow
from a13n_service.settings import Database, LocalProvisioning, ProcessRole, Provisioning, Settings
from a13n_service.tenancy import credentials
from a13n_service.tenancy.authenticate import LocalAuthenticator, open_session, session_cookie, session_csrf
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
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy import util as sa_util
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine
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
    if not os.environ.get("A13N_CLOUD_BROWSER_TEST"):
        deselected = [item for item in items if item.path.name in _CLOUD_LIVE_FILES]
        if deselected:
            items[:] = [item for item in items if item.path.name not in _CLOUD_LIVE_FILES]
            config.hook.pytest_deselected(items=deselected)
    for item in items:
        if item.path.name in _ISOLATED_DB_FILES and not item.get_closest_marker("xdist_group"):
            item.add_marker(pytest.mark.xdist_group("isolated_db"))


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
BOOTSTRAPPED_TEMPLATE = "a13n_template_bootstrapped"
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


_TEMPLATE_CLONE_LOCK = 713001
_SHARED_POSTGRES_CONTAINER: PostgresContainer | None = None
_SHARED_POSTGRES_URL: str | None = None
_SHARED_REDIS_CONTAINER: RedisContainer | None = None
_SHARED_REDIS_BASE_URL: str | None = None

_XDIST_WORKER = os.environ.get("PYTEST_XDIST_WORKER")
if _XDIST_WORKER:
    from a13n_service.resources.egress_credentials import notifications as _egress_notifications

    _egress_notifications.CHANNEL = f"{_egress_notifications.CHANNEL}:{_XDIST_WORKER}"


def _start_postgres_container(*, shared: bool = False) -> PostgresContainer:
    size = "2g" if shared else "1g"
    max_connections = 600 if shared else 200
    shared_buffers = "512MB" if shared else "128MB"
    return (
        PostgresContainer("postgres:17-alpine", driver="psycopg")
        # `DROP DATABASE` waits until every backend acknowledges a barrier, and a backend left in password
        # authentication by a cancelled connect acknowledges it only at `authentication_timeout` (60 s).
        .with_env("POSTGRES_HOST_AUTH_METHOD", "trust")
        # A disposable cluster needs no crash safety; skipping fsync starts it seconds sooner.
        .with_env("POSTGRES_INITDB_ARGS", "--no-sync")
        .with_kwargs(tmpfs={"/var/lib/postgresql/data": f"rw,size={size}"})
        .with_command(
            "postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off "
            "-c wal_level=minimal -c max_wal_senders=0 -c track_counts=off "
            f"-c shared_buffers={shared_buffers} -c work_mem=16MB "
            f"-c checkpoint_timeout=1h -c max_wal_size=2GB -c autovacuum=off -c max_connections={max_connections}"
        )
    )


def _clone_database(connection: Any, name: str, template: str | None) -> None:
    if template is None:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
        return
    connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _TEMPLATE_CLONE_LOCK})
    try:
        connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
    finally:
        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _TEMPLATE_CLONE_LOCK})


def _build_template_database(base_url: str, admin: Engine) -> str:
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{TEMPLATE}"'))
    engine = create_engine(database_url(base_url, TEMPLATE))
    try:
        with engine.begin() as connection:
            OSS.metadata().create_all(connection)
            for statement in OSS.rules():
                connection.execute(text(statement))
            # The application checks the recorded head before serving; the template is at head by construction.
            connection.execute(text("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)"))
            for head in heads(OSS):
                connection.execute(text("INSERT INTO alembic_version VALUES (:head)"), {"head": head})
    finally:
        engine.dispose()
    return TEMPLATE


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node: Any) -> None:
    """Share one Postgres cluster (with prebuilt template) and one Redis instance across xdist workers."""
    global _SHARED_POSTGRES_CONTAINER, _SHARED_POSTGRES_URL, _SHARED_REDIS_CONTAINER, _SHARED_REDIS_BASE_URL
    args = list(node.config.args)
    if len(args) == 1 and not Path(args[0]).is_dir():
        return
    if _SHARED_POSTGRES_URL is None or _SHARED_REDIS_BASE_URL is None:
        pg = _start_postgres_container(shared=True)
        rd = RedisContainer("redis:8-alpine").with_command("redis-server --databases 64 --appendonly no")

        try:
            rd.start()
            rd_base = f"redis://{rd.get_container_host_ip()}:{rd.get_exposed_port(6379)}"
            pg.start()
            pg_url = pg.get_connection_url()
            admin = _admin(pg_url)
            try:
                _build_template_database(pg_url, admin)
            finally:
                admin.dispose()
        except BaseException:
            for c in (pg, rd):
                try:
                    c.stop()
                except Exception:
                    pass
            raise
        _SHARED_POSTGRES_CONTAINER = pg
        _SHARED_POSTGRES_URL = pg_url
        _SHARED_REDIS_CONTAINER = rd
        _SHARED_REDIS_BASE_URL = rd_base
    node.workerinput["shared_postgres_url"] = _SHARED_POSTGRES_URL
    node.workerinput["shared_template_ready"] = True
    node.workerinput["shared_redis_base_url"] = _SHARED_REDIS_BASE_URL


def pytest_sessionfinish(session: pytest.Session) -> None:
    global _SHARED_POSTGRES_CONTAINER, _SHARED_POSTGRES_URL, _SHARED_REDIS_CONTAINER, _SHARED_REDIS_BASE_URL
    if hasattr(session.config, "workerinput"):
        return
    pg = _SHARED_POSTGRES_CONTAINER
    rd = _SHARED_REDIS_CONTAINER
    _SHARED_POSTGRES_CONTAINER = None
    _SHARED_POSTGRES_URL = None
    _SHARED_REDIS_CONTAINER = None
    _SHARED_REDIS_BASE_URL = None
    for container in (pg, rd):
        if container is not None:
            container.stop()


@pytest.fixture(scope="session")
def postgres_url(request: pytest.FixtureRequest) -> Iterator[str]:
    workerinput = getattr(request.config, "workerinput", None)
    if workerinput and "shared_postgres_url" in workerinput:
        yield workerinput["shared_postgres_url"]
        return
    with _start_postgres_container(shared=False) as postgres:
        yield postgres.get_connection_url()


@pytest.fixture(scope="session")
def postgres_admin(postgres_url: str) -> Iterator[Engine]:
    engine = _admin(postgres_url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def template_database(request: pytest.FixtureRequest, postgres_url: str, postgres_admin: Engine) -> str:
    workerinput = getattr(request.config, "workerinput", None)
    if workerinput and workerinput.get("shared_template_ready"):
        return TEMPLATE
    return _build_template_database(postgres_url, postgres_admin)


class _DatabasePool:
    """Pre-clone scratch databases from the template and drop used databases on a background thread."""

    def __init__(self, postgres_url: str, template: str, *, size: int = 2, max_pending_drops: int = 6) -> None:
        self._postgres_url = postgres_url
        self._engine: Engine | None = None
        self._template = template
        self._size = size
        self._max_pending_drops = max_pending_drops
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._ready: deque[str] = deque()
        self._drop: deque[str] = deque()
        self._stop = False
        self._error: BaseException | None = None
        self._thread: threading.Thread | None = None

    def _ensure_started(self) -> None:
        if self._thread is None:
            self._engine = _admin(self._postgres_url)
            self._thread = threading.Thread(target=self._run, name="test-db-pool", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        assert self._engine is not None
        while True:
            with self._cond:
                while not self._stop and len(self._ready) >= self._size and not self._drop:
                    self._cond.wait()
                if self._stop:
                    return
                if self._drop and (len(self._ready) >= self._size or len(self._drop) >= self._max_pending_drops):
                    action = ("drop", self._drop.popleft())
                elif len(self._ready) < self._size:
                    action = ("create", f"t_{uuid4().hex}")
                else:
                    continue
            kind, name = action
            try:
                with self._engine.connect() as connection:
                    if kind == "create":
                        _clone_database(connection, name, self._template)
                    else:
                        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            except BaseException as exc:
                with self._cond:
                    if kind == "create":
                        self._error = exc
                    self._cond.notify_all()
                if kind == "create":
                    return
            else:
                if kind == "create":
                    with self._cond:
                        if self._stop:
                            self._drop.append(name)
                        else:
                            self._ready.append(name)
                        self._cond.notify_all()

    def acquire(self) -> str:
        with self._cond:
            self._ensure_started()
            while not self._ready and self._error is None and not self._stop:
                self._cond.wait()
            if self._error is not None:
                raise self._error
            name = self._ready.popleft()
            self._cond.notify_all()
            return name

    def release(self, name: str) -> None:
        with self._cond:
            self._ensure_started()
            self._drop.append(name)
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()
            thread = self._thread
            engine = self._engine
        if thread is not None:
            thread.join(timeout=0.1)
        if engine is not None:
            engine.dispose()


@pytest.fixture(scope="session")
def _isolated_postgres_url(request: pytest.FixtureRequest) -> Iterator[str]:
    """Dedicated Postgres for CREATE/DROP DATABASE & migration tests so DDL never stalls shared OLTP workers."""
    workerinput = getattr(request.config, "workerinput", None)
    if not (workerinput and "shared_postgres_url" in workerinput):
        yield request.getfixturevalue("postgres_url")
        return
    with _start_postgres_container(shared=False) as postgres:
        yield postgres.get_connection_url()


@pytest.fixture(scope="session")
def _isolated_postgres_admin(_isolated_postgres_url: str) -> Iterator[Engine]:
    engine = _admin(_isolated_postgres_url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def _isolated_template_database(
    request: pytest.FixtureRequest, _isolated_postgres_url: str, _isolated_postgres_admin: Engine
) -> str:
    workerinput = getattr(request.config, "workerinput", None)
    if not (workerinput and "shared_postgres_url" in workerinput):
        return request.getfixturevalue("template_database")
    return _build_template_database(_isolated_postgres_url, _isolated_postgres_admin)


@pytest.fixture(scope="session")
def _database_pool(_isolated_postgres_url: str, _isolated_template_database: str) -> Iterator[_DatabasePool]:
    pool = _DatabasePool(_isolated_postgres_url, _isolated_template_database, size=1)
    try:
        yield pool
    finally:
        pool.close()


_PREBOOTSTRAPPED: dict[str, tuple[Bootstrapped, str]] = {}
_FRESH_SCHEMA_DBS: set[str] = set()
_FRESH_OBJECTS_DBS: set[str] = set()
_AUTO_START_FIXTURES = frozenset({"service", "executing", "skill_service", "skill_executing"})
_BOOTSTRAPPED_FIXTURES = frozenset(
    {
        "service",
        "executing",
        "skill_service",
        "skill_executing",
        "tenant",
        "stored_tenant",
        "env",
    }
)
_UNBOOTSTRAPPED_FIXTURES = frozenset({"serve", "empty_database"})
_SESSION_LOOP: asyncio.AbstractEventLoop | None = None
_SESSION_REDIS_URL: str | None = None
_SHARED_WORKER_ENGINES: dict[tuple[Any, ...], AsyncEngine] = {}
_SHARED_ENGINE_IDS: set[int] = set()
_SHARED_REDIS_POOLS: dict[tuple[Any, ...], Any] = {}
_SHARED_REDIS_POOL_IDS: set[int] = set()
_SHARED_SCRIPTED_SERVER: tuple[Any, asyncio.Task[None], str, list[Any]] | None = None
_ISOLATED_DB_FILES = frozenset(
    {
        "test_app_database.py",
        "test_desktop_migration.py",
        "test_migrations.py",
        "test_plugin_post_run.py",
        "test_run_object_migration.py",
    }
)
WORKER_DB = f"a13n_worker_{os.environ.get('PYTEST_XDIST_WORKER', 'master')}"


class _WorkerDatabase:
    """One persistent worker database reset via single-roundtrip replica-mode DELETE (~2 ms) instead of CREATE/DROP."""

    def __init__(self, postgres_url: str, admin: Engine, template: str) -> None:
        self._postgres_url = postgres_url
        self._admin = admin
        self._template = template
        self.url = database_url(postgres_url, WORKER_DB)
        tables = list(OSS.metadata().sorted_tables)
        self._tables = tables
        self._delete_all_sql = "; ".join(f'DELETE FROM "{table.name}"' for table in tables)
        self._dirty = False
        self._create_fresh()
        self._engine = create_engine(self.url, pool_size=1, max_overflow=0)
        db = Database(url=SecretStr(self.url), auto_migrate=False)

        async def seed() -> tuple[Bootstrapped, str]:
            storage = open_storage(db)
            try:
                bootstrapped = await bootstrap(storage, BootstrapInput(email=EMAIL, password=SecretStr(PASSWORD)))
                async with transaction(storage) as session:
                    secret = await open_session(session, bootstrapped.principal_id, seconds=86400 * 365)
                return bootstrapped, secret
            finally:
                await storage.close()

        with ThreadPoolExecutor(max_workers=1) as executor:
            self.bootstrapped, self.session_secret = executor.submit(asyncio.run, seed()).result()
        self._seed_rows: list[tuple[Any, list[dict[str, Any]]]] = []
        with self._engine.connect() as conn:
            for table in tables:
                rows = [dict(row._mapping) for row in conn.execute(table.select())]
                if rows:
                    self._seed_rows.append((table, rows))
        self._seeded = True

    def _create_fresh(self) -> None:
        with self._admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{WORKER_DB}" WITH (FORCE)'))
            _clone_database(conn, WORKER_DB, self._template)

    def _reset(self, *, bootstrapped: bool) -> None:
        with self._engine.begin() as conn:
            conn.execute(text("SET LOCAL session_replication_role = 'replica'"))
            conn.execute(text("SET LOCAL lock_timeout = '3s'"))
            if self._dirty or (self._seeded and not bootstrapped):
                conn.execute(text(self._delete_all_sql))
                self._dirty = False
                self._seeded = False
            if bootstrapped and not self._seeded:
                for table, rows in self._seed_rows:
                    conn.execute(table.insert(), rows)
                self._seeded = True

    def prepare(self, *, bootstrapped: bool) -> str:
        if not self._dirty and self._seeded == bootstrapped:
            self._dirty = True
            return self.url
        try:
            self._reset(bootstrapped=bootstrapped)
        except Exception:
            _SHARED_WORKER_ENGINES.clear()
            _SHARED_ENGINE_IDS.clear()
            self._engine.dispose()
            self._create_fresh()
            self._engine = create_engine(self.url, pool_size=1, max_overflow=0)
            self._dirty = False
            self._seeded = False
            if bootstrapped:
                self._reset(bootstrapped=True)
        self._dirty = True
        return self.url

    def close(self) -> None:
        self._engine.dispose()


@pytest.fixture(scope="session")
def _worker_database(
    postgres_url: str,
    postgres_admin: Engine,
    template_database: str,
    _cheap_password_hashing: None,
) -> Iterator[_WorkerDatabase]:
    worker_db = _WorkerDatabase(postgres_url, postgres_admin, template_database)
    try:
        yield worker_db
    finally:
        worker_db.close()


def _scratch_database(
    postgres_url: str, admin: Engine, template: str | None, pool: _DatabasePool | None = None
) -> Iterator[Database]:
    if template is not None and pool is not None:
        name = pool.acquire()
        try:
            yield Database(url=SecretStr(database_url(postgres_url, name)), auto_migrate=False)
        finally:
            pool.release(name)
        return
    name = f"t_{uuid4().hex}"
    with admin.connect() as connection:
        _clone_database(connection, name, template)
    try:
        yield Database(url=SecretStr(database_url(postgres_url, name)), auto_migrate=False)
    finally:
        if pool is not None:
            pool.release(name)
        else:
            with admin.connect() as connection:
                connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture
def empty_database(
    _isolated_postgres_url: str, _isolated_postgres_admin: Engine, _database_pool: _DatabasePool
) -> Iterator[Database]:
    """A database without schema, for migration tests."""
    yield from _scratch_database(_isolated_postgres_url, _isolated_postgres_admin, None, _database_pool)


@pytest.fixture
def database(request: pytest.FixtureRequest) -> Iterator[Database]:
    fixtures = frozenset(request.fixturenames)
    needs_isolated = request.path.name in _ISOLATED_DB_FILES or "empty_database" in fixtures
    auto_start = bool(fixtures & _AUTO_START_FIXTURES) and not needs_isolated
    if needs_isolated:
        yield from _scratch_database(
            request.getfixturevalue("_isolated_postgres_url"),
            request.getfixturevalue("_isolated_postgres_admin"),
            request.getfixturevalue("_isolated_template_database"),
            request.getfixturevalue("_database_pool"),
        )
        return
    worker_database: _WorkerDatabase = request.getfixturevalue("_worker_database")
    bootstrapped = (
        bool(fixtures & _BOOTSTRAPPED_FIXTURES) or any(name.endswith("_http") for name in fixtures)
    ) and not (fixtures & _UNBOOTSTRAPPED_FIXTURES)
    url = worker_database.prepare(bootstrapped=bootstrapped)
    if bootstrapped:
        _PREBOOTSTRAPPED[url] = (worker_database.bootstrapped, worker_database.session_secret)
    if auto_start:
        _FRESH_SCHEMA_DBS.add(url)
        _FRESH_OBJECTS_DBS.add(url)
    try:
        yield Database(url=SecretStr(url), auto_migrate=False)
    finally:
        _PREBOOTSTRAPPED.pop(url, None)
        _FRESH_SCHEMA_DBS.discard(url)
        _FRESH_OBJECTS_DBS.discard(url)


@pytest.fixture(scope="session")
def redis_url(request: pytest.FixtureRequest) -> Iterator[str]:
    global _SESSION_REDIS_URL
    workerinput = getattr(request.config, "workerinput", None)
    if workerinput and "shared_redis_base_url" in workerinput:
        wid = str(workerinput.get("workerid", "gw0"))
        suffix = wid.removeprefix("gw")
        db_index = int(suffix) % 64 if suffix.isdigit() else 0
        url = f"{workerinput['shared_redis_base_url']}/{db_index}"
        _SESSION_REDIS_URL = url
        try:
            yield url
        finally:
            _SESSION_REDIS_URL = None
        return
    # One Redis for the session; fixtures that use it flush it first.
    with RedisContainer("redis:8-alpine") as redis:
        url = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"
        _SESSION_REDIS_URL = url
        try:
            yield url
        finally:
            _SESSION_REDIS_URL = None


@pytest.fixture(scope="session", autouse=True)
def _shared_event_loop() -> Iterator[None]:
    """Keep one asyncio event loop alive per worker so warm DB/Redis pools survive across tests."""
    global _SESSION_LOOP, _SHARED_SCRIPTED_SERVER
    from anyio.pytest_plugin import get_runner

    with get_runner("asyncio", {}) as runner:
        loop = runner.get_loop() if hasattr(runner, "get_loop") else None
        _SESSION_LOOP = loop
        try:
            yield
        finally:
            engines = list(_SHARED_WORKER_ENGINES.values())
            _SHARED_WORKER_ENGINES.clear()
            _SHARED_ENGINE_IDS.clear()
            redis_pools = list(_SHARED_REDIS_POOLS.values())
            _SHARED_REDIS_POOLS.clear()
            _SHARED_REDIS_POOL_IDS.clear()
            scripted_server = _SHARED_SCRIPTED_SERVER
            _SHARED_SCRIPTED_SERVER = None
            _SESSION_LOOP = None
            if (engines or redis_pools or scripted_server is not None) and loop is not None and not loop.is_closed():

                async def _close_all() -> None:
                    if scripted_server is not None:
                        server, task, _, _ = scripted_server
                        server.should_exit = True
                        server._exit.set()
                        try:
                            await asyncio.wait_for(task, timeout=1.0)
                        except Exception:
                            task.cancel()
                            await asyncio.gather(task, return_exceptions=True)
                    for engine in engines:
                        await engine.dispose()
                    for pool in redis_pools:
                        try:
                            await pool.disconnect()
                        except Exception:
                            pass

                loop.run_until_complete(_close_all())


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _CachedPasswordHasher:
    """Reuse one valid Argon2id hash for the default test password; run real Argon2 for all other inputs."""

    def __init__(self) -> None:
        self._inner = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
        self._default_hash = self._inner.hash(PASSWORD)

    def hash(self, password: str) -> str:
        if password == PASSWORD:
            return self._default_hash
        return self._inner.hash(password)

    def verify(self, hash: str, password: str) -> bool:
        if hash == self._default_hash and password == PASSWORD:
            return True
        return self._inner.verify(hash, password)

    def check_needs_rehash(self, hash: str) -> bool:
        return self._inner.check_needs_rehash(hash)


@pytest.fixture(scope="session", autouse=True)
def _cheap_password_hashing() -> Iterator[None]:
    """Minimal Argon2 cost: a default-cost hash takes tens of milliseconds of CPU, and most tests log in."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(credentials, "_HASHER", _CachedPasswordHasher())
        yield


_SWEEP_PROFILE: ContextVar[str | None] = ContextVar("_test_sweep_profile", default=None)
_HOT_EXECUTING_SWEEPS = frozenset({"advance_threads", "deliver_outbox"})
_WARM_EXECUTING_SWEEPS = frozenset(
    {"expire_leases", "realtime_cleanup", "reconcile_tool_executions", "reconcile_compactions"}
)


@pytest.fixture(scope="session", autouse=True)
def _cache_static_runtime_components() -> Iterator[None]:
    """Cache immutable provider registries and read-only platform file mounts across tests in this worker."""
    real_registry = app_module._registry
    real_open_platform_files = app_module.open_platform_files
    real_discover_apps = app_module.discover_apps
    real_version = app_module.version
    real_validate_artifacts = app_module.validate_artifact_catalog
    real_plugin_catalog = app_module.build_harness_plugin_factory_catalog
    real_check_schema = app_module.check_schema
    real_require_current = app_module.require_current
    real_open_assets = app_module.open_assets
    real_run_official_catalog = app_module.run_official_catalog
    real_run_sweeps = app_module.run_sweeps
    real_create_async_engine = db_module.create_async_engine
    real_storage_close = db_module.Storage.close
    oss_heads = tuple(sorted(heads(OSS)))
    from datetime import timedelta

    from a13n_harness import mcp as harness_mcp_module
    from a13n_service import platform_tools as platform_tools_module
    from a13n_service.migrations import runner as migration_runner_module
    from a13n_service.providers.environment import native as native_env_module
    from a13n_service.runs import mailbox as mailbox_module
    from a13n_service.runs import seal as seal_module
    from a13n_service.runs import search as search_module
    from a13n_service.runs.environments import execution as env_execution_module
    from a13n_service.runs.environments.clients import routing as client_routing_module
    from a13n_service.runs.worker import Worker as WorkerClass
    from pydantic_ai import models as pydantic_ai_models_module
    from redis.asyncio import BlockingConnectionPool as AsyncBlockingConnectionPool
    from redis.asyncio import ConnectionPool as AsyncConnectionPool
    from redis.asyncio import Redis as AsyncRedis

    real_search_init = search_module.initialize
    real_runner_heads = migration_runner_module.heads
    real_mailbox_init = mailbox_module.Mailbox.__init__
    real_platform_tool_init = platform_tools_module.PlatformTool.__init__
    real_customize_tool_def = pydantic_ai_models_module._customize_tool_def
    real_customize_output_object = pydantic_ai_models_module._customize_output_object
    platform_tool_schemas: dict[type[Any], str] = {}
    tool_schema_cache: dict[tuple[type[Any], str, bool | None], tuple[str, bool | None]] = {}
    output_schema_cache: dict[tuple[type[Any], str, bool | None], tuple[str, bool | None]] = {}

    def cached_customize_tool_def(transformer: type[Any], tool_def: Any) -> Any:
        try:
            raw = json.dumps(tool_def.parameters_json_schema, sort_keys=True)
        except TypeError:
            return real_customize_tool_def(transformer, tool_def)
        key = (transformer, raw, tool_def.strict)
        cached = tool_schema_cache.get(key)
        if cached is not None:
            return replace(tool_def, parameters_json_schema=json.loads(cached[0]), strict=cached[1])
        result = real_customize_tool_def(transformer, tool_def)
        try:
            tool_schema_cache[key] = (json.dumps(result.parameters_json_schema), result.strict)
        except TypeError:
            pass
        return result

    def cached_customize_output_object(transformer: type[Any], output_object: Any) -> Any:
        try:
            raw = json.dumps(output_object.json_schema, sort_keys=True)
        except TypeError:
            return real_customize_output_object(transformer, output_object)
        key = (transformer, raw, output_object.strict)
        cached = output_schema_cache.get(key)
        if cached is not None:
            return replace(output_object, json_schema=json.loads(cached[0]), strict=cached[1])
        result = real_customize_output_object(transformer, output_object)
        try:
            output_schema_cache[key] = (json.dumps(result.json_schema), result.strict)
        except TypeError:
            pass
        return result

    def _redis_pool_key(kind: str, url: str, kw: dict[str, Any]) -> tuple[Any, ...] | None:
        if url != _SESSION_REDIS_URL or _SESSION_LOOP is None:
            return None
        try:
            if asyncio.get_running_loop() is not _SESSION_LOOP:
                return None
        except RuntimeError:
            return None
        retry = kw.get("retry")
        retry_key = (
            None
            if retry is None
            else (type(retry), getattr(retry, "_retries", None), type(getattr(retry, "_backoff", None)))
        )
        return (
            kind,
            url,
            kw.get("decode_responses", False),
            kw.get("socket_timeout"),
            kw.get("socket_connect_timeout"),
            kw.get("max_connections"),
            kw.get("timeout"),
            retry_key,
        )

    _standard_redis_kwargs = frozenset(
        {"decode_responses", "socket_timeout", "socket_connect_timeout", "retry", "max_connections", "timeout"}
    )

    class _PooledBlockingConnectionPool(AsyncBlockingConnectionPool):
        @classmethod
        def from_url(cls, url: str, **kwargs: Any) -> AsyncBlockingConnectionPool:
            if kwargs.keys() <= _standard_redis_kwargs:
                key = _redis_pool_key("blocking", url, kwargs)
                if key is not None:
                    pool = _SHARED_REDIS_POOLS.get(key)
                    if pool is None:
                        pool = AsyncBlockingConnectionPool.from_url(url, **kwargs)
                        _SHARED_REDIS_POOLS[key] = pool
                        _SHARED_REDIS_POOL_IDS.add(id(pool))
                    return pool
            return AsyncBlockingConnectionPool.from_url(url, **kwargs)

    class _PooledAsyncRedis(AsyncRedis):
        @classmethod
        def from_url(cls, url: str, **kwargs: Any) -> AsyncRedis:
            if kwargs.keys() <= _standard_redis_kwargs:
                key = _redis_pool_key("standard", url, kwargs)
                if key is not None:
                    pool = _SHARED_REDIS_POOLS.get(key)
                    if pool is None:
                        pool = AsyncConnectionPool.from_url(url, **kwargs)
                        _SHARED_REDIS_POOLS[key] = pool
                        _SHARED_REDIS_POOL_IDS.add(id(pool))
                    return AsyncRedis(connection_pool=pool)
            return AsyncRedis.from_url(url, **kwargs)

        @classmethod
        def from_pool(cls, connection_pool: Any) -> AsyncRedis:
            if id(connection_pool) in _SHARED_REDIS_POOL_IDS:
                return AsyncRedis(connection_pool=connection_pool)
            return AsyncRedis.from_pool(connection_pool)

    async def fast_mcp_sleep(_seconds: float) -> None:
        await asyncio.sleep(0.01)

    def fast_recovery_delay(attempts: int) -> timedelta:
        return timedelta(milliseconds=10 * min(60, 2 ** max(0, attempts - 1)))

    registry_cache: dict[tuple[Any, ...], Any] = {}
    cached_registry_ids: set[int] = set()
    platform_cache: dict[tuple[int, tuple[str, ...]], PlatformFiles] = {}
    temp_dirs: list[TemporaryDirectory[str]] = []
    discovered_apps_cache: tuple[Any, ...] | None = None
    version_cache: dict[str, str] = {}
    validated_artifacts: set[tuple[str, ...]] = set()
    plugin_catalog_cache: dict[tuple[str, ...], Any] = {}
    search_initialized = False
    dialect_cache: dict[tuple[str, str | None, int | None], Any] = {}
    shared_compiled_cache: Any = sa_util.LRUCache(4096)
    standard_engine_kwargs = frozenset({"pool_size", "max_overflow", "pool_timeout", "connect_args"})

    def cached_create_async_engine(url: Any, **kw: Any) -> AsyncEngine:
        parsed = make_url(url)
        if parsed.drivername == "postgresql+psycopg" and kw.keys() <= standard_engine_kwargs:
            share_key: tuple[Any, ...] | None = None
            if parsed.database == WORKER_DB and _SESSION_LOOP is not None:
                try:
                    running_loop = asyncio.get_running_loop()
                except RuntimeError:
                    running_loop = None
                if running_loop is _SESSION_LOOP:
                    connect_args = kw.get("connect_args") or {}
                    share_key = (
                        parsed.render_as_string(hide_password=False),
                        kw.get("pool_size", 5),
                        kw.get("max_overflow", 10),
                        kw.get("pool_timeout", 30),
                        tuple(sorted(connect_args.items())),
                    )
                    shared = _SHARED_WORKER_ENGINES.get(share_key)
                    if shared is not None:
                        return shared
            key = (parsed.drivername, parsed.host, parsed.port)
            dialect = dialect_cache.get(key)
            if dialect is not None and dialect.server_version_info is not None:
                cargs, cparams = dialect.create_connect_args(parsed)
                connect_args = kw.get("connect_args")
                merged = {**cparams, **connect_args} if connect_args else cparams
                creator = partial(dialect.connect, *cargs, **merged)
                pool_cls = dialect.get_pool_class(parsed)
                pool = pool_cls(
                    creator,
                    dialect=dialect,
                    pool_size=kw.get("pool_size", 5),
                    max_overflow=kw.get("max_overflow", 10),
                    timeout=kw.get("pool_timeout", 30),
                )
                pool._dialect = dialect
                sync_engine = Engine(pool, dialect, parsed)
                sync_engine._compiled_cache = shared_compiled_cache
                do_on_connect = dialect.on_connect_url(parsed)
                if do_on_connect is not None:
                    event.listen(pool, "connect", lambda dbapi_conn, _rec, fn=do_on_connect: fn(dbapi_conn))
                builtin_on_connect = dialect._builtin_onconnect()
                if builtin_on_connect is not None:
                    event.listen(pool, "connect", builtin_on_connect)
                engine = AsyncEngine(sync_engine)
            else:
                engine = real_create_async_engine(url, **kw)
                engine.sync_engine._compiled_cache = shared_compiled_cache
                dialect_cache[key] = engine.sync_engine.dialect
            if share_key is not None:
                _SHARED_WORKER_ENGINES[share_key] = engine
                _SHARED_ENGINE_IDS.add(id(engine))
            return engine
        return real_create_async_engine(url, **kw)

    async def fast_storage_close(self: Storage) -> None:
        if id(self.engine) in _SHARED_ENGINE_IDS:
            return
        await real_storage_close(self)

    def cached_discover_apps() -> tuple[Any, ...]:
        nonlocal discovered_apps_cache
        if discovered_apps_cache is None:
            discovered_apps_cache = real_discover_apps()
        return discovered_apps_cache

    def cached_version(distribution_name: str) -> str:
        cached = version_cache.get(distribution_name)
        if cached is None:
            cached = real_version(distribution_name)
            version_cache[distribution_name] = cached
        return cached

    def cached_validate_artifacts(tools: tuple[Any, ...]) -> None:
        key = tuple(getattr(tool, "name", str(id(tool))) for tool in tools)
        if key not in validated_artifacts:
            real_validate_artifacts(tools)
            validated_artifacts.add(key)

    def cached_plugin_catalog(*, plugin_keys: Sequence[str] = (), **kwargs: Any) -> Any:
        if kwargs:
            return real_plugin_catalog(plugin_keys=plugin_keys, **kwargs)
        key = tuple(plugin_keys)
        cached = plugin_catalog_cache.get(key)
        if cached is None:
            cached = real_plugin_catalog(plugin_keys=key)
            plugin_catalog_cache[key] = cached
        return cached

    def cached_search_init() -> None:
        nonlocal search_initialized
        if not search_initialized:
            real_search_init()
            search_initialized = True

    def cached_registry(distribution: Distribution, config: Settings):
        if distribution.providers == OSS.providers:
            key = (
                config.provisioning.local.enabled,
                config.environments.model_dump_json(),
                config.browsers.model_dump_json(),
                config.providers.response_bytes,
                config.providers.auto_prompt_cache.model_dump_json(),
            )
            cached = registry_cache.get(key)
            if cached is not None:
                return cached
            result = real_registry(distribution, config)
            registry_cache[key] = result
            cached_registry_ids.add(id(result))
            return result
        return real_registry(distribution, config)

    @asynccontextmanager
    async def cached_open_platform_files(registry: Any, settings: Settings) -> AsyncGenerator[PlatformFiles]:
        if id(registry) not in cached_registry_ids:
            async with real_open_platform_files(registry, settings) as files:
                yield files
            return
        cache_key = (id(registry), settings.plugins.keys)
        cached = platform_cache.get(cache_key)
        if cached is None:
            instance = {
                "providers": {
                    kind: list_provider_types(registry, kind).model_dump(mode="json")
                    for kind in ("model", "environment", "connector", "web")
                },
                "toolsets": toolset_catalog().model_dump(mode="json"),
                "plugins": list(settings.plugins.keys),
            }
            catalog_bytes = json.dumps(instance, indent=2).encode()
            skills = load_packages(catalog_bytes)
            directory = TemporaryDirectory(prefix="a13n-platform-cached-")
            temp_dirs.append(directory)
            root = Path(directory.name)
            (root / "catalog.json").write_bytes(catalog_bytes)
            cached = PlatformFiles(
                mounts={
                    "builtin-skills": _mount(PACKAGE_ROOT, "/platform-skills"),
                    "builtin-instance": _mount(root, INSTANCE_ROOT),
                },
                skills=skills,
            )
            platform_cache[cache_key] = cached
        yield cached

    def fast_open_assets(
        stack: AsyncExitStack, apps: Any, dev_app: str | None, dev_assets: Path | None
    ) -> dict[str, Any]:
        if not apps.apps and dev_app is None and dev_assets is None:
            return {}
        return real_open_assets(stack, apps, dev_app, dev_assets)

    async def fast_run_official_catalog(policy: Any) -> None:
        if os.environ.get("A13N_OFFICIAL_MODELS_AUTO_UPDATE") == "0":
            return
        await real_run_official_catalog(policy)

    async def fast_check_schema(storage: Storage, expected: tuple[str, ...]) -> None:
        url = storage.engine.url.render_as_string(hide_password=False)
        if url in _FRESH_SCHEMA_DBS and tuple(sorted(expected)) == oss_heads:
            _FRESH_SCHEMA_DBS.discard(url)
            return
        await real_check_schema(storage, expected)

    async def fast_require_current(storage: Storage) -> None:
        url = storage.engine.url.render_as_string(hide_password=False)
        if url in _FRESH_OBJECTS_DBS:
            _FRESH_OBJECTS_DBS.discard(url)
            return
        await real_require_current(storage)

    async def paced_run_sweeps(sweeps: Sequence[Any]) -> None:
        profile = _SWEEP_PROFILE.get()
        if profile == "control":
            import time as _time

            from a13n_service.infra.sweeps import DEADLINE, LAST_SUCCESS

            now_s = _time.time()
            for sweep in sweeps:
                LAST_SUCCESS.set(now_s, {"sweep": sweep.name})
                DEADLINE.set(3 * (max(sweep.every, 3600.0) + sweep.timeout), {"sweep": sweep.name})
            await asyncio.Event().wait()
            return
        if profile == "executing":
            paced = []
            for sweep in sweeps:
                if sweep.name in _HOT_EXECUTING_SWEEPS:
                    paced.append(replace(sweep, every=min(sweep.every, 0.04)))
                elif sweep.name in _WARM_EXECUTING_SWEEPS:
                    paced.append(replace(sweep, every=max(sweep.every, 0.2)))
                else:
                    paced.append(replace(sweep, every=max(sweep.every, 3600.0)))
            sweeps = paced
        await real_run_sweeps(sweeps)

    def cached_runner_heads(distribution: Distribution) -> tuple[str, ...]:
        if distribution.migrations == OSS.migrations:
            return oss_heads
        return real_runner_heads(distribution)

    async def paced_recover_shells(self: Any) -> None:
        while not self.stopping:
            try:
                await self.runtime.executions.recover(self.id)
            except Exception:
                pass
            await asyncio.sleep(max(0.5, self.runtime.settings.worker.scan_seconds))

    def paced_mailbox_init(self: Any, storage: Storage, *, interval: float) -> None:
        if _SWEEP_PROFILE.get() == "executing":
            interval = max(interval, 0.25)
        real_mailbox_init(self, storage, interval=interval)

    def cached_platform_tool_init(self: Any, contract: Any, app: FastAPI) -> None:
        cached = platform_tool_schemas.get(contract.inputs)
        if cached is None:
            real_platform_tool_init(self, contract, app)
            platform_tool_schemas[contract.inputs] = json.dumps(self.parameters)
            return
        from fastmcp.tools import Tool as FastMCPTool
        from mcp.types import ToolAnnotations

        FastMCPTool.__init__(
            self,
            name=contract.name,
            description=contract.description
            + (
                " Never automatically retry a write after an unknown outcome; read the resource to reconcile it."
                if contract.effect == "write"
                else ""
            ),
            parameters=json.loads(cached),
            annotations=ToolAnnotations(
                read_only_hint=contract.effect == "read",
                destructive_hint=contract.effect == "write",
                idempotent_hint=False,
                open_world_hint=True,
            ),
            meta={platform_tools_module.PLATFORM_METADATA: {"group": contract.group, "effect": contract.effect}},
        )
        self._contract = contract
        self._app = app

    from a13n_harness.tools.identity import TOOL_IDENTITY_KEY as _TOOL_IDENTITY_KEY
    from a13n_service.runs import platform_tools as _runs_platform_tools_module
    from pydantic_ai.exceptions import UserError as _UserError
    from pydantic_ai.models import Model as _PydanticModel
    from pydantic_ai.models import ModelRequestParameters as _ModelRequestParameters

    platform_compat_ok: set[tuple[Any, ...]] = set()
    real_platform_toolset_get_tools = _runs_platform_tools_module.PlatformToolset.get_tools

    async def fast_platform_toolset_get_tools(self: Any, ctx: Any) -> dict[str, Any]:
        model = ctx.model
        is_model = isinstance(model, _PydanticModel)
        prepare_fn = getattr(type(model), "prepare_request", None) if is_model else None
        if not is_model or "prepare_request" in getattr(model, "__dict__", {}):
            return await real_platform_toolset_get_tools(self, ctx)
        profile_id = id(getattr(model, "profile", None))
        result: dict[str, Any] = {}
        for name, tool in (await self.wrapped.get_tools(ctx)).items():
            if name in self.tools:
                td = tool.tool_def
                try:
                    cache_key = (
                        type(model),
                        prepare_fn,
                        profile_id,
                        td.name,
                        td.description,
                        json.dumps(td.parameters_json_schema, sort_keys=True),
                        td.strict,
                        td.kind,
                    )
                except TypeError:
                    cache_key = None
                if cache_key is None or cache_key not in platform_compat_ok:
                    try:
                        model.prepare_request(None, _ModelRequestParameters(function_tools=[td]))
                    except (ValueError, TypeError, RecursionError, _UserError) as error:
                        raise _UserError(
                            f"Platform tool {name} schema is incompatible with the selected model at parameters: {error}"
                        ) from error
                    if cache_key is not None:
                        platform_compat_ok.add(cache_key)
                metadata = {**(tool.tool_def.metadata or {}), _TOOL_IDENTITY_KEY: self.tools[name]}
                result[name] = replace(tool, tool_def=replace(tool.tool_def, metadata=metadata))
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app_module, "_registry", cached_registry)
        patch.setattr(app_module, "open_platform_files", cached_open_platform_files)
        patch.setattr(app_module, "discover_apps", cached_discover_apps)
        patch.setattr(app_module, "version", cached_version)
        patch.setattr(app_module, "validate_artifact_catalog", cached_validate_artifacts)
        patch.setattr(app_module, "build_harness_plugin_factory_catalog", cached_plugin_catalog)
        patch.setattr(app_module, "check_schema", fast_check_schema)
        patch.setattr(app_module, "require_current", fast_require_current)
        patch.setattr(app_module, "open_assets", fast_open_assets)
        patch.setattr(app_module, "run_official_catalog", fast_run_official_catalog)
        patch.setattr(app_module, "run_sweeps", paced_run_sweeps)
        patch.setattr(WorkerClass, "_recover_shells", paced_recover_shells)
        patch.setattr(mailbox_module.Mailbox, "__init__", paced_mailbox_init)
        patch.setattr(platform_tools_module.PlatformTool, "__init__", cached_platform_tool_init)
        patch.setattr(_runs_platform_tools_module.PlatformToolset, "get_tools", fast_platform_toolset_get_tools)
        patch.setattr(pydantic_ai_models_module, "_customize_tool_def", cached_customize_tool_def)
        patch.setattr(pydantic_ai_models_module, "_customize_output_object", cached_customize_output_object)
        patch.setattr(harness_mcp_module, "sleep", fast_mcp_sleep)
        patch.setattr(seal_module, "recovery_delay", fast_recovery_delay)
        patch.setattr(native_env_module, "_DELETE_POLL_SECONDS", 0.02)
        patch.setattr(env_execution_module, "_POLL_SECONDS", 0.2)
        patch.setattr(db_module, "create_async_engine", cached_create_async_engine)
        patch.setattr(db_module.Storage, "close", fast_storage_close)
        patch.setattr(app_module, "Redis", _PooledAsyncRedis)
        patch.setattr(app_module, "BlockingConnectionPool", _PooledBlockingConnectionPool)
        patch.setattr(client_routing_module, "Redis", _PooledAsyncRedis)
        patch.setattr(search_module, "initialize", cached_search_init)
        patch.setattr(migration_runner_module, "heads", cached_runner_heads)
        try:
            yield
        finally:
            for directory in temp_dirs:
                directory.cleanup()


_SYNC_REDIS: dict[str, sync_redis.Redis] = {}


@pytest.fixture(scope="session", autouse=True)
def _close_sync_redis() -> Iterator[None]:
    yield
    for client in _SYNC_REDIS.values():
        client.close()
    _SYNC_REDIS.clear()


@pytest.fixture
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Removes inherited `A13N_` variables, which loading settings refuses, such as the impact recorder's."""
    for name in list(os.environ):
        if name.startswith("A13N_"):
            monkeypatch.delenv(name)


_MONITORING_ENABLED_FILES = frozenset(
    {
        "test_app_fixture.py",
        "test_cli.py",
        "test_environments.py",
        "test_environments_envd.py",
        "test_observability.py",
        "test_settings.py",
    }
)


@pytest.fixture
def settings(request: pytest.FixtureRequest, database: Database, redis_url: str, tmp_path: Path) -> Settings:
    fname = request.path.name
    monitoring_enabled = fname.startswith("test_monitoring") or fname in _MONITORING_ENABLED_FILES
    return Settings(
        database=database,
        redis={"url": redis_url},
        objects={"root": tmp_path / "objects"},
        encryption={"active_key_id": "test", "keys": {"test": base64.b64encode(b"k" * 32).decode()}},
        providers={"require_https": False},
        control={"stream_refresh_seconds": 0.1, "update_notices_enabled": False},
        worker={"scan_seconds": 0.05, "authority_seconds": 0.05},
        monitoring={"enabled": monitoring_enabled},
        # On a loaded machine an application's first connection can take longer than the default 2 s startup check.
        server={"readiness_timeout": 30},
    )


async def _flush_redis(settings: Settings) -> None:
    # Test isolation is setup, not a best-effort application operation. Clear the database before starting
    # background consumers, with the same loaded-runner budget as the fixture's startup check.
    url = settings.redis.url.get_secret_value()
    client = _SYNC_REDIS.get(url)
    if client is None:
        client = sync_redis.Redis.from_url(url, socket_timeout=30, socket_connect_timeout=30)
        _SYNC_REDIS[url] = client
    client.flushdb()


@pytest.fixture
async def runtime(settings: Settings) -> AsyncIterator[Runtime]:
    await _flush_redis(settings)
    async with AsyncExitStack() as stack:
        runtime = await open_runtime(stack, OSS, settings, executes=False)
        yield runtime


@pytest.fixture
async def tenant(runtime: Runtime) -> Bootstrapped:
    pre = _PREBOOTSTRAPPED.pop(runtime.settings.database.url.get_secret_value(), None)
    if pre is not None:
        return pre[0]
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


_DEFAULT_LIFESPAN_TYPE = type(APIRouter().lifespan_context)
_ACTIVE_APP: ContextVar[FastAPI | None] = ContextVar("_test_active_app", default=None)


class _DynamicOverridesApp(FastAPI):
    """Compile APIRoutes once per worker while routing dependency_overrides to the active request's app."""

    @property
    def dependency_overrides(self) -> dict[Any, Any]:  # type: ignore[override]
        app = _ACTIVE_APP.get()
        return app.dependency_overrides if app is not None else {}

    @dependency_overrides.setter
    def dependency_overrides(self, value: dict[Any, Any]) -> None:  # type: ignore[override]
        pass


_COMPILER_APPS: dict[tuple[Any, ...], _DynamicOverridesApp] = {}
_COMPILED_ROUTES: dict[
    tuple[int, int, tuple[Any, ...], Callable[[FastAPI, APIRouter], None]],
    tuple[weakref.ref[APIRoute], weakref.ref[APIRouter], BaseRoute],
] = {}


def _unwrap_default(value: Any) -> Any:
    return value.value if hasattr(value, "value") and type(value).__name__ == "DefaultPlaceholder" else value


class _LazyRoute(BaseRoute):
    """Defer and cache FastAPI route compilation once per worker across test apps."""

    __slots__ = ("_app", "_compiled", "_declared", "_include", "_router")

    def __init__(
        self,
        app: FastAPI,
        router: APIRouter,
        declared: APIRoute,
        include: Callable[[FastAPI, APIRouter], None],
    ) -> None:
        self._app = app
        self._router = router
        self._declared = declared
        self._compiled: BaseRoute | None = None
        self._include = include

    @property
    def path(self) -> str:
        return self._declared.path

    @property
    def name(self) -> str:
        return self._declared.name

    @property
    def methods(self) -> set[str] | None:
        return self._declared.methods

    def _compile(self) -> BaseRoute:
        if self._compiled is None:
            declared = self._declared
            router = self._router
            app_router = self._app.router
            app_key = (
                app_router.route_class,
                _unwrap_default(app_router.default_response_class),
                _unwrap_default(app_router.generate_unique_id_function),
                _unwrap_default(app_router.strict_content_type),
            )
            cache_key = (id(declared), id(router), app_key, self._include)
            entry = _COMPILED_ROUTES.get(cache_key)
            if entry is not None and entry[0]() is declared and entry[1]() is router:
                self._compiled = entry[2]
                return entry[2]
            compiler = _COMPILER_APPS.get(app_key)
            if compiler is None:
                compiler = _DynamicOverridesApp(
                    default_response_class=app_router.default_response_class,
                    generate_unique_id_function=app_router.generate_unique_id_function,
                    strict_content_type=app_router.strict_content_type,
                )
                compiler.router.route_class = app_router.route_class
                _COMPILER_APPS[app_key] = compiler
            single = APIRouter(
                routes=[declared],
                route_class=router.route_class,
                default_response_class=router.default_response_class,
                generate_unique_id_function=router.generate_unique_id_function,
                strict_content_type=router.strict_content_type,
                dependencies=router.dependencies,
            )
            start = len(compiler.router.routes)
            lifespan = compiler.router.lifespan_context
            self._include(compiler, single)
            compiled = compiler.router.routes[start:]
            del compiler.router.routes[start:]
            compiler.router.lifespan_context = lifespan
            assert len(compiled) == 1
            route = compiled[0]
            _COMPILED_ROUTES[cache_key] = (weakref.ref(declared), weakref.ref(router), route)
            weakref.finalize(declared, _COMPILED_ROUTES.pop, cache_key, None)
            self._compiled = route
        return self._compiled

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        return self._declared.matches(scope)

    def url_path_for(self, name: str, /, **path_params: Any) -> URLPath:
        return self._declared.url_path_for(name, **path_params)

    async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = _ACTIVE_APP.set(self._app)
        try:
            await self._compile().handle(scope, receive, send)
        finally:
            _ACTIVE_APP.reset(token)


def _install_lazy_router(app: FastAPI, router: APIRouter, include: Callable[[FastAPI, APIRouter], None]) -> None:
    if (
        type(router.lifespan_context) is not _DEFAULT_LIFESPAN_TYPE
        or router.on_startup
        or router.on_shutdown
        or not all(isinstance(route, APIRoute) for route in router.routes)
    ):
        include(app, router)
        return
    for declared in router.routes:
        assert isinstance(declared, APIRoute)
        app.router.routes.append(_LazyRoute(app, router, declared, include))


@pytest.fixture(scope="session")
def service_app(tmp_path_factory: pytest.TempPathFactory) -> Callable[..., FastAPI]:
    """Compile fixed OSS definitions once per worker (and share across xdist workers via session tempdir).

    JSON snapshots restore independent OpenAPI and parsed MCP schemas without repeatedly compiling them.
    Each MCP mount starts its real server on its first request. Lazy single-route compilation builds only
    the HTTP routes a test uses. Extensions and installed apps also benefit from lazy MCP and route
    compilation plus fast delta OpenAPI/MCP assembly over the cached OSS contract. Direct build_app calls
    remain unpatched.
    """
    cache_file = tmp_path_factory.getbasetemp().parent / ".a13n_oss_contract_cache.json"
    schema: str | None = None
    operations: list[str] | None = None
    oss_ops_by_key: dict[tuple[str, str], str] | None = None
    ext_operations: dict[str, list[str]] = {}
    expected_by_migrations: dict[Any, tuple[str, ...]] = {OSS.migrations: heads(OSS)}
    oss_base_router_ids = frozenset(id(router) for router in app_module.compose_apps(OSS, ()).routers)

    def _load_shared_cache() -> None:
        nonlocal schema, operations, oss_ops_by_key
        if schema is not None and operations is not None:
            return
        try:
            payload = json.loads(cache_file.read_text())
        except Exception:
            return
        if schema is None and isinstance(payload.get("schema"), str):
            schema = payload["schema"]
        if operations is None and isinstance(payload.get("operations"), list):
            operations = payload["operations"]
            oss_ops_by_key = None

    def _save_shared_cache() -> None:
        if schema is None:
            return
        try:
            tmp = cache_file.with_name(f".a13n_oss_contract_cache.{os.getpid()}.{uuid4().hex}.tmp")
            tmp.write_text(json.dumps({"schema": schema, "operations": operations}))
            os.replace(tmp, cache_file)
        except Exception:
            pass

    def _ensure_oss_ops_index() -> dict[tuple[str, str], str] | None:
        nonlocal oss_ops_by_key
        if operations is None:
            return None
        if oss_ops_by_key is None:
            index: dict[tuple[str, str], str] = {}
            for raw in operations:
                data = json.loads(raw)
                index[(data["path"], data["method"].upper())] = raw
            oss_ops_by_key = index
        return oss_ops_by_key

    def _fast_extended_openapi(
        app: FastAPI,
        distribution: Distribution,
        composed: Distribution,
        oss_schema_json: str,
    ) -> dict[str, Any] | None:
        composed_ids = frozenset(id(router) for router in composed.routers)
        if not oss_base_router_ids.issubset(composed_ids):
            return None
        extra_routers = [router for router in composed.routers if id(router) not in oss_base_router_ids]
        base_doc = json.loads(oss_schema_json)
        locally_authenticated = distribution.authenticator is None
        if not locally_authenticated:
            base_doc.get("components", {}).pop("securitySchemes", None)
            for item in base_doc.get("paths", {}).values():
                if isinstance(item, dict):
                    for operation in item.values():
                        if isinstance(operation, dict):
                            operation.pop("security", None)
        if not extra_routers:
            return base_doc
        mini = FastAPI(
            title=app.title,
            version=app.version,
            generate_unique_id_function=app_module.operation_id,
        )
        for router in extra_routers:
            mini.include_router(router)
        extra_doc = FastAPI.openapi(mini)
        app_module.preserve_integer_schema_bounds(mini, extra_doc)
        if locally_authenticated:
            for router in extra_routers:
                for route in router.routes:
                    if (
                        not isinstance(route, APIRoute)
                        or isinstance(route, app_module.AppWebhookRoute)
                        or not route.include_in_schema
                        or app_module.current_credential not in app_module._dependency_calls(route.dependant)
                    ):
                        continue
                    for method in route.methods or ():
                        session = (
                            {"loginSession": []}
                            if method in app_module.SAFE_METHODS
                            else {"loginSession": [], "csrf": []}
                        )
                        extra_doc["paths"][route.path_format][method.lower()]["security"] = [{"apiKey": []}, session]
        paths = base_doc.setdefault("paths", {})
        for path, item in extra_doc.get("paths", {}).items():
            existing = paths.get(path)
            if isinstance(existing, dict) and isinstance(item, dict):
                existing.update(item)
            else:
                paths[path] = item
        extra_schemas = extra_doc.get("components", {}).get("schemas")
        if extra_schemas:
            base_doc.setdefault("components", {}).setdefault("schemas", {}).update(extra_schemas)
        ids = [
            operation["operationId"]
            for ops in paths.values()
            if isinstance(ops, dict)
            for operation in ops.values()
            if isinstance(operation, dict) and "operationId" in operation
        ]
        if duplicates := sorted({name for name in ids if ids.count(name) > 1}):
            raise ValueError(f"Operation names must be unique: {', '.join(duplicates)}")
        app_module.document_errors(base_doc)
        app_module.document_operation_metadata(base_doc)
        return base_doc

    def build(
        distribution: Distribution = OSS,
        *,
        role: ProcessRole = "control",
        settings: Settings,
        console: Path = app_module.CONSOLE,
        dev_app: str | None = None,
        dev_assets: Path | None = None,
        apps: tuple[Any, ...] | None = None,
    ) -> FastAPI:
        if role == "worker":
            return build_app(
                distribution,
                role=role,
                settings=settings,
                console=console,
                dev_app=dev_app,
                dev_assets=dev_assets,
                apps=apps,
            )
        discovered_apps = app_module.discover_apps() if apps is None else apps
        is_plain_oss = distribution is OSS and not discovered_apps and dev_app is None and dev_assets is None

        build_mcp = app_module.build_mcp
        build_platform_mcp = app_module.build_platform_mcp
        real_heads = app_module.heads

        def cached_heads(dist: Distribution) -> tuple[str, ...]:
            cached = expected_by_migrations.get(dist.migrations)
            if cached is not None:
                return cached
            result = real_heads(dist)
            expected_by_migrations[dist.migrations] = result
            return result

        def assemble(app: FastAPI, config: Settings, routes: Sequence[APIRoute]) -> StarletteWithLifespan:
            parse = api_tools_module.parse_openapi_to_http_routes

            def parsed(document: dict[str, Any]) -> list[HTTPRoute]:
                nonlocal operations, oss_ops_by_key
                _load_shared_cache()
                if is_plain_oss:
                    if operations is None:
                        operations = [route.model_dump_json(by_alias=True) for route in parse(document)]
                        oss_ops_by_key = None
                        _save_shared_cache()
                    return [HTTPRoute.model_validate_json(route) for route in operations]
                ops_index = _ensure_oss_ops_index()
                if ops_index is not None:
                    reused: list[HTTPRoute] = []
                    extra_paths: dict[str, Any] = {}
                    for path, item in document.get("paths", {}).items():
                        if not isinstance(item, dict):
                            continue
                        extra_methods: dict[str, Any] = {}
                        for method, op in item.items():
                            if method == "parameters" or not isinstance(op, dict):
                                continue
                            raw = ops_index.get((path, method.upper()))
                            if raw is not None:
                                reused.append(HTTPRoute.model_validate_json(raw))
                            else:
                                extra_methods[method] = op
                        if extra_methods:
                            extra_paths[path] = {**extra_methods, "parameters": item.get("parameters", [])}
                    if not extra_paths:
                        return reused
                    delta_doc = {**document, "paths": extra_paths}
                    return [*reused, *parse(delta_doc)]
                key = json.dumps(document, sort_keys=True)
                cached = ext_operations.get(key)
                if cached is None:
                    cached = [route.model_dump_json(by_alias=True) for route in parse(document)]
                    ext_operations[key] = cached
                return [HTTPRoute.model_validate_json(route) for route in cached]

            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(api_tools_module, "parse_openapi_to_http_routes", parsed)
                return build_mcp(app, config, routes)

        include = FastAPI.include_router

        def include_router(app: FastAPI, router: APIRouter) -> None:
            _install_lazy_router(app, router, include)

        composed = app_module.compose_apps(distribution, discovered_apps)

        # Assembly is synchronous: restore the production builders before entering any asynchronous lifespan.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(app_module, "build_mcp", lambda *args: _LazyMCP(partial(assemble, *args)))
            patch.setattr(
                app_module,
                "build_platform_mcp",
                lambda *args: _LazyMCP(partial(build_platform_mcp, *args), internal=True),
            )
            patch.setattr(app_module, "WorkspaceKey", lambda mount, **_: mount)
            patch.setattr(app_module, "heads", cached_heads)
            patch.setattr(FastAPI, "include_router", include_router)
            app = build_app(
                distribution,
                role=role,
                settings=settings,
                console=console,
                dev_app=dev_app,
                dev_assets=dev_assets,
                apps=discovered_apps,
            )
        original_openapi = app.openapi

        def openapi() -> dict[str, Any]:
            nonlocal schema
            if app.openapi_schema is None:
                _load_shared_cache()
                if is_plain_oss and schema is not None:
                    app.openapi_schema = json.loads(schema)
                elif not is_plain_oss and schema is not None:
                    fast_doc = _fast_extended_openapi(app, distribution, composed, schema)
                    if fast_doc is not None:
                        app.openapi_schema = fast_doc
                        return app.openapi_schema
                if app.openapi_schema is None:
                    # Contract generation needs the real FastAPI routes; the wrappers are dispatch-only.
                    dispatch = app.router.routes
                    app.router.routes = [
                        route._compile() if isinstance(route, _LazyRoute) else route for route in dispatch
                    ]
                    try:
                        generated_schema = original_openapi()
                        if is_plain_oss:
                            schema = json.dumps(generated_schema)
                            _save_shared_cache()
                    finally:
                        app.router.routes = dispatch
            assert app.openapi_schema is not None
            return app.openapi_schema

        app.openapi = openapi
        return app

    return build


@asynccontextmanager
async def _signed_in(app: FastAPI, runtime: Runtime) -> AsyncGenerator[SimpleNamespace]:
    db_url = runtime.settings.database.url.get_secret_value()
    pre = _PREBOOTSTRAPPED.pop(db_url, None)
    authenticator = runtime.access.authenticator
    uses_local_auth = isinstance(authenticator, RunAuthenticator) and isinstance(
        authenticator.delegate, LocalAuthenticator
    )
    cookies: dict[str, str] = {}
    csrf_token: str | None = None
    if pre is not None and uses_local_auth:
        tenant, secret = pre
        cookies[session_cookie(runtime.settings)] = secret
        csrf_token = session_csrf(secret)
    else:
        tenant = (
            pre[0]
            if pre is not None
            else await bootstrap(
                runtime.storage,
                BootstrapInput(email=EMAIL, password=SecretStr(PASSWORD)),
                on_created=runtime.workspace_created,
            )
        )
        if uses_local_auth:
            async with transaction(runtime.storage) as session:
                secret = await open_session(session, tenant.principal_id, seconds=runtime.settings.auth.session_seconds)
            cookies[session_cookie(runtime.settings)] = secret
            csrf_token = session_csrf(secret)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="https://service.test", cookies=cookies
    ) as client:
        if csrf_token is None:
            response = await client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})
            assert response.status_code == 200, response.text
            csrf_token = response.json()["csrf_token"]
        client.headers["x-csrf-token"] = csrf_token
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


_DOMAIN_OPENAPI: dict[tuple[int, ...], str] = {}


@asynccontextmanager
async def domain_http(runtime: Runtime, *routers: APIRouter) -> AsyncGenerator[SimpleNamespace]:
    """Exercise selected production routers with real session authentication, without Service background loops."""
    app = FastAPI()
    app.state.runtime = runtime
    app.state.background = runtime.tasks.services
    config = runtime.settings
    app.add_middleware(
        BodyLimit,
        max_bytes=config.server.request_bytes,
        timeout=config.server.request_timeout,
        limit_for=lambda scope: (
            config.connector_events.body_bytes if connector_callback(scope) else config.server.request_bytes
        ),
    )
    app.add_middleware(CredentialAccess)
    install_error_envelope(app)
    seen_routers: set[int] = set()
    router_ids: list[int] = []
    for router in (auth_router, *routers):
        if id(router) not in seen_routers:
            seen_routers.add(id(router))
            router_ids.append(id(router))
            _install_lazy_router(app, router, FastAPI.include_router)
    original_openapi = app.openapi
    openapi_key = tuple(router_ids)

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            cached = _DOMAIN_OPENAPI.get(openapi_key)
            if cached is not None:
                app.openapi_schema = json.loads(cached)
            else:
                dispatch = app.router.routes
                app.router.routes = [route._compile() if isinstance(route, _LazyRoute) else route for route in dispatch]
                try:
                    generated = original_openapi()
                    _DOMAIN_OPENAPI[openapi_key] = json.dumps(generated)
                finally:
                    app.router.routes = dispatch
        assert app.openapi_schema is not None
        return app.openapi_schema

    app.openapi = openapi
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
async def stored_tenant(database: Database, storage: Storage) -> Bootstrapped:
    pre = _PREBOOTSTRAPPED.pop(database.url.get_secret_value(), None)
    if pre is not None:
        return pre[0]
    return await bootstrap(storage, BootstrapInput(email=EMAIL, password=SecretStr(PASSWORD)))


@asynccontextmanager
async def _serve(
    settings: Settings,
    role: ProcessRole,
    service_app: Callable[..., FastAPI],
    distribution: Distribution = OSS,
    *,
    _sweep_profile: str | None = None,
) -> AsyncGenerator[SimpleNamespace]:
    app = service_app(distribution, role=role, settings=settings)
    await _flush_redis(settings)
    if _sweep_profile is None and role == "all" and settings.control.scan_seconds == 1.0:
        _sweep_profile = "executing"
    token = _SWEEP_PROFILE.set(_sweep_profile)
    try:
        async with app.router.lifespan_context(app), _signed_in(app, app.state.runtime) as served:
            yield served
    finally:
        _SWEEP_PROFILE.reset(token)


@pytest.fixture
async def service(settings: Settings, service_app: Callable[..., FastAPI]) -> AsyncIterator[SimpleNamespace]:
    """The control-role application with a bootstrapped tenant and a logged-in administrator."""
    async with _serve(settings, "control", service_app, _sweep_profile="control") as served:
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
    worker = settings.worker.model_copy(update={"scan_seconds": 0.04, "authority_seconds": 0.05})
    control = settings.control.model_copy(update={"scan_seconds": 0.25, "stream_refresh_seconds": 0.1})
    fast = settings.model_copy(update={"worker": worker, "control": control})
    async with _serve(fast, "all", service_app, _sweep_profile="executing") as served:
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
            "worker": settings.worker.model_copy(update={"scan_seconds": 0.04, "authority_seconds": 0.05}),
            "control": settings.control.model_copy(update={"scan_seconds": 0.25, "stream_refresh_seconds": 0.1}),
        }
    )
    profile = "executing" if role == "all" else "control"
    async with _serve(settings, role, service_app, _sweep_profile=profile) as served:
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
        self._app: FastAPI | None = None

    @property
    def app(self) -> FastAPI:
        if self._app is None:
            app = FastAPI()
            app.state.scripted_model = self
            # FastAPI caches endpoint classification; a bound method would retain this test's model.
            app.post("/v1/chat/completions", response_model=None)(self._endpoint)
            self._app = app
        return self._app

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


async def _shared_scripted_server() -> tuple[str, list[Any]] | None:
    global _SHARED_SCRIPTED_SERVER
    if _SESSION_LOOP is None:
        return None
    try:
        if asyncio.get_running_loop() is not _SESSION_LOOP:
            return None
    except RuntimeError:
        return None
    if _SHARED_SCRIPTED_SERVER is None:
        import uvicorn

        from .http_support import _Server

        slot: list[Any] = [None, set()]
        default_app = FastAPI()

        async def _default_endpoint(request: Request) -> StreamingResponse | JSONResponse:
            model: ScriptedModel | None = slot[0]
            if model is None:
                return JSONResponse({"error": "no active scripted model"}, status_code=503)
            return await model._complete(request)

        default_app.post("/v1/chat/completions", response_model=None)(_default_endpoint)

        async def _dispatch_asgi(scope: Scope, receive: Receive, send: Send) -> None:
            model: ScriptedModel | None = slot[0]
            if model is None:
                resp = JSONResponse({"error": "no active scripted model"}, status_code=503)
                await resp(scope, receive, send)
                return
            active: set[asyncio.Task[Any]] = slot[1]
            task = asyncio.current_task()
            if task is not None:
                active.add(task)
            try:
                target = model._app if model._app is not None else default_app
                await target(scope, receive, send)
            finally:
                if task is not None:
                    active.discard(task)

        server = _Server(
            uvicorn.Config(
                _dispatch_asgi,
                host="127.0.0.1",
                port=0,
                log_level="warning",
                lifespan="off",
                timeout_graceful_shutdown=0.1,
            )
        )
        task = asyncio.create_task(server.serve())
        task.add_done_callback(lambda _: server.ready.set())
        await asyncio.wait_for(server.ready.wait(), timeout=10)
        if not server.started:
            await task
            raise RuntimeError("Shared scripted model server exited before startup completed")
        url = f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        _SHARED_SCRIPTED_SERVER = (server, task, url, slot)
    _, _, url, slot = _SHARED_SCRIPTED_SERVER
    return url, slot


@pytest.fixture
async def scripted_model() -> AsyncIterator[ScriptedModel]:
    model = ScriptedModel()
    shared = await _shared_scripted_server()
    if shared is not None:
        url, slot = shared
        prev_model, prev_active = slot[0], slot[1]
        active: set[asyncio.Task[Any]] = set()
        slot[0] = model
        slot[1] = active
        model.url = f"{url}/v1"
        try:
            yield model
        finally:
            slot[0] = prev_model
            slot[1] = prev_active
            if active:
                for task in list(active):
                    task.cancel()
                await asyncio.gather(*list(active), return_exceptions=True)
                active.clear()
        return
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
    runtime = getattr(service, "runtime", None)
    async with asyncio.timeout(20):
        if runtime is not None:
            from a13n_service.infra.db import short_session
            from sqlalchemy import select

            while True:
                async with short_session(runtime.storage) as session:
                    status = await session.scalar(select(RunRow.status).where(RunRow.id == run_id))
                if status in SEALED:
                    break
                await asyncio.sleep(0.002)
        while (run := await get_run(service, run_id))["status"] not in SEALED:
            await asyncio.sleep(0.002)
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
            await asyncio.sleep(0.005)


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
            await asyncio.sleep(0.005)
    control = AttemptControl(deadline=asyncio.get_running_loop().time() + runtime.settings.worker.lease_seconds)
    if handoff:
        control.handoff.set()
    return asyncio.create_task(execute(runtime, leases[0], control))


async def pause_sweeps(service: SimpleNamespace) -> None:
    """Stop the control sweeps, so the test alone drives acceptance, lease expiry and outbox delivery."""
    for sweeps in [task for task in service.app.state.background if task.get_name() == "control-sweeps"]:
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

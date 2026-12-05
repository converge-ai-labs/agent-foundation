"""Shared Service processes, isolated workspaces, and dedicated stacks for process faults."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx2
import pytest
from redis.asyncio import Redis
from sqlalchemy import Engine, create_engine
from testcontainers.core.config import testcontainers_config
from testcontainers.core.container import Reaper
from testcontainers.postgres import PostgresContainer
from testcontainers.redis import RedisContainer

from dev.fixtures.process import fixture_process

from .api import Workspace, eventually, expect
from .scripted import ScriptedModel
from .selection import LANES, Journey
from .stack import (
    EMAIL,
    PASSWORD,
    ServiceProcess,
    Stores,
    cloned_database,
    database_url,
    prepare_template,
    read_rows,
    trust,
    wait_ready,
    write_config,
)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--lane", choices=sorted(LANES), help="Run one CI journey lane")
    parser.addoption("--inventory", type=Path, help="Write the journey inventory during --collect-only")
    parser.addoption(
        "--require-all",
        action="store_true",
        help="Fail instead of skipping journeys whose external dependency is unavailable (CI)",
    )
    parser.addoption(
        "--hosted",
        action="store_true",
        help="Also run the journeys on hosted sandbox vendors, which need their accounts and create billable sandboxes",
    )


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--inventory") and not config.getoption("collectonly"):
        raise pytest.UsageError("--inventory requires --collect-only")
    config.addinivalue_line("markers", "ci_lane(name): explicitly assign a journey to a CI lane")
    config.addinivalue_line("markers", "worker_fault: journey that replaces one worker on the dedicated fault stack")
    config.addinivalue_line("markers", "kubernetes: a journey on an explicitly configured development cluster")
    config.addinivalue_line("markers", "hosted(type): a journey on a hosted sandbox vendor, run only when asked for")
    config.addinivalue_line(
        "markers",
        "isolated_service(worker_slots=4, start_workers=2, host='127.0.0.1'): owns Service processes for faults or custom capacity/network binding",
    )


def journey(item: pytest.Item) -> Journey:
    hosted = item.get_closest_marker("hosted")
    lane = item.get_closest_marker("ci_lane")
    return Journey(
        item.nodeid,
        lane.args[0] if lane else None,
        bool(item.get_closest_marker("kubernetes")),
        hosted.args[0] if hosted else None,
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    named = set(re.findall(r"\w+", config.getoption("keyword") or ""))
    markers = set(re.findall(r"\w+", config.getoption("markexpr") or ""))
    hosted = config.getoption("--hosted") or "hosted" in markers
    lane = config.getoption("--lane")
    collected = {item: journey(item) for item in items}
    if (inventory := config.getoption("--inventory")) is not None:
        inventory.write_text(json.dumps([asdict(entry) for entry in collected.values()]))
    left_out = [
        item
        for item, entry in collected.items()
        if not entry.enabled(lane=lane, hosted=hosted, named=named, markers=markers)
    ]
    if left_out:
        config.hook.pytest_deselected(items=left_out)
        excluded = set(left_out)
        items[:] = [item for item in items if item not in excluded]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if report.when == "call":
        item.stash[FAILED] = report.failed
    return report


FAILED = pytest.StashKey[bool]()


def _start_stores(postgres: PostgresContainer, redis: RedisContainer) -> None:
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            pg_fut = pool.submit(postgres.start)
            redis_fut = pool.submit(redis.start)
            pg_fut.result()
            redis_fut.result()
    except BaseException:
        # The executor has joined both startup calls, even if the first one raised.
        for container in (redis, postgres):
            try:
                container.stop()
            except Exception:
                pass
        raise


@pytest.fixture(scope="session")
def stores(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stores]:
    if not testcontainers_config.ryuk_disabled:
        # Reaper.get_instance() is not thread-safe; initialize Ryuk once before
        # starting PostgreSQL and Redis in parallel.
        Reaper.get_instance()
    postgres = PostgresContainer("postgres:17-alpine", driver="psycopg")
    redis = RedisContainer("redis:8-alpine")
    _start_stores(postgres, redis)
    try:
        redis_url = f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0"
        yield prepare_template(tmp_path_factory.mktemp("stores"), postgres.get_connection_url(), redis_url)
    finally:
        for container in (redis, postgres):
            container.stop()


@pytest.fixture(scope="session")
def scripted_model_url() -> Iterator[str]:
    with fixture_process("dev.fixtures.scripted_model") as url:
        yield url


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@dataclass
class Stack:
    """One journey's Service: its processes, its workspace client, the scripted model and read-only stores."""

    api: Workspace
    model: ScriptedModel
    control: ServiceProcess
    workers: list[ServiceProcess]
    redis: Redis
    database: Engine
    directory: Path
    stores: Stores

    def client(self, **headers: str) -> httpx2.AsyncClient:
        """Another HTTPS client of Control, such as one authenticated by an API key."""
        return httpx2.AsyncClient(
            base_url=self.control.url, verify=trust(self.stores), trust_env=False, timeout=10, headers=headers
        )

    async def start_worker(self, worker: ServiceProcess) -> None:
        """Start a deferred worker after the intended worker has claimed the run."""
        assert not worker.running, "worker already started"
        worker.start()
        await asyncio.to_thread(wait_ready, [worker], trust(self.stores))


@dataclass
class Service:
    """Processes and database owned together; no async clients cross test event loops."""

    control: ServiceProcess
    workers: list[ServiceProcess]
    database: Engine
    cookies: dict[str, str]
    csrf_token: str


@contextmanager
def running_service(
    stores: Stores, directory: Path, *, worker_slots: int = 4, start_workers: int = 2, host: str = "127.0.0.1"
) -> Iterator[Service]:
    with ExitStack() as cleanup:
        database = cleanup.enter_context(cloned_database(stores))
        config = write_config(
            directory / "service.toml", stores, database, directory / "objects", worker_slots=worker_slots, host=host
        )
        control = ServiceProcess("control", config, directory / "control.log", host=host)
        workers = [ServiceProcess("worker", config, directory / f"worker-{index}.log", host=host) for index in (1, 2)]
        for process in [control, *workers]:
            cleanup.callback(process.kill)
        # Fault journeys defer the successor instead of suspending a worker that may hold database locks.
        started = [control, *workers[:start_workers]]
        for process in started:
            process.start()
        wait_ready(started, trust(stores))
        engine = create_engine(database_url(stores.postgres_url, database))
        cleanup.callback(engine.dispose)
        with httpx2.Client(base_url=control.url, verify=trust(stores), trust_env=False, timeout=10) as client:
            login = expect(client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}), 200)
            cookies = dict(client.cookies)
        yield Service(control, workers, engine, cookies, login["csrf_token"])


@pytest.fixture(scope="session")
def shared_service(stores: Stores, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Service]:
    with running_service(stores, tmp_path_factory.mktemp("service")) as service:
        yield service


@pytest.fixture(scope="session")
def docker_service(stores: Stores, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Service]:
    with running_service(stores, tmp_path_factory.mktemp("docker-service"), host="0.0.0.0") as service:
        yield service


@pytest.fixture(scope="session")
def fault_service(stores: Stores, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Service]:
    with running_service(stores, tmp_path_factory.mktemp("fault-service"), start_workers=1) as service:
        yield service


async def settled(service: Service, workspace_id: str, *, workers: list[ServiceProcess]) -> None:
    """Do not reuse a Service while the previous journey can still do work."""
    remaining: list[dict] = []

    async def idle() -> bool:
        nonlocal remaining
        for process in [service.control, *workers]:
            if not process.running:
                pytest.exit(f"Shared Service process exited: {process.log}\n{process.tail()}", returncode=1)
        remaining = read_rows(
            service.database,
            "SELECT 'run' AS kind, id FROM runs WHERE workspace_id = :workspace AND status IN ('accepted', 'running')"
            " UNION ALL SELECT 'attempt', id FROM run_attempts"
            " WHERE workspace_id = :workspace AND status IN ('leased', 'running')"
            " UNION ALL SELECT 'entry', id FROM inbox_entries WHERE workspace_id = :workspace AND status = 'pending'"
            " UNION ALL SELECT 'outbox', id FROM outbox WHERE workspace_id = :workspace AND status = 'pending'",
            workspace=workspace_id,
        )
        return not remaining

    try:
        await eventually(idle)
    except TimeoutError:
        # Continuing would make subsequent failures depend on this journey's leftover work.
        pytest.exit(f"Service did not settle for workspace {workspace_id}: {remaining}", returncode=1)


@pytest.fixture
async def stack(
    stores: Stores, scripted_model_url: str, tmp_path: Path, request: pytest.FixtureRequest
) -> AsyncIterator[Stack]:
    isolated = request.node.get_closest_marker("isolated_service")
    worker_fault = request.node.get_closest_marker("worker_fault") is not None
    with ExitStack() as cleanup:
        if isolated:
            service = cleanup.enter_context(running_service(stores, tmp_path, **isolated.kwargs))
        elif worker_fault:
            service = request.getfixturevalue("fault_service")
        elif journey(request.node).lane == "docker":
            service = request.getfixturevalue("docker_service")
        else:
            service = request.getfixturevalue("shared_service")
        workers = list(service.workers)
        model_url = scripted_model_url
        async with (
            httpx2.AsyncClient(
                base_url=service.control.url,
                verify=trust(stores),
                trust_env=False,
                timeout=10,
                cookies=service.cookies,
                headers={"x-csrf-token": service.csrf_token},
            ) as client,
            Redis.from_url(stores.redis_url, decode_responses=True) as redis,
        ):
            workspace = expect(
                await client.post(
                    f"/api/v1/organizations/{stores.tenant['organization_id']}/workspaces",
                    json={"name": request.node.name},
                ),
                201,
            )
            # A login session names the workspace its business requests act in.
            client.headers["x-workspace-id"] = workspace["id"]
            model = ScriptedModel(model_url)
            expect(await model.client.post("/fixture/reset"), 200)
            try:
                yield Stack(
                    api=Workspace(client, {**stores.tenant, "workspace_id": workspace["id"]}),
                    model=model,
                    control=service.control,
                    workers=workers,
                    redis=redis,
                    database=service.database,
                    directory=tmp_path,
                    stores=stores,
                )
            finally:
                try:
                    if worker_fault:
                        if request.node.stash.get(FAILED, False):
                            pytest.exit(
                                "Dedicated worker-fault stack cannot be reused after an incomplete journey",
                                returncode=1,
                            )
                        primary, successor = workers
                        assert not primary.running and successor.running
                        await settled(service, workspace["id"], workers=[successor])
                        # Keep the survivor warm; the next fault starts the replacement in the other slot.
                        service.workers[:] = [successor, primary]
                    elif not isolated:
                        await settled(service, workspace["id"], workers=workers)
                finally:
                    await model.aclose()
                    if request.node.stash.get(FAILED, False):
                        for process in [service.control, *service.workers]:
                            print(f"--- {process.role} {process.log.name} ---\n{process.tail()}")

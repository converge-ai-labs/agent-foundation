"""Logs and metrics: every record of a request, attempt, sweep pass or delivery names it; lifecycle facts are logged
and counted once their transaction commits; backlog gauges report due work; the executable serves Prometheus, and
the monitoring bundle reads what the Service records."""

import asyncio
import json
import logging
import re
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from a13n_logging.context import ContextFilter
from a13n_service.infra import outbox
from a13n_service.infra.db import lock, short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.outbox import Claim, Delivery, Policy, Undelivered, enqueue, settle
from a13n_service.infra.sweeps import Sweep, run_sweeps
from a13n_service.runs import execute as execution
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.backlog import report_backlog
from a13n_service.runs.claim import claim
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.seal import stop
from a13n_service.runs.tables import InboxEntryRow, RunRow, ThreadRow
from a13n_service.settings import Settings
from opentelemetry import metrics
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from sqlalchemy import func, select, text, update

from .monitoring_support import EXPORTER, MONITORING, expand_usage, usage_queries

pytestmark = pytest.mark.anyio

LIFECYCLE = ("Run accepted", "Attempt claimed", "Attempt ended", "Run sealed")

# A logged record's fields, bound ones included, and its message.
type Event = dict[str, Any]


@pytest.fixture(scope="session")
def reader() -> InMemoryMetricReader:
    """The process's metrics, in memory. A process installs its meter provider once, as the executable does, so
    tests compare values before and after what they measure."""
    reader = InMemoryMetricReader()
    metrics.set_meter_provider(MeterProvider(metric_readers=[reader]))
    return reader


@pytest.fixture
def settings(settings: Settings) -> Settings:
    """Metrics on, so the Harness also records into the process's provider; no test opens the port."""
    return settings.model_copy(update={"telemetry": settings.telemetry.model_copy(update={"metrics_port": 9464})})


class _Events(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.events: list[Event] = []
        # The filter the executable's handlers carry: it adds the fields bound by `log_context`.
        self.addFilter(ContextFilter())

    def emit(self, record: logging.LogRecord) -> None:
        self.events.append({**vars(record), "message": record.getMessage()})


@pytest.fixture
def logged() -> Iterator[list[Event]]:
    """What the Service's and Harness's loggers log, however an earlier test configured logging in this process."""
    handler = _Events()
    loggers = [logging.getLogger(name) for name in ("a13n_service", "a13n_harness")]
    levels = [logger.level for logger in loggers]
    for logger in loggers:
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    yield handler.events
    for logger, level in zip(loggers, levels, strict=True):
        logger.removeHandler(handler)
        logger.setLevel(level)


def measured(reader: InMemoryMetricReader, name: str, attributes: Mapping[str, object] = {}) -> float:
    """A counter's total, a histogram's count or a gauge's value, over the points carrying `attributes`."""
    total = 0.0
    data = reader.get_metrics_data()
    for resource in data.resource_metrics if data is not None else ():
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name != name:
                    continue
                for point in metric.data.data_points:
                    if attributes.items() <= dict(point.attributes or {}).items():
                        total += getattr(point, "count", None) or getattr(point, "value", 0)
    return total


async def eventually(check: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not check():
            await asyncio.sleep(0.02)


def messages(events: list[Event], message: str) -> list[Event]:
    return [event for event in events if event["message"] == message]


async def test_requests_are_logged_and_measured_by_route_template_never_by_url(
    service: SimpleNamespace, reader: InMemoryMetricReader, logged: list[Event]
) -> None:
    route = "/api/v1/agents"
    listed = {"http.route": route, "http.response.status_code": 200}
    probe = {"http.route": "/healthz"}
    before = measured(reader, "http.server.request.duration", listed)
    before_probe = measured(reader, "http.server.request.duration", probe)

    response = await service.client.get(f"{service.api}/agents")
    missing = await service.client.get("/api/v1/nowhere/secret-path?code=secret-code")
    await service.client.get("/healthz")

    finished = messages(logged, "Request finished")
    [ok] = [event for event in finished if event["route"] == route]
    assert (ok["method"], ok["status"], ok["request_id"]) == ("GET", 200, response.headers["x-request-id"])
    [refused] = [event for event in finished if event["status"] == 404]
    assert (refused["route"], refused["request_id"]) == ("unmatched", missing.headers["x-request-id"])
    assert "secret" not in str(refused)
    # Probes are measured, never logged.
    assert "/healthz" not in {event["route"] for event in finished}
    assert measured(reader, "http.server.request.duration", probe) == before_probe + 1
    assert measured(reader, "http.server.request.duration", listed) == before + 1


async def test_console_fallback_and_unmatched_api_have_separate_bounded_metrics(tmp_path, reader, logged):
    from a13n_service.app import console_fallback
    from a13n_service.infra.http import RequestIds
    from fastapi import FastAPI

    (tmp_path / "index.html").write_text("<html>Console</html>")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("// Console asset")
    app = FastAPI()
    app.add_middleware(RequestIds)
    app.router.default = console_fallback(tmp_path, app.router.default)
    api = {"a13n.request.kind": "api", "http.route": "unmatched"}
    static = {"a13n.request.kind": "static", "http.route": "unmatched"}
    before_api = measured(reader, "http.server.request.duration", api)
    before_static = measured(reader, "http.server.request.duration", static)
    before_headers = measured(reader, "a13n.http.response_start.duration")
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="https://service.test") as client:
        for path in ("/threads/TESTSECRET-thread?code=TESTSECRET-code", "/assets/app.js", "/api-not-a-namespace"):
            assert (await client.get(path)).status_code == 200
        for path in ("/api", "/api/v1/TESTSECRET-route"):
            assert (await client.get(path)).status_code == 404
    assert measured(reader, "http.server.request.duration", api) == before_api + 2
    assert measured(reader, "http.server.request.duration", static) == before_static + 3
    assert measured(reader, "a13n.http.response_start.duration") == before_headers
    assert "TESTSECRET-" not in str(messages(logged, "Request finished"))


async def test_a_run_is_logged_and_counted_from_its_request_to_its_seal(
    executing: SimpleNamespace,
    scripted_model: Any,
    runs_kit: SimpleNamespace,
    reader: InMemoryMetricReader,
    logged: list[Event],
) -> None:
    agent = await runs_kit.create_agent(executing, scripted_model)
    scripted_model.say("Hello there")
    counted = {
        "a13n.runs.accepted": {"trigger": "input"},
        "a13n.attempt.queue_wait": {},
        "a13n.attempt.started": {"reason": "initial"},
        "a13n.attempt.ended": {"status": "succeeded", "reason": "none"},
        "a13n.run.duration": {"status": "completed"},
        "a13n.inbox.wait": {},
        "a13n.attempt.duration": {"status": "succeeded"},
        "a13n.runs.sealed": {"status": "completed"},
        "a13n.harness.run.duration": {"a13n.run.outcome": "completed"},
    }
    before = {name: measured(reader, name, attributes) for name, attributes in counted.items()}

    response = await executing.client.post(
        f"{executing.api}/threads", json=runs_kit.message(agent, "hi"), headers=runs_kit.fresh_key()
    )
    run_id = response.json()["run"]["id"]
    await runs_kit.sealed(executing, run_id)
    await eventually(lambda: any(event.get("run_id") == run_id for event in messages(logged, "Run sealed")))

    events = [event for event in logged if event["message"] in LIFECYCLE and event.get("run_id") == run_id]
    assert [event["message"] for event in events] == list(LIFECYCLE)
    accepted, claimed, ended, sealed = events
    # The run's acceptance names the request that started it; logs lead from one ID to the other.
    assert (accepted["request_id"], accepted["trigger"]) == (response.headers["x-request-id"], "input")
    assert claimed["queue_wait_ms"] >= 0
    assert (ended["status"], ended["attempt_id"]) == ("succeeded", claimed["attempt_id"])
    # Bound by the worker for everything its attempt logs, not passed by the call.
    assert ended["worker_id"].startswith("wrk_")
    assert (sealed["status"], sealed["reason"]) == ("completed", None)

    for name, attributes in counted.items():
        assert measured(reader, name, attributes) == before[name] + 1, name
    assert measured(reader, "gen_ai.client.token.usage") > 0
    slots = executing.runtime.settings.worker.slots
    await eventually(lambda: measured(reader, "a13n.worker.slots", {"state": "free"}) == slots)


async def test_a_seal_that_rolls_back_is_never_counted_or_logged(
    service: SimpleNamespace,
    scripted_model: Any,
    runs_kit: SimpleNamespace,
    reader: InMemoryMetricReader,
    logged: list[Event],
) -> None:
    cancelled = {"status": "cancelled", "reason": "cancelled"}
    before = measured(reader, "a13n.runs.sealed", cancelled)
    duration_before = measured(reader, "a13n.run.duration", {"status": "cancelled"})
    agent = await runs_kit.create_agent(service, scripted_model)
    run = (await runs_kit.start_thread(service, agent, "hi"))["run"]
    runtime: Runtime = service.runtime

    with pytest.raises(RuntimeError):
        async with transaction(runtime.storage) as session:
            thread = await lock(session, ThreadRow, run["thread_id"])
            row = await lock(session, RunRow, run["id"])
            assert thread is not None and row is not None
            await stop(session, runtime, thread, row)
            raise RuntimeError("the transaction rolls back")
    assert measured(reader, "a13n.runs.sealed", cancelled) == before
    assert measured(reader, "a13n.run.duration", {"status": "cancelled"}) == duration_before
    assert not messages(logged, "Run sealed")

    response = await service.client.post(f"{service.api}/runs/{run['id']}/cancel")
    assert response.status_code == 200, response.text
    assert measured(reader, "a13n.runs.sealed", cancelled) == before + 1
    assert measured(reader, "a13n.run.duration", {"status": "cancelled"}) == duration_before + 1
    [sealed] = messages(logged, "Run sealed")
    assert (sealed["run_id"], sealed["reason"]) == (run["id"], "cancelled")


async def test_backlog_reports_due_runs_but_not_later_ones(
    service: SimpleNamespace,
    scripted_model: Any,
    runs_kit: SimpleNamespace,
    reader: InMemoryMetricReader,
) -> None:
    agent = await runs_kit.create_agent(service, scripted_model)
    due = (await runs_kit.start_thread(service, agent, "now"))["run"]
    later = (await runs_kit.start_thread(service, agent, "later"))["run"]
    async with transaction(service.runtime.storage) as session:
        await session.execute(
            update(RunRow).where(RunRow.id == due["id"]).values(available_at=func.now() - timedelta(minutes=5))
        )
        await session.execute(
            update(RunRow).where(RunRow.id == later["id"]).values(available_at=func.now() + timedelta(minutes=5))
        )

    await report_backlog(service.runtime.storage)

    assert measured(reader, "a13n.backlog.size", {"queue": "runs"}) == 1
    assert 300 <= measured(reader, "a13n.backlog.oldest_age", {"queue": "runs"}) < 360
    assert measured(reader, "a13n.backlog.size", {"queue": "webhook"}) == 0
    assert measured(reader, "a13n.backlog.oldest_age", {"queue": "webhook"}) == 0


async def test_deliveries_are_counted_and_logged_by_outcome(
    runtime: Runtime, reader: InMemoryMetricReader, logged: list[Event]
) -> None:
    async with transaction(runtime.storage) as session:
        for purpose in ("delivered", "dead"):
            enqueue(
                session, organization_id=None, workspace_id=None, kind="email", target={"purpose": purpose}, payload={}
            )
    outcome = {result: {"kind": "email", "result": result} for result in ("delivered", "dead")}
    before = {result: measured(reader, "a13n.outbox.deliveries", labels) for result, labels in outcome.items()}

    async def handle(claimed: Claim) -> None:
        logging.getLogger("a13n_service.test").info("Handling")
        if claimed.target["purpose"] == "dead":
            raise Undelivered("smtp_down")
        async with transaction(runtime.storage) as session:
            await settle(session, claimed, "delivered")

    await Delivery(
        runtime.storage, {"email": handle}, owner="test", policies={"email": Policy(batch=10, max_attempts=1)}
    )()

    for result, labels in outcome.items():
        assert measured(reader, "a13n.outbox.deliveries", labels) == before[result] + 1
    [delivered] = messages(logged, "Outbox delivered")
    [dead] = messages(logged, "Outbox delivery dead")
    assert (dead["kind"], dead["reason"]) == ("email", "smtp_down")
    # A handler's own records name the delivery it handles.
    assert {event["outbox_id"] for event in messages(logged, "Handling")} == {delivered["outbox_id"], dead["outbox_id"]}


@pytest.mark.parametrize("deterministic", [False, True])
async def test_execution_failures_keep_safe_diagnostics_and_their_recovery_policy(
    service: SimpleNamespace,
    scripted_model: Any,
    runs_kit: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    logged: list[Event],
    deterministic: bool,
) -> None:
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model)
    run = (await runs_kit.start_thread(service, agent, "hello"))["run"]
    [lease] = await claim(service.runtime, worker_id="worker-test", worker_build="test", limit=1)

    async def fail_plan(runtime: Runtime, lease: Any) -> None:
        try:
            raise RuntimeError("secret_provider_response")
        except RuntimeError as cause:
            if deterministic:
                raise ServiceError("invalid_argument", "Invalid input") from cause
            raise ConnectionError("secret_connection_string") from cause

    monkeypatch.setattr(execution, "_plan", fail_plan)
    await execution.execute(service.runtime, lease, AttemptControl())

    result = await runs_kit.get_run(service, run["id"])
    assert result["status"] == ("failed" if deterministic else "accepted")
    [failure] = messages(logged, "Attempt sealed a failure" if deterministic else "Attempt failed")
    assert (failure["run_id"], failure["attempt_id"]) == (run["id"], lease.attempt_id)
    details = failure["exception_details"]
    assert details[0]["frames"][-1]["function"] == "fail_plan"
    assert details[1]["type"] == "builtins.RuntimeError"
    assert details[1]["parent"] == 0
    assert "secret_" not in json.dumps(failure)


async def test_an_outbox_settlement_failure_is_diagnosable_and_retries_after_lease_expiry(
    runtime: Runtime, monkeypatch: pytest.MonkeyPatch, logged: list[Event]
) -> None:
    async with transaction(runtime.storage) as session:
        identity = enqueue(session, organization_id=None, workspace_id=None, kind="email", target={}, payload={})

    async def fail_delivery(claimed: Claim) -> None:
        raise RuntimeError("secret_delivery_payload")

    async def fail_settlement(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("secret_sql_parameters")

    policies = {"email": Policy(batch=1)}
    with monkeypatch.context() as patch:
        patch.setattr(outbox, "settle", fail_settlement)
        await Delivery(runtime.storage, {"email": fail_delivery}, owner="test", policies=policies)()

    [failure] = messages(logged, "Outbox settlement failed")
    assert (failure["outbox_id"], failure["kind"], failure["error_type"]) == (identity, "email", "RuntimeError")
    assert failure["exception_details"][0]["frames"][-1]["function"] == "fail_settlement"
    assert "secret_" not in json.dumps(failure)
    async with transaction(runtime.storage) as session:
        row = await session.get_one(outbox.OutboxRow, identity)
        assert (row.status, row.attempts, row.settled_at) == ("pending", 1, None)
        assert row.lease_expires_at is not None
        await session.execute(
            update(outbox.OutboxRow)
            .where(outbox.OutboxRow.id == identity)
            .values(lease_expires_at=func.now() - timedelta(seconds=1))
        )

    async def deliver(claimed: Claim) -> None:
        async with transaction(runtime.storage) as session:
            await settle(session, claimed, "delivered")

    await Delivery(runtime.storage, {"email": deliver}, owner="replacement", policies=policies)()
    async with short_session(runtime.storage) as session:
        row = await session.get_one(outbox.OutboxRow, identity)
        assert (row.status, row.attempts) == ("delivered", 2)


async def test_sweep_passes_are_counted_and_their_records_name_the_sweep(
    reader: InMemoryMetricReader, logged: list[Event]
) -> None:
    passes = {result: {"sweep": "flaky", "result": result} for result in ("failed", "succeeded")}
    before = {result: measured(reader, "a13n.sweep.passes", labels) for result, labels in passes.items()}
    calls = 0

    async def flaky() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("first pass fails")

    task = asyncio.create_task(run_sweeps([Sweep(name="flaky", every=0.01, run=flaky, timeout=1)]))
    try:
        await eventually(lambda: measured(reader, "a13n.sweep.passes", passes["succeeded"]) > before["succeeded"])
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert measured(reader, "a13n.sweep.passes", passes["failed"]) == before["failed"] + 1
    [failure] = messages(logged, "Sweep failed")
    assert (failure["sweep"], failure["error_type"]) == ("flaky", "RuntimeError")
    assert failure["exception_details"][0]["frames"][-1]["function"] == "flaky"
    assert "first pass fails" not in json.dumps(failure)


def test_the_executable_serves_metrics_in_the_prometheus_format() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with subprocess.Popen(
        [sys.executable, "-c", EXPORTER, str(port)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as process:
        try:
            assert process.stdout is not None and process.stdout.readline().strip() == "ready"
            with httpx2.Client(trust_env=False) as client:
                first, second = (client.get(f"http://127.0.0.1:{port}/metrics").text for _ in range(2))
        finally:
            assert process.stdin is not None
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                raise

    assert 'a13n_runs_sealed_total{reason="lease_expired",status="failed"} 1.0' in first
    # Buckets sized for seconds, not the OpenTelemetry defaults sized for milliseconds.
    assert 'a13n_attempt_duration_seconds_bucket{le="30",status="failed"} 0.0' in first
    assert 'a13n_attempt_duration_seconds_bucket{le="60",status="failed"} 1.0' in first
    # A gauge keeps its value until it is replaced, however often it is scraped.
    assert 'a13n_backlog_size{queue="runs"} 3.0' in first
    assert 'a13n_backlog_size{queue="runs"} 3.0' in second
    assert 'a13n_worker_realtime_slots{state="free"} 6.0' in first
    assert 'a13n_worker_realtime_slots{state="busy"} 2.0' in second
    assert 'a13n_realtime_connections_active{transport="webrtc"} 0.0' in second
    handshake = 'a13n_realtime_handshakes_duration_seconds_bucket{le="%s",result="ready",transport="webrtc"} %s'
    assert handshake % ("0.1", "0.0") in first
    assert handshake % ("0.25", "1.0") in first
    assert 'a13n_realtime_calls_ended_total{reason="completed",transport="webrtc"} 1.0' in first
    assert 'a13n_realtime_control_overflows_total{side="worker"} 1.0' in first
    assert 'a13n_realtime_pcm_discontinuities_total{direction="egress"} 1.0' in first
    assert 'a13n_realtime_orphan_hangups_total{result="succeeded"} 1.0' in first
    # A custom App meter shares the host exporter. An instrument created during App import
    # before provider initialization and another created afterward both retain their own names/labels.
    assert 'acme_reports_previews_total{result="completed"} 2.0' in first
    assert 'acme_reports_preview_duration_seconds_bucket{le="0.1",result="completed"} 0.0' in first
    assert 'acme_reports_preview_duration_seconds_bucket{le="0.25",result="completed"} 1.0' in first
    assert 'service_name="a13n-service"' in first
    assert "otel_scope" not in first
    # The alert rules and the operations dashboard select only series the Service serves.
    selected = set()
    for path in [MONITORING / "operations-dashboard.json", *sorted((MONITORING / "alerts").glob("*.yaml"))]:
        selected |= set(re.findall(r"\b(?:a13n|http_server|gen_ai)_[a-z_]+(?=\{)", path.read_text()))
    assert selected
    served = set(re.findall(r"^([a-z0-9_]+)[{ ]", first, re.MULTILINE))
    assert selected <= served, selected - served
    assert "tenant-configured-model" not in first and "another-private-model" not in first
    assert 'gen_ai_provider_name="openai"' in first
    assert 'gen_ai_token_type="input"' in first
    assert "gen_ai_request_model=" not in first and "gen_ai_response_model=" not in first
    assert re.search(r"gen_ai_client_token_usage_count\{[^\n]+\} 2.0", first)


async def test_the_usage_dashboard_reads_the_facts_of_a_run(
    executing: SimpleNamespace, scripted_model: Any, runs_kit: SimpleNamespace
) -> None:
    agent = await runs_kit.create_agent(executing, scripted_model)
    scripted_model.say("Hello there")
    run = (await runs_kit.start_thread(executing, agent, "hi"))["run"]
    await runs_kit.sealed(executing, run["id"])

    queries = usage_queries()
    assert queries
    async with short_session(executing.runtime.storage) as session:
        for title, query in queries.items():
            expanded = expand_usage(
                query,
                organizations=[executing.tenant.organization_id],
                workspaces=[executing.tenant.workspace_id],
                start=datetime.now(UTC) - timedelta(days=1),
                end=datetime.now(UTC) + timedelta(days=1),
            )
            rows = (await session.execute(text(expanded))).all()
            assert rows or title == "Failed runs by reason", title


async def test_after_commit_closes_its_session_and_logs_stack_locations_without_secrets(
    runtime, tenant, logged
) -> None:  # type: ignore[no-untyped-def]
    from a13n_service.infra.db import after_commit
    from a13n_service.tenancy.tables import PrincipalRow
    from sqlalchemy import inspect

    async def fail() -> None:
        assert inspect(principal).detached
        raise RuntimeError("credential-that-must-not-be-logged")

    async with transaction(runtime.storage) as session:
        principal = await session.get_one(PrincipalRow, tenant.principal_id)
        after_commit(session, fail)
    [failure] = messages(logged, "After-commit callback failed")
    assert failure["exception_details"][0]["frames"][-1]["function"] == "fail"
    assert failure["error_type"] == "RuntimeError"
    assert "credential-that-must-not-be-logged" not in json.dumps(failure)

    with pytest.raises(ValueError):
        async with transaction(runtime.storage) as session:
            after_commit(session, fail)
            raise ValueError("rollback")
    assert len(messages(logged, "After-commit callback failed")) == 1


@pytest.mark.parametrize("outcome", ["completed", "failed", "cancelled", "disconnected"])
async def test_sse_headers_active_connections_and_close_outcomes_are_separate_from_api_latency(reader, outcome):
    from a13n_service.infra.http import RequestIds

    result = {"result": outcome}
    before = measured(reader, "a13n.stream.duration", result)
    active = measured(reader, "a13n.stream.active")
    headers_before = measured(reader, "a13n.http.response_start.duration", {"a13n.request.kind": "stream"})
    scope = {
        "type": "http",
        "method": "PRIVATE-UNBOUNDED-METHOD",
        "route": SimpleNamespace(path="/api/v1/runs/{id}/events"),
    }

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            assert measured(reader, "a13n.stream.active") == active + 1

    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/event-stream; charset=utf-8")],
            }
        )
        if outcome == "failed":
            raise RuntimeError("output failed after headers")
        if outcome == "cancelled":
            raise asyncio.CancelledError()
        if outcome == "disconnected":
            await receive()
        else:
            await send({"type": "http.response.body", "body": b"data: {}\n\n", "more_body": False})

    middleware = RequestIds(app)
    if outcome in {"failed", "cancelled"}:
        with pytest.raises(RuntimeError if outcome == "failed" else asyncio.CancelledError):
            await middleware(scope, receive, send)
    else:
        await middleware(scope, receive, send)
    assert measured(reader, "a13n.stream.active") == active
    assert measured(reader, "a13n.stream.duration", result) == before + 1
    assert measured(reader, "a13n.http.response_start.duration", {"a13n.request.kind": "stream"}) == headers_before + 1
    assert (
        measured(
            reader,
            "http.server.request.duration",
            {
                "http.route": "/api/v1/runs/{id}/events",
                "http.request.method": "_OTHER",
                "a13n.request.kind": "stream",
            },
        )
        >= 1
    )
    assert measured(reader, "http.server.request.duration", {"http.request.method": "PRIVATE-UNBOUNDED-METHOD"}) == 0


async def test_caught_item_failures_do_not_turn_a_completed_scan_into_a_successful_item(reader):
    from a13n_service.infra.sweeps import item

    name = "isolated-failure-test"
    calls = 0

    async def scan():
        nonlocal calls
        calls += 1
        try:
            with item(name):
                raise ValueError("one item failed")
        except ValueError:
            pass
        with item(name):
            pass

    task = asyncio.create_task(run_sweeps([Sweep(name=name, every=0.01, run=scan, timeout=1)]))
    try:
        await eventually(lambda: measured(reader, "a13n.sweep.passes", {"sweep": name, "result": "succeeded"}) >= 1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert measured(reader, "a13n.sweep.items", {"sweep": name, "result": "failed"}) == calls
    assert measured(reader, "a13n.sweep.items", {"sweep": name, "result": "succeeded"}) == calls
    assert measured(reader, "a13n.sweep.last_success", {"sweep": name}) > 0
    assert measured(reader, "a13n.sweep.stale_after", {"sweep": name}) == pytest.approx(3.03)


async def test_partial_backlog_scan_does_not_refresh_or_replace_cached_snapshot(runtime, reader, monkeypatch):
    from a13n_service.runs import backlog

    # Drive the scan directly without starting the application's background reporter.
    snapshot = await report_backlog(runtime.storage)
    before = measured(reader, "a13n.backlog.updated", {"queue": "runs"})
    size = snapshot["runs"][0]
    due = backlog._due

    async def fail_inbox(session, available_at, *args, **kwargs):
        if available_at is RunRow.available_at:
            return size + 1, None
        if available_at is InboxEntryRow.created_at:
            raise ConnectionError("snapshot interrupted")
        return await due(session, available_at, *args, **kwargs)

    monkeypatch.setattr(backlog, "_due", fail_inbox)
    with pytest.raises(ConnectionError, match="snapshot interrupted"):
        await report_backlog(runtime.storage)
    assert measured(reader, "a13n.backlog.updated", {"queue": "runs"}) == before
    assert measured(reader, "a13n.backlog.size", {"queue": "runs"}) == size
    assert measured(reader, "a13n.backlog.limit", {"queue": "runs"}) == 10000


async def test_schedule_backlog_includes_overlap_planning_and_expired_dispatch_deadlines(
    service, scripted_model, runs_kit, reader
):
    from a13n_service.runs.schedules import lifecycle
    from a13n_service.runs.schedules.tables import ScheduleRow

    from .test_schedule_dispatch import schedule_for

    schedule, _ = await schedule_for(service, scripted_model, runs_kit)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(ScheduleRow, schedule["id"])
        current = await session.scalar(select(func.now()))
        row.state, row.pause_reason = "enabled", None
        row.next_fire_at = current - timedelta(minutes=5)
        pending = await lifecycle.occurrence(
            session,
            service.runtime,
            row,
            current - timedelta(minutes=2, seconds=row.max_lateness_seconds),
            trigger="manual",
            requested_by_id=row.principal_id,
            request_key="expired-deadline",
            request_digest="0" * 64,
        )
        pending.next_attempt_at = current + timedelta(minutes=10)
    await report_backlog(service.runtime.storage)
    assert measured(reader, "a13n.backlog.size", {"queue": "schedule_due"}) == 1
    assert measured(reader, "a13n.backlog.size", {"queue": "schedule_dispatch"}) == 1
    assert 120 <= measured(reader, "a13n.backlog.oldest_age", {"queue": "schedule_dispatch"}) < 130


async def test_thread_stream_counts_gap_notifications_not_unique_missing_frames(reader):
    from a13n_service.runs.thread_stream import Gap, RunSignal, _frame

    before = measured(reader, "a13n.stream.gaps")
    for _ in range(2):  # Two readers can observe the same missing sequence.
        assert "event: gap" in _frame("gap", Gap(run_id="run_private", position="1-9"))
    _frame("reset", RunSignal(run_id="run_private"))
    assert measured(reader, "a13n.stream.gaps") == before + 2


@pytest.mark.parametrize("workflow", ["maintain_browsers", "maintain_browser_control", "maintain_desktop_control"])
@pytest.mark.parametrize("failed", [False, True])
async def test_isolated_browser_and_desktop_calls_keep_outcomes_and_retry_cleanup(
    reader, monkeypatch, workflow, failed
):
    from contextlib import asynccontextmanager

    from a13n_service.runs.browsers import maintenance as browsers
    from a13n_service.runs.environments.desktop import maintenance as desktop

    current = datetime.now(UTC)
    runtime = SimpleNamespace(storage=object(), settings=Settings())
    result = "failed" if failed else "succeeded"
    before = measured(reader, "a13n.sweep.items", {"sweep": workflow, "result": result})
    row = SimpleNamespace(
        generation=1, episode=2, control_due_at=current, claim_until=None, control="automation", due_at=None
    )

    async def call(*args, **kwargs):
        if failed:
            raise RuntimeError("isolated provider call failed")

    @asynccontextmanager
    async def session(*args):
        yield object()

    async def find(*args, **kwargs):
        return row

    async def now(*args):
        return current

    if workflow == "maintain_browsers":
        monkeypatch.setattr(browsers, "maintain", call)
        await browsers.Maintenance(runtime)._one("workspace", "browser")
    elif workflow == "maintain_browser_control":
        lease = current + browsers.control.claim_window(runtime)
        row.control, row.status, row.control_due_at = "draining", "ready", lease
        monkeypatch.setattr(browsers.control, "reconcile", call)
        monkeypatch.setattr(browsers.control, "transaction", session)
        monkeypatch.setattr(browsers.lifecycle, "find", find)
        monkeypatch.setattr(browsers.control, "now", now)
        await browsers.ControlMaintenance(runtime)._bounded_one("workspace", "browser", lease)
        assert row.control_due_at == current + timedelta(seconds=browsers.control.maintenance_interval(runtime))
    else:
        row.control = "human"
        monkeypatch.setattr(desktop.control, "reconcile", call)
        monkeypatch.setattr(desktop, "transaction", session)
        monkeypatch.setattr(desktop, "lock", find)
        monkeypatch.setattr(desktop, "now", now)
        owner = desktop.Maintenance(runtime)
        owner.inflight.add("control")
        await owner._one("control")
        assert not owner.inflight
        assert (row.due_at is not None) == failed
    assert measured(reader, "a13n.sweep.items", {"sweep": workflow, "result": result}) == before + 1


async def test_backlog_counts_pending_entries_only_in_actionable_threads(service, scripted_model, runs_kit):
    from a13n_service.runs.tables import AttemptRow

    from .test_runs_inbox import _queue

    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model)
    cases = {}
    for state in ("completed", "active", "archived", "waiting", "failed", "cancelled"):
        submitted = await runs_kit.start_thread(service, agent, "initial")
        cases[submitted["run"]["id"]] = state
        for message in ("next", "later"):
            await _queue(service, runs_kit, submitted["thread"]["id"], agent, message)
    leases = await claim(service.runtime, worker_id="backlog-fixture", worker_build="test", limit=6)
    assert len(leases) == 6
    async with transaction(service.runtime.storage) as session:
        for lease in leases:
            state = cases[lease.run_id]
            if state == "active":
                continue
            run = await session.get_one(RunRow, lease.run_id)
            thread = await session.get_one(ThreadRow, lease.thread_id)
            attempt = await session.get_one(AttemptRow, lease.attempt_id)
            run.status = "completed" if state == "archived" else state
            run.sealed_at = datetime.now(UTC)
            run.current_attempt_id = None
            attempt.status, attempt.finished_at = "succeeded", run.sealed_at
            thread.current_run_id, thread.last_run_id = None, run.id
            if state == "archived":
                thread.archived_at = run.sealed_at
            if state in {"completed", "archived", "waiting"}:
                run.checkpoint, run.tail = {}, {}
            if state == "waiting":
                run.wait_reason, run.pending = "approval", {}
            if state in {"failed", "cancelled"}:
                run.failure = {"code": "fixture", "message": "Fixture"}
    values = await report_backlog(service.runtime.storage)
    assert values["inbox"][0] == 2  # Both entries, not one distinct eligible Thread.


async def test_backlog_expired_tool_leases_exclude_shell_completed_and_live(service, scripted_model, runs_kit):
    from a13n_service.runs.tables import ToolExecutionRow

    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model)
    await runs_kit.start_thread(service, agent, "retained tool")
    [lease] = await claim(service.runtime, worker_id="backlog-fixture", worker_build="test", limit=1)
    current = datetime.now(UTC)
    async with transaction(service.runtime.storage) as session:
        for state in ("expired", "shell", "completed", "live"):
            session.add(
                ToolExecutionRow(
                    id="exec-backlog-" + state,
                    organization_id=lease.organization_id,
                    workspace_id=lease.workspace_id,
                    thread_id=lease.thread_id,
                    run_id=lease.run_id,
                    attempt_id=lease.attempt_id,
                    worker_id=lease.worker_id,
                    lease_token_hash="fixture",
                    record={},
                    environment_mounts=[],
                    created_at=current - timedelta(minutes=2),
                    lease_expires_at=current + timedelta(minutes=1)
                    if state == "live"
                    else current - timedelta(minutes=1),
                    shell={} if state == "shell" else None,
                    status="succeeded" if state == "completed" else "running",
                    completed_at=current if state == "completed" else None,
                    expires_at=current + timedelta(hours=1) if state == "completed" else None,
                )
            )
    values = await report_backlog(service.runtime.storage)
    assert values["execution_lease_expired"][0] == 1
    assert 60 <= values["execution_lease_expired"][1] < 90


@pytest.mark.parametrize("batch", [False, True])
async def test_deliveries_created_dead_are_observed_only_after_insertion_commits(
    runtime, reader, logged, monkeypatch, batch
):
    labels = {"kind": "email", "result": "dead"}
    before = measured(reader, "a13n.outbox.deliveries", labels)
    monkeypatch.setattr(outbox, "_BATCH_ROWS", 1)

    async def stage(session):
        if batch:
            rows = [
                outbox.prepare(
                    organization_id=None, workspace_id=None, kind="email", target={}, payload={}, dead=reason
                )
                for reason in ("unusable", None, "unusable")
            ]
            await outbox.enqueue_batch(session, iter(rows))
        else:
            for reason in ("unusable", None, "unusable"):
                enqueue(
                    session, organization_id=None, workspace_id=None, kind="email", target={}, payload={}, dead=reason
                )
        await session.flush()
        assert measured(reader, "a13n.outbox.deliveries", labels) == before

    with pytest.raises(RuntimeError, match="rollback"):
        async with transaction(runtime.storage) as session:
            await stage(session)
            raise RuntimeError("rollback")
    assert measured(reader, "a13n.outbox.deliveries", labels) == before
    assert len(messages(logged, "Outbox delivery dead")) == 0
    async with short_session(runtime.storage) as session:
        assert await session.scalar(select(func.count()).select_from(outbox.OutboxRow)) == 0
    async with transaction(runtime.storage) as session:
        await stage(session)
    assert measured(reader, "a13n.outbox.deliveries", labels) == before + 2
    assert len(messages(logged, "Outbox delivery dead")) == 2
    async with short_session(runtime.storage) as session:
        assert await session.scalar(select(func.count()).select_from(outbox.OutboxRow)) == 3
    # Dead-at-insert rows are not claimed or counted a second time.
    await outbox.claim(runtime.storage, "email", owner="test", limit=10, lease_seconds=60, max_attempts=1)
    assert measured(reader, "a13n.outbox.deliveries", labels) == before + 2


@pytest.mark.parametrize("batch", [False, True])
async def test_missing_webhook_signing_secrets_count_new_dead_deliveries(service, runs_kit, reader, batch):
    from a13n_service.resources.subscriptions.delivery import Subject, Transition, prepare_webhooks, stage_webhooks
    from a13n_service.resources.subscriptions.tables import SubscriptionRow

    from .test_subscriptions import subscribe

    await runs_kit.pause_sweeps(service)
    broken = await subscribe(service, "http://127.0.0.1:9/hook", ["run.accepted"])
    healthy = await subscribe(service, "http://127.0.0.1:9/hook", ["run.accepted"])
    runtime = service.runtime
    async with transaction(runtime.storage) as session:
        source = await session.get_one(SubscriptionRow, healthy["id"])
        (await session.get_one(SubscriptionRow, broken["id"])).signing_secret = dict(source.signing_secret)
    labels = {"kind": "webhook", "result": "dead"}
    before = measured(reader, "a13n.outbox.deliveries", labels)
    subject = Subject(service.tenant.workspace_id, "agent", "session", "thread")
    async with transaction(runtime.storage) as session:
        if batch:
            rows = await prepare_webhooks(session, runtime.keys, [Transition(subject, ["run.accepted"], {})], limit=32)
            await outbox.enqueue_batch(session, rows)
        else:
            await stage_webhooks(session, runtime.keys, subject, ["run.accepted"], {}, limit=32)
        assert measured(reader, "a13n.outbox.deliveries", labels) == before
    assert measured(reader, "a13n.outbox.deliveries", labels) == before + 1

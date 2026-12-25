"""Trace export and query: attempt correlation on exported spans, authorization before any lookup, the
post-fetch attribute filter, selectors, redaction, the backend descriptor and backend failures, against fake
Langfuse and Logfire backends."""

import base64
import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from gzip import decompress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from typing import Literal
from unittest.mock import patch
from urllib.parse import urljoin

import anyio
import httpx2
import pytest
from a13n_harness import HarnessInstrumentation, HarnessTraceContent
from a13n_harness.otlp import OTLP_TRACES_MAX_REQUEST_BYTES_ENV
from a13n_service.infra import cursors
from a13n_service.infra.db import transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.telemetry import correlation_attributes, open_instrumentation
from a13n_service.providers.traces import MAX_RESPONSE_BYTES, SpanPage, SpanQuery, TraceProvider
from a13n_service.providers.traces.langfuse import Langfuse
from a13n_service.providers.traces.logfire import Logfire
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.runs import traces
from a13n_service.runs.claim import claim, start
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import NewThread
from a13n_service.runs.submit import create_thread
from a13n_service.runs.tables import RunRow
from a13n_service.runs.trace_routes import router as traces_router
from a13n_service.settings import Providers, Telemetry
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, Grant, Principal
from a13n_service.tenancy.tables import WorkspaceRow
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr, ValidationError
from requests import Session

from .conftest import domain_http
from .mcp_support import call as mcp_call
from .mcp_support import client as mcp_client
from .mcp_support import key as mcp_key

pytestmark = pytest.mark.anyio

_LOCAL_POLICY = Providers(require_https=False, private_network_access="allow_local").endpoint_policy

TRACE = "0af7651916cd43dd8448eb211c80319c"
THREAD, SESSION, OTHER_SESSION = "thread_" + "1" * 32, "sess_" + "1" * 24, "sess_" + "2" * 24
ATTEMPT = "a13n.observation.metadata.run_attempt_id"
ORGANIZATION = "a13n.observation.metadata.organization_id"
# Answers a request only after the querying client's deadline has passed.
SLOW = "slow"
# Closes the connection without answering.
DROP = "drop"
# A well-formed answer one byte past the response bound.
OVERSIZED = httpx2.Response(200, content=b"{" + b" " * (MAX_RESPONSE_BYTES - 1) + b"}")


# Answers a recorded request by its content.
AnswerFor = Callable[[httpx2.Request], httpx2.Response]


class Backend:
    """A fake trace backend on a loopback port: it records every request and answers each with the next queued
    answer, or an empty 200 when none is queued."""

    def __init__(self, url: str):
        self.url, self.answers, self.requests = url, list[httpx2.Response | str | AnswerFor](), list[httpx2.Request]()

    def answer(self, *answers: httpx2.Response | str | AnswerFor) -> "Backend":
        self.answers.extend(answers)
        return self

    def logfire(self, *, timeout: float = 5) -> Logfire:
        return Logfire(self.url, "write-token", "read-token", timeout, policy=_LOCAL_POLICY)

    def langfuse(self) -> Langfuse:
        return Langfuse(self.url, "pk-lf-1", "sk-lf-1", 5, policy=_LOCAL_POLICY)

    def respond(self, handler: BaseHTTPRequestHandler) -> None:
        body = handler.rfile.read(int(handler.headers.get("content-length", "0")))
        self.requests.append(
            httpx2.Request(
                handler.command, urljoin(self.url, handler.path), headers=handler.headers.items(), content=body
            )
        )
        answer = self.answers.pop(0) if self.answers else httpx2.Response(200)
        if callable(answer):
            answer = answer(self.requests[-1])
        if answer == DROP:
            return
        if answer == SLOW:
            time.sleep(0.5)
            answer = httpx2.Response(200, json={"data": []})
        assert isinstance(answer, httpx2.Response)
        handler.send_response(answer.status_code)
        for name, value in answer.headers.items():
            handler.send_header(name, value)
        handler.end_headers()
        try:
            handler.wfile.write(answer.content)
        except OSError:
            pass  # the client stopped reading at its byte limit


@pytest.fixture
def backend() -> Iterator[Backend]:
    fake: Backend

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            fake.respond(self)

        do_POST = do_GET

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake = Backend(f"http://127.0.0.1:{server.server_port}")
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()


def logfire_row(span_id: str, attributes: dict, *, parent: str | None = None, start: str = "") -> dict:
    started = start or "2026-09-23T10:00:00.123456Z"
    return {
        "trace_id": TRACE,
        "span_id": span_id,
        "parent_span_id": parent,
        "span_name": "harness.run" if parent is None else "chat gpt-5.5",
        "start_timestamp": started,
        "end_timestamp": started,
        "otel_status_code": "UNSET",
        "otel_status_message": None,
        "attributes": attributes,
    }


def langfuse_row(observation_id: str, metadata: dict, *, trace_id: str = TRACE, parent: str | None = None) -> dict:
    return {
        "id": observation_id,
        "traceId": trace_id,
        "parentObservationId": parent,
        "type": "AGENT" if parent is None else "GENERATION",
        "name": "harness.run",
        "startTime": "2026-09-23T10:00:00.000Z",
        "endTime": "2026-09-23T10:00:02.000Z",
        "level": "DEFAULT" if parent is None else "ERROR",
        "statusMessage": None,
        "providedModelName": None if parent is None else "gpt-5.5",
        "usageDetails": {"input": 3, "output": 5},
        "totalCost": 0.0012,
        "input": json.dumps({"prompt": "hi"}),
        "output": None,
        "metadata": metadata,
    }


def admin(service: SimpleNamespace) -> Principal:
    return Principal(
        service.tenant.principal_id, "user", (Grant(service.tenant.organization_id, None, BUILT_IN_ROLES["admin"]),)
    )


def scope(service: SimpleNamespace, workspace_id: str | None = None, **identities: str) -> dict[str, str]:
    return correlation_attributes(
        service.tenant.organization_id, workspace_id or service.tenant.workspace_id, **identities
    )


async def post(service: SimpleNamespace, path: str, body: dict) -> dict:
    response = await service.client.post(path, json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def started_attempt(service: SimpleNamespace) -> tuple[str, str]:
    """A run taken through submission, claim and start, the path the worker takes."""
    provider = await post(
        service,
        f"{service.api}/model-providers",
        {"type": "openai", "name": "OpenAI", "credential": {"api_key": "sk-model"}},
    )
    model = await post(
        service,
        f"{service.api}/models",
        {
            "provider_id": provider["id"],
            "key": "gpt",
            "name": "GPT",
            "config": {"model_name": "gpt-5.5", "model_api": "openai.responses"},
        },
    )
    agent = await post(service, f"{service.api}/agents", {"name": "Traced", "config": {"model": model["key"]}})
    message = NewThread.model_validate(
        {"input": {"content": [{"type": "text", "text": "hi"}]}, "agent_id": agent["id"]}
    )
    await create_thread(service.runtime, admin(service), service.tenant.workspace_id, message, request_key="trace-1")
    [lease] = await claim(service.runtime, worker_id="worker", worker_build="test", limit=1)
    await start(service.runtime, lease, harness_run_id="harness-run-1")
    return lease.run_id, lease.attempt_id


async def add_workspace(service: SimpleNamespace) -> str:
    workspace_id = new_object_id("ws")
    async with transaction(service.runtime.storage) as session:
        session.add(WorkspaceRow(id=workspace_id, organization_id=service.tenant.organization_id, name="Other"))
    return workspace_id


def query_through(api: SimpleNamespace, provider: TraceProvider | None) -> None:
    """Send the API's trace queries to `provider`."""
    api.app.state.runtime = replace(api.runtime, traces=provider)


@pytest.fixture
def api(service: SimpleNamespace) -> SimpleNamespace:
    query_through(service, None)
    return service


@pytest.fixture
async def trace_http(runtime: Runtime) -> AsyncIterator[SimpleNamespace]:
    async with domain_http(runtime, traces_router, providers_router, models_router, agents_router) as served:
        query_through(served, None)
        yield served


async def test_every_span_an_attempt_exports_carries_its_correlation(service, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    traced = replace(service.runtime, instrumentation=HarnessInstrumentation(tracer_provider=provider))
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.say("done")
    run_id = (
        await runs_kit.start_thread(
            service, agent, "hello", options={"labels": {"order_id": "order:123", "password": "secret"}}
        )
    )["run"]["id"]
    # Later edits to the Run's mutable labels must not rewrite acceptance-time telemetry.
    async with transaction(service.runtime.storage) as session:
        saved_run = await session.get_one(RunRow, run_id)
        saved_run.labels = {"order_id": "edited-after-acceptance"}
    revision = (
        await service.client.get(f"{service.api}/agents/{agent['id']}/revisions/{agent['default_revision_id']}")
    ).json()
    newer = await service.client.post(
        f"{service.api}/agents/{agent['id']}/revisions",
        json={"config": {**revision["config"], "instructions": "New default"}, "make_default": True},
        headers=runs_kit.if_match(agent),
    )
    assert newer.status_code == 201, newer.text
    assert newer.json()["id"] != agent["default_revision_id"]
    await (await runs_kit.attempt(service, runtime=traced))
    run = await runs_kit.sealed(service, run_id)
    [attempt] = (await service.client.get(f"{service.api}/runs/{run_id}/attempts")).json()["items"]

    expected = scope(
        service,
        session_id=run["session_id"],
        thread_id=run["thread_id"],
        run_id=run_id,
        run_attempt_id=attempt["id"],
    )
    expected.update(
        {
            "a13n.observation.metadata.agent_id": agent["id"],
            "a13n.observation.metadata.agent_revision_id": agent["default_revision_id"],
        }
    )
    spans = exporter.get_finished_spans()
    assert len(spans) > 1
    root = next(span for span in spans if span.parent is None)
    assert root.attributes["run.label.order_id"] == "order:123"
    assert all("run.label.order_id" not in (span.attributes or {}) for span in spans if span is not root)
    assert all("run.label.password" not in span.attributes for span in spans)
    for span in spans:
        assert expected.items() <= dict(span.attributes or {}).items(), span.name


@pytest.mark.parametrize("mode", ["inline", "async"])
async def test_delegated_spans_identify_the_agent_of_their_owning_service_run(service, scripted_model, runs_kit, mode):
    await runs_kit.pause_sweeps(service)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    traced = replace(service.runtime, instrumentation=HarnessInstrumentation(tracer_provider=provider))
    coordinator = await runs_kit.delegating(service, scripted_model, mode)
    scripted_model.call(
        "delegate", {"subagent_name": "helper", "prompt": "compute"}, call_id="call_delegate", to="Role: coordinator"
    )
    if mode == "inline":
        scripted_model.say("Worker done", to="Role: worker")
    scripted_model.say("Parent done", to="Role: coordinator")
    parent = await runs_kit.start_thread(service, coordinator, "delegate")
    await (await runs_kit.attempt(service, runtime=traced))
    if mode == "async":
        scripted_model.say("Worker done", to="Role: worker")
        await (await runs_kit.attempt(service, runtime=traced))
    spans = exporter.get_finished_spans()
    run_ids = {span.attributes["a13n.observation.metadata.service_run_id"] for span in spans}
    assert len(run_ids) == (1 if mode == "inline" else 2)
    assert parent["run"]["id"] in run_ids
    owners = {run_id: await runs_kit.get_run(service, run_id) for run_id in run_ids}
    for span in spans:
        attributes = dict(span.attributes or {})
        run = owners[attributes["a13n.observation.metadata.service_run_id"]]
        assert attributes["a13n.observation.metadata.agent_id"] == run["agent_id"]
        assert attributes["a13n.observation.metadata.agent_revision_id"] == run["agent_revision_id"]
    assert len({run["agent_id"] for run in owners.values()}) == (1 if mode == "inline" else 2)


async def test_snapshot_spans_keep_source_agent_without_fabricating_a_published_revision(
    service, scripted_model, runs_kit
):
    from a13n_service.runs.attempts import AttemptControl
    from a13n_service.runs.dynamic_subagents import Spawn
    from a13n_service.runs.subagents import ChildRuns

    await runs_kit.pause_sweeps(service)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    traced = replace(service.runtime, instrumentation=HarnessInstrumentation(tracer_provider=provider))
    parent = await runs_kit.create_agent(service, scripted_model, subagents={"dynamic": {"enabled": True}})
    await runs_kit.start_thread(service, parent, "Parent")
    (lease,) = await claim(service.runtime, worker_id="parent", worker_build="test", limit=1)
    child = await ChildRuns(service.runtime, lease, AttemptControl(), {}).spawn(
        Spawn(name="research", instructions="Research", prompt="Child", selection={"toolsets": []}), "spawn-1"
    )
    scripted_model.say("Child done")
    await (await runs_kit.attempt(service, runtime=traced))
    run = await runs_kit.get_run(service, child.execution_id)
    assert run["status"] == "completed"
    assert run["agent_revision_id"] is None
    spans = exporter.get_finished_spans()
    assert spans
    for span in spans:
        attributes = dict(span.attributes or {})
        assert attributes["a13n.observation.metadata.service_run_id"] == child.execution_id
        assert attributes["a13n.observation.metadata.agent_id"] == parent["id"]
        assert "a13n.observation.metadata.agent_revision_id" not in attributes


@pytest.mark.parametrize(
    ("configure", "path", "authorization", "ingestion_version"),
    [
        (Backend.langfuse, "/api/public/otel/v1/traces", "Basic " + base64.b64encode(b"pk-lf-1:sk-lf-1").decode(), "4"),
        (Backend.logfire, "/v1/traces", "write-token", None),
    ],
)
async def test_tracing_exports_to_the_configured_backend(
    backend: Backend,
    configure: Callable[[Backend], TraceProvider],
    path: str,
    authorization: str,
    ingestion_version: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budget = 1600
    monkeypatch.setenv(OTLP_TRACES_MAX_REQUEST_BYTES_ENV, str(budget))
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_COMPRESSION", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_COMPRESSION", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TIMEOUT", "8.0")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_TIMEOUT", "5.5")
    with patch.object(Session, "post", autospec=True, side_effect=Session.post) as post:
        async with open_instrumentation(
            configure(backend),
            metered=False,
            content=HarnessTraceContent.NONE,
            environment="staging",
            release="2026.12",
        ) as instrumentation:
            assert instrumentation is not None and instrumentation.trace_content is HarnessTraceContent.NONE
            tracer = instrumentation.get_tracer("test")
            for index in range(3):
                with tracer.start_as_current_span(f"probe-{index}", attributes={"test.payload": "x" * 800}):
                    pass
        assert post.call_count == 3
        assert all(0 < call.kwargs["timeout"] <= 5.5 for call in post.call_args_list)

    # Exit flushes all queued spans through the configured route and auth.
    assert len(backend.requests) == 3
    names = []
    for request in backend.requests:
        assert request.url.path == path
        assert request.headers["authorization"] == authorization
        assert request.headers.get("x-langfuse-ingestion-version") == ingestion_version
        assert request.headers["content-encoding"] == "gzip"
        decoded = decompress(request.content)
        assert len(decoded) <= budget
        message = ExportTraceServiceRequest.FromString(decoded)
        resource = {a.key: a.value.string_value for a in message.resource_spans[0].resource.attributes}
        assert resource["deployment.environment.name"] == "staging"
        assert resource["langfuse.release"] == "2026.12"
        names.extend(
            span.name for resource in message.resource_spans for scope in resource.scope_spans for span in scope.spans
        )
    assert names == ["probe-0", "probe-1", "probe-2"]

    async with open_instrumentation(None, metered=False, content=HarnessTraceContent.STANDARD) as disabled:
        assert disabled is None


def test_telemetry_settings_select_one_complete_backend() -> None:
    assert Telemetry().trace_config() is None
    with pytest.raises(ValidationError):
        Telemetry.model_validate({"trace_backend": "langfuse", "trace_url": "https://cloud.langfuse.com"})
    with pytest.raises(ValidationError):
        Telemetry.model_validate({"trace_backend": "logfire", "trace_url": "https://user:pw@logfire.test"})
    selected = Telemetry.model_validate(
        {
            "trace_backend": "langfuse",
            "trace_url": "https://cloud.langfuse.com/",
            "langfuse_public_key": "pk-lf-1",
            "langfuse_secret_key": "sk-lf-1",
        }
    ).trace_config()
    assert selected == Langfuse("https://cloud.langfuse.com", "pk-lf-1", "sk-lf-1", 10)
    assert "sk-lf-1" not in repr(selected)
    config = {"trace_backend": "langfuse", "trace_url": "https://cloud.langfuse.com", "langfuse_secret_key": "sk-lf-1"}
    for fields in ({}, {"langfuse_public_key": "pk", "langfuse_project_id": "project"}):
        with pytest.raises(ValidationError, match="exactly one"):
            Telemetry.model_validate({**config, **fields})
    for field in ("trace_environment", "trace_release", "langfuse_project_id"):
        for value in (" ", "x" * 257):
            with pytest.raises(ValidationError, match=field):
                Telemetry.model_validate({field: value})


@pytest.mark.parametrize("transport", ["http", "mcp"])
async def test_attempt_trace_returns_only_the_attempts_spans_redacted(
    api: SimpleNamespace, backend: Backend, transport: str
) -> None:
    run_id, attempt_id = await started_attempt(api)
    own = scope(api, run_id=run_id, run_attempt_id=attempt_id)
    rows = [
        logfire_row("a" * 16, {**own, "a13n.input": json.dumps({"prompt": "hi", "api_key": "sk-live"})}),
        logfire_row(
            "b" * 16,
            {
                **own,
                "langfuse.observation.type": "generation",
                "gen_ai.response.model": "gpt-5.5",
                "gen_ai.usage.input_tokens": 12,
                "http.request.header.authorization": "Bearer abc",
                "a13n.output": json.dumps("use Bearer xyz now"),
            },
            parent="a" * 16,
        ),
        logfire_row("c" * 16, {**own, ORGANIZATION: "org_foreign"}),
        logfire_row("d" * 16, {**own, ATTEMPT: "rat_other"}),
        logfire_row("e" * 16, {key: value for key, value in own.items() if key != ATTEMPT}),
    ]
    query_through(api, backend.answer(httpx2.Response(200, json={"data": rows})).logfire())

    if transport == "mcp":
        async with mcp_client(api, await mcp_key(api)) as http:
            result = await mcp_call(
                http, api, "GET", "/runs/{run_id}/attempts/{attempt_id}/trace", run_id=run_id, attempt_id=attempt_id
            )
        assert result["status"] == 200
        body = result["body"]
    else:
        response = await api.client.get(f"{api.api}/runs/{run_id}/attempts/{attempt_id}/trace")
        assert response.status_code == 200, response.text
        body = response.json()
    assert [item["id"] for item in body["items"]] == ["a" * 16, "b" * 16]
    assert body["next_cursor"] is None
    root, child = body["items"]
    assert root["input"] == {"prompt": "hi", "api_key": "[REDACTED]"}
    assert child["attributes"]["http.request.header.authorization"] == "[REDACTED]"
    assert child["output"] == "use Bearer [REDACTED] now"
    assert (child["kind"], child["model"], child["usage"]) == ("generation", "gpt-5.5", {"input_tokens": 12})

    [request] = backend.requests
    assert request.headers["authorization"] == "read-token"
    sql = json.loads(request.content)["sql"]
    assert all(f"attributes->>'{key}' = '{value}'" in sql for key, value in own.items())


async def test_trace_queries_authorize_the_workspace_before_resolving_ids(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    run_id, attempt_id = await started_attempt(api)
    other = await add_workspace(api)
    provider = backend.logfire()
    storage, workspace = api.runtime.storage, api.tenant.workspace_id
    stranger = Principal("usr_stranger", "user", (Grant(api.tenant.organization_id, other, BUILT_IN_ROLES["admin"]),))

    denied = [
        traces.list_attempt_spans(storage, provider, stranger, workspace, run_id, attempt_id, limit=10, cursor=None),
        traces.list_traces(
            storage,
            provider,
            stranger,
            workspace,
            session_id=None,
            thread_id=None,
            run_id=None,
            attributes=(),
            started_after=None,
            started_before=None,
            limit=10,
            cursor=None,
        ),
        traces.get_trace(storage, provider, stranger, workspace, TRACE),
        traces.list_trace_spans(storage, provider, stranger, workspace, TRACE, limit=10, cursor=None),
        traces.describe_backend(storage, provider, stranger, workspace),
    ]
    for call in denied:
        with pytest.raises(ServiceError) as error:
            await call
        assert error.value.code == "forbidden"

    # The run exists, but not in the workspace the caller named and may read.
    with pytest.raises(ServiceError) as error:
        await traces.list_attempt_spans(storage, provider, admin(api), other, run_id, attempt_id, limit=10, cursor=None)
    assert (error.value.code, error.value.details["kind"]) == ("not_found", "run")
    with pytest.raises(ServiceError) as error:
        await traces.list_attempt_spans(
            storage, provider, admin(api), workspace, run_id, "rat_x", limit=10, cursor=None
        )
    assert (error.value.code, error.value.details["kind"]) == ("not_found", "attempt")
    assert backend.requests == []


async def test_workspace_traces_page_through_langfuse_within_scope(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    own, foreign = scope(api), scope(api, "ws_foreign")
    root = langfuse_row("obs-root", {"attributes": {**own, "a13n.observation.session.id": THREAD}})
    # Langfuse may also flatten attribute keys into the metadata object.
    child = langfuse_row("obs-child", {f"attributes.{key}": value for key, value in own.items()}, parent="obs-root")
    backend.answer(
        httpx2.Response(
            200, json={"data": [root, langfuse_row("obs-x", {"attributes": foreign})], "meta": {"cursor": "p2"}}
        ),
        httpx2.Response(200, json={"data": [], "meta": {}}),
        httpx2.Response(200, json={"data": [root], "meta": {}}),
        httpx2.Response(200, json={"data": [], "meta": {}}),
        httpx2.Response(200, json={"data": [root, child, langfuse_row("obs-y", {"attributes": foreign})], "meta": {}}),
    )
    query_through(api, backend.langfuse())
    listing = f"{api.api}/traces"

    first = (await api.client.get(listing, params={"thread_id": THREAD})).json()
    assert [item["id"] for item in first["items"]] == ["obs-root"]
    assert (first["items"][0]["kind"], first["items"][0]["input"]) == ("agent", {"prompt": "hi"})
    request = backend.requests[0]
    assert request.headers["authorization"] == "Basic " + base64.b64encode(b"pk-lf-1:sk-lf-1").decode()
    assert "x-langfuse-ingestion-version" not in request.headers
    filters = json.loads(request.url.params["filter"])
    assert {"type": "boolean", "column": "isRootObservation", "operator": "=", "value": True} in filters
    matched = {item["key"]: item["value"] for item in filters if item["type"] == "stringObject"}
    assert matched == {f"attributes.{key}": value for key, value in scope(api, thread_id=THREAD).items()}

    second = (await api.client.get(listing, params={"thread_id": THREAD, "cursor": first["next_cursor"]})).json()
    assert second == {"items": [], "next_cursor": None}
    assert backend.requests[1].url.params["cursor"] == "p2"
    assert json.loads(backend.requests[1].url.params["filter"]) == filters

    # A cursor is bound to the query it continues.
    reused = await api.client.get(listing, params={"cursor": first["next_cursor"]})
    assert (reused.status_code, reused.json()["error"]["code"]) == (400, "invalid_cursor")
    window = await api.client.get(
        listing, params={"started_after": "2026-09-23T10:00:00Z", "started_before": "2026-09-01T00:00:00Z"}
    )
    assert window.status_code == 400
    assert len(backend.requests) == 2

    trace = await api.client.get(f"{api.api}/traces/{TRACE}")
    assert (trace.status_code, trace.json()["id"]) == (200, "obs-root")
    assert {"type": "string", "column": "traceId", "operator": "=", "value": TRACE} in json.loads(
        backend.requests[2].url.params["filter"]
    )
    missing = await api.client.get(f"{api.api}/traces/{'f' * 32}")
    assert (missing.status_code, missing.json()["error"]["details"]["kind"]) == (404, "trace")
    spans = (await api.client.get(f"{api.api}/traces/{TRACE}/spans")).json()
    assert [item["id"] for item in spans["items"]] == ["obs-root", "obs-child"]
    assert (spans["items"][1]["status"], spans["items"][1]["model"]) == ("error", "gpt-5.5")
    assert (await api.client.get(f"{api.api}/traces/not-a-trace")).status_code == 400


@pytest.mark.parametrize("root", [True, False])
async def test_exact_langfuse_reads_continue_empty_and_out_of_scope_pages(trace_http, backend: Backend, root: bool):
    identity = "b" * 16
    provider = Telemetry.model_validate(
        {
            "trace_backend": "langfuse",
            "trace_url": backend.url + "/base/",
            "langfuse_project_id": "project",
            "langfuse_secret_key": "sk-lf-1",
        }
    ).trace_config(_LOCAL_POLICY)
    assert isinstance(provider, Langfuse)
    assert provider.otlp_headers == {
        "Authorization": "Bearer sk-lf-1",
        "langfuse-project-id": "project",
        "x-langfuse-ingestion-version": "4",
    }
    assert replace(provider, project_id="other").query_identity != provider.query_identity
    query_through(trace_http, provider)
    row = langfuse_row(identity, {"attributes": scope(trace_http)}, parent=None if root else "a" * 16)
    row.update(
        projectId="project",
        sessionId="session/1",
        traceName="attempt",
        userId="operator",
        tags=["revision"],
        environment="test",
        version="v1",
        release="release-1",
        completionStartTime="2026-09-23T10:00:00.250Z",
        timeToFirstToken=0 if root else None,
        costDetails={"input": "0.0001"},
        modelParameters={"api_key": "secret", "temperature": 0},
    )
    foreign = {**row, "metadata": {"attributes": scope(trace_http, "ws_other")}}
    backend.answer(
        httpx2.Response(200, json={"data": [], "meta": {"cursor": "p2"}}),
        httpx2.Response(200, json={"data": [foreign], "meta": {"cursor": "p3"}}),
        httpx2.Response(200, json={"data": [row], "meta": {}}),
    )
    path = f"{trace_http.api}/traces/{TRACE}" + ("" if root else f"/spans/{identity}")
    response = await trace_http.client.get(path)
    assert response.status_code == 200, response.text
    span = response.json()
    assert span["time_to_first_token_seconds"] == (0 if root else 0.25)
    assert span["model_parameters"] == {"api_key": "[REDACTED]", "temperature": 0}
    assert span["cost_details"] == {"input": "0.0001"}
    assert [
        span[key] for key in ("environment", "version", "release", "trace_name", "session_id", "user_id", "tags")
    ] == ["test", "v1", "release-1", "attempt", "session/1", "operator", ["revision"]]
    base = f"{backend.url}/base/project/project"
    assert span["session_url"] == f"{base}/sessions/session%2F1"
    assert span["source_url"] == f"{base}/traces/{TRACE}" + ("" if root else f"?observation={identity}")
    assert [r.url.params.get("cursor") for r in backend.requests] == [None, "p2", "p3"]
    assert len({r.url.params["filter"] for r in backend.requests}) == 1
    request = backend.requests[0]
    assert request.headers["authorization"] == "Bearer sk-lf-1"
    assert request.headers["langfuse-project-id"] == "project"
    assert {"time", "trace_context", "metrics"} <= set(request.url.params["fields"].split(","))


@pytest.mark.parametrize("cursors,limit", [(["a", "a"], 4), (["a", "b"], 2)])
async def test_exact_read_cursor_loop_or_limit_is_unavailable(
    trace_http, backend: Backend, monkeypatch, cursors, limit
):
    monkeypatch.setattr(traces, "MAX_PAGES", limit)
    query_through(trace_http, backend.langfuse())
    backend.answer(*(httpx2.Response(200, json={"data": [], "meta": {"cursor": cursor}}) for cursor in cursors))
    response = await trace_http.client.get(f"{trace_http.api}/traces/{TRACE}")
    assert response.status_code == 503
    assert response.json()["error"]["details"]["dependency"] == "trace:langfuse"
    assert len(backend.requests) == 2


async def test_exact_read_deadline_spans_distinct_continuations(trace_http, backend: Backend, monkeypatch):
    async def slow_page(self: Langfuse, query: SpanQuery) -> SpanPage:
        await anyio.sleep(0.01)
        return SpanPage(items=[], next_cursor={None: "a", "a": "b", "b": "c", "c": None}[query.cursor])

    monkeypatch.setattr(traces, "EXACT_READ_SECONDS", 0.02)
    monkeypatch.setattr(Langfuse, "query", slow_page)
    query_through(trace_http, backend.langfuse())
    response = await trace_http.client.get(f"{trace_http.api}/traces/{TRACE}")
    assert response.status_code == 503
    assert response.json()["error"]["details"]["dependency"] == "trace:langfuse"


async def test_workspace_traces_select_a_session_and_root_attributes(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    selected = {"gen_ai.agent.name": "support", "deployment": "blue:green"}
    own = scope(api, session_id=SESSION)
    rows = [
        langfuse_row("obs-a", {"attributes": {**own, **selected}}),
        langfuse_row("obs-b", {"attributes": {**own, "gen_ai.agent.name": "support"}}),
        langfuse_row("obs-c", {"attributes": {**scope(api, session_id=OTHER_SESSION), **selected}}),
    ]
    backend.answer(httpx2.Response(200, json={"data": rows, "meta": {"cursor": "p2"}}))
    query_through(api, backend.langfuse())
    listing = f"{api.api}/traces"
    params = {"session_id": SESSION, "attribute": ["gen_ai.agent.name:support", "deployment:blue:green"]}

    response = await api.client.get(listing, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == ["obs-a"]
    filters = json.loads(backend.requests[0].url.params["filter"])
    matched = {item["key"]: item["value"] for item in filters if item["type"] == "stringObject"}
    assert matched == {f"attributes.{key}": value for key, value in {**selected, **own}.items()}

    # A cursor continues only the selection and window it was issued for.
    narrower = {**params, "attribute": ["gen_ai.agent.name:support"], "cursor": body["next_cursor"]}
    reused = await api.client.get(listing, params=narrower)
    assert (reused.status_code, reused.json()["error"]["code"]) == (400, "invalid_cursor")
    later = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    moved = await api.client.get(listing, params={**params, "started_after": later, "cursor": body["next_cursor"]})
    assert (moved.status_code, moved.json()["error"]["code"]) == (400, "invalid_cursor")
    assert len(backend.requests) == 1


async def test_numeric_and_boolean_attributes_match_as_the_backend_selected_them(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    own = scope(api)
    rows = [
        logfire_row("a" * 16, {**own, "http.status_code": 200, "retry.enabled": True}),
        logfire_row("b" * 16, {**own, "http.status_code": "200", "retry.enabled": "true"}),
        logfire_row("c" * 16, {**own, "http.status_code": 200.5, "retry.enabled": True}),
        logfire_row("d" * 16, {**own, "http.status_code": 200, "retry.enabled": False}),
        logfire_row("e" * 16, {**own, "http.status_code": [200], "retry.enabled": True}),
    ]
    query_through(api, backend.answer(httpx2.Response(200, json={"data": rows})).logfire())

    response = await api.client.get(
        f"{api.api}/traces", params={"attribute": ["http.status_code:200", "retry.enabled:true"]}
    )
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == ["a" * 16, "b" * 16]
    sql = json.loads(backend.requests[0].content)["sql"]
    assert "attributes->>'http.status_code' = '200'" in sql and "attributes->>'retry.enabled' = 'true'" in sql


@pytest.mark.parametrize("provider_kind", ["langfuse", "logfire"])
async def test_agent_filter_intersects_scope_and_keeps_legacy_queries(api, backend, provider_kind):
    from a13n_service.runs import trace_tools

    agent_id = new_object_id("ap")
    agent_key = "a13n.observation.metadata.agent_id"
    own = scope(api, session_id=SESSION, run_id="run_" + "1" * 27)
    values = [
        {**own, agent_key: agent_id, "stage": "prod"},
        {**own, agent_key: new_object_id("ap"), "stage": "prod"},
        {**own, "stage": "prod"},
        {**own, agent_key: agent_id, "stage": "dev"},
        {**own, agent_key: agent_id, "stage": "prod", ORGANIZATION: "org_foreign"},
    ]
    rows = [
        langfuse_row(f"{index:016x}", {"attributes": attributes})
        if provider_kind == "langfuse"
        else logfire_row(f"{index:016x}", attributes)
        for index, attributes in enumerate(values, start=1)
    ]
    answer = httpx2.Response(200, json={"data": rows, "meta": {}})
    provider = getattr(backend, provider_kind)()
    query_through(api, provider)
    params = {
        "session_id": SESSION,
        "run_id": own["a13n.observation.metadata.service_run_id"],
        "attribute": ["stage:prod"],
    }
    key = await mcp_key(api)
    async with mcp_client(api, key) as mcp_http:
        for transport in ("http", "mcp", "native"):
            backend.requests.clear()
            backend.answer(answer, answer)

            async def listing(filters, *, _transport=transport):
                if _transport == "mcp":
                    response = await mcp_call(mcp_http, api, "GET", "/traces", **filters)
                    assert response["status"] == 200, response
                    return response["body"]
                if _transport == "native":
                    context = SimpleNamespace(
                        runtime=replace(api.runtime, traces=provider),
                        actor=admin(api),
                        workspace_id=api.tenant.workspace_id,
                    )
                    return (await trace_tools.list_traces(context, **filters)).model_dump(mode="json")
                response = await api.client.get(f"{api.api}/traces", params=filters)
                assert response.status_code == 200, response.text
                return response.json()

            filtered = await listing({**params, "agent_id": agent_id})
            assert [item["id"] for item in filtered["items"]] == ["0000000000000001"]
            if provider_kind == "langfuse":
                filters = json.loads(backend.requests[0].url.params["filter"])
                assert {
                    "key": f"attributes.{agent_key}",
                    "type": "stringObject",
                    "column": "metadata",
                    "operator": "=",
                    "value": agent_id,
                } in filters
            else:
                assert f"attributes->>'{agent_key}' = '{agent_id}'" in json.loads(backend.requests[0].content)["sql"]
            legacy = await listing(params)
            assert [item["id"] for item in legacy["items"]] == [f"{index:016x}" for index in (1, 2, 3)]


async def test_agent_filter_is_bound_to_list_cursor_and_validated_before_provider(trace_http, backend):
    api = trace_http
    agent_id = new_object_id("ap")
    own = scope(api, agent_id=agent_id)
    backend.answer(
        httpx2.Response(200, json={"data": [langfuse_row("root", {"attributes": own})], "meta": {"cursor": "next"}})
    )
    query_through(api, backend.langfuse())
    listing = f"{api.api}/traces"
    result = await api.client.get(listing, params={"agent_id": agent_id})
    assert result.status_code == 200, result.text
    cursor = result.json()["next_cursor"]
    assert cursor
    for filters in ({}, {"agent_id": new_object_id("ap")}):
        changed = await api.client.get(listing, params={**filters, "cursor": cursor})
        assert (changed.status_code, changed.json()["error"]["code"]) == (400, "invalid_cursor")
    invalid = await api.client.get(listing, params={"agent_id": "not-an-id"})
    assert invalid.status_code == 400
    assert len(backend.requests) == 1


async def test_attribute_selectors_never_name_correlation_or_credentials(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    refused = {
        "count": [f"key{index}:value" for index in range(traces.MAX_ATTRIBUTE_SELECTORS + 1)],
        "separator": ["no-separator"],
        "empty-key": [":value"],
        "key-length": ["k" * 129 + ":value"],
        "value-length": ["key:" + "v" * 257],
        "duplicate": ["key:one", "key:two"],
        "correlation": [f"{ORGANIZATION}:org_foreign"],
        "reserved": ["a13n.thread.id:thread_1"],
        "credential-key": ["http.request.header.authorization:secret"],
        "credential-value": ["note:Bearer abc123"],
    }
    query_through(api, backend.logfire())
    for case, selectors in refused.items():
        response = await api.client.get(f"{api.api}/traces", params={"attribute": selectors})
        assert (response.status_code, response.json()["error"]["details"]["fields"][0]["field"]) == (
            400,
            "attribute",
        ), case
    assert backend.requests == []


async def test_logfire_maps_native_gen_ai_observations(trace_http, backend: Backend):
    own = scope(trace_http)
    root = logfire_row(
        "a" * 16,
        {
            **own,
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.usage.cached": False,
            "gen_ai.aggregated_usage.input_tokens": 20,
            "gen_ai.aggregated_usage.output_tokens": 8,
            "a13n.input": None,
            "pydantic_ai.all_messages": '["hello"]',
            "final_result": "done",
            "a13n.observation.name": "attempt",
            "a13n.observation.labels": ["snapshot", None, 1],
            "session.id": "thread",
            "user.id": "operator",
        },
    )
    root["otel_resource_attributes"] = {
        "deployment.environment.name": "test",
        "service.version": "v1",
        "langfuse.release": "r1",
    }
    generation = logfire_row(
        "b" * 16,
        {
            **own,
            "gen_ai.operation.name": "chat",
            "langfuse.observation.type": "span",
            "langfuse.trace.tags": "snapshot",
            "gen_ai.usage.input_tokens": 12,
            "gen_ai.aggregated_usage.input_tokens": 20,
            "gen_ai.aggregated_usage.output_tokens": 8,
            "a13n.input": "",
            "a13n.output": False,
            "gen_ai.response.time_to_first_chunk": 0,
            "gen_ai.client.operation.time_to_first_chunk": 0.25,
        },
        parent=root["span_id"],
    )
    tool = logfire_row(
        "c" * 16,
        {
            **own,
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.call.arguments": '{"query":"hello"}',
            "gen_ai.tool.call.result": "false",
        },
        parent=root["span_id"],
    )
    backend.answer(httpx2.Response(200, json={"data": [root, generation, tool]}))
    query_through(trace_http, backend.logfire())
    response = await trace_http.client.get(f"{trace_http.api}/traces/{TRACE}/spans")
    assert response.status_code == 200, response.text
    agent, model, call = response.json()["items"]
    assert (agent["kind"], agent["input"], agent["output"]) == ("agent", ["hello"], "done")
    assert [
        agent[key] for key in ("environment", "version", "release", "trace_name", "session_id", "user_id", "tags")
    ] == ["test", "v1", "r1", "attempt", "thread", "operator", ["snapshot"]]
    assert (model["kind"], model["time_to_first_token_seconds"]) == ("generation", 0)
    assert agent["usage"] == {"input_tokens": 20, "output_tokens": 8}
    assert model["usage"] == {"input_tokens": 12}
    assert model["tags"] == ["snapshot"]
    assert model["input"] == "" and model["output"] is False
    assert (call["kind"], call["input"], call["output"]) == ("tool", {"query": "hello"}, False)


async def test_logfire_spans_carry_level_scope_resource_events_and_links_redacted(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    link = {"context": {"trace_id": "f" * 32, "span_id": "e" * 16}, "attributes": {"token": "t-1"}}
    row = {
        **logfire_row("a" * 16, scope(api)),
        "level": "warn",
        "otel_resource_attributes": json.dumps({"service.name": "a13n-service", "api_key": "sk-live"}),
        "otel_scope_name": "a13n-harness",
        "otel_scope_version": "1.2.0",
        "otel_events": [
            {
                "event_name": "exception",
                "event_timestamp": "2026-09-23T10:00:00.5Z",
                "attributes": {"exception.message": "refused Bearer abc", "password": "hunter2"},
            }
        ],
        "otel_links": json.dumps([link]),
    }
    backend.answer(httpx2.Response(200, json={"data": [row]}))
    query_through(api, backend.logfire())

    response = await api.client.get(f"{api.api}/traces/{TRACE}")
    assert response.status_code == 200, response.text
    span = response.json()
    assert (span["level"], span["source_url"]) == ("warn", None)
    assert span["scope"] == {"name": "a13n-harness", "version": "1.2.0"}
    assert span["resource_attributes"] == {"service.name": "a13n-service", "api_key": "[REDACTED]"}
    [event] = span["events"]
    assert (event["name"], datetime.fromisoformat(event["timestamp"])) == (
        "exception",
        datetime(2026, 9, 23, 10, 0, 0, 500000, tzinfo=UTC),
    )
    assert event["attributes"] == {"exception.message": "refused Bearer [REDACTED]", "password": "[REDACTED]"}
    assert span["links"] == [{"trace_id": "f" * 32, "span_id": "e" * 16, "attributes": {"token": "[REDACTED]"}}]
    sql = json.loads(backend.requests[0].content)["sql"]
    assert "level_name(level) AS level" in sql and "otel_links" in sql


async def test_langfuse_spans_carry_level_resource_scope_and_a_source_url(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    metadata = {
        "attributes": scope(api),
        "resourceAttributes": {"service.name": "a13n-service", "client_secret": "s-1"},
        # Langfuse may also flatten a namespace into the metadata object.
        "scope.name": "a13n-harness",
        "scope.version": "1.2.0",
    }
    row = {
        **langfuse_row("obs-root", metadata),
        "projectId": "project/1",
        "level": "WARNING",
        "completionStartTime": "",
    }
    backend.answer(httpx2.Response(200, json={"data": [row], "meta": {}}))
    query_through(api, backend.langfuse())

    response = await api.client.get(f"{api.api}/traces/{TRACE}")
    assert response.status_code == 200, response.text
    span = response.json()
    assert (span["level"], span["status"]) == ("warning", "ok")
    assert span["time_to_first_token_seconds"] is None
    assert span["resource_attributes"] == {"service.name": "a13n-service", "client_secret": "[REDACTED]"}
    assert span["scope"] == {"name": "a13n-harness", "version": "1.2.0"}
    assert (span["events"], span["links"]) == ([], [])
    # The UI link names the project and trace only; the key pair stays in the query's header.
    assert span["source_url"] == f"{backend.url}/project/project%2F1/traces/{TRACE}"
    assert backend.requests[0].url.params["expandMetadata"] == "attributes,resourceAttributes,scope"


async def test_trace_backend_names_the_configured_backend(trace_http: SimpleNamespace, backend: Backend) -> None:
    api = trace_http
    unconfigured = await api.client.get(f"{api.api}/trace-backend")
    assert (unconfigured.status_code, unconfigured.json()) == (200, {"type": None, "queryable_since": None})

    query_through(api, backend.langfuse())
    response = await api.client.get(f"{api.api}/trace-backend")
    assert response.status_code == 200, response.text
    described = response.json()
    assert described["type"] == "langfuse"
    since = datetime.fromisoformat(described["queryable_since"])
    assert abs(since - (datetime.now(UTC) - traces.MAX_WINDOW)) < timedelta(minutes=1)
    assert backend.requests == []


@pytest.mark.parametrize("provider", ["langfuse", "logfire"])
async def test_overview_and_single_span_queries_preserve_display_and_select_content(
    trace_http: SimpleNamespace, backend: Backend, provider: str
) -> None:
    api = trace_http
    identity = "b" * 16
    own = {**scope(api), "a13n.input": "x" * 1_850_000, "api_key": "private"}
    if provider == "langfuse":
        row = langfuse_row(identity, {"attributes": own})
        body = {"data": [row], "meta": {}}
        configured = backend.langfuse()
    else:
        row = logfire_row(identity, own)
        body = {"data": [row]}
        configured = backend.logfire()
    backend.answer(httpx2.Response(200, json=body), httpx2.Response(200, json=body))
    query_through(api, configured)
    listing = await api.client.get(f"{api.api}/traces/{TRACE}/spans", params={"view": "overview"})
    assert listing.status_code == 200, listing.text
    (item,) = listing.json()["items"]
    assert len(listing.content) < 1000 and item["view"] == "overview"
    detail = await api.client.get(f"{api.api}/traces/{TRACE}/spans/{identity}")
    assert detail.status_code == 200, detail.text[:1000]
    full = detail.json()
    assert full["attributes"]["a13n.input"] == own["a13n.input"]
    assert full["attributes"]["api_key"] == "[REDACTED]"
    assert all(full[key] == value for key, value in item.items() if key != "view")
    first, second = backend.requests
    if provider == "langfuse":
        assert "io" not in first.url.params["fields"].split(",")
        assert first.url.params["expandMetadata"] == "attributes"
        assert "io" in second.url.params["fields"].split(",")
        filters = json.loads(second.url.params["filter"])
        for column, value in (("traceId", TRACE), ("id", identity)):
            assert {"type": "string", "column": column, "operator": "=", "value": value} in filters
    else:
        first_sql, second_sql = (json.loads(request.content)["sql"] for request in (first, second))
        assert "otel_events" not in first_sql and "otel_events" in second_sql
        assert f"trace_id = '{TRACE}'" in second_sql and f"span_id = '{identity}'" in second_sql


def selects_only(request: httpx2.Request, provider: str, identity: str) -> bool:
    """Whether the backend request selects exactly the one span `identity` of TRACE."""
    if provider == "langfuse":
        filters = json.loads(request.url.params["filter"])
        return request.url.params["limit"] == "1" and all(
            {"type": "string", "column": column, "operator": "=", "value": value} in filters
            for column, value in (("traceId", TRACE), ("id", identity))
        )
    sql = json.loads(request.content)["sql"]
    return f"trace_id = '{TRACE}'" in sql and f"span_id = '{identity}'" in sql and sql.endswith("LIMIT 2")


@pytest.mark.parametrize("provider", ["langfuse", "logfire"])
async def test_span_content_reads_one_span_from_a_trace_whose_pages_exceed_the_bound(
    trace_http: SimpleNamespace, backend: Backend, provider: str
) -> None:
    api = trace_http
    identity = "c" * 16
    own = {**scope(api), "a13n.note": "evidence " * 200, "api_key": "private"}
    row = langfuse_row(identity, {"attributes": own}) if provider == "langfuse" else logfire_row(identity, own)

    def answer(request: httpx2.Request) -> httpx2.Response:
        # Any page wider than the selected span holds its neighbours' full content and exceeds the bound.
        if not selects_only(request, provider, identity):
            return OVERSIZED
        return httpx2.Response(200, json={"data": [row], "meta": {}})

    backend.answer(answer, answer)
    query_through(api, backend.langfuse() if provider == "langfuse" else backend.logfire())
    path = f"{api.api}/traces/{TRACE}/spans/{identity}/content"
    response = await api.client.get(path, params={"section": "attributes", "limit": 100})
    assert response.status_code == 200, response.text[:1000]
    fragment = response.json()
    assert fragment["has_more"] and "private" not in response.text
    following = await api.client.get(
        path,
        params={
            "section": "attributes",
            "offset": fragment["next_offset"],
            "version": fragment["version"],
            "limit": 100,
        },
    )
    assert following.status_code == 200, following.text[:1000]
    assert following.json()["offset"] == fragment["next_offset"]
    assert len(backend.requests) == 2
    assert all(selects_only(request, provider, identity) for request in backend.requests)

    # A trace without that span is answered without paging through the trace.
    backend.answer(httpx2.Response(200, json={"data": [], "meta": {}}))
    missing = await api.client.get(f"{api.api}/traces/{TRACE}/spans/{'e' * 16}/content")
    assert missing.status_code == 404 and missing.json()["error"]["details"]["kind"] == "span"
    assert len(backend.requests) == 3


async def test_span_content_too_large_for_one_response_is_an_explicit_size_error(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    identity = "c" * 16
    backend.answer(OVERSIZED)
    query_through(api, backend.logfire())
    response = await api.client.get(
        f"{api.api}/traces/{TRACE}/spans/{identity}/content", params={"section": "input", "limit": 100}
    )
    assert response.status_code == 413, response.text
    error = response.json()["error"]
    assert error["code"] == "payload_too_large"
    assert error["details"] == {
        "dependency": "trace:logfire",
        "limit": MAX_RESPONSE_BYTES,
        "kind": "span",
        "id": identity,
    }
    assert identity in error["message"] and "unavailable" not in error["message"]
    assert len(backend.requests) == 1 and selects_only(backend.requests[0], "logfire", identity)


async def test_logfire_pages_continue_after_the_last_row(trace_http: SimpleNamespace, backend: Backend) -> None:
    api = trace_http
    own = scope(api)
    rows = [
        logfire_row("a" * 16, own, start="2026-09-23T10:00:02.000001Z"),
        logfire_row("b" * 16, own, start="2026-09-23T10:00:01.000001Z"),
    ]
    backend.answer(httpx2.Response(200, json={"data": rows}), httpx2.Response(200, json={"data": rows[1:]}))
    provider, storage = backend.logfire(), api.runtime.storage

    first = await traces.list_trace_spans(
        storage, provider, admin(api), api.tenant.workspace_id, TRACE, limit=1, cursor=None
    )
    assert [span.id for span in first.items] == ["a" * 16] and first.next_cursor is not None
    await traces.list_trace_spans(
        storage, provider, admin(api), api.tenant.workspace_id, TRACE, limit=1, cursor=first.next_cursor
    )
    sql = json.loads(backend.requests[1].content)["sql"]
    assert "start_timestamp < '2026-09-23T10:00:02.000001Z' OR" in sql

    # A service cursor whose backend position was altered is refused before any request.
    kind, owner, _, after, before = json.loads(base64.urlsafe_b64decode(first.next_cursor))
    tampered = cursors.encode(kind, owner, json.dumps(["x", "' OR 1=1 --", "y"]), after, before)
    with pytest.raises(ServiceError) as error:
        await traces.list_trace_spans(
            storage, provider, admin(api), api.tenant.workspace_id, TRACE, limit=1, cursor=tampered
        )
    assert error.value.code == "invalid_cursor"
    assert len(backend.requests) == 2


async def test_mcp_trace_unavailable_and_foreign_run_do_not_bypass_http(api: SimpleNamespace, backend: Backend) -> None:
    run_id, attempt_id = await started_attempt(api)
    async with mcp_client(api, await mcp_key(api)) as http:
        unavailable = await mcp_call(http, api, "GET", "/traces")
        assert unavailable["status"] == 503
        assert unavailable["body"]["error"]["details"] == {"dependency": "trace"}
    other = await add_workspace(api)
    query_through(api, backend.logfire())
    async with mcp_client(api, await mcp_key(api, other)) as http:
        foreign = await mcp_call(
            http, api, "GET", "/runs/{run_id}/attempts/{attempt_id}/trace", run_id=run_id, attempt_id=attempt_id
        )
        assert foreign["status"] == 404
    assert not backend.requests


async def test_backend_failures_are_unavailable(trace_http: SimpleNamespace, backend: Backend) -> None:
    api = trace_http
    failures: dict[str, httpx2.Response | str] = {
        "status": httpx2.Response(500, json={"detail": "down"}),
        "redirect": httpx2.Response(302, headers={"location": "http://127.0.0.1:9/elsewhere"}),
        "connection": DROP,
        "json": httpx2.Response(200, content=b"{"),
        "shape": httpx2.Response(200, json={"rows": []}),
        "row": httpx2.Response(200, json={"data": [{"trace_id": TRACE}]}),
    }
    for sent, (case, answer) in enumerate(failures.items(), start=1):
        provider = backend.answer(answer).logfire()
        with pytest.raises(ServiceError) as error:
            await traces.list_trace_spans(
                api.runtime.storage, provider, admin(api), api.tenant.workspace_id, TRACE, limit=10, cursor=None
            )
        assert (error.value.code, error.value.details) == ("unavailable", {"dependency": "trace:logfire"}), case
        # One request each: a failure is never retried.
        assert len(backend.requests) == sent, case


async def test_oversized_backend_responses_are_size_errors_not_outages(
    trace_http: SimpleNamespace, backend: Backend
) -> None:
    api = trace_http
    provider = backend.answer(OVERSIZED, OVERSIZED).logfire()
    storage, actor, workspace_id = api.runtime.storage, admin(api), api.tenant.workspace_id
    with pytest.raises(ServiceError) as error:
        await traces.list_trace_spans(storage, provider, actor, workspace_id, TRACE, limit=1, cursor=None)
    assert (error.value.code, error.value.details) == (
        "payload_too_large",
        {"dependency": "trace:logfire", "limit": MAX_RESPONSE_BYTES},
    )
    assert "unavailable" not in error.value.message

    # A response selecting one span exceeds the bound only when that span alone does; the error names it.
    identity = "d" * 16
    with pytest.raises(ServiceError) as error:
        await traces.get_trace_span(storage, provider, actor, workspace_id, TRACE, identity)
    assert error.value.code == "payload_too_large"
    assert error.value.details == {
        "dependency": "trace:logfire",
        "limit": MAX_RESPONSE_BYTES,
        "kind": "span",
        "id": identity,
    }
    assert identity in error.value.message and str(MAX_RESPONSE_BYTES) in error.value.message
    assert len(backend.requests) == 2


async def test_slow_or_unconfigured_backends_are_unavailable(trace_http: SimpleNamespace, backend: Backend) -> None:
    api = trace_http
    slow = backend.answer(SLOW).logfire(timeout=0.05)
    for provider, dependency in ((slow, "trace:logfire"), (None, "trace")):
        with pytest.raises(ServiceError) as error:
            await traces.get_trace(api.runtime.storage, provider, admin(api), api.tenant.workspace_id, TRACE)
        assert (error.value.code, error.value.details["dependency"]) == ("unavailable", dependency)

    response = await api.client.get(f"{api.api}/traces")
    assert (response.status_code, response.json()["error"]["details"]) == (503, {"dependency": "trace"})


@pytest.mark.parametrize("provider", ["langfuse", "logfire"])
async def test_trace_queries_use_host_owned_endpoint_and_proxy(
    backend: Backend, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    from a13n_service.providers.traces import SpanQuery
    from a13n_service.settings import Telemetry

    telemetry = Telemetry.model_validate(
        {
            "trace_backend": provider,
            "trace_url": "http://169.254.169.254",
            "langfuse_public_key": "pk-test",
            "langfuse_secret_key": "sk-test",
            "logfire_write_token": "write-test",
            "logfire_read_token": "read-test",
        }
    )
    configured = telemetry.trace_config()
    assert configured is not None
    monkeypatch.setenv("HTTP_PROXY", backend.url)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    backend.answer(httpx2.Response(200, json={"data": [], "meta": {}}))
    query = SpanQuery(
        attributes={},
        started_after=datetime(2026, 9, 1, tzinfo=UTC),
        started_before=datetime(2026, 9, 2, tzinfo=UTC),
        limit=10,
    )
    page = await configured.query(query)
    assert page.items == []
    assert len(backend.requests) == 1


@pytest.mark.parametrize("provider_kind", ["langfuse", "logfire"])
async def test_business_label_filter_uses_provider_and_independent_scope_checks(api, backend, provider_kind):
    from a13n_service.infra.telemetry import attempt_observation

    context = attempt_observation(
        organization_id=api.tenant.organization_id,
        workspace_id=api.tenant.workspace_id,
        session_id=SESSION,
        thread_id=THREAD,
        run_id="run_" + "1" * 27,
        run_attempt_id="att_" + "1" * 27,
        agent_id="ap_" + "1" * 27,
        agent_revision_id=None,
        labels={"order_id": "order:123"},
    )
    own = {**scope(api), **context.root_attributes}
    values = [own, {**own, "run.label.order_id": "other"}, {**own, ORGANIZATION: "org_foreign"}]
    rows = [
        langfuse_row(f"{i:016x}", {"attributes": attributes})
        if provider_kind == "langfuse"
        else logfire_row(f"{i:016x}", attributes)
        for i, attributes in enumerate(values, 1)
    ]
    backend.answer(httpx2.Response(200, json={"data": rows, "meta": {}}))
    query_through(api, getattr(backend, provider_kind)())
    result = await api.client.get(f"{api.api}/traces", params={"attribute": "run.label.order_id:order:123"})
    assert result.status_code == 200, result.text
    assert [item["id"] for item in result.json()["items"]] == ["0000000000000001"]
    if provider_kind == "langfuse":
        filters = json.loads(backend.requests[0].url.params["filter"])
        assert any(f.get("key") == "attributes.run.label.order_id" and f["value"] == "order:123" for f in filters)
    else:
        assert "attributes->>'run.label.order_id' = 'order:123'" in json.loads(backend.requests[0].content)["sql"]


async def test_attempt_trace_continues_a_window_longer_than_global_search(trace_http, backend, monkeypatch):
    from a13n_service.infra import cursors

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=40)

    api = trace_http
    run_id, attempt_id = await started_attempt(api)
    monkeypatch.setattr(traces, "datetime", Future)
    own = scope(api, run_id=run_id, run_attempt_id=attempt_id)
    backend.answer(
        httpx2.Response(200, json={"data": [], "meta": {"cursor": "next"}}),
        httpx2.Response(200, json={"data": [langfuse_row("last", {"attributes": own})], "meta": {}}),
    )
    query_through(api, backend.langfuse())
    path = f"{api.api}/runs/{run_id}/attempts/{attempt_id}/trace"
    first = await api.client.get(path)
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    assert cursor
    owner = cursors.query_owner(sorted(own.items()), None, False, (None, None))
    position, after, before = cursors.decode(cursor, "spans", owner)
    assert datetime.fromisoformat(before) - datetime.fromisoformat(after) > timedelta(days=31)
    invalid = await api.client.get(
        path,
        params={
            "cursor": cursors.encode("spans", owner, position, after, (Future.now(UTC) + timedelta(days=1)).isoformat())
        },
    )
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "invalid_cursor"
    second = await api.client.get(path, params={"cursor": cursor})
    assert second.status_code == 200 and [item["id"] for item in second.json()["items"]] == ["last"]
    assert len(backend.requests) == 2


@pytest.mark.parametrize("access", ["deny", "allow_local"])
async def test_trace_queries_follow_deployment_private_network_policy(
    backend: Backend, access: Literal["deny", "allow_local"]
):
    policy = Providers(require_https=False, private_network_access=access).endpoint_policy
    provider = Telemetry(
        trace_backend="logfire",
        trace_url=backend.url,
        logfire_write_token=SecretStr("write-test"),
        logfire_read_token=SecretStr("read-test"),
    ).trace_config(policy)
    assert provider is not None
    backend.answer(httpx2.Response(200, json={"data": []}))
    query = SpanQuery(
        attributes={},
        started_after=datetime(2026, 9, 1, tzinfo=UTC),
        started_before=datetime(2026, 9, 2, tzinfo=UTC),
        limit=10,
    )
    if access == "deny":
        with pytest.raises(ServiceError):
            await provider.query(query)
        assert not backend.requests
    else:
        await provider.query(query)
        assert len(backend.requests) == 1

"""Exercise the Host exporter with real OTLP encoding and a fake HTTP transport."""

import gzip
import logging
import subprocess
import sys
import zlib
from unittest.mock import Mock

import pytest
from a13n_harness import otlp
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.environment_variables import (
    OTEL_EXPORTER_OTLP_COMPRESSION,
    OTEL_EXPORTER_OTLP_TRACES_COMPRESSION,
)
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from requests import Response, Session


@pytest.fixture(autouse=True)
def default_otlp_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in (
        otlp.OTLP_TRACES_MAX_REQUEST_BYTES_ENV,
        OTEL_EXPORTER_OTLP_TRACES_COMPRESSION,
        OTEL_EXPORTER_OTLP_COMPRESSION,
        "OTEL_EXPORTER_OTLP_HEADERS",
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS",
        "OTEL_TRACES_SAMPLER",
    ):
        monkeypatch.delenv(variable, raising=False)


@pytest.fixture
def spans() -> tuple[ReadableSpan, ...]:
    captured = InMemorySpanExporter()
    processor = SimpleSpanProcessor(captured)
    for resource_name in ("alpha", "omega"):
        provider = TracerProvider(resource=Resource({"name": resource_name}), shutdown_on_exit=False)
        provider.add_span_processor(processor)
        for scope in ("alpha", "omega"):
            tracer = provider.get_tracer(scope)
            for index in range(2):
                with tracer.start_as_current_span(f"{resource_name}/{scope}/{index}") as span:
                    span.add_event("event", {"text": "数据" * 30})
    result = captured.get_finished_spans()
    assert len(result) == 8
    return result


@pytest.fixture
def posts(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str | None, bytes]]:
    calls: list[tuple[str | None, bytes]] = []

    def post(session: Session, *, data: bytes, **kwargs: object) -> Response:
        calls.append((session.headers.get("Content-Encoding"), data))
        response = Response()
        response.status_code = 200
        return response

    monkeypatch.setattr(Session, "post", post)
    return calls


def _size(span: ReadableSpan) -> int:
    return encode_spans((span,)).ByteSize()


def _span_ids(payload: bytes) -> list[int]:
    request = ExportTraceServiceRequest.FromString(payload)
    return [
        int.from_bytes(span.span_id, "big")
        for resource in request.resource_spans
        for scope in resource.scope_spans
        for span in scope.spans
    ]


def test_packs_through_exact_boundary_and_exports_valid_gzip_chunks(spans, posts) -> None:
    budget = _size(spans[0]) + _size(spans[1])
    exporter = otlp.create_otlp_span_exporter(max_request_bytes=budget)
    try:
        assert exporter.export(spans) is SpanExportResult.SUCCESS
    finally:
        exporter.shutdown()

    chunks = [gzip.decompress(body) for _, body in posts]
    assert len(chunks) == 4
    assert [encoding for encoding, _ in posts] == ["gzip"] * 4
    assert all(len(payload) <= budget for payload in chunks)
    assert [_span_ids(payload) for payload in chunks] == [
        [span.context.span_id for span in spans[start : start + 2]] for start in range(0, len(spans), 2)
    ]

    boundary = _size(spans[0])
    exporter = otlp.create_otlp_span_exporter(max_request_bytes=boundary)
    posts.clear()
    try:
        assert exporter.export(spans[:1]) is SpanExportResult.SUCCESS
        assert len(gzip.decompress(posts[0][1])) == boundary
    finally:
        exporter.shutdown()


def test_drops_only_oversized_span_and_logs_sizes(spans, posts, caplog) -> None:
    captured = InMemorySpanExporter()
    provider = TracerProvider(shutdown_on_exit=False)
    provider.add_span_processor(SimpleSpanProcessor(captured))
    with provider.get_tracer("test").start_as_current_span("oversized") as span:
        span.set_attribute("prompt", "PRIVATE_INPUT" * 1000)
    (large,) = captured.get_finished_spans()
    provider.shutdown()
    budget = _size(spans[0]) + _size(spans[1])
    exporter = otlp.create_otlp_span_exporter(max_request_bytes=budget)
    try:
        with caplog.at_level(logging.WARNING, logger=otlp.__name__):
            assert exporter.export((spans[0], large, spans[1])) is SpanExportResult.FAILURE
    finally:
        exporter.shutdown()
    assert len(posts) == 1
    assert _span_ids(gzip.decompress(posts[0][1])) == [span.context.span_id for span in spans[:2]]
    (warning,) = caplog.records
    assert warning.levelno == logging.WARNING
    assert warning.span_bytes == _size(large)
    assert warning.max_request_bytes == budget
    assert "PRIVATE_INPUT" not in str(vars(warning))


def test_empty_export_short_circuit_and_lifecycle(spans, monkeypatch) -> None:
    from opentelemetry.exporter.otlp.proto.http import trace_exporter

    delegate = Mock(spec=SpanExporter)
    delegate.export.side_effect = [SpanExportResult.SUCCESS, SpanExportResult.FAILURE]
    delegate.force_flush.return_value = False
    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", Mock(return_value=delegate))
    exporter = otlp.create_otlp_span_exporter(max_request_bytes=_size(spans[0]))
    assert exporter.export(()) is SpanExportResult.SUCCESS
    delegate.export.assert_not_called()
    assert exporter.export(spans[:3]) is SpanExportResult.FAILURE
    assert [call.args[0] for call in delegate.export.call_args_list] == [[spans[0]], [spans[1]]]
    assert exporter.force_flush(1234) is False
    delegate.force_flush.assert_called_once_with(1234)
    exporter.shutdown()
    delegate.shutdown.assert_called_once_with()


@pytest.mark.parametrize(
    ("generic", "traces", "expected"),
    [(None, None, "gzip"), ("deflate", None, "deflate"), ("deflate", "none", None), ("none", "gzip", "gzip")],
)
def test_compression_precedence(generic, traces, expected, spans, posts, monkeypatch) -> None:
    if generic is not None:
        monkeypatch.setenv(OTEL_EXPORTER_OTLP_COMPRESSION, generic)
    if traces is not None:
        monkeypatch.setenv(OTEL_EXPORTER_OTLP_TRACES_COMPRESSION, traces)
    exporter = otlp.create_otlp_span_exporter()
    try:
        assert exporter.export(spans[:1]) is SpanExportResult.SUCCESS
    finally:
        exporter.shutdown()
    ((encoding, body),) = posts
    assert encoding == expected
    if encoding == "gzip":
        body = gzip.decompress(body)
    elif encoding == "deflate":
        body = zlib.decompress(body)
    assert _span_ids(body) == [spans[0].context.span_id]


@pytest.mark.parametrize("variable", [OTEL_EXPORTER_OTLP_COMPRESSION, OTEL_EXPORTER_OTLP_TRACES_COMPRESSION])
def test_empty_compression_is_rejected_by_the_sdk(variable, monkeypatch) -> None:
    monkeypatch.setenv(variable, "")
    with pytest.raises(ValueError):
        otlp.create_otlp_span_exporter()


def test_request_limit_precedence(spans, posts, monkeypatch) -> None:
    assert otlp.DEFAULT_OTLP_TRACES_MAX_REQUEST_BYTES == 16_777_216
    with monkeypatch.context() as defaults:
        defaults.setattr(otlp, "DEFAULT_OTLP_TRACES_MAX_REQUEST_BYTES", 1)
        exporter = otlp.create_otlp_span_exporter()
        try:
            assert exporter.export(spans[:1]) is SpanExportResult.FAILURE
            assert posts == []
        finally:
            exporter.shutdown()
    monkeypatch.setenv(otlp.OTLP_TRACES_MAX_REQUEST_BYTES_ENV, str(_size(spans[0])))
    exporter = otlp.create_otlp_span_exporter()
    try:
        assert exporter.export(spans[:2]) is SpanExportResult.SUCCESS
        assert len(posts) == 2
    finally:
        exporter.shutdown()
    monkeypatch.setenv(otlp.OTLP_TRACES_MAX_REQUEST_BYTES_ENV, "invalid")
    exporter = otlp.create_otlp_span_exporter(max_request_bytes=_size(spans[0]) + _size(spans[1]))
    try:
        assert exporter.export(spans[:2]) is SpanExportResult.SUCCESS
        assert len(posts) == 3
    finally:
        exporter.shutdown()


@pytest.mark.parametrize("value", ["", "false", "1.5", "0", "-1"])
def test_invalid_environment_request_limit(value, monkeypatch) -> None:
    monkeypatch.setenv(otlp.OTLP_TRACES_MAX_REQUEST_BYTES_ENV, value)
    with pytest.raises(ValueError, match="positive integer"):
        otlp.create_otlp_span_exporter()


@pytest.mark.parametrize("value", [True, False, 0, -1, 1.5, "8"])
def test_invalid_explicit_request_limit(value) -> None:
    with pytest.raises(ValueError, match="max_request_bytes must be a positive integer"):
        otlp.create_otlp_span_exporter(max_request_bytes=value)


def test_core_import_leaves_otlp_and_sdk_unloaded() -> None:
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import a13n_harness, sys; "
            "assert 'a13n_harness.otlp' not in sys.modules; "
            "assert not any(name == 'opentelemetry.sdk' or name.startswith('opentelemetry.sdk.') for name in sys.modules)",
        ],
        check=True,
        timeout=20,
    )

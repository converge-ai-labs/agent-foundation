"""Host-side OTLP/HTTP tracing with bounded request bodies."""

from collections.abc import Mapping, Sequence
from os import environ

from a13n_logging import get_logger
from opentelemetry.sdk.environment_variables import (
    OTEL_EXPORTER_OTLP_COMPRESSION,
    OTEL_EXPORTER_OTLP_TRACES_COMPRESSION,
)
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

DEFAULT_OTLP_TRACES_MAX_REQUEST_BYTES = 16 * 1024 * 1024
OTLP_TRACES_MAX_REQUEST_BYTES_ENV = "A13N_OTLP_TRACES_MAX_REQUEST_BYTES"
logger = get_logger(__name__)


def create_otlp_span_exporter(
    *,
    endpoint: str | None = None,
    headers: Mapping[str, str] | None = None,
    max_request_bytes: int | None = None,
) -> SpanExporter:
    """Create a byte-bounded, gzip-by-default exporter for a Host-owned trace provider."""
    if max_request_bytes is None:
        try:
            max_request_bytes = int(
                environ.get(OTLP_TRACES_MAX_REQUEST_BYTES_ENV, DEFAULT_OTLP_TRACES_MAX_REQUEST_BYTES)
            )
        except ValueError:
            raise ValueError(f"{OTLP_TRACES_MAX_REQUEST_BYTES_ENV} must be a positive integer") from None
    if isinstance(max_request_bytes, bool) or not isinstance(max_request_bytes, int) or max_request_bytes <= 0:
        raise ValueError("max_request_bytes must be a positive integer")

    from opentelemetry.exporter.otlp.proto.http import Compression
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    # Let the SDK parse explicit settings, including rejecting empty values.
    compression = (
        None
        if OTEL_EXPORTER_OTLP_TRACES_COMPRESSION in environ or OTEL_EXPORTER_OTLP_COMPRESSION in environ
        else Compression.Gzip
    )
    delegate = OTLPSpanExporter(
        endpoint=endpoint,
        headers=dict(headers) if headers is not None else None,
        compression=compression,
    )
    return _BoundedSpanExporter(delegate, max_request_bytes)


class _BoundedSpanExporter(SpanExporter):
    def __init__(self, delegate: SpanExporter, max_request_bytes: int) -> None:
        self._delegate = delegate
        self._max_request_bytes = max_request_bytes

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans

        chunk: list[ReadableSpan] = []
        chunk_bytes = 0
        result = SpanExportResult.SUCCESS
        for span in spans:
            # A complete singleton request charges each span for its resource and scope framing.
            # The OTLP encoder shares that framing in a batch, so summing costs bounds its size.
            span_bytes = encode_spans((span,)).ByteSize()
            if span_bytes > self._max_request_bytes:
                logger.warning(
                    "Dropped span above the OTLP request byte limit",
                    extra={"span_bytes": span_bytes, "max_request_bytes": self._max_request_bytes},
                )
                result = SpanExportResult.FAILURE
                continue
            if chunk_bytes + span_bytes > self._max_request_bytes:
                if self._delegate.export(chunk) is not SpanExportResult.SUCCESS:
                    return SpanExportResult.FAILURE
                chunk = []
                chunk_bytes = 0
            chunk.append(span)
            chunk_bytes += span_bytes
        if chunk and self._delegate.export(chunk) is not SpanExportResult.SUCCESS:
            return SpanExportResult.FAILURE
        return result

    def shutdown(self) -> None:
        self._delegate.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._delegate.force_flush(timeout_millis)

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from a13n_envd_client.eip.v1 import (
    METHODS,
    DataFrame,
    DataFrameKind,
    DataResetStatus,
    JsonRpcErrorResponse,
    JsonRpcRequest,
    JsonRpcSuccessResponse,
    decode_data_frame,
    decode_model,
    encode_data_frame,
    encode_model,
)
from a13n_envd_client.eip.v1 import models as wire
from a13n_envd_client.eip.v1.codec import decode_response_json
from a13n_envd_client.eip.v1.models import (
    CommandEnvironment,
    ConnectionMetrics,
    ContentDigest,
    CpuTimeSeconds,
    DeviceMetricsParams,
    DeviceMetricsResult,
    DiskMetrics,
    EIPCallContext,
    EIPError,
    EIPLimits,
    EncodedBytes,
    EnvironmentReadinessParams,
    EnvironmentReadinessResult,
    FileFindParams,
    FileReadCompletion,
    FileSearchMatch,
    FileSearchParams,
    FileSearchResult,
    FileStatParams,
    FileStatResult,
    FilesystemInventory,
    InitializeParams,
    NetworkMetrics,
    OutputInfo,
    OutputReadParams,
    ProcessWriteStdinParams,
    ReceiptGetParams,
    ShellExecParams,
    SystemInfo,
    SystemMetrics,
)
from pydantic import BaseModel, ValidationError

REPOSITORY_ROOT = Path(__file__).parents[4]
GOLDEN_PATH = REPOSITORY_ROOT / "crates/a13n-envd/protocol/eip/v1/testdata/golden.json"
DATA_FRAME_GOLDEN_PATH = REPOSITORY_ROOT / "crates/a13n-envd/protocol/eip/v1/testdata/data-frame-golden.json"


@pytest.mark.parametrize(
    ("union", "payload"),
    [
        (wire.AccessibilityRead, {"kind": "text"}),
        (wire.AccessibilityRead, {"kind": "numeric_value"}),
        (wire.AccessibilityRead, {"kind": "table"}),
        (wire.AccessibilityRangeQuery, {"kind": "document"}),
        (wire.AccessibilityRangeReadRequest, {"kind": "text"}),
        (wire.AccessibilityValue, {"kind": "scalars", "values": []}),
    ],
)
def test_accessibility_union_tags_survive_compact_encoding(union: object, payload: dict[str, object]):
    from pydantic import TypeAdapter

    adapter = TypeAdapter(union)
    value = adapter.validate_python(payload)
    encoded = encode_model(value)
    assert json.loads(encoded)["kind"] == payload["kind"]
    assert adapter.validate_json(encoded) == value


@pytest.mark.parametrize("model", [wire.AccessibilityTextRead, wire.LimitedCpuLimit, wire.UnlimitedMemoryLimit])
def test_constant_serializers_preserve_model_json_schema(model: type[BaseModel]):
    for mode in ("validation", "serialization"):
        schema = model.model_json_schema(mode=mode)
        assert schema.get("additionalProperties") is (False if model is wire.AccessibilityTextRead else None)
        assert schema["properties"]["kind"]["type"] == "string"
        assert "const" in schema["properties"]["kind"]
    assert model.model_json_schema(mode="serialization") == model.model_json_schema(mode="validation")


def test_accessibility_compact_encoding_keeps_nested_tags():
    value = wire.ComputerA11yReadParams.model_validate(
        {
            "context": {"operation_id": "op-text", "timeout_ms": 1000},
            "node": {"backend": "atspi", "backend_epoch": "epoch", "node_handle": "node"},
            "request": {"kind": "text"},
        }
    )
    encoded = encode_model(value)
    assert json.loads(encoded)["request"] == {"kind": "text"}
    assert decode_model(encoded, wire.ComputerA11yReadParams) == value


@pytest.mark.parametrize(
    ("model", "operand"),
    [
        (wire.AXChildrenSelectedChildrenSet, "children"),
        (wire.AXChildrenSelectedColumnsSet, "children"),
        (wire.AXChildrenSelectedRowsSet, "children"),
        (wire.AXRanges, "ranges"),
        (wire.AtspiDocumentSelections, "selections"),
    ],
)
def test_accessibility_collection_operands_require_presence(model: type[BaseModel], operand: str):
    with pytest.raises(ValidationError):
        model.model_validate({})
    result = model.model_validate({operand: []})
    assert result.model_dump(mode="json", exclude_defaults=True)[operand] == []


@pytest.mark.parametrize("model", [wire.AccessibilityRangeMoveMove, wire.AccessibilityRangeMoveMoveEndpoint])
@pytest.mark.parametrize("count", [-10001, -10000, -1, 0, 10000, 10001])
def test_accessibility_signed_movement_bounds(model: type[BaseModel], count: int):
    payload = {"unit": "character", "count": count}
    if abs(count) > 10000:
        with pytest.raises(ValidationError):
            model.model_validate(payload)
    else:
        assert model.model_validate(payload).model_dump()["count"] == count


@pytest.mark.parametrize("model", [wire.AXSize, wire.UIAResize])
@pytest.mark.parametrize("size", [-1.0, 0.0, 0.5, 1.0, float("inf"), float("nan")])
def test_accessibility_positive_finite_sizes(model: type[BaseModel], size: float):
    payload = {"width": size, "height": size}
    if 0 < size < float("inf"):
        model.model_validate(payload)
    else:
        with pytest.raises(ValidationError):
            model.model_validate(payload)


@pytest.mark.parametrize("model", [wire.AtspiSize, wire.AtspiExtents])
@pytest.mark.parametrize("size", [-1, 0, 1])
def test_accessibility_positive_integer_sizes(model: type[BaseModel], size: int):
    payload = {"width": size, "height": size, "point": {"x": 0.0, "y": 0.0, "frame": "atspi_screen"}}
    if model is wire.AtspiSize:
        del payload["point"]
    if size > 0:
        model.model_validate(payload)
    else:
        with pytest.raises(ValidationError):
            model.model_validate(payload)


@pytest.mark.parametrize("percent", [-0.5, 0.0, 0.5, 100.0, 100.5])
def test_accessibility_percentage_bounds(percent: float):
    if 0 <= percent <= 100:
        assert wire.UIAScrollPercent(horizontal=percent).horizontal == percent
    else:
        with pytest.raises(ValidationError):
            wire.UIAScrollPercent(horizontal=percent)
    if percent > 0:
        wire.UIAZoom(percent=percent)
    else:
        with pytest.raises(ValidationError):
            wire.UIAZoom(percent=percent)


@pytest.mark.parametrize("value", [None, {}, [], [1], {"secret": "text"}])
def test_accessibility_scalars_reject_containers_and_null(value: object):
    with pytest.raises(ValidationError):
        wire.AccessibilityScalar.model_validate({"value": value})
    with pytest.raises(ValidationError):
        wire.AccessibilityScalarsValue.model_validate({"values": [value]})


@pytest.mark.parametrize("value", [False, True, -42, 42, 0.5, "", "text"])
def test_accessibility_scalars_preserve_primitive_types(value: object):
    decoded = wire.AccessibilityScalar.model_validate({"value": value}).value
    assert type(decoded) is type(value)
    assert decoded == value


@pytest.mark.parametrize("value", [None, {}, [], 42, 0.5])
def test_accessibility_states_are_boolean_or_string(value: object):
    with pytest.raises(ValidationError):
        wire.AccessibilityFind.model_validate({"states": {"enabled": value}})
    assert wire.AccessibilityFind(states={"enabled": False, "native": "unknown"}).states["enabled"] is False


@pytest.mark.parametrize(
    ("model", "field", "text"),
    [
        (wire.AXStringValue, "value", ""),
        (wire.AXStringValue, "value", "😀" * 16384),
        (wire.AXSelectedText, "text", "a\x00b"),
        (wire.AtspiTextContents, "text", "😀" * 16385),
        (wire.UIAStringValueValueSet, "value", "a" * 65536),
        (wire.AccessibilityRangeFind, "text", "a\x00b"),
    ],
    ids=["empty", "utf8-byte-limit", "selected-text-nul", "utf8-over-limit", "ascii-byte-limit", "range-nul"],
)
def test_accessibility_text_uses_utf8_bytes_without_nul(model: type[BaseModel], field: str, text: str):
    payload = {field: text}
    if "\x00" in text or len(text.encode("utf-8")) > 65536:
        with pytest.raises(ValidationError):
            model.model_validate(payload)
    else:
        assert model.model_validate(payload).model_dump()[field] == text


def test_accessibility_description_defaults_limits():
    result = wire.AccessibilityDescription(backend="uia", ready=False, reason="unsupported", desktop_identity="local")
    assert result.limits == wire.AccessibilityLimits()


def test_clipboard_wire_requires_text_and_preserves_empty():
    from a13n_envd_client.eip.v1.models import ComputerReadClipboardParams, ComputerWriteClipboardParams

    context = {"operation_id": "clipboard-wire", "timeout_ms": 1000}
    assert ComputerWriteClipboardParams.model_validate({"context": context, "text": ""}).text == ""
    for text in [None, 42]:
        with pytest.raises(ValidationError):
            ComputerWriteClipboardParams.model_validate({"context": context, "text": text})
    with pytest.raises(ValidationError):
        ComputerWriteClipboardParams.model_validate({"context": context})
    assert ComputerReadClipboardParams.model_validate({"context": context}).max_bytes == 16384
    for maximum in [0, 16385]:
        with pytest.raises(ValidationError):
            ComputerReadClipboardParams.model_validate({"context": context, "max_bytes": maximum})
    assert METHODS["computer.read_clipboard"].replay_class == "active_only"
    assert METHODS["computer.write_clipboard"].replay_class == "terminal_evidence"


def valid_eip_limits() -> dict[str, int]:
    return {
        "max_request_bytes": 1,
        "max_response_bytes": 1,
        "max_concurrent_operations": 1,
        "max_processes": 1,
        "max_operation_duration_ms": 1,
        "max_output_preview_bytes": 1,
        "max_output_bytes_per_stream": 1,
        "max_transfer_frame_bytes": 26,
        "max_concurrent_file_transfers": 1,
        "max_file_transfer_bytes": 1,
        "max_file_bytes": 1,
    }


MODEL_TYPES: dict[str, type[BaseModel]] = {
    "SystemInfo": SystemInfo,
    "DeviceMetricsParams": DeviceMetricsParams,
    "DeviceMetricsResult": DeviceMetricsResult,
    "InitializeParams": InitializeParams,
    "EnvironmentReadinessParams": EnvironmentReadinessParams,
    "EnvironmentReadinessResult": EnvironmentReadinessResult,
    "FileFindParams": FileFindParams,
    "FileSearchParams": FileSearchParams,
    "FileSearchMatch": FileSearchMatch,
    "FileSearchResult": FileSearchResult,
    "FileStatParams": FileStatParams,
    "FileStatResult": FileStatResult,
    "ShellExecParams": ShellExecParams,
    "OutputReadParams": OutputReadParams,
    "ProcessWriteStdinParams": ProcessWriteStdinParams,
    "ReceiptGetParams": ReceiptGetParams,
    "EIPError": EIPError,
}


@pytest.mark.parametrize("value", [-0.01, 100.01, float("nan"), float("inf"), float("-inf")])
def test_monitoring_percentages_reject_invalid_floats(value: float) -> None:
    with pytest.raises(ValidationError):
        SystemMetrics(cpu_busy_percent=value)
    with pytest.raises(ValueError):
        encode_model(SystemMetrics.model_construct(cpu_busy_percent=value))


@pytest.mark.parametrize("value", [-0.01, float("nan"), float("inf")])
def test_monitoring_cpu_seconds_reject_invalid_floats(value: float) -> None:
    with pytest.raises(ValidationError):
        CpuTimeSeconds(user=value)


@pytest.mark.parametrize("value", [0.0, 0.25, 99.99, 100.0])
def test_monitoring_percentages_preserve_fractional_values(value: float) -> None:
    model = SystemMetrics(cpu_busy_percent=value)
    assert decode_model(encode_model(model), SystemMetrics).cpu_busy_percent == value


@pytest.mark.parametrize(
    "model,field,maximum,entry,other",
    [
        (NetworkMetrics, "interfaces", 64, {"identity": "if-1"}, {"truncated": False}),
        (DiskMetrics, "devices", 64, {"identity": "disk-1"}, {"truncated": False}),
        (FilesystemInventory, "filesystems", 16, {}, {"truncated": False}),
        (ConnectionMetrics, "tcp_states", 16, 0, {}),
    ],
)
def test_monitoring_inventory_bounds_apply_to_models_and_wire(model, field, maximum, entry, other):
    for size in (0, maximum):
        value = {**other, field: {str(i): entry for i in range(size)}}
        parsed = decode_model(json.dumps(value), model)
        assert decode_model(encode_model(parsed), model) == parsed
    value[field]["overflow"] = entry
    with pytest.raises(ValidationError):
        decode_model(json.dumps(value), model)
    with pytest.raises(ValidationError):
        model.model_validate(value)
    # Mutation bypasses Pydantic assignment validation, but the codec must revalidate.
    parsed.__dict__[field]["overflow"] = next(iter(parsed.__dict__[field].values()))
    with pytest.raises(ValidationError):
        encode_model(parsed)


def test_discriminated_union_rejects_shared_invalid_queries() -> None:
    fixture = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    for query in fixture["invalid_accessibility_range_queries"]:
        with pytest.raises(ValidationError):
            decode_model(json.dumps(query), wire.AccessibilityRangeQuery)
    assert wire.AccessibilityRangeAcquireActiveComposition().kind == "active_composition"


def test_shared_golden_values_round_trip_canonically() -> None:
    fixture = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    initialize = next(case for case in fixture["cases"] if case["type"] == "InitializeParams")
    assert "supported_protocol_versions" not in initialize["value"]
    for case in fixture["cases"]:
        model_type = MODEL_TYPES[case["type"]]
        encoded_fixture = json.dumps(case["value"], separators=(",", ":"), sort_keys=True)
        model = decode_model(encoded_fixture, model_type)
        encoded_model = encode_model(model)
        assert encoded_model == encoded_fixture.encode()


def test_generated_data_frame_codec_matches_shared_golden_frames() -> None:
    fixture = json.loads(DATA_FRAME_GOLDEN_PATH.read_text(encoding="utf-8"))
    for case in fixture["cases"]:
        frame = DataFrame(
            kind=DataFrameKind[case["kind"].upper()],
            session_id=case["session_id"],
            handle=case["handle"],
            offset=case["offset"],
            payload=bytes.fromhex(case["payload_hex"]),
            reset_status=(DataResetStatus[case["reset_status"].upper()] if case["reset_status"] is not None else None),
        )
        expected = bytes.fromhex(case["frame_hex"])
        assert encode_data_frame(frame, max_frame_bytes=1024) == expected
        assert decode_data_frame(expected, max_frame_bytes=1024) == frame


def test_generated_data_frame_codec_rejects_structural_violations() -> None:
    valid = encode_data_frame(
        DataFrame(session_id="ses-test", kind=DataFrameKind.ATTACH, handle="reader-1"),
        max_frame_bytes=1024,
    )
    for index, value in ((0, ord("X")), (4, 2), (5, 99), (10, 1), (7, 1)):
        invalid = bytearray(valid)
        invalid[index] = value
        with pytest.raises(ValueError):
            decode_data_frame(bytes(invalid), max_frame_bytes=1024)
    with pytest.raises(ValueError):
        decode_data_frame(valid[:-1], max_frame_bytes=1024)
    with pytest.raises(ValueError):
        decode_data_frame(valid + b"\x00", max_frame_bytes=1024)
    with pytest.raises(ValueError):
        decode_data_frame(valid, max_frame_bytes=len(valid) - 1)

    invalid_frames = (
        DataFrame(session_id="ses-test", kind=DataFrameKind.END, handle="reader-1", offset=1, payload=b"x"),
        DataFrame(session_id="ses-test", kind=DataFrameKind.RESET, handle="reader-1", offset=1),
        DataFrame(session_id="ses-test", kind=DataFrameKind.ATTACH, handle=""),
        DataFrame(session_id="ses-test", kind=DataFrameKind.CHUNK, handle="reader-1", offset=2**64 - 1, payload=b"x"),
    )
    for frame in invalid_frames:
        with pytest.raises(ValueError):
            encode_data_frame(frame, max_frame_bytes=1024)


def test_encoder_revalidates_mutated_collection_values() -> None:
    environment = CommandEnvironment(set={"A": "valid"})
    environment.set["A"] = cast(str, 1)
    with pytest.raises(ValueError):
        encode_model(environment)


def test_explicit_wire_defaults_are_applied_but_omitted_canonically() -> None:
    params = ShellExecParams.model_validate(
        {
            "context": {"operation_id": "op-defaults"},
            "request": {
                "command": {
                    "kind": "argv",
                    "executable_spec": {"kind": "name", "name": "true"},
                    "arguments": [],
                },
                "cwd": {"path": "/repo"},
                "environment": {"set": {}, "unset": []},
                "limits": {},
                "keep_stdin_open": False,
            },
        }
    )

    assert params.request.environment.set == {}
    assert params.request.environment.unset == ()
    assert params.request.limits.wall_time_ms is None
    encoded_request = json.loads(encode_model(params))["request"]
    assert encoded_request["command"] == {
        "executable_spec": {"kind": "name", "name": "true"},
        "kind": "argv",
    }
    assert "environment" not in encoded_request
    assert "limits" not in encoded_request
    assert "keep_stdin_open" not in encoded_request


def test_eip_limits_define_valid_output_bounds() -> None:
    limits = valid_eip_limits()
    assert EIPLimits.model_validate(limits).max_output_bytes_per_stream == 1

    with pytest.raises(ValidationError):
        EIPLimits.model_validate({**limits, "max_request_bytes": 0})
    with pytest.raises(ValidationError, match="max_output_preview_bytes cannot exceed"):
        EIPLimits.model_validate({**limits, "max_output_preview_bytes": 2})
    with pytest.raises(ValidationError):
        EIPLimits.model_validate({**limits, "max_transfer_frame_bytes": 24})
    with pytest.raises(ValidationError):
        EIPLimits.model_validate({**limits, "max_file_transfer_bytes": 0})


def test_jsonrpc_integer_ids_use_signed_64_bit_range() -> None:
    request = {"jsonrpc": "2.0", "id": 2**63 - 1, "method": "environment.describe", "params": {}}
    assert JsonRpcRequest.model_validate(request).id == 2**63 - 1
    with pytest.raises(ValidationError):
        JsonRpcRequest.model_validate({**request, "id": 2**63})

    success = {"jsonrpc": "2.0", "id": -(2**63), "result": {}}
    assert JsonRpcSuccessResponse.model_validate(success).id == -(2**63)
    with pytest.raises(ValidationError):
        JsonRpcSuccessResponse.model_validate({**success, "id": -(2**63) - 1})

    error = {
        "jsonrpc": "2.0",
        "id": 2**63 - 1,
        "error": {
            "code": -32603,
            "message": "internal error",
            "data": {"error_type": "internal_error", "retry_hint": "never", "dispatch_stage": "unknown"},
        },
    }
    assert JsonRpcErrorResponse.model_validate(error).id == 2**63 - 1
    with pytest.raises(ValidationError):
        JsonRpcErrorResponse.model_validate({**error, "id": 2**63})
    with pytest.raises(ValidationError):
        JsonRpcErrorResponse.model_validate({key: value for key, value in error.items() if key != "id"})


def test_jsonrpc_string_ids_use_utf8_bytes() -> None:
    maximum = "🧪" * 32
    request = {"jsonrpc": "2.0", "id": maximum, "method": "environment.describe", "params": {}}
    assert JsonRpcRequest.model_validate(request).id == maximum
    for invalid in ("", maximum + "a"):
        with pytest.raises(ValidationError):
            JsonRpcRequest.model_validate({**request, "id": invalid})


def test_jsonrpc_envelope_ignores_extensions_but_reserves_eip_namespace() -> None:
    request = JsonRpcRequest.model_validate(
        {
            "jsonrpc": "2.0",
            "id": "request-1",
            "method": "environment.describe",
            "params": {},
            "trace_context": "optional-extension",
        }
    )
    assert request.id == "request-1"
    assert "trace_context" not in json.loads(encode_model(request))

    with pytest.raises(ValidationError, match="unknown reserved JSON-RPC field"):
        JsonRpcRequest.model_validate(
            {
                "jsonrpc": "2.0",
                "id": "request-1",
                "method": "environment.describe",
                "params": {},
                "eip_authority": "unexpected",
            }
        )
    with pytest.raises(ValidationError):
        JsonRpcRequest.model_validate({"jsonrpc": "2.0", "id": True, "method": "environment.describe", "params": {}})


def test_decoder_rejects_duplicate_and_unknown_authority_fields() -> None:
    payload = '{"context":{"operation_id":"one","operation_id":"two"},"path":{"path":"/repo"}}'
    with pytest.raises(ValueError, match="duplicate JSON field"):
        decode_model(payload, FileStatParams)

    with pytest.raises(ValidationError, match="extra_forbidden"):
        decode_model(
            '{"context":{"operation_id":"one","principal":"caller"},"path":{"path":"/repo"}}',
            FileStatParams,
        )


@pytest.mark.parametrize(
    ("fields", "duplicate"),
    [
        ('"result":{"label":"a","label":"b"}', "label"),
        ('"result":{},"result":{}', "result"),
        ('"error":{},"error":{}', "error"),
    ],
)
def test_response_json_defers_duplicate_payload_fields(fields, duplicate) -> None:
    data, found = decode_response_json('{"id":"one",' + fields + "}")
    assert isinstance(data, dict)
    assert data["id"] == "one"
    assert found == duplicate


@pytest.mark.parametrize("key", ["jsonrpc", "id", "method", "eip_session"])
def test_response_json_rejects_duplicate_header_even_with_later_payload_duplicate(key) -> None:
    with pytest.raises(ValueError, match=f"duplicate JSON field: {key}"):
        decode_response_json(f'{{"{key}":"one","{key}":"two","result":{{}},"result":{{}}}}')


def test_eip_profile_rejects_out_of_range_numbers_and_non_utc_timestamps() -> None:
    with pytest.raises(ValidationError):
        EIPError.model_validate(
            {
                "code": -32603,
                "message": "invalid generation",
                "data": {
                    "error_type": "internal_error",
                    "retry_hint": "never",
                    "dispatch_stage": "pre_dispatch",
                    "generation": 0,
                },
            }
        )
    with pytest.raises(ValidationError):
        EIPError.model_validate(
            {
                "code": 2**31,
                "message": "invalid",
                "data": {"error_type": "internal_error", "retry_hint": "never", "dispatch_stage": "pre_dispatch"},
            }
        )
    with pytest.raises(ValidationError):
        OutputReadParams.model_validate(
            {
                "context": {"operation_id": "op"},
                "reference": "output-1",
                "start_offset": 2**64,
            }
        )
    with pytest.raises(ValidationError):
        EIPCallContext.model_validate({"operation_id": "op", "timeout_ms": 0})
    with pytest.raises(ValidationError):
        EIPCallContext.model_validate({"operation_id": "op", "timeout_ms": "1"})

    context = EIPCallContext.model_validate({"operation_id": "op", "timeout_ms": 1_234})
    assert context.timeout_ms == 1_234
    assert json.loads(encode_model(context))["timeout_ms"] == 1_234


def test_operation_ids_are_bounded_consistently() -> None:
    maximum = "🧪" * 128
    assert EIPCallContext(operation_id=maximum).operation_id == maximum
    with pytest.raises(ValidationError):
        EIPCallContext(operation_id=maximum + "x")

    selector = {"context": {"operation_id": "lookup"}, "operation_id": maximum}
    assert ReceiptGetParams.model_validate(selector).operation_id == maximum
    with pytest.raises(ValidationError):
        ReceiptGetParams.model_validate({**selector, "operation_id": maximum + "x"})


def test_eip_profile_rejects_noncanonical_paths_and_base64() -> None:
    with pytest.raises(ValidationError):
        FileStatParams.model_validate({"context": {"operation_id": "op"}, "path": {"path": "/repo/../secret"}})
    with pytest.raises(ValidationError):
        EncodedBytes(encoding="base64", data="aGVsbG8=")
    with pytest.raises(ValidationError):
        EncodedBytes(encoding="base64", data="AB")


def test_completed_reader_requires_structural_digest_evidence() -> None:
    with pytest.raises(ValidationError):
        FileReadCompletion.model_validate({"produced_bytes": 0})


def test_sha256_digest_profile_is_exact_and_lowercase() -> None:
    assert ContentDigest(algorithm="sha256", value="a" * 64).value == "a" * 64
    with pytest.raises(ValidationError):
        ContentDigest(algorithm="sha256", value="A" * 64)
    with pytest.raises(ValidationError):
        ContentDigest(algorithm="sha256", value="a" * 63)


def test_output_info_rejects_unusable_structural_states() -> None:
    base = {
        "producer_complete": True,
        "content_complete": True,
        "produced_bytes": 1,
        "retained_bytes": 1,
        "preview": {"encoding": "base64", "data": "YQ"},
    }
    with pytest.raises(ValidationError):
        OutputInfo.model_validate(base)
    output = OutputInfo.model_validate({**base, "reference": "output-1"})
    assert output.reference.root == "output-1"
    with pytest.raises(ValidationError, match="complete output must retain every produced byte"):
        OutputInfo.model_validate({**base, "reference": "output-1", "produced_bytes": 2})
    assert OutputInfo.model_validate({**base, "reference": "output-1", "captured_bytes": 1}) == output


def test_receipt_lookup_requires_an_operation_id() -> None:
    base = {"context": {"operation_id": "op-query"}}
    with pytest.raises(ValidationError):
        ReceiptGetParams.model_validate(base)
    with pytest.raises(ValidationError):
        ReceiptGetParams.model_validate({**base, "receipt_ref": "receipt-1", "operation_id": "op-target"})

    assert ReceiptGetParams.model_validate({**base, "operation_id": "op-target"}).operation_id == "op-target"


def test_error_ignores_additive_fields_and_rejects_unknown_error_type() -> None:
    common = {"retry_hint": "never", "dispatch_stage": "completed"}
    with pytest.raises(ValidationError):
        EIPError.model_validate(
            {
                "code": -32022,
                "message": "gap",
                "data": {**common, "error_type": "retention_gap"},
            }
        )
    error = EIPError.model_validate(
        {
            "code": -32603,
            "message": "wrong",
            "data": {**common, "error_type": "internal_error", "future_field": 0},
        }
    )
    assert "future_field" not in error.data.model_dump()


def test_output_read_requires_an_explicit_offset() -> None:
    base = {
        "context": {"operation_id": "op"},
        "reference": "output-1",
    }
    with pytest.raises(ValidationError):
        OutputReadParams.model_validate(base)
    with pytest.raises(ValidationError):
        OutputReadParams.model_validate({**base, "cursor": "cursor-1", "start_offset": 0})
    assert OutputReadParams.model_validate({**base, "start_offset": 0}).start_offset == 0


def test_egress_presence_bounds_and_secret_repr() -> None:
    from a13n_envd_client.eip.v1 import EgressPolicy, EgressSecret, PublicDestinations

    for value in [{}, {"allow_hosts": []}, {"destinations": {}}, {"destinations": {"mode": "public", "hosts": []}}]:
        with pytest.raises(ValidationError):
            EgressPolicy.model_validate(value)
    public = EgressPolicy(destinations=PublicDestinations(mode="public"))
    assert public.destinations.mode == "public"
    denied = EgressPolicy.model_validate({"destinations": {"mode": "allowlist", "hosts": []}})
    assert denied.model_dump(mode="json")["destinations"] == {"mode": "allowlist", "hosts": []}
    with pytest.raises(ValidationError):
        EgressPolicy.model_validate({"destinations": {"mode": "allowlist", "hosts": ["example.com"] * 257}})
    secret = EgressSecret(env="TEST_TOKEN", value="private-test-value", inject_hosts=("example.com",))
    assert "private-test-value" not in repr(secret)
    assert "private-test-value" not in repr(EgressPolicy(destinations=public.destinations, secrets=(secret,)))

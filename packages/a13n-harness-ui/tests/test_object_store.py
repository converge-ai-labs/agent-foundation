from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from threading import BoundedSemaphore

import pytest
import zstandard
from a13n_harness_ui.errors import ObjectIntegrityError, StoreIntegrityError
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import objects
from a13n_harness_ui.storage.layout import StorageLayout
from a13n_harness_ui.storage.objects import ImmutableObjectStore, ObjectKind, ObjectRef
from pydantic import JsonValue, ValidationError

from .object_store_test_support import unlink_permission_error

pytestmark = pytest.mark.anyio


def _object_store(
    root: Path,
    *,
    max_object_bytes: int | None = None,
) -> tuple[ImmutableObjectStore, StorageLayout]:
    settings = StorageSettings(data_root=root)
    if max_object_bytes is not None:
        settings = StorageSettings(data_root=root, max_object_bytes=max_object_bytes)
    layout = StorageLayout.from_root(settings.data_root)
    layout.prepare()
    return ImmutableObjectStore(layout, settings, producer_release="test-release"), layout


async def test_object_round_trip_is_canonical_and_reuses_exact_content(tmp_path: Path) -> None:
    store, layout = _object_store(tmp_path)
    created_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    first = await store.publish(
        object_kind=ObjectKind.configuration_generation,
        object_schema_version="1",
        payload={"unicode": "你好", "ordered": {"b": 2, "a": 1}},
        created_at=created_at,
    )
    second = await store.publish(
        object_kind=ObjectKind.configuration_generation,
        object_schema_version="1",
        payload={"ordered": {"a": 1, "b": 2}, "unicode": "你好"},
        created_at=created_at.replace(second=6),
    )

    assert second == first
    assert await store.read(first.ref) == first
    paths = list(layout.objects.rglob("*.json.zst"))
    assert len(paths) == 1
    raw = zstandard.ZstdDecompressor().decompress(paths[0].read_bytes())
    assert (
        raw
        == json.dumps(
            json.loads(raw),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    )
    if os.name != "nt":
        assert paths[0].stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("sort_keys", [False, True])
def test_canonical_stream_splits_large_strings_in_nested_history(sort_keys):
    text = '"审\\\\\n\t\x00🙂' * 20_000
    payload = {"z": [[[[[{"z": text, "a": list(range(200))}]]]]], "a": [text]}
    expected = json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=sort_keys, separators=(",", ":"))
    chunks = tuple(objects._iter_canonical_json(payload, sort_keys=sort_keys))
    assert b"".join(chunks) == expected.encode()
    assert max(map(len, chunks)) < 200_000


async def test_remove_tolerates_concurrent_unlink_after_access_denied(tmp_path, monkeypatch):
    store, layout = _object_store(tmp_path)
    envelope = await store.publish(object_kind=ObjectKind.continuation, object_schema_version="1", payload={})
    target = next(layout.objects.rglob("*.json.zst"))
    unlink = Path.unlink
    attempts = 0

    def racing_unlink(path, *, missing_ok=False):
        nonlocal attempts
        if path == target:
            attempts += 1
            if attempts == 1:
                unlink(path)
                raise unlink_permission_error(path, "Access denied while deletion was pending", winerror=5)
        return unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", racing_unlink)
    await store.remove(envelope.ref)
    assert attempts == 2
    assert not target.exists()


@pytest.mark.parametrize(("winerror", "expected_attempts"), [(None, 1), (5, 6), (32, 6)])
async def test_remove_propagates_persistent_permission_errors(tmp_path, monkeypatch, winerror, expected_attempts):
    store, layout = _object_store(tmp_path)
    envelope = await store.publish(object_kind=ObjectKind.continuation, object_schema_version="1", payload={})
    target = next(layout.objects.rglob("*.json.zst"))
    unlink = Path.unlink
    error = unlink_permission_error(target, "Permission denied", winerror)
    attempts = 0
    delays = []

    def denied_unlink(path, *, missing_ok=False):
        nonlocal attempts
        if path == target:
            attempts += 1
            raise error
        return unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", denied_unlink)
    monkeypatch.setattr(objects, "sleep", delays.append)
    with pytest.raises(PermissionError) as failure:
        await store.remove(envelope.ref)
    assert failure.value is error
    assert attempts == expected_attempts
    assert len(delays) == expected_attempts - 1
    assert target.exists()


async def test_publish_retries_unlinking_the_staging_link(tmp_path, monkeypatch):
    store, layout = _object_store(tmp_path)
    unlink = Path.unlink
    blocked = False

    def busy_unlink(path, *, missing_ok=False):
        nonlocal blocked
        if path.parent == layout.staging and not blocked:
            assert next(layout.objects.rglob("*.json.zst")).samefile(path)
            blocked = True
            raise unlink_permission_error(path, "Sharing violation", winerror=32)
        return unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", busy_unlink)
    envelope = await store.publish(object_kind=ObjectKind.continuation, object_schema_version="1", payload={})
    assert blocked
    assert not list(layout.staging.iterdir())
    assert await store.read(envelope.ref) == envelope


@pytest.mark.parametrize("codec", ["1", "2"])
async def test_object_stream_preserves_canonical_identity_without_whole_payload_encoding(tmp_path, monkeypatch, codec):
    import hashlib

    # Metadata-like keys nested inside the payload must remain in its identity.
    payload = {
        "created_at": "payload timestamp",
        "logical_digest": "payload digest",
        "nested": {"z": [-0.0, 1e-300, 1e300, 2**100, None, True], "é": '中文\n\x00"\\'},
    }
    store, layout = _object_store(tmp_path)
    canonical_json = objects._canonical_json
    payload_encodes = 0

    def counted_encode(value, *, sort_keys=True):
        nonlocal payload_encodes
        if isinstance(value, dict) and (value == payload or value.get("payload") == payload):
            payload_encodes += 1
        return canonical_json(value, sort_keys=sort_keys)

    monkeypatch.setattr(objects, "_canonical_json", counted_encode)
    envelope = await store.publish(
        object_kind=ObjectKind.continuation, object_schema_version="1", payload=payload, payload_codec_version=codec
    )
    assert payload_encodes == 0  # Publication hashes and compresses bounded chunks.
    path = next(layout.objects.rglob("*.json.zst"))
    raw = zstandard.ZstdDecompressor().decompress(path.read_bytes())
    dumped = envelope.model_dump(mode="json")
    fields = {key: dumped[key] for key in sorted(dumped)}
    assert (
        raw
        == json.dumps(
            fields, ensure_ascii=False, allow_nan=False, sort_keys=codec == "1", separators=(",", ":")
        ).encode()
    )
    identity = {key: value for key, value in fields.items() if key not in {"logical_digest", "created_at"}}
    expected = hashlib.sha256(
        json.dumps(
            identity, ensure_ascii=False, allow_nan=False, sort_keys=codec == "1", separators=(",", ":")
        ).encode()
    ).hexdigest()
    assert envelope.logical_digest == expected
    payload_encodes = 0
    assert await store.read(envelope.ref) == envelope
    assert payload_encodes == 0
    # Equivalent JSON with different whitespace is still not a canonical object.
    path.write_bytes(zstandard.ZstdCompressor(write_checksum=True).compress(json.dumps(fields).encode()))
    with pytest.raises(ObjectIntegrityError) as error:
        await store.read(envelope.ref)
    assert error.value.code == "object_not_canonical"


@pytest.mark.parametrize("codec", ["1", "2"])
async def test_object_encoding_uses_validated_payload_without_copying_its_container_tree(monkeypatch, codec):
    envelope = objects.ObjectEnvelope(
        object_kind=ObjectKind.continuation,
        object_schema_version="1",
        logical_digest="0" * 64,
        created_at=datetime(2026, 1, 2, tzinfo=UTC),
        producer_release="test-release",
        payload_codec_version=codec,
        payload={"z": [{"nested": [None, True, 1, -0.0, "中文"]}], "a": {}},
    )
    original = envelope.model_dump(mode="json")
    original_dump = objects.ObjectEnvelope.model_dump

    def dump(self, **kwargs):
        assert kwargs["exclude"] == {"payload"}
        return original_dump(self, **kwargs)

    monkeypatch.setattr(objects.ObjectEnvelope, "model_dump", dump)
    fields = objects._encoded_header_fields(envelope)
    assert "payload" not in fields
    raw = b"".join(objects._iter_canonical_envelope(fields, envelope.payload, sort_payload=codec == "1"))
    assert raw == objects._canonical_json(dict(sorted(original.items())), sort_keys=codec == "1")


def test_publication_batches_small_tokens_without_buffering_the_entire_envelope(monkeypatch):
    monkeypatch.setattr(objects, "_PUBLICATION_BLOCK_BYTES", 4096)
    payload: JsonValue = {"entries": [{"index": i, "text": "a" * 32} for i in range(500)], "tail": "界" * 40_000}
    parts = objects._iter_canonical_envelope({}, payload, sort_payload=False)
    blocks = objects._publication_blocks(parts)
    first = next(blocks)
    assert 4096 <= len(first) < 4200
    # The remaining input includes memoryview slices of a long string and a short final block.
    rest = list(blocks)
    assert all(len(block) >= 4096 for block in rest[:-1])
    assert first + b"".join(rest) == objects._canonical_json({"payload": payload}, sort_keys=False)


@pytest.mark.parametrize("codec", ["1", "2"])
async def test_checkpoint_replays_only_complete_payloads_within_budget(tmp_path, monkeypatch, codec):
    store, _ = _object_store(tmp_path)
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(objects, "_CHECKPOINT_REPLAY_SLOTS", slots)
    monkeypatch.setattr(objects, "_PUBLICATION_BLOCK_BYTES", 256)
    payload = {"z": [{"i": i, "text": "界" * 30} for i in range(20)], "a": {"created_at": 0}}
    size = len(objects._canonical_json(payload))
    stream = objects._iter_canonical_json
    passes = 0

    def counted(*args, **kwargs):
        nonlocal passes
        passes += 1
        yield from stream(*args, **kwargs)

    monkeypatch.setattr(objects, "_iter_canonical_json", counted)

    async def publish(kind, expected):
        nonlocal passes
        passes = 0
        envelope = await store.publish(
            object_kind=kind, object_schema_version="1", payload=payload, payload_codec_version=codec
        )
        assert passes == expected
        assert await store.read(envelope.ref) == envelope
        return envelope

    monkeypatch.setattr(objects, "_CHECKPOINT_REPLAY_BYTES", size)
    first = await publish(ObjectKind.continuation_state, 1)
    with slots:
        await publish(ObjectKind.continuation_display, 2)
    monkeypatch.setattr(objects, "_CHECKPOINT_REPLAY_BYTES", size - 1)
    await publish(ObjectKind.display_content, 2)
    # A second publication still verifies an existing object rather than replacing it.
    assert (
        await store.publish(
            object_kind=first.object_kind, object_schema_version="1", payload=payload, payload_codec_version=codec
        )
        == first
    )
    assert slots.acquire(blocking=False)
    slots.release()


async def test_object_publish_uses_level_one_and_reuses_existing_level_three_frames(tmp_path: Path) -> None:
    store, layout = _object_store(tmp_path)
    payload = {
        "records": [
            {"id": index, "value": f"{index * index:016x}", "summary": f"Checkpoint for worker {index % 17}"}
            for index in range(1024)
        ]
    }
    envelope = await store.publish(
        object_kind=ObjectKind.continuation,
        object_schema_version="1",
        payload=payload,
    )
    path = next(layout.objects.rglob("*.json.zst"))
    encoded = path.read_bytes()
    raw = zstandard.ZstdDecompressor().decompress(encoded)
    assert encoded == zstandard.ZstdCompressor(level=1, write_checksum=True).compress(raw)
    assert await store.read(envelope.ref) == envelope

    # Previously published level-3 objects retain their identity and exact bytes.
    previous_encoding = zstandard.ZstdCompressor(level=3, write_checksum=True).compress(raw)
    path.write_bytes(previous_encoding)
    assert await store.read(envelope.ref) == envelope
    republished = await store.publish(
        object_kind=ObjectKind.continuation,
        object_schema_version="1",
        payload=payload,
    )
    assert republished == envelope
    assert path.read_bytes() == previous_encoding


async def test_object_publish_rejects_invalid_or_excessive_payloads(tmp_path: Path) -> None:
    store, _ = _object_store(tmp_path, max_object_bytes=1024)

    with pytest.raises(StoreIntegrityError) as non_finite:
        await store.publish(
            object_kind=ObjectKind.configuration_generation,
            object_schema_version="1",
            payload={"value": float("nan")},
        )
    assert non_finite.value.code == "object_payload_invalid"

    with pytest.raises(StoreIntegrityError) as excessive:
        await store.publish(
            object_kind=ObjectKind.configuration_generation,
            object_schema_version="1",
            payload={"value": "x" * 2048},
        )
    assert excessive.value.code == "object_too_large"
    assert excessive.value.details["actual_bytes"] > 2048
    assert excessive.value.details["max_object_bytes"] == 1024
    assert "process.max_object_bytes" in str(excessive.value)
    assert not list(tmp_path.rglob("*.json.zst"))
    assert not list((tmp_path / "staging").iterdir())

    with pytest.raises(StoreIntegrityError) as unknown_codec:
        await store.publish(
            object_kind=ObjectKind.configuration_generation,
            object_schema_version="1",
            payload={},
            payload_codec_version="999",
        )
    assert unknown_codec.value.code == "object_payload_invalid"

    with pytest.raises(ValidationError):
        ObjectRef(
            object_kind=ObjectKind.configuration_generation,
            object_schema_version="2",
            logical_digest="0" * 64,
        )


async def test_object_read_rejects_corruption_truncation_and_trailing_data(tmp_path: Path) -> None:
    store, layout = _object_store(tmp_path)
    envelope = await store.publish(
        object_kind=ObjectKind.continuation,
        object_schema_version="1",
        payload={"step": 1},
    )
    path = next(layout.objects.rglob("*.json.zst"))
    original = path.read_bytes()

    decoded = json.loads(zstandard.ZstdDecompressor().decompress(original))
    decoded["payload"]["step"] = 2
    path.write_bytes(
        zstandard.ZstdCompressor(write_checksum=True).compress(
            json.dumps(decoded, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        )
    )
    with pytest.raises(ObjectIntegrityError) as digest_error:
        await store.read(envelope.ref)
    assert digest_error.value.code == "object_digest_mismatch"

    decoded_original = zstandard.ZstdDecompressor().decompress(original)
    path.write_bytes(zstandard.ZstdCompressor(write_checksum=False).compress(decoded_original))
    with pytest.raises(ObjectIntegrityError) as checksum_error:
        await store.read(envelope.ref)
    assert checksum_error.value.code == "object_checksum_missing"

    path.write_bytes(original[:-3])
    with pytest.raises(ObjectIntegrityError) as truncated_error:
        await store.read(envelope.ref)
    assert truncated_error.value.code == "object_unreadable"

    path.write_bytes(original + b"trailing")
    with pytest.raises(ObjectIntegrityError) as trailing_error:
        await store.read(envelope.ref)
    assert trailing_error.value.code == "object_unreadable"

    path.unlink()
    with pytest.raises(ObjectIntegrityError) as missing_error:
        await store.read(envelope.ref)
    assert missing_error.value.code == "object_unreadable"


async def test_payload_reader_tolerates_nested_unknown_fields_without_rewriting_bytes(tmp_path):
    from pydantic import ConfigDict, create_model

    entry = create_model("StoredEntry", __config__=ConfigDict(extra="forbid"), count=(int, ...))
    payload_type = create_model("StoredPayload", __config__=ConfigDict(extra="forbid"), entries=(list[entry], ...))
    payload = {"retired": True, "entries": [{"count": 3, "future": {"value": [1, None]}}]}
    store, layout = _object_store(tmp_path)
    envelope = await store.publish(object_kind=ObjectKind.child_checkpoint, object_schema_version="1", payload=payload)
    path = next(layout.objects.rglob("*.json.zst"))
    original = path.read_bytes()
    restored = await store.read_model(envelope.ref, payload_type)
    assert restored.entries[0].count == 3
    assert restored.model_extra == {"retired": True}
    assert restored.entries[0].model_extra == {"future": {"value": [1, None]}}
    assert await store.read(envelope.ref) == envelope
    assert path.read_bytes() == original
    # Source/request validation is independent of historical object decoding.
    with pytest.raises(ValidationError):
        payload_type.model_validate_json(json.dumps(payload))


@pytest.mark.parametrize("codec", ["1", "2"])
async def test_payload_reader_preserves_json_types_without_reencoding_with_stdlib(tmp_path, monkeypatch, codec):
    from math import copysign

    from pydantic import ConfigDict, JsonValue, create_model

    payload_type = create_model(
        "TypedPayload",
        __config__=ConfigDict(extra="forbid", strict=True),
        created_at=(datetime, ...),
        kind=(ObjectKind, ...),
        values=(list[JsonValue], ...),
    )
    values = [None, True, False, 0, -(2**100), 2**100, 0.0, -0.0, 1e-300, 1e300, '中文🧪\n\x00"\\']
    payload = {
        "created_at": "2026-01-02T03:04:05Z",
        "kind": "continuation",
        "values": values,
        "future": {"nested": values},
    }
    store, layout = _object_store(tmp_path)
    envelope = await store.publish(
        object_kind=ObjectKind.continuation, object_schema_version="1", payload=payload, payload_codec_version=codec
    )
    path = next(layout.objects.rglob("*.json.zst"))
    original = path.read_bytes()
    dumps = json.dumps
    payload_encodes = 0

    def counted_dumps(value, **kwargs):
        nonlocal payload_encodes
        if value == payload and not kwargs.get("sort_keys", False):
            payload_encodes += 1
        return dumps(value, **kwargs)

    monkeypatch.setattr(json, "dumps", counted_dumps)
    restored = await store.read_model(envelope.ref, payload_type)
    assert restored.created_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert restored.kind is ObjectKind.continuation
    assert restored.values == values
    assert [type(value) for value in restored.values] == [type(value) for value in values]
    assert copysign(1, restored.values[7]) == -1
    assert restored.model_extra == {"future": {"nested": values}}
    assert path.read_bytes() == original
    # Typed decoding and canonical verification avoid whole-payload encoding.
    assert payload_encodes == 0


@pytest.mark.parametrize("entry", [{"future": True}, {"count": "3", "future": True}])
async def test_tolerant_payload_reader_still_rejects_missing_or_invalid_known_fields(tmp_path, entry):
    from pydantic import ConfigDict, create_model

    payload_type = create_model("StoredCount", __config__=ConfigDict(extra="forbid"), count=(int, ...))
    store, _ = _object_store(tmp_path)
    envelope = await store.publish(object_kind=ObjectKind.child_checkpoint, object_schema_version="1", payload=entry)
    with pytest.raises(ObjectIntegrityError) as error:
        await store.read_model(envelope.ref, payload_type)
    assert error.value.code == "object_payload_incompatible"


async def test_payload_validation_logs_identity_and_bounded_fields_without_private_values(tmp_path, caplog):
    from pydantic import ConfigDict, create_model

    entry = create_model("DiagnosticEntry", context_window_tokens=(int, ...))
    payload_type = create_model(
        "DiagnosticPayload", __config__=ConfigDict(extra="forbid"), models=(dict[str, entry], ...)
    )
    store, _ = _object_store(tmp_path)
    sentinel = "payload-secret-sentinel"
    envelope = await store.publish(
        object_kind=ObjectKind.configuration_generation,
        object_schema_version="1",
        payload={"models": {f"{sentinel}-{i}": {"context_window_tokens": f"/{sentinel}/config"} for i in range(12)}},
    )
    with pytest.raises(ObjectIntegrityError) as error:
        await store.read_model(envelope.ref, payload_type)
    assert error.value.code == "object_payload_incompatible"
    record = next(record for record in caplog.records if record.name == "a13n_harness_ui.storage.objects")
    assert record.object_kind == "configuration-generation"
    assert record.object_schema_version == "1"
    assert record.object_digest == envelope.logical_digest
    assert record.payload_model == "DiagnosticPayload"
    assert record.validation_error_count == 12
    assert len(record.validation_errors) == 8
    assert record.validation_errors[0] == {"location": "models.*.context_window_tokens", "type": "int_type"}
    assert sentinel not in repr(record.__dict__)
    assert sentinel not in repr(error.value.details)
    assert await store.read(envelope.ref) == envelope


async def test_object_read_checks_declared_size_before_decompression(tmp_path: Path) -> None:
    writer, layout = _object_store(tmp_path, max_object_bytes=4096)
    envelope = await writer.publish(
        object_kind=ObjectKind.environment_state,
        object_schema_version="1",
        payload={"value": "x" * 2048},
    )
    reader = ImmutableObjectStore(
        layout,
        StorageSettings(data_root=tmp_path, max_object_bytes=1024),
        producer_release="test-release",
    )

    with pytest.raises(ObjectIntegrityError) as excessive:
        await reader.read(envelope.ref)
    assert excessive.value.code == "object_too_large"
    assert excessive.value.details["actual_bytes"] > 2048
    assert excessive.value.details["max_object_bytes"] == 1024
    assert "process.max_object_bytes" in str(excessive.value)
    assert await writer.read(envelope.ref) == envelope


async def test_default_store_round_trips_continuation_above_previous_limit(tmp_path: Path) -> None:
    store, _ = _object_store(tmp_path)
    payload = {"display_history": "x" * (64 * 1024 * 1024)}
    envelope = await store.publish(
        object_kind=ObjectKind.continuation,
        object_schema_version="1",
        payload=payload,
    )
    reopened, _ = _object_store(tmp_path)
    assert (await reopened.read(envelope.ref)).payload == payload


@pytest.mark.parametrize(
    "kind", [ObjectKind.thread_initial_state, ObjectKind.continuation, ObjectKind.child_checkpoint]
)
async def test_checkpoint_round_trip_preserves_provider_prompt_bytes(tmp_path, kind):
    from a13n_harness import HarnessState
    from a13n_harness_ui.storage.contracts import (
        CompactChildDisplay,
        StoredChildCheckpoint,
        StoredContinuation,
        StoredThreadInitialState,
    )
    from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    state = HarnessState.new(
        message_history=[
            ModelRequest(parts=[UserPromptPart("Inspect the synthetic result.")]),
            ModelResponse(parts=[ToolCallPart("probe", {"z": 1, "a": 2}, "call_probe")]),
            ModelRequest(
                parts=[
                    ToolReturnPart(
                        "probe", {"ok": True, "path": "synthetic", "entries": [{"z": 2, "a": 3}]}, "call_probe"
                    )
                ]
            ),
        ]
    )
    composition = ObjectRef(object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="0" * 64)
    common = {"harness_state": state, "created_at": datetime.now(UTC)}
    if kind is ObjectKind.thread_initial_state:
        value = StoredThreadInitialState(**common)
    elif kind is ObjectKind.continuation:
        value = StoredContinuation(**common, harness_release="test", run_composition=composition)
    else:
        value = StoredChildCheckpoint(
            **common,
            harness_release="test",
            run_composition=composition,
            execution_id="execution-probe",
            child_thread_id=state.thread_id,
            child_run_id="run-probe",
            segment_index=0,
            display=CompactChildDisplay(),
            terminal=True,
        )
    store, _ = _object_store(tmp_path)
    model = OpenAIResponsesModel("gpt-5", provider=OpenAIProvider(api_key="test"))
    parameters = ModelRequestParameters()
    expected = await model._map_messages(list(state.message_history), {}, parameters)
    for _ in range(2):
        published = await store.publish_model(object_kind=kind, value=value)
        assert published.payload_codec_version == "2"
        value = await store.read_model(published.ref, type(value))
        # Dictionary equality alone cannot detect changes in the strings a
        # provider produces from structured tool arguments and return values.
        actual = await model._map_messages(list(value.harness_state.message_history), {}, parameters)
        assert actual == expected

    # Existing codec-1 objects remain readable, with their already-sorted history.
    legacy = await store.publish_model(object_kind=kind, value=value, payload_codec_version="1")
    restored_legacy = await store.read_model(legacy.ref, type(value))
    assert restored_legacy.harness_state.message_history == state.message_history
    legacy_wire = await model._map_messages(list(restored_legacy.harness_state.message_history), {}, parameters)
    assert legacy_wire != expected
    upgraded = await store.publish_model(object_kind=kind, value=restored_legacy)
    restored_upgrade = await store.read_model(upgraded.ref, type(value))
    assert (
        await model._map_messages(list(restored_upgrade.harness_state.message_history), {}, parameters) == legacy_wire
    )


async def test_checkpoint_mapping_order_participates_in_identity_and_integrity(tmp_path):
    store, layout = _object_store(tmp_path)
    first = await store.publish(
        object_kind=ObjectKind.continuation, object_schema_version="1", payload={"z": 1, "a": {"z": 2, "a": 3}}
    )
    second = await store.publish(
        object_kind=ObjectKind.continuation, object_schema_version="1", payload={"a": {"a": 3, "z": 2}, "z": 1}
    )
    assert first.payload == second.payload
    assert first.ref != second.ref
    repeated = await store.publish(
        object_kind=ObjectKind.continuation, object_schema_version="1", payload={"z": 1, "a": {"z": 2, "a": 3}}
    )
    assert repeated.ref == first.ref
    assert list((await store.read(first.ref)).payload) == ["z", "a"]
    path = next(layout.objects.rglob(f"{first.logical_digest}.json.zst"))
    fields = json.loads(zstandard.ZstdDecompressor().decompress(path.read_bytes()))
    # Reordering a codec-2 payload is a content change even if dicts compare equal.
    path.write_bytes(
        zstandard.ZstdCompressor(write_checksum=True).compress(
            json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        )
    )
    with pytest.raises(ObjectIntegrityError) as error:
        await store.read(first.ref)
    assert error.value.code == "object_digest_mismatch"


@pytest.mark.parametrize("damage", ["replace", "drop-checksum", "append-frame"])
async def test_object_publication_detects_corrupted_staging_frame(tmp_path, monkeypatch, damage):
    store, layout = _object_store(tmp_path)
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(objects, "_CHECKPOINT_REPLAY_SLOTS", slots)
    original_write = store._write_stage_stream

    def corrupt_stage(path, *args, **kwargs):
        digest = original_write(path, *args, **kwargs)
        raw = path.read_bytes()
        match damage:
            case "drop-checksum":
                raw = raw[:-1]
            case "append-frame":
                raw += zstandard.ZstdCompressor().compress(b"")
            case _:
                raw = zstandard.ZstdCompressor(write_checksum=True).compress(b'{"tampered":true}')
        path.write_bytes(raw)
        return digest

    monkeypatch.setattr(store, "_write_stage_stream", corrupt_stage)
    with pytest.raises(ObjectIntegrityError) as error:
        await store.publish(
            object_kind=ObjectKind.continuation_state,
            object_schema_version="1",
            payload={"k": "expected"},
        )
    assert error.value.code == "object_staging_mismatch"
    assert slots.acquire(blocking=False)
    slots.release()
    assert list(layout.staging.iterdir()) == []


async def test_bounded_verified_read_reuses_canonical_payload_bytes(tmp_path, monkeypatch):
    from a13n_harness_ui.storage import objects
    from pydantic import BaseModel, ConfigDict

    class Payload(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        at: datetime

    store, _ = _object_store(tmp_path)
    envelope = await store.publish(
        object_kind=ObjectKind.display_segment,
        object_schema_version="1",
        payload={"at": "2026-01-02T03:04:05Z", "future": [1, 2]},
    )
    monkeypatch.setattr(objects, "_PAYLOAD_ADAPTER", None)
    restored = await store.read_model(envelope.ref, Payload)
    assert restored.at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert restored.model_extra == {"future": [1, 2]}

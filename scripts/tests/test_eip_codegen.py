from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from a13n_envd_client.eip.v1 import EIP_DESCRIPTOR_SHA256
from a13n_envd_client.eip.v1.protocol import EIP_PROTOCOL_MAJOR, EIP_PROTOCOL_MINOR, EIP_PROTOCOL_VERSION
from jsonschema import Draft202012Validator

from scripts.eip_codegen.__main__ import (
    ARTIFACT_PATH,
    DESCRIPTOR_PATH,
    GENERATED_HEADER,
    MANIFEST_PATH,
    PYTHON_PATH,
    _write_manifest,
    generate_tree,
    verify_generated,
)

REPOSITORY_ROOT = Path(__file__).parents[2]
OPENRPC_PATH = REPOSITORY_ROOT / "proto/a13n-envd/eip/v1/artifacts/openrpc.json"
SCHEMA_PATH = REPOSITORY_ROOT / "proto/a13n-envd/eip/v1/artifacts/schema.json"
DATA_FRAME_PROFILE_PATH = REPOSITORY_ROOT / "proto/a13n-envd/eip/v1/artifacts/data-frame-profile.json"
METHODS_PATH = REPOSITORY_ROOT / "proto/a13n-envd/eip/v1/artifacts/methods.json"


def write_generated_tree(root: Path) -> None:
    descriptor = b"test EIP descriptor"
    files = {
        DESCRIPTOR_PATH: descriptor,
        PYTHON_PATH / "models.py": f"{GENERATED_HEADER}VALUE = 1\n".encode(),
        ARTIFACT_PATH / "methods.json": b'{"generated":true}\n',
    }
    manifest_files = sorted([*(path.as_posix() for path in files), MANIFEST_PATH.as_posix()])
    manifest = {
        "generated": True,
        "descriptor_sha256": hashlib.sha256(descriptor).hexdigest(),
        "files": manifest_files,
    }
    files[MANIFEST_PATH] = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def snapshot(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_generated_manifest_uses_portable_paths(tmp_path: Path) -> None:
    relative = PYTHON_PATH / "models.py"
    _write_manifest(tmp_path, [tmp_path / relative], "descriptor")
    manifest = json.loads((tmp_path / MANIFEST_PATH).read_text(encoding="utf-8"))
    assert manifest["files"] == sorted([relative.as_posix(), MANIFEST_PATH.as_posix()])
    assert all("\\" not in path for path in manifest["files"])


def test_generated_text_uses_lf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPOSITORY_ROOT)
    generate_tree(tmp_path)

    generated = snapshot(tmp_path)
    assert PYTHON_PATH / "models.py" in generated
    assert ARTIFACT_PATH / "schema.json" in generated
    assert MANIFEST_PATH in generated
    for path, content in generated.items():
        if path.suffix in {".json", ".py"}:
            assert b"\r" not in content, path
            assert content.endswith(b"\n"), path


def test_exported_union_schema_requires_discriminator() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = Draft202012Validator({**schema, "$ref": "#/$defs/AccessibilityRangeQuery"})
    assert validator.is_valid({"kind": "active_composition"})
    assert not validator.is_valid({})
    union = schema["$defs"]["AccessibilityRangeQuery"]
    for ref in union["discriminator"]["mapping"].values():
        assert "kind" in schema["$defs"][ref.removeprefix("#/$defs/")]["required"]


def test_generated_protocol_version_components_match_schema_identifier() -> None:
    assert EIP_PROTOCOL_VERSION == f"{EIP_PROTOCOL_MAJOR}.{EIP_PROTOCOL_MINOR}" == "1.0"
    openrpc = json.loads(OPENRPC_PATH.read_text(encoding="utf-8"))
    assert openrpc["info"]["version"] == EIP_PROTOCOL_VERSION
    assert {method["x-eip-introduced"] for method in openrpc["methods"]} == {"1.0"}
    methods = json.loads(METHODS_PATH.read_text(encoding="utf-8"))
    assert methods["protocol"]["version"] == EIP_PROTOCOL_VERSION
    assert {method["introduced"] for method in methods["methods"]} == {"1.0"}


def test_checked_inspection_artifacts_follow_eip_json_profile() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))["$defs"]
    for model, field, maximum in [
        ("NetworkMetrics", "interfaces", 64),
        ("DiskMetrics", "devices", 64),
        ("FilesystemInventory", "filesystems", 16),
        ("ConnectionMetrics", "tcp_states", 16),
    ]:
        assert schema[model]["properties"][field]["maxProperties"] == maximum
    assert schema["EIPPath"]["properties"]["path"]["format"] == "eip-absolute-path"
    assert schema["EncodedBytes"]["properties"]["data"]["format"] == "eip-base64-unpadded"
    generation = schema["SessionDescriptor"]["properties"]["generation"]
    assert generation["minimum"] == 1
    assert generation["maximum"] == 2**64 - 1
    assert "execution_features" in schema["SessionDescriptor"]["required"]
    assert set(schema["ExecutionFeatures"]["required"]) == {
        "process_count_limit",
        "memory_bytes_limit",
        "cpu_time_limit",
        "signal_interrupt",
        "signal_terminate",
    }
    assert "digest" in schema["FileReadCompletion"]["required"]
    assert schema["EIPError"]["properties"]["code"]["minimum"] == -(2**31)
    for model_name, selector_name, removed_selector in [
        ("OutputReadParams", "start_offset", "cursor"),
        ("OutputReleaseParams", "reference", "cursor"),
        ("ReceiptGetParams", "operation_id", "receipt_ref"),
    ]:
        assert selector_name in schema[model_name]["required"]
        assert removed_selector not in schema[model_name]["properties"]

    openrpc = json.loads(OPENRPC_PATH.read_text(encoding="utf-8"))
    shell_exec = next(method for method in openrpc["methods"] if method["name"] == "shell.exec")
    assert shell_exec["x-eip-admission"] == "ordinary"
    assert shell_exec["x-eip-device-scoped"] is False
    assert [item["name"] for item in shell_exec["params"]] == ["context", "request"]
    assert all(item["required"] is True for item in shell_exec["params"])
    receipt_get = next(method for method in openrpc["methods"] if method["name"] == "receipt.get")
    assert receipt_get["x-eip-params-schema"] == {"$ref": "schema.json#/$defs/ReceiptGetParams"}
    readiness = next(method for method in openrpc["methods"] if method["name"] == "environment.readiness")
    assert readiness["x-eip-replay-class"] == "active_only"
    assert readiness["x-eip-params-schema"] == {"$ref": "schema.json#/$defs/EnvironmentReadinessParams"}
    assert readiness["result"]["schema"] == {"$ref": "schema.json#/$defs/EnvironmentReadinessResult"}
    readiness_result = schema["EnvironmentReadinessResult"]
    assert set(readiness_result["required"]) == {"ready", "device_id", "generation", "session_id"}
    assert readiness_result["properties"]["generation"]["minimum"] == 1
    assert readiness_result["properties"]["device_id"]["minLength"] == 1

    methods = json.loads(METHODS_PATH.read_text(encoding="utf-8"))
    assert methods["method_count"] == 153
    assert sum(method["replay_class"] == "active_only" for method in methods["methods"]) == 35
    assert sum(method["replay_class"] == "terminal_evidence" for method in methods["methods"]) == 103
    assert sum(method["replay_class"] == "ledger_external" for method in methods["methods"]) == 15
    assert {method["jsonrpc_method"] for method in methods["methods"] if method["device_scoped"]} == {
        "initialize",
        "device.describe",
        "device.metrics",
        "browser.describe",
        "browser.prepare",
        "browser.open_cdp",
        "browser.open_resumable_cdp",
        "browser.stop",
        "directory.list",
        "session.open",
    }
    discovery = next(method for method in methods["methods"] if method["jsonrpc_method"] == "file.discover_documents")
    assert discovery["replay_class"] == "active_only" and not discovery["device_scoped"]
    tree = next(method for method in methods["methods"] if method["jsonrpc_method"] == "file.tree")
    assert tree["replay_class"] == "active_only" and not tree["device_scoped"]
    assert schema["FileDiscoverDocumentsParams"]["properties"]["max_entries"]["maximum"] == 10_000
    assert {"root", "basename", "max_entries", "line_limit", "max_line_length", "result_byte_limit"}.issubset(
        schema["FileDiscoverDocumentsParams"]["required"]
    )
    assert "mount_id" not in schema["EIPPath"]["properties"]
    assert {"device_id", "path_style", "default_working_directory", "directory_discovery"}.issubset(
        schema["DeviceDescriptor"]["required"]
    )
    descriptor = (REPOSITORY_ROOT / DESCRIPTOR_PATH).read_bytes()
    manifest = json.loads((REPOSITORY_ROOT / MANIFEST_PATH).read_text(encoding="utf-8"))
    descriptor_sha256 = hashlib.sha256(descriptor).hexdigest()
    assert manifest["descriptor_sha256"] == descriptor_sha256
    assert EIP_DESCRIPTOR_SHA256 == descriptor_sha256
    transfers = [method for method in methods["methods"] if method["transfer_action"] is not None]
    assert {method["jsonrpc_method"] for method in transfers} == {
        "file.open_reader",
        "file.close_reader",
        "file.open_writer",
        "file.commit_writer",
        "file.abort_writer",
        "computer.observe",
        "computer.zoom",
        "computer.close_observation",
        "computer.open_screen_stream",
        "computer.close_screen_stream",
    }

    profile = json.loads(DATA_FRAME_PROFILE_PATH.read_text(encoding="utf-8"))
    assert profile["magic_ascii"] == "EIPD"
    assert profile["profile_version"] == 1
    assert profile["header_bytes"] == 24
    assert profile["transfer_window_chunks"] == 8
    assert profile["kinds"] == {
        "attach": 1,
        "attached": 2,
        "chunk": 3,
        "end": 4,
        "end_ack": 5,
        "reset": 6,
        "credit": 7,
    }
    assert sum(field["width"] for field in profile["fields"]) == 24


def test_verify_generated_does_not_modify_checked_tree(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate"
    repository = tmp_path / "repository"
    write_generated_tree(candidate)
    write_generated_tree(repository)
    before = snapshot(repository)

    verify_generated(candidate, repository)

    assert snapshot(repository) == before


def test_verify_generated_reports_changed_generated_file(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate"
    repository = tmp_path / "repository"
    write_generated_tree(candidate)
    write_generated_tree(repository)
    (repository / PYTHON_PATH / "models.py").write_text(f"{GENERATED_HEADER}VALUE = 2\n", encoding="utf-8")

    with pytest.raises(SystemExit, match=r"generated file differs:.*models\.py"):
        verify_generated(candidate, repository)


def test_verify_generated_reports_untracked_marked_file(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate"
    repository = tmp_path / "repository"
    write_generated_tree(candidate)
    write_generated_tree(repository)
    extra = repository / PYTHON_PATH / "obsolete.py"
    extra.write_text(f"{GENERATED_HEADER}VALUE = 1\n", encoding="utf-8")

    with pytest.raises(SystemExit, match=r"untracked generated file:.*obsolete\.py"):
        verify_generated(candidate, repository)

"""Service exports are checkout-owned, reproducible inputs, not SDK build outputs."""

import importlib.util
import json
import os
import shutil
import subprocess
from importlib.metadata import version
from pathlib import Path

import pytest
from a13n_service.infra import http
from a13n_service.resources.agents.schemas import AgentConfig
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
EXPORTER = ROOT / "scripts/export-a13n-service-openapi.py"
SPEC = importlib.util.spec_from_file_location("service_contract", EXPORTER)
assert SPEC and SPEC.loader
contract = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(contract)


def test_export_matches_service_http_and_existing_wire_models(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_service import app

    def unexpected_discovery():
        pytest.fail("Core artifact exports must not discover local App packages")

    monkeypatch.setattr(app, "discover_apps", unexpected_discovery)
    for key in tuple(os.environ):
        if key.startswith("A13N_"):
            monkeypatch.delenv(key)
    exported = contract.documents()
    contract.check_documents(
        exported | {contract.SKILL_SCHEMA: AgentConfig.model_json_schema()}, validate_sdk_overlay=True
    )
    assert set(exported) == {
        contract.TARGET / "openapi.json",
        contract.TARGET / "session-stream.schema.json",
        contract.TARGET / "thread-stream.schema.json",
        contract.TARGET / "realtime-stream.schema.json",
        contract.PLATFORM_TOOLS,
        contract.COMPOSER_TOOLS,
    }
    assert set(exported[contract.TARGET / "session-stream.schema.json"]["frames"]) == {
        "thread",
        "items",
        "delta",
        "interactions",
        "app_ready",
        "gap",
        "schedule",
        "occurrence",
    }
    assert set(exported[contract.TARGET / "thread-stream.schema.json"]["frames"]) == {
        "delta",
        "boundary",
        "changed",
        "reset",
        "gap",
    }
    realtime = exported[contract.TARGET / "realtime-stream.schema.json"]
    assert realtime["subprotocol"] == "a13n.realtime.v1"
    assert set(realtime["client_frames"]) == {"offer", "text", "stop", "input", "approval", "interrupt", "audio_commit"}
    assert set(realtime["server_frames"]) == {
        "accepted",
        "answer",
        "ready",
        "transcript",
        "approval_required",
        "approval_expired",
        "playback_position",
        "input_discontinuity",
        "playback_start",
        "playback_end",
        "barge_in",
        "interrupted",
        "desktop_overlay",
        "limit_warning",
        "ending",
        "draining",
        "sealed",
        "error",
    }
    overlay = Draft202012Validator({"$defs": realtime["$defs"], **realtime["server_frames"]["desktop_overlay"]})
    overlay.validate(
        {
            "type": "desktop_overlay",
            "snapshot": {
                "revision": 1,
                "target": {"mount": "workspace", "target_id": None, "share_epoch": 0},
                "items": [],
                "virtual_cursor": None,
                "ttl_ms": None,
            },
        }
    )
    assert not overlay.is_valid({"type": "desktop_overlay"})
    controls = {
        name: Draft202012Validator({"$defs": realtime["$defs"], **frame})
        for name, frame in realtime["client_frames"].items()
    }
    assert controls["text"].is_valid({"type": "text", "text": "Hello"})
    assert not controls["stop"].is_valid({"type": "text"})
    assert not controls["audio_commit"].is_valid({"type": "interrupt"})
    message = controls["input"]
    assert message.is_valid({"type": "input", "text": "Hello"})
    assert message.is_valid({"type": "input", "asset_ids": ["ast_0123456789abcdef01234567"]})
    assert not message.is_valid({"type": "input"})
    assert not message.is_valid({"type": "input", "text": " \t", "asset_ids": []})
    openapi = exported[contract.TARGET / "openapi.json"]
    paths = openapi["paths"]
    assert {"/healthz", "/readyz", "/api/v1/auth/login", "/api/v1/users/me"} <= paths.keys()
    assert all(path in {"/healthz", "/readyz"} or path.startswith("/api/v1/") for path in paths)
    assert openapi["info"]["version"] == version("a13n-service")
    for target, schema in exported.items():
        assert json.loads(target.read_text()) == schema


def test_openapi_describes_retry_and_precondition_semantics() -> None:
    openapi = json.loads((contract.TARGET / "openapi.json").read_text())
    operations = {row["operationId"]: row for methods in openapi["paths"].values() for row in methods.values()}

    def has_header(row, name):
        return any(p["in"] == "header" and p["name"] == name for p in row.get("parameters", ()))

    keyed = {name: row for name, row in operations.items() if has_header(row, "Idempotency-Key")}
    assert set(keyed) == {
        "create_connector_trigger",
        "start_analysis",
        "run_finding_automation",
        "fork_run",
        "resume_run",
        "create_schedule",
        "dispatch_schedule",
        "create_thread",
        "submit_message",
        "create_upload",
    }
    for name, row in keyed.items():
        statuses = {status for status in row["responses"] if status.startswith("2")}
        created = {"run_finding_automation": "200", "dispatch_schedule": "202"}.get(name, "201")
        assert statuses == {"200", created}
        assert row["responses"]["200"]["content"] == row["responses"][created]["content"]
        assert row["x-a13n-safe-repeat"] is True

    for name in ("submit_message", "oidc_backchannel_logout", "complete_authorization", "register_with_invite_link"):
        assert operations[name]["responses"]["429"] == {"$ref": "#/components/responses/RateLimited"}
    limited = openapi["components"]["responses"]["RateLimited"]
    assert limited["headers"]["Retry-After"]["schema"] == {"type": "integer", "minimum": 0}
    assert limited["content"] == openapi["components"]["responses"]["Error"]["content"]
    assert "429" not in operations["update_model"]["responses"]

    assert all(("x-a13n-if-match" in row) == has_header(row, "If-Match") for row in operations.values())
    assert operations["update_model"]["x-a13n-if-match"] == {"owner": "model", "required": True}
    assert operations["update_thread"]["x-a13n-if-match"] == {"owner": "thread", "required": True}
    assert operations["restore_memory_revision"]["x-a13n-if-match"] == {"owner": "memory_file", "required": False}
    for name in ("revoke_organization_invite_link", "revoke_workspace_invite_link"):
        assert operations[name]["x-a13n-if-match"] == {"owner": "invite_link", "required": True}
        assert "ETag" in operations[name]["responses"]["200"]["headers"]
    for name in ("create_organization_invite_link", "create_workspace_invite_link", "redeem_invite_link"):
        assert operations[name]["security"] == [{"loginSession": [], "csrf": []}]
    assert "security" not in operations["register_with_invite_link"]
    for name in ("InviteLinkCreate", "InviteLinkRedeem", "InviteLinkRegister"):
        assert openapi["components"]["schemas"][name]["additionalProperties"] is False
    for name in ("search_records", "preview_schedule", "validate_agent", "validate_skill", "cancel_run"):
        assert operations[name]["x-a13n-safe-repeat"] is True
    for name in ("create_realtime_session", "edit_entry", "password_login"):
        assert "x-a13n-safe-repeat" not in operations[name]


def test_openapi_exposes_explicit_lifecycle_commands_and_statuses() -> None:
    paths = json.loads((contract.TARGET / "openapi.json").read_text())["paths"]
    assert "/api/v1/threads/{thread_id}/browser" not in paths
    assert "ETag" in paths["/api/v1/threads/{thread_id}/browsers"]["get"]["responses"]["200"]["headers"]
    assert "/api/v1/connector-triggers/{trigger_id}/{command}" not in paths
    for command in ("enable", "pause", "retire", "reconcile"):
        operation = paths[f"/api/v1/connector-triggers/{{trigger_id}}/{command}"]["post"]
        assert operation["operationId"] == f"{command}_connector_trigger"
        assert not operation.get("x-a13n-mcp")
    for item, command in (("schedules/{schedule_id}", "archive"), ("assets/{asset_id}", "retire")):
        path = f"/api/v1/{item}"
        assert "delete" not in paths[path]
        operation = paths[f"{path}/{command}"]["post"]
        assert operation["x-a13n-mcp"] and "ETag" in operation["responses"]["200"]["headers"]

    delivery = "/api/v1/subscriptions/{subscription_id}/deliveries/{delivery_id}"
    assert paths[delivery]["get"]["operationId"] == "get_delivery" and paths[delivery]["get"]["x-a13n-mcp"]
    webhook = paths["/api/v1/connector-providers/{provider_id}/event-webhook"]["delete"]
    assert webhook["x-a13n-if-match"] == {"owner": "connector_provider", "required": True}
    assert "ETag" in webhook["responses"]["204"]["headers"] and "content" not in webhook["responses"]["204"]
    statuses = {
        "/api/v1/client-environments/pairings": {"201"},
        "/api/v1/uploads": {"200", "201"},
        f"{delivery}/redeliver": {"202"},
        "/api/v1/egress-credentials/{credential_id}/sync": {"200"},
        "/api/v1/agents/{agent_id}/revisions": {"200", "201"},
        "/api/v1/skills/{skill_id}/revisions": {"200", "201"},
    }
    for path, expected in statuses.items():
        responses = paths[path]["post"]["responses"]
        assert {status for status in responses if status.startswith("2")} == expected
        if path.endswith("/revisions"):
            assert all("ETag" in responses[status]["headers"] for status in expected)


def test_openapi_describes_actual_collection_and_read_bounds() -> None:
    openapi = json.loads((contract.TARGET / "openapi.json").read_text())
    paths, schemas = openapi["paths"], openapi["components"]["schemas"]
    span = paths["/api/v1/traces/{trace_id}/spans/{span_id}/content"]["get"]
    assert span["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/TextRead"
    }
    assert not any(parameter["name"] == "cursor" for parameter in span["parameters"])
    mounts = paths["/api/v1/threads/{thread_id}/environments/{mount_name}"]
    for method in ("patch", "delete"):
        assert {p["name"] for p in mounts[method]["parameters"] if p["in"] == "path"} == {"thread_id", "mount_name"}
    for schema in (
        "MountPage",
        "MemoryMountPage",
        "ProviderTypePage",
        "ToolPage",
        "ConnectorActionPage",
        "EventTypePage",
    ):
        assert set(schemas[schema]["properties"]) == {"items"}

    cloudflare = paths["/api/v1/cloudflare-deployments"]["get"]
    assert {p["name"] for p in cloudflare["parameters"] if p["in"] == "query"} == {"limit", "cursor"}
    assert not cloudflare.get("x-a13n-mcp")
    assert set(schemas["DeploymentList"]["properties"]) == {"available", "items", "next_cursor"}
    upgrade = schemas["DeploymentUpgrade"]
    assert upgrade["required"] == ["target"]
    assert set(upgrade["properties"]) == {"api_token", "target", "target_fingerprint"}
    assert upgrade["properties"]["target_fingerprint"]["type"] == "string"
    assert "target_fingerprint" in schemas["Deployment"]["required"]
    for path in ("finding-analyses", "findings/{finding_id}/recurrences", "runs/{run_id}/lineage"):
        limit = next(p["schema"] for p in paths[f"/api/v1/{path}"]["get"]["parameters"] if p["name"] == "limit")
        assert (limit["default"], limit["maximum"]) == (50, 100)


@pytest.mark.parametrize(
    ("document", "allowlist", "operation_id"),
    [
        (http.document_errors, "_RATE_LIMITED", "renamed_rate_limited_operation"),
        (http.document_operation_metadata, "_SAFE_REPEAT_POSTS", "renamed_safe_repeat_operation"),
        (http.document_operation_metadata, "_SAFE_REPEAT_POSTS", "create_thread"),  # Keyed POST, not an explicit entry.
    ],
)
def test_http_metadata_rejects_stale_allowlist_entries(monkeypatch, document, allowlist, operation_id) -> None:
    openapi = json.loads((contract.TARGET / "openapi.json").read_text())
    monkeypatch.setattr(http, allowlist, getattr(http, allowlist) | {operation_id})
    with pytest.raises(ValueError, match=rf"{allowlist}: {operation_id}$"):
        document(openapi)


def test_sdk_overlay_rejects_orphans_duplicates_collisions_and_invalid_merges() -> None:
    openapi = json.loads((contract.TARGET / "openapi.json").read_text())
    overlay = json.loads((contract.TARGET / "sdk-overlay.json").read_text())
    contract.validate_overlay(openapi, overlay)

    renamed = openapi["paths"]["/healthz"]["get"]
    original = renamed["operationId"]
    renamed["operationId"] = "new_health_operation"
    with pytest.raises(ValueError, match=rf"missing operations: new_health_operation; unknown operations: {original}"):
        contract.validate_overlay(openapi, overlay)
    renamed["operationId"] = original

    rows = overlay["operations"]
    duplicate = rows["update_model"]
    other = rows["list_models"]
    duplicate.update(node=other["node"], sdk_method=other["sdk_method"])
    overlay["excluded"]["update_model"] = duplicate
    rows["list_threads"].update(workspace_scoped=False, pagination="none", node=["threads", "{unknown}"])
    overlay["top_level_resources"].remove("threads")
    overlay["schema_merges"]["Missing"] = {"input": "Missing-Input", "output": "Missing-Output"}
    with pytest.raises(ValueError) as error:
        contract.validate_overlay(openapi, overlay)
    message = str(error.value)
    assert "both included and excluded: update_model" in message
    assert "collides with list_models" in message
    assert "list_threads: {unknown} is not a path parameter" in message
    assert "list_threads: workspace_scoped must be True" in message
    assert "list_threads: pagination must be 'cursor'" in message
    assert "top_level_resources must match" in message
    assert "merge must name existing Missing-Input and Missing-Output schemas" in message


def test_exported_platform_tools_are_independent_of_http_admission() -> None:
    from a13n_service.platform_catalog import catalog

    tools = contract.platform_tools()
    assert {tool["key"] for tool in tools} == {tool.name for tool in catalog()}
    assert len({tool["key"] for tool in tools}) == len(tools)
    assert {tool["group"] for tool in tools} <= set(contract.PLATFORM_GROUPS)
    assert all(set(tool) == {"key", "group", "effect", "summary"} for tool in tools)
    assert all(tool["key"] and tool["summary"] for tool in tools)


def test_export_and_drift_check_work_without_sdk_directory(tmp_path: Path, monkeypatch, capsys) -> None:
    target = tmp_path / "proto/a13n-service"
    monkeypatch.setattr(contract, "TARGET", target)
    monkeypatch.setattr(contract, "SKILL_SCHEMA", tmp_path / "package/agent-config.json")
    openapi = {"info": {"version": "1"}, "paths": {}, "components": {"schemas": {}}}
    monkeypatch.setattr(contract, "documents", lambda distribution: {target / "openapi.json": openapi})
    monkeypatch.setattr("sys.argv", ["export"])
    contract.main()
    assert not (tmp_path / "sdk").exists()
    original = (target / "openapi.json").read_bytes()
    overlay = target / "sdk-overlay.json"
    valid_overlay = json.dumps(
        {"operations": {}, "excluded": {}, "schema_merges": {}, "top_level_methods": [], "top_level_resources": []}
    )
    overlay.write_text(valid_overlay)
    monkeypatch.setattr("sys.argv", ["export", "--check"])
    contract.main()
    assert (target / "openapi.json").read_bytes() == original

    openapi["paths"]["/ping"] = {"get": {"operationId": "ping"}}
    with pytest.raises(SystemExit, match="1"):
        contract.main()
    assert "missing operations: ping" in capsys.readouterr().err
    openapi["paths"].clear()
    with pytest.raises(SystemExit, match="1"):
        overlay.write_text('{"operations": {}, "operations": {}, "excluded": {}, "schema_merges": {}}')
        contract.main()
    assert "duplicate keys: operations" in capsys.readouterr().err
    overlay.write_text(valid_overlay)

    (target / "openapi.json").write_text("invalid")
    with pytest.raises(SystemExit, match="1"):
        contract.main()
    assert (target / "openapi.json").read_text() == "invalid"
    assert "make service-contract-generate" in capsys.readouterr().err

    (target / "openapi.json").unlink()
    with pytest.raises(SystemExit, match="1"):
        contract.main()
    assert not (target / "openapi.json").exists()


def test_console_dependency_and_development_commands_do_not_require_sdk() -> None:
    package = json.loads((ROOT / "frontend/apps/a13n-console/package.json").read_text())
    assert "@converge.ai/a13n" not in package["dependencies"]
    assert not any("sdk/" in value for value in package["dependencies"].values())
    for source in (ROOT / "frontend/apps/a13n-console/src").rglob("*"):
        if source.suffix in {".ts", ".tsx", ".mjs"}:
            assert "@converge.ai/a13n" not in source.read_text(), source
    makefile = (ROOT / "Makefile").read_text()
    for name in ("frontend-check", "frontend-test", "a13n-console-build"):
        definition = next(line for line in makefile.splitlines() if line.startswith(f"{name}:"))
        assert "sdk" not in definition


def test_bundled_skill_schema_is_current_and_can_be_built_independently(tmp_path, monkeypatch):
    assert json.loads(contract.SKILL_SCHEMA.read_text()) == AgentConfig.model_json_schema()
    target = tmp_path / "skills/schemas/agent-config.json"
    monkeypatch.setattr(contract, "SKILL_SCHEMA", target)
    monkeypatch.setattr(contract, "documents", lambda: pytest.fail("Skill packaging must not export HTTP contracts"))
    monkeypatch.setattr("sys.argv", ["export", "--skills-only"])
    contract.main()
    assert json.loads(target.read_text()) == AgentConfig.model_json_schema()
    monkeypatch.setattr("sys.argv", ["export", "--skills-only", "--check"])
    contract.main()
    target.write_text("{}")
    with pytest.raises(SystemExit, match="1"):
        contract.main()
    assert target.read_text() == "{}"


def test_export_rewrites_only_changed_documents(tmp_path):
    same, changed = tmp_path / "same.json", tmp_path / "nested/changed.json"
    contract.write_documents({same: {"a": 1}, changed: {"a": 1}})
    os.utime(same, (30, 30))
    os.utime(changed, (30, 30))
    contract.write_documents({same: {"a": 1}, changed: {"a": 2}})
    assert same.stat().st_mtime == 30
    assert changed.stat().st_mtime != 30
    assert json.loads(changed.read_text()) == {"a": 2}


def test_export_cli_can_ignore_agent_session_settings(monkeypatch):
    load_distribution = contract.load_distribution

    def load_clean_distribution(reference):
        assert "A13N_HARNESS_UI_API_KEY" not in os.environ
        return load_distribution(reference)

    # Give the CLI an isolated environment: --clean-env removes keys in place.
    monkeypatch.setattr(os, "environ", {**os.environ, "A13N_HARNESS_UI_API_KEY": "synthetic-agent-value"})
    monkeypatch.setattr(contract, "load_distribution", load_clean_distribution)
    monkeypatch.setattr("sys.argv", ["export", "--skills-only", "--check", "--clean-env"])
    contract.main()
    assert "A13N_HARNESS_UI_API_KEY" not in os.environ


def test_console_generation_stamp_tracks_input_output_and_dependency_lock(tmp_path):
    if not (node := shutil.which("node")):
        pytest.skip("Node.js is required to exercise Console code generation")
    generator = "frontend/apps/a13n-console/generate-service-client.mjs"
    lock = tmp_path / "frontend/pnpm-lock.yaml"
    source = tmp_path / "proto/a13n-service/openapi.json"
    schema = tmp_path / "frontend/apps/a13n-console/src/service-client/schema.ts"
    schema.parent.mkdir(parents=True)
    source.parent.mkdir(parents=True)
    source.write_text('{"tag":"initial"}')
    lock.write_text("lockfile: original")
    for relative in (generator, "frontend/generation-cache.mjs"):
        shutil.copy2(ROOT / relative, tmp_path / relative)
    # Exercise the actual JS entry point without a pnpm install or real schema
    # compilation. If a warm path even imports a compiler dependency it fails.
    for name, exports in {
        "openapi-typescript": (
            'import { readFileSync } from "node:fs"; '
            "export default (input) => JSON.parse(readFileSync(input)).tag; "
            "export const astToString = (text) => text;"
        ),
        "prettier": "export default {format: (text) => text};",
        "typescript": "export default {};",
    }.items():
        dep = schema.parents[2] / "node_modules" / name
        dep.mkdir(parents=True)
        (dep / "package.json").write_text('{"type":"module","exports":"./index.js"}')
        (dep / "index.js").write_text('if (process.env.FORBID_CODEGEN) throw Error("compiler imported");\n' + exports)

    def run(*flags, warm=False):
        return subprocess.run(
            [node, generator, *flags],
            cwd=tmp_path,
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, "FORBID_CODEGEN": "1" if warm else ""},
        )

    def success(result):
        assert result.returncode == 0, result.stderr

    success(run())
    success(run("--check", warm=True))
    success(run(warm=True))
    assert "compiler imported" in run("--force", "--check", warm=True).stderr
    schema.write_text("edited generated file")
    assert "Console Service types changed" in run("--check").stderr
    assert schema.read_text() == "edited generated file"
    success(run())
    source.write_text('{"tag":"next"}')
    assert "Console Service types changed" in run("--check").stderr
    success(run())
    assert schema.read_text().startswith("next")
    lock.write_text("lockfile: updated")
    assert "compiler imported" in run("--check", warm=True).stderr
    success(run("--check"))
    success(run("--check", warm=True))

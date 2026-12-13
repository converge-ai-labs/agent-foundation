"""Mixed-version document tests, not a claim of whole historical-wheel support."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import pytest
import yaml
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition import ThreadCompositionSelection
from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration, load_harness_ui_configuration
from a13n_harness_ui.configuration.models import (
    AgentResource,
    HarnessUiDocument,
    McpServerResource,
    ModelResource,
    ProjectResource,
    ProjectRoot,
    ResourceId,
    StrictModel,
)
from a13n_harness_ui.configuration.setup import preview_setup, publish_setup
from a13n_harness_ui.environment_bindings import local_root_aliases
from a13n_harness_ui.errors import CompositionError, EnvironmentLifecycleError, HarnessUiError
from a13n_harness_ui.extensions import LOCAL_ENVD_ADAPTER_KEY
from a13n_harness_ui.file_context import GitContextSource
from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput, ApiKeyStore
from a13n_harness_ui.storage.objects import ObjectKind
from a13n_harness_ui.thread_files import AttachmentUpload, ThreadFiles
from pydantic import Field, SecretStr, ValidationError, create_model

from .test_app import _settings, _write_configuration
from .test_object_store import _object_store
from .test_setup import _selection, _validate

pytestmark = pytest.mark.anyio


async def test_legacy_context_window_survives_upgrade_and_webui_status(tmp_path):
    import httpx
    from a13n_harness_ui.storage import open_local_store
    from a13n_harness_ui.webui import create_webui

    root = _write_configuration(tmp_path)
    model_path = tmp_path / "models/primary.yaml"
    model_path.write_text(model_path.read_text() + "model_characteristics: {context_window: 128000}\n")
    original_yaml = model_path.read_bytes()
    # Reproduce the legacy wire shape under the unchanged normalization version.
    legacy = await load_harness_ui_configuration(root)
    payload = legacy.model_dump(mode="json")
    characteristics = payload["models"]["model-primary"]["model_characteristics"]
    characteristics["context_window"] = characteristics.pop("context_window_tokens")
    settings = _settings(tmp_path / "state").model_copy(update={"pricing_auto_update": False})
    async with open_local_store(settings.storage) as store:
        envelope = await store.objects.publish(
            object_kind=ObjectKind.configuration_generation, object_schema_version="1", payload=payload
        )
        await store.configurations.accept(
            generation_digest=legacy.source_digest,
            generation=envelope.ref,
            sources=(),
            resources=(),
            expected_current_digest=None,
        )
    # No source reload: the retained generation itself must remain readable.
    async with open_harness_ui_app(settings) as app:
        assert (await app.status()).candidate_error_code is None
        thread = await app.create_thread()
        thread_id = thread.thread_id
    server = create_webui(lambda: open_harness_ui_app(settings, configuration_path=root), api_key="test-key")
    async with server.router.lifespan_context(server):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer test-key"},
        ) as client:
            response = await client.get("/api/status")
            assert response.status_code == 200
            status = response.json()["app"]
            assert status["candidate_error_code"] is None
            assert status["accepted_generation_digest"] == legacy.source_digest
            assert (await client.get(f"/api/threads/{thread_id}")).status_code == 200
    async with open_local_store(settings.storage) as store:
        assert await store.objects.read(envelope.ref) == envelope
        restored = await store.objects.read_model(envelope.ref, LoadedHarnessUiConfiguration)
        assert restored.models["model-primary"].model_characteristics.context_window_tokens == 128000
        selected = await store.configurations.reference(legacy.source_digest)
        assert selected is not None
        assert (await store.objects.read(selected)).payload == legacy.model_dump(mode="json")
    assert model_path.read_bytes() == original_yaml
    # Repeated startup must not collide on the same source-generation digest.
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        assert (await app.status()).candidate_error_code is None
        assert (await app.get_thread(thread_id)).thread.thread_id == thread_id


async def test_startup_uses_loaded_configuration_instead_of_stale_accepted_snapshot(tmp_path):
    from a13n_harness_ui.storage import open_local_store

    root = _write_configuration(tmp_path)
    source = await load_harness_ui_configuration(root)
    original_yaml = root.read_bytes()
    payload = source.model_dump(mode="json")
    payload["document"]["webui"]["bot"]["run_timeout_seconds"] = 180
    settings = _settings(tmp_path / "state").model_copy(update={"pricing_auto_update": False})
    async with open_local_store(settings.storage) as store:
        historical = await store.objects.publish(
            object_kind=ObjectKind.configuration_generation, object_schema_version="1", payload=payload
        )
        await store.configurations.accept(
            generation_digest=source.source_digest,
            generation=historical.ref,
            sources=(),
            resources=(),
            expected_current_digest=None,
        )
    for _ in range(2):
        async with open_harness_ui_app(settings, configuration_path=root) as app:
            status = await app.status()
            assert status.candidate_error_code is None
            assert status.accepted_generation_digest == source.source_digest
            current = await app.current_configuration()
            assert current == source
            assert "run_timeout_seconds" not in current.document.webui.bot.model_dump()
    async with open_local_store(settings.storage) as store:
        reference = await store.configurations.current_reference()
        assert reference != historical.ref
        assert await store.objects.read_model(reference, LoadedHarnessUiConfiguration) == source
        assert await store.objects.read(historical.ref) == historical
        assert await store.configurations.resources(source.source_digest)
    assert root.read_bytes() == original_yaml


async def test_missing_environment_provider_rejects_candidate_on_reload_and_startup(tmp_path):
    root = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "state").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        accepted = await app.current_configuration()
        assert accepted is not None
        profile = tmp_path / "extensions/sandbox.yaml"
        profile.parent.mkdir(exist_ok=True)
        profile.write_text(
            f'schema_version: "1"\nkind: environment_profile\nid: environment-custom\nname: Custom sandbox\n'
            f"provider_key: absent_provider\nadapter_key: {LOCAL_ENVD_ADAPTER_KEY}\n"
        )
        assert await app.reload_configuration() == accepted
        status = await app.status()
        assert status.candidate_error_code == "environment_provider_missing"
        assert status.accepted_generation_digest == accepted.source_digest

    async with open_harness_ui_app(settings, configuration_path=root) as app:
        status = await app.status()
        assert status.candidate_error_code == "environment_provider_missing"
        assert status.accepted_generation_digest == accepted.source_digest

    fresh_settings = _settings(tmp_path / "fresh-state").model_copy(update={"pricing_auto_update": False})
    with pytest.raises(CompositionError) as missing:
        async with open_harness_ui_app(fresh_settings, configuration_path=root):
            pytest.fail("Accepted an unregistered Environment Provider")
    assert missing.value.code == "environment_provider_missing"
    assert missing.value.details == {"provider_key": "absent_provider"}


async def test_legacy_run_composition_reads_context_window_without_rewriting_object(tmp_path):
    from a13n_harness_ui.composition import AgentCompositionResolver, ResolvedRunComposition

    from .test_composition import _catalog, _write_source
    from .test_composition import _selection as composition_selection

    root = _write_source(tmp_path)
    model_path = tmp_path / "models/primary.yaml"
    model_path.write_text(model_path.read_text() + "model_characteristics: {context_window: 128000}\n")
    source = await load_harness_ui_configuration(root)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, composition_selection())
    payload = composition.model_dump(mode="json")
    pending = [payload]
    replacements = 0
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            if "context_window_tokens" in node:
                node["context_window"] = node.pop("context_window_tokens")
                replacements += 1
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    assert replacements > 0
    store, _ = _object_store(tmp_path / "state")
    envelope = await store.publish(object_kind=ObjectKind.run_composition, object_schema_version="1", payload=payload)
    assert await store.read_model(envelope.ref, ResolvedRunComposition) == composition
    assert await store.read(envelope.ref) == envelope


async def test_pre_group_connector_composition_retains_original_namespace_and_object(tmp_path):
    from a13n_harness_ui.composition import AgentCompositionResolver, ResolvedRunComposition

    from .test_composition import _catalog, _write_source
    from .test_composition import _selection as composition_selection

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, composition_selection())
    payload = composition.model_dump(mode="json")
    # Fixed 0.34.0 Capture wire shape, before editable groups and account names.
    payload["connectors"] = [
        {
            "connector_id": "connector-first",
            "connector_key": "documents",
            "configuration_version": 1,
            "implementation": "example:Documents",
            "binding": {"safe_recipe": "original"},
        }
    ]
    store, _ = _object_store(tmp_path / "state")
    envelope = await store.publish(object_kind=ObjectKind.run_composition, object_schema_version="1", payload=payload)
    original_bytes = store._path_for(envelope.ref).read_bytes()
    restored = await store.read_model(envelope.ref, ResolvedRunComposition)
    capture = restored.connectors[0]
    assert capture.group_name == "connector_" + hashlib.sha256(b"connector-first").hexdigest()[:16]
    assert capture.connector_name == ""
    assert capture.binding == {"safe_recipe": "original"}
    assert ResolvedRunComposition.model_validate_json(restored.model_dump_json()) == restored
    assert await store.read(envelope.ref) == envelope
    assert store._path_for(envelope.ref).read_bytes() == original_bytes


@pytest.mark.parametrize("canonical", [256000, True, "128000"])
async def test_context_window_alias_conflicts_are_rejected_without_mutation(canonical):
    from a13n_harness_ui.configuration.models import ModelCharacteristics
    from pydantic import TypeAdapter

    value = {"context_window": 128000, "context_window_tokens": canonical}
    original = value.copy()
    with pytest.raises(ValidationError, match="must agree"):
        TypeAdapter(ModelCharacteristics).validate_python(value)
    assert value == original


async def test_legacy_subagents_dynamic_models_lift_into_agent_creation_for_stored_snapshots(tmp_path):
    from a13n_harness_ui.composition import AgentCompositionResolver, ResolvedRunComposition

    from .test_composition import _catalog, _write_source
    from .test_composition import _selection as composition_selection

    root = _write_source(tmp_path)
    source = await load_harness_ui_configuration(root)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, composition_selection())

    # Simulate a historical ResolvedRunComposition storing allowed_models/default_model under subagents.dynamic.
    comp_payload = composition.model_dump(mode="json")
    comp_payload["agent_creation"] = {"allowed_models": ["model-primary"]}
    comp_payload["subagents"] = {
        "include": [],
        "max_concurrent": 8,
        # Keep the canonical list, while filling the missing default from the old location.
        "dynamic": {"enabled": True, "allowed_models": [], "default_model": "model-primary"},
    }
    store, _ = _object_store(tmp_path / "state")
    comp_env = await store.publish(
        object_kind=ObjectKind.run_composition, object_schema_version="1", payload=comp_payload
    )
    restored_comp = await store.read_model(comp_env.ref, ResolvedRunComposition)
    assert restored_comp.subagents.dynamic.enabled is True
    assert restored_comp.agent_creation.allowed_models == ("model-primary",)
    assert restored_comp.agent_creation.default_model == "model-primary"
    assert restored_comp.agent_creation.allowed_agents is None
    assert restored_comp.agent_creation.default_agent is None

    # Simulate a historical LoadedHarnessUiConfiguration generation in SQLite object store.
    gen_payload = source.model_dump(mode="json")
    gen_payload["document"].pop("agent_creation", None)
    gen_payload["document"]["subagents"] = {
        "include": [],
        "max_concurrent": 8,
        "dynamic": {"enabled": True, "allowed_models": ["model-primary"], "default_model": "model-primary"},
    }
    gen_env = await store.publish(
        object_kind=ObjectKind.configuration_generation, object_schema_version="1", payload=gen_payload
    )
    restored_gen = await store.read_model(gen_env.ref, LoadedHarnessUiConfiguration)
    assert restored_gen.document.subagents.dynamic.enabled is True
    assert restored_gen.document.agent_creation.allowed_models == ("model-primary",)
    assert restored_gen.document.agent_creation.default_model == "model-primary"


async def test_legacy_subagents_dynamic_yaml_lifts_with_deprecation_warning_and_rejects_conflicts(tmp_path, caplog):
    path = _write_configuration(tmp_path)
    path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1",
                "subagents": {
                    "dynamic": {
                        "enabled": True,
                        "allowed_models": ["model-primary"],
                        "default_model": "model-primary",
                    }
                },
            }
        )
    )
    caplog.clear()
    loaded = await load_harness_ui_configuration(path)
    assert loaded.document.subagents.dynamic.enabled is True
    assert loaded.document.agent_creation.allowed_models == ("model-primary",)
    assert loaded.document.agent_creation.default_model == "model-primary"
    assert "allowed_models" not in loaded.document.subagents.dynamic.model_dump()
    assert "default_model" not in loaded.document.subagents.dynamic.model_dump()
    assert "Deprecated configuration fields at configuration.document.subagents.dynamic were lifted" in caplog.text
    assert "preserved but not applied" not in caplog.text

    # Agreeing legacy + canonical keys load cleanly.
    path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1",
                "agent_creation": {"allowed_models": ["model-primary"], "default_model": "model-primary"},
                "subagents": {
                    "dynamic": {
                        "enabled": True,
                        "allowed_models": ["model-primary"],
                        "default_model": "model-primary",
                    }
                },
            }
        )
    )
    agreed = await load_harness_ui_configuration(path)
    assert agreed.document.agent_creation.allowed_models == ("model-primary",)
    assert agreed.document.agent_creation.default_model == "model-primary"

    # Conflicting legacy + canonical keys fail loading.
    path.write_text(
        yaml.safe_dump(
            {
                "schema_version": "1",
                "agent_creation": {"allowed_models": ["model-primary"]},
                "subagents": {"dynamic": {"allowed_models": []}},
            }
        )
    )
    with pytest.raises(HarnessUiError):
        await load_harness_ui_configuration(path)


async def test_source_aliases_warn_and_snapshot_aliases_decode_silently(tmp_path, caplog):
    root = _write_configuration(tmp_path)
    model_path = tmp_path / "models/primary.yaml"
    document = yaml.safe_load(root.read_text())
    model = yaml.safe_load(model_path.read_text())
    document["tools"] = {"ask_user_question_timeout_seconds": 45}
    model["model_characteristics"] = {"context_window": 128000}
    root.write_text(yaml.safe_dump(document))
    model_path.write_text(yaml.safe_dump(model))

    loaded = await load_harness_ui_configuration(root)
    assert "Deprecated configuration field tools.ask_user_question_timeout_seconds" in caplog.text
    assert "Deprecated configuration field model_characteristics.context_window" in caplog.text
    assert "preserved but not applied" not in caplog.text
    payload = loaded.model_dump(mode="json")
    tools = payload["document"]["tools"]
    characteristics = payload["models"]["model-primary"]["model_characteristics"]
    assert tools["interaction_timeout_seconds"] == 45
    assert "ask_user_question_timeout_seconds" not in tools
    assert characteristics["context_window_tokens"] == 128000
    assert "context_window" not in characteristics

    # Historical generations kept the canonical tool value when both keys were present.
    tools["ask_user_question_timeout_seconds"] = 60
    characteristics["context_window"] = characteristics.pop("context_window_tokens")
    caplog.clear()
    original = json.dumps(payload)
    restored = LoadedHarnessUiConfiguration.model_validate(payload)
    assert restored == loaded
    assert json.dumps(payload) == original
    assert "Deprecated configuration" not in caplog.text

    # An integer and a float representing the same timeout agree.
    document["tools"]["interaction_timeout_seconds"] = 45.0
    root.write_text(yaml.safe_dump(document))
    assert (await load_harness_ui_configuration(root)).document.tools.interaction_timeout_seconds == 45

    # Editable sources reject ambiguity at either alias site.
    document["tools"]["interaction_timeout_seconds"] = 60
    root.write_text(yaml.safe_dump(document))
    with pytest.raises(HarnessUiError) as conflict:
        await load_harness_ui_configuration(root)
    assert conflict.value.code == "settings_invalid"
    del document["tools"]["interaction_timeout_seconds"]
    root.write_text(yaml.safe_dump(document))
    model["model_characteristics"]["context_window_tokens"] = 64_000
    model_path.write_text(yaml.safe_dump(model))
    with pytest.raises(HarnessUiError) as conflict:
        await load_harness_ui_configuration(root)
    assert conflict.value.code == "configuration_resource_invalid"


async def test_additive_configuration_fields_survive_nested_snapshot_round_trip(tmp_path, caplog):
    root = _write_configuration(tmp_path)
    extra = {"items": [1, True, None, "  private-future-value  "]}
    root.write_text(json.dumps({"schema_version": "1", "future_root": extra, "display": {"future_display": extra}}))
    for relative in ("models/primary.yaml", "agents/assistant.yaml", "projects/main.yaml"):
        path = tmp_path / relative
        raw = yaml.safe_load(path.read_text())
        raw["future_resource"] = extra
        if relative.startswith("projects/"):
            raw["defaults"] = {"future_default": extra}
            raw["roots"][0]["future_root"] = extra
        path.write_text(json.dumps(raw))
    loaded = await load_harness_ui_configuration(root)
    restored = LoadedHarnessUiConfiguration.model_validate_json(loaded.model_dump_json())
    assert restored == loaded
    store, _ = _object_store(tmp_path / "state")
    envelope = await store.publish_model(object_kind=ObjectKind.configuration_generation, value=loaded)
    assert await store.read_model(envelope.ref, LoadedHarnessUiConfiguration) == loaded
    payload = restored.model_dump(mode="json")
    assert payload["document"]["future_root"] == extra
    assert payload["document"]["display"]["future_display"] == extra
    for kind, resource in (("models", "model-primary"), ("agents", "agent-assistant"), ("projects", "project-main")):
        assert payload[kind][resource]["future_resource"] == extra
    assert payload["projects"]["project-main"]["defaults"]["future_default"] == extra
    assert payload["projects"]["project-main"]["roots"][0]["future_root"] == extra
    assert "future_display" in caplog.text
    assert "private-future-value" not in caplog.text


@pytest.mark.parametrize(
    "values", [{"schema_version": "2"}, {"tools": {"enable_codeact": "false"}}, {"process": {"log_level": "invalid"}}]
)
async def test_additive_reader_keeps_known_field_validation(values):
    with pytest.raises(ValidationError):
        HarnessUiDocument.model_validate_json(json.dumps(values))


async def test_authentication_transport_and_selection_contracts_remain_strict():
    model = {"schema_version": "1", "kind": "model", "id": "model-test", "name": "Test", "route": "openai:gpt-5"}
    for authentication in (
        {"kind": "future_auth"},
        {"kind": "api_key", "env": "TEST_KEY", "future_source": "other"},
        {"kind": "api_key", "env": "TEST_KEY", "credential_ref": "key-test"},
    ):
        with pytest.raises(ValidationError):
            ModelResource.model_validate_json(json.dumps({**model, "authentication": authentication}))
    with pytest.raises(ValidationError):
        McpServerResource.model_validate_json(
            json.dumps(
                {
                    "schema_version": "1",
                    "kind": "mcp_server",
                    "id": "mcp-test",
                    "name": "Test",
                    "transport": {"command": "test", "url": "https://example.test"},
                }
            )
        )
    with pytest.raises(ValidationError):
        AgentResource.model_validate_json(
            json.dumps(
                {
                    "schema_version": "1",
                    "kind": "agent",
                    "id": "agent-test",
                    "name": "Test",
                    "subagents": [{"agent": "agent-one", "markdown": "subagent-two"}],
                }
            )
        )
    with pytest.raises(ValidationError):
        ApiKeyInput.model_validate_json('{"credential_ref":"key-test","key":"value","future_input":true}')


async def test_empty_project_defaults_keep_pre_defaults_wire_shape(tmp_path):
    # Project fields before d31ad4e1; this checks the historical document reader,
    # not the SQLite or dependency compatibility of an entire previous release.
    old_project = create_model(
        "PreDefaultsProject",
        __base__=StrictModel,
        schema_version=(Literal["1"], ...),
        kind=(Literal["project"], ...),
        id=(ResourceId, ...),
        name=(str, Field(min_length=1, max_length=256)),
        position=(int, 0),
        roots=(tuple[ProjectRoot, ...], Field(min_length=1, max_length=64)),
    )
    current = ProjectResource(
        schema_version="1", kind="project", id="project-test", name="Test", roots=(ProjectRoot(path=str(tmp_path)),)
    )
    assert "defaults" not in current.model_dump()
    assert old_project.model_validate_json(current.model_dump_json()).id == current.id
    assert (
        ProjectResource.model_validate_json(
            old_project.model_validate_json(current.model_dump_json()).model_dump_json()
        )
        == current
    )
    explicit = current.model_copy(update={"defaults": type(current.defaults)(mcp_servers=())})
    assert explicit.model_dump(mode="json")["defaults"] == {"mcp_servers": []}


async def test_project_snapshot_decode_does_not_revisit_filesystem(tmp_path, monkeypatch):
    loaded = await load_harness_ui_configuration(_write_configuration(tmp_path))
    store, _ = _object_store(tmp_path / "objects")
    envelope = await store.publish(
        object_kind=ObjectKind.configuration_generation,
        object_schema_version="1",
        payload=loaded.model_dump(mode="json"),
    )
    workspace = tmp_path / "workspace"
    workspace.rmdir()

    def reject_workspace_access(method):
        def checked(path, *args, **kwargs):
            if path == workspace or workspace in path.parents:
                raise AssertionError("Retained Project validation must not resolve or stat paths")
            return method(path, *args, **kwargs)

        return checked

    with monkeypatch.context() as patch:
        for name in ("resolve", "exists", "is_dir"):
            patch.setattr(Path, name, reject_workspace_access(getattr(Path, name)))
        assert await store.read_model(envelope.ref, LoadedHarnessUiConfiguration) == loaded
    reloaded = await load_harness_ui_configuration(tmp_path / "a13n-harness-ui.yaml")
    assert reloaded == loaded


async def test_source_path_normalization_affects_generation_not_original_byte_digest(tmp_path):
    root = _write_configuration(tmp_path)
    link = tmp_path / "alias"
    link.symlink_to(tmp_path / "workspace", target_is_directory=True)
    project = tmp_path / "projects/main.yaml"
    raw = yaml.safe_load(project.read_text())
    raw["roots"][0]["path"] = str(link)
    raw.setdefault("defaults", {})["default_environment"] = "alias"
    project.write_text(json.dumps(raw))
    before = await load_harness_ui_configuration(root)
    assert (
        before.projects["project-main"].defaults.default_environment
        == local_root_aliases((str(tmp_path / "workspace"),))[0]
    )
    other = tmp_path / "other"
    other.mkdir()
    link.unlink()
    link.symlink_to(other, target_is_directory=True)
    after = await load_harness_ui_configuration(root)
    assert after.projects["project-main"].defaults.default_environment == "other"
    assert before.source("projects/main.yaml").source_digest == after.source("projects/main.yaml").source_digest
    assert before.source_digest != after.source_digest
    assert before.projects["project-main"].roots[0].path != after.projects["project-main"].roots[0].path


async def test_setup_preserves_unknown_fields_when_changing_known_selections(tmp_path):
    root = tmp_path / "config.yaml"
    future = {"nested": [None, "  exact  "]}
    root.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "future_root": future,
                "defaults": {"future_default": future},
                "subagents": {"include": [], "future_subagent": future},
            }
        )
    )
    selection = _selection(tmp_path, include_default_subagents=True)
    preview = await preview_setup(root, selection, validate_candidate=_validate())
    payload = yaml.safe_load(preview.files[root.name])
    assert payload["future_root"] == future
    assert payload["defaults"]["future_default"] == future
    assert payload["subagents"]["future_subagent"] == future
    assert payload["subagents"]["include"]
    assert (await publish_setup(root, selection, validate_candidate=_validate())).completed
    assert yaml.safe_load(root.read_text()) == payload


async def test_api_key_operations_preserve_unknown_document_fields(tmp_path):
    path = tmp_path / "auth.json"
    future = {"nested": [None, True, "  exact  "]}
    path.write_text(json.dumps({"version": 1, "keys": {"key-old": "old-secret"}, "future_metadata": future}))
    store = ApiKeyStore(path)
    assert await store.load("key-old") == "old-secret"
    await store.put(ApiKeyInput(credential_ref="key-new", key=SecretStr("new-secret")))
    assert json.loads(path.read_text()) == {
        "version": 1,
        "keys": {"key-old": "old-secret", "key-new": "new-secret"},
        "future_metadata": future,
    }
    await store.delete("key-old")
    assert json.loads(path.read_text()) == {"version": 1, "keys": {"key-new": "new-secret"}, "future_metadata": future}
    assert "secret" not in repr(await store.list())


@pytest.mark.parametrize("keys", [[], {"key-test": 123}])
async def test_api_key_known_shape_is_not_relaxed_or_overwritten(tmp_path, keys):
    path = tmp_path / "auth.json"
    original = json.dumps({"version": 1, "keys": keys, "future_metadata": {}})
    path.write_text(original)
    with pytest.raises(HarnessUiError):
        await ApiKeyStore(path).put(ApiKeyInput(credential_ref="key-test", key=SecretStr("replacement")))
    assert path.read_text() == original


async def test_attachment_metadata_accepts_additions_and_preserves_integrity(tmp_path):
    files = ThreadFiles(tmp_path)
    try:
        attachment = await files.stage("thread-test", AttachmentUpload(name="plain.txt", data=b"hello"))
        metadata = files.directory("thread-test") / "tmp/uploads" / attachment.attachment_id / "metadata.json"
        original = json.loads(metadata.read_text())
        # No gratuitous source:null for ordinary uploads; storage_name is written when suffixed
        # and omitted when using the default legacy filename ("content").
        assert set(original) == {"attachment_id", "name", "media_type", "size", "storage_name"}
        assert original["storage_name"] == "content.txt"
        extensionless = await files.stage("thread-test", AttachmentUpload(name="README", data=b"plain"))
        extensionless_meta = json.loads(
            (files.directory("thread-test") / "tmp/uploads" / extensionless.attachment_id / "metadata.json").read_text()
        )
        assert set(extensionless_meta) == {"attachment_id", "name", "media_type", "size"}
        original["future_caption"] = {"text": "display only"}
        metadata.write_text(json.dumps(original))
        assert await files.read("thread-test", attachment.attachment_id) == (attachment, b"hello")
        await files.retain("thread-test", attachment.attachment_id)
        retained = files.directory("thread-test") / "attachments" / attachment.attachment_id / "metadata.json"
        assert json.loads(retained.read_text()) == original
        for field, value in (("attachment_id", "attachment-other"), ("size", 1)):
            retained.write_text(json.dumps({**original, field: value}))
            with pytest.raises(ValueError, match="content has changed"):
                await files.read("thread-test", attachment.attachment_id)
    finally:
        await files.close()


async def test_unavailable_project_is_local_to_selected_run_and_history_survives_restart(tmp_path):
    root = _write_configuration(tmp_path)
    dormant = yaml.safe_load((tmp_path / "projects/main.yaml").read_text())
    dormant.update(id="project-dormant", roots=[{"path": str(tmp_path / "missing")}], future_caption="unused")
    (tmp_path / "projects/dormant.yaml").write_text(json.dumps(dormant))
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        created = await app.create_thread()
        stored = await app._threads.get(created.thread_id)
        source = await app.current_configuration()
        assert source is not None
        assert "project-dormant" in source.projects
        selection = ThreadCompositionSelection.from_configuration(
            stored.thread_id, await app._threads.effective_configuration(stored, generation=source)
        )
        executor = app._root_runs._executor
        published = await executor._compositions.publish(source, selection)
        plan = await executor._environments.prepare(published.value)
        assert local_root_aliases((str(tmp_path / "workspace"),))[0] in plan.environments
        assert not (plan.finalization).cleanup_errors
        (tmp_path / "workspace").rmdir()
        assert await app.current_configuration() == source
        with pytest.raises(EnvironmentLifecycleError) as failure:
            await executor._environments.prepare(published.value)
        assert failure.value.code == "project_root_invalid"
        assert (await app._threads.get(created.thread_id)).configuration.project_id == "project-main"
    # An invalid new candidate must still fall back to the readable accepted snapshot.
    root.write_text('schema_version: "unsupported"\n')
    async with open_harness_ui_app(settings, configuration_path=root) as restarted:
        assert await restarted.current_configuration() == source
        status = await restarted.status()
        assert status.candidate_error_code == "settings_invalid"
        assert (await restarted._threads.get(created.thread_id)).configuration.project_id == "project-main"


async def test_attachment_provenance_keeps_required_nullable_fields(tmp_path):
    source = GitContextSource(
        repository_path=str(tmp_path),
        git_dir=str(tmp_path / ".git"),
        path="new-file",
        comparison="staged",
        head_oid=None,
        index_revision="index-revision",
        revision="diff-revision",
    )
    files = ThreadFiles(tmp_path / "state")
    try:
        attachment = await files.stage(
            "thread-test", AttachmentUpload(name="staged.patch", data=b"patch", source=source)
        )
        assert (await files.read("thread-test", attachment.attachment_id))[0].source == source
        await files.retain("thread-test", attachment.attachment_id)
        metadata = files.directory("thread-test") / "attachments" / attachment.attachment_id / "metadata.json"
        assert "head_oid" in json.loads(metadata.read_text())["source"]
        assert (await files.read("thread-test", attachment.attachment_id))[0].source == source
    finally:
        await files.close()

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml
from a13n_harness_ui.configuration import (
    ResourceMutationRequest,
    delete_configuration_source,
    load_harness_ui_configuration,
    mutate_configuration_source,
    mutation,
)
from a13n_harness_ui.errors import ConfigurationError

pytestmark = pytest.mark.anyio


def _subagent(name: str, description: str = "Inspect code.") -> str:
    return f'---\nname: "{name}"\ndescription: "{description}"\n---\n\nReport evidence.\n'


async def test_create_and_update_without_source_preconditions(tmp_path: Path) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    target = tmp_path / "subagents/explorer.md"
    for description, action in (("First", "created"), ("Second", "updated")):
        content = _subagent("explorer", description)
        result = await mutate_configuration_source(
            configuration, "subagents/explorer.md", ResourceMutationRequest(content=content)
        )
        assert result.action == action
        assert result.source_digest == hashlib.sha256(content.encode()).hexdigest()
        assert target.read_text() == content
        assert result.configuration.subagents["subagent-explorer"].description == description
        assert not tuple(target.parent.glob(".explorer.md.*.tmp"))


@pytest.mark.parametrize(
    ("collection", "kind", "resource_id", "fields"),
    [
        (
            "models",
            "model",
            "model-test",
            {"route": "openai:gpt-4o", "authentication": {"kind": "api_key", "env": "OPENAI_API_KEY"}},
        ),
        ("agents", "agent", "agent-test", {}),
        ("acp_agents", "acp_agent", "acp-test", {"command": "fixture-peer"}),
    ],
)
async def test_task_guidance_round_trips_and_is_bounded(tmp_path: Path, collection, kind, resource_id, fields) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    relative = f"{collection}/example.yaml"
    data = {"schema_version": "1", "kind": kind, "id": resource_id, "name": "Example", **fields}
    data["description"] = "Describe the work.\n" + "x" * 2029
    content = yaml.safe_dump(data)
    result = await mutate_configuration_source(configuration, relative, ResourceMutationRequest(content=content))
    assert getattr(result.configuration, collection)[resource_id].description == data["description"]
    assert (tmp_path / relative).read_text() == content

    data["description"] = "x" * 2049
    with pytest.raises(ConfigurationError):
        await mutate_configuration_source(
            configuration, relative, ResourceMutationRequest(content=yaml.safe_dump(data))
        )
    assert (tmp_path / relative).read_text() == content


async def test_update_overwrites_external_edit_during_validation(tmp_path: Path) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    target = tmp_path / "subagents/explorer.md"
    target.parent.mkdir()
    target.write_text(_subagent("explorer", "First"))
    requested = _subagent("explorer", "Requested")

    def external_edit(candidate):
        assert candidate.subagents["subagent-explorer"].description == "Requested"
        target.write_text(_subagent("explorer", "External"))
        configuration.write_text('schema_version: "1"\nprocess: {log_level: DEBUG}\n')

    result = await mutate_configuration_source(
        configuration,
        "subagents/explorer.md",
        ResourceMutationRequest(content=requested),
        validate_candidate=external_edit,
    )
    assert result.action == "updated"
    assert target.read_text() == requested
    assert "DEBUG" in configuration.read_text()


@pytest.mark.parametrize("edit_during_validation", [False, True])
async def test_digest_precondition_rejects_a_moved_source(tmp_path: Path, edit_during_validation: bool) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    target = tmp_path / "models/original.yaml"
    moved = target.with_name("renamed.yaml")
    target.parent.mkdir()
    original = (
        'schema_version: "1"\nkind: model\nid: model-test\nname: Test\nroute: openai:gpt-4o\n'
        "authentication: {kind: api_key, env: OPENAI_API_KEY}\n"
    )
    target.write_text(original)
    original_bytes = target.read_bytes()
    expected = hashlib.sha256(original_bytes).hexdigest()

    def move_source(candidate):
        assert candidate.models["model-test"].description == "Test guidance"
        target.rename(moved)

    if not edit_during_validation:
        target.rename(moved)
    with pytest.raises(ConfigurationError) as conflict:
        await mutate_configuration_source(
            configuration,
            "models/original.yaml",
            ResourceMutationRequest(content=original + "description: Test guidance\n", expected_source_digest=expected),
            validate_candidate=move_source if edit_during_validation else None,
        )
    assert conflict.value.code == "configuration_source_conflict"
    assert not target.exists()
    assert moved.read_bytes() == original_bytes
    assert not tuple(target.parent.glob(".original.yaml.*.tmp"))


async def test_later_external_write_is_loaded_without_post_write_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    target = tmp_path / "subagents/explorer.md"
    publish = mutation._publish_content
    external = _subagent("explorer", "External last writer")

    def publish_then_edit(path: Path, content: bytes, expected: str | None) -> None:
        publish(path, content, expected)
        path.write_text(external)

    monkeypatch.setattr(mutation, "_publish_content", publish_then_edit)
    result = await mutate_configuration_source(
        configuration, "subagents/explorer.md", ResourceMutationRequest(content=_subagent("explorer"))
    )
    assert target.read_text() == external
    assert result.configuration.subagents["subagent-explorer"].description == "External last writer"


async def test_update_uses_atomic_replace_and_invalid_candidate_is_not_published(tmp_path: Path) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    target = tmp_path / "subagents/explorer.md"
    target.parent.mkdir()
    original = _subagent("explorer", "First")
    target.write_text(original)
    original_inode = target.stat().st_ino

    with pytest.raises(ConfigurationError) as invalid:
        await mutate_configuration_source(
            configuration, "subagents/explorer.md", ResourceMutationRequest(content="not frontmatter\n")
        )
    assert invalid.value.code == "configuration_markdown_invalid"
    assert target.read_text() == original

    replacement = _subagent("explorer", "Second")
    result = await mutate_configuration_source(
        configuration, "subagents/explorer.md", ResourceMutationRequest(content=replacement)
    )
    assert result.action == "updated"
    assert target.read_text() == replacement
    assert target.stat().st_ino != original_inode


async def test_delete_validates_then_removes_current_source_and_is_idempotent(tmp_path: Path) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    target = tmp_path / "subagents/explorer.md"
    target.parent.mkdir()
    target.write_text(_subagent("explorer"))

    def external_edit(candidate):
        assert "subagent-explorer" not in candidate.subagents
        target.write_text(_subagent("explorer", "External"))

    result = await delete_configuration_source(configuration, "subagents/explorer.md", validate_candidate=external_edit)
    assert result.action == "deleted"
    assert result.source_digest is None
    assert not target.exists()
    assert "subagent-explorer" not in result.configuration.subagents
    assert (await delete_configuration_source(configuration, "subagents/explorer.md")).action == "deleted"


async def test_mutation_preserves_global_guidance(tmp_path: Path) -> None:
    configuration = tmp_path / "a13n-harness-ui.yaml"
    configuration.write_text('schema_version: "1"\n')
    guidance = tmp_path / "AGENTS.md"
    content = "# Guidance\r\nPreserve authored instructions — 研究.\r\n".encode()
    guidance.write_bytes(content)
    result = await mutate_configuration_source(
        configuration, "subagents/explorer.md", ResourceMutationRequest(content=_subagent("explorer"))
    )
    assert guidance.read_bytes() == content
    assert result.configuration.source_digest == (await load_harness_ui_configuration(configuration)).source_digest


async def test_global_instructions_are_create_only_without_digest(tmp_path: Path) -> None:
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text('schema_version: "1"\n')
    created = await mutate_configuration_source(
        root, "AGENTS.md", ResourceMutationRequest(content="---\nPlain text — 研究")
    )
    request = ResourceMutationRequest(content="Updated\r\n", expected_source_digest=created.source_digest)
    updated = await mutate_configuration_source(root, "AGENTS.md", request)
    assert updated.configuration.source("AGENTS.md").content == request.content
    for stale in (request, ResourceMutationRequest(content="unguarded")):
        with pytest.raises(ConfigurationError) as caught:
            await mutate_configuration_source(root, "AGENTS.md", stale)
        assert caught.value.code == "configuration_source_conflict"
    with pytest.raises(ConfigurationError):
        await delete_configuration_source(root, "AGENTS.md")
    assert (tmp_path / "AGENTS.md").read_bytes() == request.content.encode()

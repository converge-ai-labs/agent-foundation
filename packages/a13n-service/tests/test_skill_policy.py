from __future__ import annotations

import json
from pathlib import Path

import a13n_service
import pytest
from a13n_harness.capabilities import SkillGatePolicy, ToolTrigger
from a13n_service.resources.agents import stored
from a13n_service.resources.agents.schemas import (
    AgentConfig,
    AgentConfigurationChanges,
    AgentOverride,
    SkillPolicy,
    apply_configuration_changes,
    apply_override,
)
from a13n_service.resources.revisions import config_digest
from a13n_service.resources.skills.schemas import SkillManifest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

_LEGACY_AGENT = {
    "model": "example",
    "skills": [{"skill_id": "sk_" + "a" * 24, "revision_id": "skr_" + "b" * 24}],
}


def test_legacy_skill_and_agent_revision_digests() -> None:
    # Historical revisions have the catalog that was present when they were saved.
    frozen = AgentConfig.model_validate(_LEGACY_AGENT).model_dump(mode="json")
    for key in ("batch", "overlay"):
        del frozen["toolsets"]["computer"]["tools"][key]
    agent = stored.read(AgentConfig, frozen, kind="agent_revision", id="apr_legacy")
    assert (
        config_digest(agent.model_dump(mode="json"))
        == "ceebb8afe083821ee5f143f394683aac5ac59c7ac9c74c949d56eb7ddea13c53"
    )
    legacy_policy = {
        "instruction_catalog": "untriggered",
        "gate_mode": "reject_and_inline",
        "max_inline_bytes": 4096,
    }
    configured = stored.read(
        AgentConfig, {**frozen, "skill_policy": legacy_policy}, kind="agent_revision", id="apr_legacy"
    )
    value = configured.model_dump(mode="json")
    assert value["skill_policy"] == {**legacy_policy, "builtin_overrides": {}}
    assert config_digest(value) == "9a2cd8a7b5c9301cfadeca7ebbf8ea62e5cd528c82444a9770f0e8764d6822a2"
    manifest = SkillManifest.model_validate(
        {
            "name": "code-review",
            "description": "Review a change",
            "root": "",
            "files": [{"path": "SKILL.md", "size": 42}],
            "size": 42,
            "package_digest": "f" * 64,
            "package_size": 133,
            "source": {"kind": "upload", "upload_id": "upl_" + "c" * 32},
        }
    )
    assert (
        config_digest(manifest.model_dump(mode="json"))
        == "45362be9cde2716ab5f97a7d716b7cd502a0328120a11207d65b06286e690982"
    )


def test_skill_policy_agent_changes_and_run_overrides() -> None:
    agent = AgentConfig.model_validate(_LEGACY_AGENT)
    policy = {
        "instruction_catalog": "untriggered",
        "gate_mode": "reject_and_inline",
        "max_inline_bytes": 4096,
        "builtin_overrides": {"platform-operations": {"expose_in_instructions": True}},
    }
    with pytest.raises(ValidationError, match="must name selected builtin_skills"):
        apply_override(agent, AgentOverride.model_validate({"skill_policy": policy}))
    changed = apply_configuration_changes(
        agent,
        AgentConfigurationChanges.model_validate(
            {
                "skill_policy": policy,
                "builtin_skills": ["platform-operations"],
            }
        ),
    )
    assert changed.skill_policy is not None and changed.skill_policy.instruction_catalog == "untriggered"
    assert apply_override(changed, AgentOverride()).skill_policy == changed.skill_policy
    assert (
        apply_override(
            changed, AgentOverride.model_validate({"skill_policy": {"gate_mode": "off"}})
        ).skill_policy.gate_mode
        == "off"
    )
    clearing = AgentConfigurationChanges(skill_policy=None).model_dump_json()
    assert json.loads(clearing) == {"skill_policy": None}
    assert (
        apply_configuration_changes(changed, AgentConfigurationChanges.model_validate_json(clearing)).skill_policy
        is None
    )


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("inherit", ("one",)),
        ("none", ()),
        ("replace", ("two",)),
        ("append", ("one", "two")),
    ],
)
def test_skill_selection_policy_round_trip(mode, expected) -> None:
    [prior] = _LEGACY_AGENT["skills"]
    rules = [{"kind": "tool", "tool_id": "two"}] if mode in {"replace", "append"} else []
    skills = [{**prior, "expose_in_instructions": False, "trigger_override": {"mode": mode, "rules": rules}}]
    configured = AgentConfig.model_validate({**_LEGACY_AGENT, "skills": skills})
    [selection] = configured.skills
    assert selection.expose_in_instructions is False and selection.trigger_override is not None
    assert selection.trigger_override.apply((ToolTrigger(kind="tool", tool_id="one"),)) == tuple(
        ToolTrigger(kind="tool", tool_id=x) for x in expected
    )
    assert configured.model_dump(mode="json")["skills"] == skills
    with pytest.raises(ValidationError):
        AgentConfig.model_validate({**_LEGACY_AGENT, "skills": [{**prior, "expose_in_instructions": "false"}]})


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        ("shell_command", {"executable": "printf"}),
        ("file_path", {"path": "docs/**"}),
        ("tool", {"tool_id": "git.status"}),
        ("tool_group", {"group": "git-ops"}),
    ],
)
def test_exported_agent_schema_requires_trigger_kind(kind, fields) -> None:
    assert a13n_service.__file__ is not None
    path = Path(a13n_service.__file__).parent / "builtin_skills/platform-operations/schemas/agent-config.json"
    validator = Draft202012Validator(json.loads(path.read_text()))
    [prior] = _LEGACY_AGENT["skills"]
    rules = [fields.copy()]
    config = {**_LEGACY_AGENT, "skills": [{**prior, "trigger_override": {"mode": "append", "rules": rules}}]}
    assert not validator.is_valid(config)
    with pytest.raises(ValidationError):
        AgentConfig.model_validate(config)
    rules[0]["kind"] = kind
    assert validator.is_valid(config)
    AgentConfig.model_validate(config)
    if kind == "tool_group":
        rules[0]["group"] = "git__ops"
        with pytest.raises(ValidationError, match="ToolSearch group"):
            AgentConfig.model_validate(config)


@pytest.mark.parametrize("policy", [SkillGatePolicy, SkillPolicy])
def test_inline_review_budget_is_bounded(policy) -> None:
    assert policy(max_inline_bytes=20_000).max_inline_bytes == 20_000
    with pytest.raises(ValidationError):
        policy(max_inline_bytes=20_001)

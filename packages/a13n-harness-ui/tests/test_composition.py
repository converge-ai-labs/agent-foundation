from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from a13n_harness.capabilities import HandoffCapability
from a13n_harness.capabilities.skills import SkillsCapability
from a13n_harness.models import SelfHealingModelCapability
from a13n_harness.plugin_factories import HarnessPluginFactory, HarnessPluginFactoryContext
from a13n_harness.plugins import AbstractHarnessPlugin
from a13n_harness_ui.composition import (
    IMPLICIT_NATIVE_PROFILE,
    PACKAGE_SYSTEM_PROMPT,
    AgentCompositionResolver,
    AgentReconstructor,
    CompositionAcceptanceService,
    ThreadCompositionSelection,
)
from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedMcpRecipe, ResolvedRunComposition
from a13n_harness_ui.configuration import load_harness_ui_configuration
from a13n_harness_ui.environment_paths import EnvironmentPathLayout
from a13n_harness_ui.environment_profiles import SANDBOX_PROFILE_ID
from a13n_harness_ui.environment_runtime import EnvironmentSnapshotReconstructor
from a13n_harness_ui.errors import CompositionError, ConfigurationError, HarnessUiError
from a13n_harness_ui.extensions import LOCAL_ENVD_ADAPTER_KEY, HarnessUiExtensionCatalog
from a13n_harness_ui.mcp_apps.owners import AppOwner
from a13n_harness_ui.model_context import CurrentAgentContextCapability
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage import ObjectKind, open_local_store
from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
from pydantic import BaseModel, ConfigDict, JsonValue

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


class _MemoryConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    capacity: int


class _MemoryPlugin(AbstractHarnessPlugin):
    def __init__(self, plugin_id: str) -> None:
        self._plugin_id = plugin_id

    @property
    def plugin_id(self) -> str:
        return self._plugin_id


class _MemoryFactory(HarnessPluginFactory):
    @classmethod
    def plugin_key(cls) -> str:
        return "vendor.memory"

    def validate_configuration(self, configuration: Mapping[str, JsonValue]) -> BaseModel:
        return _MemoryConfiguration.model_validate(dict(configuration), strict=True)

    def create_plugin(self, context: HarnessPluginFactoryContext) -> AbstractHarnessPlugin:
        return _MemoryPlugin(context.plugin_id)


class _UnusedOperator(HarnessUiSubagentOperator):
    def __init__(self) -> None:
        pass

    async def reminder(self, thread_id: str) -> list[dict[str, str]]:
        return []

    async def delegate(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("not invoked")

    async def info(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("not invoked")

    async def wait(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("not invoked")

    async def steer(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("not invoked")

    async def cancel(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("not invoked")

    async def resume(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("not invoked")


def _catalog() -> HarnessUiExtensionCatalog:
    return HarnessUiExtensionCatalog(host_plugin_factories=(_MemoryFactory(),))


def _write_source(tmp_path: Path, *, allowed_models: tuple[str, ...] = ("model-primary",)) -> Path:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text(
        'schema_version: "1"\n'
        "defaults:\n"
        "  project: project-main\n"
        "  agent: agent-assistant\n"
        "  harness_plugins: [plugin-memory]\n"
        "  mcp_servers: [mcp-docs]\n"
        f"agent_creation: {{allowed_models: [{', '.join(allowed_models)}]}}\n"
    )
    files = {
        "models/primary.yaml": """
schema_version: "1"
kind: model
id: model-primary
name: Primary
route: openai:gpt-5
authentication: {kind: api_key, env: OPENAI_API_KEY}
settings: {temperature: 0}
model_configuration: {}
""",
        "extensions/memory.yaml": """
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory
plugin_key: vendor.memory
configuration: {capacity: 8}
""",
        "mcp/docs.yaml": """
schema_version: "1"
kind: mcp_server
id: mcp-docs
name: Docs
transport:
  url: https://example.test/mcp
  headers:
    Authorization: {env: MCP_TOKEN}
""",
        "agents/assistant.yaml": """
schema_version: "1"
kind: agent
id: agent-assistant
name: Assistant
model: model-primary
instructions: Root authored instructions.
capabilities:
  - capability: dynamic_environment
    configuration: {files_enabled: true, shell_enabled: false}
harness_plugins: null
mcp_servers: null
tools: null
subagents:
  - markdown: subagent-explorer
  - agent: agent-reviewer
""",
        "agents/reviewer.yaml": """
schema_version: "1"
kind: agent
id: agent-reviewer
name: Reviewer
model: model-primary
instructions: Review independently.
harness_plugins: []
mcp_servers: []
subagents: []
""",
        "projects/main.yaml": f"""
schema_version: "1"
kind: project
id: project-main
name: Main
position: 0
roots:
  - path: {workspace.as_posix()}
""",
        "subagents/explorer.md": """---
name: explorer
description: Inspect relevant code.
instruction: Use for repository exploration.
tools: [glob, grep]
---

Report evidence with file paths.
""",
    }
    for relative, content in files.items():
        target = tmp_path / relative
        target.parent.mkdir(exist_ok=True)
        target.write_text(content.lstrip())
    return root


def _selection(source_digest: str = "unused") -> ThreadCompositionSelection:
    del source_digest
    return ThreadCompositionSelection(
        thread_id="thread-1",
        version=1,
        project_id="project-main",
        agent_source_kind="agent",
        agent_source_id="agent-assistant",
        environment_profile_id=IMPLICIT_NATIVE_PROFILE,
        harness_plugin_ids=("plugin-memory",),
        environment_run_extension_ids=(),
        mcp_server_ids=("mcp-docs",),
    )


async def test_duplicate_mcp_prefixes_compare_normalized_names(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    document = tmp_path / "mcp/docs.yaml"
    server = yaml.safe_load(document.read_text())
    document.write_text(yaml.safe_dump({**server, "tool_prefix": "foo_bar"}))
    (tmp_path / "mcp/other.yaml").write_text(yaml.safe_dump({**server, "id": "mcp-other", "tool_prefix": "foo-bar"}))
    source = await load_harness_ui_configuration(path)
    with pytest.raises(CompositionError) as exc:
        AgentCompositionResolver(_catalog()).resolve_run(
            source, replace(_selection(), mcp_server_ids=("mcp-docs", "mcp-other"))
        )
    assert exc.value.code == "mcp_tool_prefix_conflict"
    assert exc.value.details["server_ids"] == ["mcp-docs", "mcp-other"]


@pytest.mark.parametrize("grouped", [True, False])
async def test_mcp_app_owner_checks_canonical_and_native_selections(tmp_path: Path, grouped: bool) -> None:
    path = _write_source(tmp_path)
    agent = tmp_path / "agents/assistant.yaml"
    document = yaml.safe_load(agent.read_text())
    if grouped:
        document["tool_search"] = {"groups": {"knowledge": {"description": "Docs", "mcp_servers": ["mcp-docs"]}}}
    document["tools"] = ["knowledge__docs_lookup" if grouped else "docs_lookup"]
    agent.write_text(yaml.safe_dump(document))
    source = await load_harness_ui_configuration(path)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    root = composition.root
    recipe = root.mcp_servers[0]
    assert recipe.tool_prefix == "docs" and not recipe.tool_prefix_explicit
    captured = ResolvedMcpRecipe.model_validate(recipe.model_dump(exclude={"tool_prefix"}))
    assert captured.tool_prefix is None
    recipe = recipe.model_copy(
        update={"apps_enabled": True, "tools": ("lookup", "other"), "tool_prefix_explicit": True}
    )
    owner = AppOwner(
        "thread-1", "thread-1", root.model_copy(update={"mcp_servers": (recipe,)}), (), composition.run_configuration
    )
    owner.require_tool("lookup", "mcp-docs")
    with pytest.raises(HarnessUiError, match="current Agent selection"):
        owner.require_tool("other", "mcp-docs")
    with pytest.raises(HarnessUiError, match="MCP server selection"):
        owner.require_tool("docs_lookup", "mcp-docs")


async def test_resolves_complete_credential_free_run_composition(tmp_path: Path) -> None:
    source = await load_harness_ui_configuration(_write_source(tmp_path))
    selection = replace(_selection(), local_roots=(str(tmp_path / "workspace"),))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, selection)

    assert composition.generation_digest == source.source_digest
    assert composition.project_roots == (str((tmp_path / "workspace").resolve()),)
    assert composition.environment_profile.profile_id == IMPLICIT_NATIVE_PROFILE
    assert composition.root.system_prompt == (PACKAGE_SYSTEM_PROMPT,)
    assert composition.root.instructions == ("Root authored instructions.",)
    assert composition.root.model.route == "openai:gpt-5"
    assert composition.root.model.authentication.env == "OPENAI_API_KEY"
    assert composition.root.model.settings == {"temperature": 0.0, "cache": True}
    assert composition.root.harness_plugins[0].configuration == {"capacity": 8}
    assert composition.root.mcp_servers[0].transport.headers["Authorization"].env == "MCP_TOKEN"

    explorer = composition.root.children[0]
    assert explorer.name == "explorer"
    assert explorer.definition.system_prompt == (PACKAGE_SYSTEM_PROMPT,)
    assert explorer.definition.instructions == ("Report evidence with file paths.",)
    assert explorer.definition.model == composition.root.model
    assert explorer.definition.capabilities == composition.root.capabilities
    assert explorer.definition.tools == ("glob", "grep")

    reviewer = composition.root.children[1]
    assert reviewer.name == "agent-reviewer"
    assert reviewer.definition.harness_plugins == ()
    assert reviewer.definition.mcp_servers == ()
    assert {item.kind for item in composition.dependencies} >= {
        "capability",
        "harness_plugin",
        "environment_provider",
        "environment_adapter",
    }


async def test_new_task_summary_threshold_is_captured_and_reconstructed_for_each_agent(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    path.write_text(path.read_text() + "webui:\n  new_run_summary_reminder: {enabled: true, threshold: 0.75}\n")
    assistant = tmp_path / "agents/assistant.yaml"
    assistant.write_text(assistant.read_text().replace("capabilities:\n", "capabilities:\n  - capability: handoff\n"))
    reviewer = tmp_path / "agents/reviewer.yaml"
    reviewer.write_text(
        reviewer.read_text()
        + "capabilities:\n  - capability: handoff\n    configuration: {new_task_summary_reminder_threshold: null}\n"
    )
    source = await load_harness_ui_configuration(path)
    catalog = _catalog()
    composition = AgentCompositionResolver(catalog).resolve_run(source, _selection())
    capture = ResolvedRunComposition.model_validate_json(composition.model_dump_json())
    assert capture.new_run_summary_reminder.enabled
    assert capture.new_run_summary_reminder.threshold == 0.75

    reconstructor = AgentReconstructor(catalog)
    reconstructed = reconstructor.reconstruct(capture, subagent_operator=_UnusedOperator())
    assert reconstructed.task_summary_reminder(initial_input=True) == "initial_input"
    assert reconstructed.task_summary_reminder(initial_input=False) == "inline_children"
    definition = reconstructed.executable.definition
    handoff = next(item for item in definition.capabilities if isinstance(item, HandoffCapability))
    assert handoff.configuration.new_task_summary_reminder_threshold == 0.75
    expected = {"explorer": 0.75, "agent-reviewer": None}
    for child in definition.subagents:
        handoff = next(item for item in child.agent.capabilities if isinstance(item, HandoffCapability))
        assert handoff.configuration.new_task_summary_reminder_threshold == expected.pop(child.name)
    assert expected == {}


async def test_new_run_summary_reminder_restores_legacy_capture_values(tmp_path: Path) -> None:
    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    payload = json.loads(composition.model_dump_json())
    key = "new_run_summary_reminder"
    assert key not in payload
    assert not ResolvedRunComposition.model_validate_json(json.dumps(payload)).new_run_summary_reminder.enabled
    for legacy in (True, False):
        capture = ResolvedRunComposition.model_validate_json(json.dumps({**payload, key: legacy}))
        assert capture.new_run_summary_reminder.enabled is legacy
        assert capture.new_run_summary_reminder.threshold == 0.50
        serialized = json.loads(capture.model_dump_json())
        assert serialized.get(key) == ({"enabled": True} if legacy else None)


async def test_legacy_capture_without_working_directory_mode_keeps_custom_bundle(tmp_path: Path) -> None:
    source = await load_harness_ui_configuration(_write_source(tmp_path))
    selection = replace(_selection(), working_directory_mode="project", local_roots=(str(tmp_path / "workspace"),))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, selection)
    legacy = composition.model_dump(mode="json", exclude={"working_directory_mode"})
    restored = ResolvedRunComposition.model_validate_json(json.dumps(legacy))
    assert restored.working_directory_mode == "custom"
    assert restored.project_roots == composition.project_roots
    assert restored.model_dump(mode="json") == legacy


async def test_new_run_summary_reminder_excludes_acp(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    path.write_text(path.read_text() + "webui: {new_run_summary_reminder: {enabled: true, threshold: 0.75}}\n")
    (tmp_path / "acp_agents").mkdir()
    (tmp_path / "acp_agents/acp.yaml").write_text(
        'schema_version: "1"\nkind: acp_agent\nid: acp-test\nname: ACP test\ncommand: peer\n'
    )
    source = await load_harness_ui_configuration(path)
    catalog = _catalog()
    selection = replace(_selection(), agent_source_kind="acp_agent", agent_source_id="acp-test")
    composition = AgentCompositionResolver(catalog).resolve_run(source, selection)
    assert isinstance(composition.root, ResolvedAcpNode)
    assert not composition.new_run_summary_reminder.enabled
    assert composition.new_run_summary_reminder.threshold == 0.75


async def test_acp_root_uses_only_generic_mcp_even_when_webui_apps_are_enabled(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    path.write_text(path.read_text() + "webui: {mcp_apps: {enabled: true, servers: [mcp-docs, mcp-app]}}\n")
    (tmp_path / "acp_agents").mkdir()
    (tmp_path / "acp_agents/acp.yaml").write_text(
        'schema_version: "1"\nkind: acp_agent\nid: acp-test\nname: ACP test\ncommand: peer\n'
    )
    (tmp_path / "mcp/app.yaml").write_text(
        "schema_version: '1'\nkind: mcp_server\nid: mcp-app\nname: App\ntransport: {url: 'https://example.test/app'}\n"
    )
    source = await load_harness_ui_configuration(path)
    resolver = AgentCompositionResolver(_catalog(), host_mode="webui")
    selection = replace(_selection(), agent_source_kind="acp_agent", agent_source_id="acp-test", mcp_server_ids=())
    assert resolver.resolve_run(source, selection).root.mcp_servers == ()

    root = resolver.resolve_run(source, replace(selection, mcp_server_ids=("mcp-docs",))).root
    assert isinstance(root, ResolvedAcpNode)
    (recipe,) = root.mcp_servers
    assert recipe.server_id == "mcp-docs" and recipe.generic_selected and not recipe.apps_enabled


async def test_environment_selection_and_reference_report_missing_provider(tmp_path: Path):
    from a13n_harness_ui.configuration.models import EnvironmentProfileResource

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    profile = EnvironmentProfileResource(
        schema_version="1",
        kind="environment_profile",
        id="environment-custom",
        name="Custom sandbox",
        provider_key="absent_provider",
        adapter_key=LOCAL_ENVD_ADAPTER_KEY,
    )
    source = source.model_copy(update={"environment_profiles": {profile.id: profile}})
    selection = replace(_selection(), environment_profile_id=profile.id)
    catalog = _catalog()
    with pytest.raises(CompositionError) as missing:
        AgentCompositionResolver(catalog).resolve_run(source, selection)
    assert missing.value.code == "environment_provider_missing"
    assert missing.value.details == {"provider_key": profile.provider_key}

    with pytest.raises(CompositionError) as missing:
        catalog.provider_reference(profile.provider_key)
    assert missing.value.code == "environment_provider_missing"
    assert missing.value.details == {"provider_key": profile.provider_key}


async def test_invalid_capabilities_are_skipped_per_entry_without_default_fallback(tmp_path: Path) -> None:
    from a13n_harness_ui.configuration.models import CapabilitySelection

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    agent = source.agents["agent-assistant"]
    selections = (
        CapabilitySelection(capability="NativeTool", configuration={"kind": "web_search"}),
        CapabilitySelection(capability="NativeTool", configuration={"kind": "missing"}),
        CapabilitySelection(capability="NativeTool", configuration={"kind": "code_execution"}),
        CapabilitySelection(capability="working_state", configuration={"unexpected": "private-value"}),
        CapabilitySelection(capability="codeact", configuration={"unexpected": True}),
    )
    source = source.model_copy(
        update={
            "agents": {
                **source.agents,
                agent.id: agent.model_copy(update={"capabilities": selections}),
                "agent-reviewer": source.agents["agent-reviewer"].model_copy(
                    update={
                        "capabilities": (CapabilitySelection(capability="vendor.missing"),),
                    }
                ),
            }
        }
    )
    resolver = AgentCompositionResolver(_catalog())
    warnings: list[str] = []
    resolver.validate_generation(source, warnings=warnings)
    assert len(warnings) == 4
    assert any("agent-reviewer" in warning for warning in warnings)
    assert all("private-value" not in warning for warning in warnings)
    composition = resolver.resolve_run(source, _selection())
    keys = [item.capability for item in composition.root.capabilities]
    assert keys.count("NativeTool") == 2
    assert "working_state" not in keys
    assert "codeact" not in keys
    assert composition.root.children[0].definition.capabilities == composition.root.capabilities
    assert "vendor.missing" not in {item.key for item in composition.dependencies}
    AgentReconstructor(_catalog()).reconstruct(composition, subagent_operator=_UnusedOperator())


async def test_unexpected_capability_constructor_failure_is_not_skipped(tmp_path: Path) -> None:
    from dataclasses import dataclass

    from a13n_harness_ui.configuration.models import CapabilitySelection
    from pydantic_ai.capabilities import AbstractCapability

    @dataclass
    class BrokenCapability(AbstractCapability):
        def __post_init__(self) -> None:
            raise RuntimeError("unexpected construction failure")

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    agent = source.agents["agent-assistant"]
    source = source.model_copy(
        update={
            "agents": {
                **source.agents,
                agent.id: agent.model_copy(
                    update={
                        "capabilities": (CapabilitySelection(capability="BrokenCapability"),),
                    }
                ),
            }
        }
    )
    catalog = HarnessUiExtensionCatalog(
        host_capabilities={"BrokenCapability": BrokenCapability}, host_plugin_factories=(_MemoryFactory(),)
    )
    with pytest.raises(RuntimeError, match="unexpected construction failure"):
        AgentCompositionResolver(catalog).validate_generation(source)


async def test_explicit_proxy_requires_operator_mcp_authority(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    agent = tmp_path / "agents/assistant.yaml"
    document = yaml.safe_load(agent.read_text())
    document["tool_search"] = {"groups": {"knowledge": {"description": "Docs", "mcp_servers": ["mcp-docs"]}}}
    agent.write_text(yaml.safe_dump(document))
    catalog = _catalog()
    source = await load_harness_ui_configuration(path)
    composition = AgentCompositionResolver(catalog).resolve_run(source, _selection())
    [recipe] = composition.root.mcp_servers
    lowered = recipe.model_copy(update={"authority": "none"})
    captured = composition.model_copy(update={"root": composition.root.model_copy(update={"mcp_servers": (lowered,)})})
    with pytest.raises(CompositionError, match="requires operator authority") as invalid_definition:
        AgentReconstructor(catalog).reconstruct(captured, subagent_operator=_UnusedOperator())
    assert invalid_definition.value.code == "tool_search_invalid"
    assert invalid_definition.value.details == {"group": "knowledge", "server_id": "mcp-docs"}

    server = tmp_path / "mcp/docs.yaml"
    server.write_text(server.read_text() + "authority: none\n")
    with pytest.raises(
        ConfigurationError, match=r"tool_search\.groups\.knowledge\.mcp_servers.*operator authority"
    ) as invalid_configuration:
        await load_harness_ui_configuration(path)
    assert invalid_configuration.value.code == "tool_search_invalid"


async def test_captured_capability_reconstruction_remains_strict(tmp_path: Path) -> None:
    from a13n_harness_ui.composition.models import ResolvedCapabilityRecipe

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    captured = composition.model_copy(
        update={
            "root": composition.root.model_copy(
                update={
                    "capabilities": (
                        *composition.root.capabilities,
                        ResolvedCapabilityRecipe(capability="vendor.missing", configuration={}),
                    ),
                }
            )
        }
    )
    with pytest.raises(CompositionError) as error:
        AgentReconstructor(_catalog()).reconstruct(captured, subagent_operator=_UnusedOperator())
    assert error.value.code == "capability_catalog_invalid"


@pytest.mark.parametrize(
    ("route", "authentication_kind"),
    (
        ("openai-codex:gpt-5", "codex_subscription"),
        ("grok:grok-code-fast-1", "grok_subscription"),
    ),
)
async def test_subscription_route_reaches_composition_and_native_reconstruction(
    tmp_path: Path,
    route: str,
    authentication_kind: str,
) -> None:
    path = _write_source(tmp_path)
    model = tmp_path / "models/primary.yaml"
    model.write_text(
        model.read_text()
        .replace("route: openai:gpt-5", f"route: {route}")
        .replace(
            "authentication: {kind: api_key, env: OPENAI_API_KEY}",
            f"authentication: {{kind: {authentication_kind}}}",
        )
    )
    source = await load_harness_ui_configuration(path)
    catalog = _catalog()
    resolver = AgentCompositionResolver(catalog)

    resolver.validate_generation(source)
    composition = resolver.resolve_run(source, _selection())
    reconstructed = AgentReconstructor(catalog).reconstruct(
        composition,
        subagent_operator=_UnusedOperator(),
        subscription_sources={},
    )

    assert composition.root.model.route == route
    assert reconstructed.executable.definition.agent.model.startswith("a13n-harness-ui:model-")
    from a13n_harness.filters import ColdStartFilterConfiguration

    assert reconstructed.executable.definition.agent.cold_start_filter == ColdStartFilterConfiguration()
    assert reconstructed.executable.definition.agent.cold_start_filter.idle_seconds == 3600


async def test_global_guidance_and_default_file_context_are_captured_for_root_and_children(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    (tmp_path / "AGENTS.md").write_text("Global instruction revision one")
    source = await load_harness_ui_configuration(path)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    nodes = [composition.root, *(child.definition for child in composition.root.children)]
    for node in nodes:
        assert "Global instruction revision one" in node.global_guidance[0]
        for default in ("file_context", "working_state", "user_interaction", "codeact"):
            assert sum(item.capability == default for item in node.capabilities) == 1
    (tmp_path / "AGENTS.md").write_text("Global instruction revision two")
    refreshed = AgentCompositionResolver(_catalog()).resolve_run(
        await load_harness_ui_configuration(path), _selection()
    )
    assert "revision two" in refreshed.root.global_guidance[0]
    assert "revision one" in composition.root.global_guidance[0]
    assert refreshed.generation_digest != composition.generation_digest


@pytest.mark.parametrize(
    ("enable_codeact", "enable_ask_user_question"),
    [(False, True), (True, False)],
)
async def test_builtin_tool_switches_are_captured_and_reconstructed(
    tmp_path: Path, enable_ask_user_question: bool, enable_codeact: bool
) -> None:
    path = _write_source(tmp_path)
    path.write_text(
        path.read_text()
        + f"\ntools:\n  enable_ask_user_question: {str(enable_ask_user_question).lower()}\n"
        + f"  enable_codeact: {str(enable_codeact).lower()}\n  interaction_timeout_seconds: 30\n"
    )
    agent = tmp_path / "agents/assistant.yaml"
    agent.write_text(
        agent.read_text().replace(
            "capabilities:\n",
            "capabilities:\n  - capability: user_interaction\n"
            "  - capability: codeact\n    configuration: {inline: false, max_state_bytes: 2048, max_state_entries: 4}\n",
        )
    )
    source = await load_harness_ui_configuration(path)
    catalog = _catalog()
    composition = AgentCompositionResolver(catalog).resolve_run(source, _selection())
    assert source.document.tools.interaction_timeout_seconds == 30
    for node in (composition.root, *(child.definition for child in composition.root.children)):
        names = [item.capability for item in node.capabilities]
        assert names.count("user_interaction") == int(enable_ask_user_question)
        assert names.count("codeact") == int(enable_codeact)
    rebuilt = AgentReconstructor(catalog).reconstruct(composition, subagent_operator=_UnusedOperator())
    assert ("a13n.async-user-interaction" in rebuilt.definition_capability_ids) is enable_ask_user_question
    assert "a13n.user-interaction" not in rebuilt.definition_capability_ids
    assert ("a13n.codeact" in rebuilt.definition_capability_ids) is enable_codeact
    if enable_codeact:
        recipe = next(item for item in composition.root.capabilities if item.capability == "codeact")
        assert recipe.configuration == {"inline": False, "max_state_bytes": 2048, "max_state_entries": 4}


async def test_reconstruction_builds_fresh_graph_and_keeps_root_capability_root_only(tmp_path: Path) -> None:
    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    reconstructed = AgentReconstructor(_catalog()).reconstruct(
        composition,
        subagent_operator=_UnusedOperator(),
    )

    for executable in (
        reconstructed.executable,
        *(child.executable for child in reconstructed.executable.subagents.values()),
    ):
        leaves = []
        executable._agent.root_capability.apply(leaves.append)
        assert sum(isinstance(capability, SelfHealingModelCapability) for capability in leaves) == 1
        assert sum(isinstance(capability, CurrentAgentContextCapability) for capability in leaves) == 1
    # Builder defaults are execution behavior, not authored capture selections.
    assert "a13n.model.self-healing" not in reconstructed.definition_capability_ids
    assert reconstructed.executable.definition.definition_id == "a13n-harness-ui:agent:agent-assistant"
    assert tuple(reconstructed.executable.subagents) == ("explorer", "agent-reviewer")
    assert reconstructed.executable.definition.agent.model.startswith("a13n-harness-ui:model-")
    assert "a13n.dynamic-environment" in reconstructed.definition_capability_ids
    assert reconstructed.executable.definition.model_recovery.enabled
    assert reconstructed.executable.definition.model_recovery.max_attempts == 5
    from a13n_harness import ContextRecoveryPolicy

    assert reconstructed.executable.definition.context_recovery == ContextRecoveryPolicy()
    from a13n_harness.recovery import DEFAULT_RECOVERY_PROMPT
    from pydantic_ai.messages import TextContent

    prompt = reconstructed.executable.definition.model_recovery.continuation_prompt
    assert len(prompt) == 1
    assert isinstance(prompt[0], TextContent)
    assert prompt[0].content == DEFAULT_RECOVERY_PROMPT
    assert prompt[0].metadata == {"display": False, "source_id": "a13n-harness-ui.model-recovery"}
    for child in reconstructed.executable.subagents.values():
        assert child.definition.definition_id != reconstructed.executable.definition.definition_id
        assert child.definition.model_recovery == reconstructed.executable.definition.model_recovery
        assert child.definition.context_recovery == ContextRecoveryPolicy()


@pytest.mark.parametrize(
    ("tools", "profile"),
    [
        pytest.param(None, "native", id="None-native"),
        pytest.param(None, "sandbox", id="None-sandbox"),
        pytest.param(None, "custom", id="None-custom"),
        pytest.param((), "native", id="tools1-native"),
        pytest.param(("mkdir", "shell_exec"), "native", id="tools2-native"),
    ],
)
async def test_native_default_tool_policy_respects_profile_and_per_node_selection(
    tmp_path: Path, profile: str, tools: tuple[str, ...] | None
) -> None:
    from a13n_harness_ui.composition.reconstruction import _NativeDefaultToolsCapability

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    environment = composition.environment_profile
    if profile != "native":
        environment = environment.model_copy(
            update={"profile_id": SANDBOX_PROFILE_ID if profile == "sandbox" else "environment-custom"}
        )
    root = composition.root.model_copy(update={"tools": tools})
    composition = composition.model_copy(update={"root": root, "environment_profile": environment})
    rebuilt = AgentReconstructor(_catalog()).reconstruct(composition, subagent_operator=_UnusedOperator())
    nodes = [(composition.root, rebuilt.executable)] + [
        (child.definition, rebuilt.executable.subagents[child.name]) for child in composition.root.children
    ]
    for node, executable in nodes:
        assert any(isinstance(item, _NativeDefaultToolsCapability) for item in executable.definition.capabilities) == (
            profile == "native" and node.tools is None
        )


def test_skills_capability_builds_deterministic_multi_mount_sources() -> None:
    selected = HarnessUiExtensionCatalog().capabilities(
        (
            (
                "skills",
                {
                    "roots": [
                        "team-skills",
                        {"alias": "product", "path": "/product-skills"},
                    ]
                },
            ),
        ),
        path_layout=EnvironmentPathLayout(
            project_aliases=("main", "product", "docs"),
            user_skills="/home/user/.agents/skills",
            content_plugin_skills=(
                ("plugin-alpha", "content-plugin-1", "/alpha"),
                ("plugin-zeta", "content-plugin-2", "/zeta"),
            ),
        ),
    )[0]
    assert isinstance(selected.capability, SkillsCapability)
    assert [(source.alias, source.roots[0]) for source in selected.capability.manager._sources] == [
        ("builtin-skills", "/"),
        ("user-skills", "/home/user/.agents/skills"),
        ("content-plugin-1", "/alpha"),
        ("content-plugin-2", "/zeta"),
        ("docs", ".agents/skills"),
        ("product", ".agents/skills"),
        ("main", ".agents/skills"),
        (None, "team-skills"),
        ("product", "/product-skills"),
    ]
    assert selected.capability.manager.policy.conflict == "prefer_later"


def test_skills_capability_accepts_windows_native_mount_paths() -> None:
    selected = HarnessUiExtensionCatalog().capabilities(
        (("skills", {}),),
        path_layout=EnvironmentPathLayout(
            project_aliases=("project", "shared"),
            user_skills="C:/Users/example/.agents/skills",
        ),
    )[0]

    assert isinstance(selected.capability, SkillsCapability)
    assert selected.capability.manager.roots == (
        "/",
        "C:/Users/example/.agents/skills",
        ".agents/skills",
    )


def test_skills_capability_rejects_duplicate_explicit_roots() -> None:
    with pytest.raises(CompositionError) as invalid:
        HarnessUiExtensionCatalog().capabilities(
            (("skills", {"roots": ["/workspace/team-skills", "/workspace/team-skills"]}),)
        )

    assert invalid.value.code == "capability_configuration_invalid"


async def test_acceptance_publishes_complete_generation_before_atomic_selection(tmp_path: Path) -> None:
    source = await load_harness_ui_configuration(_write_source(tmp_path))

    async with open_local_store(StorageSettings(data_root=tmp_path / "state")) as store:
        service = CompositionAcceptanceService(store, AgentCompositionResolver(_catalog()))
        accepted = await service.accept(source, expected_current_digest=None)

        assert accepted.source_digest == source.source_digest
        assert accepted.generation.object_kind is ObjectKind.configuration_generation
        assert await store.configurations.current_digest() == source.source_digest
        assert await service.current() == source
        resources = await store.configurations.resources(source.source_digest)
        assert next(item.name for item in resources if item.resource_id == "project-main") == "Main"
        assert {(item.resource_kind, item.resource_id) for item in resources} >= {
            ("agent", "agent-assistant"),
            ("model", "model-primary"),
            ("project", "project-main"),
            ("subagent", "subagent-explorer"),
        }


@pytest.mark.parametrize(
    "capabilities",
    [
        ("audio_understanding", "image_understanding", "video_understanding"),
        ("video_understanding", "image_understanding", "audio_understanding"),
    ],
)
async def test_reacceptance_uses_current_content_without_rewriting_legacy_snapshot(tmp_path, capabilities):
    root = _write_source(tmp_path)
    model_path = tmp_path / "models/primary.yaml"
    model_path.write_text(
        model_path.read_text()
        + "model_characteristics:\n"
        + "  capabilities: [image_understanding, video_understanding, audio_understanding]\n"
    )
    source = await load_harness_ui_configuration(root)
    payload = source.model_dump(mode="json")
    payload["models"]["model-primary"]["model_characteristics"]["capabilities"] = list(capabilities)
    async with open_local_store(StorageSettings(data_root=tmp_path / "state")) as store:
        envelope = await store.objects.publish(
            object_kind=ObjectKind.configuration_generation, object_schema_version="1", payload=payload
        )
        await store.configurations.accept(
            generation_digest=source.source_digest,
            generation=envelope.ref,
            sources=(),
            resources=(),
            expected_current_digest=None,
        )
        service = CompositionAcceptanceService(store, AgentCompositionResolver(_catalog()))
        for _ in range(2):
            accepted = await service.accept(source, expected_current_digest=source.source_digest)
            assert await service.current() == source
            assert (await store.objects.read(accepted.generation)).payload == source.model_dump(mode="json")
        assert await store.objects.read(envelope.ref) == envelope
        assert await store.configurations.reference(source.source_digest) == accepted.generation
        assert len(await store.objects.references()) == len(
            {envelope.ref.logical_digest, accepted.generation.logical_digest}
        )


@pytest.mark.parametrize("bot_defaults", [{"run_timeout_seconds": 180}, {"interval_seconds": 1800}])
async def test_acceptance_after_normalized_defaults_change_preserves_historical_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bot_defaults: dict[str, int]
) -> None:
    import a13n_harness_ui.configuration.loader as loader
    from a13n_harness_ui.configuration import canonical_digest
    from a13n_harness_ui.configuration.models import BotConfiguration, HarnessUiDocument, WebUiConfiguration
    from pydantic import Field

    class HistoricalDocument(HarnessUiDocument):
        webui: WebUiConfiguration = Field(
            default_factory=lambda: WebUiConfiguration(bot=BotConfiguration.model_validate(bot_defaults))
        )

    root = _write_source(tmp_path)
    original = root.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(loader, "HarnessUiDocument", HistoricalDocument)
        historical = await load_harness_ui_configuration(root)
    # Releases before normalized content participated in generation identity used
    # only this provenance fingerprint. Keep that exact historical input.
    legacy_digest = canonical_digest(
        (
            "2",
            tuple((item.relative_path, item.source_digest) for item in historical.sources),
            historical.content_plugin_diagnostics,
            tuple((key, tuple(entry.path for entry in project.roots)) for key, project in historical.projects.items()),
        )
    )
    historical = historical.model_copy(update={"source_digest": legacy_digest})
    async with open_local_store(StorageSettings(data_root=tmp_path / "state")) as store:
        service = CompositionAcceptanceService(store, AgentCompositionResolver(_catalog()))
        previous = await service.accept(historical, expected_current_digest=None)
        envelope = await store.objects.read(previous.generation)
        current = await load_harness_ui_configuration(root)
        assert current.sources == historical.sources
        assert current.root_digest == historical.root_digest
        assert current.source_digest != historical.source_digest
        accepted = await service.accept(current, expected_current_digest=historical.source_digest)
        assert await service.current() == current
        assert canonical_digest(await service.load(historical.source_digest)) == canonical_digest(historical)
        assert await store.objects.read(previous.generation) == envelope
        assert await service.accept(current, expected_current_digest=current.source_digest) == accepted
        assert len(await store.objects.references()) == 2
    assert root.read_bytes() == original


async def test_reacceptance_selects_new_content_and_preserves_compare_and_select(tmp_path: Path) -> None:
    from a13n_harness_ui.errors import StoreConflictError

    root = _write_source(tmp_path)
    source = await load_harness_ui_configuration(root)
    async with open_local_store(StorageSettings(data_root=tmp_path / "state")) as store:
        service = CompositionAcceptanceService(store, AgentCompositionResolver(_catalog()))
        first = await service.accept(source, expected_current_digest=None)
        assert await service.accept(source, expected_current_digest=source.source_digest) == first
        assert len(await store.objects.references()) == 1
        altered = source.model_copy(update={"content_plugin_diagnostics": ("Different content",)})
        replacement = await service.accept(altered, expected_current_digest=source.source_digest)
        assert replacement.generation != first.generation
        assert await service.current() == altered
        assert len(await store.objects.references()) == 2
        root.write_text(root.read_text() + "display: {logo: false}\n")
        changed = await load_harness_ui_configuration(root)
        await service.accept(changed, expected_current_digest=source.source_digest)
        with pytest.raises(StoreConflictError) as conflict:
            await service.accept(source, expected_current_digest=source.source_digest)
        assert conflict.value.code == "configuration_selection_conflict"
        assert await service.current() == changed
        assert await store.configurations.reference(source.source_digest) == replacement.generation


@pytest.mark.parametrize(("retained_value", "candidate_value"), [(False, 0), (1, 1.0)])
async def test_reacceptance_uses_new_json_types_and_refreshes_resource_indexes(
    tmp_path: Path, retained_value: bool | int, candidate_value: int | float
) -> None:
    import json

    from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration, canonical_digest

    root = _write_source(tmp_path)
    payload = (await load_harness_ui_configuration(root)).model_dump(mode="json")
    settings = payload["models"]["model-primary"]["settings"]
    settings["provider_option"] = retained_value
    source = LoadedHarnessUiConfiguration.model_validate_json(json.dumps(payload))
    settings["provider_option"] = candidate_value
    candidate = LoadedHarnessUiConfiguration.model_validate_json(json.dumps(payload))
    assert source == candidate  # Python equality alone loses JSON scalar distinctions.
    async with open_local_store(StorageSettings(data_root=tmp_path / "state")) as store:
        service = CompositionAcceptanceService(store, AgentCompositionResolver(_catalog()))
        accepted = await service.accept(source, expected_current_digest=None)
        original = await store.objects.read(accepted.generation)
        replacement = await service.accept(candidate, expected_current_digest=source.source_digest)
        current = await service.current()
        assert current is not None
        assert type(current.models["model-primary"].settings["provider_option"]) is type(candidate_value)
        assert await store.configurations.reference(source.source_digest) == replacement.generation
        assert replacement.generation != accepted.generation
        assert await store.objects.read(accepted.generation) == original
        resources = await store.configurations.resources(source.source_digest)
        model_index = next(item for item in resources if item.resource_id == "model-primary")
        assert model_index.normalized_digest == canonical_digest(candidate.models["model-primary"])
        assert len(await store.objects.references()) == 2


async def test_missing_markdown_only_blocks_the_agent_that_selects_it(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    source = await load_harness_ui_configuration(path)
    source = source.model_copy(update={"subagents": {}})
    resolver = AgentCompositionResolver(_catalog())
    resolver.validate_generation(source)
    with pytest.raises(CompositionError) as exc:
        resolver.resolve_run(source, _selection())
    assert exc.value.code == "composition_subagent_unavailable"
    # Reviewer has no Markdown dependency; its Run remains resolvable.
    composition = resolver.resolve_run(source, replace(_selection(), agent_source_id="agent-reviewer"))
    assert composition.root.source_id == "agent-reviewer"


@pytest.mark.parametrize("on_error", ["approval_required", "deny", "allow"])
async def test_shell_review_captures_and_registers_its_subscription_model(tmp_path: Path, on_error: str) -> None:
    from a13n_harness.tools import ToolPermissionsCapability
    from a13n_harness_ui.model_runtime import model_recipe_id

    path = _write_source(tmp_path)
    review_model = tmp_path / "models" / "review.yaml"
    review_model.write_text("""schema_version: "1"
kind: model
id: model-review
name: Review
route: openai-codex:gpt-5.6-luna
authentication: {kind: codex_subscription}
settings: {thinking: low, openai_store: false, openai_reasoning_summary: detailed}
""")
    agent = tmp_path / "agents" / "assistant.yaml"
    agent.write_text(
        agent.read_text().replace(
            "harness_plugins: null",
            f"""  - capability: ToolPermissionsCapability
    configuration:
      rules: {{environment.shell_exec: review}}
      review:
        model: model-review
        risk_threshold: high
        on_flagged: approval_required
        on_error: {on_error}
        model_settings: {{openai_reasoning_summary: concise}}
harness_plugins: null""",
        )
    )
    source = await load_harness_ui_configuration(path)
    resolver = AgentCompositionResolver(_catalog())
    resolver.validate_generation(source)
    composition = resolver.resolve_run(source, _selection())
    recipe = next(item for item in composition.root.capabilities if item.capability == "ToolPermissionsCapability")
    assert recipe.model is not None
    assert recipe.model.route == "openai-codex:gpt-5.6-luna"
    assert recipe.model.authentication.kind == "codex_subscription"
    review_model.unlink()
    reconstructed = AgentReconstructor(_catalog()).reconstruct(composition, subagent_operator=_UnusedOperator())
    capability = next(
        item for item in reconstructed.executable.definition.capabilities if isinstance(item, ToolPermissionsCapability)
    )
    assert capability.config.model == model_recipe_id(recipe.model)
    assert capability.config.on_error == on_error
    assert capability.policy.on_flagged == "approval_required"
    assert capability.config.model_settings == {
        "thinking": "low",
        "openai_store": False,
        "openai_reasoning_summary": "concise",
        "cache": True,
    }
    assert recipe.model.settings == {
        "thinking": "low",
        "openai_store": False,
        "openai_reasoning_summary": "detailed",
        "cache": True,
    }
    assert recipe.model in reconstructed.model_resolver._recipes.values()


@pytest.mark.parametrize("enabled", [None, False, True])
@pytest.mark.parametrize("mode", ["deny", "ask"])
async def test_invalid_reviewer_never_discards_authored_permissions(
    tmp_path: Path, enabled: bool | None, mode: str
) -> None:
    import yaml

    path = _write_source(tmp_path)
    if enabled is not None:
        root = yaml.safe_load(path.read_text())
        root["security"] = {"shell_review": {"enable": enabled}}
        path.write_text(yaml.safe_dump(root))
    agent_path = tmp_path / "agents/assistant.yaml"
    agent = yaml.safe_load(agent_path.read_text())
    agent["capabilities"].append(
        {
            "capability": "ToolPermissionsCapability",
            "configuration": {
                "default": mode,
                "rules": {"environment.read": mode},
                "review": {"model": "model-missing"},
            },
        }
    )
    agent_path.write_text(yaml.safe_dump(agent))
    source = await load_harness_ui_configuration(path)
    resolver = AgentCompositionResolver(_catalog())
    warnings: list[str] = []
    with pytest.raises(CompositionError) as validation:
        resolver.validate_generation(source, warnings=warnings)
    assert validation.value.code == "capability_model_missing"
    assert not warnings
    with pytest.raises(CompositionError) as resolution:
        resolver.resolve_run(source, _selection())
    assert resolution.value.code == "capability_model_missing"


async def test_webui_collaboration_is_absent_from_reconstructed_children(tmp_path: Path) -> None:
    from a13n_harness_ui.thread_capability import ThreadCollaborationCapability

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    controller: Any = object()
    capability = ThreadCollaborationCapability(controller=controller, source_thread_id="thread-1")
    reconstructed = AgentReconstructor(_catalog()).reconstruct(
        composition,
        subagent_operator=_UnusedOperator(),
        root_capabilities=(capability,),
    )
    assert capability in reconstructed.executable.definition.capabilities
    for child in reconstructed.executable.subagents.values():
        assert not any(isinstance(item, ThreadCollaborationCapability) for item in child.definition.capabilities)


@pytest.mark.parametrize("instructions", ["   \n", "Reply in Chinese; prioritize short patches."])
async def test_system_prompt_is_always_frozen_separately_from_additions(tmp_path: Path, instructions: str) -> None:
    source = await load_harness_ui_configuration(_write_source(tmp_path))
    root = source.agents["agent-assistant"]
    source = source.model_copy(
        update={"agents": {**source.agents, root.id: root.model_copy(update={"instructions": instructions})}}
    )
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    assert composition.root.system_prompt == (PACKAGE_SYSTEM_PROMPT,)
    assert composition.root.instructions == ((instructions,) if instructions.strip() else ())
    rebuilt = AgentReconstructor(_catalog()).reconstruct(composition, subagent_operator=_UnusedOperator())
    spec = rebuilt.executable.definition.agent
    assert spec.system_prompt == [PACKAGE_SYSTEM_PROMPT]
    assert spec.instructions == ([instructions] if instructions.strip() else [])


async def test_legacy_capture_keeps_original_combined_prompt_without_new_defaults(tmp_path: Path) -> None:
    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    payload = composition.model_dump(mode="json")
    payload["root"].pop("system_prompt")
    payload["root"]["instructions"] = ["Original frozen identity", "Original additions"]
    restored = type(composition).model_validate(payload)
    rebuilt = AgentReconstructor(_catalog()).reconstruct(restored, subagent_operator=_UnusedOperator())
    assert rebuilt.executable.definition.agent.system_prompt == ["Original frozen identity", "Original additions"]
    assert rebuilt.executable.definition.agent.instructions == []


@pytest.mark.parametrize("mount", ["workspace", "thread-files"])
async def test_full_control_shell_inherits_host_path_and_custom_variables(tmp_path, monkeypatch, mount) -> None:
    import os
    import shlex
    import sys

    from a13n_harness.environment.commands import CommandEnvironment, CommandRequest, ShellCommand
    from a13n_harness.environment.retention import EnvironmentOutputPolicy

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    selected = EnvironmentSnapshotReconstructor(catalog=_catalog()).reconstruct(composition.environment_profile)
    root = tmp_path / mount
    root.mkdir(exist_ok=True)
    # Resolve Python by basename through an inherited PATH, not an absolute executable.
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("A13N_TEST_TOOL_SETTING", "inherited-test-value")
    (root / "probe.py").write_text(
        "import os\nprint(os.environ.get('A13N_TEST_TOOL_SETTING', 'missing'))\n", encoding="utf-8"
    )
    python = Path(sys.executable).name
    script = f"& '{python}' probe.py" if sys.platform == "win32" else f"{shlex.quote(python)} probe.py"
    environment = await selected.adapter.bind(
        profile=composition.environment_profile,
        root=root,
        state=None,
        provider=selected.provider,
        runtime=None,
    )
    environment = await environment.open()
    try:
        shell = environment.operations.shell
        assert shell is not None
        request = CommandRequest(
            command=ShellCommand(profile_id="default", script=script),
            output_policy=EnvironmentOutputPolicy(max_inline_bytes=4096, max_output_bytes=65536, overflow="retain"),
        )
        inherited = await shell.exec(request)
        assert inherited.status.exit_code == 0
        assert inherited.output.stdout.inline.strip() == b"inherited-test-value"
        override = await shell.exec(
            request.model_copy(update={"environment": CommandEnvironment(set={"A13N_TEST_TOOL_SETTING": "override"})})
        )
        assert override.output.stdout.inline.strip() == b"override"
        removed = await shell.exec(
            request.model_copy(update={"environment": CommandEnvironment(unset=("A13N_TEST_TOOL_SETTING",))})
        )
        assert removed.output.stdout.inline.strip() == b"missing"
        assert os.environ["A13N_TEST_TOOL_SETTING"] == "inherited-test-value"
        assert environment.state is None
        assert "inherited-test-value" not in composition.model_dump_json()
        assert "inherited-test-value" not in environment.descriptor.model_dump_json()
    finally:
        await environment.close()


@pytest.mark.parametrize("explicit_config", [False, True])
async def test_proxy_groups_capture_enabled_sources_and_markdown_inheritance(
    tmp_path: Path, explicit_config: bool
) -> None:
    path = _write_source(tmp_path)
    agent_path = tmp_path / "agents/assistant.yaml"
    agent_path.write_text(
        agent_path.read_text()
        + """
tool_search:
  groups:
    knowledge:
      description: Search documents and memory.
      mcp_servers: [mcp-docs]
      harness_plugins: [plugin-memory]
"""
        + ("  config: {mode: proxy, max_results: 5}\n" if explicit_config else "")
    )
    source = await load_harness_ui_configuration(path)
    resolver = AgentCompositionResolver(_catalog())
    selection = replace(_selection(), mcp_server_ids=())
    composition = resolver.resolve_run(source, selection)
    proxy = composition.root.tool_search
    assert proxy is not None
    if explicit_config:
        assert proxy.config.max_results == 5
    assert proxy.config.mode == "proxy"
    payload = composition.model_dump_json()
    assert '"native_search"' not in payload
    assert type(composition).model_validate_json(payload).model_dump_json() == payload
    assert proxy.groups["knowledge"].mcp_servers == ()
    assert proxy.groups["knowledge"].harness_plugins == ("plugin-memory",)
    assert composition.root.children[0].definition.tool_search == proxy
    assert composition.root.children[1].definition.tool_search is None
    assert type(composition).model_validate_json(composition.model_dump_json()) == composition
    AgentReconstructor(_catalog()).reconstruct(composition, subagent_operator=_UnusedOperator())
    assert source.agents["agent-assistant"].tool_search.groups["knowledge"].mcp_servers == ("mcp-docs",)


@pytest.mark.parametrize(
    ("generic_ids", "enabled", "host_mode"),
    [
        pytest.param((), True, "webui", id="generic_ids0-True-webui"),
        pytest.param(("mcp-docs",), False, "webui", id="generic_ids1-False-webui"),
        pytest.param(("mcp-docs",), True, "local", id="generic_ids1-True-local"),
        pytest.param(("mcp-docs",), True, "webui", id="generic_ids1-True-webui"),
    ],
)
async def test_apps_union_preserves_generic_selection_for_every_child(
    tmp_path: Path, host_mode, enabled: bool, generic_ids: tuple[str, ...]
) -> None:
    import yaml
    from a13n_harness_ui.subagent_operator import _initial_child_configuration
    from a13n_harness_ui.subagent_operator import _selection as child_selection

    path = _write_source(tmp_path)
    document = yaml.safe_load(path.read_text())
    document["webui"] = {"mcp_apps": {"enabled": enabled, "servers": ["mcp-docs", "mcp-app"]}}
    path.write_text(yaml.safe_dump(document))
    (tmp_path / "mcp/app.yaml").write_text(
        "schema_version: '1'\nkind: mcp_server\nid: mcp-app\nname: App\ntransport: {url: 'https://example.test/app'}\n"
    )
    agent_path = tmp_path / "agents/assistant.yaml"
    agent_path.write_text(
        agent_path.read_text()
        + "tool_search:\n  groups:\n    apps:\n      description: App tools\n      mcp_servers: [mcp-app]\n"
    )
    # Exercise nested Agent-resource children as well as root Markdown inheritance.
    reviewer_path = tmp_path / "agents/reviewer.yaml"
    reviewer_path.write_text(
        reviewer_path.read_text().replace("subagents: []", "subagents: [{markdown: subagent-explorer}]")
    )
    source = await load_harness_ui_configuration(path)
    resolver = AgentCompositionResolver(_catalog(), host_mode=host_mode)
    composition = resolver.resolve_run(source, replace(_selection(), mcp_server_ids=generic_ids))
    injected = enabled and host_mode == "webui"
    expected = tuple(dict.fromkeys((*generic_ids, *(("mcp-docs", "mcp-app") if injected else ()))))
    root = composition.root
    assert tuple(item.server_id for item in root.mcp_servers) == expected
    assert tuple(item.server_id for item in root.mcp_servers if item.generic_selected) == generic_ids
    assert all(item.apps_enabled == injected for item in root.mcp_servers)
    assert root.tool_search is not None
    if injected:
        assert root.tool_search.groups["apps"].mcp_servers == ("mcp-app",)
    else:
        assert root.tool_search.groups == {}
    assert root.children[0].definition.tool_search == root.tool_search
    assert root.children[0].definition.tools == ("glob", "grep")
    assert source.agents["agent-assistant"].mcp_servers is None
    assert source.agents["agent-reviewer"].mcp_servers == ()
    assert type(composition).model_validate_json(composition.model_dump_json()) == composition

    for edge in (*root.children, *root.children[1].definition.children):
        inherited = generic_ids if edge is root.children[0] else ()
        node = edge.definition
        assert tuple(item.server_id for item in node.mcp_servers if item.generic_selected) == inherited
        assert tuple(item.server_id for item in node.mcp_servers) == (
            tuple(dict.fromkeys((*inherited, "mcp-docs", "mcp-app"))) if injected else inherited
        )
        configuration = _initial_child_configuration(composition.model_copy(update={"root": edge.definition}))
        assert configuration.mcp_server_ids == inherited
        # Explicit resume reapplies the union to its generic sticky selection.
        resumed = resolver.resolve_run(source, child_selection("child", configuration), parent_node=root)
        assert resumed.root.mcp_servers == node.mcp_servers

    # Removing the Apps selection affects future resolution, not captured recipes.
    document["webui"]["mcp_apps"]["servers"] = []
    path.write_text(yaml.safe_dump(document))
    changed = await load_harness_ui_configuration(path)
    for edge in root.children:
        configuration = _initial_child_configuration(composition.model_copy(update={"root": edge.definition}))
        resumed = resolver.resolve_run(changed, child_selection("child", configuration), parent_node=root)
        assert tuple(item.server_id for item in resumed.root.mcp_servers) == configuration.mcp_server_ids
        assert all(not item.apps_enabled for item in resumed.root.mcp_servers)
    assert tuple(item.server_id for item in root.mcp_servers) == expected


async def test_legacy_mcp_recipes_preserve_generic_child_selection(tmp_path: Path) -> None:
    from a13n_harness_ui.subagent_operator import _initial_child_configuration

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    payload = composition.model_dump_json()
    assert '"generic_selected"' not in payload
    restored = type(composition).model_validate_json(payload)
    assert restored.model_dump_json() == payload
    assert _initial_child_configuration(
        restored.model_copy(update={"root": restored.root.children[0].definition})
    ).mcp_server_ids == ("mcp-docs",)


@pytest.mark.parametrize("agent_mode", ["allow", "deny", "ask", "review"])
async def test_root_shell_review_merges_before_capture_and_preserves_other_rules(
    tmp_path: Path, agent_mode: str
) -> None:
    import yaml
    from a13n_harness.tools import ToolIdentity, ToolPermissionsCapability
    from a13n_harness_ui.composition.models import ResolvedRunComposition

    path = _write_source(tmp_path)
    path.write_text(
        path.read_text()
        + "security:\n  shell_review: {enable: true, model: model-primary, risk_threshold: extra_high}\n"
    )
    agent_path = tmp_path / "agents" / "assistant.yaml"
    authored = yaml.safe_load(agent_path.read_text())
    authored["capabilities"].extend(
        [
            {
                "capability": "ToolPermissionsCapability",
                "configuration": {
                    "default": "inherit",
                    "respect_mcp_annotations": True,
                    "rules": {"environment.shell_exec": agent_mode, "environment.read": "deny", "mcp/docs/*": "ask"},
                    "review": {
                        "model": "model-missing",
                        "risk_threshold": "low",
                        "on_error": "deny",
                        "rules": {
                            "environment.*": {"risk_threshold": "medium", "on_flagged": "deny"},
                            "environment.shell_exec": {"risk_threshold": "high", "on_flagged": "approval_required"},
                            "mcp/docs/*": {"risk_threshold": "medium"},
                        },
                    },
                },
            },
        ]
    )
    agent_path.write_text(yaml.safe_dump(authored))
    source = await load_harness_ui_configuration(path)
    resolver = AgentCompositionResolver(_catalog())
    resolver.validate_generation(source)
    captured = resolver.resolve_run(source, _selection())
    composition = ResolvedRunComposition.model_validate_json(captured.model_dump_json())
    reconstructed = AgentReconstructor(_catalog()).reconstruct(composition, subagent_operator=_UnusedOperator())
    caps = reconstructed.executable.definition.capabilities
    permissions = next(c.permissions for c in caps if isinstance(c, ToolPermissionsCapability))
    review = next(c for c in caps if isinstance(c, ToolPermissionsCapability))
    assert permissions.resolve(ToolIdentity("environment.shell_exec")) == "review"
    assert permissions.resolve(ToolIdentity("environment.read")) == "deny"
    assert permissions.resolve(ToolIdentity("mcp/docs/find")) == "ask"
    assert permissions.resolve(ToolIdentity("web.search")) == "allow"
    assert permissions.resolve(ToolIdentity("mcp/other/drop"), annotations={"destructiveHint": True}) == "ask"
    assert review.policy.risk_threshold == "low"
    assert review.policy.rules["environment.shell_exec"].risk_threshold == "extra_high"
    assert review.policy.rules["environment.shell_exec"].on_flagged == "approval_required"
    assert review.policy.rules["mcp/docs/*"].risk_threshold == "medium"
    assert review.config.on_error == "deny"
    for child in composition.root.children:
        assert sum(c.capability == "ToolPermissionsCapability" for c in child.definition.capabilities) == 1
    assert source.agents["agent-assistant"].capabilities[-1].configuration["review"]["model"] == "model-missing"


@pytest.mark.parametrize("enabled", [False, True])
async def test_shell_shortcut_omitted_fields_preserve_agent_policy(tmp_path: Path, enabled: bool) -> None:
    import yaml

    path = _write_source(tmp_path)
    path.write_text(path.read_text() + f"security:\n  shell_review: {{enable: {str(enabled).lower()}}}\n")
    agent_path = tmp_path / "agents" / "assistant.yaml"
    authored = yaml.safe_load(agent_path.read_text())
    authored["capabilities"].extend(
        [
            {
                "capability": "ToolPermissionsCapability",
                "configuration": {
                    "rules": {"environment.shell_exec": "review"},
                    "review": {
                        "model": "model-primary",
                        "risk_threshold": "high",
                        "on_error": "deny",
                        "rules": {"environment.shell_exec": {"risk_threshold": "low", "on_flagged": "deny"}},
                    },
                },
            },
        ]
    )
    agent_path.write_text(yaml.safe_dump(authored))
    source = await load_harness_ui_configuration(path)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    review = next(c for c in composition.root.capabilities if c.capability == "ToolPermissionsCapability")
    assert review.configuration["review"]["model"] == "model-primary"
    assert review.configuration["review"]["risk_threshold"] == "high"
    assert review.configuration["review"]["rules"] == {
        "environment.shell_exec": {"risk_threshold": "low", "on_flagged": "deny"}
    }
    assert review.configuration["review"]["on_error"] == "deny"
    assert any(c.capability == "ToolPermissionsCapability" for c in composition.root.capabilities)


async def test_enabled_shell_shortcut_rejects_missing_model_and_disabled_does_not_inject(tmp_path: Path) -> None:
    path = _write_source(tmp_path)
    original = path.read_text()
    path.write_text(original + "security:\n  shell_review: {enable: true, model: model-missing}\n")
    source = await load_harness_ui_configuration(path)
    with pytest.raises(CompositionError, match="available Model"):
        AgentCompositionResolver(_catalog()).validate_generation(source)
    path.write_text(original + "security:\n  shell_review: {enable: false, model: model-missing}\n")
    source = await load_harness_ui_configuration(path)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    assert not any(c.capability in {"ToolPermissionsCapability"} for c in composition.root.capabilities)


async def test_shell_shortcut_fallback_uses_effective_model_and_freezes_it(tmp_path: Path) -> None:
    from a13n_harness_ui.configuration.models import LoadedHarnessUiConfiguration
    from a13n_harness_ui.surfaces import RunModelOverrides

    path = _write_source(tmp_path)
    path.write_text(path.read_text() + "security:\n  shell_review: {enable: true}\n")
    source = await load_harness_ui_configuration(path)
    source = LoadedHarnessUiConfiguration.model_validate_json(source.model_dump_json())
    resolver = AgentCompositionResolver(_catalog())
    resolver.validate_generation(source)
    composition = resolver.resolve_run(source, _selection(), model_overrides=RunModelOverrides(thinking="low"))
    review = next(c for c in composition.root.capabilities if c.capability == "ToolPermissionsCapability")
    assert review.model == composition.root.model
    assert review.model.settings["thinking"] == "low"
    assert review.configuration["review"]["on_flagged"] == "approval_required"
    assert review.configuration["review"]["on_error"] == "allow"
    # Source/Model edits do not affect the captured recipe.
    path.write_text('schema_version: "1"\n')
    assert review.model.settings["thinking"] == "low"


@pytest.mark.parametrize("selector", ["*", "environment.*", "environment.shell_exec"])
async def test_root_shell_threshold_preserves_effective_rule_action(tmp_path: Path, selector: str) -> None:
    import yaml

    path = _write_source(tmp_path)
    path.write_text(path.read_text() + "security:\n  shell_review: {enable: true, risk_threshold: extra_high}\n")
    agent_path = tmp_path / "agents" / "assistant.yaml"
    agent = yaml.safe_load(agent_path.read_text())
    agent["capabilities"].append(
        {
            "capability": "ToolPermissionsCapability",
            "configuration": {
                "review": {
                    "model": "model-primary",
                    "rules": {selector: {"on_flagged": "deny", "risk_threshold": "low"}},
                }
            },
        }
    )
    agent_path.write_text(yaml.safe_dump(agent))
    source = await load_harness_ui_configuration(path)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    review = next(c for c in composition.root.capabilities if c.capability == "ToolPermissionsCapability")
    assert review.configuration["review"]["rules"]["environment.shell_exec"] == {
        "on_flagged": "deny",
        "risk_threshold": "extra_high",
    }


@pytest.mark.parametrize("on_error", ["allow", "deny", "approval_required"])
@pytest.mark.parametrize("on_flagged", ["deny", "approval_required"])
async def test_shell_shortcut_actions_override_shell_rule_and_preserve_other_tools(
    tmp_path: Path, on_error: str, on_flagged: str
) -> None:
    import yaml

    path = _write_source(tmp_path)
    root = yaml.safe_load(path.read_text())
    root["security"] = {"shell_review": {"enable": True, "on_error": on_error, "on_flagged": on_flagged}}
    path.write_text(yaml.safe_dump(root))
    agent_path = tmp_path / "agents/assistant.yaml"
    agent = yaml.safe_load(agent_path.read_text())
    agent["capabilities"].append(
        {
            "capability": "ToolPermissionsCapability",
            "configuration": {
                "rules": {"environment.read": "deny"},
                "review": {
                    "model": "model-primary",
                    "on_error": "deny",
                    "on_flagged": "deny",
                    "rules": {
                        "environment.*": {"risk_threshold": "high", "on_flagged": "deny"},
                        "mcp/docs/*": {"risk_threshold": "low", "on_flagged": "approval_required"},
                    },
                },
            },
        }
    )
    agent_path.write_text(yaml.safe_dump(agent))
    source = await load_harness_ui_configuration(path)
    captured = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    policies = [c for c in captured.root.capabilities if c.capability == "ToolPermissionsCapability"]
    assert len(policies) == 1
    config = policies[0].configuration
    assert config["rules"] == {"environment.read": "deny", "environment.shell_exec": "review"}
    review = config["review"]
    assert review["on_error"] == on_error
    assert review["on_flagged"] == "deny"  # The root shortcut changes the shell action, not the global action.
    assert review["rules"]["environment.shell_exec"] == {"risk_threshold": "high", "on_flagged": on_flagged}
    assert review["rules"]["mcp/docs/*"] == {"risk_threshold": "low", "on_flagged": "approval_required"}


@pytest.mark.parametrize("field,value", [("on_flagged", "allow"), ("on_flagged", "skip"), ("on_error", "skip")])
def test_shell_shortcut_rejects_unsupported_actions(field: str, value: str) -> None:
    from a13n_harness_ui.configuration.models import HarnessUiDocument
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        HarnessUiDocument.model_validate({"security": {"shell_review": {"enable": True, field: value}}})


@pytest.mark.parametrize("header", ["x-session-id", "X-SESSION-ID"])
async def test_auxiliary_review_settings_cannot_override_managed_affinity(tmp_path: Path, header: str) -> None:
    from a13n_harness_ui.configuration.models import CapabilitySelection

    source = await load_harness_ui_configuration(_write_source(tmp_path))
    agent = source.agents["agent-assistant"]
    model = source.models["model-primary"]
    source = source.model_copy(
        update={
            "models": {
                **source.models,
                model.id: model.model_copy(
                    update={
                        "model_configuration": {"session_affinity_header": "x-session-id"},
                    }
                ),
            },
            "agents": {
                **source.agents,
                agent.id: agent.model_copy(
                    update={
                        "capabilities": (
                            CapabilitySelection(
                                capability="ToolPermissionsCapability",
                                configuration={
                                    "review": {
                                        "model": model.id,
                                        "model_settings": {"extra_headers": {header: "fixed-review-thread"}},
                                    },
                                },
                            ),
                        ),
                    }
                ),
            },
        }
    )
    resolver = AgentCompositionResolver(_catalog())
    with pytest.raises(CompositionError) as error:
        resolver.resolve_run(source, _selection())
    assert error.value.code == "model_configuration_unsupported"


@pytest.mark.parametrize("policy", [None, {}, {"support_gif": False, "max_images": 3, "image_retention_ratio": 0.75}])
async def test_image_input_policy_is_captured_per_model_and_reconstructed(tmp_path, policy):
    import yaml
    from a13n_harness import ImageInputPolicy
    from a13n_harness_ui.composition.models import ResolvedRunComposition

    root = _write_source(tmp_path, allowed_models=("model-primary", "model-child"))
    path = tmp_path / "models/primary.yaml"
    document = yaml.safe_load(path.read_text())
    document["model_characteristics"] = {"image_input": policy}
    path.write_text(yaml.safe_dump(document))
    document["id"] = "model-child"
    document["model_characteristics"] = {"image_input": {"max_images": 0}}
    (tmp_path / "models/child.yaml").write_text(yaml.safe_dump(document))
    child = tmp_path / "agents/reviewer.yaml"
    child.write_text(child.read_text().replace("model-primary", "model-child"))
    source = await load_harness_ui_configuration(root)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    encoded = composition.model_dump_json()
    restored = ResolvedRunComposition.model_validate_json(encoded)
    expected = None if policy is None else ImageInputPolicy.model_validate(policy)
    assert restored.root.model.model_characteristics.image_input == expected
    source.models["model-primary"] = source.models["model-child"]
    rebuilt = AgentReconstructor(_catalog(), instrumentation=None).reconstruct(
        restored, subagent_operator=_UnusedOperator()
    )
    assert rebuilt.executable.definition.agent.model_characteristics.image_input == expected
    children = {child.name: child for child in rebuilt.executable.definition.subagents}
    assert children["explorer"].agent.agent.model_characteristics.image_input == expected
    assert children["agent-reviewer"].agent.agent.model_characteristics.image_input == ImageInputPolicy(max_images=0)
    assert restored.model_dump_json() == encoded


def test_legacy_model_recipe_retains_canonical_bytes_and_identity():
    import hashlib
    import json

    from a13n_harness import ImageInputPolicy
    from a13n_harness_ui.composition.models import ResolvedModelRecipe
    from a13n_harness_ui.model_runtime import model_recipe_id

    legacy = {
        "model_id": "model-primary",
        "route": "openai:gpt-5",
        "authentication": {"kind": "api_key", "env": "OPENAI_API_KEY", "credential_ref": None},
        "settings": {},
        "model_configuration": {},
        "model_characteristics": {
            "capabilities": ["image_understanding"],
            "context_window_tokens": 32000,
            "proactive_context_management_threshold": 0.8,
            "compact_threshold": 0.9,
        },
    }
    encoded = json.dumps(legacy, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    recipe = ResolvedModelRecipe.model_validate_json(encoded)
    assert recipe.model_characteristics.image_input == ImageInputPolicy()
    assert recipe.model_dump(mode="json") == legacy
    assert model_recipe_id(recipe) == f"a13n-harness-ui:model-{hashlib.sha256(encoded.encode()).hexdigest()[:24]}"
    explicit = recipe.model_copy(
        update={"model_characteristics": recipe.model_characteristics.model_copy(update={"image_input": None})}
    )
    assert explicit.model_dump(mode="json")["model_characteristics"]["image_input"] is None
    assert model_recipe_id(explicit) != model_recipe_id(recipe)


@pytest.mark.parametrize(
    "guardian,enabled,route",
    [
        (True, True, "openai-responses:gpt-5"),
        (False, True, "openai-responses:gpt-5"),
        (True, False, "openai-responses:gpt-5"),
        (True, True, "openai-chat:gpt-5"),
    ],
)
async def test_guardian_credit_policy_is_captured_and_reconstructed_without_live_config(
    tmp_path, guardian, enabled, route
):
    import yaml
    from a13n_harness.tools import ToolPermissionsCapability
    from a13n_harness_ui.composition.models import ResolvedRunComposition
    from a13n_harness_ui.guardian_credits import GuardianParentCapability, GuardianReviewCapability

    path = _write_source(tmp_path)
    path.write_text(
        path.read_text()
        + yaml.safe_dump({"security": {"shell_review": {"enable": enabled, "guardian_credits": guardian}}})
    )
    model_path = tmp_path / "models" / "primary.yaml"
    model = yaml.safe_load(model_path.read_text())
    model["route"] = route
    model_path.write_text(yaml.safe_dump(model))
    source = await load_harness_ui_configuration(path)
    captured = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    restored = ResolvedRunComposition.model_validate_json(captured.model_dump_json())
    expected = guardian and enabled and route.startswith("openai-responses:")
    assert any(item.guardian_credits for item in restored.root.capabilities) is expected
    # Changing today's configuration cannot affect reconstruction of the captured option.
    path.write_text('schema_version: "1"\nsecurity:\n  shell_review: {enable: false}\n')
    reconstructed = AgentReconstructor(_catalog()).reconstruct(restored, subagent_operator=_UnusedOperator())
    caps = reconstructed.executable.definition.capabilities
    assert any(isinstance(c, GuardianParentCapability) for c in caps) is expected
    for cap in caps:
        if isinstance(cap, ToolPermissionsCapability):
            assert any(isinstance(c, GuardianReviewCapability) for c in cap.review_capabilities) is expected
            assert cap.config.on_error == "allow"
    for child in restored.root.children:
        assert any(item.guardian_credits for item in child.definition.capabilities) is expected
    legacy = captured.model_dump(mode="json")
    for cap in legacy["root"]["capabilities"]:
        cap.pop("guardian_credits", None)
    assert not any(item.guardian_credits for item in ResolvedRunComposition.model_validate(legacy).root.capabilities)


async def test_retained_markdown_model_override_disables_incompatible_guardian_linking(tmp_path):
    from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration

    path = _write_source(tmp_path)
    payload = (await load_harness_ui_configuration(path)).model_dump(mode="json")
    payload["document"]["security"]["shell_review"] = {"enable": True, "guardian_credits": True}
    primary = payload["models"]["model-primary"]
    payload["models"]["model-legacy"] = {**primary, "id": "model-legacy", "route": "openai-chat:gpt-5"}
    primary["route"] = "openai-responses:gpt-5"
    payload["subagents"]["subagent-explorer"]["model"] = "model-legacy"
    source = LoadedHarnessUiConfiguration.model_validate(payload)
    composition = AgentCompositionResolver(_catalog()).resolve_run(source, _selection())
    [parent_review] = [c for c in composition.root.capabilities if c.capability == "ToolPermissionsCapability"]
    child = next(c.definition for c in composition.root.children if c.definition.source_kind == "markdown")
    [child_review] = [c for c in child.capabilities if c.capability == "ToolPermissionsCapability"]
    assert parent_review.guardian_credits is True
    assert child_review.guardian_credits is False
    assert child_review.model == parent_review.model
    assert child_review.configuration == parent_review.configuration


async def test_nested_declared_rosters_keep_delegation_in_definitions_and_child_runs(tmp_path):
    from a13n_harness.capabilities import SubagentCapability
    from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator, _initial_child_configuration
    from a13n_harness_ui.subagent_operator import _selection as child_selection
    from a13n_harness_ui.subagent_tools import SubagentTools

    path = _write_source(tmp_path)
    reviewer = tmp_path / "agents/reviewer.yaml"
    reviewer.write_text(reviewer.read_text().replace("subagents: []", "subagents: [{markdown: subagent-explorer}]"))
    source = await load_harness_ui_configuration(path)
    resolver = AgentCompositionResolver(_catalog())
    composition = resolver.resolve_run(source, _selection())
    edge = next(item for item in composition.root.children if item.name == "agent-reviewer")
    operator = HarnessUiSubagentOperator(
        store=None,
        configurations=None,
        compositions=None,
        agent_reconstructor=None,
        environment_service=None,
    )
    reconstructor = AgentReconstructor(_catalog())
    rebuilt = reconstructor.reconstruct(composition, subagent_operator=operator)
    nested = rebuilt.executable.subagents.require("agent-reviewer").executable.definition
    assert any(isinstance(cap, SubagentCapability) for cap in nested.capabilities)

    child = resolver.resolve_run(
        source,
        child_selection(
            "child-reviewer", _initial_child_configuration(composition.model_copy(update={"root": edge.definition}))
        ),
        parent_node=composition.root,
    )
    assert child.root.children
    definition = reconstructor.reconstruct(child, subagent_operator=operator, subagent=True).executable.definition
    assert any(isinstance(cap, SubagentCapability) for cap in definition.capabilities)
    (ui_tools,) = [cap for cap in definition.capabilities if isinstance(cap, SubagentTools)]
    assert ui_tools.has_children
    assert set(ui_tools.get_toolset().tools) == {"send_parent_message"}


async def test_private_network_access_resolves_and_round_trips_captures(tmp_path: Path) -> None:
    from a13n_harness_ui.configuration.models import HarnessUiDocument

    path = _write_source(tmp_path)
    path.write_text(path.read_text() + "run_configuration: {allowed_hosts: [localhost]}\n")
    resolver = AgentCompositionResolver(_catalog())
    selection = _selection()
    source = await load_harness_ui_configuration(path)
    assert source.document.run_configuration.private_network_access == "allow_local"
    legacy = resolver.resolve_run(source, selection).model_dump(mode="json")
    assert (
        ResolvedRunComposition.model_validate(
            {**legacy, "run_configuration": {}}
        ).run_configuration.private_network_access
        == "allow_local"
    )

    assistant = tmp_path / "agents" / "assistant.yaml"
    assistant.write_text(assistant.read_text() + "\nprivate_network_access: deny\n")
    source = await load_harness_ui_configuration(path)
    agent_capture = resolver.resolve_run(source, selection)
    assert agent_capture.run_configuration.private_network_access == "deny"
    denied = ResolvedRunComposition.model_validate_json(agent_capture.model_dump_json())
    assert denied.run_configuration.private_network_access == "deny"
    thread_capture = resolver.resolve_run(source, replace(selection, private_network_access="allow_local"))
    assert thread_capture.run_configuration.private_network_access == "allow_local"

    root = HarnessUiDocument.model_validate(
        {"schema_version": "1", "run_configuration": {"private_network_access": "deny"}}
    )
    serialized = root.model_dump(mode="json", exclude_defaults=True)
    assert serialized["run_configuration"]["private_network_access"] == "deny"
    assert HarnessUiDocument.model_validate(serialized).run_configuration.private_network_access == "deny"

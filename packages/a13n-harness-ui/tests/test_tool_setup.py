from __future__ import annotations

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.configuration.models import ModelResource
from a13n_harness_ui.interactive.onboarding import SetupBack, run_setup
from a13n_harness_ui.interactive.setup import SetupWizard
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.tool_presets import tool_choices

pytestmark = pytest.mark.usefixtures("migrated_databases")


def _wizard(provider="codex", model="gpt-5.6-sol"):
    wizard = SetupWizard()
    wizard.accept("api" if provider == "api" else "subscription")
    if provider == "api":
        wizard.accept("openai-responses")
        wizard.accept("")
        wizard.accept("new")
        wizard.accept("env:TEST_KEY")
    else:
        wizard.accept(provider)
    wizard.accept(model)
    while wizard.question.key != "tools":
        wizard.accept("")
    return wizard


def test_backtracking_preserves_tools_but_model_change_resets_resource_inputs():
    wizard = _wizard("api", "gpt-5.4")
    wizard.accept("file_search,mcp_server")
    assert wizard.question.key == "file_stores"
    with pytest.raises(ValueError, match="store IDs"):
        wizard.accept("")
    wizard.accept("vs_one, vs_two")
    wizard.accept("https://mcp.example/mcp")
    wizard.accept("docs")
    wizard.back()
    wizard.back()
    wizard.back()
    wizard.back()
    assert wizard.question.key == "tools"
    assert wizard.question.default == "file_search,mcp_server"
    while wizard.question.key != "model":
        wizard.back()
    wizard.accept("gpt-5.5")
    assert not {"tools", "file_stores", "mcp_url", "mcp_id"} & wizard.values.keys()


def test_google_file_search_requires_deselecting_other_native_tools():
    model = ModelResource.model_validate(
        {
            "schema_version": "1",
            "kind": "model",
            "id": "model-google",
            "name": "Gemini",
            "route": "google:gemini-3.1-pro-preview",
            "authentication": {"kind": "api_key", "env": "TEST_KEY"},
        }
    )
    wizard = SetupWizard(add_agent=True, model_resources={model.id: model})
    wizard.values["model_source"] = model.id
    while wizard.question.key != "tools":
        wizard.index += 1
    with pytest.raises(ValueError, match="cannot combine"):
        wizard.accept("file_search,code_execution")
    wizard.accept("file_search")
    wizard.accept("fileSearchStores/test")
    wizard.accept("Search agent")
    selections = wizard.selection("/tmp")["tool_capabilities"]
    assert selections[0]["configuration"]["file_store_ids"] == ["fileSearchStores/test"]


@pytest.mark.anyio
@pytest.mark.parametrize("followup", ["agent", "back"])
async def test_add_model_handoff_publishes_resources_and_native_tools_on_new_agent(tmp_path, followup):
    path = tmp_path / "config.yaml"
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    phase = "initial"
    asked = []

    async def ask(question, selection):
        asked.append((phase, question.key))
        if question.key == "action" and "retry" in question.choices:
            pytest.fail(f"Unexpected retry during {phase}: {question}")
        if question.key == "track":
            return "api"
        if question.key == "api_provider":
            return "xai" if phase == "model" else "openai-responses"
        if question.key == "credential":
            return "env:TEST_KEY"
        if phase == "model" and question.text == "Model saved. Configure tools on a new Agent?":
            if followup == "back":
                raise SetupBack()
            return "agent"
        if phase == "model" and question.key == "tools":
            assert "x_search" in question.choices
            return "x_search,file_search,mcp_server"
        if question.key == "file_stores":
            return "collection-docs"
        if question.key == "mcp_url":
            return "https://mcp.example/mcp"
        if question.key == "mcp_id":
            return "docs"
        return question.default

    async with open_harness_ui_app(settings, configuration_path=path) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda _: None)
        baseline = {p: p.read_bytes() for p in tmp_path.rglob("*.yaml")}
        phase = "model"
        assert await run_setup(app, tmp_path, add_model=True, ask_user=ask, emit=lambda _: None)
        config = await app.current_configuration()
        model = next(model for model in config.models.values() if model.route.startswith("xai:"))
        assert all(p.read_bytes() == content for p, content in baseline.items())
        assert model.model_configuration == {}
        if followup != "agent":
            assert len(config.agents) == 1
            assert ("model", "tools") not in asked
            return
        agent = next(agent for agent in config.agents.values() if agent.model == model.id)
        assert "tool_capabilities" not in model.model_dump()
        native = {
            cap.configuration["kind"]: cap.configuration for cap in agent.capabilities if cap.capability == "NativeTool"
        }
        assert set(native) == {"x_search", "file_search", "mcp_server"}
        web = next(cap.configuration for cap in agent.capabilities if cap.capability == "web")
        assert web == {"search": {"backends": ["native", "default"]}, "scrape": {"backends": ["default"]}}
        assert native["file_search"]["file_store_ids"] == ["collection-docs"]
        assert native["mcp_server"]["url"] == "https://mcp.example/mcp"
        assert ("model", "base_url") not in asked
        assert all(p.read_bytes() == content for p, content in baseline.items())


@pytest.mark.anyio
async def test_custom_api_setup_and_existing_model_agent_publish_selected_search_and_saved_images(tmp_path):
    from a13n_harness_ui.interactive.selection import Choice

    path = tmp_path / "config.yaml"
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    asked = []

    async def ask(question, selection):
        asked.append(question.key)
        if question.key == "action" and "retry" in question.choices:
            pytest.fail(f"Unexpected retry: {question}")
        answers = {
            "track": "api",
            "api_provider": "openai-responses",
            "base_url": "https://gateway.example/v1",
            "credential": "env:TEST_KEY",
            "model": "gateway-model-alias",
            "tools": "image_generation",
        }
        if question.key == "tools":
            assert not selection.checked
        return answers.get(question.key, question.default)

    async with open_harness_ui_app(settings, configuration_path=path) as app:
        assert await run_setup(app, tmp_path, ask_user=ask, emit=lambda _: None)
        configuration = await app.current_configuration()
        model = configuration.models["model-api-key"]
        original = {file: file.read_bytes() for file in tmp_path.rglob("*.yaml")}
        wizard = SetupWizard(
            add_agent=True,
            model_choices=(Choice(model.id, model.name),),
            model_resources={model.id: model},
        )
        wizard.accept(model.id)
        assert wizard.question.key == "tools"
        assert wizard.progress == (2, 3)
        asked.clear()
        assert await run_setup(
            app, tmp_path, add_agent=True, existing_model_id=model.id, ask_user=ask, emit=lambda _: None
        )
        assert asked == ["model_source", "tools", "name"]
        configuration = await app.current_configuration()
        for agent in configuration.agents.values():
            caps = {cap.capability: cap.configuration for cap in agent.capabilities}
            assert caps["web"] == {"search": {"backends": ["default"]}, "scrape": {"backends": ["default"]}}
            assert "NativeTool" not in caps
            assert caps["native_image_generation"] == {}
        assert all(file.read_bytes() == content for file, content in original.items())


@pytest.mark.parametrize(
    "route", ["anthropic:claude-sonnet-4-5", "bedrock:anthropic.claude-sonnet-4-5", "xai:grok-4.6"]
)
def test_citation_choice_materializes_separately_from_native_tools(route):
    from a13n_harness_ui.tool_presets import selected_tool_capabilities

    assert "citations" in {choice.key for choice in tool_choices(route)}
    capabilities = selected_tool_capabilities(("citations", "code_execution"))
    assert capabilities == [
        {"capability": "Citations", "configuration": {}},
        {"capability": "NativeTool", "configuration": {"kind": "code_execution"}},
    ]
    assert selected_tool_capabilities(("code_execution",)) == capabilities[1:]

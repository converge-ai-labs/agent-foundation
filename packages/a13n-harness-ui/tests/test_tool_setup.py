from __future__ import annotations

import asyncio

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.configuration.models import ModelResource
from a13n_harness_ui.interactive.onboarding import LandingScreen, SetupBack, run_setup
from a13n_harness_ui.interactive.setup import SetupWizard
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.tool_presets import tool_choices
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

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


@pytest.mark.parametrize(
    "provider,model,expected",
    [("codex", "gpt-5.6-sol", set()), ("grok", "grok-4.6", {"citations"})],
)
def test_subscription_multiselect_defaults_and_explicit_clear(provider, model, expected):
    wizard = _wizard(provider, model)
    selector = wizard.selection_prompt()
    assert selector.multiple
    assert {selector.choices[i].value for i in selector.checked} == expected
    assert "Host web is always included" in wizard.notice()
    selector.checked.clear()
    assert selector.answer() == "none"
    wizard.accept(selector.answer())
    wizard.accept("full-control")
    assert wizard.selection("/tmp")["tool_capabilities"] == []


@pytest.mark.parametrize(
    "route,authentication,base_url,search,scrape",
    [
        ("openai-responses:gpt-5.4", "api_key", None, ["native", "default"], ["default"]),
        ("anthropic:claude-sonnet-4-6", "api_key", None, ["native", "default"], ["native", "default"]),
        ("openai-responses:gpt-5.4", "api_key", "https://gateway.example/v1", ["default"], ["default"]),
        ("openai-chat:gpt-4.1", "api_key", None, ["default"], ["default"]),
    ],
)
def test_starter_web_capability_routes_native_and_host_defaults(route, authentication, base_url, search, scrape):
    from a13n_harness_ui.tool_presets import selected_tool_capabilities, starter_web_capability

    assert starter_web_capability(route, authentication=authentication, base_url=base_url) == {
        "capability": "web",
        "configuration": {"search": {"backends": search}, "scrape": {"backends": scrape}},
    }
    for rejected in ("web_search", "web_fetch"):
        with pytest.raises(ValueError, match="Unknown model tool"):
            selected_tool_capabilities((rejected,))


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
async def test_landing_keyboard_toggle_and_clear_preserve_empty_selection():
    wizard = _wizard("api", "gpt-5.4")
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        async with LandingScreen() as screen:
            task = asyncio.create_task(screen.ask(wizard.question, wizard.selection_prompt()))
            await asyncio.sleep(0)
            # Clear recommended image generation, toggle optional code execution on/off,
            # then confirm. Space must not re-apply the recommended defaults.
            pipe.send_text(" \x1b[B  \r")
            assert await asyncio.wait_for(task, 2) == "none"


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


_API_TOOL_CHOICES = (
    ("openai-responses:gpt-4.1", "code_execution", True),
    ("openai-responses:gpt-6-astra", "code_execution", True),
    ("openai-responses:gateway-model-alias", "code_execution", True),
    ("openai-chat:gpt-4.1", None, False),
    ("anthropic:claude-sonnet-4-6", "code_execution", False),
    ("google:gemini-3.1-pro-preview", "code_execution", False),
    ("google:gemini-2.5-pro", None, False),
    ("google:gemini-3-pro-image-preview", None, False),
    ("openrouter:openai/gpt-5.4", "advisor", False),
    ("xai:grok-4.6", "x_search", False),
    ("grok:grok-4.6", None, False),
)


@pytest.mark.parametrize(
    ("endpoint", "route", "expected_tool", "image"),
    [(None, *case) for case in _API_TOOL_CHOICES]
    + [
        ("https://gateway.example/v1", *case)
        for case in _API_TOOL_CHOICES
        if case[0]
        in {
            "openai-responses:gpt-4.1",
            "anthropic:claude-sonnet-4-6",
            "google:gemini-3.1-pro-preview",
            "openrouter:openai/gpt-5.4",
        }
    ],
)
def test_api_native_choices_follow_adapter_not_endpoint_or_model_suggestion_list(route, expected_tool, image, endpoint):
    choices = tool_choices(route, authentication="api_key", base_url=endpoint)
    keys = {choice.key for choice in choices}
    assert "web_search" not in keys and "web_fetch" not in keys
    if expected_tool is None:
        assert not keys
    else:
        assert expected_tool in keys
    assert ("image_generation" in keys) is image
    if endpoint is not None:
        assert not any(choice.recommended for choice in choices)


@pytest.mark.parametrize(
    ("provider", "advanced", "mode"),
    [
        (provider, advanced, mode)
        for provider in ("codex", "grok", "openai-responses", "openai-chat", "xai")
        for advanced in (False, True)
        for mode in ("setup", "agent", "model")
        # In model-only wizards, both OpenAI transports have the same visible steps.
        if (provider, mode) != ("openai-chat", "model")
    ],
)
def test_wizard_progress_counts_only_visible_steps(mode, advanced, provider):
    wizard = SetupWizard(add_agent=mode == "agent", add_model=mode == "model", advanced=advanced)
    visited = []
    totals = []
    while wizard.question is not None:
        question = wizard.question
        current, total = wizard.progress
        assert current == len(visited) + 1
        assert current <= total
        assert wizard.notice().startswith(f"{current} / {total} · ")
        visited.append(question.key)
        totals.append(total)
        answer = question.default
        if question.key == "track":
            answer = "subscription" if provider in {"codex", "grok"} else "api"
        elif question.key == "provider":
            answer = provider
        elif question.key == "api_provider":
            answer = provider
        elif question.key == "credential":
            answer = "env:TEST_KEY"
        wizard.accept(answer)
    assert wizard.progress == (len(visited), len(visited))
    assert totals[-1] == len(visited)
    assert ("tools" in visited) is (mode != "model" and provider != "openai-chat")
    if provider == "xai":
        assert "base_url" not in visited
    for index, key in reversed(list(enumerate(visited))):
        assert wizard.back()
        assert wizard.question.key == key
        assert wizard.progress[0] == index + 1
    assert not wizard.back()


def test_resource_steps_change_progress_when_selected_and_removed():
    wizard = _wizard("api", "gpt-4.1")
    current, total = wizard.progress
    wizard.accept("file_search,mcp_server")
    assert wizard.progress == (current + 1, total + 3)
    for key, answer in [("file_stores", "vs_docs"), ("mcp_url", "https://mcp.example"), ("mcp_id", "docs")]:
        assert wizard.question.key == key
        wizard.accept(answer)
    assert wizard.question.key == "review_model"
    assert wizard.progress[0] == wizard.progress[1] - 1
    for _ in range(4):
        assert wizard.back()
    assert wizard.question.key == "tools"
    wizard.accept("none")
    assert wizard.question.key == "review_model"
    assert wizard.progress == (total - 1, total)
    wizard.accept("skip")
    assert wizard.question.key == "environment"
    assert wizard.progress == (total, total)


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

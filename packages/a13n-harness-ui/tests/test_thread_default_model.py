from __future__ import annotations

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition import resolver as composition_resolver
from a13n_harness_ui.errors import CompositionError, ThreadError
from a13n_harness_ui.model_controls import ModelControlSelection
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.surfaces import (
    NewThreadDefaults,
    RootOperationStatus,
    RunModelOverrides,
    ThreadConfigurationMutationInput,
    ThreadConfigurationPatch,
)
from pydantic_ai.models.function import FunctionModel

from .test_app import _settings
from .test_thread_collaboration import configuration, controller

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("overrides", [None, RunModelOverrides(thinking="high")])
async def test_default_model_override_patch_clear_and_restart(tmp_path, monkeypatch, overrides):
    root = configuration(tmp_path)

    async def stream(messages, info):
        yield "Completed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        thread = await app.create_thread(defaults=NewThreadDefaults(default_model_id="model-secondary"))
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Saved default", model_overrides=overrides)
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert (await app.inspect_operation_configuration(receipt.receipt_id)).agent.model_id == "model-secondary"
        # A patch to another axis retains the Model and advances the same CAS head.
        changed = await app.patch_thread_configuration(
            thread_id=thread.thread_id,
            mutation=ThreadConfigurationMutationInput(
                expected_version=1, patch=ThreadConfigurationPatch(project_id=None)
            ),
        )
        assert changed.configuration.default_model_id == "model-secondary"
        with pytest.raises(ThreadError, match="version changed"):
            await app.patch_thread_configuration(
                thread_id=thread.thread_id,
                mutation=ThreadConfigurationMutationInput(
                    expected_version=1, patch=ThreadConfigurationPatch(default_model_id=None)
                ),
            )
        # Model-created chats persist the configured creation default.
        copied = await controller(app).create_thread(
            source_thread_id=thread.thread_id,
            prompt="Copy selections",
            title=None,
            agent_id=None,
        )
        assert (await app.wait_root_operation(copied["receipt"]["receipt_id"])).status is RootOperationStatus.completed
        assert (await app.get_thread(copied["thread_id"])).thread.configuration.default_model_id == "model-secondary"
        # Patching the created Thread's default_model_id must apply to subsequent override-free sends.
        await app.patch_thread_configuration(
            thread_id=copied["thread_id"],
            mutation=ThreadConfigurationMutationInput(
                expected_version=1, patch=ThreadConfigurationPatch(default_model_id="model-primary")
            ),
        )
        follow_up = await controller(app).send_thread_message(
            source_thread_id=thread.thread_id, thread_id=copied["thread_id"], message="Use updated default"
        )
        assert (
            await app.wait_root_operation(follow_up["receipt"]["receipt_id"])
        ).status is RootOperationStatus.completed
        assert (
            await app.inspect_operation_configuration(follow_up["receipt"]["receipt_id"])
        ).agent.model_id == "model-primary"
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        assert (await app.get_thread(thread.thread_id)).thread.configuration.default_model_id == "model-secondary"
        cleared = await app.patch_thread_configuration(
            thread_id=thread.thread_id,
            mutation=ThreadConfigurationMutationInput(
                expected_version=2, patch=ThreadConfigurationPatch(default_model_id=None)
            ),
        )
        assert cleared.configuration.default_model_id is None
        inspection = await app.inspect_thread_configuration(thread.thread_id)
        assert inspection.next_model_id == "model-primary"
        assert inspection.captured.agent.model_id == "model-secondary"
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Follow Agent")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert (await app.inspect_operation_configuration(receipt.receipt_id)).agent.model_id == "model-primary"


async def test_automatic_run_uses_saved_choices_instead_of_previous_run(tmp_path, monkeypatch):
    root = configuration(tmp_path)

    async def stream(messages, info):
        yield "Completed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        source = await app.create_thread()
        target = await app.create_thread()

        async def captured_agent(receipt_id: str):
            assert (await app.wait_root_operation(receipt_id)).status is RootOperationStatus.completed
            return (await app.inspect_operation_configuration(receipt_id)).agent

        async def message():
            sent = await controller(app).send_thread_message(
                source_thread_id=source.thread_id, thread_id=target.thread_id, message="Automatic"
            )
            return await captured_agent(sent["receipt"]["receipt_id"])

        chosen = await app.submit_thread(
            thread_id=target.thread_id,
            prompt="Chosen",
            model_overrides=RunModelOverrides(model_id="model-secondary", thinking="high"),
        )
        selected = await captured_agent(chosen.receipt_id)
        assert selected.model_id == "model-secondary"
        assert (await message()).model_id == "model-primary"
        await app.patch_thread_configuration(
            thread_id=target.thread_id,
            mutation=ThreadConfigurationMutationInput(
                expected_version=1,
                patch=ThreadConfigurationPatch(
                    default_model_id="model-secondary", model_controls=ModelControlSelection(thinking="low")
                ),
            ),
        )
        assert (await message()).thinking_summary == "Low"
        # A one-shot override for another model does not alter the stored choice.
        other = await app.submit_thread(
            thread_id=target.thread_id, prompt="One shot", model_overrides=RunModelOverrides(model_id="model-primary")
        )
        assert (await captured_agent(other.receipt_id)).model_id == "model-primary"
        reset = await app.submit_thread(thread_id=target.thread_id, prompt="Reset", model_overrides=RunModelOverrides())
        assert (await captured_agent(reset.receipt_id)).thinking_summary == "Low"
        assert (await message()).model_id == "model-secondary"


async def test_historical_codex_mode_does_not_carry_to_the_same_model_on_api(tmp_path, monkeypatch):
    root = configuration(tmp_path)
    model = tmp_path / "models/secondary.yaml"
    api_source = model.read_text().replace("openai:gpt-5", "openai-responses:gpt-5.6-sol")
    model.write_text(
        api_source.replace("openai-responses:", "openai-codex:")
        .replace("{kind: api_key, env: PRIVATE_MODEL_KEY}", "{kind: codex_subscription}")
        .replace("model_configuration: {base_url: 'https://private.test'}\n", "")
    )

    async def stream(messages, info):
        yield "Completed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        thread = await app.create_thread()

        async def run(prompt, overrides=None):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, model_overrides=overrides)
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            return (await app.inspect_operation_configuration(receipt.receipt_id)).agent

        with monkeypatch.context() as legacy:
            # Reproduce a pre-upgrade capture with an unsanitized selection.
            legacy.setattr(composition_resolver, "normalize_codex_model_overrides", lambda model, overrides: overrides)
            previous = await run(
                "Codex", RunModelOverrides(model_id="model-secondary", reasoning_mode="pro", thinking="low", fast=False)
            )
        assert previous.model_id == "model-secondary"
        assert previous.reasoning_mode == "default"

        model.write_text(api_source)
        await app.reload_configuration()
        fresh = await run("Use current settings")
        assert fresh.model_id == "model-primary"
        assert fresh.reasoning_mode == "default"
        explicit = await run("Use API Pro", RunModelOverrides(model_id="model-secondary", reasoning_mode="pro"))
        assert explicit.reasoning_mode == "pro"


async def test_follow_agent_model_change_exposes_incompatible_saved_controls_and_can_clear_them(tmp_path, monkeypatch):
    root = configuration(tmp_path)
    agent = tmp_path / "agents/assistant.yaml"
    primary = tmp_path / "models/primary.yaml"
    secondary = tmp_path / "models/secondary.yaml"
    primary.write_text(primary.read_text().replace("openai:gpt-5", "openai-responses:gpt-5.6-sol"))
    secondary.write_text(
        secondary.read_text()
        .replace("openai:gpt-5", "openai-codex:gpt-5.6-sol")
        .replace("{kind: api_key, env: PRIVATE_MODEL_KEY}", "{kind: codex_subscription}")
        .replace("model_configuration: {base_url: 'https://private.test'}\n", "")
    )

    async def stream(messages, info):
        yield "Completed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        saved = ModelControlSelection(reasoning_mode="pro")
        thread = await app.create_thread(defaults=NewThreadDefaults(model_controls=saved))
        assert thread.configuration.default_model_id is None
        previous = await app.submit_thread(thread_id=thread.thread_id, prompt="Use saved Pro")
        assert (await app.wait_root_operation(previous.receipt_id)).status is RootOperationStatus.completed
        capture = await app.inspect_operation_configuration(previous.receipt_id)
        assert capture.agent.reasoning_mode == "pro"

        agent.write_text(agent.read_text().replace("model: model-primary", "model: model-secondary"))
        await app.reload_configuration()
        inspection = await app.inspect_thread_configuration(thread.thread_id)
        assert inspection.next_model_id == "model-secondary"
        assert "unavailable for Codex" in inspection.next_model_controls_error
        assert inspection.next_run.configuration.model_controls == saved
        assert inspection.captured == capture
        with pytest.raises(CompositionError, match="unavailable for Codex") as rejected:
            await app.submit_thread(thread_id=thread.thread_id, prompt="Incompatible")
        assert rejected.value.code == "thread_model_controls_invalid"
        assert await app.active_root_operation(thread.thread_id) is None

        cleared = await app.patch_thread_configuration(
            thread_id=thread.thread_id,
            mutation=ThreadConfigurationMutationInput(
                expected_version=1, patch=ThreadConfigurationPatch(model_controls=ModelControlSelection())
            ),
        )
        assert cleared.configuration.model_controls.is_empty()
        assert (await app.inspect_thread_configuration(thread.thread_id)).next_model_controls_error is None
        next_run = await app.submit_thread(thread_id=thread.thread_id, prompt="Follow updated Agent")
        assert (await app.wait_root_operation(next_run.receipt_id)).status is RootOperationStatus.completed
        assert (await app.inspect_operation_configuration(next_run.receipt_id)).agent.model_id == "model-secondary"


async def test_missing_default_model_rejects_creation_and_patch_without_fallback(tmp_path):
    root = configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root) as app:
        with pytest.raises(ThreadError, match="Model"):
            await app.create_thread(defaults=NewThreadDefaults(default_model_id="model-missing"))
        assert (await app.list_threads()).total == 0
        thread = await app.create_thread()
        with pytest.raises(ThreadError, match="Model"):
            await app.patch_thread_configuration(
                thread_id=thread.thread_id,
                mutation=ThreadConfigurationMutationInput(
                    expected_version=1, patch=ThreadConfigurationPatch(default_model_id="model-missing")
                ),
            )
        saved = (await app.get_thread(thread.thread_id)).thread.configuration
        assert saved.version == 1 and saved.default_model_id is None

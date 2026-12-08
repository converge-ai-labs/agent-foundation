from __future__ import annotations

import asyncio
import sys

import pytest
from a13n_harness import (
    PluginError,
    RunBindings,
)
from a13n_harness.plugin_factories import (
    HarnessPluginFactoryContext,
    build_harness_plugin_factory_catalog,
    discover_harness_plugin_factory_references,
)
from a13n_harness.plugins import PluginSource

from a13n_plugin_examples.demo_harness import (
    PLUGIN_KEY,
    build_direct_demo_agent,
    build_entrypoint_demo_agent,
    run_harness_code_demo,
    run_harness_entrypoint_demo,
)
from a13n_plugin_examples.records import RunObservation

PLUGIN_MODULE = "a13n_plugin_examples.harness"


def test_harness_entrypoint_metadata_is_lazy_and_selection_is_explicit() -> None:
    assert PLUGIN_MODULE not in sys.modules

    references = discover_harness_plugin_factory_references()
    assert PLUGIN_KEY in {reference.plugin_key for reference in references}
    assert PLUGIN_MODULE not in sys.modules

    catalog = build_harness_plugin_factory_catalog(plugin_keys=(PLUGIN_KEY,))
    assert PLUGIN_MODULE in sys.modules
    registration = catalog.registrations[0]
    assert registration.plugin_key == PLUGIN_KEY
    assert registration.import_target == ("a13n_plugin_examples.harness:RunRecorderPluginFactory")

    plugin = catalog.create_plugin(
        HarnessPluginFactoryContext(
            plugin_key=PLUGIN_KEY,
            plugin_id="recorder-selected",
            configuration={"record_usage": True},
            extensions={"example": {"test": True}},
        )
    )
    from a13n_plugin_examples.harness import RunRecorderPlugin

    assert isinstance(plugin, RunRecorderPlugin)
    assert plugin.plugin_id == "recorder-selected"
    assert plugin.observations == ()


def test_harness_explicit_concrete_plugin_needs_no_metadata_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "importlib.metadata.entry_points",
        lambda *, group: (_ for _ in ()).throw(AssertionError("code mode must not scan metadata")),
    )
    observations: list[RunObservation] = []

    executable = build_direct_demo_agent(observations)

    assert executable.definition.plugins[0].plugin_id == "recorder-code"


@pytest.mark.parametrize("record_usage", [1, "true"])
def test_harness_plugin_factory_rejects_invalid_configuration(record_usage: str | int) -> None:
    catalog = build_harness_plugin_factory_catalog(plugin_keys=(PLUGIN_KEY,))

    with pytest.raises(PluginError) as exc_info:
        catalog.create_plugin(
            HarnessPluginFactoryContext(
                plugin_key=PLUGIN_KEY,
                plugin_id="recorder-invalid",
                configuration={"record_usage": record_usage},
                extensions={},
            )
        )

    assert exc_info.value.code == "plugin_factory_failed"
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True


def test_harness_definition_keeps_the_explicit_plugin_source() -> None:
    executable = build_entrypoint_demo_agent()

    (source,) = executable.definition.plugins
    assert isinstance(source, PluginSource)
    assert source.plugin_id == "recorder-entrypoint"


def test_harness_entrypoint_demo_runs_factory_plugin() -> None:
    result = asyncio.run(run_harness_entrypoint_demo())

    assert result.selection_mode == "entrypoint"
    assert result.plugin_id == "recorder-entrypoint"
    assert result.output == "offline model response"
    assert result.observation.status == "completed"
    assert result.observation.run_id == result.run_id
    assert result.observation.model_requests > 0


def test_harness_code_demo_runs_concrete_plugin() -> None:
    result = asyncio.run(run_harness_code_demo())

    assert result.selection_mode == "code"
    assert result.plugin_id == "recorder-code"
    assert result.output == "offline model response"
    assert result.observation.status == "completed"
    assert result.observation.run_id == result.run_id
    assert result.observation.model_requests > 0


def test_harness_plugin_creates_isolated_state_for_concurrent_runs() -> None:
    observations: list[RunObservation] = []
    executable = build_direct_demo_agent(observations)

    async def run_both() -> tuple[str, str]:
        first, second = await asyncio.gather(
            executable.run("first", bindings=RunBindings.embedded()),
            executable.run("second", bindings=RunBindings.embedded()),
        )
        return first.run_id, second.run_id

    run_ids = asyncio.run(run_both())

    assert run_ids[0] != run_ids[1]
    assert {observation.run_id for observation in observations} == set(run_ids)
    assert all(observation.status == "completed" for observation in observations)

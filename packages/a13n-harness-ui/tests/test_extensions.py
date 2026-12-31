from __future__ import annotations

import importlib.metadata
from dataclasses import dataclass
from typing import Annotated

import pytest
from a13n_harness.capabilities import WebCapability
from a13n_harness.plugin_factories import HarnessPluginFactory
from a13n_harness_ui.errors import CompositionError
from a13n_harness_ui.extensions import HarnessUiExtensionCatalog
from a13n_harness_ui.extensions import catalog as catalog_module
from pydantic import Field
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.settings import ModelSettings


@dataclass
class _ProviderSettingsCapability(AbstractCapability):
    settings: ModelSettings
    count: int = 1


@dataclass
class _AliasedSettingsCapability(AbstractCapability):
    settings: Annotated[ModelSettings, Field(alias="request_settings")]


def _settings_catalog() -> HarnessUiExtensionCatalog:
    return HarnessUiExtensionCatalog(
        host_capabilities={
            "_ProviderSettingsCapability": _ProviderSettingsCapability,
            "_AliasedSettingsCapability": _AliasedSettingsCapability,
        }
    )


class _PluginFactory(HarnessPluginFactory):
    @classmethod
    def plugin_key(cls) -> str:
        return "vendor.duplicate"

    def validate_configuration(self, configuration):  # type: ignore[no-untyped-def]
        raise AssertionError("ambiguous factory must not be selected")

    def create_plugin(self, context):  # type: ignore[no-untyped-def]
        raise AssertionError("ambiguous factory must not be selected")


def test_catalog_marks_builtin_and_host_collision_ambiguous() -> None:
    catalog = HarnessUiExtensionCatalog(host_capabilities={"web": WebCapability})

    references = [item for item in catalog.references if item.kind == "capability" and item.key == "web"]

    assert len(references) == 2
    assert all(item.configurable is False for item in references)
    with pytest.raises(CompositionError) as error:
        catalog.capabilities((("web", {}),))
    assert error.value.code == "extension_catalog_ambiguous"


def test_catalog_marks_host_to_host_factory_collision_ambiguous() -> None:
    catalog = HarnessUiExtensionCatalog(host_plugin_factories=(_PluginFactory(), _PluginFactory()))

    references = [
        item for item in catalog.references if item.kind == "harness_plugin" and item.key == "vendor.duplicate"
    ]

    assert len(references) == 2
    assert all(item.configurable is False for item in references)
    with pytest.raises(CompositionError) as error:
        catalog.plugin_catalog(("vendor.duplicate",))
    assert error.value.code == "extension_catalog_ambiguous"


def test_catalog_refresh_failure_retains_previous_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = HarnessUiExtensionCatalog()
    previous = catalog.references
    entry = importlib.metadata.EntryPoint(
        name="vendor.new",
        value="vendor.module:NewCapability",
        group="a13n_harness_ui.capabilities",
    )
    monkeypatch.setattr(
        catalog_module,
        "_capability_entry_points",
        lambda: {"vendor.new": (entry,)},
    )

    def fail_extension_discovery():  # type: ignore[no-untyped-def]
        raise RuntimeError("metadata unavailable")

    monkeypatch.setattr(
        catalog_module,
        "discover_environment_run_extension_factory_references",
        fail_extension_discovery,
    )

    with pytest.raises(RuntimeError, match="metadata unavailable"):
        catalog.refresh()

    assert catalog.references == previous
    with pytest.raises(CompositionError) as error:
        catalog.capabilities((("vendor.new", {}),))
    assert error.value.code == "capability_catalog_invalid"


def test_catalog_projection_returns_detached_models() -> None:
    catalog = HarnessUiExtensionCatalog()

    first = catalog.references
    second = catalog.references

    assert first == second
    assert first is not second
    assert all(left is not right for left, right in zip(first, second, strict=True))


def test_catalog_uses_actual_native_constructor_names_not_validation_aliases() -> None:
    settings = {"openai_store": False, "temperature": 0.5}
    capability = (
        _settings_catalog().capabilities((("_AliasedSettingsCapability", {"settings": settings}),))[0].capability
    )
    assert isinstance(capability, _AliasedSettingsCapability)
    assert capability.settings == settings


@pytest.mark.parametrize("explicit", [False, True])
def test_native_tool_specs_materialize_typed_composable_tools(explicit: bool) -> None:
    from a13n_harness.capabilities import NativeWebSearchOptions
    from a13n_harness_ui.configuration.models import AgentResource
    from pydantic_ai import PydanticAIDeprecationWarning
    from pydantic_ai.capabilities import NativeTool
    from pydantic_ai.native_tools import ImageGenerationTool, WebSearchTool

    tools = [{"kind": "web_search", "external_web_access": False}, {"kind": "image_generation", "quality": "low"}]
    agent = AgentResource.model_validate(
        {
            "schema_version": "1",
            "kind": "agent",
            "id": "agent-native",
            "name": "Native",
            "capabilities": [
                {"capability": "NativeTool", "configuration": {"tool": tool} if explicit else tool} for tool in tools
            ]
            + [{"capability": "web", "configuration": {"search": {"mode": "off"}}}],
        }
    )
    with pytest.warns(PydanticAIDeprecationWarning, match=r"^`ImageGenerationTool` field `quality` is deprecated"):
        selected = HarnessUiExtensionCatalog().capabilities(
            tuple((item.capability, item.configuration) for item in agent.capabilities)
        )
    images, web = (item.capability for item in selected)
    assert isinstance(images, NativeTool) and isinstance(images.tool, ImageGenerationTool)
    assert images.tool.quality == "low"
    assert isinstance(web, WebCapability)
    assert web.configuration.search.backends == ("native",)
    assert web.configuration.search.native == NativeWebSearchOptions(external_web_access=False)
    assert any(isinstance(tool, WebSearchTool) and tool.external_web_access is False for tool in web.get_native_tools())


def test_web_catalog_preserves_native_provider_settings() -> None:
    settings = {"openrouter": {"engine": "exa", "max_results": 5}}
    capability = (
        HarnessUiExtensionCatalog()
        .capabilities((("web", {"search": {"mode": "auto", "provider_settings": settings}}),))[0]
        .capability
    )
    assert isinstance(capability, WebCapability)
    assert capability.get_native_tools()[0].provider_settings == settings

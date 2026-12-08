from __future__ import annotations

import importlib
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from a13n_harness import (
    AbstractHarnessPlugin,
    HarnessBuilder,
    PluginError,
)
from a13n_harness.plugin_factories import (
    HARNESS_PLUGIN_ENTRY_POINT_GROUP,
    HarnessPluginFactory,
    HarnessPluginFactoryContext,
    build_harness_plugin_factory_catalog,
    discover_harness_plugin_factory_references,
)
from pydantic import BaseModel, ConfigDict, Field, JsonValue, RootModel, field_validator
from pydantic_ai.agent.spec import AgentSpec


class _Configuration(RootModel[dict[str, JsonValue]]):
    pass


class _HarnessPlugin(AbstractHarnessPlugin):
    def __init__(self, plugin_id: str, name: str) -> None:
        self._plugin_id = plugin_id
        self.name = name

    @property
    def plugin_id(self) -> str:
        return self._plugin_id


class _Factory(HarnessPluginFactory):
    calls: ClassVar[list[dict[str, Any]]] = []

    @classmethod
    def plugin_key(cls) -> str:
        return "test.plugin"

    def validate_configuration(self, configuration):
        return _Configuration(dict(configuration))

    def create_plugin(self, context: HarnessPluginFactoryContext):
        detached = dict(context.configuration)
        self.calls.append(detached)
        return _HarnessPlugin(context.plugin_id, str(detached.get("name", "default")))


class _OtherFactory(_Factory):
    @classmethod
    def plugin_key(cls) -> str:
        return "test.other"


class _MismatchedFactory(_Factory):
    @classmethod
    def plugin_key(cls) -> str:
        return "wrong.key"


class _InvalidResultFactory(_Factory):
    def create_plugin(self, context: HarnessPluginFactoryContext):
        del context
        return object()


class _MismatchedResultFactory(_Factory):
    def create_plugin(self, context: HarnessPluginFactoryContext):
        return _HarnessPlugin(f"{context.plugin_id}.wrong", "wrong")


class _FailingFactory(_Factory):
    def create_plugin(self, context: HarnessPluginFactoryContext):
        del context
        raise RuntimeError("secret factory detail")


class _RequiresArgumentFactory(_Factory):
    def __init__(self, required: str) -> None:
        self.required = required


def _build_context(
    configuration: dict[str, Any],
    *,
    plugin_id: str = "test-plugin-1",
    extensions: dict[str, Any] | None = None,
) -> HarnessPluginFactoryContext:
    return HarnessPluginFactoryContext(
        plugin_key="test.plugin",
        plugin_id=plugin_id,
        configuration=configuration,
        extensions=extensions or {},
    )


class _FailingDistribution:
    @property
    def metadata(self) -> dict[str, str]:
        raise OSError("/private/install/path/METADATA: secret")

    @property
    def version(self) -> str:
        return "1.2.3"


class _FakeEntryPoint:
    def __init__(
        self,
        name: str,
        target: object,
        *,
        value: str | None = None,
        distribution: str = "test-harness-plugin",
        version: str = "1.2.3",
    ) -> None:
        self.name = name
        self.value = value or f"test_harness:{getattr(target, '__name__', 'target')}"
        self.dist = SimpleNamespace(metadata={"Name": distribution}, version=version)
        self._target = target
        self.load_count = 0

    def load(self) -> object:
        self.load_count += 1
        if isinstance(self._target, BaseException):
            raise self._target
        return self._target


def test_discovery_reads_metadata_without_importing_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _FakeEntryPoint("test.plugin", _Factory)
    second = _FakeEntryPoint("test.other", _OtherFactory, distribution="other-plugin", version="2.0")
    monkeypatch.setattr(
        "importlib.metadata.entry_points",
        lambda *, group: (second, first),
    )

    references = discover_harness_plugin_factory_references()

    assert [reference.plugin_key for reference in references] == ["test.other", "test.plugin"]
    assert references[1].distribution_name == "test-harness-plugin"
    assert references[1].distribution_version == "1.2.3"
    assert first.load_count == second.load_count == 0


def test_new_catalog_finds_completed_distribution_added_to_import_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    plugin_key = "test.runtime-added"
    module_name = "runtime_added_harness_plugin"
    plugin_root = tmp_path / "plugins"
    plugin_root.mkdir()
    importlib.invalidate_caches()

    assert plugin_key not in {reference.plugin_key for reference in discover_harness_plugin_factory_references()}
    existing_catalog = build_harness_plugin_factory_catalog()

    package = plugin_root / module_name
    package.mkdir()
    (package / "__init__.py").write_text(
        f'''from a13n_harness import AbstractHarnessPlugin
from a13n_harness.plugin_factories import HarnessPluginFactory
from pydantic import RootModel


class Configuration(RootModel[dict[str, object]]):
    pass


class RuntimeAddedPlugin(AbstractHarnessPlugin):
    def __init__(self, plugin_id: str) -> None:
        self._plugin_id = plugin_id

    @property
    def plugin_id(self) -> str:
        return self._plugin_id


class RuntimeAddedFactory(HarnessPluginFactory):
    @classmethod
    def plugin_key(cls) -> str:
        return "{plugin_key}"

    def validate_configuration(self, configuration):
        return Configuration(dict(configuration))

    def create_plugin(self, context):
        return RuntimeAddedPlugin(context.plugin_id)
''',
        encoding="utf-8",
    )
    dist_info = plugin_root / "runtime_added_harness_plugin-1.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: runtime-added-harness-plugin\nVersion: 1.0\n",
        encoding="utf-8",
    )
    (dist_info / "entry_points.txt").write_text(
        f"[{HARNESS_PLUGIN_ENTRY_POINT_GROUP}]\n{plugin_key} = {module_name}:RuntimeAddedFactory\n",
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(plugin_root))
    importlib.invalidate_caches()

    references = discover_harness_plugin_factory_references()
    catalog = build_harness_plugin_factory_catalog(plugin_keys=(plugin_key,))
    plugin = catalog.create_plugin(
        HarnessPluginFactoryContext(
            plugin_key=plugin_key,
            plugin_id="runtime-added-1",
            configuration={},
            extensions={},
        )
    )
    source = catalog.plugin_source(
        HarnessPluginFactoryContext(
            plugin_key=plugin_key,
            plugin_id="runtime-added-2",
            configuration=catalog.validate_configuration(plugin_key, {}),
            extensions={},
        )
    )
    executable = HarnessBuilder().build(AgentSpec(model="test"), output_type=str, plugins=(source,))

    assert plugin_key not in existing_catalog
    assert plugin_key in {reference.plugin_key for reference in references}
    assert plugin.plugin_id == "runtime-added-1"
    assert type(plugin).__module__ == module_name
    assert [item.plugin_id for item in executable._plugins] == ["runtime-added-2"]
    sys.modules.pop(module_name, None)


def test_discovery_sanitizes_metadata_enumeration_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_scan(*args: object, **kwargs: object) -> tuple[()]:
        del args, kwargs
        raise OSError("/private/install/path: secret")

    monkeypatch.setattr("importlib.metadata.entry_points", fail_scan)

    with pytest.raises(PluginError) as exc_info:
        discover_harness_plugin_factory_references()

    assert exc_info.value.code == "plugin_factory_load_failed"
    assert exc_info.value.details == {}
    assert "secret" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__suppress_context__ is True
    assert "secret" not in "".join(traceback.format_exception(exc_info.value))
    assert "/private/install/path" not in "".join(traceback.format_exception(exc_info.value))


def test_empty_and_explicit_selections_skip_metadata_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    def reject_scan(*, group) -> tuple[()]:
        raise AssertionError("must not scan installed metadata")

    monkeypatch.setattr("importlib.metadata.entry_points", reject_scan)

    assert len(build_harness_plugin_factory_catalog()) == 0
    catalog = build_harness_plugin_factory_catalog(explicit_factories=(_Factory(),))
    assert isinstance(catalog["test.plugin"], _Factory)
    assert catalog.registrations[0].import_target is None


def test_catalog_loads_only_selected_target_and_records_provenance(monkeypatch: pytest.MonkeyPatch) -> None:
    selected = _FakeEntryPoint("test.plugin", _Factory)
    unselected = _FakeEntryPoint("test.other", RuntimeError("must not load"))
    monkeypatch.setattr(
        "importlib.metadata.entry_points",
        lambda *, group: (unselected, selected),
    )

    catalog = build_harness_plugin_factory_catalog(plugin_keys=("test.plugin",))

    assert list(catalog) == ["test.plugin"]
    assert isinstance(catalog.require("test.plugin"), _Factory)
    assert selected.load_count == 1
    assert unselected.load_count == 0
    registration = catalog.registrations[0]
    assert registration.plugin_key == "test.plugin"
    assert registration.distribution_name == "test-harness-plugin"
    assert registration.distribution_version == "1.2.3"
    assert registration.import_target == selected.value


def test_catalog_rejects_missing_and_duplicate_selection_without_importing(monkeypatch: pytest.MonkeyPatch) -> None:
    for selected, entries, explicit, code in (
        (("missing.plugin",), (), (), "plugin_factory_missing"),
        (("test.plugin", "missing.plugin"), (_FakeEntryPoint("test.plugin", _Factory),), (), "plugin_factory_missing"),
        (
            ("test.plugin",),
            (_FakeEntryPoint("test.plugin", _Factory), _FakeEntryPoint("test.plugin", _Factory)),
            (),
            "plugin_factory_duplicate",
        ),
        (("test.plugin", "test.plugin"), (), (), "plugin_factory_duplicate"),
        (("test.plugin",), (_FakeEntryPoint("test.plugin", _Factory),), (_Factory(),), "plugin_factory_duplicate"),
    ):
        monkeypatch.setattr("importlib.metadata.entry_points", lambda *, group, entries=entries: entries)
        with pytest.raises(PluginError) as exc_info:
            build_harness_plugin_factory_catalog(plugin_keys=selected, explicit_factories=explicit)
        assert exc_info.value.code == code
        assert all(ep.load_count == 0 for ep in entries)

    catalog = build_harness_plugin_factory_catalog(explicit_factories=(_Factory(),))
    with pytest.raises(PluginError) as missing_exc:
        catalog.require("missing.plugin")
    assert missing_exc.value.code == "plugin_factory_missing"


def test_catalog_rejects_invalid_factory_targets_and_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for target, code in (
        (object(), "plugin_factory_target_invalid"),
        (object, "plugin_factory_target_invalid"),
        (_RequiresArgumentFactory, "plugin_factory_load_failed"),
        (_MismatchedFactory, "plugin_factory_key_invalid"),
    ):
        entry_point = _FakeEntryPoint("test.plugin", target)
        monkeypatch.setattr("importlib.metadata.entry_points", lambda *, group, ep=entry_point: (ep,))
        with pytest.raises(PluginError) as exc_info:
            build_harness_plugin_factory_catalog(plugin_keys=("test.plugin",))
        assert exc_info.value.code == code

    with pytest.raises(PluginError) as explicit_exc:
        build_harness_plugin_factory_catalog(explicit_factories=(object(),))  # type: ignore[arg-type]
    assert explicit_exc.value.code == "plugin_factory_target_invalid"

    for plugin_key in ("", " padded", "x" * 201):
        with pytest.raises(PluginError) as key_exc:
            build_harness_plugin_factory_catalog(plugin_keys=(plugin_key,))
        assert key_exc.value.code == "plugin_factory_key_invalid"


def test_catalog_sanitizes_metadata_load_and_factory_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    dist_ep = _FakeEntryPoint("test.plugin", _Factory)
    dist_ep.dist = _FailingDistribution()
    monkeypatch.setattr("importlib.metadata.entry_points", lambda *, group: (dist_ep,))
    with pytest.raises(PluginError) as dist_exc:
        build_harness_plugin_factory_catalog(plugin_keys=("test.plugin",))
    assert dist_exc.value.code == "plugin_factory_load_failed"
    assert dist_exc.value.details == {"plugin_key": "test.plugin"}
    assert "secret" not in str(dist_exc.value)
    assert "private" not in str(dist_exc.value.details)
    assert dist_ep.load_count == 0
    assert dist_exc.value.__cause__ is None and dist_exc.value.__suppress_context__ is True

    load_ep = _FakeEntryPoint(
        "test.plugin",
        RuntimeError("secret installation path"),
        value="private.module:factory",
    )
    monkeypatch.setattr("importlib.metadata.entry_points", lambda *, group: (load_ep,))
    with pytest.raises(PluginError) as load_exc:
        build_harness_plugin_factory_catalog(plugin_keys=("test.plugin",))
    assert load_exc.value.code == "plugin_factory_load_failed"
    assert "secret" not in str(load_exc.value)
    assert "private.module" not in str(load_exc.value.details)
    assert load_exc.value.__cause__ is None and load_exc.value.__suppress_context__ is True
    load_tb = "".join(traceback.format_exception(load_exc.value))
    assert "secret installation path" not in load_tb
    assert "private.module" not in load_tb

    catalog = build_harness_plugin_factory_catalog(explicit_factories=(_FailingFactory(),))
    context = _build_context({"token": "do-not-render"})
    with pytest.raises(PluginError) as factory_exc:
        catalog.create_plugin(context)
    assert factory_exc.value.code == "plugin_factory_failed"
    assert "secret" not in str(factory_exc.value)
    assert "token" not in str(factory_exc.value)
    assert factory_exc.value.__cause__ is None and factory_exc.value.__suppress_context__ is True
    factory_tb = "".join(traceback.format_exception(factory_exc.value))
    assert "secret factory detail" not in factory_tb
    assert "do-not-render" not in factory_tb


def test_catalog_validates_factory_configuration_and_plugin() -> None:
    _Factory.calls.clear()
    catalog = build_harness_plugin_factory_catalog(explicit_factories=(_Factory(),))
    configuration = {"name": "first", "nested": {"values": [1]}}

    context = _build_context(configuration, extensions={"foundation": {"region": "test"}})
    plugin = catalog.create_plugin(context)
    configuration["nested"]["values"].append(2)

    assert isinstance(plugin, _HarnessPlugin)
    assert plugin.plugin_id == "test-plugin-1"
    assert plugin.name == "first"
    assert _Factory.calls == [{"name": "first", "nested": {"values": [1]}}]
    assert context.extensions == {"foundation": {"region": "test"}}


def test_catalog_rejects_invalid_factory_context_and_results() -> None:
    catalog = build_harness_plugin_factory_catalog(explicit_factories=(_Factory(),))
    for configuration in ({"value": object()}, {"value": float("nan")}):
        with pytest.raises(PluginError) as ctx_exc:
            catalog.create_plugin(_build_context(configuration))
        assert ctx_exc.value.code == "plugin_factory_context_invalid"

    invalid_catalog = build_harness_plugin_factory_catalog(explicit_factories=(_InvalidResultFactory(),))
    with pytest.raises(PluginError) as result_exc:
        invalid_catalog.create_plugin(_build_context({}))
    assert result_exc.value.code == "plugin_factory_result_invalid"

    mismatch_catalog = build_harness_plugin_factory_catalog(explicit_factories=(_MismatchedResultFactory(),))
    with pytest.raises(PluginError) as id_exc:
        mismatch_catalog.create_plugin(_build_context({}, plugin_id="expected-1"))
    assert id_exc.value.code == "plugin_factory_result_invalid"
    assert id_exc.value.details == {"plugin_key": "test.plugin", "plugin_id": "expected-1"}


class _DeclaredConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    count: int = Field(default=1, ge=1)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("secret validation detail")
        return value.strip()


class _DeclaredFactory(HarnessPluginFactory):
    configuration_model = _DeclaredConfiguration

    @classmethod
    def plugin_key(cls) -> str:
        return "test.declared"

    def create_plugin(self, context):
        return _HarnessPlugin(context.plugin_id, str(context.configuration["name"]))


def test_declared_and_legacy_factory_configuration_validation() -> None:
    catalog = build_harness_plugin_factory_catalog(explicit_factories=[_DeclaredFactory(), _Factory()])
    assert catalog.validate_configuration("test.declared", {"name": "  recorder  "}) == {
        "name": "recorder",
        "count": 1,
    }
    assert _DeclaredFactory().configuration_model.model_json_schema()["properties"]["count"]["minimum"] == 1
    assert catalog["test.plugin"].configuration_model is None
    assert catalog.validate_configuration("test.plugin", {"name": "legacy"}) == {"name": "legacy"}

    for configuration in ({}, {"name": " "}, {"name": "valid", "count": 0}, {"name": "valid", "token": "secret"}):
        with pytest.raises(PluginError) as caught:
            catalog.validate_configuration("test.declared", configuration)
        assert caught.value.code == "plugin_factory_configuration_invalid"
        assert caught.value.details == {"plugin_key": "test.declared"}
        assert "secret" not in "".join(traceback.format_exception(caught.value))


def test_catalog_sources_create_fresh_detached_instances_only_when_selected() -> None:
    from a13n_harness import AgentDefinition

    _Factory.calls.clear()
    catalog = build_harness_plugin_factory_catalog(explicit_factories=(_Factory(),))
    context = _build_context({"name": "original", "nested": {"value": "original"}})
    source = catalog.plugin_source(context)
    disabled = catalog.plugin_source(
        HarnessPluginFactoryContext(plugin_key="not.installed", plugin_id="disabled", configuration={}, extensions={}),
        enabled=False,
    )
    assert _Factory.calls == []
    nested = context.configuration["nested"]
    assert isinstance(nested, dict)
    nested["value"] = "changed"
    definition = AgentDefinition(agent=AgentSpec(model="test"), output_type=str, plugins=(source, disabled))
    builder = HarnessBuilder()
    first, second = builder.build(definition), builder.build(definition)
    assert _Factory.calls == [
        {"name": "original", "nested": {"value": "original"}},
        {"name": "original", "nested": {"value": "original"}},
    ]
    assert first._plugins[0] is not second._plugins[0]
    assert first.plugin_activation.disabled_ids == frozenset({"disabled"})


def test_catalog_source_preserves_host_accepted_configuration_without_normalizing_twice() -> None:
    class AliasedConfiguration(BaseModel):
        value: str = Field(validation_alias="authored_value")

    class AliasedFactory(_Factory):
        configuration_model = AliasedConfiguration
        validate_configuration = HarnessPluginFactory.validate_configuration

    _Factory.calls.clear()
    catalog = build_harness_plugin_factory_catalog(explicit_factories=(AliasedFactory(),))
    accepted = catalog.validate_configuration("test.plugin", {"authored_value": "accepted"})
    assert accepted == {"value": "accepted"}
    source = catalog.plugin_source(_build_context(dict(accepted)))
    assert _Factory.calls == []
    HarnessBuilder().build(AgentSpec(model="test"), output_type=str, plugins=(source,))
    assert _Factory.calls == [{"value": "accepted"}]


def test_source_validation_rejects_duplicate_ids_before_factory_invocation() -> None:
    catalog = build_harness_plugin_factory_catalog(explicit_factories=(_Factory(),))
    _Factory.calls.clear()
    source = catalog.plugin_source(_build_context({}), enabled=False)
    conflicting = catalog.plugin_source(_build_context({}))
    with pytest.raises(PluginError) as caught:
        HarnessBuilder().build(AgentSpec(model="test"), output_type=str, plugins=(source, conflicting))
    assert caught.value.code == "plugin_id_duplicate"
    assert _Factory.calls == []


def test_plugin_invocation_receives_fresh_json_without_recapturing_context(monkeypatch) -> None:
    class MutatingFactory(_Factory):
        def create_plugin(self, context):
            for mapping in (context.configuration, context.extensions):
                assert isinstance(mapping, dict)
                nested = mapping["original"]
                assert nested == {"value": [1]}
                nested["value"].append(2)
            return _HarnessPlugin(context.plugin_id, "test")

    authored = {"original": {"value": [1]}}
    context = _build_context(authored, extensions=authored)
    authored["original"]["value"].append(3)

    def unexpected_capture(*args):
        pytest.fail("a validated factory context must not be recaptured")

    monkeypatch.setattr("a13n_harness.plugin_factories.capture_json_object", unexpected_capture)
    catalog = build_harness_plugin_factory_catalog(explicit_factories=(MutatingFactory(),))
    source = catalog.plugin_source(context)
    first = source.factory()
    second = catalog.create_plugin(context)
    assert first is not second
    assert context.configuration == context.extensions == {"original": {"value": [1]}}

from __future__ import annotations

from contextlib import asynccontextmanager
from traceback import format_exception
from types import SimpleNamespace

import pytest
from a13n_harness.environment.extension_factories import (
    ENVIRONMENT_RUN_EXTENSION_ENTRY_POINT_GROUP,
    EnvironmentRunExtensionFactory,
    EnvironmentRunExtensionFactoryContext,
    build_environment_run_extension_factory_catalog,
    discover_environment_run_extension_factory_references,
)
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.errors import PluginError
from a13n_harness.plugin_factories import HarnessPluginFactoryContext


class _Extension:
    def __init__(self, extension_id: str) -> None:
        self.extension_id = extension_id

    @asynccontextmanager
    async def bind(self, *, context):
        yield


class _Factory(EnvironmentRunExtensionFactory):
    def __init__(self) -> None:
        self.invocations = []

    @classmethod
    def extension_key(cls) -> str:
        return "test.extension"

    def create_extension(self, context):
        self.invocations.append(context.configuration)
        assert isinstance(context.configuration, dict)
        nested = context.configuration["nested"]
        assert isinstance(nested, list)
        assert nested == [{"value": "original"}]
        nested[0]["value"] = "changed by factory"
        return _Extension(context.extension_id)


class _OtherFactory(_Factory):
    @classmethod
    def extension_key(cls) -> str:
        return "test.other"


def test_extension_discovery_and_selection_use_only_the_extension_group(monkeypatch) -> None:
    loaded = []

    def load():
        loaded.append("test.extension")
        return _Factory

    def entries(*, group):
        assert group == ENVIRONMENT_RUN_EXTENSION_ENTRY_POINT_GROUP
        return (
            SimpleNamespace(name="test.unselected", value="test:OtherFactory", dist=None),
            SimpleNamespace(name="test.extension", value="test:Factory", dist=None, load=load),
        )

    monkeypatch.setattr("importlib.metadata.entry_points", entries)
    references = discover_environment_run_extension_factory_references()
    assert [item.extension_key for item in references] == ["test.extension", "test.unselected"]
    assert loaded == []

    def selected_entries(*, group):
        _, selected = entries(group=group)
        # An unrelated entry may not have readable target or distribution metadata.
        return (SimpleNamespace(name="test.unselected"), selected)

    monkeypatch.setattr("importlib.metadata.entry_points", selected_entries)
    catalog = build_environment_run_extension_factory_catalog(
        extension_keys=("test.extension",), explicit_factories=(_OtherFactory(),)
    )
    assert list(catalog) == ["test.extension", "test.other"]
    assert [item.import_target for item in catalog.registrations] == ["test:Factory", None]
    assert loaded == ["test.extension"]


def test_extension_ambiguity_is_preflighted_and_load_errors_are_sanitized(monkeypatch) -> None:
    def fail_load():
        raise RuntimeError("private /install/extension.py")

    selected = SimpleNamespace(name="test.extension", value="test:Factory", dist=None, load=fail_load)
    duplicate = SimpleNamespace(name="test.other")
    monkeypatch.setattr("importlib.metadata.entry_points", lambda **_: (selected, duplicate, duplicate))
    with pytest.raises(EnvironmentError) as caught:
        build_environment_run_extension_factory_catalog(extension_keys=("test.extension", "test.other"))
    assert caught.value.code == "environment_extension_factory_duplicate"
    assert caught.value.details == {"extension_key": "test.other"}

    with pytest.raises(EnvironmentError) as caught:
        build_environment_run_extension_factory_catalog(extension_keys=("test.extension",))
    assert caught.value.code == "environment_extension_factory_load_failed"
    assert caught.value.details == {"extension_key": "test.extension"}
    assert caught.value.__suppress_context__
    assert "/install/extension.py" not in "".join(format_exception(caught.value))


def test_extension_factory_gets_one_fresh_thaw_per_invocation(monkeypatch) -> None:
    authored = {"nested": [{"value": "original"}]}
    context = EnvironmentRunExtensionFactoryContext("test.extension", "instance", authored)
    authored["nested"][0]["value"] = "changed by caller"
    public_value = context.configuration["nested"]
    assert isinstance(public_value, list)
    public_value[0]["value"] = "changed through public view"

    def unexpected_capture(*args):
        pytest.fail("a validated factory context must not be recaptured")

    monkeypatch.setattr("a13n_harness.environment.extension_factories.capture_json_object", unexpected_capture)
    factory = _Factory()
    catalog = build_environment_run_extension_factory_catalog(explicit_factories=(factory,))
    first = catalog.create_extension(context)
    second = catalog.create_extension(context)
    assert first is not second and first.extension_id == second.extension_id == "instance"
    assert factory.invocations[0] is not factory.invocations[1]
    assert context.configuration == {"nested": [{"value": "original"}]}


@pytest.mark.parametrize(
    ("context_for", "error", "code"),
    [
        (
            lambda data: HarnessPluginFactoryContext("test.plugin", "instance", data, {}),
            PluginError,
            "plugin_factory_context_invalid",
        ),
        (
            lambda data: EnvironmentRunExtensionFactoryContext("test.extension", "instance", data),
            EnvironmentError,
            "environment_extension_factory_context_invalid",
        ),
    ],
)
def test_factory_contexts_share_strict_json_and_exact_bounds(context_for, error, code) -> None:
    overhead = len(b'{"payload":""}')
    # Exercise encoded bytes, including UTF-8 and escaped quotes.
    payload = 'é"' * ((1024 * 1024 - overhead) // 4) + "a" * ((1024 * 1024 - overhead) % 4)
    assert context_for({"payload": payload}).configuration["payload"] == payload

    nested = 0
    for _ in range(63):
        nested = [nested]
    assert context_for({"nested": nested}).configuration["nested"] == nested
    cyclic = []
    cyclic.append(cyclic)
    for data in (
        {"payload": payload + "a"},
        {"nested": [nested]},
        {"nested": cyclic},
        {"value": float("inf")},
        {"value": "\ud800"},
        {"value": {b"coerced-by-legacy-extension": "value"}},
        {"value": ("not", "an", "array")},
    ):
        with pytest.raises(error) as caught:
            context_for(data)
        assert caught.value.code == code
        assert caught.value.__suppress_context__

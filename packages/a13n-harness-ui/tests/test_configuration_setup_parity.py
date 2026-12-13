"""Setup candidates capture the same sources and budgets as configuration loading."""

from pathlib import Path

import pytest
import yaml
from a13n_harness_ui.configuration import loader
from a13n_harness_ui.configuration.setup import SETUP_DIRECTORIES, _capture, preview_setup, publish_setup
from a13n_harness_ui.errors import ConfigurationError

from .test_setup import _selection


@pytest.mark.anyio
async def test_adding_model_preserves_all_resource_directories_in_candidate(tmp_path: Path) -> None:
    root = tmp_path / "config.yaml"
    root.write_text('schema_version: "1"\n')
    resources = {
        "devices/build.yaml": {
            "kind": "device",
            "id": "device-build",
            "device_id": "native-build",
            "transport": {"kind": "http", "configuration": {"endpoint": "https://device.example"}},
            "authentication": {"kind": "api_key", "env": "DEVICE_TOKEN"},
        },
        "subscription_groups/work.yaml": {
            "kind": "subscription_group",
            "id": "codex-work",
            "provider": "codex",
        },
        "web_providers/work.yaml": {
            "kind": "web_provider",
            "id": "web-provider-work",
            "type": "fixture",
        },
    }
    original = {}
    for name, document in resources.items():
        source = tmp_path / name
        source.parent.mkdir()
        original[name] = yaml.safe_dump({"schema_version": "1", "name": "Work", **document})
        source.write_text(original[name])

    def validate(candidate):
        assert set(candidate.devices) == {"device-build"}
        assert set(candidate.subscription_groups) == {"codex-work"}
        assert set(candidate.web_providers) == {"web-provider-work"}
        assert set(candidate.models) == {"model-extra"}

    selection = _selection(tmp_path, new_model_id="model-extra", new_model_name="Extra", set_as_default=False)
    preview = await preview_setup(root, selection, validate_candidate=validate)
    assert set(preview.preserved_paths) == {root.name, *resources}
    publication = await publish_setup(root, selection, validate_candidate=validate)
    assert publication.completed
    assert publication.published_paths == ("models/extra.yaml",)
    assert {name: (tmp_path / name).read_text() for name in resources} == original


@pytest.mark.parametrize("limit", ["_MAX_FILES", "_MAX_TOTAL_BYTES"])
def test_setup_and_loader_share_source_budget_at_boundary(tmp_path: Path, monkeypatch, limit: str) -> None:
    assert SETUP_DIRECTORIES is loader.CONFIGURATION_RESOURCE_DIRECTORIES
    root = tmp_path / "config.yaml"
    root.write_text('schema_version: "1"\n')
    sources = [root]
    for directory in ("devices", "web_providers"):
        source = tmp_path / directory / "resource.yaml"
        source.parent.mkdir()
        source.write_bytes(b"content\n")
        sources.append(source)
    boundary = len(sources) if limit == "_MAX_FILES" else sum(source.stat().st_size for source in sources)
    monkeypatch.setattr(loader, limit, boundary)
    assert len(loader._capture_tree(root)) == len(_capture(root)) == len(sources)

    monkeypatch.setattr(loader, limit, boundary - 1)
    for capture in (loader._capture_tree, _capture):
        with pytest.raises(ConfigurationError) as error:
            capture(root)
        assert error.value.code == "configuration_source_limit"

    # Initial setup can capture the sibling tree before a root document exists.
    assert set(_capture(root.with_name("absent.yaml"))) == {"devices/resource.yaml", "web_providers/resource.yaml"}

from __future__ import annotations

from pathlib import Path

import pytest
from a13n_harness_ui.configuration.models import ProjectResource, ProjectRoot
from a13n_harness_ui.errors import AppStateError

from .app_test_support import _write_configuration, asgi_app

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def _project(path: Path) -> ProjectResource:
    return ProjectResource(
        schema_version="1",
        kind="project",
        id="project-roots",
        name="Roots",
        roots=(ProjectRoot(path=str(path)),),
    )


def _recorded(tmp_path: Path) -> Path:
    return tmp_path / "projects/project-roots.yaml"


async def test_creating_a_project_creates_its_missing_root(tmp_path: Path) -> None:
    configuration = _write_configuration(tmp_path)
    target = tmp_path / "fresh-root"
    assert not target.exists()
    async with asgi_app(tmp_path, configuration_path=configuration) as (_, app):
        project = _project(target)
        assert await app.create_project(project=project) == project
    assert target.is_dir()
    assert _recorded(tmp_path).exists()


async def test_missing_parent_records_no_project(tmp_path: Path) -> None:
    configuration = _write_configuration(tmp_path)
    async with asgi_app(tmp_path, configuration_path=configuration) as (_, app):
        with pytest.raises(AppStateError, match="parent directory is missing"):
            await app.create_project(project=_project(tmp_path / "gone/root"))
    assert not _recorded(tmp_path).exists()


async def test_root_that_is_a_file_is_rejected(tmp_path: Path) -> None:
    configuration = _write_configuration(tmp_path)
    target = tmp_path / "occupied"
    target.write_text("not a directory")
    async with asgi_app(tmp_path, configuration_path=configuration) as (_, app):
        with pytest.raises(AppStateError, match="not a directory"):
            await app.create_project(project=_project(target))
    assert not _recorded(tmp_path).exists()

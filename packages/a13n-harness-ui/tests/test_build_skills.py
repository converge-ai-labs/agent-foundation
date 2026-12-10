from __future__ import annotations

import os
import runpy
from pathlib import Path

import pytest
import yaml

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
BUILDER = runpy.run_path(str(PACKAGE_ROOT / "build_skills.py"))
build_skills = BUILDER["build_skills"]
prepare_skills = BUILDER["prepare_skills"]


def _source(tmp_path: Path) -> tuple[Path, Path]:
    repository = tmp_path / "repository"
    package = repository / "packages/a13n-harness-ui"
    assets = package / "a13n_harness_ui/assets"
    assets.mkdir(parents=True)
    (assets / "configuration_skill.md").write_bytes(
        (PACKAGE_ROOT / "a13n_harness_ui/assets/configuration_skill.md").read_bytes()
    )
    (assets / "operations_skill.md").write_bytes(
        (PACKAGE_ROOT / "a13n_harness_ui/assets/operations_skill.md").read_bytes()
    )
    (assets / "guidance").mkdir()
    (assets / "guidance/threads.md").write_text(
        "<essential-rules>\nReceipts confirm admission.\n</essential-rules>\n\n<!-- reference -->\n\n"
        "<best-practices>\nInspect outcomes.\n</best-practices>\n"
    )
    prompts = repository / "packages/a13n-harness/a13n_harness/toolsets/prompts/guidance"
    prompts.mkdir(parents=True)
    (prompts / "files.md").write_text(
        "<essential-rules>\nRead in chunks.\n</essential-rules>\n\n<!-- reference -->\n\n"
        "<best-practices>\nUse focused media instructions.\n</best-practices>\n"
    )
    (prompts.parent / "compact.md").write_text("Internal model instructions.\n")
    docs = repository / "docs/a13n-harness-ui"
    docs.mkdir(parents=True)
    (docs / "meta.json").write_text(
        '{"title": "Workbench", "pages": ["---Configure---", "settings", "index"]}', encoding="utf-8"
    )
    (docs / "settings.md").write_text(
        "---\ntitle: Settings reference\nsidebarTitle: Settings\n---\n\n## Models\n\n### Credentials\n\n"
        "Use references.\n\n```markdown\n## Not a heading\n```\n\n## Tools\n\n"
        "[Start](index.md) and [Other](../a13n-harness/index.md#agents).\n",
        encoding="utf-8",
    )
    (docs / "index.md").write_text("---\ntitle: Start\n---\n\n## Setup\n\nStart here.\n", encoding="utf-8")
    return package, repository


def _files(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_builds_navigation_from_site_metadata_and_real_headings(tmp_path: Path) -> None:
    package, repository = _source(tmp_path)
    output = build_skills(package, repository)
    skill = (output / "SKILL.md").read_text(encoding="utf-8")
    metadata = yaml.safe_load(skill.split("---", 2)[1])
    assert metadata["name"] == "harness-ui-configuration"
    assert metadata["description"]
    assert "### Workbench / Configure" in skill
    assert skill.index("[Settings](docs/settings.md)") < skill.index("[Start](docs/index.md)")
    assert "Topics: Models; Tools." in skill
    assert "Not a heading" not in skill
    assert "Credentials" not in skill
    index = (output / "references/navigation.md").read_text(encoding="utf-8")
    assert "Models — lines 6-15" in index
    assert "Credentials — lines 8-15" in index
    assert "Tools — lines 16-18" in index
    assert "https://a13n.dev/docs/a13n-harness/#agents" in index
    assert (output / "docs/settings.md").read_bytes() == (repository / "docs/a13n-harness-ui/settings.md").read_bytes()
    assert not (repository / ".agents").exists()


@pytest.mark.parametrize("missing", ["page", "reference"])
def test_missing_local_documents_fail_before_replacing_bundle(tmp_path: Path, missing: str) -> None:
    package, repository = _source(tmp_path)
    output = build_skills(package, repository)
    original = _files(output)
    if missing == "page":
        (repository / "docs/a13n-harness-ui/settings.md").unlink()
    else:
        page = repository / "docs/a13n-harness-ui/settings.md"
        page.write_text(page.read_text() + "\n[Missing](missing.md)\n")
    with pytest.raises((FileNotFoundError, ValueError)):
        build_skills(package, repository)
    assert _files(output) == original


def test_sdist_preparation_uses_bundled_files_without_repository(tmp_path: Path) -> None:
    package, repository = _source(tmp_path)
    output = prepare_skills(package)
    original = _files(output)
    (repository / "docs/a13n-harness-ui/meta.json").unlink()
    import shutil

    shutil.rmtree(repository / "packages/a13n-harness")
    assert prepare_skills(package) == output
    assert _files(output) == original
    (output / "SKILL.md").unlink()
    with pytest.raises(RuntimeError, match="missing"):
        prepare_skills(package)


def test_operations_index_copies_only_reference_targets_verbatim_and_removes_stale_files(tmp_path: Path) -> None:
    package, repository = _source(tmp_path)
    guidance = repository / "packages/a13n-harness/a13n_harness/toolsets/prompts/guidance"
    (guidance / "delegate.md").write_text("<subagents>\n{available_subagents}\n</subagents>\n")
    build_skills(package, repository)
    output = package / BUILDER["BUNDLE_PATH"] / BUILDER["OPERATIONS_SKILL_NAME"]
    original = _files(output)
    assert "harness/files.md" in original and "ui/threads.md" in original
    assert set(original) == {"SKILL.md", "harness/files.md", "ui/threads.md"}
    assert "compact" not in original["SKILL.md"].decode()
    for owner, source in (
        ("harness", repository / "packages/a13n-harness/a13n_harness/toolsets/prompts/guidance"),
        ("ui", package / "a13n_harness_ui/assets/guidance"),
    ):
        for path in source.glob("*.md"):
            if b"<!-- reference -->" not in path.read_bytes():
                assert not (output / owner / path.name).exists()
                assert f"{owner}/{path.name}" not in original["SKILL.md"].decode()
                continue
            assert (output / owner / path.name).read_bytes() == path.read_bytes()
            assert (
                f"({owner}/{path.name}) — lines 1-{len(path.read_bytes().splitlines())}"
                in original["SKILL.md"].decode()
            )
    build_skills(package, repository)
    assert _files(output) == original
    assert b"{available_subagents}" not in b"".join(original.values())
    (package / "a13n_harness_ui/assets/guidance/threads.md").rename(
        package / "a13n_harness_ui/assets/guidance/coordination.md"
    )
    build_skills(package, repository)
    assert not (output / "ui/threads.md").exists()
    assert (output / "ui/coordination.md").is_file()


def test_operations_reuses_matching_bundle_across_builder_loads_without_rewriting(tmp_path: Path) -> None:
    package, _ = _source(tmp_path)
    prepare_skills(package)
    output = package / BUILDER["BUNDLE_PATH"] / BUILDER["OPERATIONS_SKILL_NAME"]
    for path in output.rglob("*"):
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    original = {path.relative_to(output): path.stat().st_mtime_ns for path in output.rglob("*")}
    reloaded = runpy.run_path(str(PACKAGE_ROOT / "build_skills.py"))
    reloaded["prepare_skills"](package)
    assert {path.relative_to(output): path.stat().st_mtime_ns for path in output.rglob("*")} == original


@pytest.mark.parametrize("change", ["source", "template", "missing", "corrupt", "extra"])
def test_operations_rebuilds_changed_inputs_or_incomplete_output(tmp_path: Path, change: str) -> None:
    package, repository = _source(tmp_path)
    prepare_skills(package)
    output = package / BUILDER["BUNDLE_PATH"] / BUILDER["OPERATIONS_SKILL_NAME"]
    original = _files(output)
    source = repository / "packages/a13n-harness/a13n_harness/toolsets/prompts/guidance/files.md"
    if change == "source":
        source.write_text(source.read_text().replace("Read in chunks.", "Read focused chunks."))
    elif change == "template":
        template = package / "a13n_harness_ui/assets/operations_skill.md"
        template.write_text(template.read_text() + "\nUpdated navigation guidance.\n")
    elif change == "missing":
        (output / "harness/files.md").unlink()
    elif change == "corrupt":
        (output / "harness/files.md").write_text("stale contents")
    else:
        (output / "stale.md").write_text("removed source")
    prepare_skills(package)
    rebuilt = _files(output)
    assert rebuilt["harness/files.md"] == source.read_bytes()
    if change in {"source", "template"}:
        assert rebuilt != original
    else:
        assert rebuilt == original


@pytest.mark.parametrize("owner", ["harness", "ui"])
def test_operations_validates_sources_before_reusing_existing_output(tmp_path: Path, owner: str) -> None:
    package, repository = _source(tmp_path)
    prepare_skills(package)
    output = package / BUILDER["BUNDLE_PATH"] / BUILDER["OPERATIONS_SKILL_NAME"]
    original = _files(output)
    source = (
        repository / "packages/a13n-harness/a13n_harness/toolsets/prompts/guidance/files.md"
        if owner == "harness"
        else package / "a13n_harness_ui/assets/guidance/threads.md"
    )
    source.unlink()
    with pytest.raises(ValueError, match=f"Missing {owner} operation guidance"):
        prepare_skills(package)
    assert _files(output) == original


def test_sdist_preparation_rejects_missing_operations_reference(tmp_path: Path) -> None:
    package, repository = _source(tmp_path)
    prepare_skills(package)
    (repository / "docs/a13n-harness-ui/meta.json").unlink()
    output = package / BUILDER["BUNDLE_PATH"] / BUILDER["OPERATIONS_SKILL_NAME"]
    (output / "harness/files.md").unlink()
    with pytest.raises(RuntimeError, match="operation guidance is incomplete"):
        prepare_skills(package)

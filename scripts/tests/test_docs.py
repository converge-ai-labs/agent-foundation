"""Documentation source conventions and content regression checks.

The site build in frontend/apps/a13n-docs checks rendering, links, and anchors.
"""

from __future__ import annotations

import json
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

import a13n_logging
import click
import pytest
import yaml
from a13n_envd_client.eip.v1 import METHODS
from a13n_harness_ui.cli import cli
from a13n_harness_ui.content_plugins import ContentPluginManifest, ContentPluginMarketplace
from a13n_harness_ui.interactive.commands import COMMANDS
from markdown_it import MarkdownIt

from scripts.docs.check_i18n_drift import META_NAMES, TRANSLATION_LOCALES, canonical_page, page_locale

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
# The home page is the site's landing page rather than a navigation entry.
HOME = DOCS / "index.mdx"


def _pages(locale: str | None = None, folder: Path = DOCS) -> list[Path]:
    return sorted(
        path
        for path in folder.rglob("*")
        if path.suffix in {".md", ".mdx"}
        and (locale is None or (canonical_page(path) == path if locale == "en" else page_locale(path) == locale))
    )


def _front_matter(path: Path) -> tuple[dict[str, object], str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path} has no front matter"
    header, body = text[4:].split("\n---\n", 1)
    data = yaml.safe_load(header)
    assert isinstance(data, dict), path
    return data, body


def _navigation(folder: Path, locale: str = "en") -> list[Path]:
    """Pages reachable from a folder's meta.json, following Fumadocs page references."""
    suffix = f".{locale}" if locale != "en" else ""
    meta = folder / f"meta{suffix}.json"
    if not meta.is_file():
        return _pages(locale, folder)
    pages: list[Path] = []
    for entry in json.loads(meta.read_text(encoding="utf-8"))["pages"]:
        if entry.startswith("---") or entry.startswith("["):
            continue
        # `...folder` lists a folder's pages in place; paths may leave the folder.
        target = Path(os.path.normpath(folder / entry.removeprefix("...")))
        if target.is_dir():
            pages.extend(_navigation(target, locale))
        else:
            matches = [
                Path(f"{target}{suffix}{extension}")
                for extension in (".md", ".mdx")
                if Path(f"{target}{suffix}{extension}").is_file()
            ]
            assert matches, f"{meta.relative_to(ROOT)} lists missing page {entry}"
            pages.extend(matches)
    return pages


def test_docs_contains_only_pages_and_navigation() -> None:
    pages = set(_pages())
    other = [path for path in DOCS.rglob("*") if path.is_file() and path not in pages and path.name not in META_NAMES]
    assert all(canonical_page(path) == path or page_locale(path) in TRANSLATION_LOCALES for path in pages)
    assert not other, "docs/ holds Markdown pages and meta.json navigation only"


def test_every_page_has_title_and_description_front_matter() -> None:
    for path in _pages():
        data, body = _front_matter(path)
        assert isinstance(data.get("title"), str) and data["title"], path
        assert isinstance(data.get("description"), str) and data["description"], path
        headings = [token.tag for token in MarkdownIt().parse(body) if token.type == "heading_open"]
        assert "h1" not in headings, f"{path} repeats its title as a heading"


@pytest.mark.parametrize("locale", ["en", *TRANSLATION_LOCALES])
def test_every_page_has_exactly_one_navigation_entry(locale: str) -> None:
    listed = _navigation(DOCS, locale)
    assert len(listed) == len(set(listed)), [path for path in listed if listed.count(path) > 1]
    home = DOCS / ("index.mdx" if locale == "en" else f"index.{locale}.mdx")
    assert set(listed) - {home} == set(_pages(locale)) - {home}


def test_harness_ui_documentation_stays_plain_markdown() -> None:
    # The pages are bundled verbatim into the harness-ui-configuration Skill.
    assert not list((DOCS / "a13n-harness-ui").rglob("*.mdx"))


@pytest.mark.parametrize("path", ("docs/a13n-envd/python-client.md", "docs/a13n-envd/python-client.zh-CN.md"))
def test_envd_client_reference_covers_every_generated_method(path: str) -> None:
    text = (ROOT / path).read_text(encoding="utf-8")
    documented = set(
        re.findall(r"^\|\s+`([a-z0-9_]+(?:\.[a-z0-9_]+)?)`\s+\|\s+`[a-z0-9_]+`\s+\|\s+`", text, re.MULTILINE)
    )
    platform_prefixes = ("computer.ax_", "computer.uia_", "computer.atspi_")
    for prefix in platform_prefixes:
        assert f"`{prefix}*`" in text
    assert documented == {method for method in METHODS if not method.startswith(platform_prefixes)}


@pytest.mark.parametrize("locale", ["en", "zh-CN"])
def test_ui_command_reference_covers_registered_commands_and_options(locale: str) -> None:
    suffix = ".zh-CN" if locale == "zh-CN" else ""
    text = (DOCS / f"a13n-harness-ui/command-reference{suffix}.md").read_text(encoding="utf-8")
    sections = dict(re.findall(r"^### `([^`]+)`\n(.*?)(?=^### |^## |\Z)", text, re.MULTILINE | re.DOTALL))

    def visit(group: click.Group, prefix: str = "") -> None:
        for name, command in group.commands.items():
            path = f"{prefix} {name}".strip()
            if isinstance(command, click.Group):
                visit(command, path)
                continue
            assert path in sections, path
            for parameter in command.params:
                if isinstance(parameter, click.Option) and not parameter.hidden:
                    for option in (*parameter.opts, *parameter.secondary_opts):
                        assert option in sections[path], (path, option)

    visit(cli)
    global_heading = "### 全局选项" if locale == "zh-CN" else "### Global options"
    global_options = re.split(r"^## ", text.split(global_heading, 1)[1], maxsplit=1, flags=re.MULTILINE)[0]
    for parameter in cli.params:
        if isinstance(parameter, click.Option) and not parameter.hidden:
            for option in (*parameter.opts, *parameter.secondary_opts):
                assert option in global_options, option
    for command in COMMANDS:
        assert f"`{command.usage.replace('|', r'\|')}`" in text, command.name
        for alias in command.aliases:
            assert f"`/{alias}`" in text


def test_ui_http_input_examples_match_current_schemas() -> None:
    from a13n_harness_ui.webui import CreateThreadRequest, RootSteerRequest, SubmitRequest

    text = (ROOT / "docs/a13n-harness-ui/http-api.md").read_text(encoding="utf-8")
    quickstart = text.split("## Create a Thread and submit input", 1)[1].split("## Memory observation", 1)[0]
    bodies = re.findall(r"--data '([^']+)'", quickstart)
    assert len(bodies) == 2
    CreateThreadRequest.model_validate_json(bodies[0])
    SubmitRequest.model_validate_json(bodies[1])
    project_example = quickstart.split("### Give the conversation a Project", 1)[1].split(
        "### Change a running operation", 1
    )[0]
    project_body = next(
        token.content
        for token in MarkdownIt().parse(project_example)
        if token.type == "fence" and token.info.split()[:1] == ["json"]
    )
    project_thread = CreateThreadRequest.model_validate_json(project_body)
    assert project_thread.defaults is not None
    assert project_thread.defaults.project_id == "project-main"
    for heading in ("## Run-only execution environment", "### Ordered input bodies"):
        section = text.split(heading, 1)[1]
        match = re.search(r"^```json\n(.*?)^```", section, re.MULTILINE | re.DOTALL)
        assert match is not None, heading
        SubmitRequest.model_validate_json(match[1])
        if heading == "### Ordered input bodies":
            RootSteerRequest.model_validate_json(match[1])


@pytest.mark.parametrize("suffix", ["", ".zh-CN"])
def test_content_plugin_authoring_examples_match_current_schemas(suffix: str) -> None:
    text = (ROOT / f"docs/a13n-harness-ui/skills-and-content-plugins{suffix}.md").read_text(encoding="utf-8")
    checked = 0
    for token in MarkdownIt().parse(text):
        if token.type != "fence" or token.info.split()[:1] != ["yaml"]:
            continue
        value = yaml.safe_load(token.content)
        if not isinstance(value, dict) or "schema_version" not in value:
            continue
        if "plugins" in value:
            ContentPluginMarketplace.model_validate(value)
        else:
            ContentPluginManifest.model_validate(value)
        checked += 1
    assert checked == 2


def _normalize_reference(text: str) -> str:
    # mdformat pads tables and escapes literal emphasis markers in schema patterns.
    text = re.sub(r"^\|[- :|]+\|\n", "", text, flags=re.MULTILINE)
    text = re.sub(r"\\([*_])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def test_service_generated_references_match_current_definitions() -> None:
    from a13n_service.settings import Settings

    namespace = runpy.run_path(str(ROOT / "scripts/docs/references.py"))
    service_reference = (ROOT / "docs/a13n-service/configuration-reference.md").read_text(encoding="utf-8")
    assert _normalize_reference(service_reference) == _normalize_reference(namespace["render_configuration"]())
    schema = json.loads((ROOT / "scripts/docs/service-settings.schema.json").read_text(encoding="utf-8"))
    assert schema == Settings.model_json_schema()


def test_environment_generated_reference_matches_current_definitions() -> None:
    namespace = runpy.run_path(str(ROOT / "scripts/docs/references.py"))
    environment_reference = (ROOT / "docs/environments/configuration-reference.md").read_text(encoding="utf-8")
    assert _normalize_reference(environment_reference) == _normalize_reference(
        namespace["render_environment_configuration"]()
    )
    for model in (
        "E2BRecipe",
        "DaytonaEnvironmentConfiguration",
        "ModalEnvironmentConfiguration",
        "VercelEnvironmentConfiguration",
        "SpritesEnvironmentConfiguration",
        "BoxdEnvironmentConfiguration",
        "Kosa8EnvironmentConfiguration",
    ):
        assert f"## `{model}`" in environment_reference


@pytest.mark.parametrize("folder", ["environments", "a13n-service"])
def test_translated_configuration_references_preserve_fields_and_constraints(folder: str) -> None:
    def fields(path: Path) -> dict[str, list[tuple[str, str]]]:
        text = path.read_text(encoding="utf-8")
        sections: dict[str, list[tuple[str, str]]] = {}
        for name, body in re.findall(r"^## `([^`]+)`\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL):
            rows = []
            for line in body.splitlines():
                if not re.match(r"^\|\s*`", line):
                    continue
                cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]]
                assert len(cells) == 4, (path, name, line)
                constraints = cells[-1].replace("默认值由模型工厂计算", "default from model factory")
                rows.append((cells[0], constraints))
            sections[name] = rows
        assert sections, path
        return sections

    canonical = fields(DOCS / folder / "configuration-reference.md")
    translated = fields(DOCS / folder / "configuration-reference.zh-CN.md")
    assert list(translated) == list(canonical)
    assert translated == canonical


@pytest.mark.parametrize("locale", TRANSLATION_LOCALES)
def test_translated_service_composer_default_matches_canonical_reference(locale: str) -> None:
    def composer_default(path: Path) -> str:
        row = next(
            line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("| `composer.models`")
        )
        return row.rsplit("|", 2)[1].strip()

    section = DOCS / "a13n-service"
    assert composer_default(section / f"configuration-reference.{locale}.md") == composer_default(
        section / "configuration-reference.md"
    )


def test_service_configuration_examples_match_settings() -> None:
    import tomllib

    from a13n_service.settings import Settings

    text = (ROOT / "docs/a13n-service/configuration.md").read_text()
    blocks = re.findall(r"^```toml\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
    assert blocks
    for block in blocks:
        Settings.model_validate(tomllib.loads(block))


def test_logging_reference_covers_every_public_export() -> None:
    text = (ROOT / "docs/a13n-logging/index.md").read_text(encoding="utf-8")
    for name in a13n_logging.__all__:
        assert f"`{name}" in text, name


def test_chinese_documentation_covers_canonical_pages() -> None:
    translated = {canonical_page(path) for path in _pages("zh-CN")}
    assert translated == set(_pages("en"))


@pytest.mark.parametrize("locale", ["en", *TRANSLATION_LOCALES])
def test_localized_files_keep_their_locale_and_stay_out_of_english_bundles(tmp_path: Path, locale: str) -> None:
    for extension in (".md", ".mdx"):
        localized = tmp_path / f"guide.{locale}{extension}"
        localized.touch()
        if locale != "en":
            assert _pages(locale, tmp_path) == [localized]
        assert not _pages("en", tmp_path)
        assert canonical_page(localized) == tmp_path / f"guide{extension}"
        localized.unlink()
    builder = runpy.run_path(str(ROOT / "packages/a13n-harness-ui/build_skills.py"))
    files = ["guide.md", f"guide.{locale}.md", f"guide.{locale}.mdx", "meta.json", f"meta.{locale}.json"]
    assert builder["_ignore_localized_docs"]("", files) == set(files[1:])


def test_service_bundle_keeps_legacy_languages_and_excludes_new_site_translations(tmp_path: Path) -> None:
    package = tmp_path / "packages/a13n-service"
    (package / "a13n_service").mkdir(parents=True)
    docs = tmp_path / "docs/a13n-service"
    docs.mkdir(parents=True)
    for locale in (None, "en", *TRANSLATION_LOCALES):
        suffix = f".{locale}" if locale else ""
        (docs / f"meta{suffix}.json").write_text("{}")
        for extension in ("md", "mdx"):
            (docs / f"guide{suffix}.{extension}").write_text("---\ntitle: Guide\n---\n\n## Test\n")
    builder = runpy.run_path(str(ROOT / "packages/a13n-service/build_docs.py"))
    bundle = json.loads(builder["prepare_docs"](package).read_text())
    assert {entry["source"] for entry in bundle["sections"]} == {
        "docs/a13n-service/guide.md",
        "docs/a13n-service/guide.zh-CN.md",
    }
    assert {entry["language"] for entry in bundle["sections"]} == {"en", "zh-CN"}


def test_i18n_drift_cli_reports_coverage_structure_and_git_recency(tmp_path: Path) -> None:
    docs = tmp_path / "content/docs"
    docs.mkdir(parents=True)
    script = ROOT / "scripts/docs/check_i18n_drift.py"

    def git(*args: str, date: str = "2026-01-01T00:00:00+00:00") -> None:
        subprocess.run(
            ("git", *args),
            cwd=tmp_path,
            check=True,
            capture_output=True,
            env={**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date},
        )

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            (sys.executable, str(script), "--docs-dir", str(docs), "--locale", "ja", *args),
            text=True,
            capture_output=True,
            check=False,
        )

    git("init")
    git("config", "user.email", "tests@example.com")
    git("config", "user.name", "Docs test")
    original = docs / "guide.md"
    localized = docs / "guide.ja.md"
    original.write_text('---\ntitle: Example\n---\n\n## Heading\n\n<span id="stable"></span>\n')
    localized.write_text(
        '---\ntitle: 例\n---\n\n## 見出し\n\n<span id="stable"></span>\n\n```sh\n# not a heading\n```\n'
    )
    git("add", "content/docs")
    git("commit", "-m", "Publish both pages")
    result = run("--strict")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "ja: 1/1 pages (100.0%)" in result.stdout

    original.write_text(original.read_text() + "\n### New section\n")
    (docs / "other.mdx").write_text("## Other\n")
    (docs / "orphan.ja.mdx").write_text("## 孤立\n")
    git("add", "content/docs")
    git("commit", "-m", "Update only one language in the same second")
    result = run()
    assert result.returncode == 0, result.stderr
    assert "ja: 1/2 pages (50.0%)" in result.stdout
    assert "heading/anchor mismatch: guide.ja.md" in result.stdout
    assert "English updated later: guide.ja.md" in result.stdout
    assert "missing English source: orphan.ja.mdx" in result.stdout
    assert run("--strict").returncode == 1

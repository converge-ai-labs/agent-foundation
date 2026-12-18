"""Prepare release-owned Skills from the existing documentation, without importing the UI."""

from __future__ import annotations

import json
import posixpath
import re
import shutil
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urljoin, urlsplit

import yaml
from markdown_it import MarkdownIt

SKILL_NAME = "harness-ui-configuration"
OPERATIONS_SKILL_NAME = "harness-ui-operations"
DOC_PREFIX = "a13n-harness-ui/"
BUNDLE_PATH = Path("a13n_harness_ui/assets/builtin_skills")
# Links outside the bundled pages point at the published documentation site.
SITE_URL = "https://a13n.dev/docs/"


def _front_matter(content: str) -> tuple[dict[str, object], str]:
    """Return the YAML front matter and the body with front matter lines blanked, keeping line numbers."""
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\n") != "---":
        return {}, content
    end = next((index for index, line in enumerate(lines[1:], 1) if line.rstrip("\n") == "---"), None)
    if end is None:
        raise ValueError("Unterminated front matter")
    data = yaml.safe_load("".join(lines[1:end])) or {}
    if not isinstance(data, dict):
        raise ValueError("Front matter must be a mapping")
    return data, "\n" * (end + 1) + "".join(lines[end + 1 :])


def _label(source: Path) -> str:
    data, _ = _front_matter(source.read_text(encoding="utf-8"))
    label = data.get("sidebarTitle") or data.get("title")
    if not isinstance(label, str):
        raise ValueError(f"{source} front matter must declare a title")
    return label


def _navigation(source_root: Path) -> Iterator[tuple[tuple[str, ...], str, str]]:
    """Yield group, navigation label, and docs-relative path in site navigation order."""
    meta = json.loads((source_root / "meta.json").read_text(encoding="utf-8"))
    section = meta.get("title")
    if not isinstance(section, str):
        raise ValueError("Harness UI meta.json must declare a title")
    groups: tuple[str, ...] = (section,)
    for entry in meta.get("pages", []):
        if not isinstance(entry, str):
            raise ValueError("Documentation navigation entries must be strings")
        if entry.startswith("---") and entry.endswith("---"):
            groups = (section, entry.strip("-"))
            continue
        source = source_root / f"{entry}.md"
        yield groups, _label(source), f"{DOC_PREFIX}{entry}.md"


def _headings(content: str) -> list[tuple[int, str, int, int]]:
    """Return heading level, label, and one-based inclusive section boundaries."""
    tokens = MarkdownIt().parse(_front_matter(content)[1])
    headings: list[tuple[int, str, int]] = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open" and token.map is not None:
            headings.append((int(token.tag[1:]), tokens[index + 1].content, token.map[0] + 1))
    result = []
    for index, (level, title, start) in enumerate(headings):
        end = next(
            (line - 1 for next_level, _, line in headings[index + 1 :] if next_level <= level),
            len(content.splitlines()),
        )
        result.append((level, title, start, end))
    return result


def _references(content: str) -> Iterator[str]:
    for token in MarkdownIt().parse(_front_matter(content)[1]):
        for child in token.children or ():
            if child.type in {"link_open", "image"}:
                value = child.attrGet("href" if child.type == "link_open" else "src")
                if isinstance(value, str) and value:
                    yield value


def _online_url(path: str, fragment: str) -> str:
    page = path.removesuffix(".md").removesuffix(".mdx")
    if page.endswith("/index"):
        page = page.removesuffix("index")
    elif page == "index":
        page = ""
    elif page != path:
        page += "/"
    return urljoin(SITE_URL, page) + (f"#{fragment}" if fragment else "")


def _build_operations(package_root: Path, repository_root: Path) -> Path:
    """Reuse matching output or bundle reference-bearing Markdown and its navigation."""
    sources = {
        "harness": repository_root / "packages/a13n-harness/a13n_harness/toolsets/prompts/guidance",
        "ui": package_root / "a13n_harness_ui/assets/guidance",
    }
    template = (package_root / "a13n_harness_ui/assets/operations_skill.md").read_text(encoding="utf-8")
    overview = [template.rstrip(), "", "## Guidance map", ""]
    contents: dict[str, bytes] = {}
    for owner, source in sources.items():
        pages = sorted(source.glob("*.md"))
        if not pages:
            raise ValueError(f"Missing {owner} operation guidance: {source}")
        overview.extend([f"### {owner.title()}", ""])
        for page in pages:
            content = page.read_bytes()
            if b"<!-- reference -->" not in content:
                continue
            relative = f"{owner}/{page.name}"
            contents[relative] = content
            overview.append(f"- [{page.stem}]({relative}) — lines 1-{len(content.splitlines())}")
        overview.append("")
    contents["SKILL.md"] = ("\n".join(overview).rstrip() + "\n").encode("utf-8")
    output = package_root / BUNDLE_PATH / OPERATIONS_SKILL_NAME
    existing = {path.relative_to(output).as_posix(): path.read_bytes() for path in output.rglob("*") if path.is_file()}
    if existing == contents:
        return output
    if output.exists():
        shutil.rmtree(output)
    for relative, content in contents.items():
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return output


# Localized siblings use a language subtag and optional script/region subtags.
_LOCALIZED_DOC = re.compile(r"\.[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-[A-Z]{2}|-[0-9]{3})?\.mdx?$")


def _ignore_localized_docs(_folder: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if _LOCALIZED_DOC.search(name) or name == "meta.json" or (name.startswith("meta.") and name.endswith(".json"))
    }


def build_skills(package_root: Path, repository_root: Path) -> Path:
    """Generate release-owned configuration and operation Skills from their content owners."""
    docs_root = repository_root / "docs"
    source_root = docs_root / DOC_PREFIX
    pages = list(_navigation(source_root))
    if not pages:
        raise ValueError("The documentation navigation lists no Harness UI pages")
    listed = {path for _, _, path in pages}
    pages.extend(
        (("Additional documentation",), _label(path), path.relative_to(docs_root).as_posix())
        for path in sorted(source_root.rglob("*.md"))
        if path.relative_to(docs_root).as_posix() not in listed and not _LOCALIZED_DOC.search(path.name)
    )
    template = (package_root / "a13n_harness_ui/assets/configuration_skill.md").read_text(encoding="utf-8")
    overview = [template.rstrip(), "", "## Documentation map", ""]
    detail = [
        "# Documentation navigation",
        "",
        "File paths below are relative to the Skill directory, not this index. "
        "Line ranges are one-based and inclusive in the bundled files. "
        "Read the relevant parent section when an example depends on surrounding instructions.",
        "",
    ]
    external: set[tuple[str, str, str]] = set()
    previous_group: tuple[str, ...] | None = None
    for groups, label, source_path in pages:
        normalized = PurePosixPath(source_path)
        if ".." in normalized.parts or not source_path.startswith(DOC_PREFIX):
            raise ValueError(f"Invalid bundled documentation path: {source_path}")
        source = docs_root / source_path
        content = source.read_text(encoding="utf-8")
        relative = source.relative_to(source_root).as_posix()
        target = f"docs/{relative}"
        if groups != previous_group:
            overview.extend([f"### {' / '.join(groups) or 'Documentation'}", ""])
            previous_group = groups
        overview.append(f"- [{label}]({target})")
        headings = _headings(content)
        topics = [title for level, title, _, _ in headings if level == 2]
        if topics:
            overview.append(f"  Topics: {'; '.join(topics)}.")
        overview.append("")
        detail.extend([f"## {label}", "", f"File: `{target}`", ""])
        for level, title, start, end in headings:
            if level in {2, 3}:
                indent = "  " if level == 3 else ""
                detail.append(f"{indent}- {title} — lines {start}-{end}")
        detail.append("")
        for reference in _references(content):
            parsed = urlsplit(reference)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source_path), unquote(parsed.path)))
            if resolved.startswith(DOC_PREFIX):
                if not (docs_root / resolved).is_file():
                    raise ValueError(f"Missing bundled reference in {source_path}: {reference}")
            else:
                external.add((target, reference, _online_url(resolved, parsed.fragment)))
    if external:
        detail.extend(
            [
                "## Online references outside this bundle",
                "",
                "The source documents retain their original relative links. Targets outside the Harness UI "
                "documentation are not bundled; use the online counterparts below only when needed. "
                "Online documentation may describe a different release.",
                "",
            ]
        )
        for source, reference, online in sorted(external):
            detail.append(f"- From `{source}`: `{reference}` → <{online}>")
        detail.append("")
    _build_operations(package_root, repository_root)
    output = package_root / BUNDLE_PATH / SKILL_NAME
    # All navigation and link checks complete before replacing generated content.
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    shutil.copytree(source_root, output / "docs", ignore=_ignore_localized_docs)
    (output / "references").mkdir()
    (output / "SKILL.md").write_text("\n".join(overview).rstrip() + "\n", encoding="utf-8")
    (output / "references/navigation.md").write_text("\n".join(detail), encoding="utf-8")
    return output


def prepare_skills(package_root: Path) -> Path:
    """Build from a source checkout, or use the self-contained sdist contents."""
    repository_root = package_root.parent.parent
    if (repository_root / "docs" / DOC_PREFIX / "meta.json").is_file():
        return build_skills(package_root, repository_root)
    output = package_root / BUNDLE_PATH / SKILL_NAME
    if not all((output / path).is_file() for path in ("SKILL.md", "references/navigation.md")):
        raise RuntimeError("Harness UI built-in Skills are missing from the source distribution")
    if not (output / "docs").is_dir():
        raise RuntimeError("Harness UI bundled documentation is missing from the source distribution")
    operations = package_root / BUNDLE_PATH / OPERATIONS_SKILL_NAME
    index = operations / "SKILL.md"
    if not index.is_file():
        raise RuntimeError("Harness UI operation guidance is missing from the source distribution")
    references = list(_references(index.read_text(encoding="utf-8")))
    if not references or not all((operations / reference).is_file() for reference in references):
        raise RuntimeError("Harness UI operation guidance is incomplete in the source distribution")
    return output


if __name__ == "__main__":
    print(prepare_skills(Path(__file__).resolve().parent))

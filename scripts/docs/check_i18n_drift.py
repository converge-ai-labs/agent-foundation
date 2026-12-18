"""Report documentation coverage and translation drift.

Run with `uv run --locked python scripts/docs/check_i18n_drift.py`.
Select target locales with repeated `--locale` flags; `--strict` exits 1 on
missing pages, orphan translations, heading/anchor mismatches, or stale pages.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from itertools import pairwise
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token

DOCS = Path(__file__).resolve().parents[2] / "docs"
TRANSLATION_LOCALES = ("zh-CN", "ja", "ko", "es", "pt-BR", "de", "fr")
LOCALE_SUFFIX = re.compile(r"\.([a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-[A-Z]{2}|-[0-9]{3})?)(?=\.mdx?$)")
META_NAMES = {"meta.json", *(f"meta.{locale}.json" for locale in TRANSLATION_LOCALES)}
ANCHOR = re.compile(r'<span id="([A-Za-z][A-Za-z0-9_.:-]*)"></span>')
FRONT_MATTER = re.compile(r"\A---\r?\n[\s\S]*?\r?\n---(?:\r?\n|\Z)")
MARKDOWN = MarkdownIt()


def page_locale(path: Path) -> str:
    match = LOCALE_SUFFIX.search(path.name)
    return match[1] if match else "en"


def canonical_page(path: Path) -> Path:
    return path.with_name(LOCALE_SUFFIX.sub("", path.name))


def heading_signature(path: Path) -> tuple[list[str], list[str]]:
    tokens = MARKDOWN.parse(FRONT_MATTER.sub("", path.read_text(encoding="utf-8"), count=1))

    def anchors(items: list[Token]) -> list[str]:
        ids: list[str] = []
        for token in items:
            if token.type == "html_block":
                ids.extend(ANCHOR.findall(token.content))
            if token.children:
                # Inline HTML produces an opening and closing tag in separate tokens.
                for left, right in pairwise(token.children):
                    if left.type == right.type == "html_inline":
                        ids.extend(ANCHOR.findall(left.content + right.content))
        return ids

    return [token.tag for token in tokens if token.type == "heading_open"], anchors(tokens)


def modification_times(docs: Path) -> dict[Path, tuple[float, int]]:
    """Use commit timestamps, not checkout mtimes; working edits rank above commits."""
    root = Path(
        subprocess.run(
            ("git", "rev-parse", "--show-toplevel"), cwd=docs, check=True, capture_output=True, text=True
        ).stdout.strip()
    )
    pathspec = docs.relative_to(root).as_posix()

    def git(*args: str) -> list[str]:
        return subprocess.run(
            ("git", *args, "--", pathspec),
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.split("\0")

    times: dict[Path, tuple[float, int]] = {}
    latest: tuple[float, int] = (0, 0)
    for entry in git("log", "--topo-order", "--format=%x00%ct", "--name-only", "-z", "--no-renames"):
        if entry.isdecimal():
            # Adjacent Git commits can have the same one-second timestamp.
            latest = (int(entry), latest[1] - 1)
        elif entry:
            times.setdefault(root / entry.lstrip("\n"), latest)
    for entry in git("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"):
        if entry:
            times[root / entry[3:]] = (float("inf"), 0)
    return times


def report(docs: Path, locales: list[str]) -> bool:
    pages = sorted(path for path in docs.rglob("*") if path.is_file() and path.suffix in {".md", ".mdx"})
    originals = {path for path in pages if canonical_page(path) == path}
    translations = {
        locale: {canonical_page(path): path for path in pages if page_locale(path) == locale} for locale in locales
    }
    signatures = {path: heading_signature(path) for path in originals}
    times = modification_times(docs)
    drift = False
    for locale, localized in translations.items():
        translated = originals & localized.keys()
        missing = originals - localized.keys()
        orphaned = localized.keys() - originals
        mismatches = {path for path in translated if signatures[path] != heading_signature(localized[path])}
        stale = {
            path
            for path in translated
            if path in times and localized[path] in times and times[path] > times[localized[path]]
        }
        coverage = len(translated) / len(originals) if originals else 0
        print(f"{locale}: {len(translated)}/{len(originals)} pages ({coverage:.1%})")
        for label, entries in (
            ("heading/anchor mismatch", mismatches),
            ("English updated later", stale),
            ("missing English source", orphaned),
        ):
            for path in sorted(entries):
                print(f"  {label}: {localized[path].relative_to(docs)}")
        drift |= bool(missing or orphaned or mismatches or stale)
    return drift


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--docs-dir", type=Path, default=DOCS)
    parser.add_argument("--locale", choices=TRANSLATION_LOCALES, action="append")
    parser.add_argument("--strict", action="store_true", help="Fail on incomplete coverage or drift")
    args = parser.parse_args()
    docs = args.docs_dir.resolve()
    if not docs.is_dir():
        parser.error(f"documentation directory does not exist: {docs}")
    drift = report(docs, args.locale or list(TRANSLATION_LOCALES))
    return int(args.strict and drift)


if __name__ == "__main__":
    raise SystemExit(main())

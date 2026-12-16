"""Upload screenshots as GitHub.com PR attachments using the authenticated gh CLI."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode, urlsplit

MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


@dataclass(frozen=True)
class Screenshot:
    caption: str
    path: Path
    content_type: str
    digest: str


def parse_screenshot(spec: str) -> Screenshot:
    direct = Path(spec)
    if "=" not in spec or direct.is_file():
        path = direct
        caption = path.stem
    else:
        label, filename = spec.split("=", 1)
        path = Path(filename)
        caption = label or path.stem
    if not path.is_file():
        raise ValueError(f"Screenshot is not a file: {path}")
    if not path.stat().st_size:
        raise ValueError(f"Screenshot is empty: {path}")
    content_type = MIME_TYPES.get(path.suffix.lower())
    if not content_type:
        raise ValueError(f"Unsupported screenshot extension {path.suffix!r}: {path}")
    with path.open("rb") as data:
        digest = hashlib.file_digest(data, "sha256").hexdigest()
    return Screenshot(caption, path, content_type, digest)


def gh(*arguments: str) -> str:
    result = subprocess.run(["gh", *arguments], capture_output=True, text=True, timeout=120)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit status {result.returncode}"
        raise RuntimeError(f"gh {arguments[0]} failed: {detail}")
    return result.stdout.strip()


def repository_name(repo: str | None) -> str:
    if repo is not None and (len(repo.split("/")) != 2 or not all(repo.split("/")) or ":" in repo):
        raise ValueError("--repo must be a GitHub.com owner/name")
    target = (f"github.com/{repo}",) if repo else ()
    response = json.loads(gh("repo", "view", *target, "--json", "nameWithOwner,url"))
    if urlsplit(response["url"]).hostname != "github.com":
        raise ValueError("Attachment uploads require a GitHub.com repository")
    return response["nameWithOwner"]


def upload(screenshot: Screenshot, repository_id: str) -> str:
    query = urlencode(
        {"name": screenshot.path.name, "content_type": screenshot.content_type, "repository_id": repository_id}
    )
    response = json.loads(
        gh(
            "api",
            "--hostname",
            "github.com",
            "--method",
            "POST",
            "-H",
            "Content-Type: application/octet-stream",
            "-H",
            "Accept: application/vnd.github+json",
            f"https://uploads.github.com/user-attachments/assets?{query}",
            "--input",
            str(screenshot.path),
        )
    )
    url = response.get("url") if isinstance(response, dict) else None
    if not isinstance(url, str) or not url.strip():
        raise ValueError("GitHub's attachment response is missing a URL")
    return url


def read_cache(path: Path | None) -> dict[str, dict[str, str]]:
    if path is None or not path.exists():
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not all(
        isinstance(entries, dict) and all(isinstance(url, str) and url.strip() for url in entries.values())
        for entries in document.values()
    ):
        raise ValueError(f"Invalid screenshot upload cache: {path}")
    return document


def write_cache(path: Path, document: dict[str, dict[str, str]]) -> None:
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(document, output, indent=2)
            output.write("\n")
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def upload_all(screenshots: list[Screenshot], repo: str | None, cache_file: Path | None) -> list[dict[str, str]]:
    name = repository_name(repo)
    cache = read_cache(cache_file)
    urls = cache.setdefault(name.lower(), {})
    missing: dict[str, Screenshot] = {}
    for screenshot in screenshots:
        if screenshot.digest not in urls:
            missing.setdefault(screenshot.digest, screenshot)
    if missing:
        repository_id = gh("api", "--hostname", "github.com", f"repos/{name}", "--jq", ".id")
        if not repository_id.isascii() or not repository_id.isdecimal() or int(repository_id) <= 0:
            raise ValueError(f"GitHub returned an invalid repository ID for {name}")
        failures = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            pending = {pool.submit(upload, screenshot, repository_id): screenshot for screenshot in missing.values()}
            for future in as_completed(pending):
                screenshot = pending[future]
                try:
                    urls[screenshot.digest] = future.result()
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                    failures.append(f"{screenshot.path}: {exc}")
        if cache_file is not None and len(failures) < len(missing):
            write_cache(cache_file, cache)
        if failures:
            raise RuntimeError("\n".join(failures))
    return [{"caption": shot.caption, "url": urls[shot.digest]} for shot in screenshots]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("screenshot", metavar="[Caption=]path", nargs="+")
    parser.add_argument("--repo", help="GitHub.com owner/name (default: current repository)")
    parser.add_argument("--cache-file", type=Path, help="Reuse uploads for identical file bytes in this repository")
    parser.add_argument("--json", action="store_true", help="Emit a JSON array of caption/URL pairs")
    args = parser.parse_args(argv)
    try:
        results = upload_all([parse_screenshot(spec) for spec in args.screenshot], args.repo, args.cache_file)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"upload_screenshots: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for item in results:
            caption = item["caption"].replace("\\", "\\\\").replace("[", r"\[").replace("]", r"\]")
            print(f"![{caption}]({item['url']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

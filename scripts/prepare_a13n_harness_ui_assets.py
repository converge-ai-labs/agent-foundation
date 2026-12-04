"""Importable implementation for the Harness UI asset preparation command."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from pathlib import Path

MANIFEST_NAME = "asset-manifest.json"
APP_IMPORT_MAP = "app-importmap.json"
APP_TYPES = "app-sdk-v1.d.ts"
_APP_BRIDGE_FILE = re.compile(r"/assets/app-bridge-v1-[a-zA-Z0-9_-]+\.js")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _verify_app_sdk(source: Path) -> None:
    if not (source / APP_TYPES).is_file() or not (source / APP_TYPES).stat().st_size:
        raise ValueError(f"Harness UI WebUI build is missing {APP_TYPES}: {source}")
    try:
        document = json.loads((source / APP_IMPORT_MAP).read_bytes())
        bridge = document["imports"]["@a13n/harness-ui"]
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Invalid Harness UI {APP_IMPORT_MAP}: {source}") from error
    if not isinstance(bridge, str) or not _APP_BRIDGE_FILE.fullmatch(bridge) or not (source / bridge[1:]).is_file():
        raise ValueError(f"Harness UI import map does not reference a built App bridge: {source}")


def prepare_assets(source: Path, target: Path) -> None:
    source = source.resolve()
    target = target.resolve()
    if not (source / "index.html").is_file():
        raise ValueError(f"Harness UI WebUI build is missing index.html: {source}")

    source_files = sorted(path for path in source.rglob("*") if path.is_file())
    if not source_files:
        raise ValueError(f"Harness UI WebUI build contains no files: {source}")
    if any(path.is_symlink() for path in source.rglob("*")):
        raise ValueError(f"Harness UI WebUI build must not contain symbolic links: {source}")

    _verify_app_sdk(source)

    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    temporary.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(source, temporary)
        files = {path.relative_to(source).as_posix(): _digest(path) for path in source_files}
        manifest = {
            "schema_version": "1",
            "source": "frontend/apps/a13n-harness-ui",
            "files": files,
        }
        (temporary / MANIFEST_NAME).write_text(
            f"{json.dumps(manifest, indent=2, sort_keys=True)}\n",
            encoding="utf-8",
        )
        if target.exists():
            shutil.rmtree(target)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)

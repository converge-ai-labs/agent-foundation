from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

SCRIPTS_DIRECTORY = Path(__file__).parents[1]
sys.path.insert(0, str(SCRIPTS_DIRECTORY))

from prepare_a13n_harness_ui_assets import prepare_assets  # type: ignore[import-not-found]  # noqa: E402

_SDK = {
    "app-importmap.json": b'{"imports":{"@a13n/harness-ui":"/assets/app-bridge-v1-fixture.js"}}',
    "app-sdk-v1.d.ts": b"export declare const bridgeVersion: 1;\n",
    "assets/app-bridge-v1-fixture.js": b"export const bridgeVersion = 1;\n",
}


def _add_sdk(source: Path) -> None:
    for name, content in _SDK.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def test_prepares_deterministic_asset_manifest(tmp_path: Path) -> None:
    index_content = b"<h1>Harness UI</h1>\n"
    script_content = b"console.log('a13n-harness-ui')\n"
    source = tmp_path / "dist"
    source.mkdir()
    (source / "index.html").write_bytes(index_content)
    assets = source / "assets"
    assets.mkdir()
    (assets / "main.js").write_bytes(script_content)
    _add_sdk(source)
    target = tmp_path / "static"

    prepare_assets(source, target)

    manifest = json.loads((target / "asset-manifest.json").read_text(encoding="utf-8"))
    assert manifest == {
        "schema_version": "1",
        "source": "frontend/apps/a13n-harness-ui",
        "files": {
            "assets/main.js": hashlib.sha256(script_content).hexdigest(),
            "index.html": hashlib.sha256(index_content).hexdigest(),
            **{name: hashlib.sha256(content).hexdigest() for name, content in _SDK.items()},
        },
    }


def test_replaces_stale_target_contents(tmp_path: Path) -> None:
    source = tmp_path / "dist"
    source.mkdir()
    (source / "index.html").write_bytes(b"new\n")
    _add_sdk(source)
    target = tmp_path / "static"
    target.mkdir()
    (target / "stale.js").write_bytes(b"stale\n")

    prepare_assets(source, target)

    assert not (target / "stale.js").exists()
    assert (target / "index.html").read_bytes() == b"new\n"


def test_rejects_an_import_map_referencing_missing_bridge(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_bytes(b"index")
    _add_sdk(tmp_path)
    (tmp_path / "assets/app-bridge-v1-fixture.js").unlink()
    with pytest.raises(ValueError, match="does not reference a built App bridge"):
        prepare_assets(tmp_path, tmp_path / "static")

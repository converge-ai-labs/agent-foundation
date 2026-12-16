"""Verify the GitHub CLI attachment request, batching, and retry cache."""

import hashlib
import importlib
import json
import subprocess
from collections import Counter
from pathlib import Path
from threading import Barrier, Event
from urllib.parse import parse_qs, urlsplit

import pytest


@pytest.fixture
def uploader(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root / ".agents/skills/ui-screenshots/scripts"))
    return importlib.import_module("upload_screenshots")


def fake_github(monkeypatch, uploader, *, post):
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        if args[1:3] == ["repo", "view"]:
            name = args[3].removeprefix("github.com/") if args[3].startswith("github.com/") else "Owner/Repo"
            output = json.dumps({"nameWithOwner": name, "url": f"https://github.com/{name}"})
        elif "--method" not in args:
            output = "12345"
        else:
            assert args[-2] == "--input"
            url = urlsplit(args[-3])
            assert url.netloc == "uploads.github.com"
            assert url.path == "/user-attachments/assets"
            query = parse_qs(url.query)
            return post(args, Path(args[-1]), query)
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(uploader.subprocess, "run", run)
    return calls


def accepted(args, stem):
    return subprocess.CompletedProcess(
        args, 0, json.dumps({"url": f"https://github.com/user-attachments/assets/{stem}"}), ""
    )


def test_batch_encodes_query_resolves_repo_once_and_preserves_input_order(tmp_path, monkeypatch, capsys, uploader):
    first = tmp_path / "A+b & café.PNG"
    second = tmp_path / "mobile.jpeg"
    first.write_bytes(b"some PNG bytes")
    second.write_bytes(b"different JPEG bytes")
    matched = Barrier(2)
    finished_second = Event()

    def post(args, path, query):
        assert query == {
            "name": [path.name],
            "content_type": ["image/png" if path == first else "image/jpeg"],
            "repository_id": ["12345"],
        }
        assert "Content-Type: application/octet-stream" in args
        assert "Accept: application/vnd.github+json" in args
        matched.wait(timeout=5)
        if path == first:
            assert "%2B" in args[-3] and "%26" in args[-3] and "%C3%A9" in args[-3]
            assert finished_second.wait(5)
        else:
            finished_second.set()
        return accepted(args, "desktop" if path == first else "mobile")

    calls = fake_github(monkeypatch, uploader, post=post)
    assert uploader.main(["--json", "--repo", "Owner/Repo", f"Desktop={first}", str(second)]) == 0
    assert calls[0][1:] == ["repo", "view", "github.com/Owner/Repo", "--json", "nameWithOwner,url"]
    assert calls[1][1:] == ["api", "--hostname", "github.com", "repos/Owner/Repo", "--jq", ".id"]
    assert len(calls) == 4
    results = json.loads(capsys.readouterr().out)
    assert [(item["caption"], item["url"].rsplit("/", 1)[-1]) for item in results] == [
        ("Desktop", "desktop"),
        ("mobile", "mobile"),
    ]


@pytest.mark.parametrize(("extension", "mime"), [("jpg", "image/jpeg"), ("gif", "image/gif"), ("webp", "image/webp")])
def test_supported_image_types(tmp_path, uploader, extension, mime):
    path = tmp_path / f"image.{extension}"
    path.write_bytes(b"image")
    assert uploader.parse_screenshot(str(path)).content_type == mime


def test_cache_is_scoped_by_repository_and_deduplicates_content(tmp_path, monkeypatch, capsys, uploader):
    shot = tmp_path / "first.png"
    copy = tmp_path / "renamed=desktop.png"
    cache = tmp_path / "uploads.json"
    shot.write_bytes(b"identical")
    copy.write_bytes(shot.read_bytes())
    calls = fake_github(monkeypatch, uploader, post=lambda args, path, query: accepted(args, path.stem))

    assert uploader.main(["--cache-file", str(cache), str(shot), str(copy)]) == 0
    expected = "https://github.com/user-attachments/assets/first"
    digest = hashlib.sha256(b"identical").hexdigest()
    assert json.loads(cache.read_text()) == {"owner/repo": {digest: expected}}
    assert len([call for call in calls if "--method" in call]) == 1
    assert capsys.readouterr().out.splitlines() == [f"![first]({expected})", f"![renamed=desktop]({expected})"]

    calls.clear()
    assert uploader.main(["--cache-file", str(cache), f"Retry [desktop]={copy}"]) == 0
    assert len(calls) == 1 and calls[0][1:3] == ["repo", "view"]
    assert capsys.readouterr().out.strip() == rf"![Retry \[desktop\]]({expected})"

    copy.write_bytes(b"updated")
    assert uploader.main(["--cache-file", str(cache), str(copy)]) == 0
    assert len([call for call in calls if "--method" in call]) == 1
    assert len(json.loads(cache.read_text())["owner/repo"]) == 2

    assert uploader.main(["--repo", "Owner/Other", "--cache-file", str(cache), str(shot)]) == 0
    assert json.loads(cache.read_text())["owner/other"] == {digest: expected}
    assert len([call for call in calls if "--method" in call]) == 2
    assert sorted(path.name for path in tmp_path.iterdir()) == ["first.png", "renamed=desktop.png", "uploads.json"]


@pytest.mark.parametrize(
    ("filename", "content", "error"),
    [
        ("missing.png", None, "not a file"),
        ("empty.png", b"", "empty"),
        ("document.pdf", b"not a screenshot", "Unsupported"),
    ],
)
def test_invalid_input_has_no_github_side_effects(tmp_path, monkeypatch, capsys, uploader, filename, content, error):
    screenshot = tmp_path / filename
    if content is not None:
        screenshot.write_bytes(content)
    calls = fake_github(monkeypatch, uploader, post=pytest.fail)
    assert uploader.main([str(screenshot)]) == 1
    assert not calls
    assert error in capsys.readouterr().err


def test_missing_gh_reports_os_error(tmp_path, monkeypatch, capsys, uploader):
    screenshot = tmp_path / "image.png"
    screenshot.write_bytes(b"image")

    def missing(*args, **kwargs):
        raise FileNotFoundError("gh executable is missing")

    monkeypatch.setattr(uploader.subprocess, "run", missing)
    assert uploader.main([str(screenshot)]) == 1
    assert "gh executable is missing" in capsys.readouterr().err


def test_api_failures_report_each_file_and_keep_successful_uploads(tmp_path, monkeypatch, capsys, uploader):
    shots = [tmp_path / f"{name}.png" for name in ("saved", "denied", "missing-url")]
    cache = tmp_path / "upload-cache.json"
    for shot in shots:
        shot.write_bytes(shot.name.encode())
    retry = False

    def post(args, path, query):
        if not retry and path.stem == "denied":
            return subprocess.CompletedProcess(args, 1, "", "HTTP 403: attachment upload denied")
        if not retry and path.stem == "missing-url":
            return subprocess.CompletedProcess(args, 0, '{"state":"processing"}', "")
        return accepted(args, path.stem)

    calls = fake_github(monkeypatch, uploader, post=post)
    arguments = ["--cache-file", str(cache), *(str(path) for path in shots)]
    assert uploader.main(arguments) == 1
    result = capsys.readouterr()
    assert not result.out
    assert "denied.png: gh api failed: HTTP 403" in result.err
    assert "missing-url.png: GitHub's attachment response is missing a URL" in result.err
    assert len(json.loads(cache.read_text())["owner/repo"]) == 1
    retry = True
    assert uploader.main(arguments) == 0
    assert len(json.loads(cache.read_text())["owner/repo"]) == 3
    assert Counter(Path(call[-1]).stem for call in calls if "--method" in call) == {
        "saved": 1,
        "denied": 2,
        "missing-url": 2,
    }

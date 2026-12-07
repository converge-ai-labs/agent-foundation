"""Browser runtime image routing uses Service ownership and the existing channels."""

import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.k8s_local import IMAGE_INPUTS

ROOT = Path(__file__).parents[2]


def workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())


@pytest.mark.parametrize("name", ["images.yml", "ci-containers.yml"])
def test_browser_image_has_input_filter_and_selectable_matrix(name, tmp_path):
    document = workflow(name)
    steps = document["jobs"]["changes"]["steps"]
    filters = yaml.safe_load(next(step for step in steps if step.get("id") == "filter")["with"]["filters"])
    assert "deploy/docker/images/browser/**" in filters["browser"]
    assert "packages/a13n-service/a13n_service/providers/environment/desktop_guest.py" in filters["browser"]
    matrix = next(step for step in steps if step.get("id") == "matrix")
    output = tmp_path / "output"
    environment = dict(os.environ, GITHUB_EVENT_NAME="push", GITHUB_OUTPUT=str(output))
    environment.update({key: "false" for key in matrix["env"]})
    environment["BROWSER_CHANGED"] = "true"
    subprocess.run(["bash", "-e", "-c", matrix["run"]], env=environment, check=True)
    images = json.loads(output.read_text().removeprefix("images="))
    assert images and all(image["name"].startswith("a13n-browser") for image in images)
    if name == "images.yml":
        assert images[0]["file"] == "deploy/docker/images/browser/Dockerfile"
        assert images[0]["tag"] == "dev"
        assert images[0]["platforms"] == "linux/amd64,linux/arm64"
    else:
        assert {image["runner"] for image in images} == {"ubuntu-24.04", "ubuntu-24.04-arm"}
        assert all(image["check_target"] == "image-check-browser" for image in images)
        tools = document["jobs"]["containers"]["steps"]
        assert any(step.get("uses", "").startswith("astral-sh/setup-uv@") for step in tools)
        assert any(step.get("uses", "").startswith("actions/setup-python@") for step in tools)


def test_browser_latest_workflow_builds_tests_and_publishes_same_artifacts():
    document = workflow("browser-image.yml")
    triggers = document[True]  # PyYAML parses the YAML 1.1 key `on` as True.
    assert {"push", "schedule", "workflow_dispatch"} == triggers.keys()
    # Container CI owns PR build/smoke coverage on both native architectures.
    ci = workflow("ci-containers.yml")
    filters = yaml.safe_load(
        next(step for step in ci["jobs"]["changes"]["steps"] if step.get("id") == "filter")["with"]["filters"]
    )
    for path in triggers["push"]["paths"]:
        assert any(Path(path).full_match(pattern) for pattern in ci[True]["pull_request"]["paths"])
        assert any(Path(path).full_match(pattern) for pattern in filters["browser"])
    assert triggers["push"]["branches"] == ["main"]
    dockerfile = (ROOT / "deploy/docker/images/browser/Dockerfile").read_text()
    sources = [
        Path(source) for line in dockerfile.splitlines() if line.startswith("COPY ") for source in line.split()[1:-1]
    ]
    assert sources
    dev = workflow("images.yml")
    dev_filters = yaml.safe_load(
        next(step for step in dev["jobs"]["changes"]["steps"] if step.get("id") == "filter")["with"]["filters"]
    )
    for source in sources:
        assert any(source.is_relative_to(path) for path in IMAGE_INPUTS["browser"]), source
        assert any(source.full_match(pattern) for pattern in triggers["push"]["paths"]), source
        assert any(source.full_match(pattern) for pattern in dev[True]["push"]["paths"]), source
        assert any(source.full_match(pattern) for pattern in dev_filters["browser"]), source
    concurrency = document["concurrency"]
    assert concurrency["group"] == "browser-image-${{ github.ref }}"
    assert concurrency["cancel-in-progress"] is False
    build = document["jobs"]["build"]
    assert {entry["arch"] for entry in build["strategy"]["matrix"]["include"]} == {"amd64", "arm64"}
    steps = build["steps"]
    commands = [step.get("run", "") for step in steps]
    build_index = next(i for i, command in enumerate(commands) if "docker build --pull --no-cache" in command)
    smoke_index = next(i for i, command in enumerate(commands) if "make image-check-browser" in command)
    push_index = next(i for i, command in enumerate(commands) if "docker push" in command)
    assert build_index < smoke_index < push_index
    assert "a13n-browser:ci" in commands[build_index] and "a13n-browser:ci" in commands[smoke_index]
    assert "docker tag a13n-browser:ci" in commands[push_index]
    assert "github.ref == 'refs/heads/main'" in steps[push_index]["if"]
    publish = document["jobs"]["publish"]
    assert publish["needs"] == "build" and "github.ref == 'refs/heads/main'" in publish["if"]
    manifest = next(step["run"] for step in publish["steps"] if "imagetools create" in step.get("run", ""))
    assert '"$IMAGE:$tag-amd64" "$IMAGE:$tag-arm64"' in manifest
    assert "github.run_id" in manifest and "github.run_attempt" in manifest
    assert '"$IMAGE:latest"' in manifest
    # Git recursively matches a directory pathspec; GitHub's push filter spells it `dir/**`.
    diff_line = manifest.split("if git diff --quiet", 1)[1].split("; then", 1)[0]
    pathspecs = shlex.split(diff_line.replace("\\\n", " "))
    assert pathspecs[:3] == ["$GITHUB_SHA", "FETCH_HEAD", "--"]
    assert pathspecs[3:] == [p.removesuffix("/**") for p in triggers["push"]["paths"]]


@pytest.mark.parametrize(
    ("changed", "outcome"),
    [
        (None, "publish"),
        ("docs/changes.md", "publish"),
        ("deploy/docker/images/browser/Dockerfile", "skip"),
        ("packages/a13n-harness/a13n_harness/capabilities/browser/randr.py", "skip"),
        (None, "git-error"),
    ],
)
def test_browser_manifest_only_skips_when_browser_inputs_are_stale(tmp_path, changed, outcome):
    upstream = tmp_path / "upstream"
    checkout = tmp_path / "checkout"
    upstream.mkdir()
    checkout.mkdir()

    def git(repo, *args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git(upstream, "init", "--template=", "--initial-branch=main")
    git(upstream, "config", "user.email", "ci@example.invalid")
    git(upstream, "config", "user.name", "CI Test")
    git(upstream, "config", "commit.gpgsign", "false")
    git(upstream, "commit", "--allow-empty", "-m", "Build revision")
    built = git(upstream, "rev-parse", "HEAD")
    if changed:
        path = upstream / changed
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("change\n")
        git(upstream, "add", changed)
        git(upstream, "commit", "-m", "Advance main")
    # Match checkout@v6: fetch only the run SHA into the main remote-tracking ref.
    git(checkout, "init", "--template=")
    git(checkout, "remote", "add", "origin", upstream.as_uri())
    git(checkout, "fetch", "--depth=1", "origin", f"+{built}:refs/remotes/origin/main")
    git(checkout, "checkout", "-B", "main", "refs/remotes/origin/main")

    steps = workflow("browser-image.yml")["jobs"]["publish"]["steps"]
    run = next(step["run"] for step in steps if "imagetools create" in step.get("run", ""))
    run = run.replace("${{ github.run_id }}", "123").replace("${{ github.run_attempt }}", "2")
    result = subprocess.run(
        ["bash", "-e", "-c", 'docker() { printf "%s\\n" "$*"; }\n' + run],
        cwd=checkout,
        env={**os.environ, "GITHUB_SHA": "missing-revision" if outcome == "git-error" else built, "IMAGE": "browser"},
        text=True,
        capture_output=True,
    )
    if outcome == "git-error":
        assert result.returncode not in (0, 1)
        assert result.stdout == ""
    else:
        assert result.returncode == 0, result.stderr
        if outcome == "publish":
            assert result.stdout.strip() == (
                "buildx imagetools create -t browser:build-123-2 -t browser:latest "
                "browser:build-123-2-amd64 browser:build-123-2-arm64"
            )
        else:
            assert result.stdout.strip() == "Skipping stale build; browser image inputs changed on main"

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import release_images  # noqa: E402
from release_version import parse_release_version  # noqa: E402

SERVICE = "example.test/a13n-service"
SANDBOX = "example.test/a13n-sandbox"
REVISION = "a" * 40
SANDBOX_VARIANTS = [
    ("latest", "", "standard", "slim"),
    ("slim", "-slim", "slim", "slim"),
    ("desktop", "-desktop", "desktop", "default"),
    ("vm", "-vm", "standard", "vm"),
    ("slim-vm", "-slim-vm", "slim", "vm"),
    ("desktop-vm", "-desktop-vm", "desktop", "vm"),
]


class Registry:
    def __init__(self) -> None:
        self.tags: dict[str, dict] = {}
        self.digests: dict[str, dict] = {}
        self.move_after_read: dict[str, dict] = {}
        self.writes: list[str] = []
        self.fail_write: str | None = None
        self.read_errors: dict[str, str] = {}
        self.inspect_count = 0

    @staticmethod
    def raw(document: dict) -> bytes:
        return json.dumps({k: v for k, v in document["manifest"].items() if k != "digest"}).encode()

    def add(
        self,
        tag: str,
        version: str,
        revision: str = REVISION,
        variant: tuple[str, str] | None = None,
        *,
        architectures: tuple[str, ...] = ("amd64", "arm64"),
    ) -> dict:
        platforms = [{"os": "linux", "architecture": arch} for arch in architectures]
        labels = {
            "org.opencontainers.image.version": version,
            "org.opencontainers.image.revision": revision,
        }
        if variant is not None:
            labels["ai.a13n.sandbox.variant"], labels["ai.a13n.envd.variant"] = variant
        document = {
            "manifest": {
                "annotations": {"test.index": str(len(self.digests))},
                "manifests": [
                    *({"platform": platform} for platform in platforms),
                    {"platform": {"os": "unknown", "architecture": "unknown"}},
                ],
            },
            "image": {f"linux/{p['architecture']}": {**p, "config": {"Labels": labels.copy()}} for p in platforms},
        }
        digest = f"sha256:{hashlib.sha256(self.raw(document)).hexdigest()}"
        document["manifest"]["digest"] = digest
        self.tags[tag] = document
        self.digests[f"{tag.rpartition(':')[0]}@{digest}"] = document
        return document

    def run(self, args: list[str], **kwargs) -> subprocess.CompletedProcess[bytes]:
        assert args[:3] == ["docker", "buildx", "imagetools"]
        if args[3] == "inspect":
            self.inspect_count += 1
            reference = args[-1]
            if reference in self.read_errors:
                return subprocess.CompletedProcess(args, 1, b"", self.read_errors[reference].encode())
            document = (self.digests if "@" in reference else self.tags).get(reference)
            if document is None:
                return subprocess.CompletedProcess(args, 1, b"", f"ERROR: {reference}: not found\n".encode())
            replacement = self.move_after_read.pop(reference, None)
            if replacement is not None:
                self.tags[reference] = replacement
            if args[4:-1] == ["--raw"]:
                return subprocess.CompletedProcess(args, 0, self.raw(document), b"")
            assert args[4:-1] == ["--format", "{{json .}}"]
            # Buildx may load the new tag's image configs after resolving the old index.
            metadata = document if replacement is None else {**document, "image": replacement["image"]}
            return subprocess.CompletedProcess(args, 0, json.dumps(metadata).encode(), b"")
        assert args[3:5] == ["create", "--tag"]
        tag, source = args[5:]
        if tag == self.fail_write:
            assert kwargs["check"]
            raise subprocess.CalledProcessError(1, args)
        self.tags[tag] = self.digests[source]  # Only an immutable reference is a valid source.
        self.writes.append(tag)
        return subprocess.CompletedProcess(args, 0, b"", b"")


@pytest.fixture
def registry(monkeypatch: pytest.MonkeyPatch) -> Registry:
    fake = Registry()
    monkeypatch.setattr(release_images.subprocess, "run", fake.run)
    return fake


def _promote(version: str, *, sandbox: bool = False) -> bool:
    return release_images.promote(
        SANDBOX if sandbox else SERVICE, parse_release_version(version), REVISION, sandbox=sandbox
    )


def test_adopt_existing_service_latest_without_overwriting_newer_or_equal_version(registry: Registry) -> None:
    old = registry.add(f"{SERVICE}:1.9.9", "1.9.9")
    current = registry.add(f"{SERVICE}:latest", "1.10.0")  # Legacy alias exists before this workflow is deployed.
    assert not _promote("1.9.9")
    assert registry.tags[f"{SERVICE}:latest"] is current
    assert registry.writes == []

    newest = registry.add(f"{SERVICE}:1.10.1", "1.10.1")
    assert _promote("1.10.1") and _promote("1.10.1")
    assert registry.tags[f"{SERVICE}:latest"] is newest
    assert registry.tags[f"{SERVICE}:1.9.9"] is old
    assert registry.writes == [f"{SERVICE}:latest"]


@pytest.mark.parametrize("original_valid", [False, True])
def test_promotion_verifies_the_digest_it_resolved_even_when_the_exact_tag_moves(
    registry: Registry, original_valid: bool
) -> None:
    tag = f"{SERVICE}:1.2.3"
    stale_revision = "b" * 40
    original = registry.add(tag, "1.2.3", REVISION if original_valid else stale_revision)
    moved = registry.add(f"{SERVICE}:replaced", "1.2.3", stale_revision if original_valid else REVISION)
    registry.move_after_read[tag] = moved

    if original_valid:
        assert _promote("1.2.3")
        assert registry.tags[f"{SERVICE}:latest"] is original
    else:
        with pytest.raises(ValueError, match="expected 1\\.2\\.3 at"):
            _promote("1.2.3")
        assert registry.writes == []
    assert registry.tags[tag] is moved


def test_template_guard_rechecks_current_alias_after_an_older_noop_or_retry(registry: Registry) -> None:
    registry.add(f"{SERVICE}:1.4.0", "1.4.0")
    registry.add(f"{SERVICE}:1.3.0", "1.3.0")
    assert _promote("1.3.0")
    assert release_images.service_is_current(SERVICE, parse_release_version("1.3.0"), REVISION)
    assert _promote("1.4.0")
    assert not _promote("1.3.0")
    assert not release_images.service_is_current(SERVICE, parse_release_version("1.3.0"), REVISION)
    assert release_images.service_is_current(SERVICE, parse_release_version("1.4.0"), REVISION)


def test_equal_version_alias_at_different_digest_is_not_replaced(registry: Registry) -> None:
    registry.add(f"{SERVICE}:1.10.0", "1.10.0")
    registry.add(f"{SERVICE}:latest", "1.10.0")
    with pytest.raises(ValueError, match="different digest"):
        _promote("1.10.0")
    assert registry.writes == []


def test_rc_does_not_read_or_write_stable_aliases(registry: Registry) -> None:
    for sandbox in (False, True):
        assert not _promote("1.11.0-rc.1", sandbox=sandbox)
    assert registry.inspect_count == 0
    assert registry.writes == []


def test_first_service_promotion_distinguishes_absence_from_registry_failure(registry: Registry) -> None:
    latest = f"{SERVICE}:latest"
    exact = registry.add(f"{SERVICE}:1.2.3", "1.2.3")
    registry.read_errors[latest] = "ERROR: lookup failed: 401 Unauthorized"
    with pytest.raises(ValueError, match="401 Unauthorized"):
        _promote("1.2.3")
    assert registry.writes == []
    del registry.read_errors[latest]
    assert _promote("1.2.3")
    assert registry.tags[latest] is exact


def test_sandbox_promotes_all_six_verified_digests_and_resumes_after_partial_write(
    registry: Registry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    targets = {}
    for alias, suffix, tooling, daemon in SANDBOX_VARIANTS:
        tag = f"{SANDBOX}:{alias}"
        registry.add(tag, "1.9.0", variant=(tooling, daemon))
        registry.add(f"{SANDBOX}:1.9.1{suffix}", "1.9.1", variant=(tooling, daemon))
        targets[tag] = registry.add(f"{SANDBOX}:1.10.0{suffix}", "1.10.0", variant=(tooling, daemon))

    # The older job promoted its aliases, but its metadata write did not complete.
    assert _promote("1.9.1", sandbox=True)
    registry.writes.clear()
    registry.fail_write = f"{SANDBOX}:vm"
    with pytest.raises(subprocess.CalledProcessError):
        _promote("1.10.0", sandbox=True)
    writes = registry.writes.copy()
    assert writes == [f"{SANDBOX}:{alias}" for alias in ("latest", "slim", "desktop")]
    # A fresh attempt at the older job must not reuse its previous success.
    output = tmp_path / "rerun-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(sys, "argv", ["release_images.py", "promote", SANDBOX, "1.9.1", REVISION, "--sandbox"])
    release_images.main()
    assert output.read_text() == "promoted=false\n"
    assert registry.writes == writes

    registry.fail_write = None
    assert _promote("1.10.0", sandbox=True)
    assert _promote("1.10.0", sandbox=True)
    assert registry.writes == list(targets)
    assert all(registry.tags[alias] is exact for alias, exact in targets.items())


@pytest.mark.parametrize("invalid", ["missing", "single platform", "different revision", "different variant"])
def test_sandbox_preflights_every_variant_before_writing_any_alias(registry: Registry, invalid: str) -> None:
    for _, suffix, tooling, daemon in SANDBOX_VARIANTS[:-1]:
        registry.add(f"{SANDBOX}:1.2.3{suffix}", "1.2.3", variant=(tooling, daemon))
    if invalid != "missing":
        revision = "stale" if invalid == "different revision" else REVISION
        daemon = "default" if invalid == "different variant" else "vm"
        architectures = ("amd64",) if invalid == "single platform" else ("amd64", "arm64")
        registry.add(f"{SANDBOX}:1.2.3-desktop-vm", "1.2.3", revision, ("desktop", daemon), architectures=architectures)
    with pytest.raises(ValueError, match=r"1\.2\.3-desktop-vm"):
        _promote("1.2.3", sandbox=True)
    assert registry.writes == []


def test_exact_rejects_disagreement_between_platform_configurations(registry: Registry) -> None:
    ref = f"{SERVICE}:1.2.3"
    exact = registry.add(ref, "1.2.3")
    exact["image"]["linux/arm64"]["config"]["Labels"]["org.opencontainers.image.version"] = "1.2.2"
    with pytest.raises(ValueError, match="configurations must agree"):
        release_images.verify_exact(ref, parse_release_version("1.2.3"), REVISION)


@pytest.mark.parametrize("version", ["1.2.3", "1.2.3-rc.2"])
def test_envd_build_matrix_resolves_all_exact_variant_tags(tmp_path: Path, version: str) -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/release-a13n-envd.yml").read_text())
    job = workflow["jobs"]["publish-image"]
    script = next(step["run"] for step in job["steps"] if step.get("id") == "image-tag")
    output = tmp_path / "output"
    for item in job["strategy"]["matrix"]["include"]:
        env = {
            **os.environ,
            "VERSION": version,
            "SANDBOX_IMAGE": SANDBOX,
            "GITHUB_OUTPUT": str(output),
            "VARIANT": item["variant"],
            "ENVD_VARIANT": item["envd-variant"],
        }
        subprocess.run(["bash", "-e", "-c", script], cwd=ROOT, env=env, check=True)
    assert set(output.read_text().splitlines()) == {
        f"reference={SANDBOX}:{version}{suffix}" for _, suffix, _, _ in SANDBOX_VARIANTS
    }


@pytest.mark.parametrize(
    "event,revision,expected",
    [
        ("push", None, "present=false"),
        ("workflow_dispatch", REVISION, "present=true"),
        ("workflow_dispatch", None, None),
        ("workflow_dispatch", "b" * 40, None),
    ],
)
def test_service_resume_verifies_original_exact_images_without_building(
    tmp_path: Path, event: str, revision: str | None, expected: str | None
) -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/release-a13n-service.yml").read_text())
    script = next(step["run"] for step in workflow["jobs"]["publish-image"]["steps"] if step.get("id") == "exact")
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/bin/bash\n"
        'if [[ -f "$REGISTRY_RESPONSE" ]]; then\n'
        '  if [[ "$4" == --raw ]]; then cat "$REGISTRY_RESPONSE.raw"; else cat "$REGISTRY_RESPONSE"; fi\n'
        "  exit\n"
        "fi\n"
        'printf "ERROR: %s: not found\\n" "${!#}" >&2\nexit 1\n'
    )
    docker.chmod(0o755)
    output = tmp_path / "output"
    response = tmp_path / "response"
    if revision is not None:
        document = Registry().add(f"{SERVICE}:1.2.3", "1.2.3", revision)
        response.write_text(json.dumps(document))
        response.with_suffix(".raw").write_bytes(Registry.raw(document))
    for image in (SERVICE, "example.test/a13n-browser"):
        env = {
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_EVENT_NAME": event,
            "IMAGE": image,
            "VERSION": "1.2.3",
            "REVISION": REVISION,
            "GITHUB_OUTPUT": str(output),
            "REGISTRY_RESPONSE": str(response),
        }
        result = subprocess.run(["bash", "-e", "-c", script], cwd=ROOT, env=env, capture_output=True, text=True)
        assert (result.returncode == 0) is (expected is not None), result.stderr
    if expected is None:
        assert not output.exists()
    else:
        assert output.read_text().splitlines() == [expected, expected]


@pytest.mark.parametrize("component", ["a13n-service", "a13n-envd"])
@pytest.mark.parametrize("draft", ["false", "true"])
def test_unpublished_github_release_fails_the_release_job(tmp_path: Path, component: str, draft: str) -> None:
    workflow = yaml.safe_load((ROOT / f".github/workflows/release-{component}.yml").read_text())
    script = next(
        step["run"] for step in workflow["jobs"]["create-release"]["steps"] if "--json isDraft" in step.get("run", "")
    )
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/sh\n[ "$1" = release ] && [ "$2" = view ] || exit 1\nprintf "%s\\n" "$DRAFT"\n')
    gh.chmod(0o755)
    tag = f"release/{component}-v1.2.3"
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "DRAFT": draft,
        "GITHUB_REF_NAME": tag,
        "RELEASE_TAG": tag,
        "GITHUB_REPOSITORY": "example/af",
    }
    result = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
    assert (result.returncode == 0) == (draft == "false")

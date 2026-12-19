"""Verify exact release images and promote stable tags without rebuilding manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from release_version import ReleaseVersion, parse_release_version

_BUILDX = ["docker", "buildx", "imagetools"]
_PLATFORMS = {("linux", "amd64"), ("linux", "arm64")}


@dataclass(frozen=True)
class Image:
    digest: str
    version: ReleaseVersion
    revision: str
    sandbox_variant: tuple[str | None, str | None]


# Values pair the exact tag suffix with the stable alias. The matrix selects the
# binary flavor independently of which tooling is installed in the image.
_SANDBOX_TAGS = {
    ("standard", "slim"): ("", "latest"),
    ("slim", "slim"): ("-slim", "slim"),
    ("desktop", "default"): ("-desktop", "desktop"),
    ("standard", "vm"): ("-vm", "vm"),
    ("slim", "vm"): ("-slim-vm", "slim-vm"),
    ("desktop", "vm"): ("-desktop-vm", "desktop-vm"),
}


def _buildx_inspect(reference: str, *options: str, allow_missing: bool = False) -> bytes | None:
    result = subprocess.run([*_BUILDX, "inspect", *options, reference], capture_output=True, check=False)
    if result.returncode:
        error = result.stderr.decode(errors="replace").strip()
        # Buildx/containerd reports a missing reference with this exact diagnostic.
        # A failed auth request or a missing blob/child manifest is not a missing tag.
        if allow_missing and error == f"ERROR: {reference}: not found":
            return None
        raise ValueError(f"Cannot inspect {reference}: {error}")
    return result.stdout


def _tag_digest(reference: str, *, allow_missing: bool = False) -> str | None:
    raw = _buildx_inspect(reference, "--raw", allow_missing=allow_missing)
    return f"sha256:{hashlib.sha256(raw).hexdigest()}" if raw is not None else None


def _inspect(reference: str, *, allow_missing: bool = False) -> Image | None:
    digest = _tag_digest(reference, allow_missing=allow_missing)
    if digest is None:
        return None
    # Buildx resolves the manifest and the image configurations separately. Pin
    # both lookups so a tag move cannot pair one index with another's labels.
    repository, _, _ = reference.rpartition(":")
    pinned = f"{repository}@{digest}"
    metadata = _buildx_inspect(pinned, "--format", "{{json .}}")
    assert metadata is not None  # A missing digest is an error.
    try:
        document = json.loads(metadata)
        if document["manifest"]["digest"] != digest:
            raise ValueError(f"expected resolved digest {digest}")
        descriptors = document["manifest"]["manifests"]
        platforms = [
            (platform.get("os"), platform.get("architecture"))
            for entry in descriptors
            if (platform := entry.get("platform"))
        ]
        if any(platforms.count(platform) != 1 for platform in _PLATFORMS):
            raise ValueError("expected a multiarch digest with one linux/amd64 and one linux/arm64 manifest")

        labels = {
            platform: config["config"]["Labels"]
            for config in document["image"].values()
            if (platform := (config.get("os"), config.get("architecture"))) in _PLATFORMS
        }
        identities = {
            (
                label["org.opencontainers.image.version"],
                label["org.opencontainers.image.revision"],
                label.get("ai.a13n.sandbox.variant"),
                label.get("ai.a13n.envd.variant"),
            )
            for label in labels.values()
        }
        if labels.keys() != _PLATFORMS or len(identities) != 1:
            raise ValueError("the two image configurations must agree on the release identity")
        version, revision, tooling, daemon = identities.pop()
        return Image(digest, parse_release_version(version), revision, (tooling, daemon))
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError(f"Invalid release image {reference}: {error}") from error


def verify_exact(
    reference: str,
    version: ReleaseVersion,
    revision: str,
    sandbox_variant: tuple[str, str] | None = None,
    *,
    allow_missing: bool = False,
) -> Image | None:
    image = _inspect(reference, allow_missing=allow_missing)
    if image is None:
        return None
    if image.version != version or image.revision != revision:
        raise ValueError(
            f"{reference} has identity {image.version.canonical} at {image.revision}; "
            f"expected {version.canonical} at {revision}"
        )
    if sandbox_variant is not None and image.sandbox_variant != sandbox_variant:
        raise ValueError(f"{reference} has sandbox variants {image.sandbox_variant}; expected {sandbox_variant}")
    return image


def promote(repository: str, version: ReleaseVersion, revision: str, *, sandbox: bool) -> bool:
    if version.is_prerelease:
        return False

    # The workflow's concurrency group serializes all writers for this channel.
    # The highest existing alias is the floor for the entire set, including when
    # a previous attempt updated only a prefix of the sandbox aliases.
    tags = _SANDBOX_TAGS if sandbox else {None: ("", "latest")}
    pending: list[tuple[str, str]] = []
    aliases = {alias: _inspect(f"{repository}:{alias}", allow_missing=True) for _, alias in tags.values()}
    for alias, current in aliases.items():
        if current is not None and current.version.is_prerelease:
            raise ValueError(f"{repository}:{alias} has an RC version in a stable tag")
    for current in aliases.values():
        if current is not None and current.version.precedence_key > version.precedence_key:
            print(f"Keeping {repository} stable tags: {current.version.canonical} is newer than {version.canonical}")
            return False

    for variant, (suffix, alias) in tags.items():
        source = verify_exact(f"{repository}:{version.canonical}{suffix}", version, revision, variant)
        assert source is not None  # A missing exact tag is an error.
        reference = f"{repository}:{alias}"
        current = aliases[alias]
        if current is not None and current.version == version:
            if current.digest != source.digest:
                raise ValueError(f"{reference} already identifies {version.canonical} with a different digest")
        else:
            pending.append((reference, source.digest))

    # Preflight every variant before writing any tags. A single index source is
    # copied byte-for-byte by Buildx, including its attestation descriptors.
    for reference, digest in pending:
        subprocess.run([*_BUILDX, "create", "--tag", reference, f"{repository}@{digest}"], check=True)
        if _tag_digest(reference) != digest:
            raise ValueError(f"{reference} did not resolve to the promoted digest {digest}")
    return True


def service_is_current(repository: str, version: ReleaseVersion, revision: str) -> bool:
    latest = _inspect(f"{repository}:latest", allow_missing=True)
    if latest is None or latest.version != version or latest.revision != revision:
        return False
    return _tag_digest(f"{repository}:{version.canonical}") == latest.digest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sandbox_tag = commands.add_parser("sandbox-tag")
    sandbox_tag.add_argument("version")
    sandbox_tag.add_argument("tooling")
    sandbox_tag.add_argument("daemon")
    verify = commands.add_parser("verify")
    verify.add_argument("reference")
    verify.add_argument("version")
    verify.add_argument("revision")
    verify.add_argument("--sandbox-variant", nargs=2)
    verify.add_argument("--allow-missing", action="store_true")
    promotion = commands.add_parser("promote")
    promotion.add_argument("repository")
    promotion.add_argument("version")
    promotion.add_argument("revision")
    promotion.add_argument("--sandbox", action="store_true")
    current_service = commands.add_parser("check-service-latest")
    current_service.add_argument("repository")
    current_service.add_argument("version")
    current_service.add_argument("revision")
    args = parser.parse_args()

    try:
        version = parse_release_version(args.version)
        if args.command == "sandbox-tag":
            suffix, _ = _SANDBOX_TAGS[args.tooling, args.daemon]
            print(f"{version.canonical}{suffix}")
            return
        if args.command == "verify":
            variant = args.sandbox_variant
            image = verify_exact(
                args.reference,
                version,
                args.revision,
                (variant[0], variant[1]) if variant else None,
                allow_missing=args.allow_missing,
            )
            if image is not None:
                print(f"Verified {args.reference} at {image.digest}")
            output = f"present={'true' if image is not None else 'false'}"
        elif args.command == "promote":
            promoted = promote(args.repository, version, args.revision, sandbox=args.sandbox)
            output = f"promoted={'true' if promoted else 'false'}"
        else:
            current = service_is_current(args.repository, version, args.revision)
            output = f"current={'true' if current else 'false'}"
        if output_path := os.environ.get("GITHUB_OUTPUT"):
            with Path(output_path).open("a", encoding="utf-8") as stream:
                print(output, file=stream)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()

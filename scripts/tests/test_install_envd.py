from __future__ import annotations

import functools
import hashlib
import io
import os
import shutil
import subprocess
import tarfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

INSTALLER = Path(__file__).parents[1] / "install-a13n-envd.sh"
pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX shell required")
BINARY = b"#!/bin/sh\nprintf 'a13n-envd 0.0.6\\n'\n"


_STUB_CURL = """#!/bin/sh
set -eu
out=""
url=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        -o|-O)
            out="$2"
            shift 2
            ;;
        https://*)
            url="$1"
            shift
            ;;
        *)
            shift
            ;;
    esac
done
[ -n "$url" ] && [ -n "$out" ] || exit 1
printf '%s\\n' "$url" >> "$FIXTURES/requests"
case "$url" in
    https://api.github.com/*|https://api.github.com)
        printf 'Unexpected GitHub API request\\n' >&2
        exit 1
        ;;
esac
path="${url#https://}"
path="${path#*/}"
name="${path##*/}"
name="${name%%\\?*}"
[ -f "$FIXTURES/$name" ] || exit 1
cat "$FIXTURES/$name" > "$out"
"""


@functools.cache
def _archive_bytes(version: str, bad: str) -> tuple[bytes, str]:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        names = ["a13n-envd", "LICENSE"]
        if bad == "traversal":
            names.append("../outside")
        if bad == "duplicate":
            names.append("a13n-envd")
        if bad == "missing":
            names.remove("a13n-envd")
        for name in names:
            data = BINARY.replace(b"0.0.6", version.encode()) if name == "a13n-envd" else b"license\n"
            entry = tarfile.TarInfo(name)
            if name == "a13n-envd" and bad in {"symlink", "hardlink"}:
                entry.type = tarfile.SYMTYPE if bad == "symlink" else tarfile.LNKTYPE
                entry.linkname = "LICENSE"
                tar.addfile(entry)
            else:
                if bad == "empty" and name == "a13n-envd":
                    data = b""
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))
    payload = buf.getvalue()
    return payload, hashlib.sha256(payload).hexdigest()


def release(
    fixtures: Path,
    version: str = "0.0.6",
    target: str = "x86_64-unknown-linux-gnu",
    *,
    bad: str = "",
    variant: str = "default",
) -> Path:
    suffix = "" if variant == "default" else f"-{variant}"
    archive = fixtures / f"a13n-envd-{version}-{target}{suffix}.tar.gz"
    payload, digest = _archive_bytes(version, bad)
    archive.write_bytes(payload)
    # Match release-a13n-envd.yml: find . ... | xargs -0 sha256sum.
    (fixtures / "SHA256SUMS").write_text(f"{digest}  ./{archive.name}\n")
    return archive


@pytest.fixture(scope="module")
def shared_commands(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("install-envd-stubs")
    dispatcher = root / "_dispatch"
    dispatcher.write_text(
        "#!/bin/sh\n"
        'case "${0##*/}" in\n'
        "  curl|wget)\n" + _STUB_CURL.removeprefix("#!/bin/sh\n") + "    ;;\n"
        "  uname)\n"
        '    case "$1" in -s) echo "$MOCK_OS" ;; -m) echo "$MOCK_ARCH" ;; esac\n'
        "    ;;\n"
        "  id)\n"
        "    echo 1000\n"
        "    ;;\n"
        "  mv)\n"
        "    exit 1\n"
        "    ;;\n"
        "esac\n"
    )
    dispatcher.chmod(0o755)
    subprocess.run([str(dispatcher)], capture_output=True, check=False)

    default = root / "default"
    default.mkdir()
    for name in ("curl", "uname", "id"):
        (default / name).symlink_to(dispatcher)

    failing_mv = root / "failing-mv"
    failing_mv.mkdir()
    (failing_mv / "mv").symlink_to(dispatcher)

    minimal_dirs: dict[str, Path] = {"default": default, "failing_mv": failing_mv}
    for downloader in ("curl", "wget"):
        minimal = root / f"minimal-{downloader}"
        minimal.mkdir()
        (minimal / downloader).symlink_to(dispatcher)
        (minimal / "uname").symlink_to(dispatcher)
        (minimal / "id").symlink_to(dispatcher)
        for name in (
            "sh",
            "cat",
            "tar",
            "gzip",
            "sha256sum",
            "awk",
            "grep",
            "mkdir",
            "mktemp",
            "chmod",
            "mv",
            "rm",
            "wc",
            "tr",
        ):
            target = shutil.which(name)
            if target is not None:
                (minimal / name).symlink_to(target)
        minimal_dirs[downloader] = minimal
    return minimal_dirs


def _make_installer(base: Path, shared_commands: dict[str, Path]):
    """Use real tar/checksum/mv and fake only remote responses and host identity."""
    commands = base / "commands"
    commands.mkdir()
    fixtures = base / "releases"
    fixtures.mkdir()
    home = base / "home"
    home.mkdir()
    destination = base / "bin"
    default_commands = shared_commands["default"]
    env = {key: value for key, value in os.environ.items() if not key.startswith("A13N_ENVD_")}
    env.update(
        PATH=f"{commands}{os.pathsep}{default_commands}{os.pathsep}{os.environ['PATH']}",
        HOME=str(home),
        SHELL="/bin/bash",
        XDG_CONFIG_HOME=str(home / ".config"),
        ZDOTDIR=str(home),
        A13N_ENVD_INSTALL_DIR=str(destination),
        FIXTURES=str(fixtures),
        MOCK_OS="Linux",
        MOCK_ARCH="x86_64",
    )

    def run(*args: str, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(INSTALLER), *args],
            env=env | environment,
            text=True,
            capture_output=True,
            check=False,
            timeout=20,
        )

    return run, fixtures, destination, home, commands


def _execute_scenario(name: str, params: dict[str, Any], base: Path, shared_commands: dict[str, Path]) -> Any:
    run, fixtures, destination, home, _commands = _make_installer(base, shared_commands)

    if name == "test_install_without_python_jq_or_other_downloader":
        downloader, variant, pinned = params["downloader"], params["variant"], params["pinned"]
        release(fixtures, variant=variant)
        (fixtures / "stable.txt").write_text("0.0.6\n")
        minimal = shared_commands[downloader]
        args = ("--version", "0.0.6") if pinned else ()
        result = run(*args, "--variant", variant, PATH=str(minimal))
        return result, destination, minimal

    if name == "test_wrong_binary_version_preserves_existing_install":
        archive = release(fixtures, version="0.0.5")
        renamed = fixtures / archive.name.replace("0.0.5", "0.0.6")
        archive.rename(renamed)
        (fixtures / "SHA256SUMS").write_text(f"{hashlib.sha256(renamed.read_bytes()).hexdigest()}  {renamed.name}\n")
        destination.mkdir()
        (destination / "a13n-envd").write_bytes(b"previous")
        return run("--version", "0.0.6"), destination

    if name == "test_install_and_replace_without_path_mutation":
        system, machine, target = params["system"], params["machine"], params["target"]
        release(fixtures, target=target)
        destination.mkdir()
        (destination / "a13n-envd").write_bytes(b"old binary")
        results = []
        for _ in range(2):
            result = run("--version", "0.0.6", MOCK_OS=system, MOCK_ARCH=machine)
            results.append(
                (
                    result,
                    (destination / "a13n-envd").read_bytes(),
                    (destination / "a13n-envd").stat().st_mode & 0o777,
                    list(destination.glob(".a13n-envd.*")),
                )
            )
        return results, fixtures, home

    if name == "test_variant_selects_separate_asset":
        variant, use_flag = params["variant"], params["use_flag"]
        release(fixtures, variant=variant)
        args = ("--variant", variant) if use_flag else ()
        result = run("--version", "0.0.6", *args, A13N_ENVD_VARIANT="default" if use_flag else variant)
        return result, fixtures, destination

    if name == "test_invalid_variant_fails_before_download":
        variant, system = params["variant"], params["system"]
        return run("--version", "0.0.6", "--variant", variant, MOCK_OS=system), fixtures, destination

    if name == "test_default_version_reads_only_the_component_stable_pointer":
        release(fixtures)
        (fixtures / "stable.txt").write_text(params["response"])
        return run(), fixtures, destination

    if name == "test_invalid_stable_pointer_preserves_existing_binary_without_api_fallback":
        (fixtures / "stable.txt").write_bytes(params["response"].encode())
        destination.mkdir()
        (destination / "a13n-envd").write_bytes(b"previous")
        return run(), fixtures, destination

    if name == "test_missing_stable_pointer_does_not_fall_back_to_the_api":
        return run(), fixtures, destination

    if name == "test_explicit_rc_and_flags_override_environment":
        release(fixtures, version="0.0.6-rc.1")
        result = run(
            "--version",
            "0.0.6-rc.1",
            "--install-dir",
            str(destination),
            "--no-add-to-path",
            A13N_ENVD_VERSION="bad",
            A13N_ENVD_INSTALL_DIR="relative",
            A13N_ENVD_ADD_TO_PATH="bad",
        )
        return result, fixtures, home

    if name == "test_environment_version_and_default_nonroot_directory":
        release(fixtures)
        return run(A13N_ENVD_INSTALL_DIR="", A13N_ENVD_VERSION="0.0.6"), home

    if name == "test_invalid_versions_fail_before_download":
        return run("--version", params["version"]), fixtures, destination

    if name == "test_invalid_arguments":
        return run(*params["args"]), fixtures, destination

    if name == "test_checksum_filename_markers":
        archive = release(fixtures)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (fixtures / "SHA256SUMS").write_text(f"{digest}  {params['prefix']}{archive.name}\n")
        return run("--version", "0.0.6"), destination

    if name == "test_checksum_filename_requires_exact_asset":
        archive = release(fixtures)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (fixtures / "SHA256SUMS").write_text(f"{digest}  {params['prefix']}{archive.name}\n")
        return run("--version", "0.0.6"), destination

    if name == "test_checksum_failure_preserves_existing_binary":
        bad, prefix = params["bad"], params["prefix"]
        archive = release(fixtures)
        checksums = fixtures / "SHA256SUMS"
        if bad == "missing":
            checksums.write_text("0" * 64 + "  another-archive.tar.gz\n")
        elif bad == "duplicate":
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            checksums.write_text(checksums.read_text() + f"{digest}  {prefix}{archive.name}\n")
        elif bad == "mismatch":
            checksums.write_text("0" * 64 + f"  {prefix}{archive.name}\n")
        elif bad == "malformed":
            checksums.write_text(checksums.read_text() + f"invalid  {prefix}{archive.name} extra\n")
        else:
            checksums.write_text(f"invalid  {prefix}{archive.name}\n")
        destination.mkdir()
        (destination / "a13n-envd").write_bytes(b"old")
        return run("--version", "0.0.6"), destination

    if name == "test_malformed_verified_archive_does_not_replace":
        bad = params["bad"]
        archive = release(fixtures, bad=bad)
        if bad == "corrupt":
            archive.write_bytes(b"not a tar archive")
            (fixtures / "SHA256SUMS").write_text(
                f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n"
            )
        destination.mkdir()
        (destination / "a13n-envd").write_bytes(b"old")
        return run("--version", "0.0.6"), destination

    if name == "test_failed_atomic_move_preserves_previous_install":
        release(fixtures)
        destination.mkdir()
        (destination / "a13n-envd").write_bytes(b"old")
        failing_path = (
            f"{shared_commands['failing_mv']}{os.pathsep}{shared_commands['default']}{os.pathsep}{os.environ['PATH']}"
        )
        return run("--version", "0.0.6", PATH=failing_path), destination

    if name == "test_destination_is_not_followed":
        release(fixtures)
        destination.mkdir()
        if params["kind"] == "directory":
            (destination / "a13n-envd").mkdir()
        else:
            (destination / "a13n-envd").symlink_to(fixtures / "SHA256SUMS")
        return run("--version", "0.0.6"), fixtures, destination

    if name == "test_path_opt_in_is_idempotent_and_quotes_path":
        shell, profile = params["shell"], params["profile"]
        release(fixtures)
        quoted_dest = destination / "quoted ' $(touch BAD) path"
        results = [
            run("--version", "0.0.6", "--install-dir", str(quoted_dest), "--add-to-path", SHELL=f"/bin/{shell}")
            for _ in range(2)
        ]
        sourced = None
        if shell != "fish":
            sourced = subprocess.run(
                ["sh", "-c", '. "$1"; printf "%s" "$PATH"', "sh", str(home / profile)],
                cwd=home,
                capture_output=True,
                text=True,
                check=True,
            )
        return results, quoted_dest, home, sourced

    if name == "test_unsupported_target_and_help_have_no_side_effects":
        return (
            run("--version", "0.0.6", MOCK_ARCH="i686"),
            run("--help", MOCK_OS="Unknown"),
            fixtures,
            destination,
        )

    if name == "test_missing_flavor_never_falls_back_to_ordinary":
        release(fixtures)
        destination.mkdir()
        (destination / "a13n-envd").write_bytes(b"existing")
        return run("--version", "0.0.6", "--variant", params["variant"]), fixtures, destination

    raise AssertionError(f"Unknown scenario: {name}")


@pytest.fixture(scope="module")
def _scenario_results(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    shared_commands: dict[str, Path],
) -> dict[str, Any]:
    """Run all selected independent installer scenarios concurrently in isolated dirs."""
    module_path = Path(__file__).resolve()
    work_root = tmp_path_factory.mktemp("install-envd-runs")
    tasks: list[tuple[str, Callable[[], Any]]] = []
    for index, item in enumerate(request.session.items):
        if Path(item.path).resolve() != module_path:
            continue
        callspec = getattr(item, "callspec", None)
        params = dict(callspec.params) if callspec is not None else {}
        base = work_root / f"case-{index}"
        base.mkdir()
        tasks.append(
            (
                item.nodeid,
                lambda n=item.originalname, p=params, b=base: _execute_scenario(n, p, b, shared_commands),
            )
        )
    if not tasks:
        return {}
    with ThreadPoolExecutor(max_workers=min(12, len(tasks))) as pool:
        futures = {nodeid: pool.submit(fn) for nodeid, fn in tasks}
        return {nodeid: future.result() for nodeid, future in futures.items()}


@pytest.fixture
def scenario(request: pytest.FixtureRequest, _scenario_results: dict[str, Any]) -> Any:
    return _scenario_results[request.node.nodeid]


def assert_failed(result, destination: Path):
    assert result.returncode != 0, result.stdout
    assert not list(destination.glob(".a13n-envd.*"))


@pytest.mark.parametrize(
    ("downloader", "variant", "pinned"),
    [
        ("curl", "default", False),
        ("wget", "slim", True),
        ("curl", "vm", True),
    ],
)
def test_install_without_python_jq_or_other_downloader(scenario, downloader, variant, pinned):
    result, destination, minimal = scenario
    assert result.returncode == 0, result.stderr
    assert (destination / "a13n-envd").read_bytes() == BINARY
    assert not (minimal / "python3").exists()
    assert not (minimal / "jq").exists()


def test_wrong_binary_version_preserves_existing_install(scenario):
    result, destination = scenario
    assert_failed(result, destination)
    assert "version mismatch" in result.stderr
    assert (destination / "a13n-envd").read_bytes() == b"previous"


@pytest.mark.parametrize(
    ("system", "machine", "target"),
    [
        ("Linux", "x86_64", "x86_64-unknown-linux-gnu"),
        ("Darwin", "arm64", "aarch64-apple-darwin"),
    ],
)
def test_install_and_replace_without_path_mutation(scenario, system, machine, target):
    results, fixtures, home = scenario
    for result, data, mode, leftovers in results:
        assert result.returncode == 0, result.stderr
        assert data == BINARY
        assert mode == 0o755
        assert not leftovers
    assert not list(home.iterdir())
    assert "release/a13n-envd-v0.0.6/" in (fixtures / "requests").read_text()


@pytest.mark.parametrize(("variant", "use_flag"), [("slim", True), ("vm", False)])
def test_variant_selects_separate_asset(scenario, use_flag, variant):
    result, fixtures, destination = scenario
    assert result.returncode == 0, result.stderr
    assert (destination / "a13n-envd").read_bytes() == BINARY
    assert f"x86_64-unknown-linux-gnu-{variant}.tar.gz" in (fixtures / "requests").read_text()


@pytest.mark.parametrize("variant,system", [("unknown", "Linux"), ("vm", "Darwin")])
def test_invalid_variant_fails_before_download(scenario, variant, system):
    result, fixtures, destination = scenario
    assert_failed(result, destination)
    assert not (fixtures / "requests").exists()


@pytest.mark.parametrize("response", ["0.0.6", "0.0.6\n"])
def test_default_version_reads_only_the_component_stable_pointer(scenario, response):
    result, fixtures, destination = scenario
    assert result.returncode == 0, result.stderr
    assert (destination / "a13n-envd").read_bytes() == BINARY
    requests = (fixtures / "requests").read_text().splitlines()
    assert requests[0] == (
        "https://raw.githubusercontent.com/converge-ai-labs/agent-foundation/release-metadata/a13n-envd/stable.txt"
    )
    assert len(requests) == 3
    assert "api.github.com" not in "\n".join(requests)


@pytest.mark.parametrize("response", ["", "1.2.3-rc.1", "1.2.3\n2.0.0"])
def test_invalid_stable_pointer_preserves_existing_binary_without_api_fallback(scenario, response):
    result, fixtures, destination = scenario
    assert_failed(result, destination)
    assert (destination / "a13n-envd").read_bytes() == b"previous"
    assert len((fixtures / "requests").read_text().splitlines()) == 1


def test_missing_stable_pointer_does_not_fall_back_to_the_api(scenario):
    result, fixtures, destination = scenario
    assert_failed(result, destination)
    assert not (destination / "a13n-envd").exists()
    assert len((fixtures / "requests").read_text().splitlines()) == 1


def test_explicit_rc_and_flags_override_environment(scenario):
    result, fixtures, home = scenario
    assert result.returncode == 0, result.stderr
    requests = (fixtures / "requests").read_text()
    assert "api.github.com" not in requests
    assert "raw.githubusercontent.com" not in requests
    assert not list(home.iterdir())


def test_environment_version_and_default_nonroot_directory(scenario):
    result, home = scenario
    assert result.returncode == 0, result.stderr
    assert (home / ".local/bin/a13n-envd").read_bytes() == BINARY


@pytest.mark.parametrize("version", ["latest", "0.0.6-rc.0", "1.2.3\nevil"])
def test_invalid_versions_fail_before_download(scenario, version):
    result, fixtures, destination = scenario
    assert_failed(result, destination)
    assert not (fixtures / "requests").exists()


@pytest.mark.parametrize("args", [("--unknown",), ("--install-dir", "relative"), ("--add-to-path", "--no-add-to-path")])
def test_invalid_arguments(scenario, args):
    result, fixtures, destination = scenario
    assert_failed(result, destination)
    assert not (fixtures / "requests").exists()


@pytest.mark.parametrize("prefix", ["", "*./"])
def test_checksum_filename_markers(scenario, prefix):
    result, destination = scenario
    assert result.returncode == 0, result.stderr
    assert (destination / "a13n-envd").read_bytes() == BINARY


@pytest.mark.parametrize("prefix", ["../", "nested/"])
def test_checksum_filename_requires_exact_asset(scenario, prefix):
    result, destination = scenario
    assert_failed(result, destination)
    assert not (destination / "a13n-envd").exists()


@pytest.mark.parametrize(
    ("bad", "prefix"),
    [
        ("missing", ""),
        ("duplicate", "./"),
        ("mismatch", "*"),
        ("invalid", ""),
        ("malformed", "*./"),
    ],
)
def test_checksum_failure_preserves_existing_binary(scenario, bad, prefix):
    result, destination = scenario
    assert_failed(result, destination)
    assert (destination / "a13n-envd").read_bytes() == b"old"


@pytest.mark.parametrize("bad", ["traversal", "symlink", "missing", "corrupt"])
def test_malformed_verified_archive_does_not_replace(scenario, bad):
    result, destination = scenario
    assert_failed(result, destination)
    assert (destination / "a13n-envd").read_bytes() == b"old"
    assert not (destination / "outside").exists()


def test_failed_atomic_move_preserves_previous_install(scenario):
    result, destination = scenario
    assert_failed(result, destination)
    assert (destination / "a13n-envd").read_bytes() == b"old"


@pytest.mark.parametrize("kind", ["directory", "symlink"])
def test_destination_is_not_followed(scenario, kind):
    result, fixtures, destination = scenario
    assert_failed(result, destination)
    assert not (fixtures / "requests").exists()


@pytest.mark.parametrize(
    ("shell", "profile"),
    [("bash", ".bashrc"), ("fish", ".config/fish/config.fish")],
)
def test_path_opt_in_is_idempotent_and_quotes_path(scenario, shell, profile):
    results, destination, home, sourced = scenario
    for result in results:
        assert result.returncode == 0, result.stderr
    content = (home / profile).read_text()
    assert content.count("# a13n-envd standalone installer") == 1
    if shell != "fish":
        assert sourced is not None
        assert sourced.stdout.split(os.pathsep)[0] == str(destination)
        assert not (home / "BAD").exists()


def test_unsupported_target_and_help_have_no_side_effects(scenario):
    unsupported, help_result, fixtures, destination = scenario
    assert_failed(unsupported, destination)
    assert help_result.returncode == 0
    assert not (fixtures / "requests").exists()
    assert not destination.exists()


@pytest.mark.parametrize("variant", ["slim", "vm"])
def test_missing_flavor_never_falls_back_to_ordinary(scenario, variant):
    result, fixtures, destination = scenario
    assert_failed(result, destination)
    assert (destination / "a13n-envd").read_bytes() == b"existing"
    requests = (fixtures / "requests").read_text()
    assert f"-{variant}.tar.gz" in requests
    assert "x86_64-unknown-linux-gnu.tar.gz" not in requests

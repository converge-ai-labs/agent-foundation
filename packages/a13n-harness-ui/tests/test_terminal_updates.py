"""Update detection, consent, and terminal ownership across startup boundaries."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import click
import pytest
from a13n_harness_ui import terminal, updater
from a13n_harness_ui.cli import CliRequest, cli
from a13n_harness_ui.interactive import startup, updates
from click.testing import CliRunner


@pytest.mark.parametrize("arguments", [["--no-update-check"], ["--no-update-check", "setup"]])
def test_cli_can_disable_update_check_for_one_invocation(monkeypatch: pytest.MonkeyPatch, arguments: list[str]) -> None:
    requests = []
    monkeypatch.setattr(terminal, "start", requests.append)
    result = CliRunner().invoke(cli, arguments)
    assert result.exit_code == 0, result.output
    assert requests[0].no_update_check


def test_update_command_requires_the_running_uv_tool_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prefix = tmp_path / "tools" / "a13n-harness-ui"
    prefix.mkdir(parents=True)
    monkeypatch.setattr(updater.sys, "prefix", str(prefix))
    monkeypatch.setattr(updater.shutil, "which", lambda name: "/bin/uv")
    assert updates.update_command() is None
    (prefix / "uv-receipt.toml").touch()
    command = updates.update_command()
    assert command == updater.UpdateCommand("/bin/uv", prefix.parent)
    assert command.argv == ("/bin/uv", "tool", "upgrade", "a13n-harness-ui")
    monkeypatch.setattr(updater.shutil, "which", lambda name: None)
    assert updates.update_command() is None


@pytest.mark.skipif(sys.platform != "linux", reason="Linux mountinfo detection")
@pytest.mark.parametrize(
    ("mountinfo", "expected"),
    [
        (b"42 1 {device} / /tools rw shared:1 master:2 - zfs pool/tools rw\n", True),
        (b"42 1 {device} / /tools rw - ext4 /dev/sda rw\n", False),
        (b"42 1 {other_device} / /tools rw - zfs pool/tools rw\n", False),
        (b"42 1 {device} / /tools rw zfs pool/tools rw\n", False),
    ],
)
def test_is_zfs_matches_mountinfo_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mountinfo: bytes, expected: bool
) -> None:
    st_dev = tmp_path.stat().st_dev
    major = updater.os.major(st_dev)
    minor = updater.os.minor(st_dev)
    device = f"{major}:{minor}".encode("ascii")
    other_device = f"{major}:{minor + 1}".encode("ascii")

    def read_bytes(path: Path) -> bytes:
        assert path == Path("/proc/self/mountinfo")
        return mountinfo.replace(b"{device}", device).replace(b"{other_device}", other_device)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert updater._is_zfs(tmp_path) is expected


@pytest.mark.skipif(sys.platform != "linux", reason="Linux mountinfo detection")
@pytest.mark.parametrize("error", [FileNotFoundError, PermissionError])
def test_is_zfs_handles_inaccessible_mountinfo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[OSError]
) -> None:
    def read_bytes(path: Path) -> bytes:
        raise error(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert not updater._is_zfs(tmp_path)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux mountinfo detection")
def test_is_zfs_handles_missing_tool_directory(tmp_path: Path) -> None:
    assert not updater._is_zfs(tmp_path / "missing")


def test_is_zfs_skips_mountinfo_on_non_linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def read_bytes(path: Path) -> bytes:
        pytest.fail(f"Unexpected read of {path}")

    monkeypatch.setattr(updater.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert not updater._is_zfs(tmp_path)


@pytest.mark.parametrize("exit_code", [0, 7])
def test_installer_runs_only_after_async_terminal_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exit_code: int
) -> None:
    monkeypatch.setattr(updater.sys, "platform", "linux")
    monkeypatch.setattr(updater, "_is_zfs", lambda path: False)
    monkeypatch.delenv("UV_LINK_MODE", raising=False)
    events = []
    command = updater.UpdateCommand("uv", tmp_path)

    async def run(request):
        events.append("cleanup")
        return command

    def install(argv, **kwargs):
        assert events == ["cleanup"]
        events.append("install")
        assert argv == command.argv
        assert kwargs == {"env": {**updater.os.environ, "UV_TOOL_DIR": str(tmp_path)}, "check": False}
        return SimpleNamespace(returncode=exit_code)

    monkeypatch.setattr(terminal.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(terminal.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(startup, "run_terminal", run)
    monkeypatch.setattr(updater.subprocess, "run", install)
    if exit_code:
        with pytest.raises(click.exceptions.Exit) as exc:
            terminal.start(CliRequest())
        assert exc.value.exit_code == exit_code
    else:
        terminal.start(CliRequest())
    assert events == ["cleanup", "install"]
    output = capsys.readouterr()
    assert ("Update complete" in output.out) == (exit_code == 0)
    assert ("Update failed" in output.err) == (exit_code != 0)


@pytest.mark.parametrize("arguments", [["update"], ["--no-update-check", "update"]])
@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("exit_code", [0, 7, -15])
def test_explicit_update_runs_without_terminal_setup_or_cached_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str], platform: str, exit_code: int
) -> None:
    monkeypatch.setattr(updater.sys, "platform", platform)
    monkeypatch.setattr(updater, "_is_zfs", lambda path: False)
    monkeypatch.delenv("UV_LINK_MODE", raising=False)
    prefix = tmp_path / "tools" / "a13n-harness-ui"
    prefix.mkdir(parents=True)
    (prefix / "uv-receipt.toml").touch()
    monkeypatch.setattr(updater.sys, "prefix", str(prefix))
    monkeypatch.setattr(updater.shutil, "which", lambda name: "/bin/uv")
    monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "other-tools"))

    def unexpected(*args, **kwargs):
        pytest.fail("Explicit updates must not enter chat/setup or use startup detection")

    monkeypatch.setattr(terminal, "start", unexpected)
    monkeypatch.setattr(updates, "check_update", unexpected)
    calls = []

    def install(argv, **kwargs):
        calls.append(argv)
        assert argv == ("/bin/uv", "tool", "upgrade", "a13n-harness-ui")
        assert kwargs == {"env": {**updater.os.environ, "UV_TOOL_DIR": str(prefix.parent)}, "check": False}
        return SimpleNamespace(returncode=exit_code)

    monkeypatch.setattr(updater.subprocess, "run", install)
    result = CliRunner().invoke(cli, arguments)
    assert result.exit_code == (exit_code if exit_code >= 0 else 1)
    assert len(calls) == 1
    assert f"Tool directory: {prefix.parent}" in result.output
    assert "Link mode:" not in result.output
    assert ("Update complete" in result.output) == (exit_code == 0)
    assert ("Update failed" in result.output) == (exit_code != 0)
    assert "macOS computer use:" not in result.output
    assert "#restore-macos-permissions-after-an-upgrade" not in result.output


@pytest.mark.parametrize(
    ("platform", "is_zfs", "link_mode", "expected"),
    [
        ("linux", True, None, "copy"),
        ("linux", True, "", "copy"),
        ("linux", True, " \t", "copy"),
        ("linux", True, "hardlink", "hardlink"),
        ("linux", False, "", ""),
        ("darwin", True, None, None),
        ("darwin", True, "clone", "clone"),
    ],
)
def test_explicit_update_default_link_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    is_zfs: bool,
    link_mode: str | None,
    expected: str | None,
) -> None:
    command = updater.UpdateCommand("uv", tmp_path)
    monkeypatch.setattr(updater, "update_command", lambda: command)
    monkeypatch.setattr(updater.sys, "platform", platform)
    if link_mode is None:
        monkeypatch.delenv("UV_LINK_MODE", raising=False)
    else:
        monkeypatch.setenv("UV_LINK_MODE", link_mode)

    def detect_zfs(path: Path) -> bool:
        assert platform == "linux" and not (link_mode or "").strip()
        assert path == command.tool_directory
        return is_zfs

    def install(argv, *, env, check):
        assert argv == command.argv
        assert env.get("UV_LINK_MODE") == expected
        assert not check
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(updater, "_is_zfs", detect_zfs)
    monkeypatch.setattr(updater.subprocess, "run", install)
    result = CliRunner().invoke(cli, ["update"])
    assert result.exit_code == 0, result.output
    assert updater.os.environ.get("UV_LINK_MODE") == link_mode
    if expected == "copy":
        assert result.output.splitlines()[1:3] == [
            f"Tool directory: {tmp_path}",
            "Link mode: copy (ZFS default; set UV_LINK_MODE to override)",
        ]
    else:
        assert "Link mode:" not in result.output


@pytest.mark.parametrize("recognized", [False, True])
def test_explicit_update_does_not_guess_an_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recognized: bool
) -> None:
    prefix = tmp_path / "a13n-harness-ui"
    prefix.mkdir()
    if recognized:
        (prefix / "uv-receipt.toml").touch()
    monkeypatch.setattr(updater.sys, "prefix", str(prefix))
    monkeypatch.setattr(updater.shutil, "which", lambda name: None if recognized else "/bin/uv")

    def unexpected(*args, **kwargs):
        pytest.fail("Unsupported installations must never invoke an installer")

    monkeypatch.setattr(updater.subprocess, "run", unexpected)
    result = CliRunner().invoke(cli, ["update"])
    assert result.exit_code == 1
    assert "original package manager" in result.output
    assert "uv tool upgrade a13n-harness-ui" in result.output


@pytest.mark.parametrize("error", [OSError("uv could not start"), KeyboardInterrupt()])
def test_explicit_update_reports_launch_failure_or_interruption_without_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    monkeypatch.setattr(updater, "update_command", lambda: updater.UpdateCommand("uv", tmp_path))
    monkeypatch.setattr(updater.sys, "platform", "darwin")
    calls = []

    def install(*args, **kwargs):
        calls.append(args)
        raise error

    monkeypatch.setattr(updater.subprocess, "run", install)
    result = CliRunner().invoke(cli, ["update"])
    assert result.exit_code == (130 if isinstance(error, KeyboardInterrupt) else 1)
    assert len(calls) == 1
    assert "Update complete" not in result.output
    assert "macOS computer use:" not in result.output
    message = "Update interrupted" if isinstance(error, KeyboardInterrupt) else "Could not run uv"
    assert message in result.output

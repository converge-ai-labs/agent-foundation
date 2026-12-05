import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

# These are functional smoke tests, not startup benchmarks. Leave room for
# cold imports and local storage initialization on hosted Windows runners.
_ENTRYPOINT_TIMEOUT_SECONDS = 60


def test_module_entrypoint_exposes_cli_help() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "a13n_harness_ui", "--help"],
        check=False,
        capture_output=True,
        text=True,
        timeout=_ENTRYPOINT_TIMEOUT_SECONDS,
    )

    assert result.returncode == 0, result.stderr
    assert "  webui " in result.stdout
    for option in ("--resume", "--display", "--config"):
        assert option in result.stdout


def test_update_entrypoint_never_loads_runtime_or_terminal_renderer() -> None:
    script = """
import sys
from pathlib import Path
from a13n_harness_ui import updater
from a13n_harness_ui.cli import main
updater.update_command = lambda: updater.UpdateCommand('uv', Path('/tools'))
updater.run_update = lambda command: None
for arguments in (['update'], ['update', '--help']):
    main(arguments)
    for prefix in ('a13n_harness', 'pydantic', 'sqlalchemy', 'prompt_toolkit', 'httpx2', 'a13n_harness_ui.app'):
        assert not any(name == prefix or name.startswith(prefix + '.') for name in sys.modules), (arguments, prefix)
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        timeout=_ENTRYPOINT_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr


def test_startup_view_imports_without_loading_execution_dependencies() -> None:
    script = """
import importlib
import sys
for module in ('skill_input', 'interactive.startup', 'interactive.onboarding', 'interactive.updates'):
    importlib.import_module(f'a13n_harness_ui.{module}')
    loaded = {'a13n_harness', 'pydantic_ai', 'a13n_harness_ui.app', 'a13n_harness_ui.storage'} & sys.modules.keys()
    assert not loaded, (module, loaded)
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        timeout=_ENTRYPOINT_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr


def test_runtime_import_defers_unused_provider_sdks() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; "
            "import a13n_harness_ui.interactive.runtime; "
            "assert not {'openai', 'pydantic_ai.models.openai'} & sys.modules.keys()",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=_ENTRYPOINT_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr


def test_terminal_frontend_requires_interactive_input_and_output(
    tmp_path: Path,
) -> None:
    settings = _write_settings(tmp_path)

    result = subprocess.run(
        [sys.executable, "-m", "a13n_harness_ui", "--config", str(settings)],
        input="",
        check=False,
        capture_output=True,
        text=True,
        timeout=_ENTRYPOINT_TIMEOUT_SECONDS,
    )

    assert result.returncode == 1
    assert "Interactive mode requires a terminal" in result.stderr
    assert "a13n-harness-ui run <prompt>" in result.stderr


@pytest.mark.xdist_group("harness-ui-posix-zygote")
@pytest.mark.skipif(os.name != "posix", reason="PTY terminal restoration requires POSIX")
def test_terminal_entrypoint_exits_cleanly_and_restores_pty(
    tmp_path: Path, migrated_database_template: bytes, posix_zygote
) -> None:
    import pty
    import select
    import signal
    import termios

    settings = _write_settings(tmp_path)
    settings.write_text('schema_version: "1"\nprocess:\n  pricing_auto_update: false\n')
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state" / "metadata.sqlite3").write_bytes(migrated_database_template)
    # Apply the offline catalog in the child, then run the real module entrypoint.
    script = """
import importlib.metadata, os, runpy
os.fsync = lambda fd: None
_EPS = importlib.metadata.entry_points()
def _cached_ep(**params):
    return _EPS.select(**params) if params else _EPS
importlib.metadata.entry_points = _cached_ep
from a13n_harness_ui import app_plugins, model_catalog
from a13n_harness_ui.connectors import catalog as _conn_catalog
from a13n_harness_ui.model_providers import catalog as _mp_catalog
from a13n_harness_ui.storage import database as _db_mod
app_plugins.entry_points = _cached_ep
_conn_catalog.entry_points = _cached_ep
_mp_catalog.entry_points = _cached_ep
class _NoopMigrator:
    def __init__(self, path, *, busy_timeout_seconds=5.0): pass
    def upgrade(self): pass
    def verify_current(self): pass
_db_mod.DatabaseMigrator = _NoopMigrator
_db_mod._run_protected = lambda path, op: None
async def bundled():
    return model_catalog.bundled_models()
model_catalog.fetch_directory = bundled
runpy.run_module('a13n_harness_ui', run_name='__main__', alter_sys=True)
"""
    master, slave = pty.openpty()
    original = termios.tcgetattr(slave)
    child_env = {
        **os.environ,
        "A13N_HARNESS_UI_DATA_ROOT": str(tmp_path / "state"),
        "TERM": "xterm-256color",
        "HOME": str(tmp_path),
        "CODEX_HOME": str(tmp_path / "codex"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }
    child_argv = ["-c", "--config", str(settings), "--no-update-check"]
    pid = posix_zygote.spawn(
        script,
        argv=child_argv,
        env=child_env,
        stdin_fd=slave,
        stdout_fd=slave,
        stderr_fd=slave,
    )
    returncode: int | None = None

    def poll() -> int | None:
        nonlocal returncode
        if returncode is None:
            returncode = posix_zygote.poll(pid)
        return returncode

    output = bytearray()
    try:
        startup_deadline = time.monotonic() + _ENTRYPOINT_TIMEOUT_SECONDS
        # The introductory text appears before discovery; wait for the actual question.
        ready = b"Enter continue"
        while ready not in output and poll() is None:
            if time.monotonic() >= startup_deadline:
                break
            readable, _, _ = select.select([master], [], [], 0.02)
            if readable:
                output.extend(os.read(master, 65536))
        assert ready in output, output.decode(errors="replace")

        os.write(master, b"\x03")
        exit_deadline = time.monotonic() + 10
        while poll() is None and time.monotonic() < exit_deadline:
            readable, _, _ = select.select([master], [], [], 0.02)
            if readable:
                try:
                    output.extend(os.read(master, 65536))
                except OSError:
                    break
        assert poll() is not None, output.decode(errors="replace")
        assert returncode == 0, output.decode(errors="replace")
        restored = termios.tcgetattr(slave)
        # BSD/macOS may set PENDIN when queued PTY input is reprocessed after
        # raw mode ends. It is transient line-discipline state, not an input
        # mode the Application owns. Compare every other flag and control byte.
        restored[3] &= ~termios.PENDIN
        original[3] &= ~termios.PENDIN
        assert restored == original
    finally:
        if poll() is None:
            posix_zygote.kill(pid, signal.SIGTERM)
            try:
                returncode = posix_zygote.wait(pid, timeout=2)
            except TimeoutError:
                posix_zygote.kill(pid, signal.SIGKILL)
                returncode = posix_zygote.wait(pid, timeout=2)
        os.close(master)
        os.close(slave)


def _write_settings(tmp_path: Path) -> Path:
    settings = tmp_path / "settings.yaml"
    settings.write_text('schema_version: "1"\n')
    return settings

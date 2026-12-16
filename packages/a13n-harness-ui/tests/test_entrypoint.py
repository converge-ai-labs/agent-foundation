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


def test_webui_imports_without_live_desktop_runtime() -> None:
    script = """
import sys
# The newer source Harness uses these modules internally when building ordinary tools.
# Load its internals first, then block new imports by the consumer.
from a13n_harness import HarnessBuilder
sys.modules['a13n_harness.capabilities.overlay'] = None
sys.modules['a13n_harness.live_desktop'] = None
import a13n_harness_ui.webui
from a13n_harness_ui.computer import ComputerSelection, ComputerService, ComputerSwitch
from a13n_harness_ui.errors import HarnessUiError

service = ComputerService(None, None, None, None, None, None)
assert not service._active
assert ComputerSwitch.model_validate({'type': 'switch', 'mode': 'control'}).mode == 'control'
try:
    ComputerSelection().desktop()
except HarnessUiError as error:
    assert error.code == 'computer_harness_unavailable', error.code
else:
    raise AssertionError('Live Computer unexpectedly started without its Harness runtime')
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        timeout=_ENTRYPOINT_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, result.stderr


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


@pytest.mark.skipif(os.name != "posix", reason="PTY terminal restoration requires POSIX")
def test_terminal_entrypoint_exits_cleanly_and_restores_pty(tmp_path: Path) -> None:
    import pty
    import select
    import termios

    settings = _write_settings(tmp_path)
    settings.write_text('schema_version: "1"\nprocess:\n  pricing_auto_update: false\n')
    # Apply the offline catalog in the child, then run the real module entrypoint.
    script = """
import runpy
from a13n_harness_ui import model_catalog
async def bundled():
    return model_catalog.bundled_models()
model_catalog.fetch_directory = bundled
runpy.run_module('a13n_harness_ui', run_name='__main__', alter_sys=True)
"""
    master, slave = pty.openpty()
    original = termios.tcgetattr(slave)
    process = subprocess.Popen(
        [sys.executable, "-c", script, "--config", str(settings), "--no-update-check"],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env={
            **os.environ,
            "A13N_HARNESS_UI_DATA_ROOT": str(tmp_path / "state"),
            "TERM": "xterm-256color",
            "HOME": str(tmp_path),
            "CODEX_HOME": str(tmp_path / "codex"),
            "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
        },
        close_fds=True,
    )
    output = bytearray()
    try:
        startup_deadline = time.monotonic() + _ENTRYPOINT_TIMEOUT_SECONDS
        # The introductory text appears before discovery; wait for the actual question.
        ready = b"Enter continue"
        while ready not in output and process.poll() is None:
            if time.monotonic() >= startup_deadline:
                break
            readable, _, _ = select.select([master], [], [], 0.1)
            if readable:
                output.extend(os.read(master, 65536))
        assert ready in output, output.decode(errors="replace")

        os.write(master, b"\x03")
        exit_deadline = time.monotonic() + 10
        while process.poll() is None and time.monotonic() < exit_deadline:
            readable, _, _ = select.select([master], [], [], 0.1)
            if readable:
                try:
                    output.extend(os.read(master, 65536))
                except OSError:
                    break
        assert process.poll() is not None, output.decode(errors="replace")
        assert process.returncode == 0, output.decode(errors="replace")
        restored = termios.tcgetattr(slave)
        # BSD/macOS may set PENDIN when queued PTY input is reprocessed after
        # raw mode ends. It is transient line-discipline state, not an input
        # mode the Application owns. Compare every other flag and control byte.
        restored[3] &= ~termios.PENDIN
        original[3] &= ~termios.PENDIN
        assert restored == original
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        os.close(master)
        os.close(slave)


def _write_settings(tmp_path: Path) -> Path:
    settings = tmp_path / "settings.yaml"
    settings.write_text('schema_version: "1"\n')
    return settings

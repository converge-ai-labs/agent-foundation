"""Exercise the actual Swift launcher controller with an owned disposable child."""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Native macOS AppKit launcher")
ROOT = Path(__file__).resolve().parents[2]


def test_app_process_ownership_and_event_framing(tmp_path):
    native = ROOT / "crates/a13n-envd/macos"
    binary = tmp_path / "controller-test"
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-swift-version",
            "5",
            "-parse-as-library",
            str(native / "Connection.swift"),
            str(native / "ConnectionTests.swift"),
            "-o",
            str(binary),
        ],
        check=True,
    )
    child = tmp_path / "envd-fixture"
    child.write_text(
        "#!/bin/sh\n"
        'for arg in "$@"; do\n'
        '    if [ "$arg" = "--check-json" ]; then\n'
        '        printf \'{"service":"https://example.test/","workspace":"ws_test","host":"saved"}\\n\'\n'
        "        exit 0\n"
        "    fi\n"
        "done\n"
        'for arg in "$@"; do\n'
        '    if [ "$arg" = "--recognize" ]; then\n'
        '        for candidate in "$@"; do\n'
        '            if [ "$candidate" = "invalid link" ]; then\n'
        '                printf "Saved credential rejected\\n" >&2\n'
        "                exit 1\n"
        "            fi\n"
        "        done\n"
        "        printf '{\"registered\":true}\\n'\n"
        "        exit 0\n"
        "    fi\n"
        "done\n"
        "trap '' INT\n"
        'log="$(dirname "$0")/arguments.log"\n'
        "{\n"
        '    for arg in "$@"; do printf "%s\\037" "$arg"; done\n'
        '    printf "\\036"\n'
        '} >> "$log"\n'
        'printf \'{"event":"verification","data":{"code":"123456"}}\\n\'\n'
        'printf \'{"event":"online","data":{}}\\n\'\n'
        "cat >/dev/null\n"
    )
    child.chmod(0o700)
    result = subprocess.run([str(binary), str(child)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    raw = (tmp_path / "arguments.log").read_text()
    arguments = [record.rstrip("\x1f").split("\x1f") for record in raw.split("\x1e") if record]
    assert len(arguments) == 2
    assert all(
        args == ["connect-service", "saved", "--default-working-directory", "/tmp/a b;$(touch forbidden)", "--launcher"]
        for args in arguments
    )
    assert "PASS:" in result.stdout

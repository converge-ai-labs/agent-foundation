"""Native Seatbelt integration: python3 sandbox_macos.py /path/to/a13n-envd.

The default suite is offline. Use --https-smoke for the native DNS/TLS probe.
No root, Homebrew runtime, or browser is required.
"""

import argparse
import base64
import json
import os
import shlex
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from egress_linux import Device


def context(name):
    return {"operation_id": "op-" + name}


def verify_sandbox(binary, mode):
    with tempfile.TemporaryDirectory(prefix="a13n-seatbelt-") as temporary:
        root = Path(temporary).resolve()
        readonly = root / "readonly"
        readonly.mkdir()
        (readonly / "input").write_text("input")
        private = root / "private"
        private.write_text("not granted")
        device = Device(
            binary,
            root,
            egress=mode,
            execution={},
            sandbox={
                "mode": "restricted",
                "grants": [
                    {"path": str(root / "workspace"), "access": "read_write"},
                    {"path": str(readonly), "access": "read_only"},
                ],
            },
        )
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        try:
            boundary = device.descriptor["boundary"]
            assert boundary["backend"] == "macos_seatbelt", boundary
            assert boundary["egress"] == mode, boundary
            assert not boundary["privilege_gain_blocked"], boundary
            device.open()
            observed = device.call("environment.describe", {"context": context("describe")})["descriptor"]
            assert observed["boundary"] == boundary
            device.success(
                'test -w "$HOME" && test -w "$TMPDIR" && test -z "$HOST_ONLY_SECRET" && test -z "$HTTPS_PROXY" && mkdir visible && printf persisted > written'
            )
            assert (device.workspace / "written").read_text() == "persisted"
            device.call(
                "file.read_text",
                {
                    "context": context("private"),
                    "path": {"path": str(private)},
                    "line_limit": 10,
                    "max_line_length": 1024,
                },
                error="denied",
            )
            result = device.call(
                "file.read_text",
                {
                    "context": context("readonly"),
                    "path": {"path": str(readonly / "input")},
                    "line_limit": 10,
                    "max_line_length": 1024,
                },
            )
            assert result["text"] == "input", result
            device.call(
                "file.write_text",
                {
                    "context": context("denied"),
                    "path": {"path": str(readonly / "output")},
                    "text": "no",
                    "mode": "create",
                },
                error="denied",
            )
            device.call(
                "file.write_text",
                {
                    "context": context("written"),
                    "path": {"path": str(device.workspace / "rpc")},
                    "text": "rpc",
                    "mode": "create",
                },
            )
            device.success(f"test ! -r {shlex.quote(str(private))}; test ! -r {shlex.quote(str(root / 'envd.json'))}")
            connected = device.success(
                f"/bin/bash -c 'if (echo probe > /dev/tcp/127.0.0.1/{port}) 2>/dev/null; then echo yes; else echo no; fi'"
            ).strip()
            assert connected == ("yes" if mode == "inherit" else "no"), connected
            resolver_socket = Path("/var/run/mDNSResponder")
            openssl_config = Path("/private/etc/ssl/openssl.cnf")
            ca_bundle = Path("/etc/ssl/cert.pem")
            negate = "! " if mode == "deny" else ""
            for flag, path, exists in [
                ("-S", resolver_socket, resolver_socket.is_socket()),
                ("-r", openssl_config, openssl_config.is_file()),
                ("-r", ca_bundle, ca_bundle.is_file()),
            ]:
                if not exists:
                    print(f"SKIP restricted+{mode}: host resource unavailable: {path}")
                    continue
                quoted_path = shlex.quote(str(path))
                device.success(f"test {negate}{flag} {quoted_path}")
                # A failed write-access check only exercises Seatbelt if the host allows it.
                if os.access(path, os.W_OK):
                    device.success(f"test ! -w {quoted_path}")
            device.success("test ! -r /private/etc/passwd")
            device.close()
            discovery = {
                "expected_device_id": device.descriptor["device_id"],
                "expected_generation": device.descriptor["generation"],
                "path": str(device.workspace),
                "offset": 0,
                "limit": 100,
            }
            assert "visible" in json.dumps(device.call("directory.list", discovery))
            device.call("directory.list", {**discovery, "path": str(root / ".a13n")}, error="denied")
            device.open()
            assert device.success("cat written rpc") == "persistedrpc"
            device.close()
            # The same canonical path cannot silently authorize a replacement root.
            device.workspace.rename(root / "original")
            device.workspace.symlink_to(readonly)
            device.call(
                "session.open",
                {
                    "expected_device_id": device.descriptor["device_id"],
                    "expected_generation": device.descriptor["generation"],
                    "configuration": {"working_directory": str(device.workspace)},
                },
                error="unsupported",
            )
        finally:
            listener.close()
            device.shutdown()
    print(f"PASS restricted+{mode}: boundary, files, grants, network, discovery, reopen, replacement")


def verify_https(binary):
    # Use the project's public endpoint without a proxy, custom resolver, or TLS override.
    url = "https://a13n.dev/"
    curl = [
        "/usr/bin/curl",
        "-q",
        "--noproxy",
        "*",
        "--connect-timeout",
        "5",
        "--max-time",
        "15",
        "--head",
        "--fail",
        "--silent",
        "--show-error",
        "--output",
        "/dev/null",
        "--write-out",
        "%{http_code}",
        url,
    ]
    if not os.access(curl[0], os.X_OK):
        print(f"SKIP restricted+inherit HTTPS: system curl unavailable: {curl[0]}")
        return
    host = subprocess.run(curl, env={}, capture_output=True, text=True, check=False)
    if host.returncode or host.stdout != "200":
        print(
            f"SKIP restricted+inherit HTTPS: host probe to {url} failed "
            f"(exit {host.returncode}, HTTP {host.stdout}): {host.stderr.strip()}"
        )
        return

    with tempfile.TemporaryDirectory(prefix="a13n-seatbelt-https-") as temporary:
        root = Path(temporary).resolve()
        device = Device(
            binary,
            root,
            egress="inherit",
            execution={},
            sandbox={
                "mode": "restricted",
                "grants": [{"path": str(root / "workspace"), "access": "read_write"}],
            },
        )
        try:
            device.open()
            boundary = device.call("environment.describe", {"context": context("https")})["descriptor"]["boundary"]
            assert boundary["backend"] == "macos_seatbelt" and boundary["egress"] == "inherit", boundary
            result = device.shell(shlex.join(curl))
            stdout, stderr = (
                base64.b64decode(result["output"][stream]["preview"]["data"] + "===").decode()
                for stream in ("stdout", "stderr")
            )
            assert (result["status"]["exit_code"], stdout) == (0, "200"), (result["status"], stdout, stderr)
            device.close()
        finally:
            device.shutdown()
    print(f"PASS restricted+inherit HTTPS: system DNS and verified TLS to {url}")


def verify_cleanup(binary, failure):
    with tempfile.TemporaryDirectory(prefix="a13n-seatbelt-cleanup-") as temporary:
        root = Path(temporary).resolve()
        device = Device(
            binary,
            root,
            egress="deny",
            execution={},
            sandbox={
                "mode": "restricted",
                "grants": [{"path": str(root / "workspace"), "access": "read_write"}],
            },
        )
        try:
            device.open()
            device.call(
                "process.start",
                {
                    "context": context("start"),
                    "request": {
                        "command": {
                            "kind": "shell",
                            "profile_id": device.profile,
                            "script": "while :; do printf x >> heartbeat; sleep 0.02; done",
                        }
                    },
                },
            )
            heartbeat = device.workspace / "heartbeat"
            deadline = time.monotonic() + 10
            while not heartbeat.exists():
                assert time.monotonic() < deadline, "payload did not start"
                time.sleep(0.02)
            if failure == "close":
                device.close()
            elif failure == "broker":
                device.process.kill()
                device.process.wait(timeout=10)
            else:
                rows = subprocess.check_output(["/bin/ps", "-axo", "pid=,ppid=,command="], text=True)
                workers = [
                    int(parts[0])
                    for row in rows.splitlines()
                    if len(parts := row.split(None, 2)) == 3
                    and parts[1] == str(device.process.pid)
                    and "--internal-session-worker" in parts[2]
                ]
                assert len(workers) == 1, workers
                os.kill(workers[0], signal.SIGKILL)
            # The payload appends every 0.02 s, so a size unchanged across 0.15 s proves it stopped.
            deadline = time.monotonic() + 3
            size = heartbeat.stat().st_size
            while True:
                time.sleep(0.15)
                current = heartbeat.stat().st_size
                if current == size:
                    break
                assert time.monotonic() < deadline, f"payload survived {failure}"
                size = current
        finally:
            device.shutdown()
    print(f"PASS {failure}: managed command stops")


def verify_state_recovery(binary, crash):
    with tempfile.TemporaryDirectory(prefix="a13n-worker-recovery-") as temporary:
        root = Path(temporary).resolve()
        scratch = root / "tmp"
        scratch.mkdir()
        device = Device(
            binary,
            root,
            execution={},
            egress="inherit",
            environment={"TMPDIR": str(scratch)},
            sandbox={"mode": "restricted", "grants": [{"path": str(root / "workspace"), "access": "read_write"}]},
        )
        try:
            device.open()
            device.success('mkdir "$HOME/cache" && echo data > "$HOME/cache/entry"')
            (state,) = scratch.glob("a13n-session-*")
            assert state.stat().st_mode & 0o777 == 0o700
            if crash:
                device.process.kill()
                device.process.wait(timeout=10)
            else:
                device.success('chmod 0555 "$HOME/cache"')
                device.call("session.close", {}, error="internal_error")
                assert (state / "home/cache/entry").exists()
                device.process.stdin.close()
                device.process.wait(timeout=20)
            # Reopen the same runtime with a fresh broker and no Session. Only the
            # recorded directory is owned, even when another name has the same prefix.
            unrelated = scratch / "a13n-session-unrelated"
            unrelated.mkdir()
            device.process.stdin.close()
            device.process.stdout.close()
            device.session = None
            device.process = subprocess.Popen(
                [binary, "--config", str(root / "envd.json")],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=device.log,
                env={
                    "HOME": str(root),
                    "PATH": os.environ["PATH"],
                    "TMPDIR": str(scratch),
                    "A13N_ENVD_RUNTIME_DIR": str(root / "runtime"),
                },
            )
            device.call("initialize", {"client": {"name": "recovery", "version": "1"}})
            assert not state.exists()
            assert unrelated.is_dir()
        finally:
            device.shutdown()
    print(f"PASS worker state recovery: crash={crash}")


def main():
    from concurrent.futures import ThreadPoolExecutor

    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--https-smoke", action="store_true", help="run only the online DNS/TLS probe")
    args = parser.parse_args()
    binary = str(Path(args.binary).resolve())
    if args.https_smoke:
        verify_https(binary)
        return
    tasks = [
        (verify_sandbox, binary, "inherit"),
        (verify_sandbox, binary, "deny"),
        (verify_cleanup, binary, "close"),
        (verify_cleanup, binary, "worker"),
        (verify_cleanup, binary, "broker"),
        (verify_state_recovery, binary, False),
        (verify_state_recovery, binary, True),
    ]
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = [pool.submit(fn, *fn_args) for fn, *fn_args in tasks]
        for future in futures:
            future.result()


if __name__ == "__main__":
    main()

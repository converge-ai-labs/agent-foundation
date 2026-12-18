"""Opt-in real-kernel test: python3 egress_linux.py /path/to/a13n-envd.

Run in a disposable Linux sandbox with namespace permissions and HTTPS access.
--local-network-fixture additionally requires CAP_NET_ADMIN in the outer sandbox.
Only generated fake credentials are used; no provider credential is sent to envd.
"""

import argparse
import base64
import json
import os
import select
import shlex
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path


class Device:
    def __init__(
        self,
        binary,
        root,
        *,
        egress="controlled",
        execution=None,
        environment=None,
        arguments=(),
        user=None,
        sandbox=None,
        monitoring=None,
        bootstrap_directory=None,
    ):
        # This disposable test image provisions UID/GID 1000. The production
        # daemon no longer assumes any account when launched as root.
        if execution is None and user is None and os.geteuid() == 0:
            execution = {"uid": 1000, "gid": 1000}
        self.workspace = root / "workspace"
        self.workspace.mkdir()
        if os.geteuid() == 0:
            root.chmod(0o755)
            identity = execution or {}
            os.chown(self.workspace, identity.get("uid", 1000), identity.get("gid", 1000))
        (root / ".a13n").mkdir()
        (root / ".a13n" / ".env").write_text("BROKER_PRIVATE=must-not-be-readable")
        config = (bootstrap_directory or root) / "envd.json"
        config.write_text(
            json.dumps(
                {
                    "device_id": "device-egress-test",
                    "default_working_directory": str(self.workspace),
                    "full_control": True,
                    "egress": {"mode": egress},
                    **({"monitoring": monitoring} if monitoring is not None else {}),
                    **({"sandbox": sandbox} if sandbox is not None else {}),
                    **({"execution": execution} if execution is not None else {}),
                }
            )
        )
        self.log = (root / "stderr").open("wb")
        if user is not None:
            for path in [root, *root.rglob("*")]:
                os.chown(path, user, user)
        self.process = subprocess.Popen(
            [binary, "--config", str(config), *arguments],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(root),
                "LANG": "C.UTF-8",
                "HOST_ONLY_SECRET": "must-not-be-inherited",
                "HTTPS_PROXY": "http://invalid.invalid:1",
                "A13N_ENVD_RUNTIME_DIR": str(root / "runtime"),
                **(environment or {}),
            },
            **({"user": user, "group": user, "extra_groups": []} if user is not None else {}),
        )
        self.session = None
        self.sequence = 0
        self.descriptor = self.call(
            "initialize",
            {"client": {"name": "egress-integration", "version": "1"}},
        )["descriptor"]

    def call(self, method, params, error=None, *, device_scope=False, timeout=60):
        self.sequence += 1
        payload = {"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params}
        if self.session and not device_scope:
            payload["eip_session"] = self.session
            payload["eip_owner_epoch"] = 1
        body = json.dumps(payload).encode()
        self.process.stdin.write(
            f"Content-Length: {len(body)}\r\nContent-Type: application/json; charset=utf-8\r\n\r\n".encode() + body
        )
        self.process.stdin.flush()
        header = b""
        deadline = time.monotonic() + timeout
        while not header.endswith(b"\r\n\r\n"):
            assert time.monotonic() < deadline, f"timed out: {method}"
            if not select.select([self.process.stdout], [], [], 1)[0]:
                continue
            byte = os.read(self.process.stdout.fileno(), 1)
            assert byte, f"daemon disconnected: {method}"
            header += byte
        length = int(header.split(b"Content-Length: ")[1].split(b"\r\n")[0])
        body = b""
        while len(body) < length:
            assert time.monotonic() < deadline, f"partial response: {method}"
            if select.select([self.process.stdout], [], [], 1)[0]:
                chunk = os.read(self.process.stdout.fileno(), length - len(body))
                assert chunk, "EOF in response"
                body += chunk
        response = json.loads(body)
        if error:
            assert response["error"]["data"]["error_type"] == error, response
            return response["error"]
        assert "error" not in response, (response, Path(self.log.name).read_text()[-2000:])
        return response["result"]

    def open(self, policy=None):
        result = self.call(
            "session.open",
            {
                "expected_device_id": self.descriptor["device_id"],
                "expected_generation": self.descriptor["generation"],
                "configuration": {
                    "working_directory": str(self.workspace),
                    **({"egress": policy} if policy is not None else {}),
                },
            },
        )["descriptor"]
        self.session = result["session_id"]
        self.profile = result["shell_profiles"][0]["profile_id"]
        assert self.call("environment.readiness", {"context": {"operation_id": "op-ready"}})["ready"]
        return result.get("egress")

    def shell(self, script, operation=None, environment=None, error=None):
        request = {"command": {"kind": "shell", "profile_id": self.profile, "script": script}}
        if environment:
            request["environment"] = environment
        return self.call(
            "shell.exec",
            {"context": {"operation_id": operation or "op-" + uuid.uuid4().hex[:12]}, "request": request},
            error,
        )

    def success(self, script, **kwargs):
        result = self.shell(script, **kwargs)
        assert result["status"]["exit_code"] == 0, result
        return self.read_shell_output(result, "stdout")

    def read_shell_output(self, result, stream):
        info = result["output"][stream]
        preview = info.get("preview")
        retained = info["retained_bytes"]
        data = base64.b64decode(preview["data"] + "===") if preview is not None else b""
        if len(data) == retained:
            return data.decode()
        # Read the complete retained prefix. Preview bytes are not a read cursor.
        chunks = []
        offset = 0
        while offset < retained:
            page = self.call(
                "output.read",
                {
                    "context": {"operation_id": "op-" + uuid.uuid4().hex[:12]},
                    "reference": info["reference"],
                    "start_offset": offset,
                },
            )
            chunk = base64.b64decode(page["data"]["data"] + "===")
            assert chunk and page["start_offset"] == offset, page
            offset += len(chunk)
            assert page["next_offset"] == offset <= retained, page
            chunks.append(chunk)
        return b"".join(chunks).decode()

    def close(self):
        if self.session:
            assert self.call("session.close", {})["closed"]
            self.session = None

    def shutdown(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.log.close()


def network_fixture(device):
    address = "93.184.216.34"
    subprocess.run(["ip", "address", "add", address + "/32", "dev", "lo"], check=True)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tcp = socket.socket()
    try:
        udp.bind((address, 0))
        tcp.bind((address, 0))
        tcp.listen()
        udp.settimeout(15)
        tcp.settimeout(15)

        def echo_udp():
            payload, peer = udp.recvfrom(4096)
            udp.sendto(payload, peer)

        def echo_tcp():
            connection, _ = tcp.accept()
            with connection:
                connection.sendall(connection.recv(4096))

        workers = [threading.Thread(target=echo_udp), threading.Thread(target=echo_tcp)]
        for worker in workers:
            worker.start()
        script = f"import socket\nfor kind,port in [(socket.SOCK_DGRAM,{udp.getsockname()[1]}),(socket.SOCK_STREAM,{tcp.getsockname()[1]})]:\n s=socket.socket(socket.AF_INET,kind);s.settimeout(5);s.connect(('93.184.216.34',port));s.sendall(b'egress-echo');assert s.recv(64)==b'egress-echo';s.close()"
        device.success("python3 -c " + shlex.quote(script))
        for worker in workers:
            worker.join(timeout=15)
            assert not worker.is_alive()
    finally:
        udp.close()
        tcp.close()
        subprocess.run(["ip", "address", "del", address + "/32", "dev", "lo"], check=True)


def cleanup_failure(device):
    device.open({"destinations": {"mode": "allowlist", "hosts": []}})
    parent = device.workspace / "cleanup-failure"
    device.success("mkdir " + shlex.quote(str(parent)))
    device.call(
        "file.open_writer",
        {
            "context": {"operation_id": "op-cleanup-failure"},
            "path": {"path": str(parent / "target")},
            "mode": "create",
        },
    )
    assert list(parent.glob(".eip-stage-*")), "writer did not create staging file"
    parent.chmod(0o555)
    try:
        # Worker death must not hide a failed persistent staging cleanup.
        device.call("session.close", {}, error="internal_error")
        assert list(parent.glob(".eip-stage-*")), "expected denied staging cleanup"
        device.session = None
    finally:
        parent.chmod(0o755)


def broker_death(device):
    device.open({"destinations": {"mode": "allowlist", "hosts": []}})
    heartbeat = device.workspace / "heartbeat"
    script = (
        "import os,time; os.setsid(); "
        + f"path={str(heartbeat)!r}; "
        + "\nwhile True:\n open(path,'w').write(str(time.time_ns()));time.sleep(.05)"
    )
    device.success(
        "python3 -c "
        + shlex.quote(script)
        + " </dev/null >/dev/null 2>&1 & "
        + "for i in $(seq 1 100); do test -s "
        + shlex.quote(str(heartbeat))
        + " && exit 0; sleep .05; done; exit 1"
    )
    deadline = time.monotonic() + 5
    while not heartbeat.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert heartbeat.exists(), "detached descendant did not start"
    device.process.kill()
    device.process.wait(timeout=5)
    # PDEATHSIG and namespace PID 1 must kill even a descendant that called setsid.
    time.sleep(1)
    stopped = heartbeat.stat().st_mtime_ns
    time.sleep(0.3)
    assert heartbeat.stat().st_mtime_ns == stopped, "descendant survived broker death"
    device.session = None


def run(binary, local_network, http_host):
    with tempfile.TemporaryDirectory(prefix="a13n-egress-test-") as directory:
        root = Path(directory)
        device = Device(binary, root)
        try:
            user, password = "egress-user", uuid.uuid4().hex
            github = http_host == "api.github.com"
            value = "application/json" if github else base64.b64encode(f"{user}:{password}".encode()).decode()
            binding = {"env": "TEST_TOKEN", "value": value, "inject_hosts": [http_host]}
            status = device.open(
                {"destinations": {"mode": "allowlist", "hosts": [http_host, "93.184.216.34"]}, "secrets": [binding]}
            )
            device.success(
                "sudo -n --preserve-env=SSL_CERT_FILE,CURL_CA_BUNDLE curl --fail --max-time 20 -sS https://"
                + http_host
                + "/ >/dev/null"
            )
            marker = status["secrets"][0]["sentinel"]
            assert status["revision"] == 1 and value not in json.dumps(status)
            baseline = 'printf \'%s\' "$TEST_TOKEN"; test -z "$HOST_ONLY_SECRET$HTTPS_PROXY"; test ! -w /etc'
            assert device.success(baseline, operation="op-replay") == marker
            if github:
                # GitHub rejects an unsupported Accept value with 415. A 200 after
                # injecting application/json proves replacement without a real token.
                device.success(
                    """test "$(curl --max-time 20 -sS -o /dev/null -w '%{http_code}' https://api.github.com/ -H 'Accept: application/xml')" = 415"""
                )
                auth = 'curl --fail-with-body --max-time 20 -sS https://api.github.com/ -H "Accept: $TEST_TOKEN"'
                assert "current_user_url" in json.loads(device.success(auth))
                echoed = device.success(auth.replace("-sS", "-sS -D -"))
            else:
                auth = f'curl --fail-with-body --max-time 20 -sS https://{http_host}/basic-auth/{user}/{password} -H "Authorization: Basic $TEST_TOKEN"'
                assert json.loads(device.success(auth))["authenticated"] is True
                echoed = device.success(
                    f'curl --fail-with-body --max-time 20 -sS https://{http_host}/headers -H "Authorization: Basic $TEST_TOKEN"'
                )
            assert marker in echoed and value not in echoed
            device.success(f"test ! -e {root}/.a13n/.env; test ! -s {root}/envd.json; touch {device.workspace}/allowed")
            device.call(
                "file.write_text",
                {
                    "context": {"operation_id": "op-ro"},
                    "path": {"path": "/etc/egress-test-denied"},
                    "mode": "create",
                    "text": "deny",
                },
                error="denied",
            )
            socket_check = "import socket,os\na,b=socket.socketpair();a.send(b'ok');assert b.recv(2)==b'ok'\ns=socket.socket(socket.AF_UNIX);s.bind('native.sock');s.close();os.unlink('native.sock')"
            device.success("python3 -c " + shlex.quote(socket_check))
            device.shell("true", environment={"unset": ["TEST_TOKEN"]}, error="invalid_params")
            device.call("egress.update", {"expected_revision": 99}, error="conflict")
            updated = device.call(
                "egress.update",
                {
                    "expected_revision": 1,
                    "set_secrets": [{"env": "NEW_TOKEN", "value": "second-fake-value", "inject_hosts": [http_host]}],
                },
            )["egress"]
            assert updated["revision"] == 2
            assert device.success(baseline, operation="op-replay") == marker
            assert device.success('printf "%s" "$NEW_TOKEN"').startswith("a13n_")
            if local_network:
                network_fixture(device)
            device.call(
                "egress.update",
                {
                    "expected_revision": 2,
                    "destinations": {"mode": "allowlist", "hosts": []},
                    "remove_secrets": ["TEST_TOKEN", "NEW_TOKEN"],
                },
            )
            device.success(f"curl --max-time 2 -sS https://{http_host}/headers >/dev/null 2>&1; test $? -ne 0")
            device.close()
            # Repeated successful closes must return reservations to Device capacity.
            for _ in range(3):
                device.open({"destinations": {"mode": "allowlist", "hosts": []}})
                device.close()
            cleanup_failure(device)
            broker_death(device)
            print(
                json.dumps(
                    {
                        "egress": "passed",
                        "https_auth": not github,
                        "header_substitution": True,
                        "redaction": True,
                        "hot_update": True,
                        "replay": True,
                        "filesystem": True,
                        "quota_reuse": True,
                        "cleanup_failure": True,
                        "broker_death": True,
                        "tcp_udp_fixture": local_network,
                    }
                )
            )
        finally:
            device.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--local-network-fixture", action="store_true")
    parser.add_argument(
        "--http-host", choices=["httpbin.org", "httpbingo.org", "api.github.com"], default="httpbin.org"
    )
    args = parser.parse_args()
    run(str(Path(args.binary).resolve()), args.local_network_fixture, args.http_host)

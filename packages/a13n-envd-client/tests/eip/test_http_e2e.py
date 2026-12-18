from __future__ import annotations

import asyncio
import json
import os
import socket
from pathlib import Path

import pytest
from a13n_envd_client import EIPDeviceConnection, EIPTransportError, HttpTransport
from a13n_envd_client.eip.v1 import EIPPath, FileWriteMode

from .test_stdio_e2e import device_path

_TOKEN = "test-http-attachment-token"
_DEVICE_ID = "env-http-e2e"


def a13n_envd_binary() -> Path:
    configured = os.environ.get("A13N_ENVD_TEST_BINARY")
    if configured is None:
        pytest.skip("set A13N_ENVD_TEST_BINARY to run Rust daemon E2E tests")
    binary = Path(configured)
    assert binary.is_file(), f"a13n-envd test binary does not exist: {binary}"
    return binary


def reserve_port() -> int:
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


async def wait_until_listening(port: int) -> None:
    for _ in range(100):
        try:
            _reader, writer = await asyncio.open_connection("127.0.0.1", port)
        except OSError:
            await asyncio.sleep(0.03)
            continue
        writer.close()
        await writer.wait_closed()
        return
    raise AssertionError("a13n-envd HTTP listener did not become ready")


async def start_daemon(tmp_path: Path, port: int) -> tuple[asyncio.subprocess.Process, Path]:
    runtime = tmp_path / "runtime"
    workspace = tmp_path / "workspace"
    runtime.mkdir()
    workspace.mkdir()
    credential = tmp_path / "attachment-token"
    credential.write_text(f"{_TOKEN}\n")
    config = tmp_path / "a13n-envd.json"
    config.write_text(json.dumps({"default_working_directory": str(workspace)}))
    environment = {
        "A13N_ENVD_DEVICE_ID": _DEVICE_ID,
        "A13N_ENVD_TRANSPORT": "http",
        "A13N_ENVD_HTTP_BIND": f"127.0.0.1:{port}",
        "A13N_ENVD_HTTP_CREDENTIAL_FILE": str(credential),
        "A13N_ENVD_HTTP_PLAINTEXT_SCOPE": "loopback",
        "A13N_ENVD_RUNTIME_DIR": str(runtime),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
    }
    if os.name == "nt":
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    process = await asyncio.create_subprocess_exec(
        str(a13n_envd_binary()),
        "--config",
        str(config),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
    )
    await wait_until_listening(port)
    return process, workspace


async def stop_daemon(process: asyncio.subprocess.Process) -> bytes:
    terminated_by_test = process.returncode is None
    if terminated_by_test:
        process.terminate()
    returncode = await asyncio.wait_for(process.wait(), timeout=5)
    assert process.stderr is not None
    stderr = await process.stderr.read()
    expected_code = 1 if os.name == "nt" and terminated_by_test else 0
    assert returncode == expected_code, stderr.decode("utf-8", errors="replace")
    return stderr


def test_real_daemon_http_auth_transfers_and_sequential_sessions(tmp_path: Path) -> None:
    async def scenario() -> None:
        port = reserve_port()
        process, workspace = await start_daemon(tmp_path, port)
        endpoint = f"http://127.0.0.1:{port}"
        try:
            with pytest.raises(EIPTransportError, match=r"before admission \(401\)"):
                await EIPDeviceConnection.initialize(
                    HttpTransport(endpoint, "wrong-token", request_timeout=5),
                    expected_device_id=_DEVICE_ID,
                    request_timeout=5,
                )

            first_device = await EIPDeviceConnection.initialize(
                HttpTransport(endpoint, _TOKEN, request_timeout=5), expected_device_id=_DEVICE_ID, request_timeout=5
            )
            first = await first_device.open_session(required_methods=("file.open_reader", "file.open_writer"))
            generation = first.generation
            path = EIPPath(path=device_path(workspace / "binary.dat"))
            payload = bytes(range(256)) * 16
            async with first.open_writer(path, mode=FileWriteMode.CREATE) as writer:
                await writer.write(payload[:777])
                await writer.write(payload[777:])
                committed = await writer.commit()
            assert committed.transferred_bytes == len(payload)
            assert (workspace / "binary.dat").read_bytes() == payload

            downloaded = bytearray()
            async with first.open_reader(path) as reader:
                async for chunk in reader:
                    downloaded.extend(chunk)
            assert bytes(downloaded) == payload
            await first.close()
            await first_device.close()

            second_device = await EIPDeviceConnection.initialize(
                HttpTransport(endpoint, _TOKEN, request_timeout=5), expected_device_id=_DEVICE_ID, request_timeout=5
            )
            second = await second_device.open_session(required_methods=())
            assert second.generation == generation
            await second.close()
            await second_device.close()
        finally:
            stderr = await stop_daemon(process)
        assert _TOKEN.encode() not in stderr

    asyncio.run(scenario())

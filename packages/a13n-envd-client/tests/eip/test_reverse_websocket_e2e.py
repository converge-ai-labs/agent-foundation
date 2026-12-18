from __future__ import annotations

import asyncio
import base64
import json
import os
import ssl
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from a13n_envd_client import AcceptedWebSocketTransport, EIPDeviceConnection, EIPMethodError, EIPTransportClosedError
from a13n_envd_client.eip.v1 import (
    ArgvCommand,
    CommandRequest,
    EIPCallContext,
    EIPPath,
    EncodedBytes,
    ErrorType,
    ExecutableName,
    FileWriteMode,
    ProcessStartParams,
    ProcessWaitCondition,
    ProcessWaitParams,
    ProcessWriteStdinParams,
    ReceiptGetParams,
)
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.http11 import Request, Response

from .test_stdio_e2e import device_path

_TOKEN = "test-attachment-token-without-secret-meaning"
_DEVICE_ID = "env-websocket-e2e"
_TLS_FIXTURES = Path(__file__).parent / "fixtures" / "tls"


def a13n_envd_binary() -> Path:
    configured = os.environ.get("A13N_ENVD_TEST_BINARY")
    if configured is None:
        pytest.skip("set A13N_ENVD_TEST_BINARY to run Rust daemon E2E tests")
    binary = Path(configured)
    assert binary.is_file(), f"a13n-envd test binary does not exist: {binary}"
    return binary


async def start_daemon(
    binary: Path,
    *,
    endpoint: str,
    credential_file: Path,
    config_file: Path,
    runtime_dir: Path,
    ca_file: Path | None = None,
) -> asyncio.subprocess.Process:
    environment = {
        "A13N_ENVD_DEVICE_ID": _DEVICE_ID,
        "A13N_ENVD_TRANSPORT": "reverse_websocket",
        "A13N_ENVD_REVERSE_WS_URL": endpoint,
        "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE": str(credential_file),
        "A13N_ENVD_RUNTIME_DIR": str(runtime_dir),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
    }
    if os.name == "nt":
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    if ca_file is not None:
        environment["A13N_ENVD_REVERSE_WS_CA_FILE"] = str(ca_file)
    return await asyncio.create_subprocess_exec(
        str(binary),
        "--config",
        str(config_file),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
    )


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


def prepare_config(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    runtime = tmp_path / "runtime"
    workspace = tmp_path / "workspace"
    runtime.mkdir()
    workspace.mkdir()
    secrets = workspace / "secrets"
    secrets.mkdir()
    credential = secrets / "attachment-token"
    credential.write_text(f"{_TOKEN}\n")
    config = tmp_path / "a13n-envd.json"
    config.write_text(json.dumps({"default_working_directory": str(workspace)}))
    return runtime, workspace, credential, config


async def open_listener(
    *,
    tls: bool,
    certificate: str = "server.pem",
    authorize: Callable[[ServerConnection, Request], Awaitable[Response | None] | Response | None],
) -> tuple[Server, asyncio.Queue[ServerConnection], str]:
    accepted: asyncio.Queue[ServerConnection] = asyncio.Queue()

    async def handler(connection: ServerConnection) -> None:
        pong_waiter = await connection.ping(b"before-initialize")
        await pong_waiter
        await accepted.put(connection)
        await connection.wait_closed()

    tls_context: ssl.SSLContext | None = None
    if tls:
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_context.load_cert_chain(
            _TLS_FIXTURES / certificate,
            _TLS_FIXTURES / "server-key.pem",
        )
    server = await serve(
        handler,
        "127.0.0.1",
        0,
        ssl=tls_context,
        subprotocols=["eip.v1"],
        compression=None,
        process_request=authorize,
        ping_interval=None,
    )
    assert server.sockets
    port = server.sockets[0].getsockname()[1]
    scheme = "wss" if tls else "ws"
    return server, accepted, f"{scheme}://127.0.0.1:{port}/eip"


@pytest.mark.parametrize("tls", [False, True], ids=["ws", "wss"])
def test_real_daemon_authenticates_transfers_and_reconnects(tmp_path: Path, tls: bool) -> None:
    async def scenario() -> None:
        observed_authorization: list[str | None] = []

        async def authorize(connection: ServerConnection, request: Request) -> Response | None:
            authorization = request.headers.get("Authorization")
            observed_authorization.append(authorization)
            if authorization != f"Bearer {_TOKEN}":
                return connection.respond(401, "unauthorized")
            return None

        server, accepted, endpoint = await open_listener(tls=tls, authorize=authorize)
        runtime, workspace, credential, config = prepare_config(tmp_path)
        process = await start_daemon(
            a13n_envd_binary(),
            endpoint=endpoint,
            credential_file=credential,
            config_file=config,
            runtime_dir=runtime,
            ca_file=_TLS_FIXTURES / "ca.pem" if tls else None,
        )
        try:
            first_connection = await asyncio.wait_for(accepted.get(), timeout=5)
            first_device = await EIPDeviceConnection.initialize(
                AcceptedWebSocketTransport(first_connection), expected_device_id=_DEVICE_ID, request_timeout=5
            )
            first = await first_device.open_session(required_methods=("file.open_reader", "file.open_writer"))
            generation = first.generation

            path = EIPPath(path=device_path(workspace / "binary.dat"))
            payload = bytes(range(256)) * 8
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

            original_descriptor = first.descriptor
            await first_connection.close()
            await first_device.close()
            second_connection = await asyncio.wait_for(accepted.get(), timeout=5)
            second_device = await EIPDeviceConnection.initialize(
                AcceptedWebSocketTransport(second_connection), expected_device_id=_DEVICE_ID, request_timeout=5
            )
            second = await second_device.attach_session(original_descriptor)
            assert second.session_id == original_descriptor.session_id
            assert second.generation == generation
            assert (await second.describe()).generation == generation
            await second.close()
            await second_device.close()
        finally:
            stderr = await stop_daemon(process)
            server.close()
            await server.wait_closed()
        assert observed_authorization == [f"Bearer {_TOKEN}", f"Bearer {_TOKEN}"]
        assert _TOKEN.encode() not in stderr

    asyncio.run(scenario())


@pytest.mark.skipif(os.name != "posix", reason="uses POSIX subprocess pipes and shutdown")
@pytest.mark.parametrize("isolated", [False, True], ids=["local", "isolated-worker"])
def test_disconnect_abandons_wait_but_preserves_owned_stdin_evidence(tmp_path: Path, isolated: bool) -> None:
    if isolated and sys.platform != "linux":
        pytest.skip("requires the Linux no-new-privileges worker")

    async def scenario() -> None:
        server, accepted, endpoint = await open_listener(tls=False, authorize=lambda _connection, _request: None)
        runtime, workspace, credential, config = prepare_config(tmp_path)
        python = Path(sys.executable).resolve()
        config.write_text(
            json.dumps(
                {
                    "default_working_directory": str(workspace),
                    "trusted_executable_roots": [str(python.parent)],
                    **({"execution": {"allow_sudo": False}} if isolated else {}),
                    "limits": {"max_concurrent_operations": 4, "max_operation_records": 4},
                }
            )
        )
        process = await start_daemon(
            a13n_envd_binary(), endpoint=endpoint, credential_file=credential, config_file=config, runtime_dir=runtime
        )
        size = 300_000
        try:
            first_connection = await asyncio.wait_for(accepted.get(), timeout=5)
            first_device = await EIPDeviceConnection.initialize(
                AcceptedWebSocketTransport(first_connection), expected_device_id=_DEVICE_ID, request_timeout=10
            )
            first = await first_device.open_session(required_methods=("process.start", "process.write_stdin"))
            started = await first.client.process_start(
                ProcessStartParams(
                    context=EIPCallContext(operation_id="blocked-reader"),
                    request=CommandRequest(
                        command=ArgvCommand(
                            kind="argv",
                            executable_spec=ExecutableName(kind="name", name=python.name),
                            arguments=(
                                "-c",
                                "import os,pathlib,sys,time\n"
                                "os.read(0, 1)\n"
                                "pathlib.Path('read-started').touch()\n"
                                "while not pathlib.Path('resume-stdin').exists(): time.sleep(0.01)\n"
                                "print(len(sys.stdin.buffer.read()) + 1, flush=True)\n"
                                "while not pathlib.Path('exit-process').exists(): time.sleep(0.01)\n",
                            ),
                        ),
                        keep_stdin_open=True,
                    ),
                )
            )
            waiting = ProcessWaitParams(
                context=EIPCallContext(operation_id="wait-over-disconnect", timeout_ms=15_000),
                handle=started.process.handle,
                condition=ProcessWaitCondition.TREE_CLEANED,
            )
            writing = ProcessWriteStdinParams(
                context=EIPCallContext(operation_id="write-over-disconnect", timeout_ms=15_000),
                handle=started.process.handle,
                data=EncodedBytes(encoding="base64", data=base64.b64encode(b"x" * size).decode().rstrip("=")),
                close_after_write=True,
            )
            wait = asyncio.create_task(first.client.process_wait(waiting))
            write = asyncio.create_task(first.client.process_write_stdin(writing))
            async with asyncio.timeout(5):
                while not (workspace / "read-started").exists():
                    await asyncio.sleep(0.01)
            await first_connection.close()
            replies = await asyncio.gather(wait, write, return_exceptions=True)
            assert all(isinstance(reply, EIPTransportClosedError) for reply in replies), replies
            await first_device.close()

            second_connection = await asyncio.wait_for(accepted.get(), timeout=5)
            second_device = await EIPDeviceConnection.initialize(
                AcceptedWebSocketTransport(second_connection), expected_device_id=_DEVICE_ID, request_timeout=10
            )
            second = await second_device.attach_session(first.descriptor)
            # The old carrier request was aborted before its response existed.
            # Its active-only ID is available immediately on the new attachment.
            short_wait = waiting.model_copy(
                update={"context": EIPCallContext(operation_id="wait-over-disconnect", timeout_ms=100)}
            )
            with pytest.raises(EIPMethodError) as expired:
                await second.client.process_wait(short_wait)
            assert expired.value.error.data.error_type is ErrorType.TIMEOUT
            with pytest.raises(EIPMethodError) as pending:
                await second.client.process_write_stdin(writing)
            assert pending.value.error.data.error_type is ErrorType.OPERATION_IN_PROGRESS

            (workspace / "resume-stdin").touch()
            async with asyncio.timeout(5):
                while True:
                    try:
                        written = await second.client.process_write_stdin(writing)
                        break
                    except EIPMethodError as error:
                        assert error.error.data.error_type is ErrorType.OPERATION_IN_PROGRESS
                        await asyncio.sleep(0.01)
            assert written.accepted_bytes == size
            assert not written.stdin_open
            retained = await second.client.receipt_get(
                ReceiptGetParams(
                    context=EIPCallContext(operation_id="recovered-receipt"), operation_id=writing.context.operation_id
                )
            )
            assert retained.receipt == written.receipt
            (workspace / "exit-process").touch()
            finished = await second.client.process_wait(waiting)
            reader = second.open_output(finished.process.output.stdout.reference)
            assert b"".join([chunk async for chunk in reader]).strip() == str(size).encode()
            await second.close()
            await second_device.close()
        finally:
            try:
                await stop_daemon(process)
            finally:
                server.close()
                await server.wait_closed()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("certificate", "ca_file"),
    [
        pytest.param("server.pem", None, id="untrusted-ca"),
        # This self-signed fixture is trusted, but only covers localhost, not 127.0.0.1.
        pytest.param("server-localhost.pem", _TLS_FIXTURES / "server-localhost.pem", id="hostname-mismatch"),
    ],
)
def test_invalid_tls_stops_daemon_without_leaking_token(tmp_path: Path, certificate: str, ca_file: Path | None) -> None:
    async def scenario() -> None:
        observed_requests: list[Request] = []

        async def authorize(connection: ServerConnection, request: Request) -> Response | None:
            observed_requests.append(request)
            return None

        server, accepted, endpoint = await open_listener(tls=True, certificate=certificate, authorize=authorize)
        runtime, _workspace, credential, config = prepare_config(tmp_path)
        process = await start_daemon(
            a13n_envd_binary(),
            endpoint=endpoint,
            credential_file=credential,
            config_file=config,
            runtime_dir=runtime,
            ca_file=ca_file,
        )
        try:
            returncode = await asyncio.wait_for(process.wait(), timeout=5)
            assert process.stderr is not None
            stderr = await process.stderr.read()
            assert returncode != 0
            assert b"reverse WebSocket TLS validation failed" in stderr
            assert _TOKEN.encode() not in stderr
            assert not observed_requests
            assert accepted.empty()
        finally:
            if process.returncode is None:
                process.kill()
                await asyncio.wait_for(process.wait(), timeout=5)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_rejected_token_stops_daemon_without_leaking_it(tmp_path: Path) -> None:
    async def scenario() -> None:
        async def reject(connection: ServerConnection, request: Request) -> Response:
            assert request.headers.get("Authorization") == f"Bearer {_TOKEN}"
            return connection.respond(401, "unauthorized")

        server, _accepted, endpoint = await open_listener(tls=False, authorize=reject)
        runtime, _workspace, credential, config = prepare_config(tmp_path)
        process = await start_daemon(
            a13n_envd_binary(),
            endpoint=endpoint,
            credential_file=credential,
            config_file=config,
            runtime_dir=runtime,
        )
        try:
            returncode = await asyncio.wait_for(process.wait(), timeout=5)
            assert process.stderr is not None
            stderr = await process.stderr.read()
        finally:
            server.close()
            await server.wait_closed()
        assert returncode != 0
        assert b"attachment authorization failed" in stderr
        assert _TOKEN.encode() not in stderr

    asyncio.run(scenario())

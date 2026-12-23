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
from a13n_envd_client import (
    CDP_SUBPROTOCOL,
    CDP_TUNNEL_TOKEN_HEADER,
    AcceptedWebSocketTransport,
    CdpTunnelTransport,
    EIPDeviceConnection,
    EIPMethodError,
    EIPTransportClosedError,
)
from a13n_envd_client.eip.v1 import (
    ArgvCommand,
    BrowserMode,
    BrowserPhase,
    BrowserReason,
    BrowserState,
    BrowserStopAction,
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
from websockets.exceptions import ConnectionClosed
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
    extra_env: dict[str, str] | None = None,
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
    if extra_env is not None:
        environment.update(extra_env)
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


def browser_home(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    root = tmp_path / "desktop"
    if sys.platform == "win32":
        directory = root / "Google/Chrome/User Data"
        environment = {"LOCALAPPDATA": str(root)}
    elif sys.platform == "darwin":
        directory = root / "Library/Application Support/Google/Chrome"
        environment = {"HOME": str(root)}
    else:
        directory = root / "google-chrome"
        environment = {"XDG_CONFIG_HOME": str(root)}
    directory.mkdir(parents=True)
    return directory, environment


async def observe_browser_phase(connection: EIPDeviceConnection, phase: BrowserPhase) -> BrowserState:
    async with asyncio.timeout(5):
        while True:
            snapshot = await connection.browser_describe()
            if snapshot.phase == phase:
                return snapshot
            assert phase == BrowserPhase.FAILED or snapshot.phase != BrowserPhase.FAILED, snapshot
            await asyncio.sleep(0.01)


def test_browser_uses_one_approved_socket_and_disconnects_with_its_exact_carrier(tmp_path: Path) -> None:
    async def scenario() -> None:
        binary = a13n_envd_binary()
        directory, environment = browser_home(tmp_path)
        runtime, _, credential, config = prepare_config(tmp_path)
        profile = tmp_path / "managed"
        config.write_text(json.dumps({"browser": {"mode": "auto", "profile_dir": str(profile)}}))
        upgrade_started = asyncio.Event()
        approve = asyncio.Event()
        browser_fds: asyncio.Queue[ServerConnection] = asyncio.Queue()
        carriers: asyncio.Queue[ServerConnection] = asyncio.Queue()
        tunnels: asyncio.Queue[ServerConnection] = asyncio.Queue()
        browser_requests: list[str] = []
        tunnel_token = "fictional-conformance-token"
        path = "/api/devices/dev-resource/connect"

        async def approve_browser(_connection: ServerConnection, request: Request) -> Response | None:
            browser_requests.append(request.path)
            upgrade_started.set()
            await approve.wait()
            return None

        async def echo_browser(connection: ServerConnection) -> None:
            await browser_fds.put(connection)
            async for message in connection:
                assert isinstance(message, str)
                assert '"Browser.close"' not in message
                await connection.send(message)

        async def authorize(connection: ServerConnection, request: Request) -> Response | None:
            assert request.path == path
            assert request.headers["Authorization"] == f"Bearer {_TOKEN}"
            assert "Sec-WebSocket-Extensions" not in request.headers
            protocol = request.headers["Sec-WebSocket-Protocol"]
            if protocol == CDP_SUBPROTOCOL:
                if request.headers[CDP_TUNNEL_TOKEN_HEADER] != tunnel_token:
                    return connection.respond(403, "invalid token")
            else:
                assert protocol == "eip.v1"
                assert CDP_TUNNEL_TOKEN_HEADER not in request.headers
            return None

        async def route(connection: ServerConnection) -> None:
            await (tunnels if connection.subprotocol == CDP_SUBPROTOCOL else carriers).put(connection)
            await connection.wait_closed()

        ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_context.load_cert_chain(_TLS_FIXTURES / "server.pem", _TLS_FIXTURES / "server-key.pem")
        async with (
            serve(
                echo_browser, "127.0.0.1", 0, process_request=approve_browser, compression=None, max_size=2**21
            ) as browser,
            serve(
                route,
                "127.0.0.1",
                0,
                subprotocols=["eip.v1", CDP_SUBPROTOCOL],
                process_request=authorize,
                ssl=ssl_context,
                compression=None,
                max_size=2**20,
            ) as host,
        ):
            assert browser.sockets and host.sockets
            (directory / "DevToolsActivePort").write_text(f"{browser.sockets[0].getsockname()[1]}\n/devtools/browser\n")
            process = await start_daemon(
                binary,
                endpoint=f"wss://127.0.0.1:{host.sockets[0].getsockname()[1]}{path}",
                credential_file=credential,
                config_file=config,
                runtime_dir=runtime,
                ca_file=_TLS_FIXTURES / "ca.pem",
                extra_env=environment,
            )
            try:
                async with asyncio.timeout(15):
                    carrier = await carriers.get()
                    async with await EIPDeviceConnection.initialize(
                        AcceptedWebSocketTransport(carrier), expected_device_id=_DEVICE_ID
                    ) as device:
                        idle = await device.browser_describe()
                        assert idle.phase == BrowserPhase.IDLE and idle.slot
                        assert not browser_requests
                        first = await device.browser_prepare(idle.slot)
                        assert first.phase == BrowserPhase.PREPARING and first.slot != idle.slot
                        with pytest.raises(EIPMethodError) as fenced:
                            await device.browser_prepare(idle.slot)
                        assert fenced.value.error.data.error_type == ErrorType.CONFLICT
                        await upgrade_started.wait()
                        assert (await device.browser_describe()).phase == BrowserPhase.AWAITING_APPROVAL
                        same = await device.browser_prepare(first.slot, mode=BrowserMode.ATTACH)
                        assert same.slot == first.slot
                        with pytest.raises(EIPMethodError) as conflict:
                            await device.browser_prepare(first.slot, mode=BrowserMode.MANAGED)
                        assert conflict.value.error.data.error_type == ErrorType.CONFLICT
                        approve.set()
                        first_local = await browser_fds.get()
                        prepared = await observe_browser_phase(device, BrowserPhase.PREPARED)
                        assert prepared.slot == first.slot and prepared.mode == BrowserMode.ATTACH
                        assert (
                            await device.browser_open_cdp(first.slot, tunnel_token=tunnel_token)
                        ).phase == BrowserPhase.OPENING
                        data = await tunnels.get()
                        await observe_browser_phase(device, BrowserPhase.CONNECTED)
                        with pytest.raises(EIPMethodError) as already_claimed:
                            await device.browser_open_cdp(first.slot, tunnel_token=tunnel_token)
                        assert already_claimed.value.error.data.error_type == ErrorType.CONFLICT
                        assert browser_requests == ["/devtools/browser"]

                        async def receive() -> str | bytes | None:
                            try:
                                return await data.recv()
                            except ConnectionClosed:
                                return None

                        message = '{"id":7,"result":"' + "é" * 600_000 + '"}'
                        transport = CdpTunnelTransport(
                            receive=receive,
                            send_bytes=data.send,
                            close_socket=data.close,
                            abort_socket=data.transport.abort,
                        )
                        await transport.send(message)
                        assert await transport.recv() == message
                        # A protocol failure on CDP must leave the exact EIP carrier usable.
                        await data.send(b"\x08x")
                        await data.wait_closed()
                        assert data.close_code == 1002
                        await first_local.wait_closed()
                        ended = await observe_browser_phase(device, BrowserPhase.DISCONNECTED)
                        assert ended.reason == BrowserReason.PROTOCOL_ERROR and ended.retained_slot is None
                        second = await device.browser_prepare(ended.slot)
                        second_local = await browser_fds.get()
                        await observe_browser_phase(device, BrowserPhase.PREPARED)
                        await device.browser_open_cdp(second.slot, tunnel_token=tunnel_token)
                        data = await tunnels.get()
                        await observe_browser_phase(device, BrowserPhase.CONNECTED)
                        await carrier.close()
                        await asyncio.gather(data.wait_closed(), second_local.wait_closed())

                    replacement = await carriers.get()
                    async with await EIPDeviceConnection.initialize(
                        AcceptedWebSocketTransport(replacement), expected_device_id=_DEVICE_ID
                    ) as device:
                        observed = await device.browser_describe()
                        assert observed.retained_slot is None
                        assert (observed.generation, observed.slot) == (idle.generation, second.slot)
                        assert (observed.phase, observed.reason) == (
                            BrowserPhase.DISCONNECTED,
                            BrowserReason.CARRIER_LOST,
                        )
                        assert (
                            await device.browser_stop(observed.slot, action=BrowserStopAction.STOP)
                        ).phase == BrowserPhase.STOPPED
                        assert not profile.exists()
            finally:
                approve.set()
                stderr = await stop_daemon(process)
                assert tunnel_token.encode() not in stderr

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("condition", "reason", "mode"),
    [
        ("absent", BrowserReason.EXECUTABLE_NOT_FOUND, BrowserMode.MANAGED),
        ("refused", BrowserReason.EXECUTABLE_NOT_FOUND, BrowserMode.MANAGED),
        ("denied", BrowserReason.APPROVAL_REJECTED, BrowserMode.ATTACH),
        ("corrupt", BrowserReason.ENDPOINT_INVALID, BrowserMode.ATTACH),
    ],
)
def test_auto_selects_managed_only_without_an_endpoint_or_listener(
    tmp_path: Path,
    condition: str,
    reason: BrowserReason,
    mode: BrowserMode,
) -> None:
    async def scenario() -> None:
        binary = a13n_envd_binary()
        directory, environment = browser_home(tmp_path)
        runtime, _, credential, config = prepare_config(tmp_path)
        config.write_text(json.dumps({"browser": {"mode": "auto", "executable": str(tmp_path / "missing-browser")}}))

        async def reject(connection: ServerConnection, _request: Request) -> Response:
            return connection.respond(403, "approval rejected")

        async def unaccepted(_connection: ServerConnection) -> None:
            pytest.fail("refusing browser cannot accept a socket")

        async def authorize(_connection: ServerConnection, _request: Request) -> None:
            return None

        server, accepted, endpoint = await open_listener(tls=False, authorize=authorize)
        async with server, serve(unaccepted, "127.0.0.1", 0, process_request=reject) as browser:
            assert browser.sockets
            port = browser.sockets[0].getsockname()[1]
            if condition == "refused":
                browser.close()
                await browser.wait_closed()
            if condition in ("refused", "denied"):
                (directory / "DevToolsActivePort").write_text(f"{port}\n/devtools/browser\n")
            elif condition == "corrupt":
                (directory / "DevToolsActivePort").write_text(f"{port}\n/devtools/page/unsafe\n")
            process = await start_daemon(
                binary,
                endpoint=endpoint,
                credential_file=credential,
                config_file=config,
                runtime_dir=runtime,
                extra_env=environment,
            )
            try:
                carrier = await asyncio.wait_for(accepted.get(), 5)
                async with await EIPDeviceConnection.initialize(
                    AcceptedWebSocketTransport(carrier), expected_device_id=_DEVICE_ID
                ) as device:
                    idle = await device.browser_describe()
                    await device.browser_prepare(idle.slot)
                    failed = await observe_browser_phase(device, BrowserPhase.FAILED)
                    assert (failed.reason, failed.mode) == (reason, mode)
            finally:
                await stop_daemon(process)

    asyncio.run(scenario())


def test_resume_real_chrome_across_device_reconnect(tmp_path: Path) -> None:
    binary = a13n_envd_binary()
    executable = os.environ.get("A13N_TEST_CHROME")
    if not executable:
        pytest.skip("set A13N_TEST_CHROME to run Chromium CDP integration")

    async def scenario() -> None:
        assert executable is not None
        profile = tmp_path / "chrome-test-profile"
        chrome = await asyncio.create_subprocess_exec(
            executable,
            "--headless=new",
            f"--user-data-dir={profile}",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0",
            "--disable-background-networking",
            "--disable-sync",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(20):
                endpoint_file = profile / "DevToolsActivePort"
                while not endpoint_file.is_file() or len(endpoint_file.read_text().splitlines()) != 2:
                    assert chrome.returncode is None
                    await asyncio.sleep(0.02)
                await exercise(endpoint_file)
        finally:
            if chrome.returncode is None:
                chrome.terminate()
                await asyncio.wait_for(chrome.wait(), timeout=5)

    async def exercise(endpoint_file: Path) -> None:
        runtime, _, credential, config = prepare_config(tmp_path)
        directory, environment = browser_home(tmp_path)
        discovery = directory / "DevToolsActivePort"
        discovery.write_bytes(endpoint_file.read_bytes())
        config.write_text(json.dumps({"browser": {"mode": "attach"}}))
        carriers: asyncio.Queue[ServerConnection] = asyncio.Queue()
        tunnels: asyncio.Queue[ServerConnection] = asyncio.Queue()

        async def route(connection: ServerConnection) -> None:
            await (tunnels if connection.subprotocol == CDP_SUBPROTOCOL else carriers).put(connection)
            await connection.wait_closed()

        async with serve(route, "127.0.0.1", 0, subprotocols=["eip.v1", CDP_SUBPROTOCOL], compression=None) as host:
            assert host.sockets
            process = await start_daemon(
                binary,
                endpoint=f"ws://127.0.0.1:{host.sockets[0].getsockname()[1]}/eip",
                credential_file=credential,
                config_file=config,
                runtime_dir=runtime,
                extra_env=environment,
            )
            try:
                local_id = ""
                target_id = ""
                for epoch in (1, 2):
                    carrier = await carriers.get()
                    async with await EIPDeviceConnection.initialize(
                        AcceptedWebSocketTransport(carrier), expected_device_id=_DEVICE_ID
                    ) as device:
                        if epoch == 1:
                            await device.browser_prepare((await device.browser_describe()).slot)
                            current = await observe_browser_phase(device, BrowserPhase.PREPARED)
                            local_id = current.slot
                            discovery.unlink()  # Resuming cannot succeed by discovering the browser again.
                            for bad in ("", "white space", "\x7f", "é", "x" * 257):
                                with pytest.raises(ValueError, match="continuity key"):
                                    await device.browser_open_resumable_cdp(
                                        current.slot, tunnel_token="test", continuity_key=bad
                                    )
                                with pytest.raises(ValueError, match="tunnel token"):
                                    await device.browser_open_resumable_cdp(
                                        current.slot, tunnel_token=bad, continuity_key="test"
                                    )
                        else:
                            current = await observe_browser_phase(device, BrowserPhase.DISCONNECTED)
                            assert current.slot != local_id and current.retained_slot == local_id
                            with pytest.raises(EIPMethodError) as rejected:
                                await device.browser_open_resumable_cdp(
                                    current.slot, tunnel_token="test", continuity_key="wrong"
                                )
                            assert rejected.value.error.data.error_type == ErrorType.CONFLICT
                        opening = await device.browser_open_resumable_cdp(
                            current.slot, tunnel_token=f"test-{epoch}", continuity_key="fictional-continuity-key"
                        )
                        assert opening.phase == BrowserPhase.OPENING and opening.slot == current.slot
                        if epoch == 2:
                            assert opening.retained_slot == local_id
                        data = await tunnels.get()
                        connected = await observe_browser_phase(device, BrowserPhase.CONNECTED)
                        assert connected.retained_slot == local_id
                        transport = CdpTunnelTransport(receive=data.recv, send_bytes=data.send, close_socket=data.close)
                        target_id = await evaluate(transport, target_id)
                        if epoch == 1:
                            await carrier.close()
                            await data.wait_closed()
                        else:
                            await transport.close()
                            held = await observe_browser_phase(device, BrowserPhase.DISCONNECTED)
                            assert held.retained_slot == local_id and held.slot != current.slot
                            await device.browser_stop(held.slot, action=BrowserStopAction.STOP)
                            assert (await observe_browser_phase(device, BrowserPhase.STOPPED)).retained_slot is None
            finally:
                stderr = await stop_daemon(process)
                assert b"fictional-continuity-key" not in stderr

    async def evaluate(transport: CdpTunnelTransport, target: str) -> str:
        await transport.send(json.dumps({"id": 1, "method": "Target.getTargets"}))
        targets = json.loads(await transport.recv())
        assert targets["id"] == 1 and "sessionId" not in targets
        page = next(info for info in targets["result"]["targetInfos"] if info["type"] == "page")
        assert not page["attached"]
        assert not target or page["targetId"] == target
        await transport.send(
            json.dumps(
                {"id": 2, "method": "Target.attachToTarget", "params": {"targetId": page["targetId"], "flatten": True}}
            )
        )
        attached = json.loads(await transport.recv())
        assert attached["method"] == "Target.attachedToTarget" and "sessionId" not in attached
        session = json.loads(await transport.recv())["result"]["sessionId"]
        expression = "window.saved" if target else "window.saved = 42"
        await transport.send(
            json.dumps(
                {"id": 3, "sessionId": session, "method": "Runtime.evaluate", "params": {"expression": expression}}
            )
        )
        response = json.loads(await transport.recv())
        assert response["sessionId"] == session and response["id"] == 3
        assert response["result"]["result"]["value"] == 42
        return page["targetId"]

    asyncio.run(scenario())

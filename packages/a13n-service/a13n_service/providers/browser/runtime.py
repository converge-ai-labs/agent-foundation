"""Standalone Linux Chromium/display runtime shared by Native and the Browser image.

The private profile belongs to one allocation; this process owns one runtime generation.
Operator-installed desktop binaries and the websockets package are required.
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import fcntl
import importlib.util
import json
import logging
import os
import secrets
import shutil
import signal
import subprocess
import sys
from contextlib import asynccontextmanager
from functools import partial
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlencode

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.typing import Subprotocol


class LoopbackWebSocket(connect):
    def process_redirect(self, exc: Exception) -> Exception | str:
        return RuntimeError("Browser upstream may not redirect")


def desktop_module(path: Path):
    spec = importlib.util.spec_from_file_location("a13n_browser_desktop_guest", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def process_identity(pid: int) -> str | None:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        if fields[0] == "Z":
            return None
        return fields[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def group_alive(group: int) -> bool:
    """Absence is proof; an orphan group blocks reuse rather than guessing its owner."""
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
            if fields[0] != "Z" and int(fields[2]) == group:
                return True
        except (FileNotFoundError, ProcessLookupError):
            pass
    return False


def parent_exit(parent: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0 or os.getppid() != parent:
        os._exit(1)


class Runtime:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.root = Path(args.root)
        self.guest = desktop_module(Path(args.guest))
        self.stop = asyncio.Event()
        self.children: list[asyncio.subprocess.Process] = []
        self.nonce = secrets.token_hex(16)
        self.chromium: asyncio.subprocess.Process | None = None
        self.cdp_url: str | None = None
        self.attached = args.access_mode == "attached"
        self.owner_id: str | None = None
        self.owner_epoch = 0
        self.phase = "detached"
        self.detaching: tuple[int, str] | None = None
        self.transitions = asyncio.Lock()
        self.relays: set[asyncio.Task] = set()

    async def spawn(self, *command: str, **kwargs) -> asyncio.subprocess.Process:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=subprocess.DEVNULL,
            preexec_fn=partial(self.guest.parent_death_signal, os.getpid()),
            **kwargs,
        )
        self.children.append(process)
        return process

    async def close_chromium(self) -> None:
        """Flush Chromium's profile on runtime or parent exit before signal cleanup."""
        if self.chromium is None or self.chromium.returncode is not None or self.cdp_url is None:
            return
        try:
            async with asyncio.timeout(15):
                async with connect(self.cdp_url, proxy=None, open_timeout=2, close_timeout=1) as connection:
                    await connection.send('{"id":1,"method":"Browser.close"}')
                    # A CDP acknowledgement precedes profile flushing; wait for the owned process.
                    await self.chromium.wait()
        except (OSError, TimeoutError, WebSocketException):
            # A failed browser must still reach the bounded signal cleanup below.
            pass

    async def close_children(self) -> None:
        # One shared deadline keeps sequential cleanup below the provider's 30s stop budget.
        try:
            async with asyncio.timeout(5):
                for process in reversed(self.children):
                    if process.returncode is None:
                        try:
                            process.terminate()
                        except ProcessLookupError:
                            pass
                    await process.wait()
        except TimeoutError:
            for process in reversed(self.children):
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
            await asyncio.gather(*(process.wait() for process in self.children))

    async def proxy(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, port: int) -> None:
        async def copy(source, target):
            try:
                while data := await source.read(65536):
                    target.write(data)
                    await target.drain()
            finally:
                target.close()

        upstream = None
        try:
            remote, upstream = await asyncio.open_connection("127.0.0.1", port)
            await asyncio.gather(copy(reader, upstream), copy(remote, writer))
        except (OSError, asyncio.CancelledError):
            pass
        finally:
            writer.close()
            if upstream is not None:
                upstream.close()

    async def describe(self, info: dict) -> dict:
        generation = info["viewer_generation"]
        can_resize = info["desktop_resize_available"]
        size = info.get("display_size")
        if can_resize:
            size = None
            try:
                async with asyncio.timeout(2):
                    reply = await self.guest.call(
                        self.root / "desktop",
                        {"protocol_version": 2, "generation": generation, "operation": "geometry"},
                    )
                    size = reply.get("result", {}).get("display_size")
            except (OSError, TimeoutError, ValueError):
                pass  # Geometry is optional; retain runtime identity and capability.
        return {
            "runtime_id": self.nonce,
            "viewer_generation": generation,
            "display_size": size,
            "desktop_resize_available": can_resize,
        }

    async def attached_guest(self, info: dict, operation: str, **values) -> dict:
        # Only the gateway supplies the guest's generation and epoch.
        return await self.guest.call(
            self.root / "desktop",
            {**values, "protocol_version": 2, "generation": info["viewer_generation"], "operation": operation},
        )

    def owner_matches(self, epoch, identity) -> bool:
        return (
            self.phase == "ready"
            and self.owner_id is not None
            and type(epoch) is int
            and (epoch, identity) == (self.owner_epoch, self.owner_id)
        )

    def attachment_state(self) -> dict:
        return {"runtime_id": self.nonce, "owner_epoch": self.owner_epoch, "phase": self.phase}

    async def attached_control(self, request: dict, info: dict) -> dict:
        operation = request.get("operation")
        if request == {"operation": "describe"}:
            size = None
            try:
                async with asyncio.timeout(2):
                    reply = await self.attached_guest(info, "describe")
                    size = reply.get("result", {}).get("display_size")
            except (OSError, ValueError, TimeoutError):
                pass
            return {
                **self.attachment_state(),
                "protocol_version": 1,
                "viewer_generation": info["viewer_generation"],
                "display_size": size,
                "capabilities": {
                    "observer": True,
                    "clipboard": "none",
                    "desktop_resize": info["desktop_resize_available"],
                    "viewer_path": "/viewer",
                },
            }
        if request.get("runtime_id") != self.nonce:
            return {"error": "owner_fenced"}
        identity, epoch = request.get("owner_id"), request.get("owner_epoch")
        if (
            not isinstance(identity, str)
            or not 1 <= len(identity) <= 128
            or not all(c.isascii() and (c.isalnum() or c in "-_") for c in identity)
        ):
            return {"error": "invalid_owner"}
        async with self.transitions:
            if operation == "attach":
                expected = request.get("expected_owner_epoch")
                if self.owner_id != identity:
                    if type(expected) is not int or expected != self.owner_epoch:
                        return {"error": "owner_conflict"}
                    self.owner_id, self.owner_epoch = identity, self.owner_epoch + 1
                    self.phase, self.detaching = "settling", None
            elif operation == "detach":
                if type(epoch) is int and (epoch, identity) == (self.owner_epoch, self.owner_id):
                    self.detaching = (self.owner_epoch, identity)
                    self.owner_id, self.owner_epoch = None, self.owner_epoch + 1
                    self.phase = "settling"
                elif type(epoch) is not int or self.detaching != (epoch, identity):
                    return {"error": "owner_fenced"}
            else:
                if not self.owner_matches(epoch, identity):
                    return {"error": "owner_fenced"}
                if operation not in ("ensure_viewer", "revoke_viewer", "geometry"):
                    return {"error": "unsupported_operation"}
                editable = {k: request[k] for k in ("mode", "seq", "expires_at", "size") if k in request}
                try:
                    return await self.attached_guest(info, operation, owner_epoch=self.owner_epoch, **editable)
                except (OSError, TimeoutError, ValueError):
                    return {"error": "guest_unavailable"}
            if self.phase == "settling":
                # Pending upgrades register only after checking the live fence. Drain already registered relays.
                relays = tuple(self.relays)
                for task in relays:
                    task.cancel()
                if relays:
                    await asyncio.gather(*relays, return_exceptions=True)
                try:
                    reply = await self.attached_guest(info, "settle_owner", owner_epoch=self.owner_epoch)
                except (OSError, TimeoutError, ValueError):
                    return {"error": "input_cleanup_unconfirmed"}
                if reply.get("result", {}).get("input_cleanup_complete") is not True:
                    return {"error": "input_cleanup_unconfirmed"}
                self.phase = "ready" if self.owner_id is not None else "detached"
            return self.attachment_state()

    @asynccontextmanager
    async def gateway(self, port: int, info: dict):
        if self.args.credential_file is None:
            async with await asyncio.start_server(
                partial(self.proxy, port=port), self.args.listen, self.args.cdp_port
            ) as server:
                try:
                    yield server.sockets[0].getsockname()[1]
                finally:
                    # wait_closed includes accepted CDP connections.
                    server.close()
                    server.close_clients()
            return

        token = Path(self.args.credential_file).read_text().strip()
        if len(token) < 32:
            raise RuntimeError("Invalid Browser runtime credential")

        attached = getattr(self, "attached", False)
        cdp_path = f"/cdp/{self.nonce}"
        # Handshake debug logs would expose the credential or the private grant URL.
        transport_logger = logging.Logger(__name__ + ".attachment_transport")
        transport_logger.disabled = True

        def header(request, name: str) -> str:
            values = request.headers.get_all(name)
            return values[0] if len(values) == 1 else ""

        def owner_headers(request) -> tuple[int | None, str]:
            epoch = header(request, "X-A13n-Owner-Epoch")
            return (int(epoch) if len(epoch) <= 19 and epoch.isascii() and epoch.isdecimal() else None), header(
                request, "X-A13n-Owner-Id"
            )

        async def authorize(connection, request):
            if request.path == "/ready":
                if attached and self.phase == "settling":
                    return connection.respond(HTTPStatus.SERVICE_UNAVAILABLE, "settling\n")
                return connection.respond(HTTPStatus.OK, "ready\n")
            value = header(request, "Authorization")
            if not secrets.compare_digest(value.encode(), f"Bearer {token}".encode()):
                return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
            viewer = attached and request.path == "/viewer"
            if request.path not in {"/control", cdp_path} and not viewer:
                return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")
            if attached and request.path != "/control":
                epoch, identity = owner_headers(request)
                if not self.owner_matches(epoch, identity):
                    return connection.respond(HTTPStatus.FORBIDDEN, "owner_fenced\n")
                if viewer:
                    grant = header(request, "X-A13n-Viewer-Grant")
                    try:
                        async with asyncio.timeout(5):
                            result = await self.attached_guest(info, "verify_viewer", owner_epoch=epoch, token=grant)
                    except (OSError, ValueError, TimeoutError):
                        result = {}
                    if not self.owner_matches(epoch, identity):
                        return connection.respond(HTTPStatus.FORBIDDEN, "owner_fenced\n")
                    if result.get("result", {}).get("active") is not True:
                        return connection.respond(HTTPStatus.FORBIDDEN, "grant_not_active\n")
                    if "binary" not in [
                        name.strip()
                        for offered in request.headers.get_all("Sec-WebSocket-Protocol")
                        for name in offered.split(",")
                    ]:
                        return connection.respond(HTTPStatus.BAD_REQUEST, "binary subprotocol required\n")
            return None

        def select_subprotocol(connection, offered):
            if connection.request.path == "/viewer" and "binary" in offered:
                return "binary"
            return None

        async def relay(source, destination, *, binary: bool):
            async for message in source:
                if binary and not isinstance(message, bytes):
                    await source.close(1003, "binary frames required")
                    return
                await destination.send(message)

        async def relay_pair(connection, address: str, *, viewer: bool) -> None:
            try:
                async with LoopbackWebSocket(
                    address,
                    proxy=None,
                    max_size=64 * 1024 * 1024,
                    open_timeout=5,
                    close_timeout=1,
                    subprotocols=[Subprotocol("binary")] if viewer else None,
                    logger=transport_logger if attached else None,
                ) as upstream:
                    if viewer and upstream.subprotocol != "binary":
                        await connection.close(1002, "upstream protocol unavailable")
                        return
                    tasks = [
                        asyncio.create_task(relay(connection, upstream, binary=viewer)),
                        asyncio.create_task(relay(upstream, connection, binary=viewer)),
                    ]
                    try:
                        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        for task in tasks:
                            task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
            except (OSError, RuntimeError, TimeoutError, WebSocketException):
                # The private viewer URL carries a grant; never include transport exceptions in logs.
                await connection.close(1011, "upstream unavailable")

        async def handle(connection):
            if connection.request.path == "/control":
                try:
                    request = json.loads(await asyncio.wait_for(connection.recv(), 5))
                    if attached and isinstance(request, dict):
                        result = await self.attached_control(request, info)
                    elif request == {"operation": "describe"}:
                        result = await self.describe(info)
                    elif (
                        isinstance(request, dict)
                        and request.pop("runtime_id", None) == self.nonce
                        and request.get("operation") in {"ensure", "revoke_browser", "geometry"}
                    ):
                        result = await self.guest.call(self.root / "desktop", request)
                    else:
                        result = {"error": "invalid_operation_or_runtime"}
                    await connection.send(json.dumps(result))
                except ConnectionClosed:
                    pass
                except (ValueError, OSError, TimeoutError):
                    await connection.close(1011)
                return
            assert self.cdp_url is not None
            viewer = connection.request.path == "/viewer"
            address = self.cdp_url
            if viewer:
                query = urlencode({"token": header(connection.request, "X-A13n-Viewer-Grant")})
                address = f"ws://127.0.0.1:{self.args.viewer_port}/?{query}"
            if not attached:
                await relay_pair(connection, address, viewer=False)
                return
            if not self.owner_matches(*owner_headers(connection.request)):
                await connection.close(4003, "owner_fenced")
                return
            task = asyncio.current_task()
            assert task is not None
            self.relays.add(task)
            try:
                await relay_pair(connection, address, viewer=viewer)
            except asyncio.CancelledError:
                await connection.close(4003, "owner_fenced")
                raise
            finally:
                self.relays.discard(task)

        async with serve(
            handle,
            self.args.listen,
            self.args.cdp_port,
            process_request=authorize,
            subprotocols=[Subprotocol("binary")] if attached else None,
            select_subprotocol=select_subprotocol if attached else None,
            max_size=64 * 1024 * 1024,
            close_timeout=2,
            logger=transport_logger if attached else None,
        ) as server:
            yield next(iter(server.sockets)).getsockname()[1]

    async def serve(self) -> None:
        self.guest.private_directory(self.root)
        for name in ("profile", "desktop", "uploads", "downloads"):
            self.guest.private_directory(self.root / name)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop.set)
        if self.args.parent:
            parent_exit(self.args.parent)
        with (self.root / "runtime.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            previous = self.root / "runtime.json"
            if previous.exists():
                old = json.loads(previous.read_text())
                if (
                    old["boot"] == Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                    and old["pid"] != os.getpid()
                    and group_alive(old["pid"])
                ):
                    raise RuntimeError("Previous runtime still has live processes")
            info = {
                "runtime_id": self.nonce,
                "pid": os.getpid(),
                "started": process_identity(os.getpid()),
                "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                "ready": False,
            }
            self.guest.publish(previous, json.dumps(info))
            try:
                await self.run(info)
            finally:
                await self.close_chromium()
                await self.close_children()
                self.guest.publish(previous, json.dumps({**info, "ready": False}))

    async def wait_ready(
        self, endpoint: Path, critical: tuple[asyncio.subprocess.Process, ...]
    ) -> tuple[str, str, dict]:
        async with asyncio.timeout(30):
            while True:
                if any(child.returncode is not None for child in critical) or self.stop.is_set():
                    raise RuntimeError("Chromium startup failed")
                if endpoint.exists() and (self.root / "desktop" / "control.sock").exists():
                    port, path = endpoint.read_text().splitlines()[:2]
                    self.cdp_url = f"ws://127.0.0.1:{port}{path}"
                    try:
                        description = await self.guest.call(
                            self.root / "desktop", {"protocol_version": 2, "operation": "describe"}
                        )
                    except (ConnectionRefusedError, FileNotFoundError):
                        # Binding publishes the socket path before the viewer starts listening.
                        pass
                    else:
                        if "error" in description:
                            raise RuntimeError("Viewer startup failed")
                        return port, path, description
                await asyncio.sleep(0.05)

    async def run(self, info: dict) -> None:
        authority = (self.root / "Xauthority").resolve()
        cookie = secrets.token_hex(16)
        authority.touch(mode=0o600)
        # The server reads cookie values independently of the display number chosen by -displayfd.
        auth = await self.spawn("xauth", "-f", str(authority), "add", ":0", ".", cookie)
        if await auth.wait() != 0:
            raise RuntimeError("Xauthority setup failed")
        randr_path = Path(self.args.randr_path) if self.args.randr_path else Path(__file__).with_name("randr.py")
        xrandr = randr_path.is_file() and shutil.which("xrandr") is not None
        tiger = shutil.which("Xtigervnc") if xrandr else None
        geometry = f"{self.args.width}x{self.args.height}"
        # Recent TigerVNC refuses startup without any RFB endpoint. Keep a
        # never-used Unix listener inside the private runtime directory. Use a
        # relative name so long Native profile paths fit the Unix socket limit.
        unused_rfb = self.root / "private-rfb.sock"
        if tiger:
            unused_rfb.unlink(missing_ok=True)
        display_args = (
            [
                tiger,
                "-geometry",
                geometry,
                "-depth",
                "24",
                "-rfbport",
                "-1",
                "-rfbunixpath",
                unused_rfb.name,
                "-rfbunixmode",
                "0600",
            ]
            if tiger
            else [
                "Xvfb",
                "-screen",
                "0",
                f"{geometry}x24",
            ]
        )
        display = await self.spawn(
            *display_args,
            "-displayfd",
            "1",
            "-nolisten",
            "tcp",
            "-auth",
            str(authority),
            cwd=self.root,
            stdout=asyncio.subprocess.PIPE,
        )
        assert display.stdout is not None
        number = (await asyncio.wait_for(display.stdout.readline(), 10)).decode().strip()
        if not number.isdecimal():
            raise RuntimeError("Display startup failed")
        name = f":{number}"
        auth = await self.spawn("xauth", "-f", str(authority), "add", name, ".", cookie)
        if await auth.wait() != 0:
            raise RuntimeError("Xauthority setup failed")
        environment = {**os.environ, "DISPLAY": name, "XAUTHORITY": str(authority), "XDG_SESSION_TYPE": "x11"}
        environment.pop("WAYLAND_DISPLAY", None)
        window_manager = await self.spawn("openbox", env=environment)
        # A retained filesystem may contain the old socket after forced container exit.
        (self.root / "desktop" / "control.sock").unlink(missing_ok=True)
        viewer = await self.spawn(
            sys.executable,
            "-I",
            self.args.guest,
            "serve",
            "--root",
            str(self.root / "desktop"),
            "--display",
            name,
            "--authority",
            str(authority),
            "--port",
            str(self.args.viewer_port),
            *(["--randr-path", str(randr_path)] if xrandr else []),
            *(["--xrandr-resize"] if tiger else []),
            *(["--attached"] if self.attached else []),
            env=environment,
        )
        endpoint = self.root / "profile" / "DevToolsActivePort"
        endpoint.unlink(missing_ok=True)
        command = [
            self.args.chromium,
            f"--user-data-dir={self.root / 'profile'}",
            "--remote-debugging-port=0",
            "--ozone-platform=x11",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-dev-shm-usage",
            "--disable-session-crashed-bubble",
            "--password-store=basic",
            f"--window-size={self.args.width},{self.args.height}",
            "--start-maximized",
            "--restore-last-session",
        ]
        if self.args.no_sandbox:
            command.append("--no-sandbox")
        chromium = self.chromium = await self.spawn(*command, env=environment)
        critical = (display, window_manager, viewer, chromium)
        port, path, description = await self.wait_ready(endpoint, critical)
        info["viewer_generation"] = description["result"]["generation"]
        info["display_size"] = description["result"].get("display_size")
        # runtime.json identifies this process and boot geometry. Capability is
        # set by the launched adapter and survives a failed initial measurement.
        info["desktop_resize_available"] = tiger is not None
        async with self.gateway(int(port), info) as cdp_port:
            info.update(
                ready=True,
                cdp_port=cdp_port,
                cdp_path=path,
                viewer_port=self.args.viewer_port,
            )
            self.guest.publish(self.root / "runtime.json", json.dumps(info))
            while not self.stop.is_set():
                if any(child.returncode is not None for child in critical):
                    raise RuntimeError("A required Browser runtime process exited")
                try:
                    await asyncio.wait_for(self.stop.wait(), 0.1)
                except TimeoutError:
                    pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--guest", required=True)
    parser.add_argument("--chromium", default="chromium")
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--cdp-port", type=int, default=0)
    parser.add_argument("--viewer-port", type=int, required=True)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=800)
    parser.add_argument("--randr-path")
    parser.add_argument("--credential-file")
    parser.add_argument("--access-mode", choices=("service", "attached"), default="service")
    parser.add_argument("--parent", type=int)
    parser.add_argument("--gate-fd", type=int)
    parser.add_argument("--no-sandbox", action="store_true")
    args = parser.parse_args()
    if args.access_mode == "attached" and args.credential_file is None:
        parser.error("--access-mode attached requires --credential-file")
    if args.gate_fd is not None:
        try:
            if os.read(args.gate_fd, 1) != b"1":
                return
        finally:
            os.close(args.gate_fd)
    asyncio.run(Runtime(args).serve())


if __name__ == "__main__":
    main()

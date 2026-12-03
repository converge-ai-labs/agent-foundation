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

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, WebSocketException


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

        def authorize(connection, request):
            if request.path == "/ready":
                return connection.respond(HTTPStatus.OK, "ready\n")
            value = request.headers.get("Authorization", "")
            if not secrets.compare_digest(value.encode(), f"Bearer {token}".encode()):
                return connection.respond(HTTPStatus.UNAUTHORIZED, "Unauthorized\n")
            if request.path not in {"/control", f"/cdp/{self.nonce}"}:
                return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")
            return None

        async def relay(source, destination):
            async for message in source:
                await destination.send(message)

        async def handle(connection):
            if connection.request.path == "/control":
                try:
                    request = json.loads(await asyncio.wait_for(connection.recv(), 5))
                    if request == {"operation": "describe"}:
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
            async with connect(self.cdp_url, proxy=None, max_size=64 * 1024 * 1024) as upstream:
                tasks = [
                    asyncio.create_task(relay(connection, upstream)),
                    asyncio.create_task(relay(upstream, connection)),
                ]
                try:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)

        async with serve(
            handle,
            self.args.listen,
            self.args.cdp_port,
            process_request=authorize,
            max_size=64 * 1024 * 1024,
            close_timeout=2,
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
    parser.add_argument("--parent", type=int)
    parser.add_argument("--gate-fd", type=int)
    parser.add_argument("--no-sandbox", action="store_true")
    args = parser.parse_args()
    if args.gate_fd is not None:
        try:
            if os.read(args.gate_fd, 1) != b"1":
                return
        finally:
            os.close(args.gate_fd)
    asyncio.run(Runtime(args).serve())


if __name__ == "__main__":
    main()

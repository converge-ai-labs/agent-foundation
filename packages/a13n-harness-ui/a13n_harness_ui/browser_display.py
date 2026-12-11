"""Managed private Wayland displays and readiness for local VNC sockets."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import stat
import tempfile
from collections.abc import Callable
from contextlib import AsyncExitStack
from pathlib import Path

from a13n_harness.capabilities.browser.randr import RandrDisplay

from a13n_harness_ui.browser_auth import vnc_passwords, write_private, xauthority
from a13n_harness_ui.browser_setup import VncExecutable
from a13n_harness_ui.browser_vnc import VncConnection


async def terminate(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        try:
            process.terminate()
        except ProcessLookupError:
            await process.wait()
            return
        try:
            await asyncio.wait_for(process.wait(), 5)
        except TimeoutError:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()


async def spawn(*args: str, env: dict[str, str] | None = None) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        *args, env=env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
    )


async def wait_socket(path: Path, process: asyncio.subprocess.Process) -> None:
    async with asyncio.timeout(10):
        while True:
            if process.returncode is not None:
                raise RuntimeError(f"Display component exited before creating {path.name}")
            try:
                if stat.S_ISSOCK(path.stat().st_mode):
                    path.chmod(0o600)
                    return
            except FileNotFoundError:
                pass
            await asyncio.sleep(0.025)


async def wayland(
    desktop: VncExecutable, root: Path, resources: AsyncExitStack, size: tuple[int, int]
) -> tuple[dict[str, str], list[tuple[asyncio.subprocess.Process, str]]]:
    """Own a headless Sway compositor, never the user's existing desktop."""
    if os.geteuid() == 0:
        raise RuntimeError("WayVNC with Sway requires running Harness UI as a non-root user")
    assert desktop.display_server is not None
    config = root / "sway.conf"
    await asyncio.to_thread(
        write_private,
        config,
        (
            f"output HEADLESS-1 mode {size[0]}x{size[1]}\n"
            "xwayland disable\n"
            "default_border none\n"
            "focus_on_window_activation focus\n"
            "seat seat0 fallback true\n"
            'for_window [app_id=".*"] floating enable\n'
        ).encode(),
    )
    env = {key: value for key, value in os.environ.items() if key not in {"DISPLAY", "WAYLAND_DISPLAY", "SWAYSOCK"}}
    env.update(
        XDG_RUNTIME_DIR=str(root),
        WLR_BACKENDS="headless",
        WLR_HEADLESS_OUTPUTS="1",
        WLR_RENDERER="pixman",
        WLR_LIBINPUT_NO_DEVICES="1",
    )
    compositor = await spawn(desktop.display_server, "--config", str(config), env=env)
    resources.push_async_callback(terminate, compositor)
    async with asyncio.timeout(10):
        while True:
            if compositor.returncode is not None:
                raise RuntimeError("The headless Sway compositor exited during startup")
            sockets = [path for path in root.glob("wayland-*") if stat.S_ISSOCK(path.stat().st_mode)]
            controls = list(root.glob("sway-ipc.*.sock"))
            if sockets and controls:
                env["WAYLAND_DISPLAY"] = sockets[0].name
                env["SWAYSOCK"] = str(controls[0])
                break
            await asyncio.sleep(0.025)
    vnc_config = root / "wayvnc.conf"
    # No public listeners. Admission and authority belong to the authenticated
    # bridge; separate native endpoints enforce view-only input restrictions.
    await asyncio.to_thread(write_private, vnc_config, b"enable_auth=false\n")
    processes = [(compositor, "The Wayland compositor")]
    for readonly in (False, True):
        name = "readonly" if readonly else "desktop"
        arguments = [desktop.path, "--config", str(vnc_config), "--socket", str(root / f"{name}.ctl"), "--unix-socket"]
        if readonly:
            arguments.append("--disable-input")
        if desktop.disable_resizing:
            arguments.append("--disable-resizing")
        arguments.append(str(root / f"{name}.sock"))
        process = await spawn(*arguments, env=env)
        resources.push_async_callback(terminate, process)
        await wait_socket(root / f"{name}.sock", process)
        processes.append((process, f"The {'read-only' if readonly else 'control'} WayVNC server"))
    return env, processes


async def settle_wayvnc(socket_path: Path) -> None:
    """Wait for native client/keyboard destruction before admitting a controller."""
    async with asyncio.timeout(5):
        while True:
            reader, writer = await asyncio.open_unix_connection(socket_path)
            try:
                writer.write(b'{"method":"client-list","id":1}')
                await writer.drain()
                output = bytearray()
                while True:
                    chunk = await reader.read(4096)
                    if not chunk or len(output) + len(chunk) > 65536:
                        raise RuntimeError("Invalid WayVNC control response")
                    output.extend(chunk)
                    try:
                        response = json.loads(output)
                    except json.JSONDecodeError:
                        continue
                    if (
                        not isinstance(response, dict)
                        or response.get("code") != 0
                        or not isinstance(response.get("data"), list)
                    ):
                        raise RuntimeError("WayVNC could not report native client cleanup")
                    if not response["data"]:
                        return
                    break
            finally:
                writer.close()
                await writer.wait_closed()
            await asyncio.sleep(0.025)


async def sway_request(
    env: dict[str, str], kind: int, payload: bytes = b"", *, authorize_write: Callable[[], None] | None = None
) -> object:
    """Use Sway's native i3 IPC without requiring a swaymsg executable."""
    import struct

    async with asyncio.timeout(5):
        reader, writer = await asyncio.open_unix_connection(env["SWAYSOCK"])
        try:
            if authorize_write is not None:
                authorize_write()
            writer.write(b"i3-ipc" + struct.pack("<II", len(payload), kind) + payload)
            await writer.drain()
            header = await reader.readexactly(14)
            length, response_kind = struct.unpack("<II", header[6:])
            if header[:6] != b"i3-ipc" or response_kind != kind or length > 1024 * 1024:
                raise RuntimeError("Invalid Sway control response")
            return json.loads(await reader.readexactly(length))
        finally:
            writer.close()
            await writer.wait_closed()


async def sway_windows(env: dict[str, str]) -> dict[int, str]:
    def collect(node: object) -> dict[int, str]:
        if not isinstance(node, dict):
            raise RuntimeError("Invalid Sway window tree")
        windows = {}
        if node.get("app_id") and isinstance(node.get("id"), int) and isinstance(node.get("name"), str):
            windows[node["id"]] = node["name"]
        for child in [*node.get("nodes", []), *node.get("floating_nodes", [])]:
            windows.update(collect(child))
        return windows

    return collect(await sway_request(env, 4))


async def sway_command(
    env: dict[str, str], identity: int, command: str, *, authorize_write: Callable[[], None] | None = None
) -> None:
    # The only interpolated identity is an integer supplied by the private
    # compositor, never a website title or other executable command fragment.
    response = await sway_request(env, 0, f"[con_id={identity}] {command}".encode(), authorize_write=authorize_write)
    if (
        not isinstance(response, list)
        or not response
        or any(not isinstance(item, dict) or item.get("success") is not True for item in response)
    ):
        raise RuntimeError("The compositor could not select the browser window")


FIXED_DESKTOP = (1366, 1024)


class VncDesktop:
    """One private graphical session; browser processes and access belong to the Host."""

    viewer = "vnc"

    def __init__(self, desktop: VncExecutable, size: tuple[int, int] = FIXED_DESKTOP) -> None:
        self.desktop = desktop
        self.resources = AsyncExitStack()
        self.env: dict[str, str] = {}
        self.display = ""
        self.control_socket = ""
        self.readonly_socket = ""
        self.password_file: Path | None = None
        self.password = self.readonly_password = ""
        self.size = size
        self.randr_display = RandrDisplay(self.randr)
        self.wayland_output = ""
        self.processes: list[tuple[asyncio.subprocess.Process, str]] = []

    @property
    def wayland(self) -> bool:
        return self.desktop.kind == "wayvnc"

    @property
    def resize_available(self) -> bool:
        return self.desktop.xrandr is not None or bool(self.wayland_output)

    @property
    def window_manager(self) -> bool:
        return self.desktop.window_manager is not None

    @property
    def chromium_arguments(self) -> tuple[str, ...]:
        return ("--ozone-platform=wayland", "--disable-gpu") if self.wayland else ("--ozone-platform=x11",)

    async def connect(self, *, controlling: bool) -> VncConnection:
        path = self.readonly_socket if not controlling and self.readonly_socket else self.control_socket
        return VncConnection(*await asyncio.open_unix_connection(path))

    async def rotate_passwords(self) -> None:
        if self.password_file is None:
            return
        password, readonly = secrets.token_urlsafe(6), secrets.token_urlsafe(6)
        content = (
            f"{password}\n{readonly}\n".encode("ascii")
            if self.desktop.kind == "x11vnc"
            else vnc_passwords(password, readonly)
        )
        await asyncio.to_thread(write_private, self.password_file, content, advance_mtime=self.desktop.kind == "x11vnc")
        self.password, self.readonly_password = password, readonly

    async def start(self) -> None:
        processes: list[tuple[asyncio.subprocess.Process, str]] = []
        temporary = self.resources.enter_context(tempfile.TemporaryDirectory(prefix="a13n-browser-"))

        self.control_socket = str(Path(temporary) / "desktop.sock")
        if self.desktop.kind == "wayvnc":
            self.env, processes = await wayland(self.desktop, Path(temporary), self.resources, self.size)
            self.readonly_socket = str(Path(temporary) / "readonly.sock")
        else:
            authority = Path(temporary) / "Xauthority"
            cookie = secrets.token_bytes(16)
            await asyncio.to_thread(write_private, authority, xauthority("", cookie))
            self.control_socket = str(Path(temporary) / "desktop.sock")
            self.password_file = Path(temporary) / "passwd"
            await self.rotate_passwords()
            arguments = [
                self.desktop.path,
                "-displayfd",
                "1",
                "-s",
                "0",
                "-geometry",
                f"{self.size[0]}x{self.size[1]}",
                "-depth",
                "24",
                "-rfbport",
                "-1",
                "-rfbunixpath",
                self.control_socket,
                "-rfbunixmode",
                "0600",
                "-SecurityTypes",
                "VncAuth",
                "-PasswordFile",
                str(self.password_file),
                "-AlwaysShared",
                "-AcceptSetDesktopSize=0",
                "-SendPrimary=0",
                "-SetPrimary=0",
                "-MaxCutText",
                "262144",
                "-localhost=1",
                "-nolisten",
                "tcp",
                "-auth",
                str(authority),
            ]
            if self.desktop.kind == "x11vnc":
                assert self.desktop.display_server is not None
                arguments = [
                    self.desktop.display_server,
                    "-displayfd",
                    "1",
                    "-screen",
                    "0",
                    f"{self.size[0]}x{self.size[1]}x24",
                    "-nolisten",
                    "tcp",
                    "-auth",
                    str(authority),
                ]
            display = await asyncio.create_subprocess_exec(
                *arguments, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
            )
            self.resources.push_async_callback(terminate, display)
            assert display.stdout is not None
            number = (await asyncio.wait_for(display.stdout.readline(), 10)).strip().decode()
            if not number.isdecimal():
                raise RuntimeError("The virtual display did not provide a display number.")
            self.display = ":" + number
            await asyncio.to_thread(write_private, authority, xauthority(number, cookie))
            # This is a private X11 session even when the Host runs on Wayland.
            self.env = {key: value for key, value in os.environ.items() if key not in {"WAYLAND_DISPLAY", "SWAYSOCK"}}
            self.env.update(DISPLAY=self.display, XAUTHORITY=str(authority), XDG_SESSION_TYPE="x11")
            processes.append((display, "The virtual display"))
            if self.desktop.kind == "x11vnc":
                vnc = await spawn(
                    self.desktop.path,
                    "-norc",
                    "-display",
                    self.display,
                    "-auth",
                    str(authority),
                    "-unixsock",
                    self.control_socket,
                    "-rfbport",
                    "0",
                    "-passwdfile",
                    "read:" + str(self.password_file),
                    "-forever",
                    "-shared",
                    "-noprimary",
                    "-nosetprimary",
                    env=self.env,
                )
                self.resources.push_async_callback(terminate, vnc)
                await wait_socket(Path(self.control_socket), vnc)
                processes.append((vnc, "The x11vnc server"))
        if self.wayland:
            outputs = await sway_request(self.env, 3)
            if isinstance(outputs, list):
                self.wayland_output = next(
                    (
                        item["name"]
                        for item in outputs
                        if isinstance(item, dict)
                        and item.get("active")
                        and isinstance(item.get("name"), str)
                        and re.fullmatch(r"HEADLESS-[0-9]+", item["name"])
                    ),
                    "",
                )
            if self.wayland_output:
                self.size = await self.measure()
        elif self.desktop.xrandr:
            try:
                self.size = await self.randr_display.measure()
            except (RuntimeError, OSError, TimeoutError):
                self.desktop = self.desktop.model_copy(update={"xrandr": None})
        manager = None
        if self.desktop.window_manager:
            manager = await spawn(self.desktop.window_manager, env=self.env)
            self.resources.push_async_callback(terminate, manager)
        if manager is not None:
            processes.append((manager, "The window manager"))
        self.processes = processes

    async def randr(self, *args: str) -> str:
        if self.desktop.xrandr is None:
            raise RuntimeError("Desktop resizing is unavailable on this Host.")
        process = await asyncio.create_subprocess_exec(
            self.desktop.xrandr, *args, env=self.env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            output, _ = await asyncio.wait_for(process.communicate(), 5)
        except BaseException:
            await terminate(process)
            raise
        if process.returncode:
            raise RuntimeError("The virtual desktop could not resize.")
        return output.decode(errors="replace")

    async def measure(self) -> tuple[int, int]:
        if self.wayland_output:
            outputs = await sway_request(self.env, 3)
            if isinstance(outputs, list):
                for item in outputs:
                    if isinstance(item, dict) and item.get("name") == self.wayland_output:
                        if isinstance(mode := item.get("current_mode"), dict):
                            return int(mode["width"]), int(mode["height"])
            raise RuntimeError("The compositor did not report the active display size.")
        if self.desktop.xrandr:
            return await self.randr_display.measure()
        return self.size

    async def resize(self, width: int, height: int, *, authorize_write: Callable[[], None] | None = None) -> None:
        if not self.resize_available:
            if width > self.size[0] or height > self.size[1]:
                raise RuntimeError("The browser window exceeds the fixed desktop size.")
            return
        if not 32 <= width <= 4096 or not 32 <= height <= 4096:
            raise RuntimeError("Unsupported desktop size.")
        if self.wayland_output:
            if await self.measure() != (width, height):
                response = await sway_request(
                    self.env,
                    0,
                    f"output {self.wayland_output} mode --custom {width}x{height}".encode(),
                    authorize_write=authorize_write,
                )
                if (
                    not isinstance(response, list)
                    or not response
                    or any(not isinstance(item, dict) or item.get("success") is not True for item in response)
                ):
                    raise RuntimeError("The compositor refused the virtual desktop size.")
                async with asyncio.timeout(2):
                    while await self.measure() != (width, height):
                        await asyncio.sleep(0.05)
            self.size = width, height
        else:
            self.size = await self.randr_display.resize(width, height, authorize_write=authorize_write)

    async def settle_input(self) -> None:
        await self.rotate_passwords()
        if self.readonly_socket:
            await settle_wayvnc(Path(self.control_socket).with_suffix(".ctl"))
        elif self.desktop.kind == "x11vnc":
            reset = await spawn(self.desktop.path, "-norc", "-sync", "-R", "clear_all", env=self.env)
            try:
                await asyncio.wait_for(reset.wait(), 5)
                if reset.returncode:
                    raise RuntimeError("x11vnc could not release held keys")
            finally:
                await terminate(reset)

    async def close(self) -> None:
        await self.resources.aclose()

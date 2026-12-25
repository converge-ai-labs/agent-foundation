"""Linux debugging provider: private profiles and exact local process ownership."""

import asyncio
import errno
import json
import os
import shutil
import signal
import socket
import stat
import sys
from pathlib import Path

from a13n_harness.capabilities.browser import randr
from pydantic import BaseModel, ConfigDict

from a13n_service.providers.browser import runtime
from a13n_service.providers.browser.definition import BrowserProviderError, LiveBrowser, display_description
from a13n_service.providers.browser.selfhost import Allocation, SelfHosted, blocking, desktop_result
from a13n_service.providers.environment import desktop_guest

_CLEANUP_TIMEOUT = 30


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Native(SelfHosted):
    def __init__(self, root: Path, chromium: str):
        super().__init__(root, "native")
        self.chromium = chromium

    async def create(self, allocation_id: str, recipe: BaseModel) -> LiveBrowser:
        binaries = [
            await blocking(shutil.which, binary)
            for binary in (self.chromium, "openbox", "xauth", "x11vnc", "websockify")
        ]
        tiger = shutil.which("Xtigervnc") and shutil.which("xrandr")
        if sys.platform != "linux" or any(binary is None for binary in binaries) or not (tiger or shutil.which("Xvfb")):
            raise BrowserProviderError("native_dependencies_missing", certainty="not_dispatched")
        return await super().create(allocation_id, recipe)

    async def host(self, allocation: Allocation) -> str:
        machine = (await blocking(Path("/etc/machine-id").read_text)).strip()
        if allocation.record.get("host", machine) != machine:
            raise BrowserProviderError("native_host_changed", certainty="known")
        return machine

    async def provision(self, allocation: Allocation) -> None:
        allocation.record["host"] = await self.host(allocation)
        await blocking(desktop_guest.private_directory, allocation.root / "data")
        await allocation.save()

    async def information(self, allocation: Allocation) -> dict | None:
        await self.host(allocation)
        path = allocation.root / "data" / "runtime.json"
        return json.loads(await blocking(path.read_text)) if await blocking(path.exists) else None

    async def resolve_launch(self, allocation: Allocation, boot: str) -> None:
        marker = allocation.record.get("launch_unresolved")
        if marker is None or marker is False or allocation.record.get("boot") != boot:
            return
        if (
            not isinstance(marker, dict)
            or marker.get("version") != 1
            or type(marker.get("pid")) is not int
            or marker["pid"] <= 0
            or not isinstance(marker.get("started"), str)
            or not marker["started"]
        ):
            raise BrowserProviderError("native_writer_unconfirmed")
        try:
            started = await blocking(runtime.process_identity, marker["pid"])
        except OSError as error:
            raise BrowserProviderError("native_writer_unconfirmed") from error
        if started == marker["started"]:
            raise BrowserProviderError("native_writer_unconfirmed")
        # An unrecorded gated child can only observe EOF after its launcher exits.
        allocation.record.pop("launch_unresolved")
        await allocation.save()

    async def observe(self, allocation: Allocation) -> LiveBrowser | None:
        if not await blocking((allocation.root / "data").is_dir):
            return None
        info = await self.information(allocation)
        state = {"allocation_id": allocation.id, "runtime_id": info["runtime_id"] if info else None}
        boot = (await blocking(Path("/proc/sys/kernel/random/boot_id").read_text)).strip()
        if allocation.record.get("boot") != boot:
            return LiveBrowser(state, status="stopped", runtime_id=state["runtime_id"])
        await self.resolve_launch(allocation, boot)
        pid = allocation.record.get("pid")
        if pid is not None and (info is None or info["pid"] != pid):
            if await blocking(runtime.group_alive, pid):
                raise BrowserProviderError("native_start_pending")
        if info is None:
            return LiveBrowser(state, status="stopped", runtime_id=None)
        live = await blocking(runtime.process_identity, info["pid"]) == info["started"]
        if not live:
            if await blocking(runtime.group_alive, info["pid"]):
                raise BrowserProviderError("native_writer_unconfirmed")
            return LiveBrowser(state, status="stopped", runtime_id=info["runtime_id"])
        if not info["ready"]:
            raise BrowserProviderError("native_start_pending")
        state.update(
            cdp_url=f"ws://127.0.0.1:{info['cdp_port']}{info['cdp_path']}",
            viewer_url=f"ws://127.0.0.1:{info['viewer_port']}",
            viewer_generation=info["viewer_generation"],
        )
        display, resize = display_description(info)
        return LiveBrowser(state, runtime_id=info["runtime_id"], display_size=display, desktop_resize_available=resize)

    async def launch(self, allocation: Allocation) -> LiveBrowser:
        info = await self.information(allocation)
        boot = (await blocking(Path("/proc/sys/kernel/random/boot_id").read_text)).strip()
        await self.resolve_launch(allocation, boot)
        if allocation.record.get("boot") == boot:
            identities = {allocation.record.get("pid"), info["pid"] if info else None} - {None}
            for pid in identities:
                if await blocking(runtime.group_alive, pid):
                    raise BrowserProviderError("native_writer_unconfirmed", certainty="not_dispatched")
        # No other user can supply executable, flags or a profile path through a Browser recipe.
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            viewer_port = reservation.getsockname()[1]
        recipe = allocation.record["recipe"]
        command = [
            sys.executable,
            "-I",
            str(Path(runtime.__file__)),
            "--root",
            str(allocation.root / "data"),
            "--guest",
            str(Path(desktop_guest.__file__)),
            "--randr-path",
            str(Path(randr.__file__)),
            "--chromium",
            self.chromium,
            "--viewer-port",
            str(viewer_port),
            "--width",
            str(recipe["width"]),
            "--height",
            str(recipe["height"]),
            "--parent",
            str(os.getpid()),
        ]

        async def spawn_and_record():
            launcher_started = await blocking(runtime.process_identity, os.getpid())
            if launcher_started is None:
                raise BrowserProviderError("native_writer_unconfirmed", certainty="not_dispatched")
            marker = {"version": 1, "pid": os.getpid(), "started": launcher_started}
            read_fd, write_fd = os.pipe()
            process = None
            try:
                allocation.record.update(boot=boot, launch_unresolved=marker)
                await allocation.save()
                log = await blocking((allocation.root / "runtime.log").open, "ab")
                try:
                    # Only the gate read end is inherited; the event-loop thread spawns the child.
                    process = await asyncio.create_subprocess_exec(
                        *command,
                        "--gate-fd",
                        str(read_fd),
                        pass_fds=(read_fd,),
                        start_new_session=True,
                        stdin=asyncio.subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                    )
                finally:
                    await blocking(log.close)
                os.close(read_fd)
                read_fd = -1
                started = await blocking(runtime.process_identity, process.pid)
                if started is None:
                    raise BrowserProviderError("native_writer_unconfirmed")
                allocation.record.update(pid=process.pid, started=started)
                allocation.record.pop("launch_unresolved")
                await allocation.save()
                os.write(write_fd, b"1")
                return process
            except Exception:
                os.close(write_fd)
                write_fd = -1
                if process is not None:
                    async with asyncio.timeout(_CLEANUP_TIMEOUT):
                        await process.wait()
                # Publication may have succeeded before raising. Re-read instead of
                # replacing a durable child identity with the in-memory marker.
                allocation.record = json.loads(await blocking((allocation.root / "allocation.json").read_text))
                if allocation.record.get("launch_unresolved") == marker:
                    allocation.record.pop("launch_unresolved")
                    await allocation.save()
                raise
            finally:
                if read_fd >= 0:
                    os.close(read_fd)
                if write_fd >= 0:
                    os.close(write_fd)

        # Keep the allocation lock until the child identity is durable, even when
        # the caller uses raw Task.cancel rather than an AnyIO cancellation scope.
        spawn = asyncio.create_task(spawn_and_record())
        cancelled = None
        while not spawn.done():
            try:
                await asyncio.shield(spawn)
            except asyncio.CancelledError as error:
                cancelled = error
            except Exception:
                break
        try:
            process = spawn.result()
        except Exception as error:
            if cancelled is not None:
                raise cancelled from error
            raise
        if cancelled is not None:
            raise cancelled
        async with asyncio.timeout(40):
            while True:
                if process.returncode is not None:
                    raise BrowserProviderError("native_start_failed", certainty="known")
                info = await self.information(allocation)
                if info and info["pid"] == process.pid and info["ready"]:
                    result = await self.observe(allocation)
                    assert result is not None
                    return result
                await asyncio.sleep(0.1)

    async def halt(self, allocation: Allocation) -> None:
        await self.host(allocation)
        boot = (await blocking(Path("/proc/sys/kernel/random/boot_id").read_text)).strip()
        if allocation.record.get("boot") != boot:
            return
        await self.resolve_launch(allocation, boot)
        pid, started = allocation.record.get("pid"), allocation.record.get("started")
        info = await self.information(allocation)
        groups = {pid} - {None}
        if info and info.get("boot") == boot:
            groups.add(info["pid"])
        if pid is not None and started is not None and await blocking(runtime.process_identity, pid) == started:
            try:
                await blocking(os.kill, pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        async with asyncio.timeout(30):
            for group in groups:
                while await blocking(runtime.group_alive, group):
                    await asyncio.sleep(0.1)

    async def destroy(self, allocation: Allocation) -> None:
        await self.halt(allocation)
        path = allocation.root / "data"
        if await blocking(path.exists):
            await blocking(shutil.rmtree, path)

    def download_directory(self, allocation: Allocation) -> str:
        return str(allocation.root / "data" / "downloads")

    async def write_upload(self, allocation: Allocation, identity: str, name: str, content: bytes) -> str:
        directory = allocation.root / "data" / "uploads" / identity
        await blocking(desktop_guest.private_directory, directory)
        path = directory / name
        await blocking(path.write_bytes, content)
        return str(path)

    async def read_download(self, allocation: Allocation, guid: str, max_bytes: int) -> bytes:
        def read() -> bytes:
            path = Path(self.download_directory(allocation)) / guid
            with open(
                path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
            ) as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise BrowserProviderError("download_size_or_kind", certainty="not_dispatched")
                if info.st_size > max_bytes:
                    raise BrowserProviderError("download_too_large", certainty="not_dispatched")
                content = file.read(max_bytes + 1)
                if len(content) > max_bytes:
                    raise BrowserProviderError("download_too_large", certainty="not_dispatched")
                return content

        try:
            return await blocking(read)
        except FileNotFoundError as error:
            raise BrowserProviderError("download_missing", certainty="not_dispatched") from error
        except OSError as error:
            if error.errno not in {errno.EISDIR, errno.ELOOP, errno.ENXIO}:
                raise
            raise BrowserProviderError("download_size_or_kind", certainty="not_dispatched") from error

    async def desktop(self, allocation: Allocation, request: dict) -> dict:
        return desktop_result(await desktop_guest.call(allocation.root / "data" / "desktop", request))

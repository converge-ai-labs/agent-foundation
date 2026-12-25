"""Host browser transport and presentation adapters."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import signal
import socket
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal, Protocol
from urllib.parse import urlsplit

from a13n_harness import RunConfiguration
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness.capabilities.browser.cdp import Chromium, DirectBrowserWebSocket
from a13n_harness.capabilities.browser.discovery import discover_cdp
from a13n_harness.capabilities.browser.geometry import BrowserSize, DisplaySize
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from pydantic import Field, ValidationError
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.protocol import State
from websockets.typing import Subprotocol

from a13n_harness_ui.browser_capture import WindowPreview
from a13n_harness_ui.browser_display import FIXED_DESKTOP, VncDesktop, terminate
from a13n_harness_ui.browser_macos import MacDesktop
from a13n_harness_ui.browser_setup import BrowserSetup, host_platform
from a13n_harness_ui.configuration.models import (
    A13nRuntimeBrowserBackend,
    ApiKeyAuthentication,
    BrowserConfiguration,
    CredentialFieldSource,
    EnvironmentVariableSource,
    ExternalCdpBrowserBackend,
)
from a13n_harness_ui.model_accounts.api_keys import ApiKeyStore
from a13n_harness_ui.surfaces import SurfaceModel

_LOCAL_BROWSER_ENDPOINT_POLICY = EndpointPolicy(configuration=RunConfiguration(private_network_access="allow_local"))


class BrowserFeatures(SurfaceModel):
    viewer: Literal["none", "jpeg", "vnc"] = "none"
    human_control: Literal["none", "pause", "remote_input"] = "none"
    clipboard: Literal["none", "text", "unicode_text"] = "none"
    desktop_resize: bool = False
    viewport_resize: Literal["native", "unsupported", "unknown"] = "unsupported"
    host_files: bool = False
    settings_action: Literal["screen_recording"] | None = None


class ViewerChannel(Protocol):
    @property
    def accepts_input(self) -> bool: ...

    @property
    def initial_password(self) -> str | None: ...

    async def read(self, size: int) -> bytes: ...
    async def send(self, data: bytes) -> None: ...
    def close(self) -> None: ...
    def is_closing(self) -> bool: ...
    async def wait_closed(self) -> None: ...


class BrowserPresentation(Protocol):
    def password(self, *, controlling: bool) -> str | None: ...

    async def connect(self, *, controlling: bool, pid: int | None, window: int | None) -> ViewerChannel: ...

    async def settle_input(self) -> None: ...


@dataclass(frozen=True)
class BrowserAttachment:
    chromium: Chromium
    incarnation: str | None
    presentation: BrowserPresentation | None = None


class BrowserDriver(Protocol):
    @property
    def features(self) -> BrowserFeatures: ...

    async def check(self) -> BrowserSetup: ...
    async def attach(self, previous: BrowserAttachment | None = None) -> BrowserAttachment: ...
    async def detach(self) -> None: ...


_SINGLETON_FILES = ("SingletonLock", "SingletonCookie", "SingletonSocket")
_MANAGED_PID_FILE = "browser.pid"
_LOGGER = logging.getLogger(__name__)


def _singleton_lock_pid(root: Path) -> tuple[bool, int | None]:
    lock = root / "SingletonLock"
    try:
        if not lock.is_symlink():
            return False, None
        target = os.readlink(lock)
    except OSError:
        return False, None
    host, sep, pid_text = target.rpartition("-")
    if not sep or not pid_text.isdecimal():
        return False, None
    return host == socket.gethostname(), int(pid_text)


def _managed_pid_path(root: Path) -> Path:
    return root.parent / _MANAGED_PID_FILE


def _read_managed_pid(root: Path) -> int | None:
    path = _managed_pid_path(root)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    pid = payload.get("pid")
    profile = payload.get("profile")
    if not isinstance(pid, int) or pid <= 1 or not isinstance(profile, str):
        return None
    if profile not in {str(root), str(root.resolve())}:
        return None
    return pid


def _write_managed_pid(root: Path, pid: int) -> None:
    path = _managed_pid_path(root)
    payload = json.dumps({"pid": pid, "profile": str(root.resolve())})
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)


def _clear_managed_pid(root: Path, expected_pid: int | None = None) -> None:
    path = _managed_pid_path(root)
    if expected_pid is not None:
        current = _read_managed_pid(root)
        if current is not None and current != expected_pid:
            return
    with suppress(OSError):
        path.unlink()


def _process_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def _process_owns_profile(pid: int, root: Path) -> bool:
    markers = {f"--user-data-dir={root}", f"--user-data-dir={root.resolve()}"}
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    if proc_cmdline.exists():
        try:
            raw = await asyncio.to_thread(proc_cmdline.read_bytes)
        except OSError:
            return False
        args = raw.decode(errors="ignore").split("\x00")
        return any(arg in markers for arg in args)
    if os.name != "posix":
        return False
    try:
        probe = await asyncio.create_subprocess_exec(
            "ps", "-p", str(pid), "-o", "args=", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        stdout, _ = await asyncio.wait_for(probe.communicate(), 2)
    except (OSError, TimeoutError):
        return False
    text = stdout.decode(errors="ignore")
    return any(marker in text for marker in markers)


async def _terminate_pid(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except PermissionError:
        return
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not _process_alive(pid):
            return
        await asyncio.sleep(0.05)
    with suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGKILL)
    kill_deadline = time.monotonic() + 2.0
    while time.monotonic() < kill_deadline:
        if not _process_alive(pid):
            return
        await asyncio.sleep(0.05)


def _unlink_singleton_files(root: Path) -> None:
    for name in _SINGLETON_FILES:
        with suppress(OSError):
            (root / name).unlink()


async def reclaim_local_profile(root: Path) -> None:
    """Clean stale singleton locks or verified orphaned Harness Chromium processes."""
    same_host, lock_pid = await asyncio.to_thread(_singleton_lock_pid, root)
    managed_pid = await asyncio.to_thread(_read_managed_pid, root)
    candidates: list[int] = []
    for candidate in (lock_pid if same_host else None, managed_pid):
        if candidate is not None and candidate > 1 and candidate != os.getpid() and candidate not in candidates:
            candidates.append(candidate)

    for pid in candidates:
        if _process_alive(pid) and await _process_owns_profile(pid, root):
            _LOGGER.warning("Terminating orphaned Harness browser process %s holding %s", pid, root)
            await _terminate_pid(pid)

    if same_host and lock_pid is not None and not _process_alive(lock_pid):
        await asyncio.to_thread(_unlink_singleton_files, root)
    if managed_pid is not None and not _process_alive(managed_pid):
        await asyncio.to_thread(_clear_managed_pid, root, managed_pid)


@dataclass
class LocalBrowserDriver:
    """Own the native process and presentation; the Host owns its Thread scopes."""

    setup: BrowserSetup
    desktop: VncDesktop | MacDesktop
    root: Path
    no_sandbox: bool
    process: asyncio.subprocess.Process | None = field(default=None, init=False)
    address: str | None = field(default=None, init=False)
    viewer: ClassVar[Literal["vnc", "jpeg"]]
    basic_password_storage: ClassVar[bool] = False

    async def check(self) -> BrowserSetup:
        return self.setup

    async def attach(self, previous: BrowserAttachment | None = None) -> BrowserAttachment:
        assert self.setup.browser is not None
        await self.desktop.start()
        await asyncio.to_thread(self.root.mkdir, mode=0o700, parents=True, exist_ok=True)
        await reclaim_local_profile(self.root)
        endpoint = self.root / "DevToolsActivePort"
        endpoint.unlink(missing_ok=True)
        arguments = [
            self.setup.browser.path,
            f"--user-data-dir={self.root}",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0",
            *self.desktop.chromium_arguments,
            "--window-position=0,0",
            "--mute-audio",
            # Owned windows must keep rendering for page-targeted CDP input
            # even when another Thread's native window is in front.
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ]
        if self.basic_password_storage:
            # The private desktop cannot unlock the Host's login keyring.
            # Basic storage keeps cookie initialization from waiting on it.
            arguments.append("--password-store=basic")
        if self.no_sandbox:
            arguments.append("--no-sandbox")
        self.process = await asyncio.create_subprocess_exec(
            *arguments, env=self.desktop.env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        if isinstance(self.process.pid, int):
            await asyncio.to_thread(_write_managed_pid, self.root, self.process.pid)
        async with asyncio.timeout(20):
            while True:
                if self.process.returncode is not None:
                    code = self.process.returncode
                    if isinstance(self.process.pid, int):
                        await asyncio.to_thread(_clear_managed_pid, self.root, self.process.pid)
                    if code == 0:
                        raise RuntimeError(
                            "Chromium exited during startup (code 0); another browser process may still own this profile"
                        )
                    raise RuntimeError(
                        f"Chromium exited during startup (code {code}); check executable, system libraries and profile ownership"
                    )
                if endpoint.exists():
                    parts = (await asyncio.to_thread(endpoint.read_text)).splitlines()
                    if len(parts) == 2 and parts[0].isdecimal() and parts[1].startswith("/devtools/browser/"):
                        break
                await asyncio.sleep(0.05)
        self.address = f"ws://127.0.0.1:{parts[0]}{parts[1]}"
        chromium = await Chromium.connect(self.address, endpoint_policy=None, use_proxy=False)
        try:
            downloads = self.root.parent / "downloads"
            await asyncio.to_thread(downloads.mkdir, mode=0o700, parents=True, exist_ok=True)
            await chromium.configure_downloads(str(downloads))
        except BaseException:
            await chromium.close()
            raise
        return BrowserAttachment(chromium, self.address, LocalPresentation(self.desktop, self.viewer))

    @staticmethod
    async def stop(process: asyncio.subprocess.Process | None, desktop: VncDesktop | MacDesktop | None) -> None:
        try:
            if process is not None and process.returncode is None:
                await terminate(process)
        finally:
            if desktop is not None:
                await desktop.close()

    async def detach(self) -> None:
        process, self.process = self.process, None
        self.address = None
        await self.stop(process, self.desktop)
        pid = process.pid if process is not None and isinstance(process.pid, int) else None
        await asyncio.to_thread(_clear_managed_pid, self.root, pid)


class LocalLinuxDriver(LocalBrowserDriver):
    viewer = "vnc"
    basic_password_storage = True
    features = BrowserFeatures(
        viewer="vnc", human_control="remote_input", clipboard="text", viewport_resize="native", host_files=True
    )

    @staticmethod
    def make_desktop(setup: BrowserSetup, configuration: BrowserConfiguration, factory=VncDesktop) -> VncDesktop:
        assert setup.vnc is not None
        size = configuration.default_display_size
        return factory(setup.vnc, (size.width, size.height) if size else FIXED_DESKTOP)


class LocalMacDriver(LocalBrowserDriver):
    viewer = "jpeg"
    features = BrowserFeatures(
        viewer="jpeg",
        human_control="pause",
        viewport_resize="native",
        host_files=True,
        settings_action="screen_recording",
    )


@dataclass(frozen=True)
class LocalPresentation:
    desktop: VncDesktop | MacDesktop
    viewer: Literal["jpeg", "vnc"]

    def password(self, *, controlling: bool) -> str:
        return self.desktop.password if controlling else self.desktop.readonly_password

    async def connect(self, *, controlling: bool, pid: int | None, window: int | None) -> ViewerChannel:
        if self.viewer == "jpeg":
            if controlling or pid is None or window is None:
                raise BrowserError("Window preview unavailable. Reset the browser to bind a new window.")
            return await WindowPreview.start(pid, window)
        if isinstance(self.desktop, VncDesktop):
            return await self.desktop.connect(controlling=controlling)
        raise BrowserError("VNC viewer unavailable.")

    async def settle_input(self) -> None:
        await self.desktop.settle_input()


async def read_credential(source: CredentialFieldSource | ApiKeyAuthentication, keys: ApiKeyStore | None) -> str:
    env = source.env if isinstance(source, (EnvironmentVariableSource, ApiKeyAuthentication)) else None
    if env is not None:
        value = os.environ.get(env)
    else:
        reference = source.credential_ref if not isinstance(source, EnvironmentVariableSource) else None
        value = await keys.load(reference) if keys is not None and reference is not None else None
    if not value:
        raise BrowserError("A configured browser credential is unavailable.")
    return value


def destination_display(endpoint: str | CredentialFieldSource) -> str:
    if not isinstance(endpoint, str):
        source = (
            f"environment variable {endpoint.env}"
            if isinstance(endpoint, EnvironmentVariableSource)
            else "credential reference"
        )
        return f"configured via {source}"
    url = urlsplit(endpoint)
    return f"{url.scheme}://{url.netloc}"


@dataclass
class ExternalCdpDriver:
    configuration: ExternalCdpBrowserBackend
    keys: ApiKeyStore | None
    features = BrowserFeatures(human_control="pause", viewport_resize="unknown")

    async def connect(self, *, check: bool) -> BrowserAttachment:
        endpoint = self.configuration.endpoint
        if not isinstance(endpoint, str):
            endpoint = await read_credential(endpoint, self.keys)
        headers = {
            name: await read_credential(source, self.keys) for name, source in self.configuration.headers.items()
        }
        async with asyncio.timeout(5):
            discovered = await discover_cdp(endpoint, headers, endpoint_policy=_LOCAL_BROWSER_ENDPOINT_POLICY)
            chromium = await Chromium.connect(
                discovered.url,
                headers=headers,
                timeout=5,
                discover=False,
                verify_browser=True,
                discover_targets=not check,
                endpoint_policy=_LOCAL_BROWSER_ENDPOINT_POLICY,
            )
        return BrowserAttachment(chromium, discovered.runtime_id)

    async def check(self) -> BrowserSetup:
        try:
            attachment = await self.connect(check=True)
            await attachment.chromium.close()
        except (BrowserError, OSError, TimeoutError):
            return remote_setup(
                False, "Could not verify a browser-level CDP endpoint. Check the address and credentials."
            )
        return remote_setup(True, "Browser-level CDP is reachable.")

    async def attach(self, previous: BrowserAttachment | None = None) -> BrowserAttachment:
        return await self.connect(check=False)

    async def detach(self) -> None:
        # The Host closes the borrowed CDP connection.
        pass


def remote_setup(ready: bool, message: str) -> BrowserSetup:
    return BrowserSetup(platform=host_platform(), ready=ready, supported=True, message=message)


class OwnerFenced(BrowserError):
    def __init__(self) -> None:
        super().__init__("Another Host owns this Browser runtime. Restart Harness UI to attach again.")


class RuntimeUnavailable(BrowserError):
    """The configured gateway did not accept a connection."""


class RuntimeDescription(SurfaceModel):
    protocol_version: Literal[1]
    runtime_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    viewer_generation: str
    owner_epoch: int = Field(ge=0, strict=True)
    phase: Literal["detached", "ready", "settling"]
    display_size: BrowserSize | None
    capabilities: RuntimeCapabilities


class RuntimeCapabilities(SurfaceModel):
    observer: Literal[True]
    clipboard: Literal["none"]
    desktop_resize: bool
    viewer_path: Literal["/viewer"]


@dataclass(frozen=True)
class ViewerGrant:
    seq: int
    token: str = field(repr=False)
    password: str = field(repr=False)
    refresh_at: float


class RuntimeViewerChannel:
    accepts_input = True  # The RFB handshake uses binary messages in observer mode too.

    def __init__(self, socket: ClientConnection, grant: ViewerGrant, mode: Literal["view", "control"]) -> None:
        self.socket = socket
        self.mode = mode
        self.initial_password = grant.password
        self.shutdown: asyncio.Task[None] | None = None

    async def read(self, size: int) -> bytes:
        try:
            data = await self.socket.recv()
        except ConnectionClosed:
            return b""
        return data if isinstance(data, bytes) else b""

    async def send(self, data: bytes) -> None:
        try:
            await self.socket.send(data)
        except ConnectionClosed:
            raise OSError("Viewer closed") from None

    def close(self) -> None:
        if self.shutdown is None:
            self.shutdown = asyncio.create_task(self.socket.close())

    def is_closing(self) -> bool:
        return self.shutdown is not None or self.socket.state is not State.OPEN

    async def wait_closed(self) -> None:
        self.close()
        if self.shutdown is not None:
            await asyncio.shield(self.shutdown)


class A13nRuntimeDriver:
    def __init__(self, configuration: A13nRuntimeBrowserBackend, keys: ApiKeyStore | None) -> None:
        self.configuration, self.keys = configuration, keys
        self.owner = ""
        self.claim_confirmed = False
        self.description: RuntimeDescription | None = None
        self.fenced = False
        self.size: BrowserSize | None = None
        self.grants: dict[str, ViewerGrant] = {}
        self.sequences = {"view": 0, "control": 0}
        self.observers: set[RuntimeViewerChannel] = set()
        self.observer_keeper: asyncio.Task | None = None
        self.view_lock = asyncio.Lock()

    @property
    def features(self) -> BrowserFeatures:
        return BrowserFeatures(
            viewer="vnc",
            human_control="remote_input",
            viewport_resize="unknown",
            desktop_resize=bool(self.description and self.description.capabilities.desktop_resize),
        )

    def mark_fenced(self) -> OwnerFenced:
        self.fenced = True
        return OwnerFenced()

    def endpoint(self, path: str) -> str:
        base = urlsplit(self.configuration.base_url)
        return base._replace(scheme="wss" if base.scheme == "https" else "ws", path=base.path + path).geturl()

    async def headers(self) -> dict[str, str]:
        token = await read_credential(self.configuration.authentication, self.keys)
        return {"Authorization": "Bearer " + token}

    def owner_headers(self, state: RuntimeDescription) -> dict[str, str]:
        return {"X-A13n-Owner-Id": self.owner, "X-A13n-Owner-Epoch": str(state.owner_epoch)}

    async def socket(self, path: str, headers: dict[str, str], *, viewer: bool = False) -> ClientConnection:
        transport_logger = logging.Logger(__name__ + ".transport")
        transport_logger.disabled = True
        try:
            return await DirectBrowserWebSocket(
                self.endpoint(path),
                additional_headers=headers,
                open_timeout=5,
                close_timeout=2,
                subprotocols=[Subprotocol("binary")] if viewer else None,
                logger=transport_logger,
                max_size=8 * 1024 * 1024,
            )
        except InvalidStatus as error:
            if error.response.status_code == 403 and b"owner_fenced" in (error.response.body or b""):
                raise self.mark_fenced() from None
            raise BrowserError("Browser runtime rejected the connection. Check its address and credentials.") from None
        except (OSError, TimeoutError):
            raise RuntimeUnavailable("Could not connect to the configured Browser runtime.") from None
        except (ValueError, WebSocketException):
            raise BrowserError("Could not connect to the configured Browser runtime.") from None

    async def request(self, operation: str, **params) -> dict:
        if self.fenced and operation != "describe":
            raise OwnerFenced()
        try:
            async with asyncio.timeout(20):
                socket = await self.socket("/control", await self.headers())
                async with socket:
                    await socket.send(json.dumps({"operation": operation, **params}))
                    response = json.loads(await socket.recv())
        except (TimeoutError, OSError, ValueError, WebSocketException):
            raise BrowserError("Browser runtime did not confirm the operation.") from None
        if not isinstance(response, dict):
            raise BrowserError("Browser runtime returned an invalid response.")
        if response.get("error") == "owner_fenced":
            raise self.mark_fenced()
        if response.get("error") == "owner_conflict":
            raise BrowserError("Browser runtime ownership changed. Retry explicitly to attach.")
        if response.get("error"):
            raise BrowserError("Browser runtime did not confirm the operation.")
        return response

    async def describe(self) -> RuntimeDescription:
        try:
            return RuntimeDescription.model_validate(await self.request("describe"))
        except ValidationError:
            raise BrowserError("The endpoint does not implement the attached Browser runtime protocol.") from None

    async def check(self) -> BrowserSetup:
        try:
            result = await self.describe()
        except (BrowserError, OSError):
            return remote_setup(False, "Could not verify attached Browser runtime. Check the address and credentials.")
        if result.phase == "settling":
            return remote_setup(False, "Browser runtime is still settling previous input authority.")
        return remote_setup(True, "Attached Browser runtime is reachable.")

    async def attach(self, previous: BrowserAttachment | None = None) -> BrowserAttachment:
        if previous is None:
            return await self.acquire()
        # Allow a replacement gateway to finish starting. A CAS conflict or an
        # explicit fence is authoritative, so only transport unavailability is retried.
        async with asyncio.timeout(12):
            while True:
                try:
                    return await self.acquire()
                except RuntimeUnavailable:
                    await asyncio.sleep(0.25)

    async def acquire(self) -> BrowserAttachment:
        if self.fenced:
            raise OwnerFenced()
        current = await self.describe()
        old = self.description
        if self.claim_confirmed and old is not None and current.runtime_id == old.runtime_id:
            if (current.owner_epoch, current.phase) != (old.owner_epoch, "ready"):
                raise self.mark_fenced()
        else:
            # A new claim must settle any old input, even if a detach was lost.
            self.claim_confirmed = False
            self.description = None
            self.owner = "host_" + secrets.token_hex(16)
            result = await self.request(
                "attach", runtime_id=current.runtime_id, expected_owner_epoch=current.owner_epoch, owner_id=self.owner
            )
            epoch = result.get("owner_epoch")
            if (
                result.get("phase") != "ready"
                or result.get("runtime_id") != current.runtime_id
                or type(epoch) is not int
            ):
                raise BrowserError("Browser runtime did not confirm ownership.")
            current = current.model_copy(update={"owner_epoch": epoch, "phase": "ready"})
            self.grants.clear()
            self.sequences = {"view": 0, "control": 0}
        self.description, self.size = current, current.display_size
        headers = {**await self.headers(), **self.owner_headers(current)}
        try:
            chromium = await Chromium.connect(
                self.endpoint(f"/cdp/{current.runtime_id}"),
                headers=headers,
                timeout=5,
                discover=False,
                verify_browser=True,
                endpoint_policy=_LOCAL_BROWSER_ENDPOINT_POLICY,
            )
        except BrowserError:
            active = await self.describe()
            if active.runtime_id != current.runtime_id:
                raise RuntimeUnavailable("The configured Browser runtime restarted while connecting.") from None
            if active.owner_epoch != current.owner_epoch:
                raise self.mark_fenced() from None
            raise
        self.claim_confirmed = True
        return BrowserAttachment(
            chromium, f"{current.runtime_id}:{current.owner_epoch}:{current.viewer_generation}", self
        )

    async def owner_request(self, operation: str, **params) -> dict:
        state = self.description
        if state is None:
            raise BrowserError("Browser runtime is not attached.")
        return await self.request(
            operation, runtime_id=state.runtime_id, owner_id=self.owner, owner_epoch=state.owner_epoch, **params
        )

    async def detach(self) -> None:
        try:
            await self.stop_observers()
            if self.description is not None and not self.fenced:
                with suppress(BrowserError, OSError, TimeoutError):
                    await self.owner_request("detach")
        finally:
            self.description = None
            self.owner = ""
            self.claim_confirmed = False
            self.size = None
            self.grants.clear()

    def password(self, *, controlling: bool) -> None:
        return None  # The grant is acquired only after a ticket is consumed.

    async def ensure_grant(self, mode: Literal["view", "control"], seconds: float) -> ViewerGrant:
        active = self.grants.get(mode)
        if active is None:
            self.sequences[mode] += 1
        seq = self.sequences[mode]
        reply = await self.owner_request("ensure_viewer", mode=mode, seq=seq, expires_at=time.time() + seconds)
        result = reply.get("result", {})
        token, password, remaining = (result.get(key) for key in ("token", "password", "remaining_seconds"))
        if not isinstance(token, str) or not isinstance(password, str) or not isinstance(remaining, (float, int)):
            raise BrowserError("Browser runtime did not confirm the viewer grant.")
        grant = ViewerGrant(seq, token, password, time.monotonic() + remaining / 2)
        self.grants[mode] = grant
        return grant

    async def revoke_grant(self, mode: Literal["view", "control"]) -> None:
        seq = self.sequences[mode]
        if seq:
            await self.owner_request("revoke_viewer", mode=mode, seq=seq)
        self.grants.pop(mode, None)

    async def take_control(self, seconds: float) -> None:
        await self.ensure_grant("control", seconds)

    async def settle_input(self) -> None:
        await self.revoke_grant("control")

    async def connect(self, *, controlling: bool, pid: int | None, window: int | None) -> ViewerChannel:
        async def open_channel(mode: Literal["view", "control"], grant: ViewerGrant) -> RuntimeViewerChannel:
            state = self.description
            assert state is not None
            headers = {**await self.headers(), **self.owner_headers(state), "X-A13n-Viewer-Grant": grant.token}
            connection = await self.socket(state.capabilities.viewer_path, headers, viewer=True)
            return RuntimeViewerChannel(connection, grant, mode)

        if controlling:
            if (grant := self.grants.get("control")) is None:
                raise BrowserError("Remote input authority is not active.")
            return await open_channel("control", grant)
        async with self.view_lock:
            grant = self.grants.get("view") or await self.ensure_grant("view", 60)
            # Start idle cleanup even if the viewer handshake never opens.
            if self.observer_keeper is None:
                self.observer_keeper = asyncio.create_task(self.keep_observers())
            channel = await open_channel("view", grant)
            self.observers.add(channel)
            return channel

    async def keep_observers(self) -> None:
        try:
            while True:
                await asyncio.sleep(15)
                async with self.view_lock:
                    self.observers = {channel for channel in self.observers if not channel.is_closing()}
                    if not self.observers:
                        await self.revoke_grant("view")
                        return
                    if self.grants["view"].refresh_at <= time.monotonic():
                        await self.ensure_grant("view", 60)
        except (BrowserError, OSError):
            self.grants.pop("view", None)
            for channel in self.observers:
                channel.close()
            self.observers.clear()
        finally:
            self.observer_keeper = None

    async def stop_observers(self) -> None:
        async with self.view_lock:
            task, self.observer_keeper = self.observer_keeper, None
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            for channel in self.observers:
                channel.close()
            self.observers.clear()

    async def measure(self) -> BrowserSize | None:
        owner = self.description
        self.size = None
        measured = await self.describe()
        if (
            owner is not None
            and self.description is owner
            and (measured.runtime_id, measured.owner_epoch, measured.viewer_generation, measured.phase)
            == (owner.runtime_id, owner.owner_epoch, owner.viewer_generation, "ready")
        ):
            self.size = measured.display_size
        return self.size

    async def resize(self, size: DisplaySize, *, controlling: bool) -> BrowserSize:
        grant = self.grants.get("control") if controlling else None
        if controlling and grant is None:
            raise BrowserError("Remote input authority is not active.")
        authority = {"seq": grant.seq} if grant is not None else {}
        self.size = None
        try:
            reply = await self.owner_request("geometry", size=size.model_dump(), **authority)
            self.size = BrowserSize.model_validate(reply.get("result", {}).get("display_size"))
        except OwnerFenced:
            raise
        except (BrowserError, ValidationError):
            raise BrowserError("Browser runtime did not confirm desktop dimensions.", dispatch="unknown") from None
        return self.size

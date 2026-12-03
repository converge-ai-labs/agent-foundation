"""Modal shared implementation."""

from __future__ import annotations

import asyncio
import hashlib
import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import import_module
from pathlib import PurePosixPath
from threading import Lock
from types import ModuleType
from typing import TYPE_CHECKING, Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SecretStr,
    field_validator,
    model_validator,
)

from a13n_harness.environment.envd_settings import EnvdSettings
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.environment.errors import EnvironmentProviderErrorCategory as Category
from a13n_harness.environment.errors import EnvironmentProviderOutcomeCertainty as Certainty
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.environment.variables import EnvironmentVariables
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.environment.modal.pool import Transport, TransportKey, TransportPool
from a13n_harness.providers.environment.native.configuration import TargetState
from a13n_harness.providers.environment.native.environment import NativeReference, NativeRuntime
from a13n_harness.providers.environment.native.errors import failure
from a13n_harness.providers.environment.volume_mounts import validate_mount_paths

if TYPE_CHECKING:
    import modal


class ModalConnectionConfiguration(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    _endpoint_policy: EndpointPolicy = PrivateAttr(default_factory=EndpointPolicy)
    workspace: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Optional workspace label; credentials select the Modal account.",
    )
    app_name: str = Field(
        default="a13n-sandboxes",
        min_length=1,
        max_length=128,
        description="Modal App for named sandboxes. Automatic desktop preparation creates it if missing.",
    )
    environment_name: str = Field(default="main", min_length=1, max_length=128)


class ModalCredential(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    token_id: SecretStr = Field(min_length=1)
    token_secret: SecretStr = Field(min_length=1)


class ModalVolumeMount(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    volume_name: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$", title="Volume name")
    mount_path: str = Field(min_length=1, title="Mount path")
    sub_path: str | None = Field(default=None, title="Volume subpath")
    read_only: bool = Field(default=False, title="Read only")

    @field_validator("sub_path")
    @classmethod
    def volume_directory(cls, value: str | None) -> str | None:
        if value in (None, "/"):
            return None
        path = PurePosixPath(value)
        if (
            not path.is_absolute()
            or value.startswith("//")
            or str(path) != value
            or ".." in path.parts
            or "\x00" in value
        ):
            raise ValueError("Volume sub_path must be a normalized absolute directory inside the volume")
        return value


def _volume_mounts(mounts: list[ModalVolumeMount]) -> list[ModalVolumeMount]:
    paths = [mount.mount_path for mount in mounts]
    validate_mount_paths(paths, reserved=("/run/a13n-desktop-access",))
    if "/tmp" in paths or "/root" in paths:
        raise ValueError("Modal cannot mount volumes at /tmp or /root")
    if len({mount.volume_name for mount in mounts}) != len(mounts):
        raise ValueError("A Modal volume can only be mounted once per sandbox")
    return sorted(mounts, key=lambda mount: mount.mount_path)


ModalVolumes = Annotated[list[ModalVolumeMount], AfterValidator(_volume_mounts)]


class ModalEnvironmentConfiguration(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        json_schema_extra={"x-primary-fields": ["execution", "image", "desktop", "timeout_seconds", "cpu", "memory"]},
    )
    image: str = Field(
        min_length=1,
        max_length=256,
        description="Operator-built registry image or Modal image ID (im-...) containing compatible a13n-envd and sandbox launchers. Agent operations use EIP.",
    )
    desktop: bool = Field(default=False, description="Require an observable, input-ready X11 desktop from the image.")
    execution: Literal["envd_http", "envd_ws"] = Field(default="envd_http", title="Execution connection")
    environment: EnvironmentVariables = Field(default_factory=dict)
    volumes: ModalVolumes = Field(
        default_factory=list,
        exclude_if=lambda value: not value,
        title="Modal volumes",
        description="Mount existing Modal volumes by name. Files in mounted directories survive environment deletion.",
    )
    request_timeout_seconds: float = Field(default=120, gt=0, le=600, allow_inf_nan=False)
    timeout_seconds: int = Field(default=86400, ge=300, le=86400)
    cpu: float = Field(default=1, gt=0, le=64, allow_inf_nan=False)
    memory: int = Field(default=1024, ge=128, le=262144, description="Memory in MiB")

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(
            self.model_dump_json(
                exclude=({"environment"} if not self.environment else set())
                | ({"execution"} if self.execution == "envd_http" else set())
            ).encode()
        ).hexdigest()

    envd: EnvdSettings = Field(
        default_factory=EnvdSettings,
        exclude_if=lambda value: not value.overrides(),
        description="Envd startup settings. Applies to new instances; existing instances keep their frozen settings.",
    )


class SnapshotReference(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    image_id: str = Field(pattern=r"^im-[A-Za-z0-9]+$")
    sandbox_id: str = Field(pattern=r"^sb-[A-Za-z0-9-]+$")


class ModalState(TargetState):
    snapshot_id: str | None = Field(default=None, pattern=r"^im-[A-Za-z0-9]+$")
    snapshot_source_id: str | None = Field(default=None, pattern=r"^sb-[A-Za-z0-9-]+$")
    retired_snapshots: tuple[SnapshotReference, ...] = ()

    @model_validator(mode="after")
    def paired_snapshot(self) -> Self:
        if (self.snapshot_id is None) != (self.snapshot_source_id is None):
            raise ValueError("Snapshot image and source must be supplied together")
        return self


_modal_import_lock = Lock()


def _load_sdk() -> ModuleType:
    if sys.platform != "win32":
        return import_module("modal")
    # Modal's Windows import installs a selector policy, which disables asyncio subprocesses.
    # Preserve the Host's choice for later runs and other providers.
    with _modal_import_lock:
        policy = asyncio.get_event_loop_policy()
        try:
            return import_module("modal")
        finally:
            if asyncio.get_event_loop_policy() is not policy:
                asyncio.set_event_loop_policy(policy)


@contextmanager
def sdk_errors(*, mutation: bool = False) -> Generator[None]:
    sdk = _load_sdk()

    try:
        yield
    except EnvironmentProviderError:
        raise
    except sdk.exception.AuthError:
        raise failure("modal", "provider_denied", Category.DENIED) from None
    except Exception:
        raise failure(
            "modal",
            "provider_unknown_outcome" if mutation else "provider_unavailable",
            Category.UNKNOWN_OUTCOME if mutation else Category.UNAVAILABLE,
            certainty=Certainty.UNKNOWN if mutation else Certainty.KNOWN,
        ) from None


async def execute_command(sandbox: modal.Sandbox, argv: list[str], timeout: float) -> str:
    with sdk_errors(mutation=True):
        async with asyncio.timeout(timeout + 5):
            process = await sandbox.exec.aio(*argv, timeout=int(timeout))
            stdout = await process.stdout.read.aio()
            await process.wait.aio()
            if process.returncode != 0:
                raise failure(
                    "modal",
                    "provider_command_failed",
                    Category.PROVIDER_FAILURE,
                    certainty=Certainty.KNOWN,
                )
            if len(stdout.encode()) > 24 * 1024 * 1024:
                raise failure(
                    "modal",
                    "provider_response_invalid",
                    Category.UNKNOWN_OUTCOME,
                    certainty=Certainty.UNKNOWN,
                )
            return stdout


@dataclass(frozen=True, slots=True)
class ModalRuntime(NativeRuntime):
    pool: TransportPool | None = None
    account: tuple[str, int, str | None] | None = None


class ModalReference(NativeReference[ModalEnvironmentConfiguration, ModalState]):
    reuse_transport = False

    def __init__(
        self,
        config: ModalEnvironmentConfiguration,
        environment_id: str,
        state: EnvironmentState | None,
        runtime: NativeRuntime,
    ):
        super().__init__("modal", config, environment_id, state, state_model=ModalState)
        assert isinstance(runtime.configuration, ModalConnectionConfiguration)
        assert isinstance(runtime.credential, ModalCredential)
        self.backend = runtime.configuration
        self.credential = runtime.credential
        self.client: modal.Client | None = None
        self.sandbox: modal.Sandbox | None = None
        self._pool = runtime.pool if isinstance(runtime, ModalRuntime) else None
        self._account = runtime.account if isinstance(runtime, ModalRuntime) else None
        self._lease: Transport | None = None
        self._discard = False

    async def lookup(self) -> modal.Sandbox | None:
        sdk = _load_sdk()

        client = await self.connection()
        try:
            with sdk_errors():
                sandbox = None
                if self.target:
                    try:
                        candidate = self._lease.sandbox if self._lease is not None else None
                        if candidate is None:
                            candidate = await sdk.Sandbox.from_id.aio(self.target.target_id, client=client)
                            if self._lease is not None:
                                self._lease.sandbox = candidate
                        self.sandbox = candidate
                        self.validate_labels(await candidate.get_tags.aio())
                        status = await candidate.poll.aio()
                        if status is None:
                            sandbox = candidate
                    except sdk.exception.NotFoundError:
                        self.discard_transport()
                if self.target is None:
                    try:
                        sandbox = await sdk.Sandbox.from_name.aio(
                            self.backend.app_name,
                            self.name,
                            environment_name=self.backend.environment_name,
                            client=client,
                        )
                    except sdk.exception.NotFoundError:
                        return None
                    self.validate_labels(await sandbox.get_tags.aio())
                if sandbox is None:
                    self.discard_transport()
                    return None
                if self.target:
                    self.observe(self.target.model_copy(update={"target_id": sandbox.object_id}))
                else:
                    self.observe(
                        ModalState(
                            target_id=sandbox.object_id,
                            environment_id=self.owner,
                            configuration_fingerprint=self.config.fingerprint,
                        )
                    )
                return sandbox
        except BaseException:
            self.discard_transport()
            raise

    async def connection(self) -> modal.Client:
        sdk = _load_sdk()
        from modal.config import config as modal_config
        from modal_proto import api_pb2

        if self.client is None:
            if self.reuse_transport and self._pool is not None and self.target is not None:
                self._lease = await self._pool.acquire(self.transport_key())
                self.client = self._lease.client
            if self.client is not None:
                return self.client
            with sdk_errors():
                # Avoid from_credentials' implicit process-lifetime shutdown registry.
                # The explicit pool, or this reference when unpooled, owns cleanup.
                client: modal.Client = sdk.Client(
                    modal_config["server_url"],
                    api_pb2.CLIENT_TYPE_CLIENT,
                    (self.credential.token_id.get_secret_value(), self.credential.token_secret.get_secret_value()),
                )
                self.client = client
                if self._lease is not None:
                    self._lease.client = client
                try:
                    await client.__aenter__()
                except BaseException:
                    self.discard_transport()
                    raise
        return self.client

    async def status(self) -> Literal["running", "stopped", "absent"]:
        async with asyncio.timeout(self.config.request_timeout_seconds):
            if await self.lookup() is not None:
                return "running"
            return "stopped" if self.target and self.target.snapshot_id else "absent"

    def transport_key(self) -> TransportKey:
        _load_sdk()
        from modal.config import config as modal_config

        assert self._account is not None and self.target is not None
        return TransportKey(
            self._account,
            self.backend.model_dump_json(),
            modal_config["server_url"],
            self.owner,
            self.config.fingerprint,
            self.target.target_id,
        )

    def discard_transport(self) -> None:
        self._discard = True

    async def invalidate_cached_transport(self) -> None:
        if self._pool is not None and self.target is not None:
            await self._pool.invalidate(self.transport_key())

    async def close_transport(self) -> None:
        lease, self._lease = self._lease, None
        sandbox, client = self.sandbox, self.client
        self.sandbox = self.client = None
        if lease is not None:
            assert self._pool is not None
            await self._pool.release(lease, discard=self._discard)
            return
        try:
            if sandbox is not None:
                await sandbox.detach.aio()
        finally:
            if client is not None:
                await client.__aexit__(None, None, None)

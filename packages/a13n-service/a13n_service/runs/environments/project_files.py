"""Directory browsing and bounded, version-checked edits on mounts and paired devices."""

from __future__ import annotations

import base64
import hashlib
import json
import posixpath
from collections.abc import AsyncIterator, Set
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import anyio
from a13n_envd_client.eip import v1 as eip
from a13n_harness.environment._streams import closing_stream
from a13n_harness.environment.attachments import DeviceEIPSessionSource
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.environment.files import FileOperator
from a13n_harness.environment.models import EnvironmentAction as Action
from a13n_harness.environment.models import EnvironmentError, EnvironmentPermissionSet
from a13n_harness.environment.session_recovery import resolve_configuration
from a13n_harness.providers.environment.eip.paths import from_eip_path
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError

from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ErrorCode, ServiceError, conflict, invalid, not_found
from a13n_service.resources.providers.service import resolve_provider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.environments import connection, external, outbound
from a13n_service.runs.environments.access import find
from a13n_service.runs.environments.adapters import Target, execution_connector, managed_target, provider_identity
from a13n_service.runs.environments.clients.routing import FileCaller, InstanceFileCaller, MountedFileCaller
from a13n_service.runs.environments.clients.tables import ClientSettingsRow
from a13n_service.runs.environments.clients.worker import Target as ClientTarget
from a13n_service.runs.environments.mounts import interactive_mounts, require_usable
from a13n_service.runs.environments.schemas import Handle
from a13n_service.runs.environments.tables import EnvironmentRow
from a13n_service.runs.schemas import EnvironmentMount
from a13n_service.runs.threads import get_thread, require_open
from a13n_service.tenancy.access import principal_for, workspace_scope
from a13n_service.tenancy.authorize import Principal, WorkspaceScope

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from a13n_envd_client import EIPDeviceConnection, EIPSession
    from a13n_harness.environment.envd_policy import EnvdBoundaryRequirement
    from a13n_harness.environment.session_recovery import SessionConfigurationSource
    from sqlalchemy.ext.asyncio import AsyncSession

    from a13n_service.runs.environments.clients.routing import Request
    from a13n_service.runs.runtime import Runtime

LIMIT = 16 * 1024 * 1024


def required_actions(action: str) -> frozenset[Action]:
    actions = {Action.FILE_STAT, Action.FILE_LIST if action == "list" else Action.FILE_READ_BYTES}
    if action == "write":
        actions.add(Action.FILE_WRITE_BYTES)
    return frozenset(actions)


def client_permissions(config: ClientSettingsRow) -> frozenset[Action]:
    allowed = EnvironmentPermissionSet.model_validate(config.permission_ceiling).operations
    if config.declared_capabilities is not None:
        allowed &= EnvironmentPermissionSet.model_validate(config.declared_capabilities).operations
    return allowed


class Location(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment_id: str = Field(min_length=1, max_length=72)
    path: str = Field(max_length=4096)
    binding: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Browse(Location):
    action: Literal["list"]
    offset: int = Field(default=0, ge=0, le=2**63 - 1)


class Locate(Location):
    action: Literal["locate"]


class Read(Location):
    action: Literal["read"]
    encoding: Literal["utf-8", "base64"] = "utf-8"


class Write(Location):
    action: Literal["write"]
    binding: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    content: str = Field(max_length=LIMIT)


class Entry(BaseModel):
    name: str
    kind: Literal["file", "directory"]


class Directory(BaseModel):
    binding: str
    entries: list[Entry]
    next_offset: int | None


class FileLocation(BaseModel):
    path: str
    binding: str


class Document(FileLocation):
    revision: str
    content: str


def parts(path: str) -> list[str]:
    names = path.split("/") if path else []
    if any(n in {"", ".", ".."} or "\\" in n or ":" in n or any(ord(c) < 32 for c in n) for n in names):
        raise invalid("path", "expected a relative mount path")
    return names


def file_configuration(
    base: eip.SessionConfiguration, directory: str, writable: bool, descriptor: eip.DeviceDescriptor
) -> eip.SessionConfiguration:
    grant = eip.SandboxGrant(
        path=directory, access=eip.GrantAccess.READ_WRITE if writable else eip.GrantAccess.READ_ONLY
    )
    sandbox = eip.RestrictedSandbox(mode="restricted", grants=(grant,))
    if (
        descriptor.system_info
        and descriptor.system_info.os == eip.OperatingSystem.LINUX
        and descriptor.boundary.sandbox.mode != "restricted"
    ):
        sandbox = eip.FilesystemSandbox(mode="filesystem", grants=(grant,))
    return base.model_copy(
        update={
            "commands": False,
            "working_directory": directory,
            "sandbox": sandbox,
        }
    )


@dataclass
class FileSession:
    directory: str | None
    writable: bool

    @asynccontextmanager
    async def borrow(
        self,
        device: EIPDeviceConnection,
        *,
        target: str,
        expected_device_id: str,
        configuration: SessionConfigurationSource,
        required_methods: frozenset[str],
        expected_boundary: EnvdBoundaryRequirement | None,
    ) -> AsyncIterator[EIPSession]:
        base = await resolve_configuration(configuration)
        directory = self.directory or base.working_directory or device.descriptor.default_working_directory
        self.directory = directory
        if base.sandbox is not None:
            raise ServiceError("conflict", "Provider uses a custom filesystem policy")
        async with DeviceEIPSessionSource(device).open_session(
            expected_device_id=expected_device_id,
            required_methods=required_methods,
            expected_boundary=expected_boundary,
            configuration=file_configuration(base, directory, self.writable, device.descriptor),
        ) as session:
            yield session


async def selection(
    session: AsyncSession,
    actor: Principal,
    workspace_id: str,
    thread_id: str,
    environment: EnvironmentRow,
    name: str,
    actions: Set[Action],
) -> tuple[WorkspaceScope, EnvironmentMount]:
    scope = await workspace_scope(session, actor, workspace_id, "run")
    thread = await get_thread(session, workspace_id, thread_id, history=False)
    require_open(thread)
    if environment.workspace_id != workspace_id:
        raise not_found("mount", name)
    mount = next(
        (m for m in await interactive_mounts(session, thread) if m.name == name and m.environment_id == environment.id),
        None,
    )
    if mount is None:
        raise not_found("mount", name)
    require_usable(environment, actor.id)
    if environment.status != "ready":
        raise conflict("environment", environment.id, "environment_not_ready")
    if mount.session_configuration.model_dump(exclude_none=True, exclude={"working_directory"}):
        raise conflict("environment", environment.id, "custom_session_policy")
    directory = mount.directory_override
    allowed = mount.permission_ceiling.operations
    if environment.kind == "external":
        config = await session.get(ClientSettingsRow, environment.id)
        if config is None:
            raise not_found("environment", environment.id)
        directory = directory or config.default_working_directory
        allowed &= client_permissions(config)
    if not actions <= allowed:
        raise ServiceError("forbidden", "File access exceeds the mount permissions")
    return scope, mount.model_copy(update={"working_directory": directory})


async def instance_selection(
    session: AsyncSession, actor: Principal, scope: WorkspaceScope, environment: EnvironmentRow, action: str
) -> EnvironmentMount:
    if (
        environment.kind != "external"
        or environment.owner_principal_id != actor.id
        or (environment.organization_id, environment.workspace_id) != (scope.organization_id, scope.workspace_id)
    ):
        raise not_found("environment", environment.id)
    require_usable(environment, actor.id)
    config = await session.get(ClientSettingsRow, environment.id)
    if environment.status != "ready" or not environment.device_id or config is None or not config.token_hash:
        raise conflict("environment", environment.id, "client_environment_unavailable")
    actions = required_actions(action)
    if not actions <= client_permissions(config):
        raise ServiceError("forbidden", "File access exceeds the device permissions")
    root = config.default_working_directory
    identity = [
        "instance_files",
        scope.organization_id,
        scope.workspace_id,
        actor.id,
        environment.id,
        environment.device_id,
        config.credential_version,
        root,
    ]
    return EnvironmentMount(
        name="instance-files",
        environment_id=environment.id,
        working_directory=root,
        session_binding=hashlib.sha256(json.dumps(identity).encode()).hexdigest(),
        permission_ceiling=EnvironmentPermissionSet(operations=actions),
    )


async def authorize_client(
    session: AsyncSession, runtime: Runtime, environment: EnvironmentRow, request: Request, actions: Set[Action]
) -> EnvironmentMount:
    caller = request.caller
    assert isinstance(caller, FileCaller)
    if request.thread_id != caller.thread_id:
        raise ServiceError("forbidden", "Invalid file request")
    actor = await principal_for(
        session,
        runtime.access,
        caller.principal_id,
        confinement=WorkspaceScope(environment.organization_id, caller.workspace_id),
    )
    if isinstance(caller, InstanceFileCaller):
        scope = await workspace_scope(session, actor, caller.workspace_id, "run")
        mount = await instance_selection(session, actor, scope, environment, caller.action)
        if (
            request.mount_name != mount.name
            or not actions <= mount.permission_ceiling.operations
            or request.method.startswith("computer.")
        ):
            raise ServiceError("forbidden", "Invalid instance file operation")
    else:
        allowed = {Action.FILE_STAT, Action.FILE_LIST, Action.FILE_READ_BYTES}
        if caller.writable:
            allowed.add(Action.FILE_WRITE_BYTES)
        if not actions <= allowed:
            raise ServiceError("forbidden", "Invalid file request")
        scope, mount = await selection(
            session, actor, caller.workspace_id, caller.thread_id, environment, request.mount_name, actions
        )
        if environment.kind == "managed" and environment.provider_id is not None:
            await resolve_provider(
                session, actor, EnvironmentProviderRow, scope, environment.provider_id, registry=runtime.registry
            )
    if mount.session_binding != caller.binding or (
        mount.working_directory and mount.working_directory != caller.directory
    ):
        raise conflict("mount", mount.name, "mount_changed")
    return mount


@asynccontextmanager
async def instance_files(
    runtime: Runtime, actor: Principal, workspace_id: str, environment_id: str, body: Browse | Read | Locate | Write
) -> AsyncIterator[tuple[FileOperator, str, str]]:
    if environment_id != body.environment_id:
        raise invalid("environment_id", "must match the environment in the URL")
    async with short_session(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        env = await find(session, scope, environment_id)
        mount = await instance_selection(session, actor, scope, env, body.action)
        root, binding = mount.working_directory, mount.session_binding
        assert root and env.device_id
        if body.binding is not None and binding != body.binding:
            raise conflict("environment", environment_id, "mount_changed")
        target = ClientTarget(environment_id, env.device_id, root, mount.name)
    caller = InstanceFileCaller(
        principal_id=actor.id, workspace_id=workspace_id, action=body.action, directory=root, binding=binding
    )
    async with await target.connector(runtime, caller, None).open() as execution:
        if execution.operations.files is None:
            raise conflict("environment", environment_id, "file_access_unavailable")
        yield (
            execution.operations.files,
            from_eip_path(root, windows=execution.descriptor.path_style == "windows"),
            binding,
        )


@asynccontextmanager
async def mounted_files(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    thread_id: str,
    name: str,
    body: Browse | Read | Locate | Write,
) -> AsyncIterator[tuple[FileOperator, str, str]]:
    writing = isinstance(body, Write)
    actions = required_actions(body.action)
    async with short_session(runtime.storage) as session:
        env = await session.get(EnvironmentRow, body.environment_id)
        if env is None:
            raise not_found("mount", name)
        scope, mount = await selection(session, actor, workspace_id, thread_id, env, name, actions)
        directory = mount.working_directory
        client = None
        if env.kind == "external":
            if not env.device_id or not directory:
                raise conflict("mount", name, "mount_incomplete")
            client = ClientTarget(env.id, env.device_id, directory, name)
        elif env.kind == "external_http":
            target = Target(env.id, external.account(env), {}, None)
        else:
            if not env.provider_id or not env.handle:
                raise conflict("environment", env.id, "environment_not_ready")
            account = await resolve_provider(
                session, actor, EnvironmentProviderRow, scope, env.provider_id, registry=runtime.registry
            )
            if env.provider_identity != provider_identity(runtime.registry, account):
                raise conflict("environment", env.id, "provider_identity_changed")
            handle = Handle.model_validate(env.handle)
            plan = connection.resolve(runtime.registry.get("environment", account.type), handle, mount)
            directory = plan.working_directory
            if plan.mode == "envd_ws":
                connected = outbound.binding_for(runtime.registry, env, account, executing=True)
                client = ClientTarget(env.id, connected.device_id, directory, name, handle.state)
            elif plan.mode == "envd_http":
                target = managed_target(runtime.keys, env, account, handle)
            else:
                raise conflict("environment", env.id, "file_access_requires_envd")
    file_session = FileSession(directory, writing)
    if client is not None:
        caller = MountedFileCaller(
            principal_id=actor.id,
            workspace_id=workspace_id,
            thread_id=thread_id,
            binding=mount.session_binding,
            directory=client.directory,
            writable=writing,
        )
        connector = client.connector(runtime, caller, None)
    else:
        connector = await execution_connector(runtime, target, session_recovery=file_session)
    async with await connector.open() as execution:
        root = file_session.directory
        if not root or execution.operations.files is None:
            raise conflict("environment", body.environment_id, "file_access_unavailable")
        binding = hashlib.sha256(
            json.dumps([thread_id, name, body.environment_id, mount.session_binding, root]).encode()
        ).hexdigest()
        if body.binding is not None and binding != body.binding:
            raise conflict("mount", name, "mount_changed")
        yield (
            execution.operations.files,
            from_eip_path(root, windows=execution.descriptor.path_style == "windows"),
            binding,
        )


async def document(
    files: FileOperator, root: str, binding: str, body: Browse | Read | Locate | Write
) -> Directory | Document | FileLocation:
    names = parts(body.path)
    path = root
    for i, name in enumerate(names):
        path = posixpath.join(path, name)
        info = await files.stat(path)
        expected = "directory" if i < len(names) - 1 or isinstance(body, Browse) else "file"
        if info.kind != expected:
            raise invalid("path", "expected a regular file or directory")
    if isinstance(body, Browse):
        page = await files.list(path, offset=body.offset, max_results=128)
        entries = [
            Entry(name=posixpath.basename(e.path), kind=e.kind) for e in page.entries if e.kind in {"file", "directory"}
        ]
        return Directory(
            binding=binding, entries=entries, next_offset=body.offset + len(page.entries) if page.has_more else None
        )
    if not names:
        raise invalid("path", "expected a file")
    if isinstance(body, Locate):
        return FileLocation(binding=binding, path=path)
    data = bytearray()
    async with closing_stream(files.read_bytes_stream(path)) as stream:
        async for chunk in stream:
            if len(data) + len(chunk) > LIMIT:
                raise ServiceError("payload_too_large", "File exceeds 16 MiB")
            data.extend(chunk)
    revision = hashlib.sha256(data).hexdigest()
    if isinstance(body, Write):
        if revision != body.revision:
            raise ServiceError("precondition_failed", "The file has changed")
        content = body.content
        encoded = content.encode()
        if len(encoded) > LIMIT:
            raise ServiceError("payload_too_large", "File exceeds 16 MiB")

        async def chunks() -> AsyncIterator[bytes]:
            for offset in range(0, len(encoded), 65536):
                yield encoded[offset : offset + 65536]

        await files.write_bytes_stream(path, chunks(), mode="replace")
        revision = hashlib.sha256(encoded).hexdigest()
    elif body.encoding == "base64":
        content = base64.b64encode(data).decode("ascii")
    else:
        try:
            content = data.decode()
        except UnicodeDecodeError:
            raise invalid("path", "expected a UTF-8 document") from None
    return Document(binding=binding, revision=revision, content=content, path=path)


async def operate(
    runtime: Runtime,
    name: str,
    body: Browse | Read | Locate | Write,
    source: AbstractAsyncContextManager[tuple[FileOperator, str, str]],
) -> Directory | Document | FileLocation:
    parts(body.path)
    try:
        with anyio.fail_after(40):
            async with source as (files, root, binding):
                if isinstance(body, Write):
                    identity = json.dumps([body.environment_id, posixpath.join(root, body.path)]).encode()
                    key = "a13n:mounted-file-write:" + hashlib.sha256(identity).hexdigest()
                    lock = runtime.redis.lock(key, timeout=90, blocking=False)
                    if not await lock.acquire():
                        raise conflict("mount", name, "save_in_progress")
                    try:
                        return await document(files, root, binding, body)
                    finally:
                        with anyio.CancelScope(shield=True), anyio.move_on_after(2):
                            await lock.release()
                return await document(files, root, binding, body)
    except EnvironmentError as error:
        mapping: dict[str, ErrorCode] = {
            "environment_not_found": "not_found",
            "environment_denied": "forbidden",
            "environment_request_invalid": "invalid_argument",
            "environment_too_large": "payload_too_large",
            "environment_stale_mount": "conflict",
            "environment_conflict": "conflict",
        }
        raise ServiceError(
            mapping.get(error.code, "unavailable"), "Mounted file operation failed", {"reason": error.code}
        ) from error
    except (EnvironmentProviderError, RedisError, TimeoutError) as error:
        raise ServiceError(
            "unavailable", "Mounted file operation failed", {"reason": getattr(error, "code", "timeout")}
        ) from error

"""Worker connector for a fixed client mount. The native Session lives on Control."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import anyio
from a13n_envd_client import (
    ControlFrame,
    EIPDeviceConnection,
    EIPMethodError,
    EIPTransportClosedError,
    EIPTransportError,
    RequestCoordinator,
)
from a13n_envd_client.eip import v1 as eip
from a13n_envd_client.transport import MIN_RESPONSE_BYTES, EIPTransportFrame, TransferDirection
from a13n_harness.environment.attachments import EIPSessionBinding
from a13n_harness.environment.envd_policy import EnvdBoundaryRequirement, EnvdSessionConfiguration
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.models import EnvironmentError, EnvironmentState
from a13n_harness.environment.session_recovery import EnvdSessionBorrower
from a13n_harness.providers.environment.remote_envd.websocket import WEBSOCKET_ENVD, WebSocketEnvdProviderRuntime
from a13n_harness.tool_execution import current_execution, execution_cleanup_active
from pydantic import BaseModel, JsonValue, TypeAdapter
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from a13n_service.infra.db import transaction
from a13n_service.runs.attempts import AuthorityRevoked, Lease, LeaseLost, lock_lease
from a13n_service.runs.environments.clients.connections import Presence, owner_key
from a13n_service.runs.environments.clients.limits import (
    FORWARDED_REQUEST_RESERVE_BYTES,
    RELAY_RESPONSE_ID_RESERVE_BYTES,
    TRANSFER_FRAME_BYTES,
)
from a13n_service.runs.environments.clients.observations import Incarnation
from a13n_service.runs.environments.clients.observations import current as tool_observation
from a13n_service.runs.environments.clients.routing import (
    RECOVERY_DISCOVERY,
    Failure,
    FileCaller,
    LifecycleCaller,
    NativeFailure,
    Request,
)
from a13n_service.runs.environments.clients.streaming import WorkerStreams
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tool_executions.authority import lock_execution, prove
from a13n_service.runs.tool_executions.routing import Caller

_PARAMS = TypeAdapter(dict[str, JsonValue])
_RECEIPT_SECONDS = 2
# Replay class describes receipt storage, not whether a method can mutate state.
_READ_ONLY_RESPONSES = frozenset(
    {
        "environment.describe",
        "environment.readiness",
        "receipt.get",
        "file.stat",
        "file.read_text",
        "file.list",
        "file.tree",
        "file.find",
        "file.search",
        "file.discover_documents",
        "process.inspect",
        "process.wait",
        "process.resolve_start",
        "output.read",
        "port.inspect",
        "port.wait",
        "computer.describe",
        "computer.read_clipboard",
        "computer.a11y_describe",
        "computer.a11y_roots",
        "computer.a11y_inspect",
        "computer.a11y_find",
        "computer.a11y_read",
        "computer.a11y_range",
        "computer.a11y_range_read",
    }
)


class Opened(BaseModel):
    descriptor: eip.SessionDescriptor
    device_descriptor: eip.DeviceDescriptor


@dataclass(frozen=True, slots=True)
class Target:
    environment_id: str
    device_id: str
    directory: str
    mount_name: str
    managed_state: EnvironmentState | None = None
    recovery_execution_id: str | None = None

    @property
    def state(self) -> EnvironmentState:
        return self.managed_state or self.transport_state

    @property
    def transport_state(self) -> EnvironmentState:
        return EnvironmentState(
            provider_key=WEBSOCKET_ENVD.type, state_version="1", state={"device_id": self.device_id}
        )

    def connector(
        self,
        runtime: Runtime,
        lease: Lease | LifecycleCaller | FileCaller,
        recovery: EnvdSessionBorrower | None,
        incarnation: Incarnation | None = None,
    ) -> EnvironmentConnector:
        return WEBSOCKET_ENVD.execution_connector(
            {"working_directory": self.directory},
            environment_id=self.environment_id,
            state=self.transport_state,
            configuration={},
            session_recovery=recovery,
            runtime=WebSocketEnvdProviderRuntime(
                Client(runtime, lease, self, incarnation or Incarnation(self.device_id))
            ),
        )


@dataclass(frozen=True, slots=True)
class Calls:
    runtime: Runtime
    lease: Lease | LifecycleCaller | FileCaller
    target: Target
    online: Presence
    scope_id: str
    incarnation: Incarnation | None = None

    async def call(
        self, method: str, params: Mapping[str, object], *, eip_max_response_bytes: int | None = None
    ) -> dict[str, JsonValue]:
        execution = current_execution()
        caller = (
            self.lease
            if isinstance(self.lease, (FileCaller, LifecycleCaller))
            else Caller(
                run_id=self.lease.run_id,
                attempt_id=self.lease.attempt_id,
                worker_id=self.lease.worker_id,
                execution_id=self.target.recovery_execution_id
                or (execution.execution_id if execution is not None else None),
            )
        )
        request = Request(
            environment_id=self.target.environment_id,
            mount_name=self.target.mount_name,
            epoch=self.online.epoch,
            scope_id=self.scope_id,
            thread_id=self.lease.thread_id if isinstance(self.lease, (FileCaller, Lease)) else None,
            caller=caller,
            method=method,
            cleanup=isinstance(self.lease, Lease)
            and (
                execution_cleanup_active()
                or (self.target.recovery_execution_id is not None and method in RECOVERY_DISCOVERY)
            ),
            params=_PARAMS.validate_python(params),
            eip_max_response_bytes=eip_max_response_bytes,
            expires_at=datetime.now(UTC) + timedelta(seconds=self.runtime.settings.client_environments.request_seconds),
        )
        if method == "transfer.release" and isinstance(self.lease, Lease):
            # Cleanup of an admitted handle needs the original lease, even after cancellation.
            # Control matches the caller against the transfer before acting.
            async with transaction(self.runtime.storage) as session:
                if request.caller.execution_id is None:
                    await lock_lease(session, self.lease)
                else:
                    await lock_execution(session, self.lease, request.caller.execution_id, cleanup=True)
        else:
            await self.prove(request.caller.execution_id, cleanup=request.retained_cleanup)
        observed = tool_observation.get()
        try:
            # The environment channel survives reconnects, but this Session does
            # not follow another epoch. Reject stale handles before publishing.
            try:
                current_epoch = await self.runtime.redis.get(owner_key(self.target.environment_id))
            except RedisError as error:
                raise EnvironmentError(
                    "Client connection ownership could not be checked.",
                    code="environment_unavailable",
                    details={"dispatch_stage": "pre_dispatch"},
                ) from error
            if current_epoch != self.online.epoch:
                raise EnvironmentError(
                    "Client connection changed; prepare the environment again.",
                    code="environment_unavailable",
                    details={"dispatch_stage": "pre_dispatch", "client_connection_failed": True},
                )
            reply = await self.runtime.client_routing.call(request)
        except EnvironmentError as error:
            if observed is not None and error.details.get("client_connection_failed") is True:
                observed.disconnected[self.target.mount_name] = self.online.epoch
            raise
        match reply.outcome:
            case NativeFailure(error=error):
                raise EIPMethodError(error)
            case Failure(
                message=message,
                code=code,
                pre_dispatch=pre_dispatch,
                connection_failed=lost,
                session_failed=session_lost,
            ):
                if observed is not None and lost:
                    observed.disconnected[self.target.mount_name] = self.online.epoch
                details: dict[str, JsonValue] = {"dispatch_stage": "pre_dispatch" if pre_dispatch else "unknown"}
                if lost:
                    details["client_connection_failed"] = True
                if session_lost:
                    if self.incarnation is not None:
                        self.incarnation.session_failed = True
                    details["client_session_failed"] = True
                    if observed is not None:
                        observed.sessions_lost[self.target.mount_name] = self.scope_id
                raise EnvironmentError(
                    message,
                    code=code if pre_dispatch else "environment_unknown_outcome",
                    details=details,
                    retry_hint=None if pre_dispatch else "reconcile_first",
                )
            case success:
                if observed is not None and method.split(".", 1)[0] in {
                    "file",
                    "shell",
                    "process",
                    "computer",
                    "port",
                    "output",
                }:
                    observed.successes.add(self.target.mount_name)
                return success.value

    async def prove(self, execution_id: str | None, *, cleanup: bool) -> None:
        if isinstance(self.lease, (FileCaller, LifecycleCaller)):
            # Control validates dedicated lifecycle and file scopes on every dispatch.
            return
        if cleanup and execution_id is not None:
            async with transaction(self.runtime.storage) as session:
                await lock_execution(session, self.lease, execution_id, cleanup=True)
        else:
            await prove(self.runtime, self.lease)


class Client:
    def __init__(
        self, runtime: Runtime, lease: Lease | LifecycleCaller | FileCaller, target: Target, incarnation: Incarnation
    ) -> None:
        self.runtime, self.lease, self.target = runtime, lease, target
        self.incarnation = incarnation

    def unavailable(self) -> EnvironmentError:
        return EnvironmentError(
            "Client is not connected. This tool was not dispatched.",
            code="environment_unavailable",
            details={
                "dispatch_stage": "pre_dispatch",
                "reason": "client_offline",
                "mount": self.target.mount_name,
                "hint": f"Client mount {self.target.mount_name} is unavailable. This tool did not execute.",
            },
        )

    async def _close_scoped_session(self, calls: Calls) -> None:
        with anyio.move_on_after(2, shield=True), suppress(EnvironmentError, EIPMethodError):
            await calls.call("scope.close", {})

    @asynccontextmanager
    async def open_session(
        self,
        *,
        expected_device_id: str,
        required_methods: frozenset[str],
        working_directory: str | None = None,
        timeout: float = 10,
        configuration: EnvdSessionConfiguration | None = None,
        expected_boundary: EnvdBoundaryRequirement | None = None,
        session_recovery: EnvdSessionBorrower | None = None,
    ) -> AsyncIterator[EIPSessionBinding]:
        if expected_device_id != self.target.device_id or working_directory != self.target.directory:
            raise EnvironmentError("Client mount selection changed.", code="environment_stale_mount")
        try:
            async with asyncio.timeout(timeout):
                while True:
                    online = await self.runtime.client_connections.presence(self.target.environment_id)
                    if online is not None or isinstance(self.lease, (FileCaller, Lease)):
                        break
                    await asyncio.sleep(0.1)
        except (RedisError, TimeoutError) as error:
            raise EnvironmentError(
                "Client connection state could not be checked.",
                code="environment_unavailable",
                details={
                    "dispatch_stage": "pre_dispatch",
                    "reason": "client_discovery_unavailable",
                    "mount": self.target.mount_name,
                    "hint": "Connection state is unknown. This tool did not execute.",
                },
            ) from error
        if online is None:
            raise self.unavailable()
        if online.descriptor.device_id != expected_device_id:
            raise EnvironmentError(
                "Client identity differs from the registered device.", code="environment_stale_mount"
            )
        if configuration is not None and configuration != EnvdSessionConfiguration():
            raise EnvironmentError(
                "Client Session configuration must come from its frozen binding.", code="environment_denied"
            )
        async with self.runtime.client_routing.replies(self.target.environment_id):
            calls = Calls(self.runtime, self.lease, self.target, online, uuid4().hex, self.incarnation)
            async with AsyncExitStack() as cleanup:
                if isinstance(self.lease, (FileCaller, LifecycleCaller)):
                    # This also handles an open response lost before local binding completes.
                    cleanup.push_async_callback(self._close_scoped_session, calls)
                try:
                    result = Opened.model_validate(
                        await calls.call(
                            "scope.open",
                            {
                                "working_directory": working_directory,
                                "required_methods": sorted(required_methods),
                            },
                        )
                    )
                except EnvironmentError as error:
                    if error.details.get("client_connection_failed") is True:
                        self.incarnation.epoch = online.epoch
                        raise self.unavailable() from error
                    raise
                if (result.device_descriptor.device_id, result.device_descriptor.generation) != (
                    expected_device_id,
                    online.descriptor.generation,
                ):
                    raise EnvironmentError("Client changed during Session preparation.", code="environment_stale_mount")
                if expected_boundary is not None:
                    expected_boundary.check(result.descriptor.boundary)
                transport = SessionTransport(calls, result)
                coordinator = RequestCoordinator(
                    transport,
                    request_timeout=self.runtime.settings.client_environments.request_seconds + _RECEIPT_SECONDS + 1,
                )
                coordinator.configure_limits(result.device_descriptor.limits)
                coordinator.configure_limits(result.descriptor.limits)
                device = EIPDeviceConnection(coordinator, result.device_descriptor, max_in_flight=32)

                async def owner_current() -> bool:
                    try:
                        execution = current_execution()
                        await calls.prove(
                            self.target.recovery_execution_id or (execution.execution_id if execution else None),
                            cleanup=self.target.recovery_execution_id is not None or execution_cleanup_active(),
                        )
                        return await self.runtime.redis.get(owner_key(self.target.environment_id)) == online.epoch
                    except (AuthorityRevoked, LeaseLost, RedisError):
                        # No proof of ownership permits dispatch on this logical binding.
                        return False

                async with device:
                    session = await device.bind_open_session(
                        result.descriptor, readiness_timeout=timeout, owner_current=owner_current
                    )
                    async with AsyncExitStack() as lifetime:
                        if not isinstance(self.lease, (FileCaller, LifecycleCaller)):
                            lifetime.push_async_callback(session.detach)
                        await lifetime.enter_async_context(session.use())
                        self.incarnation.epoch = online.epoch
                        self.incarnation.scope_id = calls.scope_id
                        self.incarnation.session = session
                        try:
                            yield EIPSessionBinding(session, result.device_descriptor)
                        finally:
                            self.incarnation.session = None


class SessionTransport:
    """One logical Session carrier; SDK operation IDs and EIP responses survive forwarding."""

    def __init__(self, calls: Calls, opened: Opened) -> None:
        self.calls = calls
        self.session_id = opened.descriptor.session_id
        self.incoming: asyncio.Queue[EIPTransportFrame | Exception] = asyncio.Queue(128)
        self.pending: set[asyncio.Task[None]] = set()
        self.closed = False
        self.response_bytes = calls.runtime.settings.client_environments.message_bytes
        self._request_bytes = self.response_bytes - FORWARDED_REQUEST_RESERVE_BYTES

        async def attach(params: dict[str, object]) -> dict[str, JsonValue]:
            return await calls.call("transfer.attach", params)

        async def release(params: dict[str, object]) -> None:
            await calls.call("transfer.release", params)

        self.streams = WorkerStreams(
            calls.runtime.client_routing.redis,
            calls.target.environment_id,
            calls.online.epoch,
            attach,
            release,
            min(opened.descriptor.limits.max_transfer_frame_bytes, TRANSFER_FRAME_BYTES),
            self.incoming.put,
        )

    @property
    def max_request_bytes(self) -> int:
        return self._request_bytes

    @property
    def max_response_bytes(self) -> int:
        return self.response_bytes

    @property
    def max_transfer_frame_bytes(self) -> int:
        return self.streams.limit

    def set_limits(self, *, max_request_bytes: int, max_response_bytes: int, max_transfer_frame_bytes: int) -> None:
        self._request_bytes = min(self._request_bytes, max_request_bytes - FORWARDED_REQUEST_RESERVE_BYTES)
        self.response_bytes = min(self.response_bytes, max_response_bytes)
        self.streams.limit = min(self.streams.limit, max_transfer_frame_bytes)

    def register_transfer(self, session_id: str, handle: str, direction: TransferDirection) -> None:
        if session_id != self.session_id:
            raise ValueError("Transfer belongs to a different client Session")
        self.streams.register(session_id, handle, direction)

    def unregister_transfer(self, session_id: str, handle: str) -> None:
        self.streams.unregister(session_id, handle)

    async def send(self, frame: EIPTransportFrame) -> None:
        if self.closed:
            raise EIPTransportClosedError("Client Session is closed")
        if isinstance(frame, eip.DataFrame):
            await self.streams.send(frame)
            return
        if len(frame.payload) > self.max_request_bytes:
            raise EIPTransportError("Client request exceeds the negotiated limit")
        request = eip.decode_model(frame.payload, eip.JsonRpcRequest)
        if request.eip_session != self.session_id:
            raise ValueError("Request belongs to a different client Session")
        task = asyncio.create_task(self._exchange(request))
        self.pending.add(task)
        task.add_done_callback(self.pending.discard)

    async def _exchange(self, request: eip.JsonRpcRequest) -> None:
        method = {"session.close": "scope.close", "session.detach": "scope.detach"}.get(request.method, request.method)
        budget = min(self.response_bytes, request.eip_max_response_bytes or self.response_bytes)
        ctx = request.params.get("context")
        operation = ctx.get("operation_id") if isinstance(ctx, dict) else None
        try:
            value = await self.calls.call(
                method,
                request.params,
                eip_max_response_bytes=max(MIN_RESPONSE_BYTES, budget - RELAY_RESPONSE_ID_RESERVE_BYTES),
            )
            response = eip.JsonRpcSuccessResponse(
                jsonrpc="2.0", id=request.id, eip_session=self.session_id, result=dict(value)
            )
        except EIPMethodError as error:
            response = eip.JsonRpcErrorResponse(
                jsonrpc="2.0", id=request.id, eip_session=self.session_id, error=error.error
            )
        except (EnvironmentError, LeaseLost, AuthorityRevoked) as error:
            pre = not isinstance(error, EnvironmentError) or error.details.get("dispatch_stage") == "pre_dispatch"
            if not pre:
                kind = eip.ErrorType.UNKNOWN_OUTCOME
            elif not isinstance(error, EnvironmentError):
                kind = eip.ErrorType.DENIED
            else:
                kind = {
                    "environment_denied": eip.ErrorType.DENIED,
                    "environment_request_invalid": eip.ErrorType.INVALID_PARAMS,
                    "environment_unsupported": eip.ErrorType.UNSUPPORTED,
                    "environment_busy": eip.ErrorType.BUSY,
                    "environment_stale_mount": eip.ErrorType.STALE_GENERATION,
                }.get(error.code, eip.ErrorType.PROVIDER_UNAVAILABLE)
            receipt = None
            if not pre and method in {"process.start", "shell.exec"} and isinstance(operation, str):
                receipt = await self._receipt(method, operation)
            response = eip.JsonRpcErrorResponse(
                jsonrpc="2.0",
                id=request.id,
                eip_session=self.session_id,
                error=eip.EIPError(
                    code=eip.EIP_ERROR_CODES[kind],
                    message=str(error),
                    data=eip.EIPErrorData(
                        error_type=kind,
                        operation_id=operation if isinstance(operation, str) else None,
                        receipt=receipt,
                        dispatch_stage=eip.DispatchStage.PRE_DISPATCH if pre else eip.DispatchStage.UNKNOWN,
                        retry_hint=eip.RetryHint.AFTER_REFRESH if pre else eip.RetryHint.RECONCILE_FIRST,
                    ),
                ),
            )
        except Exception as error:
            await self.incoming.put(error)
            return
        payload = eip.encode_model(response)
        if len(payload) > budget:
            # The native and logical JSON-RPC IDs differ, even at the 4 KiB floor.
            # A bridge-size failure is correlated and must keep the carrier usable.
            if isinstance(response, eip.JsonRpcErrorResponse):
                error = response.error
                data = eip.EIPErrorData(
                    error_type=error.data.error_type,
                    dispatch_stage=error.data.dispatch_stage,
                    retry_hint=error.data.retry_hint,
                    operation_id=error.data.operation_id,
                    receipt=error.data.receipt,
                    process_status=error.data.process_status
                    or (error.data.process.status if error.data.process else None),
                    accepted_stdin_bytes=error.data.accepted_stdin_bytes,
                )
            elif method in _READ_ONLY_RESPONSES:
                data = eip.EIPErrorData(
                    error_type=eip.ErrorType.RESPONSE_TOO_LARGE,
                    dispatch_stage=eip.DispatchStage.COMPLETED,
                    retry_hint=eip.RetryHint.NEVER,
                )
            else:
                result = response.result
                process = result.get("process")
                status = process.get("status") if isinstance(process, dict) else result.get("status")
                data = eip.EIPErrorData.model_validate(
                    {
                        "error_type": eip.ErrorType.UNKNOWN_OUTCOME,
                        "dispatch_stage": eip.DispatchStage.UNKNOWN,
                        "retry_hint": eip.RetryHint.RECONCILE_FIRST,
                        "operation_id": operation if isinstance(operation, str) else None,
                        "receipt": result.get("receipt"),
                        "process_status": status if isinstance(status, dict) else None,
                        "accepted_stdin_bytes": result.get("accepted_bytes")
                        if method == "process.write_stdin"
                        else None,
                    }
                )
            response = eip.JsonRpcErrorResponse(
                jsonrpc="2.0",
                id=request.id,
                eip_session=self.session_id,
                error=eip.EIPError(
                    code=eip.EIP_ERROR_CODES[data.error_type],
                    message="Client response exceeds the effective byte limit",
                    data=data,
                ),
            )
            payload = eip.encode_model(response)
        await self.incoming.put(ControlFrame(payload))

    async def _receipt(self, method: str, operation: str) -> eip.OperationReceipt | None:
        """Look up the original operation once. A missing receipt proves nothing."""
        try:
            async with asyncio.timeout(_RECEIPT_SECONDS):
                result = eip.ReceiptGetResult.model_validate(
                    await self.calls.call(
                        "receipt.get",
                        {
                            "operation_id": operation,
                            "context": {"operation_id": "op-" + uuid4().hex, "timeout_ms": 1000},
                        },
                    )
                )
        except (
            EIPMethodError,
            EnvironmentError,
            AuthorityRevoked,
            LeaseLost,
            RedisError,
            SQLAlchemyError,
            TimeoutError,
            ValueError,
        ):
            return None
        receipt = result.receipt
        if (receipt.device_id, receipt.generation, receipt.session_id, receipt.operation_id, receipt.method) != (
            self.calls.online.descriptor.device_id,
            self.calls.online.descriptor.generation,
            self.session_id,
            operation,
            method,
        ):
            return None
        return receipt

    async def receive(self) -> EIPTransportFrame:
        value = await self.incoming.get()
        if isinstance(value, Exception):
            raise value
        return value

    async def close(self) -> None:
        self.closed = True
        tasks = tuple(self.pending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.streams.close()

from __future__ import annotations

import asyncio
import json

import pytest
from a13n_envd_client import (
    ControlFrame,
    EIPDeviceConnection,
    EIPMethodError,
    EIPProtocolError,
    EIPRequestTimeoutError,
    EIPSessionStateError,
    EIPTransferError,
    EIPTransportClosedError,
    EIPTransportError,
    EIPTransportFrame,
    RequestCoordinator,
)
from a13n_envd_client.eip.v1 import (
    DataFrame,
    DataFrameKind,
    DataResetStatus,
    DeviceDescribeParams,
    DeviceDescriptor,
    EIPCallContext,
    EIPLimits,
    EnvironmentReadinessParams,
    ExecutionBoundary,
    ExecutionFeatures,
    JsonRpcRequest,
    OperatingSystem,
    PathStyle,
    SessionCloseParams,
    SessionConfiguration,
    SessionDescriptor,
    SessionKeepaliveParams,
    SessionLifecyclePolicy,
    SystemInfo,
    decode_model,
)
from a13n_envd_client.eip.v1.methods import DEVICE_DESCRIBE, ENVIRONMENT_READINESS, SESSION_CLOSE, SESSION_KEEPALIVE

BOUNDARY = ExecutionBoundary.model_validate(
    {
        "sandbox": {"mode": "disabled"},
        "egress": "inherit",
        "privilege_gain_blocked": False,
        "backend": "native",
        "policy_digest": "a" * 64,
    }
)


class FakeTransport:
    max_response_bytes = 2**20
    max_transfer_frame_bytes = 2**20

    def __init__(self) -> None:
        self.sent: asyncio.Queue[EIPTransportFrame] = asyncio.Queue()
        self.responses: asyncio.Queue[EIPTransportFrame | BaseException] = asyncio.Queue()
        self.closed = False
        self.limits: dict[str, int] = {}

    async def send(self, frame: EIPTransportFrame) -> None:
        await self.sent.put(frame)

    async def receive(self) -> EIPTransportFrame:
        response = await self.responses.get()
        if isinstance(response, BaseException):
            raise response
        return response

    async def close(self) -> None:
        self.closed = True

    def set_limits(self, **limits: int) -> None:
        self.limits = limits

    async def request(self) -> JsonRpcRequest:
        frame = await asyncio.wait_for(self.sent.get(), 1)
        assert isinstance(frame, ControlFrame)
        return decode_model(frame.payload, JsonRpcRequest)

    def reply(self, request: JsonRpcRequest, result: dict) -> None:
        envelope = {"jsonrpc": "2.0", "id": request.id, "result": result}
        if request.eip_session is not None:
            envelope["eip_session"] = request.eip_session
        self.responses.put_nowait(ControlFrame(json.dumps(envelope).encode()))


def limits() -> EIPLimits:
    return EIPLimits(
        max_request_bytes=4096,
        max_response_bytes=4096,
        max_concurrent_operations=4,
        max_processes=4,
        max_operation_duration_ms=1000,
        max_output_preview_bytes=128,
        max_output_bytes_per_stream=1024,
        max_transfer_frame_bytes=128 * 1024,
        max_concurrent_file_transfers=2,
        max_file_transfer_bytes=4096,
        max_file_bytes=4096,
    )


def descriptor(session_id: str = "ses-a", *, idle_timeout_ms: int = 30_000) -> SessionDescriptor:
    return SessionDescriptor(
        boundary=BOUNDARY,
        device_id="device-test",
        generation=1,
        session_id=session_id,
        owner_epoch=1,
        working_directory="/work",
        path_style=PathStyle.POSIX,
        system_info=SystemInfo(os=OperatingSystem.LINUX),
        available_methods=("environment.readiness", "environment.describe", "session.keepalive", "session.close"),
        limits=limits(),
        execution_features=ExecutionFeatures(
            process_count_limit=False,
            memory_bytes_limit=False,
            cpu_time_limit=False,
            signal_interrupt=False,
            signal_terminate=False,
        ),
        lifecycle=SessionLifecyclePolicy(idle_timeout_ms=idle_timeout_ms),
    )


def device_descriptor() -> DeviceDescriptor:
    return DeviceDescriptor(
        boundary=BOUNDARY,
        device_id="device-test",
        generation=1,
        path_style=PathStyle.POSIX,
        default_working_directory="/work",
        directory_discovery=True,
        available_methods=("device.describe", "directory.list", "session.open"),
        limits=limits(),
        lifecycle=descriptor().lifecycle,
    )


def readiness(session_id: str = "ses-a") -> dict:
    return {"ready": True, "device_id": "device-test", "generation": 1, "session_id": session_id}


def test_host_opened_session_requires_live_readiness_and_cannot_address_other_scopes() -> None:
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        try:
            with pytest.raises(EIPProtocolError):
                await device.bind_open_session(descriptor().model_copy(update={"generation": 2}))
            binding = asyncio.create_task(device.bind_open_session(descriptor()))
            probe = await transport.request()
            assert probe.method == "environment.readiness" and probe.eip_session == "ses-a"
            assert not binding.done()
            transport.reply(probe, readiness())
            session = await binding
            with pytest.raises(EIPSessionStateError):
                await session.requester.request(DEVICE_DESCRIBE, DeviceDescribeParams())
            await closed(session, transport)
            assert not device.is_closed
            assert transport.sent.empty()
        finally:
            await device.close()

    asyncio.run(scenario())


def params(operation: str = "op-test", timeout_ms: int | None = None) -> EnvironmentReadinessParams:
    return EnvironmentReadinessParams(context=EIPCallContext(operation_id=operation, timeout_ms=timeout_ms))


async def initialized(transport: FakeTransport, *, monitoring: bool = False) -> EIPDeviceConnection:
    task = asyncio.create_task(EIPDeviceConnection.initialize(transport, expected_device_id="device-test"))
    request = await transport.request()
    assert request.method == "initialize" and request.eip_session is None
    assert "supported_protocol_versions" not in request.params
    advertised = device_descriptor().model_dump(mode="json", exclude_none=True)
    if monitoring:
        advertised["available_methods"].append("device.metrics")
    transport.reply(
        request,
        {
            "server": {"name": "a13n-envd", "version": "0"},
            "descriptor": advertised,
        },
    )
    return await task


@pytest.mark.parametrize("identity,generation", [("device-test", 1), ("other-device", 1), ("device-test", 2)])
def test_metrics_is_device_scoped_and_checks_response_identity(identity: str, generation: int) -> None:
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport, monitoring=True)
        task = asyncio.create_task(device.metrics())
        request = await transport.request()
        assert request.method == "device.metrics"
        assert request.eip_session is None
        assert request.params == {"expected_device_id": "device-test", "expected_generation": 1}
        transport.reply(request, {"device_id": identity, "generation": generation, "sample_interval_ms": 10000})
        if (identity, generation) == ("device-test", 1):
            assert (await task).sample is None
            assert not device.is_closed
        else:
            with pytest.raises(EIPProtocolError, match="identity or generation"):
                await task
            assert device.is_closed
            assert transport.closed
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("method_name", ["metrics", "describe"])
def test_stalled_observations_do_not_consume_session_admission(method_name: str, monkeypatch) -> None:
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport, monitoring=True)
        observe = device.metrics if method_name == "metrics" else device.describe
        first = asyncio.create_task(observe())
        request = await transport.request()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        admission = device._requester._observation_admission
        waiting = asyncio.Event()
        original_wait = admission._changed.wait

        async def blocked_admission():
            assert admission.active == admission.limit == 1
            waiting.set()
            await original_wait()

        monkeypatch.setattr(admission._changed, "wait", blocked_admission)
        # Cancelling queued polls retains only the original dispatched request.
        for _ in range(10):
            waiting.clear()
            poll = asyncio.create_task(observe())
            await asyncio.wait_for(waiting.wait(), 1)
            assert not poll.done()
            assert transport.sent.empty()
            poll.cancel()
            with pytest.raises(asyncio.CancelledError):
                await poll
        assert admission.active == 1
        assert len(device._requester._pending) == 1
        assert transport.sent.empty()
        async with asyncio.timeout(1):
            session = await opened(device, transport)
            await closed(session, transport)
        next_poll = asyncio.create_task(observe())
        result = (
            {"device_id": "device-test", "generation": 1, "sample_interval_ms": 10000}
            if method_name == "metrics"
            else {"descriptor": device.descriptor.model_dump(mode="json")}
        )
        transport.reply(request, result)
        async with asyncio.timeout(1):
            resumed = await transport.request()
            assert resumed.method == request.method
            transport.reply(resumed, result)
            await next_poll
        await device.close()

    asyncio.run(scenario())


async def opened(
    device: EIPDeviceConnection, transport: FakeTransport, session_id: str = "ses-a", *, idle_timeout_ms: int = 30_000
):
    task = asyncio.create_task(device.open_session(configuration=SessionConfiguration(working_directory="/work")))
    request = await transport.request()
    assert request.method == "session.open" and request.eip_session is None
    assert request.params["expected_device_id"] == "device-test"
    transport.reply(
        request, {"descriptor": descriptor(session_id, idle_timeout_ms=idle_timeout_ms).model_dump(mode="json")}
    )
    request = await transport.request()
    assert request.method == "environment.readiness" and request.eip_session == session_id
    assert not task.done()
    transport.reply(request, readiness(session_id))
    return await task


async def closed(session, transport: FakeTransport) -> None:
    task = asyncio.create_task(session.close())
    request = await transport.request()
    assert request.method == "session.close" and request.params == {}
    transport.reply(request, {"closed": True})
    await task


def test_device_handshake_opens_no_session_and_close_is_session_local():
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        assert transport.sent.empty()
        a = await opened(device, transport)
        b = await opened(device, transport, "ses-b")
        await closed(a, transport)
        assert not transport.closed
        task = asyncio.create_task(b.readiness())
        request = await transport.request()
        transport.reply(request, readiness("ses-b"))
        assert (await task).ready
        c = await opened(device, transport, "ses-c")
        assert c.generation == b.generation
        await closed(b, transport)
        await closed(c, transport)
        await device.close()
        assert transport.closed

    asyncio.run(scenario())


@pytest.mark.parametrize("mismatch", ["full_disk_read", "inherited_grants"])
def test_open_rejects_sandbox_mismatch_without_closing_sibling(mismatch: str):
    from a13n_envd_client.eip.v1 import RestrictedSandbox

    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sibling = await opened(device, transport, "ses-sibling")
        sandbox = RestrictedSandbox.model_validate(
            {"mode": "restricted", "full_disk_read": False, "grants": [{"path": "/work", "access": "read_write"}]}
        )
        device._descriptor = device.descriptor.model_copy(
            update={"boundary": BOUNDARY.model_copy(update={"sandbox": sandbox})}
        )
        configuration = (
            SessionConfiguration(sandbox=sandbox) if mismatch == "full_disk_read" else SessionConfiguration()
        )
        changed = sandbox.model_copy(
            update={"full_disk_read": True} if mismatch == "full_disk_read" else {"grants": ()}
        )
        task = asyncio.create_task(device.open_session(configuration=configuration))
        request = await transport.request()
        observed = descriptor().model_copy(update={"boundary": BOUNDARY.model_copy(update={"sandbox": changed})})
        transport.reply(request, {"descriptor": observed.model_dump(mode="json")})
        close = await transport.request()
        assert close.method == "session.close" and close.eip_session == "ses-a"
        transport.reply(close, {"closed": True})
        with pytest.raises(EIPProtocolError, match=r"full_disk_read|inherited"):
            await task
        assert not transport.closed
        probe = asyncio.create_task(sibling.readiness())
        request = await transport.request()
        transport.reply(request, readiness("ses-sibling"))
        assert (await probe).ready
        await closed(sibling, transport)
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["restricted", "filesystem"])
def test_open_accepts_daemon_canonicalized_explicit_grants(mode):
    from a13n_envd_client.eip.v1 import ExecutionBackend, FilesystemSandbox, RestrictedSandbox

    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        model = FilesystemSandbox if mode == "filesystem" else RestrictedSandbox
        requested = model.model_validate({"mode": mode, "grants": [{"path": "/alias", "access": "read_only"}]})
        canonical = model.model_validate({"mode": mode, "grants": [{"path": "/actual", "access": "read_only"}]})
        task = asyncio.create_task(device.open_session(configuration=SessionConfiguration(sandbox=requested)))
        request = await transport.request()
        boundary = BOUNDARY.model_copy(update={"sandbox": canonical})
        if mode == "filesystem":
            boundary = boundary.model_copy(
                update={
                    "backend": ExecutionBackend.LINUX_LANDLOCK,
                    "landlock_abi": 3,
                    "privilege_gain_blocked": True,
                }
            )
        observed = descriptor().model_copy(update={"boundary": boundary})
        transport.reply(request, {"descriptor": observed.model_dump(mode="json")})
        probe = await transport.request()
        assert probe.method == "environment.readiness"
        transport.reply(probe, readiness())
        session = await task
        assert session.descriptor.boundary.sandbox == canonical
        await closed(session, transport)
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("missing", ["landlock_abi", "backend", "privilege_gain_blocked"])
def test_filesystem_session_requires_worker_enforcement_confirmation(missing):
    from a13n_envd_client.eip.v1 import ExecutionBackend, FilesystemSandbox

    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sandbox = FilesystemSandbox(mode="filesystem", grants=())
        confirmed = {"backend": ExecutionBackend.LINUX_LANDLOCK, "landlock_abi": 6, "privilege_gain_blocked": True}
        confirmed.pop(missing)
        boundary = BOUNDARY.model_copy(update={"sandbox": sandbox, **confirmed})
        task = asyncio.create_task(device.open_session(configuration=SessionConfiguration(sandbox=sandbox)))
        opening = await transport.request()
        observed = descriptor().model_copy(update={"boundary": boundary})
        transport.reply(opening, {"descriptor": observed.model_dump(mode="json")})
        close = await transport.request()
        assert close.method == "session.close"
        transport.reply(close, {"closed": True})
        with pytest.raises(EIPProtocolError, match="enforcement"):
            await task
        assert not transport.closed
        await device.close()

    asyncio.run(scenario())


def test_independent_scopes_and_out_of_order_replies():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        a = device.session("ses-a", limits=limits())
        b = device.session("ses-b", limits=limits())
        tasks = [asyncio.create_task(owner.request(ENVIRONMENT_READINESS, params())) for owner in (a, b)]
        requests = [await transport.request(), await transport.request()]
        assert requests[0].id != requests[1].id
        for request in reversed(requests):
            transport.reply(request, readiness(request.eip_session))
        assert [result.session_id for result in await asyncio.gather(*tasks)] == ["ses-a", "ses-b"]
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel", [True, False])
def test_abandoned_request_keeps_admission_until_late_reply_without_harming_sibling(cancel: bool):
    from a13n_envd_client.eip.v1 import EnvironmentDescribeParams
    from a13n_envd_client.eip.v1.methods import ENVIRONMENT_DESCRIBE

    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport, request_timeout=0.015)
        a = device.session("ses-a", limits=limits(), max_in_flight=1)
        b = device.session("ses-b", limits=limits(), max_in_flight=1)
        abandoned = asyncio.create_task(a.request(ENVIRONMENT_READINESS, params()))
        first = await transport.request()
        if cancel:
            abandoned.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else EIPRequestTimeoutError):
            await abandoned
        for index in range(3):
            with pytest.raises(EIPRequestTimeoutError) as caught:
                await a.request(
                    ENVIRONMENT_DESCRIBE,
                    EnvironmentDescribeParams(context=params(f"blocked-{index}", timeout_ms=1).context),
                )
            assert not caught.value.dispatched
        assert len(device._pending) == 1 and a._admission.active == 1
        sibling = asyncio.create_task(b.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        assert request.eip_session == "ses-b"
        transport.reply(request, readiness("ses-b"))
        assert (await sibling).ready
        keepalive = asyncio.create_task(a.request(SESSION_KEEPALIVE, SessionKeepaliveParams()))
        request = await transport.request()
        transport.reply(request, {"alive": True})
        assert (await keepalive).alive
        transport.reply(first, readiness())
        later = asyncio.create_task(a.request(ENVIRONMENT_READINESS, params("later")))
        request = await transport.request()
        transport.reply(request, readiness())
        assert (await later).ready and not transport.closed
        await device.close()

    asyncio.run(scenario())


def test_cancel_during_send_does_not_cancel_shared_carrier_write():
    async def scenario():
        class BlockedSend(FakeTransport):
            def __init__(self):
                super().__init__()
                self.release = asyncio.Event()
                self.cancelled = False

            async def send(self, frame):
                await super().send(frame)
                try:
                    await self.release.wait()
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise

        transport = BlockedSend()
        device = RequestCoordinator(transport)
        a = device.session("ses-a", limits=limits())
        task = asyncio.create_task(a.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not transport.cancelled and a._admission.active == 1
        transport.release.set()
        transport.reply(request, readiness())
        await asyncio.sleep(0)
        await device.close()

    asyncio.run(scenario())


def test_close_and_keepalive_have_independent_admission_when_device_full():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport, max_in_flight=1)
        a = device.session("ses-a", limits=limits(), max_in_flight=1)
        normal = asyncio.create_task(a.request(ENVIRONMENT_READINESS, params()))
        normal_request = await transport.request()
        keepalive = asyncio.create_task(a.request(SESSION_KEEPALIVE, SessionKeepaliveParams()))
        keepalive_request = await transport.request()
        closing = asyncio.create_task(a.request(SESSION_CLOSE, SessionCloseParams()))
        close_request = await transport.request()
        for request, result in (
            (close_request, {"closed": True}),
            (keepalive_request, {"alive": True}),
            (normal_request, readiness()),
        ):
            transport.reply(request, result)
        await asyncio.gather(normal, keepalive, closing)
        await device.close()

    asyncio.run(scenario())


def test_stalled_transfer_is_bounded_and_does_not_block_sibling_control_or_data():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        a = device.session("ses-a", limits=limits())
        b = device.session("ses-b", limits=limits())
        ca = a.register_transfer("same-handle", inbound_frames=1)
        cb = b.register_transfer("same-handle", inbound_frames=1)
        for session_id in ("ses-a", "ses-a", "ses-b"):
            transport.responses.put_nowait(
                DataFrame(kind=DataFrameKind.CHUNK, session_id=session_id, handle="same-handle", payload=b"x")
            )
        keepalive = asyncio.create_task(b.request(SESSION_KEEPALIVE, SessionKeepaliveParams()))
        # A's overflow RESET may race B's request; neither waits for A's consumer.
        request = None
        reset = None
        for _ in range(2):
            frame = await asyncio.wait_for(transport.sent.get(), 1)
            if isinstance(frame, ControlFrame):
                request = decode_model(frame.payload, JsonRpcRequest)
            else:
                reset = frame
        assert reset is not None and reset.session_id == "ses-a" and reset.kind is DataFrameKind.RESET
        assert request is not None
        transport.reply(request, {"alive": True})
        assert (await keepalive).alive
        with pytest.raises(EIPTransferError):
            await ca.receive()
        assert (await cb.receive()).payload == b"x"
        transport.responses.put_nowait(
            DataFrame(
                kind=DataFrameKind.RESET, session_id="ses-a", handle="same-handle", reset_status=DataResetStatus.LIMIT
            )
        )
        await device.close()

    asyncio.run(scenario())


def test_peer_reset_has_reserved_inbox_slot():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        owner = device.session("ses-a", limits=limits())
        channel = owner.register_transfer("reader", inbound_frames=1)
        channel.deliver(DataFrame(kind=DataFrameKind.CHUNK, session_id="ses-a", handle="reader", payload=b"x"))
        channel.deliver(
            DataFrame(
                kind=DataFrameKind.RESET, session_id="ses-a", handle="reader", reset_status=DataResetStatus.SOURCE
            )
        )
        assert (await channel.receive()).kind is DataFrameKind.CHUNK
        assert (await channel.receive()).kind is DataFrameKind.RESET
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "malformed",
    ["result", "unknown_error", "wrong_code", "both", "both_null", "no_payload", "duplicate_result", "duplicate_error"],
)
def test_bad_session_response_closes_only_that_session(malformed, monkeypatch):
    from a13n_envd_client import requester

    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        a = device.session("ses-a", limits=limits())
        b = device.session("ses-b", limits=limits())
        bad = asyncio.create_task(a.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        error = {
            "code": -32602,
            "message": "not ready",
            "data": {"error_type": "invalid_params", "retry_hint": "never", "dispatch_stage": "pre_dispatch"},
        }
        match malformed:
            case "result":
                payload = {"result": {"ready": "not-a-boolean"}}
            case "unknown_error":
                payload = {"error": {**error, "data": {**error["data"], "error_type": "unknown_type"}}}
            case "wrong_code":
                payload = {"error": {**error, "code": -32603}}
            case "both":
                payload = {"result": readiness(), "error": error}
            case "both_null":
                payload = {"result": readiness(), "error": None}
            case _:
                payload = {}
        envelope = {"jsonrpc": "2.0", "id": request.id, "eip_session": request.eip_session, **payload}
        # The codec tests cover exact JSON classification. Inject that verdict
        # here to check which Session owns the resulting failure.
        with monkeypatch.context() as codec:
            if malformed.startswith("duplicate_"):
                codec.setattr(
                    requester, "decode_response_json", lambda _: (envelope, malformed.removeprefix("duplicate_"))
                )
            transport.responses.put_nowait(ControlFrame(json.dumps(envelope).encode()))
            with pytest.raises(EIPProtocolError):
                await bad
        close_request = await transport.request()
        assert close_request.eip_session == "ses-a" and close_request.method == "session.close"
        transport.reply(close_request, {"closed": True})
        good = asyncio.create_task(b.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        transport.reply(request, readiness("ses-b"))
        assert (await good).ready and not transport.closed
        await device.close()

    asyncio.run(scenario())


def test_ambiguous_response_header_fails_both_pending_sessions(monkeypatch):
    from a13n_envd_client import requester

    def ambiguous(_):
        raise ValueError("response routing header is ambiguous")

    monkeypatch.setattr(requester, "decode_response_json", ambiguous)

    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        pending = []
        for session_id in ("ses-a", "ses-b"):
            session = device.session(session_id, limits=limits())
            pending.append(asyncio.create_task(session.request(ENVIRONMENT_READINESS, params())))
            request = await transport.request()
        transport.reply(request, readiness("ses-b"))
        failures = await asyncio.gather(*pending, return_exceptions=True)
        assert all(isinstance(error, EIPProtocolError) for error in failures)
        await device.close()
        assert transport.closed

    asyncio.run(scenario())


def test_carrier_eof_wakes_pending_and_admission_waiters():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        a = device.session("ses-a", limits=limits(), max_in_flight=1)
        first = asyncio.create_task(a.request(ENVIRONMENT_READINESS, params()))
        await transport.request()
        second = asyncio.create_task(a.request(ENVIRONMENT_READINESS, params()))
        transport.responses.put_nowait(EIPTransportClosedError("EOF"))
        for task in (first, second):
            with pytest.raises((EIPTransportClosedError, EIPSessionStateError)):
                await asyncio.wait_for(task, 1)
        await device.close()
        assert not device._pending

    asyncio.run(scenario())


def test_session_close_survives_caller_cancellation_without_closing_device():
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        session = await opened(device, transport)
        first = asyncio.create_task(session.close())
        request = await transport.request()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(session.close())
        transport.reply(request, {"closed": True})
        await second
        assert transport.sent.empty() and not transport.closed
        await device.close()

    asyncio.run(scenario())


def test_keepalive_runs_without_any_operations(monkeypatch):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        session = await opened(device, transport)
        assert session._keepalive_task is None
        waiting, tick = asyncio.Queue(), asyncio.Event()

        async def wait_finished():
            waiting.put_nowait(None)
            await tick.wait()
            tick.clear()
            raise TimeoutError

        monkeypatch.setattr(session._requester, "wait_finished", wait_finished)
        use = session.use()
        await use.__aenter__()
        keepalive = session._keepalive_task
        assert keepalive is not None
        await asyncio.wait_for(waiting.get(), 1)
        assert transport.sent.empty()
        tick.set()
        request = await transport.request()
        assert request.method == "session.keepalive" and request.eip_session == session.session_id
        transport.reply(request, {"alive": True})
        await asyncio.wait_for(waiting.get(), 1)
        release = asyncio.create_task(use.__aexit__(None, None, None))
        touch = await transport.request()
        assert touch.method == "session.keepalive"
        transport.reply(touch, {"alive": True})
        await release
        await asyncio.wait_for(keepalive, 1)
        assert transport.sent.empty()
        await closed(session, transport)
        await device.close()

    asyncio.run(scenario())


def test_attachment_requires_same_device_generation_before_dispatch():
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        with pytest.raises(EIPProtocolError):
            await device.attach_session(descriptor().model_copy(update={"generation": 2}))
        assert transport.sent.empty()
        await device.close()

    asyncio.run(scenario())


def test_device_and_session_method_scopes_are_enforced_locally():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        owner = device.session("ses-a", limits=limits())
        with pytest.raises(EIPSessionStateError):
            await device.request(ENVIRONMENT_READINESS, params())
        with pytest.raises(EIPSessionStateError):
            await owner.request(DEVICE_DESCRIBE, DeviceDescribeParams())
        assert transport.sent.empty()
        await device.close()

    asyncio.run(scenario())


def test_typed_error_is_not_connection_terminal():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        owner = device.session("ses-a", limits=limits())
        task = asyncio.create_task(owner.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        transport.responses.put_nowait(
            ControlFrame(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": request.id,
                        "eip_session": "ses-a",
                        "error": {
                            "code": -32602,
                            "message": "not ready",
                            "data": {
                                "error_type": "invalid_params",
                                "retry_hint": "never",
                                "dispatch_stage": "pre_dispatch",
                            },
                        },
                    }
                ).encode()
            )
        )
        with pytest.raises(EIPMethodError):
            await task
        assert not transport.closed
        await device.close()

    asyncio.run(scenario())


def test_closed_sessions_keep_bounded_correlation_ownership_until_late_reply():
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport, max_sessions=1)
        owner = device.session("ses-a", limits=limits())
        task = asyncio.create_task(owner.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        owner.finish(EIPSessionStateError("local abort"))
        with pytest.raises(EIPSessionStateError, match="capacity"):
            device.session("ses-b", limits=limits())
        transport.reply(request, readiness())
        await device.wait_session_released("ses-a", owner_epoch=2, timeout=1)
        assert not device._pending
        device.session("ses-b", limits=limits())
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("interruption", ["timeout", "cancel", "none"])
def test_same_selector_attachment_drains_finished_owner_without_releasing_correlation(interruption):
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport, max_sessions=1)
        owner = device.session("ses-a", limits=limits())
        task = asyncio.create_task(owner.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        with pytest.raises(EIPSessionStateError):
            await device.wait_session_released("ses-a", owner_epoch=2, timeout=1)
        owner.finish()
        with pytest.raises(EIPSessionStateError):
            await task
        with pytest.raises(EIPSessionStateError):
            await device.wait_session_released("ses-a", owner_epoch=1, timeout=1)
        if interruption == "timeout":
            with pytest.raises(EIPRequestTimeoutError) as expired:
                await device.wait_session_released("ses-a", owner_epoch=2, timeout=0.01)
            assert not expired.value.dispatched
        elif interruption == "cancel":
            waiting = asyncio.create_task(device.wait_session_released("ses-a", owner_epoch=2, timeout=1))
            await asyncio.sleep(0)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        assert request.id in device._pending
        assert device._sessions["ses-a"] is owner
        with pytest.raises(EIPSessionStateError, match="capacity"):
            device.session("ses-b", limits=limits())
        waiting = asyncio.create_task(device.wait_session_released("ses-a", owner_epoch=2, timeout=1))
        transport.reply(request, readiness())
        await waiting
        successor = device.session("ses-a", limits=limits(), owner_epoch=2)
        owner.finish()
        assert device._sessions["ses-a"] is successor
        assert not device._pending
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("completion", ["ack", "immediate-ack", "session-close", "device-loss"])
def test_reader_retirement_waits_for_evidence_without_blocking_siblings(completion):
    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        owner = device.session("ses-a", limits=limits().model_copy(update={"max_concurrent_file_transfers": 1}))
        sibling = device.session("ses-b", limits=limits())
        channel = owner.register_transfer("reader")
        reset = DataFrame(
            kind=DataFrameKind.RESET, session_id="ses-a", handle="reader", reset_status=DataResetStatus.CANCELLED
        )
        if completion == "immediate-ack":
            original_send = transport.send

            async def immediate_send(frame):
                await original_send(frame)
                if isinstance(frame, DataFrame):
                    owner.deliver(frame)

            transport.send = immediate_send
        await owner.reset_transfer(channel, reset)
        assert await transport.sent.get() == reset
        waiter = asyncio.create_task(owner.wait_transfer_retired(channel))
        ready = asyncio.create_task(sibling.request(ENVIRONMENT_READINESS, params()))
        request = await transport.request()
        transport.reply(request, readiness())
        await ready  # A deterministic checkpoint after the retirement waiter ran.
        if completion != "immediate-ack":
            assert not waiter.done()
            with pytest.raises(EIPSessionStateError, match="capacity"):
                owner.register_transfer("replacement")
        if completion == "ack":
            owner.deliver(reset)
        elif completion == "session-close":
            owner.finish(EIPSessionStateError("closed during reset"))
        elif completion == "device-loss":
            await device.close()
        if completion in {"ack", "immediate-ack"}:
            await waiter
            owner.register_transfer("replacement")
        else:
            with pytest.raises((EIPSessionStateError, EIPTransportClosedError)):
                await waiter
        assert not owner._retired
        await device.close()

    asyncio.run(scenario())


def test_stalled_reset_ack_closes_affected_session_not_shared_carrier(monkeypatch):
    import a13n_envd_client.requester as runtime

    monkeypatch.setattr(runtime, "TRANSFER_TEARDOWN_TIMEOUT", 0.005)

    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        owner = device.session("ses-a", limits=limits())
        channel = owner.register_transfer("reader")
        await owner.reset_transfer(
            channel,
            DataFrame(
                kind=DataFrameKind.RESET,
                session_id="ses-a",
                handle="reader",
                reset_status=DataResetStatus.CANCELLED,
            ),
        )
        assert isinstance(await transport.sent.get(), DataFrame)
        request = await transport.request()
        assert request.method == "session.close" and request.eip_session == "ses-a"
        transport.reply(request, {"closed": True})
        await asyncio.sleep(0)
        assert not transport.closed
        await device.close()

    asyncio.run(scenario())


def test_encoding_deadline_expiry_does_not_dispatch(monkeypatch):
    import time

    import a13n_envd_client.requester as runtime

    original = runtime.dump_model

    def delayed(model):
        encoded = original(model)
        time.sleep(0.003)
        return encoded

    monkeypatch.setattr(runtime, "dump_model", delayed)

    async def scenario():
        transport = FakeTransport()
        device = RequestCoordinator(transport)
        owner = device.session("ses-a", limits=limits())
        with pytest.raises(EIPRequestTimeoutError) as caught:
            await owner.request(ENVIRONMENT_READINESS, params(timeout_ms=1))
        assert not caught.value.dispatched and transport.sent.empty()
        assert owner._admission.active == 0
        await device.close()

    asyncio.run(scenario())


def test_exact_session_reattachment_does_not_initialize_or_replay_operations():
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        task = asyncio.create_task(device.attach_session(descriptor()))
        request = await transport.request()
        assert request.method == "session.attach" and request.eip_session == "ses-a" and request.params == {}
        assert request.eip_owner_epoch == 2
        transport.reply(
            request, {"descriptor": descriptor().model_copy(update={"owner_epoch": 2}).model_dump(mode="json")}
        )
        ready = await transport.request()
        assert ready.method == "environment.readiness"
        transport.reply(ready, readiness())
        session = await task
        assert session.session_id == "ses-a"
        await closed(session, transport)
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["attach-result", "attach-identity", "readiness-result", "readiness-identity"])
def test_reattachment_protocol_failure_detaches_only_exact_owner(failure: str):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sibling = await opened(device, transport, "ses-sibling")
        task = asyncio.create_task(device.attach_session(descriptor()))
        attach = await transport.request()
        observed = descriptor("ses-sibling" if failure == "attach-identity" else "ses-a").model_copy(
            update={"owner_epoch": 2}
        )
        transport.reply(attach, {} if failure == "attach-result" else {"descriptor": observed.model_dump(mode="json")})
        if failure.startswith("readiness"):
            probe = await transport.request()
            assert probe.method == "environment.readiness"
            transport.reply(probe, {} if failure == "readiness-result" else readiness("ses-sibling"))
        detach = await transport.request()
        assert (detach.method, detach.eip_session, detach.eip_owner_epoch) == ("session.detach", "ses-a", 2)
        transport.reply(detach, {"detached": True})
        with pytest.raises(EIPProtocolError):
            await task
        await device._requester.wait_session_released("ses-a", owner_epoch=2, timeout=1)
        assert not device.is_closed and transport.sent.empty()
        alive = asyncio.create_task(sibling.readiness())
        transport.reply(await transport.request(), readiness("ses-sibling"))
        assert (await alive).ready
        await closed(sibling, transport)
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("reply_first", [False, True])
@pytest.mark.parametrize("send_error", [False, True])
def test_cancelled_session_attach_detaches_exact_owner_without_touching_sibling(reply_first: bool, send_error: bool):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sibling = await opened(device, transport, "ses-sibling")
        task = asyncio.create_task(device.attach_session(descriptor()))
        attach = await transport.request()
        if send_error:
            send = transport.send

            async def detach_send(frame: EIPTransportFrame) -> None:
                await send(frame)
                if (
                    isinstance(frame, ControlFrame)
                    and decode_model(frame.payload, JsonRpcRequest).method == "session.detach"
                ):
                    raise EIPTransportError("detach may have been sent")

            transport.send = detach_send
        result = {"descriptor": descriptor().model_copy(update={"owner_epoch": 2}).model_dump(mode="json")}
        if reply_first:
            device._requester._handle_control(
                ControlFrame(
                    json.dumps({"jsonrpc": "2.0", "id": attach.id, "eip_session": "ses-a", "result": result}).encode()
                )
            )
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        if not reply_first:
            transport.reply(attach, result)
        detach = await transport.request()
        assert (detach.method, detach.eip_session, detach.eip_owner_epoch) == ("session.detach", "ses-a", 2)
        assert detach.eip_max_response_bytes == device.effective_limits.max_response_bytes
        alive = asyncio.create_task(sibling.readiness())
        probe = await transport.request()
        assert (probe.method, probe.eip_session) == ("environment.readiness", "ses-sibling")
        transport.reply(probe, readiness("ses-sibling"))
        assert (await alive).ready and detach.id in device._requester._pending
        transport.reply(detach, {"detached": True})
        await device._requester.wait_session_released("ses-a", owner_epoch=3, timeout=1)
        assert not device.is_closed and not transport.closed and transport.sent.empty()
        await closed(sibling, transport)
        await device.close()

    asyncio.run(scenario())


def test_abandoned_attach_does_not_detach_an_unconfirmed_epoch():
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        task = asyncio.create_task(device.attach_session(descriptor()))
        attach = await transport.request()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        transport.reply(
            attach, {"descriptor": descriptor().model_copy(update={"owner_epoch": 3}).model_dump(mode="json")}
        )
        await device._requester.wait_session_released("ses-a", owner_epoch=3, timeout=1)
        assert not device.is_closed and transport.sent.empty()
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("bad_limits", [{"max_response_bytes": 4095}, {"max_transfer_frame_bytes": 128 * 1024 - 1}])
def test_open_with_invalid_framing_releases_device_admission_after_exact_close(bad_limits: dict[str, int]):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sibling = await opened(device, transport, "ses-sibling")
        coordinator = device._requester
        coordinator._device_admission.limit = 1
        task = asyncio.create_task(device.open_session())
        request = await transport.request()
        rejected = descriptor("ses-rejected").model_copy(update={"limits": limits().model_copy(update=bad_limits)})
        transport.reply(request, {"descriptor": rejected.model_dump(mode="json")})
        with pytest.raises(EIPProtocolError, match="framing"):
            await task
        cleanup = await transport.request()
        assert (cleanup.method, cleanup.eip_session, cleanup.eip_owner_epoch) == ("session.close", "ses-rejected", 1)
        assert cleanup.eip_max_response_bytes == device.effective_limits.max_response_bytes
        assert coordinator._device_admission.active == 1
        transport.reply(cleanup, {"closed": True})
        replacement = await opened(device, transport, "ses-replacement")
        assert coordinator._device_admission.active == 0 and not device.is_closed
        await closed(replacement, transport)
        await closed(sibling, transport)
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("abandon", ["cancel", "timeout", "response-race"])
def test_abandoned_session_open_keeps_capacity_through_exact_cleanup(abandon: str):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sibling = await opened(device, transport, "ses-sibling")
        coordinator = device._requester
        coordinator._request_timeout = 0.015
        coordinator._device_admission.limit = 1
        task = asyncio.create_task(device.open_session())
        request = await transport.request()
        result = {"descriptor": descriptor("ses-abandoned").model_dump(mode="json")}
        if abandon == "response-race":
            # Deliver synchronously, then cancel before the waiting task resumes.
            coordinator._handle_control(
                ControlFrame(json.dumps({"jsonrpc": "2.0", "id": request.id, "result": result}).encode())
            )
        if abandon != "timeout":
            task.cancel()
        with pytest.raises(EIPRequestTimeoutError if abandon == "timeout" else asyncio.CancelledError):
            await task
        if abandon != "response-race":
            transport.reply(request, result)
        cleanup = await transport.request()
        assert cleanup.method == "session.close" and cleanup.eip_session == "ses-abandoned"
        assert len(coordinator._pending) == coordinator._device_admission.active == 1
        assert set(device._sessions) == {"ses-sibling"}
        assert set(coordinator._sessions) == {"ses-sibling"}
        with pytest.raises(EIPRequestTimeoutError) as caught:
            await device.open_session()
        assert not caught.value.dispatched and transport.sent.empty()
        alive = asyncio.create_task(sibling.readiness())
        keepalive = await transport.request()
        transport.reply(keepalive, readiness("ses-sibling"))
        assert (await alive).ready and not transport.closed
        transport.reply(cleanup, {"closed": True})
        replacement = await opened(device, transport, "ses-replacement")
        assert coordinator._device_admission.active == 0
        await closed(replacement, transport)
        await closed(sibling, transport)
        await device.close()

    asyncio.run(scenario())


def test_session_open_binding_failure_closes_unclaimed_session_at_local_capacity():
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sibling = await opened(device, transport, "ses-sibling")
        device._requester._max_sessions = 1
        task = asyncio.create_task(device.open_session())
        request = await transport.request()
        transport.reply(request, {"descriptor": descriptor("ses-overflow").model_dump(mode="json")})
        with pytest.raises(EIPSessionStateError, match="capacity"):
            await task
        cleanup = await transport.request()
        assert cleanup.method == "session.close" and cleanup.eip_session == "ses-overflow"
        assert device._requester._device_admission.active == 1
        transport.reply(cleanup, {"closed": True})
        await closed(sibling, transport)
        await device.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel", [False, True])
def test_device_shutdown_drains_open_response_and_cleanup_before_carrier_close(cancel: bool, monkeypatch):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        task = asyncio.create_task(device.open_session())
        request = await transport.request()
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        closing = asyncio.Event()
        original_close = device._close

        async def close_device():
            closing.set()
            await original_close()

        monkeypatch.setattr(device, "_close", close_device)
        shutdown = asyncio.create_task(device.close())
        await asyncio.wait_for(closing.wait(), 1)
        transport.reply(request, {"descriptor": descriptor("ses-late").model_dump(mode="json")})
        if not cancel:
            with pytest.raises(EIPSessionStateError, match="closed"):
                await task
        cleanup = await transport.request()
        assert cleanup.method == "session.close" and cleanup.eip_session == "ses-late"
        assert not transport.closed and not shutdown.done()
        transport.reply(cleanup, {"closed": True})
        await asyncio.wait_for(shutdown, 1)
        assert transport.closed and not device._requester._pending
        assert not device._sessions

    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["cancelled-attach", "cancelled-detach", "live-attach"])
def test_device_shutdown_drains_reattachment_through_exact_detach(phase: str, monkeypatch):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        incoming = asyncio.create_task(device.attach_session(descriptor()))
        attach = await transport.request()
        if phase != "live-attach":
            incoming.cancel()
            with pytest.raises(asyncio.CancelledError):
                await incoming
        result = {"descriptor": descriptor().model_copy(update={"owner_epoch": 2}).model_dump(mode="json")}
        detach = None
        if phase == "cancelled-detach":
            transport.reply(attach, result)
            detach = await transport.request()

        closing = asyncio.Event()
        coordinator = device._requester
        original_close = coordinator._close

        async def close_carrier():
            closing.set()
            await original_close()

        monkeypatch.setattr(coordinator, "_close", close_carrier)
        shutdown = asyncio.create_task(device.close())
        await asyncio.wait_for(closing.wait(), 1)
        assert not transport.closed
        if detach is None:
            transport.reply(attach, result)
            if phase == "live-attach":
                with pytest.raises(EIPSessionStateError, match="closed"):
                    await incoming
            detach = await transport.request()
        assert (detach.method, detach.eip_session, detach.eip_owner_epoch) == ("session.detach", "ses-a", 2)
        assert not shutdown.done() and not transport.closed and transport.sent.empty()
        transport.reply(detach, {"detached": True})
        await asyncio.wait_for(shutdown, 1)
        assert transport.closed and not coordinator._pending and transport.sent.empty()

    asyncio.run(scenario())


def test_abandoned_open_cannot_close_a_duplicate_live_session_descriptor():
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        sibling = await opened(device, transport)
        task = asyncio.create_task(device.open_session())
        request = await transport.request()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        transport.reply(request, {"descriptor": sibling.descriptor.model_dump(mode="json")})
        alive = asyncio.create_task(sibling.readiness())
        request = await transport.request()
        assert request.method == "environment.readiness"
        transport.reply(request, readiness())
        assert (await alive).ready
        await closed(sibling, transport)
        await device.close()

    asyncio.run(scenario())


def test_host_scope_rejection_does_not_close_device_or_sibling(monkeypatch):
    async def scenario():
        transport = FakeTransport()
        device = await initialized(transport)
        first = await opened(device, transport)
        second = await opened(device, transport, "ses-b")
        original_send = transport.send

        async def send(frame):
            if isinstance(frame, ControlFrame):
                request = decode_model(frame.payload, JsonRpcRequest)
                if request.eip_session == first.session_id or request.method == "session.open":
                    raise EIPSessionStateError("Host use authority expired before dispatch")
            await original_send(frame)

        monkeypatch.setattr(transport, "send", send)
        with pytest.raises(EIPSessionStateError):
            await first.readiness()
        with pytest.raises(EIPSessionStateError):
            await device.open_session(configuration=SessionConfiguration(working_directory="/work"))
        assert not transport.closed
        request_task = asyncio.create_task(second.readiness())
        request = await transport.request()
        assert request.eip_session == "ses-b"
        transport.reply(request, readiness("ses-b"))
        assert (await request_task).ready
        describe_task = asyncio.create_task(device.describe())
        request = await transport.request()
        transport.reply(request, {"descriptor": device_descriptor().model_dump(mode="json")})
        assert (await describe_task).device_id == "device-test"
        await closed(second, transport)
        await device.close()

    asyncio.run(scenario())


def test_abandoned_session_open_cleanup_preserves_its_host_dispatch_context(monkeypatch):
    from contextvars import ContextVar

    async def scenario():
        authority = ContextVar("test_use", default=None)
        transport = FakeTransport()
        device = await initialized(transport)
        original_send = transport.send
        observed = []

        async def send(frame):
            if isinstance(frame, ControlFrame):
                request = decode_model(frame.payload, JsonRpcRequest)
                observed.append((request.method, authority.get()))
            await original_send(frame)

        monkeypatch.setattr(transport, "send", send)
        token = authority.set("binding-a")
        opening = asyncio.create_task(
            device.open_session(configuration=SessionConfiguration(working_directory="/work"))
        )
        authority.reset(token)
        request = await transport.request()
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        transport.reply(request, {"descriptor": descriptor().model_dump(mode="json")})
        cleanup = await transport.request()
        assert cleanup.method == "session.close" and cleanup.eip_session == "ses-a"
        transport.reply(cleanup, {"closed": True})
        await asyncio.sleep(0)
        assert observed == [("session.open", "binding-a"), ("session.close", "binding-a")]
        await device.close()

    asyncio.run(scenario())

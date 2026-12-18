"""Checks on a connected reverse daemon, using the same run-scoped Service provider as tools."""

import asyncio
import json
import os

import pytest


async def interrupt_control_subscription(service, owner, monkeypatch):
    from a13n_service.runs.environments.clients.routing import request_channel
    from redis.asyncio.client import PubSub
    from redis.exceptions import ConnectionError

    channel = request_channel(owner.attachment.environment_id)
    get_message = PubSub.get_message

    async def interrupted(subscription, *args, **kwargs):
        if channel in subscription.channels:
            raise ConnectionError("Subscription lost")
        return await get_message(subscription, *args, **kwargs)

    with monkeypatch.context() as changes:
        changes.setattr(PubSub, "get_message", interrupted)
        await asyncio.wait_for(owner.carrier.wait_closed(), 5)


async def check_retained_client_process(service, worker, runs_kit, model, agent, mount, workspace, *, recover=False):
    from dataclasses import replace

    from a13n_service.infra.db import now, transaction
    from a13n_service.runs.tables import ToolExecutionRow

    accepted = await runs_kit.start_thread(service, agent, "Start a background command", environments=mount)
    model.call("shell_exec", {"command": "echo $$ > retained.pid; read value"}, call_id="retained")
    model.say("Started.")
    await asyncio.wait_for(await runs_kit.attempt(service, runtime=worker), 20)
    assert (await runs_kit.get_run(service, accepted["run"]["id"]))["status"] == "completed"
    thread = accepted["thread"]["id"]
    (record,) = await worker.executions.summarize(thread)
    assert record.status == "running"
    pid = int((workspace / "retained.pid").read_text())
    os.kill(pid, 0)
    if recover:
        assert worker.executions.yield_shell(record.execution_id)
        await asyncio.wait_for(worker.executions.join(), 10)
    async with transaction(worker.storage) as session:
        row = await session.get_one(ToolExecutionRow, record.execution_id)
        row.cancel_requested_at = await now(session)
        if recover:
            row.lease_expires_at = row.created_at
            # The start was admitted but its response/identity checkpoint was lost.
            row.shell = {**row.shell, "process": {**row.shell["process"], "identity": None}}
    if recover:
        # Recovery addresses the existing process, not its former cwd. It must
        # neither probe files under cancelled authority nor replay the command.
        workspace.rename(workspace.with_name(workspace.name + "-moved"))
        successor = replace(worker)
        try:
            await successor.executions.recover("client-successor")
            assert any(item.execution_id == record.execution_id for item in successor.executions.active)
            await asyncio.wait_for(successor.executions.join(), 15)
            result = await successor.executions.result(thread, record.execution_id)
            assert result is not None
        finally:
            await successor.executions.close()
            await successor.client_routing.close()
    else:
        result = await worker.executions.wait(thread, record.execution_id, timeout_seconds=10)
    assert result.record.status == "cancelled", result
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


async def check_client_revocation(service, worker, origin, created, identity):
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus

    path = f"{service.api}/client-environments/{identity}"
    socket_url = origin.replace("http://", "ws://") + created.connection_path
    auth = {"authorization": f"Bearer {created.token}"}
    owner = service.runtime.client_connections.entries[identity]
    assert owner.carrier is not None
    with pytest.raises(InvalidStatus):
        async with connect(socket_url, subprotocols=["eip.v1"], additional_headers=auth):
            pytest.fail("Duplicate device connection replaced its live owner")
    current = await service.client.get(path)
    assert current.json()["environment"]["client_connection"]["state"] == "online"
    revoked = await service.client.post(f"{path}/revoke-credential", headers={"if-match": current.headers["etag"]})
    assert revoked.status_code == 200, revoked.text
    async with asyncio.timeout(12):
        await owner.carrier.wait_closed()
        while await worker.client_connections.presence(identity) is not None:
            await asyncio.sleep(0.02)
    with pytest.raises(InvalidStatus):
        async with connect(socket_url, subprotocols=["eip.v1"], additional_headers=auth):
            pytest.fail("Revoked credential opened another carrier")


async def check_long_client_command(execution, workspace):
    from a13n_harness.environment.commands import ArgvCommand, CommandLimits, CommandRequest
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.environment.retention import EnvironmentOutputPolicy

    processes = execution.operations.processes
    assert processes is not None
    started = await processes.start(
        CommandRequest(
            command=ArgvCommand(
                executable="sh", arguments=("-c", "echo once >> started; while [ ! -f finish ]; do sleep 0.1; done")
            ),
            cwd=str(workspace),
            output_policy=EnvironmentOutputPolicy(max_inline_bytes=128, max_output_bytes=4096, overflow="retain"),
        )
    )
    handle = started.process.handle
    try:
        with pytest.raises(EnvironmentError) as expired:
            await processes.wait(handle, condition="tree_cleaned", timeout_seconds=0.1)
        assert expired.value.code == "environment_timeout"
        assert (await processes.inspect(handle)).status.phase == "running"
    finally:
        (workspace / "finish").touch()
    assert (await processes.wait(handle, condition="tree_cleaned", timeout_seconds=5)).status.exit_code == 0
    assert (workspace / "started").read_text().splitlines() == ["once"]
    await processes.release(handle)

    limited = await processes.start(
        CommandRequest(
            command=ArgvCommand(executable="sleep", arguments=("30",)),
            cwd=str(workspace),
            limits=CommandLimits(wall_time_seconds=0.3),
            output_policy=EnvironmentOutputPolicy(max_inline_bytes=128, max_output_bytes=4096, overflow="retain"),
        )
    )
    expired = await processes.wait(limited.process.handle, condition="tree_cleaned", timeout_seconds=5)
    assert (expired.status.phase, expired.status.termination_reason) == ("timed_out", "timeout")
    await processes.release(limited.process.handle)


def following_tool_results(request):
    messages = request["messages"]
    last_response = max(i for i, message in enumerate(messages) if message["role"] == "assistant")
    return json.dumps(messages[last_response + 1 :])


async def check_interrupted_upload(files, workspace):
    from a13n_harness.environment.models import EnvironmentError

    async def interrupted():
        yield b"partial upload"
        raise OSError("upload interrupted")

    path = workspace / "incomplete"
    with pytest.raises(EnvironmentError) as failure:
        await files.write_bytes_stream(str(path), interrupted(), mode="create")
    assert failure.value.code == "environment_provider_failure"
    assert not path.exists()


async def check_lost_start_reply(execution, workspace, worker, monkeypatch):
    from a13n_harness.environment.commands import ArgvCommand, CommandRequest
    from a13n_harness.environment.models import EnvironmentError
    from a13n_harness.environment.retention import EnvironmentOutputPolicy

    original = worker.client_routing.call
    operations = []

    async def lose_reply(request):
        response = await original(request)
        if request.method == "process.start":
            operations.append((request.method, request.params["context"]["operation_id"]))
            raise EnvironmentError("Reply lost after dispatch", code="environment_unavailable")
        if request.method == "receipt.get":
            operations.append((request.method, request.params["operation_id"]))
        return response

    with monkeypatch.context() as changes:
        changes.setattr(worker.client_routing, "call", lose_reply)
        with pytest.raises(EnvironmentError) as failed:
            await execution.operations.processes.start(
                CommandRequest(
                    command=ArgvCommand(executable="sh", arguments=("-c", "echo once >> receipt-proof")),
                    cwd=str(workspace),
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=128, max_output_bytes=4096, overflow="retain"
                    ),
                )
            )
    assert failed.value.code == "environment_unknown_outcome"
    assert failed.value.details["receipt_stage"] in {"exec_confirmed", "completed"}
    start, lookup = operations
    assert start == ("process.start", lookup[1]) and lookup[0] == "receipt.get"
    async with asyncio.timeout(3):
        while not (workspace / "receipt-proof").exists():
            await asyncio.sleep(0.02)
    assert (workspace / "receipt-proof").read_text().splitlines() == ["once"]


async def check_stale_client_request(service, worker, workspace):
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from a13n_service.runs.environments.clients.routing import Failure

    (scope,) = service.runtime.client_sessions.scopes.values()
    request = scope.request.model_copy(
        update={
            "id": uuid4().hex,
            "method": "file.mkdir",
            "expires_at": datetime.now(UTC) + timedelta(seconds=5),
            "caller": scope.request.caller.model_copy(update={"worker_id": "old-owner"}),
            "params": {"context": {"operation_id": "op-stale"}, "path": {"path": str(workspace / "unauthorized")}},
        }
    )
    response = await worker.client_routing.call(request)
    assert isinstance(response.outcome, Failure) and response.outcome.pre_dispatch
    assert response.outcome.code == "environment_denied"
    assert not (workspace / "unauthorized").exists()


async def check_wrong_device(service, origin, identity):
    from websockets.asyncio.client import connect

    registered = await service.client.post(
        f"{service.api}/client-environments",
        json={"device_id": "expected-device", "name": "Other", "default_working_directory": "/work"},
    )
    body = registered.json()
    other = body["client"]["environment"]["id"]
    descriptor = service.runtime.client_connections.entries[identity].device.descriptor
    async with connect(
        origin.replace("http://", "ws://") + body["connection_path"],
        subprotocols=["eip.v1"],
        additional_headers={"authorization": f"Bearer {body['token']}"},
    ) as socket:
        request = json.loads(await socket.recv())
        assert request["params"]["expected_device_id"] == "expected-device"
        await socket.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "result": {
                        "server": {"name": "a13n-envd", "version": "0.0.0"},
                        "descriptor": descriptor.model_dump(mode="json"),
                    },
                }
            )
        )
        async with asyncio.timeout(3):
            await socket.wait_closed()
    assert await service.runtime.client_connections.presence(other) is None


async def check_screen_stream(service, logical, workspace, monkeypatch):
    """Supply a fixed screenshot at the native capture boundary. All transfer frames use the real daemon."""
    from a13n_envd_client.eip import v1 as eip
    from a13n_envd_client.file_transfer import EIPComputerObservationReader
    from a13n_harness.environment.models import EnvironmentError

    (scope,) = service.runtime.client_sessions.scopes.values()
    session = scope.session
    methods = (*session.descriptor.available_methods, "computer.observe", "computer.close_observation")
    content = b"immutable-test-image"
    path = workspace / "test-image"
    path.write_bytes(content)
    native = session.requester.request

    async def capture(method, params, *, max_response_bytes=None):
        if method.name == "computer.observe":
            opened = await native(
                eip.METHODS["file.open_reader"],
                eip.FileReaderOpenParams(
                    context=params.context,
                    path=eip.EIPPath(path=str(path)),
                ),
                max_response_bytes=max_response_bytes,
            )
            return eip.ComputerObserveResult.model_validate(
                {
                    "observation": {
                        "observation_id": "obs-test",
                        "target_id": "screen",
                        "width": 1,
                        "height": 1,
                        "mime_type": "image/jpeg",
                        "captured_at": "2026-08-21T00:00:00Z",
                    },
                    "reader": opened.reader,
                    "size_bytes": len(content),
                    "expires_at": opened.expires_at,
                }
            )
        if method.name == "computer.close_observation":
            return await native(eip.METHODS["file.close_reader"], params, max_response_bytes=max_response_bytes)
        return await native(method, params, max_response_bytes=max_response_bytes)

    async def claim(method, params, *, consume, max_response_bytes=None):
        return consume(await capture(method, params, max_response_bytes=max_response_bytes))

    with monkeypatch.context() as changes:
        changes.setattr(session, "_descriptor", session.descriptor.model_copy(update={"available_methods": methods}))
        changes.setattr(session.requester, "request", capture)
        changes.setattr(session.requester, "claim_transfer", claim)
        async with EIPComputerObservationReader(logical.requester, eip.EIPClient(logical.requester)) as reader:
            handle = reader.opened.reader.root
            selector = {"session_id": session.session_id, "handle": handle, "direction": "read"}
            for key, value in (("session_id", "other"), ("handle", "other"), ("direction", "write")):
                with pytest.raises(EnvironmentError):
                    await service.runtime.client_sessions.dispatch(
                        scope.request.model_copy(
                            update={
                                "method": "transfer.attach",
                                "params": selector | {key: value},
                            }
                        )
                    )
            with pytest.raises(EnvironmentError) as duplicate:
                await service.runtime.client_sessions.dispatch(
                    scope.request.model_copy(
                        update={
                            "method": "transfer.attach",
                            "params": selector,
                        }
                    )
                )
            assert duplicate.value.code == "environment_conflict"
            assert b"".join([chunk async for chunk in reader]) == content
            assert reader.opened.observation.observation_id == "obs-test"
        assert handle not in scope.transfers


async def check_cancelled_transfer_open(logical, workspace, service, monkeypatch):
    from a13n_envd_client.eip.v1 import EIPPath, FileWriteMode
    from a13n_envd_client.requester import RequestCoordinator
    from a13n_service.runs.environments.clients.worker import SessionTransport

    native = next(iter(service.runtime.client_sessions.scopes.values()))
    coordinator = logical.requester._device
    transport = coordinator._transport
    assert isinstance(transport, SessionTransport)
    original = RequestCoordinator._handle_control
    path = workspace / "cancelled-open"
    path.write_bytes(b"offered file")
    for writing in (False, True):
        delayed = asyncio.Queue()
        field = "writer" if writing else "reader"

        def delay_response(receiver, frame, *, delayed=delayed, field=field):
            if receiver is coordinator:
                body = json.loads(frame.payload).get("result", {})
                if field in body:
                    delayed.put_nowait((body[field], frame))
                    return
            original(receiver, frame)

        transfer = (
            logical.open_writer(EIPPath(path=str(path)), mode=FileWriteMode.REPLACE)
            if writing
            else logical.open_reader(EIPPath(path=str(path)))
        )
        with monkeypatch.context() as changes:
            changes.setattr(RequestCoordinator, "_handle_control", delay_response)
            entering = asyncio.create_task(transfer.__aenter__())
            handle, frame = await asyncio.wait_for(delayed.get(), 5)
            assert handle in native.transfers
            entering.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(entering, 2)
        original(coordinator, frame)
        async with asyncio.timeout(5):
            while handle in native.transfers or (logical.session_id, handle) in transport.streams.bodies:
                await asyncio.sleep(0.01)
        assert (await logical.readiness()).ready
        assert path.read_bytes() == b"offered file"


async def check_lost_transfer_open_reply(logical, workspace, service, monkeypatch):
    from a13n_envd_client import EIPMethodError
    from a13n_envd_client.eip.v1 import EIPPath, ErrorType, FileWriteMode
    from a13n_service.runs.environments.clients.routing import Response, Result, reply_channel
    from anyio import fail_after
    from redis.exceptions import RedisError

    (scope,) = service.runtime.client_sessions.scopes.values()
    assert scope.session.descriptor.limits.max_concurrent_file_transfers == 1
    path = EIPPath(path=str(workspace / "lost-open.txt"))
    target = workspace / "lost-open.txt"
    settings = service.runtime.settings
    redis = service.runtime.client_routing.redis
    publish = redis.publish
    dropped = asyncio.Queue()

    async def lose_open_result(channel, payload):
        if channel == reply_channel(scope.request.environment_id):
            response = Response.model_validate_json(payload)
            if isinstance(response.outcome, Result) and "writer" in response.outcome.value and dropped.empty():
                handle = response.outcome.value["writer"]
                transfer = scope.transfers[handle]
                assert not transfer.attached and transfer.claim_task is not None
                dropped.put_nowait((handle, transfer.claim_task))
                raise RedisError("Injected loss of the open reply")
        return await publish(channel, payload)

    with monkeypatch.context() as changes, fail_after(12):
        changes.setitem(
            settings.__dict__,
            "client_environments",
            settings.client_environments.model_copy(update={"request_seconds": 5.1}),
        )
        changes.setattr(redis, "publish", lose_open_result)
        with pytest.raises(EIPMethodError) as error:
            async with logical.open_writer(path, mode=FileWriteMode.CREATE):
                pytest.fail("Worker must not see the dropped open result")
        assert error.value.error.data.error_type is ErrorType.UNKNOWN_OUTCOME
        handle, expiry = dropped.get_nowait()
        await expiry
        assert handle not in scope.transfers
        assert not target.exists()

    async with logical.open_writer(path, mode=FileWriteMode.CREATE) as writer:
        await writer.write(b"reused the native slot")
        await writer.commit()
    assert target.read_bytes() == b"reused the native slot"
    assert (await logical.readiness()).ready


async def check_transfer_cancellation_and_timeout(files, workspace, service, monkeypatch):
    from a13n_harness.environment.models import EnvironmentError

    started = asyncio.Event()

    async def paused():
        yield b"partial"
        started.set()
        await asyncio.Future()

    path = workspace / "cancelled-stream"
    task = asyncio.create_task(files.write_bytes_stream(str(path), paused(), mode="create"))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not path.exists()

    settings = service.runtime.settings
    path = workspace / "expired-stream"

    async def slow():
        yield b"partial"
        await asyncio.sleep(0.3)
        yield b"too late"

    with monkeypatch.context() as changes:
        changes.setitem(
            settings.__dict__,
            "client_environments",
            settings.client_environments.model_copy(update={"transfer_seconds": 0.1}),
        )
        with pytest.raises(EnvironmentError):
            await files.write_bytes_stream(str(path), slow(), mode="create")
    assert not path.exists()
    async with asyncio.timeout(3):
        while [key async for key in service.runtime.redis.scan_iter(match="a13n:client-environment:*:transfer:*")]:
            await asyncio.sleep(0.02)
    # Neither cancellation nor transfer expiry should poison the shared Session.
    await files.write_text(str(workspace / "after-transfer-failure"), "still usable", mode="create")

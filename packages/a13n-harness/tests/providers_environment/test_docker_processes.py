"""Docker native process observation with real Unix socket framing."""

import asyncio
import itertools
import json
import socket
import struct
from threading import Event
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment._local_retention import LocalRetentionStore
from a13n_harness.providers.environment.docker import observation as docker_observation
from a13n_harness.providers.environment.docker.commands import DockerCommands
from a13n_harness.providers.environment.docker.configuration import DockerEnvironmentConfiguration
from a13n_harness.providers.environment.docker.observation import ByteBudget, ProcessObservation, StreamObservation
from a13n_harness.providers.environment.docker.processes import DockerProcesses
from a13n_harness.providers.environment.docker.runtime import DockerSDKEngine

pytestmark = pytest.mark.anyio
POLICY = EnvironmentOutputPolicy(max_inline_bytes=16, max_output_bytes=16, overflow="truncate")


@pytest.mark.parametrize("wire, retained", [(b"\x01\x00", b""), (struct.pack(">BxxxL", 1, 6) + b"abc", b"abc")])
async def test_docker_reports_incomplete_for_eof_inside_mux_frame(wire, retained):
    connection, peer = socket.socketpair()
    budget = ByteBudget(100)
    stdout = StreamObservation(100, budget)
    observation = ProcessObservation(connection, stdout, StreamObservation(100, budget), False)
    with peer:
        peer.sendall(wire)
    try:
        await asyncio.wait_for(observation.consume(), timeout=2)
        capture = stdout.read(0, POLICY).capture
        assert capture.inline == retained
        assert capture.observation_closed
        assert not capture.content_complete
    finally:
        await observation.close()


@pytest.fixture
async def docker_processes(monkeypatch, tmp_path):
    ids = itertools.count(1)
    tags = {}
    peers = {}
    inspect_error = False
    finished = set()

    def create(_container, argv, **kwargs):
        token = f"{next(ids):064x}"
        tags[token] = json.loads(argv[-1])["tag"]
        return {"Id": token}

    def inspect(token):
        if inspect_error:
            raise EnvironmentError("inspect carrier lost", code="environment_unavailable")
        return {
            "ContainerID": "container",
            "Running": token not in finished,
            "ExitCode": 0 if token in finished else None,
        }

    async def attach(_api, token):
        connection, peer = socket.socketpair()
        peers[token] = peer
        return connection

    api = SimpleNamespace(exec_create=create, exec_inspect=inspect)
    commands = DockerCommands(
        cast(DockerSDKEngine, SimpleNamespace(client=SimpleNamespace(api=api))),
        "container",
        DockerEnvironmentConfiguration(max_concurrent_processes=1),
    )
    cleanup = AsyncMock()
    monkeypatch.setattr(commands, "execute", cleanup)
    monkeypatch.setattr("a13n_harness.providers.environment.docker.processes.attach", attach)
    retention = LocalRetentionStore(
        root=tmp_path, execution_id="workspace", generation="container", max_spool_bytes=1024
    )
    processes = DockerProcesses(commands, "docker", retention)

    def fail_inspect():
        nonlocal inspect_error
        inspect_error = True

    try:
        yield SimpleNamespace(
            processes=processes, tags=tags, peers=peers, finished=finished, cleanup=cleanup, fail_inspect=fail_inspect
        )
    finally:
        for peer in peers.values():
            peer.close()
        await processes.close()


async def test_terminal_docker_observation_does_not_prevent_sequential_start(docker_processes):
    state = docker_processes
    spec = CommandRequest(command=ArgvCommand(executable="true"), output_policy=POLICY)
    first = await state.processes.start(spec)
    token = first.process.handle.identity.process_id
    state.finished.add(token)
    observation = state.processes.records[token]
    state.peers[token].sendall(struct.pack(">BxxxL", 1, 4) + b"data")
    state.peers[token].close()
    await asyncio.wait_for(observation.task, timeout=2)
    assert observation.connection.fileno() == -1
    second = await state.processes.start(spec)
    assert second.process.handle != first.process.handle
    result = await state.processes.read_output(first.process.handle, policy=POLICY)
    assert result.stdout.chunks[0].data == b"data"
    state.cleanup.assert_not_awaited()
    await state.processes.release(first.process.handle)
    assert token not in state.processes.records
    assert state.cleanup.await_args.args[0][-1] == state.tags[token]


async def test_concurrent_docker_start_preserves_pending_exec_result(docker_processes, monkeypatch):
    state = docker_processes
    spec = CommandRequest(command=ArgvCommand(executable="true"), output_policy=POLICY)
    waiting, proceed = asyncio.Event(), asyncio.Event()

    async def wait(handle, **kwargs):
        waiting.set()
        await proceed.wait()
        return await state.processes.inspect(handle)

    monkeypatch.setattr(state.processes, "wait", wait)
    async with asyncio.TaskGroup() as tasks:
        first = tasks.create_task(state.processes.exec(spec))
        try:
            await asyncio.wait_for(waiting.wait(), timeout=2)
            [token] = state.processes.records
            observation = state.processes.records[token]
            state.finished.add(token)
            state.peers[token].sendall(struct.pack(">BxxxL", 1, 4) + b"data")
            state.peers[token].close()
            await asyncio.wait_for(observation.task, timeout=2)
            second = await state.processes.start(spec)
            assert second.process.handle.identity.process_id != token
        finally:
            proceed.set()
    assert first.result().status.exit_code == 0
    assert first.result().output.stdout.inline == b"data"
    assert state.cleanup.await_args.args[0][-1] == state.tags[token]


@pytest.mark.parametrize("winsock", [False, True])
async def test_docker_close_unblocks_the_reader_before_joining(winsock, monkeypatch):
    started = asyncio.Event()
    reader_unblocked = Event()
    loop = asyncio.get_running_loop()

    def frames(connection, detached):
        loop.call_soon_threadsafe(started.set)
        if reader_unblocked.wait(timeout=3):
            raise OSError("connection closed")
        yield from ()

    monkeypatch.setattr(docker_observation, "frames", frames)
    close = AsyncMock()

    def shutdown(_):
        if winsock:
            reader_unblocked.set()

    def close_response():
        if winsock:
            assert record.task is not None and record.task.done()
        else:
            reader_unblocked.set()

    response = SimpleNamespace(close=Mock(side_effect=close_response))
    connection = SimpleNamespace(shutdown=shutdown, close=close, _response=response)
    monkeypatch.setattr(docker_observation, "_winsock", lambda _: connection if winsock else None)
    budget = ByteBudget(100)
    record = ProcessObservation(connection, StreamObservation(100, budget), StreamObservation(100, budget), True)
    record.task = asyncio.create_task(record.consume())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        await asyncio.wait_for(asyncio.gather(record.close(), record.close()), timeout=1)
    finally:
        reader_unblocked.set()
        await record.task
    assert record.stdout.closed and not record.stdout.complete
    assert not record.stdin_open
    close.assert_not_called()
    response.close.assert_called_once_with()


async def test_docker_waiting_winsock_reader_detaches_before_close(monkeypatch):
    connection, peer = socket.socketpair()
    monkeypatch.setattr(docker_observation, "_winsock", lambda _: connection)
    monkeypatch.setattr(docker_observation, "disconnect", lambda _: None)
    started = asyncio.Event()
    loop = asyncio.get_running_loop()
    select = docker_observation.select.select

    def observe_select(*args):
        loop.call_soon_threadsafe(started.set)
        return select(*args)

    monkeypatch.setattr(docker_observation, "select", SimpleNamespace(select=observe_select))
    budget = ByteBudget(100)
    record = ProcessObservation(connection, StreamObservation(100, budget), StreamObservation(100, budget), False)
    record.task = asyncio.create_task(record.consume())
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        await asyncio.wait_for(record.close(), timeout=2)
        assert connection.fileno() == -1 and record.stdout.closed and not record.stdout.complete
    finally:
        peer.close()
        await record.close()


async def test_docker_read_output_drains_available_data_without_waiting(docker_processes):
    state = docker_processes
    spec = CommandRequest(command=ArgvCommand(executable="head"), output_policy=POLICY)
    started = await state.processes.start(spec)
    handle = started.process.handle
    token = handle.identity.process_id
    state.peers[token].sendall(struct.pack(">BxxxL", 1, 4) + b"data")
    await asyncio.wait_for(state.processes.records[token].changed.wait(), timeout=2)
    result = await asyncio.wait_for(state.processes.read_output(handle, policy=POLICY, wait_seconds=10), 2)
    assert result.stdout.chunks[0].data == b"data"


async def test_docker_initial_inspect_failure_leaves_no_local_attachment(docker_processes):
    state = docker_processes
    state.fail_inspect()
    spec = CommandRequest(command=ArgvCommand(executable="sleep"), output_policy=POLICY)
    with pytest.raises(EnvironmentError) as caught:
        await state.processes.start(spec)
    assert caught.value.code == "environment_unknown_outcome"
    assert len(state.tags) == 1
    assert state.processes.records == {}
    state.cleanup.assert_not_awaited()

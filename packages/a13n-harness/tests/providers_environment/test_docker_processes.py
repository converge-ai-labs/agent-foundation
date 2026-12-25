"""Docker native process observation with real Unix socket framing."""

import asyncio
import itertools
import json
import socket
import struct
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment._local_retention import LocalRetentionStore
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
    state.peers[token].close()
    await asyncio.wait_for(observation.task, timeout=2)
    second = await state.processes.start(spec)
    assert second.process.handle != first.process.handle
    assert token not in state.processes.records
    assert state.cleanup.await_args.args[0][-1] == state.tags[token]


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

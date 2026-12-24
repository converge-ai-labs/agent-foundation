"""Cancellation crosses the EIP command adapter without changing its meaning."""

import asyncio
from types import SimpleNamespace

import pytest
from a13n_envd_client.eip import v1 as eip
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.process_recovery import process_checkpoint
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment.eip.processes import EIPProcessOperations, EIPShellOperations


@pytest.mark.anyio
@pytest.mark.parametrize("background", [False, True])
async def test_command_adapters_preserve_cancellation(background):
    checkpoints = []

    async def checkpoint(state):
        checkpoints.append(state)

    async def cancelled(params):
        assert len(checkpoints) == int(background)
        if background:
            assert checkpoints[0].start_operation_id == params.context.operation_id
            assert checkpoints[0].identity is None
        raise asyncio.CancelledError

    client = SimpleNamespace(shell_exec=cancelled, process_start=cancelled)
    descriptor = SimpleNamespace(device_id="dev-test", session_id="session-test", generation=1)
    conversions = SimpleNamespace(
        _session=SimpleNamespace(client=client, descriptor=descriptor),
        _files=SimpleNamespace(
            _windows=False, working_directory="/work", to_eip_path=lambda path: eip.EIPPath(path=path)
        ),
        _environment={},
        _windows=False,
    )
    request = CommandRequest(
        command=ArgvCommand(executable="example"),
        output_policy=EnvironmentOutputPolicy(max_inline_bytes=16, max_output_bytes=32, overflow="retain"),
    )
    with process_checkpoint(checkpoint), pytest.raises(asyncio.CancelledError):
        if background:
            await EIPProcessOperations(conversions).start(request)
        else:
            await EIPShellOperations(conversions).exec(request)

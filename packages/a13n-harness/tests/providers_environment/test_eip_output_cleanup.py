"""Deferred cleanup tolerates retired output, but preserves uncertain failures."""

import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_envd_client import EIPSession
from a13n_envd_client.eip import v1 as eip
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment.eip.files import EIPFileOperator
from a13n_harness.providers.environment.eip.output import EIPOutputRegistry
from a13n_harness.providers.environment.eip.processes import EIPProcessOperations, _ProcessConversions


@pytest.mark.anyio
async def test_pending_cleanup_settles_absence_and_keeps_unavailable_output(monkeypatch):
    registry = EIPOutputRegistry(
        session=Mock(spec=EIPSession), environment_id="env-one", execution_id="exec-one", generation="generation-one"
    )
    # Wire references are opaque strings; cleanup must not reconstruct a producer.
    missing = eip.OutputReference("out-missing")
    uncertain = eip.OutputReference("out-uncertain")
    registry.defer_cleanup(missing)
    registry.defer_cleanup(uncertain)
    attempts = []

    async def release(reference):
        attempts.append(reference)
        raise EnvironmentError(
            "fixture", code="environment_not_found" if reference == missing else "environment_unavailable"
        )

    monkeypatch.setattr(registry, "release_raw", release)
    with pytest.raises(EnvironmentError) as error:
        await registry.cleanup_pending()
    assert error.value.code == "environment_unavailable"
    assert set(attempts) == {missing, uncertain}
    attempts.clear()
    with pytest.raises(EnvironmentError):
        await registry.cleanup_pending()
    assert attempts == [uncertain]


@pytest.mark.anyio
@pytest.mark.parametrize("release", [False, True])
async def test_output_operations_preserve_cancellation(release):
    async def cancelled(*args, **kwargs):
        raise asyncio.CancelledError

    session = SimpleNamespace(read_output_page=cancelled, client=SimpleNamespace(output_release=cancelled))
    registry = EIPOutputRegistry(
        session=cast(EIPSession, session),
        environment_id="env-one",
        execution_id="exec-one",
        generation="generation-one",
    )
    policy = EnvironmentOutputPolicy(max_inline_bytes=16, max_output_bytes=32, overflow="retain")
    capture = registry.capture(
        eip.OutputInfo(
            reference=eip.OutputReference("out-one"),
            producer_complete=True,
            content_complete=True,
            produced_bytes=20,
            retained_bytes=20,
        ),
        policy=policy,
    )
    assert capture.reference is not None
    with pytest.raises(asyncio.CancelledError):
        if release:
            await registry.release(reference=capture.reference)
        else:
            await registry.read(capture.reference, policy=policy)


@pytest.mark.anyio
async def test_process_offset_poll_does_not_allocate_unused_eip_cursors():
    output = eip.OutputInfo(
        reference=eip.OutputReference("out-live"),
        producer_complete=False,
        content_complete=False,
        produced_bytes=0,
        retained_bytes=0,
    )

    async def read_page(*args, **kwargs):
        return SimpleNamespace(output=output, start_offset=0, data=b"")

    registry = EIPOutputRegistry(
        session=cast(EIPSession, SimpleNamespace(read_output_page=read_page)),
        environment_id="env-one",
        execution_id="exec-one",
        generation="generation-one",
    )
    policy = EnvironmentOutputPolicy(max_inline_bytes=16, max_output_bytes=32, overflow="retain")
    capture = registry.capture(output, policy=policy)
    processes = EIPProcessOperations(cast(_ProcessConversions, SimpleNamespace(_outputs=registry)))
    for _ in range(10):
        page = await processes._read_stream(capture, cursor=None, start_offset=0, wait_seconds=0, policy=policy)
        assert page.next_cursor is None
    assert not registry._cursors
    assert capture.reference is not None
    assert (await registry.read(capture.reference, policy=policy)).next_cursor is not None


@pytest.mark.anyio
async def test_process_release_defers_pending_tree_and_retries_output_only(monkeypatch):
    identity = {"device_id": "device-one", "session_id": "session-one", "generation": 1}
    pending = eip.ProcessInfo.model_validate(
        {
            "handle": "process-native",
            **identity,
            "status": {"phase": "exited", "cleanup": "pending", "exit_code": 0},
            "stdin_open": False,
            "output": {
                stream: {
                    "reference": f"out-{stream}",
                    "producer_complete": True,
                    "content_complete": True,
                    "produced_bytes": 0,
                    "retained_bytes": 0,
                }
                for stream in ("stdout", "stderr")
            },
        }
    )
    cleaned = pending.model_copy(
        update={"status": pending.status.model_copy(update={"cleanup": eip.CleanupOutcome.COMPLETE})}
    )
    receipt = eip.OperationReceipt.model_validate(
        {
            **identity,
            "operation_id": "op-release",
            "method": "process.release",
            "request_digest": "a" * 64,
            "observed_at": "2026-01-01T00:00:00Z",
            "stage": "completed",
            "outcome": "succeeded",
        }
    )
    client = SimpleNamespace(
        process_inspect=AsyncMock(side_effect=[SimpleNamespace(process=pending), SimpleNamespace(process=cleaned)]),
        process_release=AsyncMock(return_value=eip.ProcessReleaseResult(released=True, receipt=receipt)),
    )
    session = SimpleNamespace(
        client=client, descriptor=SimpleNamespace(**identity), prepare_cleanup=AsyncMock(return_value=True)
    )
    registry = EIPOutputRegistry(
        session=cast(EIPSession, session), environment_id="env", execution_id="exec-one", generation="gen-one"
    )
    conversions = _ProcessConversions(
        session=cast(EIPSession, session),
        files=Mock(spec=EIPFileOperator),
        outputs=registry,
        provider_type="envd",
        environment_id="env",
        execution_id="exec-one",
        generation="gen-one",
    )
    processes = EIPProcessOperations(conversions)
    handle = conversions.register(
        pending, EnvironmentOutputPolicy(max_inline_bytes=16, max_output_bytes=32, overflow="retain")
    ).handle
    release_raw = AsyncMock(
        side_effect=[
            None,
            EnvironmentError("lost", code="environment_unavailable"),
            EnvironmentError("gone", code="environment_not_found"),
        ]
    )
    monkeypatch.setattr(registry, "release_raw", release_raw)

    await processes.release(handle)
    client.process_release.assert_not_awaited()
    with pytest.raises(EnvironmentError) as error:
        await processes.release(handle)
    assert error.value.code == "environment_unavailable"
    assert (await processes.release(handle)).operation_id == "op-release"
    assert client.process_inspect.await_count == 2
    client.process_release.assert_awaited_once()
    assert [call.args[0].root for call in release_raw.await_args_list] == ["out-stdout", "out-stderr", "out-stderr"]

import asyncio
import gc
import os
import sys
from pathlib import Path
from weakref import ref

import pytest
from a13n_harness_ui import app as app_module
from a13n_harness_ui.local_lock import local_lock
from a13n_harness_ui.storage import ownership
from a13n_harness_ui.storage.checkpoint_lock import checkpoint_lock
from a13n_harness_ui.storage.lock_cleanup import LockCleanup
from a13n_harness_ui.storage.ownership import OwnershipLocks
from anyio import Event, create_task_group, fail_after, open_process, sleep, sleep_forever, wait_all_tasks_blocked
from filelock import FileLock

from .test_app import _settings, _write_configuration


def age(path: Path) -> None:
    os.utime(path, (1, 1))


def test_checkpoint_lock_can_be_recreated_across_event_loops(tmp_path):
    data_root = tmp_path / "data"

    async def contend():
        # Hold both a waiter and owner strongly until the handoff completes.
        lock = local_lock(data_root, "thread")
        done = Event()

        async def wait():
            async with checkpoint_lock(data_root, "thread"):
                done.set()

        with fail_after(5):
            async with create_task_group() as tasks:
                async with checkpoint_lock(data_root, "thread"):
                    tasks.start_soon(wait)
                    await wait_all_tasks_blocked()
                    assert not done.is_set()
                await done.wait()
        return ref(lock), ref(asyncio.get_running_loop())

    for _ in range(2):
        lock_ref, loop_ref = asyncio.run(contend())
        gc.collect()
        assert lock_ref() is None
        assert loop_ref() is None
    assert not data_root.exists()


@pytest.mark.anyio
async def test_release_and_crash_leave_no_stale_ownership_after_maintenance(tmp_path):
    root = tmp_path / "execution-locks"
    owner, contender = OwnershipLocks(root), OwnershipLocks(root)
    cleanup = LockCleanup(tmp_path)
    assert await owner.acquire("released")
    (released,) = root.iterdir()
    assert not await contender.acquire("released")
    await owner.release("released")
    assert await contender.acquire("released")
    await contender.release("released")
    # Graceful release can itself remove the lock file on Windows.
    if released.exists():
        age(released)
    await cleanup.prune()
    assert not list(root.iterdir())

    # Import the production lock without pulling SQLAlchemy, migrations, and
    # Harness into a child that only holds a file lock until it crashes.
    script = """
import asyncio, os, sys
from pathlib import Path
from runpy import run_path
OwnershipLocks = run_path(sys.argv[1])["OwnershipLocks"]
async def main():
    owner = OwnershipLocks(Path(sys.argv[2]))
    assert await owner.acquire('crashed')
    print('ready', flush=True)
    sys.stdin.buffer.read()
    os._exit(137)
asyncio.run(main())
"""
    async with await open_process([sys.executable, "-c", script, ownership.__file__, str(root)], stderr=None) as child:
        assert child.stdin is not None and child.stdout is not None
        try:
            with fail_after(10):
                assert (await child.stdout.receive()).rstrip(b"\r\n") == b"ready"
            (crashed,) = root.iterdir()
            assert not await contender.acquire("crashed")
            age(crashed)
            await cleanup.prune()
            assert crashed.is_file()
        finally:
            # On Windows the venv launcher can exit before the interpreter it
            # launched. Make the actual owner exit without running its cleanup.
            await child.stdin.aclose()
            with fail_after(10):
                async for _ in child.stdout:
                    pass
                exit_code = await child.wait()
    assert exit_code == 137
    # Establish expiry independently of the previous owner's open handle and clock.
    age(crashed)
    await cleanup.prune()
    assert not list(root.iterdir())
    assert await contender.acquire("crashed")
    await contender.release("crashed")
    await cleanup.close()


@pytest.mark.anyio
async def test_upgrade_sweep_is_bounded_resumable_and_skips_open_or_fresh_locks(tmp_path):
    threads = tmp_path / "thread-file-locks"
    nested = threads / "thread"
    nested.mkdir(parents=True)
    paths = [nested / f"{n}.lock" for n in range(9)]
    for path in paths:
        path.touch()
        age(path)
    legacy = tmp_path / "tool-execution-files/checkpoint-locks"
    legacy.mkdir(parents=True)
    held, fresh = legacy / "held.lock", legacy / "fresh.lock"
    fresh.touch()
    cleanup = LockCleanup(tmp_path)
    try:
        with FileLock(held, timeout=0):
            age(held)
            for _ in range(4):
                before = len(list(nested.glob("*.lock")))
                assert await cleanup.prune(limit=3) <= 3
                after = len(list(nested.glob("*.lock")))
                assert before - after <= 3
            assert not threads.exists()
            assert held.is_file() and fresh.is_file()
        if held.exists():
            age(held)
        age(fresh)
        for _ in range(3):
            await cleanup.prune(limit=3)
        assert not legacy.exists()
        assert await cleanup.prune(limit=3) == 0
    finally:
        await cleanup.close()


@pytest.mark.anyio
@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("fail_drain", [False, True], ids=["complete", "batch-error"])
async def test_app_drains_lock_backlog_before_hourly_sleep(tmp_path, monkeypatch, caplog, fail_drain):
    settings = _settings(tmp_path / "state")
    locks = settings.storage.data_root / "execution-locks"
    locks.mkdir(parents=True)
    fresh = [locks / f"fresh-{index}.lock" for index in range(4)]
    stale = locks / "stale.lock"
    for path in [*fresh, stale]:
        path.touch()
    age(stale)
    held = locks / "held.lock"
    hourly = Event()
    delays = []
    prune = LockCleanup.prune

    async def small_batch(self):
        if fail_drain and delays:
            raise OSError("Could not scan the next batch")
        return await prune(self, limit=2)

    async def observe_sleep(delay):
        if delay in {1.0, 3600}:
            delays.append(delay)
            if delay == 3600:
                hourly.set()
                await sleep_forever()
            await sleep(0)
        else:
            await sleep(delay)

    monkeypatch.setattr(LockCleanup, "prune", small_batch)
    monkeypatch.setattr(app_module, "sleep", observe_sleep)
    with FileLock(held, timeout=0), fail_after(5):
        age(held)
        async with app_module.open_harness_ui_app(settings, configuration_path=_write_configuration(tmp_path)) as app:
            await hourly.wait()
            assert all(path.is_file() for path in [*fresh, held])
            assert app._store.locks.has_backlog is fail_drain
            assert delays == ([1.0, 3600] if fail_drain else [1.0, 1.0, 1.0, 3600])
            if not fail_drain:
                assert not stale.exists()
        assert not app._store.locks.has_backlog
    warnings = [record for record in caplog.records if record.message == "Storage pruning failed"]
    assert [record.kind for record in warnings] == (["locks"] if fail_drain else [])

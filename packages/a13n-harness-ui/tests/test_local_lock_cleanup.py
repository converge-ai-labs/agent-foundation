import asyncio
import gc
import os
import sys
from pathlib import Path
from weakref import ref

import pytest
from a13n_harness_ui.local_lock import local_lock
from a13n_harness_ui.storage.checkpoint_lock import checkpoint_lock
from a13n_harness_ui.storage.lock_cleanup import LockCleanup
from a13n_harness_ui.storage.ownership import OwnershipLocks
from anyio import Event, create_task_group, fail_after, open_process, wait_all_tasks_blocked
from filelock import FileLock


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
    cleanup = LockCleanup(tmp_path, grace_seconds=0)
    assert await owner.acquire("released")
    assert not await contender.acquire("released")
    await owner.release("released")
    assert await contender.acquire("released")
    await contender.release("released")
    await cleanup.prune()
    assert not list(root.iterdir())

    script = """
import asyncio, sys
from pathlib import Path
from a13n_harness_ui.storage.ownership import OwnershipLocks
async def main():
    owner = OwnershipLocks(Path(sys.argv[1]))
    assert await owner.acquire('crashed')
    print('ready', flush=True)
    sys.stdin.readline()
asyncio.run(main())
"""
    async with await open_process([sys.executable, "-c", script, str(root)]) as child:
        try:
            assert child.stdout is not None
            with fail_after(10):
                assert await child.stdout.receive() == b"ready\n"
            assert not await contender.acquire("crashed")
            await cleanup.prune()
            assert len(list(root.iterdir())) == 1
        finally:
            child.kill()
            await child.wait()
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

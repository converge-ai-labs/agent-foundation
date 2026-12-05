"""The warm interpreter must not keep a request's process state or hang after timeout."""

import json
import os
import sys

import pytest

from ._guest_worker import run_guest_helper

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Warm guest helpers use POSIX fork")


def _argv(source, *args):
    return [sys.executable, "-I", "-c", source, *args]


@pytest.mark.anyio
async def test_warm_guest_worker_isolates_process_state(tmp_path, monkeypatch):
    monkeypatch.delenv("A13N_GUEST_TEST", raising=False)
    (tmp_path / "temporary_guest_module.py").write_text("value = 42\n")
    read = _argv(
        "import json,os,sys; print(json.dumps([os.getcwd(), os.getenv('A13N_GUEST_TEST'), "
        "os.umask(0o77), 'temporary_guest_module' in sys.modules]))"
    )
    before = json.loads(await run_guest_helper(read, 5, umask=0o27))
    await run_guest_helper(
        _argv(
            "import os,sys; os.chdir(sys.argv[1]); sys.path.insert(0, os.getcwd()); "
            "import temporary_guest_module; os.environ['A13N_GUEST_TEST'] = 'changed'; os.umask(0o77)",
            str(tmp_path),
        ),
        5,
        umask=0o27,
    )
    after = json.loads(await run_guest_helper(read, 5, umask=0o27))
    assert before == after == [os.getcwd(), None, 0o27, False]


@pytest.mark.anyio
async def test_warm_guest_worker_recovers_after_timed_out_child(tmp_path):
    worker = _argv("import os; print(os.getppid())")
    before = await run_guest_helper(worker, 5)
    pid_file = tmp_path / "child.pid"
    with pytest.raises(TimeoutError):
        await run_guest_helper(
            _argv("import os,sys,time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)", str(pid_file)),
            0.5,
        )
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)
    after = await run_guest_helper(worker, 5)
    assert before.strip().isdigit() and after.strip().isdigit() and before != after

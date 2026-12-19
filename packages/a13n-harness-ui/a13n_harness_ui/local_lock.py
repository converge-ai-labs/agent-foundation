"""Short-lived keyed locks shared by stores on the same event loop."""

from asyncio import AbstractEventLoop, get_running_loop
from pathlib import Path
from threading import Lock as ThreadLock
from weakref import WeakKeyDictionary, WeakValueDictionary

from anyio import Lock

_registry: WeakKeyDictionary[AbstractEventLoop, WeakValueDictionary[tuple[Path, str], Lock]] = WeakKeyDictionary()
_registry_lock = ThreadLock()


def local_lock(root: Path, identity: str) -> Lock:
    loop = get_running_loop()
    key = (root.absolute(), identity)
    with _registry_lock:
        locks = _registry.get(loop)
        if locks is None:
            locks = WeakValueDictionary()
            _registry[loop] = locks
        lock = locks.get(key)
        if lock is None:
            lock = Lock()
            locks[key] = lock
        return lock

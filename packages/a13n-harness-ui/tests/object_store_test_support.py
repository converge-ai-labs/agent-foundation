import errno
import sys
from pathlib import Path


def unlink_permission_error(path: Path, message: str, winerror: int | None) -> PermissionError:
    if winerror is None:
        return PermissionError(errno.EACCES, message, str(path))
    if sys.platform == "win32":
        return PermissionError(errno.EACCES, message, str(path), winerror)
    # The exception constructor ignores its winerror argument on POSIX.
    error = PermissionError(errno.EACCES, message, str(path))
    error.winerror = winerror
    return error

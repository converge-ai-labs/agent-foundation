"""Name validation shared by Harness mounts and their Host schemas."""

import re

MOUNT_NAME_PATTERN = r"^[a-z0-9](?:[a-z0-9._-]{0,61}[a-z0-9])?$"
_MOUNT_NAME = re.compile(MOUNT_NAME_PATTERN)


def valid_mount_name(value: str) -> bool:
    return _MOUNT_NAME.fullmatch(value) is not None

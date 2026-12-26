"""Profile-only access to fixed cloud identity endpoints and operator-projected tokens."""

import asyncio
import os
import re
import stat
from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from typing import Any

from a13n_service.providers.secret_stores._http import bearer, check, object_json, request
from a13n_service.providers.secret_stores.definition import BackendContext, SecretStoreError


class Metadata(Enum):
    AWS_ECS = ("169.254.170.2", r"/v2/credentials/[A-Za-z0-9._-]{1,128}")
    AWS_EKS = ("169.254.170.23", r"/v1/credentials")
    AWS_EKS_IPV6 = ("fd00:ec2::23", r"/v1/credentials")
    GCP = ("169.254.169.254", r"/computeMetadata/v1/instance/service-accounts/default/token")
    AZURE = ("169.254.169.254", r"/metadata/identity/oauth2/token")


async def metadata(
    context: BackendContext,
    endpoint: Metadata,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    if context.profile_scope is None:
        raise SecretStoreError("secret_access_denied")
    ip, allowed_path = endpoint.value
    if not re.fullmatch(allowed_path, path) or any(part in {".", ".."} for part in path.split("/")):
        raise SecretStoreError("secret_store_endpoint_denied")
    origin = "http://" + (f"[{ip}]" if ":" in ip else ip)
    response = await request(context, origin, "GET", path, headers=headers, params=params, metadata_ip=ip)
    check(response)
    return object_json(response.content)


def _read(path: Path) -> str:
    if not path.is_absolute():
        raise ValueError("Expected an absolute token file path")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Expected a projected token file")
        return stream.read(16 * 1024 + 1).decode("ascii").strip()


async def read_token_file(path: str) -> str:
    try:
        return bearer(await asyncio.to_thread(_read, Path(path)))
    except (OSError, ValueError, SecretStoreError):
        raise SecretStoreError("secret_access_denied") from None

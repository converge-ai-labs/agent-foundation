"""Native prefix and container boundaries for shared operator authentication."""

import re
from collections.abc import Mapping
from uuid import UUID

from a13n_service.providers.secret_stores.definition import BackendContext, SecretStoreError

_GCP = re.compile(r"[A-Za-z0-9_-]{1,255}")
_AZURE = re.compile(r"[A-Za-z0-9-]{1,127}")
_WORKSPACE = re.compile(r"ws_[0-9a-f]{20,32}")


def flat_name(value: str, *, azure: bool = False) -> str:
    if not (_AZURE if azure else _GCP).fullmatch(value):
        raise SecretStoreError("secret_format_invalid")
    return value


def flat_scope(
    template: str | None, bindings: Mapping[str, str], workspace_id: str | None, *, azure: bool = False
) -> str | None:
    if template is not None:
        _, marker, suffix = template.partition("{workspace_id}")
        delimiters = "-" if azure else "-_"
        if not marker or marker in suffix or (suffix and suffix[0] not in delimiters):
            raise SecretStoreError("secret_format_invalid")
        if workspace_id is not None and not _WORKSPACE.fullmatch(workspace_id):
            return None
        identity = workspace_id or ("ws_" + "0" * 32)
        return flat_name(template.replace(marker, identity.replace("_", "-") if azure else identity), azure=azure)
    if workspace_id is not None:
        return bindings.get(workspace_id)
    # Each prefix includes a separator; e.g., `prod` cannot share a profile with `prod-west`.
    scopes = {flat_name(scope.lower() if azure else scope, azure=azure) for scope in bindings.values()}
    if (
        not scopes
        or len(scopes) != len(bindings)
        or any(scope[:index] in scopes for scope in scopes for index, char in enumerate(scope) if char == "-")
    ):
        raise SecretStoreError("secret_format_invalid")
    return next(iter(bindings.values()))


def scoped_flat(key: str, prefix: str | None, scope: str | None, *, azure: bool = False) -> str:
    return flat_name("-".join(part for part in (prefix, scope, key) if part is not None), azure=azure)


def canonical_uuid(value: str) -> str:
    try:
        if str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise SecretStoreError("secret_format_invalid")


def container_scope(
    template: str | None, bindings: Mapping[str, str], workspace_id: str | None, native_id: re.Pattern[str]
) -> str | None:
    if workspace_id is not None:
        return bindings.get(workspace_id)
    if template is not None or not bindings or any(not native_id.fullmatch(scope) for scope in bindings.values()):
        raise SecretStoreError("secret_format_invalid")
    return next(iter(bindings.values()))


def scope_container(value: str | None, context: BackendContext) -> str:
    scope = context.profile_scope
    if scope is not None and value is None:
        return scope
    if scope is None and value is not None:
        return value
    raise SecretStoreError("secret_format_invalid")

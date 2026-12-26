"""Typed runtime dependency for routes that use the external secret resolver."""

from typing import Annotated, Protocol

from fastapi import Depends

from a13n_service.resources.requests import current_runtime
from a13n_service.resources.runtime import Runtime
from a13n_service.resources.secret_stores.backends import SecretStores
from a13n_service.resources.secret_stores.resolver import SecretResolver


class SecretRuntime(Runtime, Protocol):
    @property
    def secret_stores(self) -> SecretStores: ...

    @property
    def secret_resolver(self) -> SecretResolver: ...


CurrentSecretRuntime = Annotated[SecretRuntime, Depends(current_runtime)]

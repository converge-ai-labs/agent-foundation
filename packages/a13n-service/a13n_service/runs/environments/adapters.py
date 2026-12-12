"""Detached Host inputs for explicit management and fixed-target execution."""

from collections.abc import Mapping
from dataclasses import dataclass, field

import anyio
from a13n_harness import RunConfiguration
from a13n_harness.environment.execution import EnvironmentConnector, EnvironmentExecution
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.environment.session_recovery import EnvdSessionBorrower
from a13n_harness.providers.environment.daytona.shared import DaytonaConnectionConfiguration
from a13n_harness.providers.environment.docker.shared import DockerConnectionConfiguration
from a13n_harness.providers.environment.e2b.configuration import E2BConnectionConfiguration
from a13n_harness.providers.environment.kubernetes.configuration import KubernetesConnectionConfiguration
from a13n_harness.providers.environment.modal.shared import ModalConnectionConfiguration, ModalCredential, ModalRuntime
from a13n_harness.providers.environment.sprites.shared import SpritesConnectionConfiguration
from a13n_harness.providers.environment.vercel.shared import VercelConnectionConfiguration
from a13n_logging import exception_details, get_logger
from pydantic import JsonValue, SecretStr
from sqlalchemy import ColumnElement, select

from a13n_service.infra.crypto import Envelope, KeyRing, SecretLocation
from a13n_service.providers import envd
from a13n_service.providers.environment.cloudflare import Account as CloudflareAccount
from a13n_service.providers.environment.management import EnvironmentProvider
from a13n_service.providers.environment.websocket import WebSocketBootstrap
from a13n_service.providers.registry import Registry
from a13n_service.resources.providers.service import ResolvedProvider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.environments import bootstrap
from a13n_service.runs.environments.schemas import Handle
from a13n_service.runs.environments.tables import EnvironmentRow
from a13n_service.runs.runtime import Runtime

logger = get_logger(__name__)
_CLOSE_SECONDS = 10


def registered_provider(registry: Registry) -> ColumnElement[bool]:
    return (
        select(EnvironmentProviderRow.id)
        .where(
            EnvironmentProviderRow.id == EnvironmentRow.provider_id,
            EnvironmentProviderRow.type.in_(tuple(registry.environments)),
        )
        .exists()
    )


@dataclass(frozen=True, slots=True)
class ExternalAccount:
    """An external target's endpoint, the device it must reach and its token, sealed for the row that stores it."""

    endpoint: str
    device_id: str
    token: Envelope = field(repr=False)
    location: SecretLocation = field(repr=False)

    def reveal_token(self, keys: KeyRing) -> str:
        return keys.reveal(self.token, self.location).decode()


@dataclass(frozen=True, slots=True)
class Target:
    """What building an adapter for one instance needs, detached from the database: the provider account of a
    managed instance, or an external target's own."""

    environment_id: str
    account: ResolvedProvider | ExternalAccount = field(repr=False)
    recipe: Mapping[str, JsonValue]
    state: EnvironmentState | None
    websocket: WebSocketBootstrap | None = field(default=None, repr=False)
    bootstrap: SecretStr | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        # Old persisted handles omitted the then-fixed image, even for interrupted creates.
        # Resolve that stored meaning once for both management and execution; new handles pin defaults.
        if isinstance(self.account, ResolvedProvider) and self.account.type == "docker" and "image" not in self.recipe:
            object.__setattr__(
                self, "recipe", {**self.recipe, "image": "ghcr.io/converge-ai-labs/a13n-docker-environment:dev"}
            )


def managed_target(keys: KeyRing, environment: EnvironmentRow, account: ResolvedProvider, handle: Handle) -> Target:
    """Detach a managed instance's frozen inputs and private bootstrap after the caller authorizes access."""
    return Target(environment.id, account, handle.recipe, handle.state, bootstrap=bootstrap.restore(keys, environment))


async def open_provider(runtime: Runtime, target: Target) -> EnvironmentProvider:
    """Acquire account management clients after leaving the database transaction."""
    account = target.account
    if isinstance(account, ExternalAccount):
        raise ValueError("External targets have no Service management authority")
    await runtime.registry.check_environment_endpoint(account.type, account.config, runtime.endpoint_policy)
    definition = runtime.registry.get("environment", account.type)
    connection = definition.configuration_model.model_validate(account.config)
    if isinstance(
        connection,
        (
            CloudflareAccount,
            DockerConnectionConfiguration,
            E2BConnectionConfiguration,
            KubernetesConnectionConfiguration,
            DaytonaConnectionConfiguration,
            ModalConnectionConfiguration,
            VercelConnectionConfiguration,
            SpritesConnectionConfiguration,
        ),
    ):
        connection._endpoint_policy = runtime.endpoint_policy
    if isinstance(connection, KubernetesConnectionConfiguration):
        connection._bootstrap = target.bootstrap
    borrowed = _modal_runtime(runtime, account, connection)
    provider = await definition.open_provider(
        configuration=connection,
        credential=account.reveal_credential(runtime.keys) if borrowed is None else None,
        runtime=borrowed,
    )
    if target.websocket is not None:
        provider.configure_websocket(target.websocket)
    return provider


async def execution_connector(
    runtime: Runtime,
    target: Target,
    *,
    configuration: RunConfiguration | None = None,
    session_recovery: EnvdSessionBorrower | None = None,
) -> EnvironmentConnector:
    """Check Host endpoint policy, then construct an inert connector to the published target."""
    policy = runtime.endpoint_policy.for_run(configuration or RunConfiguration())
    account = target.account
    if isinstance(account, ExternalAccount):
        return await envd.connect(
            account.endpoint,
            account.reveal_token(runtime.keys),
            environment_id=target.environment_id,
            device_id=account.device_id,
            policy=policy,
            session_recovery=session_recovery,
        )
    await runtime.registry.check_environment_endpoint(account.type, account.config, policy)
    definition = runtime.registry.get("environment", account.type)
    connection = definition.configuration_model.model_validate(account.config)
    if isinstance(
        connection,
        (
            CloudflareAccount,
            DockerConnectionConfiguration,
            E2BConnectionConfiguration,
            KubernetesConnectionConfiguration,
            DaytonaConnectionConfiguration,
            ModalConnectionConfiguration,
            VercelConnectionConfiguration,
            SpritesConnectionConfiguration,
        ),
    ):
        connection._endpoint_policy = policy
    if isinstance(connection, KubernetesConnectionConfiguration):
        connection._bootstrap = target.bootstrap
    borrowed = _modal_runtime(runtime, account, connection)
    return definition.execution.execution_connector(
        definition.execution_environment(dict(target.recipe)),
        configuration=connection,
        credential=account.reveal_credential(runtime.keys) if borrowed is None else None,
        runtime=borrowed,
        environment_id=target.environment_id,
        state=target.state,
        session_recovery=session_recovery,
    )


def _modal_runtime(runtime: Runtime, account: ResolvedProvider, connection: object) -> ModalRuntime | None:
    pool = getattr(runtime, "modal_transports", None)
    if not isinstance(connection, ModalConnectionConfiguration) or pool is None:
        return None
    return ModalRuntime(
        connection,
        ModalCredential.model_validate(account.reveal_credential(runtime.keys)),
        pool=pool,
        account=(account.id, account.version, credential_version(account)),
    )


async def close(resource: EnvironmentProvider | EnvironmentExecution) -> None:
    """Release owned local clients within the Host cleanup deadline."""
    with anyio.CancelScope(shield=True), anyio.move_on_after(_CLOSE_SECONDS):
        try:
            await resource.close()
        except Exception as error:
            logger.warning(
                "Environment resource close failed",
                extra={"error_type": type(error).__name__, "exception_details": exception_details(error)},
            )


def credential_version(provider: ResolvedProvider) -> str | None:
    """What changes whenever the provider's credential is written, and reveals nothing of it: its envelope's nonce."""
    return None if provider.credential is None else provider.credential.nonce


def provider_identity(registry: Registry, provider: ResolvedProvider) -> dict[str, JsonValue]:
    """The provider type and non-secret backend locator a managed instance's handle is meaningful in."""
    definition = registry.get("environment", provider.type)
    return {
        "type": provider.type,
        "backend": definition.backend_identity(definition.configuration_model.model_validate(provider.config)),
    }

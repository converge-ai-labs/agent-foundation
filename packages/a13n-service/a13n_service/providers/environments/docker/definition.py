import math

import httpx2
from a13n_harness.environment.errors import EnvironmentProviderError, EnvironmentProviderErrorCategory, provider_error
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.providers.environment.docker.errors import engine_errors
from a13n_harness.providers.environment.docker.provider import DOCKER as EXECUTION
from a13n_harness.providers.environment.docker.provider import DockerConnectionConfiguration, _runtime
from a13n_harness.providers.environment.docker.runtime import DockerProviderRuntime, DockerSDKEngine
from anyio import to_thread
from pydantic import BaseModel

from a13n_service.infra.errors import ServiceError
from a13n_service.providers.endpoints import configured_docker_host, engine_endpoint
from a13n_service.providers.environment._backend import ManagementBackend
from a13n_service.providers.environment._backend_factory import ManagementBackendFactory
from a13n_service.providers.environment.definition import management_definition
from a13n_service.providers.environment.probe import EnvironmentProbeContext, ProbeResult
from a13n_service.providers.environment.recipes.docker import DockerRecipe

from .management import DockerManagement


def _engine_unavailable() -> EnvironmentProviderError:
    return provider_error(EXECUTION.type, "provider_unavailable", EnvironmentProviderErrorCategory.UNAVAILABLE)


def _endpoint(configuration: DockerConnectionConfiguration) -> str | None:
    if (docker_host := configured_docker_host(configuration)) is not None:
        return engine_endpoint(docker_host)
    return None


async def _probe(context: EnvironmentProbeContext[DockerConnectionConfiguration, BaseModel]) -> ProbeResult:
    """Docker: the engine the account names answers a ping.

    A remote engine a tenant named is pinged through the Service's own client, whose policy checks every address
    it connects to and which leaves nothing behind when the probe times out. The operator's engine is pinged
    through the Docker client, whose own timeouts end its thread by the probe's deadline.
    """
    if context.endpoint is not None:
        try:
            async with context.open_http() as client:
                answer = await client.get(f"{context.endpoint}/_ping")
        except (httpx2.HTTPError, ServiceError):
            raise _engine_unavailable() from None
        if answer.status_code != 200:
            raise _engine_unavailable()
        return ProbeResult("succeeded")
    host, seconds = context.configuration.docker_host, math.ceil(context.timeout)

    def ping() -> bool:
        engine = DockerSDKEngine.connect(host, timeout_seconds=seconds)
        try:
            return engine.client.ping()
        finally:
            engine.client.close()

    with engine_errors():
        if not await to_thread.run_sync(ping, abandon_on_cancel=True):
            raise _engine_unavailable()
    return ProbeResult("succeeded")


def _construct_management(
    *,
    configuration: DockerRecipe,
    environment_id: str,
    state: EnvironmentState | None,
    runtime: DockerProviderRuntime | None,
    operation_id: str,
) -> ManagementBackend:
    del operation_id
    if not isinstance(configuration, DockerRecipe) or runtime is None:
        raise TypeError("Docker requires typed configuration and runtime")
    return DockerManagement(configuration, environment_id, state, runtime)


_factory = ManagementBackendFactory(
    key="docker", environment_model=DockerRecipe, management=_construct_management, runtime_factory=_runtime
)
DOCKER = management_definition(
    EXECUTION,
    environment_model=DockerRecipe,
    provider_factory=_factory.provider,
    supports_stop=True,
    supports_destroy=True,
    requires_keepalive=False,
    dialed_endpoint=_endpoint,
    probe=_probe,
    metrics_launch=lambda recipe: recipe.execution == "envd_http",
    managed_envd_owner_probe=DockerRecipe.has_managed_envd_owner_probe,
)

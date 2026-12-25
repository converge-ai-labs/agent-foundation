"""External envd targets: a daemon someone runs and registers by its HTTP(S) endpoint and token.

The Harness HTTP envd definition is their adapter, not a provider type anyone configures. Every dial first checks
the endpoint against the outbound policy. First contact reads the device identity the daemon states; every later
connection expects that identity, so an endpoint that now reaches another daemon is refused.
"""

from a13n_envd_client.eip import v1 as eip
from a13n_harness.environment.errors import EnvironmentProviderErrorCategory, provider_error
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.environment.session_recovery import EnvdSessionBorrower
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.environment.remote_envd.configuration import (
    HttpEnvdConnectionConfiguration,
    HttpEnvdCredential,
    RemoteEnvdStateData,
)
from a13n_harness.providers.environment.remote_envd.http import HTTP_ENVD, HttpEnvdProviderRuntime
from pydantic import BaseModel, SecretStr, ValidationError

from a13n_service.providers.endpoints import check_endpoint

TYPE = HTTP_ENVD.type


def _checked[M: BaseModel](value: str, model: type[M], field: str) -> M:
    try:
        return model.model_validate({field: value})
    except ValidationError as error:
        # The validator's own words, never the input, which can be the token.
        raise ValueError(error.errors(include_input=False, include_url=False)[0]["msg"]) from None


def normalized_endpoint(value: str) -> str:
    """The canonical origin of a daemon's endpoint: HTTPS, or plain HTTP to loopback only; no path or query."""
    return _checked(value, HttpEnvdConnectionConfiguration, "endpoint").endpoint


def checked_token(value: str) -> str:
    """A token the daemon's credential rules accept: bounded, without whitespace or control characters."""
    _checked(value, HttpEnvdCredential, "token")
    return value


async def verify(endpoint: str, token: str, policy: EndpointPolicy, *, device_id: str | None) -> str:
    """Verify identity and Session readiness on one connection, without granting probe egress."""
    await check_endpoint(TYPE, endpoint, policy)
    configuration = HttpEnvdConnectionConfiguration(endpoint=endpoint).with_endpoint_policy(policy)
    async with HttpEnvdProviderRuntime(configuration, HttpEnvdCredential(token=SecretStr(token))) as runtime:
        device = await runtime.acquire_device(expected_device_id=device_id)
        session_configuration = eip.SessionConfiguration()
        if device.descriptor.boundary.egress == eip.EgressMode.CONTROLLED:
            session_configuration = eip.SessionConfiguration(
                egress_mode=eip.EgressMode.CONTROLLED,
                egress=eip.EgressPolicy(destinations=eip.AllowlistDestinations(mode="allowlist")),
            )
        try:
            session = await device.open_session(
                configuration=session_configuration,
                required_methods=("environment.describe", "environment.readiness", "session.close"),
            )
        except Exception as error:
            raise provider_error(
                TYPE, "provider_session_failed", EnvironmentProviderErrorCategory.UNAVAILABLE
            ) from error
        try:
            await session.close()
        except Exception as error:
            raise provider_error(
                TYPE, "provider_session_close_failed", EnvironmentProviderErrorCategory.UNAVAILABLE
            ) from error
        return device.descriptor.device_id


async def connect(
    endpoint: str,
    token: str,
    *,
    environment_id: str,
    device_id: str,
    policy: EndpointPolicy,
    session_recovery: EnvdSessionBorrower | None = None,
) -> EnvironmentConnector:
    """A fresh, unentered adapter that expects `device_id`, refused as `provider_device_mismatch` by another
    device; it never creates or changes anything there."""
    await check_endpoint(TYPE, endpoint, policy)
    configuration = HttpEnvdConnectionConfiguration(endpoint=endpoint).with_endpoint_policy(policy)
    state = RemoteEnvdStateData(device_id=device_id).model_dump()
    return HTTP_ENVD.execution_connector(
        {},
        configuration=configuration,
        credential={"token": token},
        session_recovery=session_recovery,
        environment_id=environment_id,
        state=EnvironmentState(provider_key=TYPE, state_version="1", state=state),
    )

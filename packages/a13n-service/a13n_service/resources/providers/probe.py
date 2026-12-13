"""Non-billable provider probes: a resource test checks reachability and authentication, never paid work.

A definition without such a probe is reported as unsupported; billable verification goes through a run. An
environment probe only reads from the backend its account names: it creates, starts or changes nothing there, and
an endpoint the account names passes the outbound policy before it is dialed. A memory probe lists one page of a
namespace no memory uses.
"""

from collections.abc import Mapping

from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.providers.connector.contracts import ConnectorProviderError
from a13n_harness.providers.connector.definition import ConnectorProviderDefinition
from a13n_harness.providers.connector.http import ConnectorHttpClient
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.memory import MemoryProviderDefinition, MemoryStoreError
from a13n_harness.providers.model.definition import ModelProviderDefinition, ProviderOperationError
from anyio import fail_after
from pydantic import JsonValue

from a13n_service.infra.outbound import open_http
from a13n_service.providers.endpoints import check_endpoint
from a13n_service.providers.environment.definition import EnvironmentManagementDefinition
from a13n_service.providers.environment.probe import PROBE_NAMESPACE, EnvironmentProbeContext
from a13n_service.providers.environment.probe import ProbeResult as ProbeResult
from a13n_service.providers.registry import ProviderKind, RegisteredProvider, Registry


def supports_probe(definition: RegisteredProvider) -> bool:
    if isinstance(definition, ModelProviderDefinition):
        return definition.supports_connection_probe
    if isinstance(definition, EnvironmentManagementDefinition):
        return definition.probe is not None
    return isinstance(definition, ConnectorProviderDefinition | MemoryProviderDefinition)


async def probe(
    registry: Registry,
    kind: ProviderKind,
    type_: str,
    *,
    config: Mapping[str, JsonValue],
    credential: JsonValue,
    extra_headers: Mapping[str, str],
    policy: EndpointPolicy,
    timeout: float,
    max_bytes: int,
) -> ProbeResult:
    definition = registry.get(kind, type_)
    if not supports_probe(definition):
        return ProbeResult("unsupported", "This provider type has no non-billable test; verify it through a run")
    try:
        with fail_after(timeout):
            if isinstance(definition, EnvironmentManagementDefinition):
                assert definition.probe is not None
                account = definition.configuration_model.model_validate(config)
                endpoint = definition.dialed_endpoint(account) if definition.dialed_endpoint else None
                if endpoint is not None:
                    await check_endpoint(type_, endpoint, policy)
                secret = definition.parse_credential(account, credential)
                return await definition.probe(
                    EnvironmentProbeContext(account, secret, endpoint, policy, timeout, max_bytes)
                )
            else:
                async with open_http(policy, timeout=timeout, max_bytes=max_bytes) as client:
                    if isinstance(definition, ModelProviderDefinition):
                        connection = definition.bind(config, credential, extra_headers=extra_headers)
                        await definition.probe(connection, http_client=client, endpoint_policy=policy)
                    elif isinstance(definition, ConnectorProviderDefinition):
                        http = ConnectorHttpClient(
                            client, policy, response_max_bytes=max_bytes, timeout_seconds=timeout
                        )
                        async with definition.open(config, credential, http=http) as runtime:
                            await runtime.test()
                    elif isinstance(definition, MemoryProviderDefinition):
                        async with definition.open(config, credential, namespace=PROBE_NAMESPACE, http=client) as store:
                            await store.list(limit=1)
    except ProviderOperationError as error:
        return ProbeResult("failed", str(error))
    except (ConnectorProviderError, EnvironmentProviderError, MemoryStoreError) as error:
        return ProbeResult("failed", error.code)
    except TimeoutError:
        return ProbeResult("failed", "Provider test timed out")
    except ValueError:
        # Validation messages can echo inputs, including credentials; endpoint denials are ValueErrors too.
        return ProbeResult("failed", "Configuration, credential or endpoint was rejected")
    return ProbeResult("succeeded")

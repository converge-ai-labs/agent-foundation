"""Host-dialed, connect-only HTTP Envd Provider."""

from __future__ import annotations

import asyncio
import ssl
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from a13n_envd_client import EIPDeviceConnection, HttpTransport
from a13n_envd_client.eip.v1 import DeviceDescriptor, DirectoryListParams, DirectoryListResult, ErrorType
from a13n_envd_client.errors import EIPHttpAdmissionError, EIPMethodError, EIPProtocolError, EIPRequestTimeoutError
from pydantic import BaseModel

from a13n_harness.environment.attachments import DeviceEIPSessionSource, EIPSessionBinding
from a13n_harness.environment.envd_policy import (
    EnvdBoundaryRequirement,
    EnvdCredentialResolver,
    EnvdSessionConfiguration,
    EnvironmentEnvdCredentialResolver,
)
from a13n_harness.environment.errors import EnvironmentProviderErrorCategory as Category
from a13n_harness.environment.errors import provider_error
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.environment.session_recovery import EnvdSessionBorrower, _ExecutionDevice
from a13n_harness.http import outbound_tls_verify
from a13n_harness.providers.authentication import Authentication, CredentialMode
from a13n_harness.providers.environment._backend import ExecutionBackend
from a13n_harness.providers.environment._backend_factory import BackendFactory
from a13n_harness.providers.environment.definition import EnvironmentProviderDefinition
from a13n_harness.providers.environment.remote_envd.configuration import (
    HttpEnvdConnectionConfiguration,
    HttpEnvdCredential,
    RemoteEnvdEnvironmentConfiguration,
)
from a13n_harness.providers.environment.remote_envd.environment import (
    REQUIRED_METHODS,
    RemoteEnvdExecution,
    decode_state,
    describe_environment,
    target_identity,
)
from a13n_harness.providers.ssrf import PrivateNetworkError

if TYPE_CHECKING:
    import httpx2

HTTP_PROVIDER_KEY = "http_envd"


@dataclass(slots=True)
class HttpEnvdProviderRuntime:
    """One Host-owned Device connection; independent Sessions share it."""

    configuration: HttpEnvdConnectionConfiguration
    credential: HttpEnvdCredential = field(repr=False)
    verify: ssl.SSLContext | str | bool = field(default_factory=outbound_tls_verify, repr=False)

    credential_resolver: EnvdCredentialResolver = field(default_factory=EnvironmentEnvdCredentialResolver, repr=False)
    verify_before_open: bool = False
    _trusted_managed_link: bool = field(default=False, init=False, repr=False)

    # Only a per-execution runtime can hand off its carrier. Host-supplied
    # runtimes keep ownership across independent Sessions and discovery calls.
    _execution_scope: AsyncExitStack | None = field(default=None, init=False, repr=False)
    _device: EIPDeviceConnection | None = field(default=None, init=False, repr=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False, repr=False)
    _closed: bool = field(default=False, init=False)
    _close_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.configuration, HttpEnvdConnectionConfiguration) or not isinstance(
            self.credential, HttpEnvdCredential
        ):
            raise TypeError("HTTP Envd requires validated backend configuration and credential")

    async def acquire_device(
        self, *, expected_device_id: str | None, verify_cached: bool = False, session_admission: bool = False
    ) -> EIPDeviceConnection:
        """Use None only for explicit first-contact registration by the Host."""
        async with self._lock:
            if self._closed:
                raise provider_error(HTTP_PROVIDER_KEY, "provider_connections_closed", Category.UNAVAILABLE)
            if verify_cached and self._device is not None and not self._device.is_closed:
                # A stateless HTTP endpoint can restart while the connection object
                # remains open. Observe before borrowing even an exact Session.
                try:
                    await self._device.describe()
                except EIPProtocolError as error:
                    if not self._device.is_closed:
                        raise _connection_error(
                            error, expected_device_id, session_admission=session_admission
                        ) from None
                except Exception as error:
                    raise _connection_error(error, expected_device_id, session_admission=session_admission) from None
            if self._device is not None and self._device.is_closed:
                # A later explicit use may replace a terminal carrier, never a
                # live Session or an uncertain operation from the previous one.
                await self._device.close()
                self._device = None
            if self._device is None:
                configuration = self.configuration
                await configuration._endpoint_policy.validate(configuration.endpoint)
                transport = HttpTransport(
                    configuration.endpoint,
                    self.credential.token.get_secret_value(),
                    extra_headers={key: value.get_secret_value() for key, value in self.credential.headers.items()},
                    verify=self.verify,
                    request_timeout=configuration.request_timeout,
                    allow_plaintext_private_link=configuration.allow_plaintext_private_link,
                    client_factory=None if self._trusted_managed_link else self._new_client,
                )
                try:
                    connection = _ExecutionDevice if self._execution_scope is not None else EIPDeviceConnection
                    self._device = await connection.initialize(
                        transport,
                        expected_device_id=expected_device_id,
                        initialization_timeout=configuration.initialization_timeout,
                        request_timeout=configuration.request_timeout,
                        max_in_flight=configuration.max_in_flight,
                    )
                    if isinstance(self._device, _ExecutionDevice):
                        assert self._execution_scope is not None
                        self._execution_scope.push_async_callback(self._device.close)
                        self._device.resources = self._execution_scope
                except Exception as error:
                    raise _connection_error(error, expected_device_id, session_admission=session_admission) from None
            if expected_device_id is not None and self._device.descriptor.device_id != expected_device_id:
                raise provider_error(HTTP_PROVIDER_KEY, "provider_device_mismatch", Category.INVALID)
            return self._device

    def _new_client(
        self, *, verify: ssl.SSLContext, timeout: float, follow_redirects: bool, trust_env: bool
    ) -> httpx2.AsyncClient:
        from a13n_harness.providers.http_transport import EnvironmentProxyClient, GuardedHTTPTransport

        transport = GuardedHTTPTransport(
            self.configuration._endpoint_policy.effective_private_network_access, verify=verify, trust_env=False
        )
        return EnvironmentProxyClient(
            transport, verify=verify, timeout=timeout, follow_redirects=follow_redirects, trust_env=trust_env
        )

    async def describe(self, *, expected_device_id: str | None) -> DeviceDescriptor:
        return await (await self.acquire_device(expected_device_id=expected_device_id)).describe()

    async def list_directories(self, params: DirectoryListParams) -> DirectoryListResult:
        return await (await self.acquire_device(expected_device_id=params.expected_device_id)).list_directories(params)

    @asynccontextmanager
    async def open_session(
        self,
        *,
        expected_device_id: str,
        required_methods: frozenset[str],
        configuration: EnvdSessionConfiguration | None = None,
        expected_boundary: EnvdBoundaryRequirement | None = None,
        session_recovery: EnvdSessionBorrower | None = None,
        recovery_target: str | None = None,
    ) -> AsyncGenerator[EIPSessionBinding]:
        device = await self.acquire_device(
            expected_device_id=expected_device_id, verify_cached=self.verify_before_open, session_admission=True
        )
        async with DeviceEIPSessionSource(
            device,
            target=self.configuration.endpoint if recovery_target is None else recovery_target,
            session_recovery=session_recovery,
        ).open_session(
            expected_device_id=expected_device_id,
            required_methods=required_methods,
            configuration=partial((configuration or EnvdSessionConfiguration()).resolve, self.credential_resolver),
            expected_boundary=expected_boundary,
        ) as session:
            yield EIPSessionBinding(session, device.descriptor)

    async def close(self) -> None:
        if self._close_task is None:
            self._closed = True
            self._close_task = asyncio.create_task(self._shutdown(), name="http-envd-runtime-close")
        await asyncio.shield(self._close_task)

    async def _shutdown(self) -> None:
        async with self._lock:
            if self._execution_scope is not None:
                await self._execution_scope.aclose()
            elif self._device is not None:
                await self._device.close()

    async def __aenter__(self) -> HttpEnvdProviderRuntime:
        if self._closed:
            raise provider_error(HTTP_PROVIDER_KEY, "provider_connections_closed", Category.UNAVAILABLE)
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.close()


def _connection_error(error: Exception, expected_device_id: str | None, *, session_admission: bool) -> Exception:
    if isinstance(error, PrivateNetworkError) or isinstance(error.__cause__, PrivateNetworkError):
        return provider_error(HTTP_PROVIDER_KEY, "provider_endpoint_denied", Category.INVALID)
    if isinstance(error, (TimeoutError, EIPRequestTimeoutError)):
        return provider_error(HTTP_PROVIDER_KEY, "provider_connection_timeout", Category.TIMEOUT)
    # Connection probes retain their public unavailable response. Execution
    # admission distinguishes refusal from a transport failure before dispatch.
    if session_admission and isinstance(error, EIPHttpAdmissionError) and error.status_code in {401, 403}:
        return provider_error(HTTP_PROVIDER_KEY, "provider_connection_denied", Category.DENIED)
    if expected_device_id is not None and _refused_as_incompatible(error):
        return provider_error(HTTP_PROVIDER_KEY, "provider_device_mismatch", Category.INVALID)
    return provider_error(HTTP_PROVIDER_KEY, "provider_connection_failed", Category.UNAVAILABLE)


def _refused_as_incompatible(error: Exception) -> bool:
    """Whether the daemon refused to initialize as incompatible: for an expected device, that it is another
    device, or one no longer speaking the only protocol version the client offers."""
    return isinstance(error, EIPMethodError) and error.error.data.error_type == ErrorType.PROTOCOL_INCOMPATIBLE


def _backend_identity(configuration: BaseModel) -> str:
    if not isinstance(configuration, HttpEnvdConnectionConfiguration):
        raise TypeError("HTTP Envd requires HttpEnvdConnectionConfiguration")
    return configuration.endpoint


async def _runtime(*, configuration: BaseModel, credential: BaseModel | None) -> HttpEnvdProviderRuntime:
    if not isinstance(configuration, HttpEnvdConnectionConfiguration) or not isinstance(credential, HttpEnvdCredential):
        raise TypeError("HTTP Envd requires HttpEnvdConnectionConfiguration and HttpEnvdCredential")
    runtime = HttpEnvdProviderRuntime(configuration, credential)
    runtime._execution_scope = AsyncExitStack()
    return runtime


def _construct(
    *,
    configuration: RemoteEnvdEnvironmentConfiguration,
    environment_id: str,
    state: EnvironmentState | None,
    runtime: HttpEnvdProviderRuntime | None,
    session_recovery: EnvdSessionBorrower | None = None,
) -> ExecutionBackend:
    if not isinstance(configuration, RemoteEnvdEnvironmentConfiguration) or runtime is None:
        raise TypeError("HTTP Envd requires RemoteEnvdEnvironmentConfiguration and HttpEnvdProviderRuntime")
    data = decode_state(HTTP_PROVIDER_KEY, state)
    assert state is not None
    return RemoteEnvdExecution(
        provider_key=HTTP_PROVIDER_KEY,
        environment_id=environment_id,
        working_directory=configuration.working_directory,
        state=state,
        session_context=runtime.open_session(
            expected_device_id=data.device_id,
            session_recovery=session_recovery,
            required_methods=REQUIRED_METHODS | frozenset(configuration.required_methods),
            configuration=configuration.session,
            expected_boundary=configuration.expected_boundary,
        ),
    )


_factory = BackendFactory(
    key=HTTP_PROVIDER_KEY,
    environment_model=RemoteEnvdEnvironmentConfiguration,
    execution=_construct,
    describe=describe_environment,
    target_identity=lambda **kwargs: target_identity(HTTP_PROVIDER_KEY, **kwargs),
    runtime_factory=_runtime,
)


HTTP_ENVD = EnvironmentProviderDefinition(
    type=HTTP_PROVIDER_KEY,
    display_name="HTTP Envd",
    configuration_model=HttpEnvdConnectionConfiguration,
    credential_model=HttpEnvdCredential,
    environment_model=RemoteEnvdEnvironmentConfiguration,
    connector_factory=_factory.connector,
    describe_environment=describe_environment,
    target_identity=lambda **kwargs: target_identity(HTTP_PROVIDER_KEY, **kwargs),
    backend_identity=_backend_identity,
    authentication=Authentication(mode=CredentialMode.required),
)

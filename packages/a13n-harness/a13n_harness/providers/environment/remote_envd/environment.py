"""One external EIP operation scope, independent of the daemon's lifecycle."""

from contextlib import AbstractAsyncContextManager

from pydantic import BaseModel

from a13n_harness.environment.attachments import EIPSessionBinding
from a13n_harness.environment.envd_policy import EnvdSessionConflict
from a13n_harness.environment.errors import EnvironmentProviderError, provider_error
from a13n_harness.environment.errors import EnvironmentProviderErrorCategory as Category
from a13n_harness.environment.models import (
    EnvironmentAvailability,
    EnvironmentDescriptor,
    EnvironmentError,
    EnvironmentOperationFamily,
    EnvironmentState,
    decode_state_envelope,
)
from a13n_harness.environment.operations import EnvironmentOperations
from a13n_harness.providers.environment._backend import ExecutionBackend
from a13n_harness.providers.environment.eip.binding import EIPEnvironmentSession, configured_descriptor
from a13n_harness.providers.environment.remote_envd.configuration import (
    RemoteEnvdEnvironmentConfiguration,
    RemoteEnvdStateData,
)

REQUIRED_METHODS = frozenset({"environment.describe", "environment.readiness", "session.close"})


def decode_state(key: str, state: EnvironmentState | None) -> RemoteEnvdStateData:
    """An external Envd target is only addressable through accepted daemon state."""
    return decode_state_envelope(key, state, RemoteEnvdStateData)


def describe_environment(configuration: BaseModel) -> EnvironmentDescriptor:
    if not isinstance(configuration, RemoteEnvdEnvironmentConfiguration):
        raise TypeError("Remote Envd requires its target configuration")
    return configured_descriptor(working_directory=configuration.working_directory)


def target_identity(provider_type: str, *, configuration: BaseModel, state: EnvironmentState | None) -> str:
    describe_environment(configuration)
    return decode_state(provider_type, state).device_id


class RemoteEnvdExecution(ExecutionBackend):
    def __init__(
        self,
        *,
        provider_key: str,
        environment_id: str,
        state: EnvironmentState,
        session_context: AbstractAsyncContextManager[EIPSessionBinding],
        working_directory: str | None = None,
        environment: dict[str, str] | None = None,
    ) -> None:
        super().__init__(state)
        self._provider_key = provider_key
        self._environment_id = environment_id
        self._environment = dict(environment or {})
        self._working_directory = working_directory
        self._session_context = session_context
        self._entered_session = False
        self._bound: EIPEnvironmentSession | None = None
        self._descriptor = configured_descriptor(working_directory=working_directory)
        self._availability = EnvironmentAvailability(status="preparing")
        self._operations = EnvironmentOperations()
        self._attempted = False

    @property
    def provider_key(self) -> str:
        return self._provider_key

    @property
    def environment_id(self) -> str:
        return self._environment_id

    @property
    def descriptor(self) -> EnvironmentDescriptor:
        return self._descriptor

    @property
    def availability(self) -> EnvironmentAvailability:
        return self._availability

    @property
    def operations(self) -> EnvironmentOperations:
        return self._operations

    async def open(self, *, execution_id: str) -> None:
        if self._attempted:
            raise provider_error(self.provider_key, "provider_runtime_consumed", Category.UNAVAILABLE)
        self._attempted = True
        try:
            binding = await self._session_context.__aenter__()
            self._entered_session = True
            self._bound = EIPEnvironmentSession(
                session=binding.session,
                working_directory=self._working_directory,
                provider_key=self.provider_key,
                environment_id=self.environment_id,
                execution_id=execution_id,
                environment=self._environment,
            )
            self._descriptor = self._bound.descriptor
            self._operations = self._bound.operations
            self._availability = self._bound.availability
        except BaseException as error:
            self._availability = EnvironmentAvailability(status="unavailable")
            try:
                await self.close()
            except Exception as cleanup_error:
                # Keep the preparation failure primary and retain cleanup evidence.
                error.__cause__ = cleanup_error
            if not isinstance(error, Exception) or isinstance(error, (EnvironmentError, EnvironmentProviderError)):
                raise
            if isinstance(error, EnvdSessionConflict):
                raise provider_error(self.provider_key, "provider_session_conflict", Category.CONFLICT) from error
            raise provider_error(self.provider_key, "provider_session_failed", Category.UNAVAILABLE) from error

    async def check_ready(self, operations: frozenset[EnvironmentOperationFamily]) -> None:
        if self._bound is None:
            raise EnvironmentError("Remote Envd connection is unavailable", code="environment_unavailable")
        try:
            await self._bound.check_ready(operations)
        finally:
            self._availability = self._bound.availability

    async def close(self) -> None:
        self._availability = EnvironmentAvailability(status="unavailable")
        self._operations = EnvironmentOperations()
        errors: list[BaseException] = []
        if self._bound is not None:
            try:
                await self._bound.close()
            except BaseException as error:
                errors.append(error)
            self._bound = None
        if self._entered_session:
            self._entered_session = False
            try:
                await self._session_context.__aexit__(None, None, None)
            except BaseException as error:
                errors.append(error)
        if not errors:
            return
        cause = errors[0] if len(errors) == 1 else BaseExceptionGroup("Remote Envd local cleanup failed", errors)
        for error in errors:
            if not isinstance(error, Exception):
                if len(errors) == 1:
                    raise error
                raise error from cause
        if isinstance(cause, (EnvironmentError, EnvironmentProviderError)):
            raise cause
        raise provider_error(self.provider_key, "provider_session_close_failed", Category.UNAVAILABLE) from cause

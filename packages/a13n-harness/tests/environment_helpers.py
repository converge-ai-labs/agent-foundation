from __future__ import annotations

from pathlib import Path

from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.environment.models import EnvironmentDescriptor
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
)
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy as DirectLocalFilePolicy

__all__ = ["DeferredDirectLocalSource", "DirectLocalFilePolicy", "DirectLocalSource", "Source"]


class Source:
    """A Host that has already prepared its connector's target."""

    def __init__(self, connector: EnvironmentConnector):
        self.connector = connector
        self.ready_calls = 0

    @property
    def provider_key(self):
        return self.connector.provider_key

    @property
    def environment_id(self):
        return self.connector.environment_id

    @property
    def descriptor(self):
        return self.connector.descriptor

    @property
    def state(self):
        return self.connector.state

    async def ensure_ready(self):
        self.ready_calls += 1
        return self.connector


class DirectLocalSource(Source):
    def __init__(self, configuration: DirectLocalEnvironmentConfiguration, *, environment_id: str):
        super().__init__(DIRECT_LOCAL.execution_connector(configuration, environment_id=environment_id))


class DeferredDirectLocalSource(DirectLocalSource):
    """Use a real file operator while keeping its configured directory unresolved."""

    def __init__(self, root: Path, *, host_paths: bool = False):
        super().__init__(
            DirectLocalEnvironmentConfiguration(
                root=DirectLocalRootConfiguration(path=root), filesystem_scope="host" if host_paths else "directory"
            ),
            environment_id="lazy-local",
        )

    @property
    def descriptor(self) -> EnvironmentDescriptor:
        return self.connector.descriptor.model_copy(update={"working_directory": None})

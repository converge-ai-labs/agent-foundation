"""Directory-only Direct Local recipe for Service development environments."""

from typing import Literal

from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration as HarnessDirectLocalEnvironmentConfiguration,
)
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema


class DirectLocalEnvironmentConfiguration(HarnessDirectLocalEnvironmentConfiguration):
    # Preserve the Service recipe's published schema and directory-only authority.
    filesystem_scope: SkipJsonSchema[Literal["directory"]] = Field(default="directory", exclude=True)

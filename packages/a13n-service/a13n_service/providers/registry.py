"""The provider definitions a deployment selected, keyed by (kind, type).

Definitions are the Harness's own, or the Service's qualification of one, so their schemas validate resource
`config` and `credential` exactly as execution will; the Service adds no second implementation catalogue.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, overload

from a13n_harness.providers.catalog import ProviderCatalog
from a13n_harness.providers.connector.definition import ConnectorProviderDefinition
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.memory.definition import MemoryProviderDefinition
from a13n_harness.providers.model.definition import ModelProviderDefinition
from a13n_harness.providers.web.definition import WebProviderDefinition
from pydantic import BaseModel, ConfigDict, JsonValue

from a13n_service.infra.errors import ServiceError
from a13n_service.providers.browser.definition import BrowserProviderDefinition
from a13n_service.providers.endpoints import check_endpoint
from a13n_service.providers.environment.definition import EnvironmentManagementDefinition
from a13n_service.providers.environment.recipes import TemplateRecipe as TemplateRecipe
from a13n_service.providers.model_settings import (
    DEFAULT_AUTO_PROMPT_CACHE,
    AutoPromptCachePolicy,
    check_settings,
    settings_schema,
)
from a13n_service.providers.realtime import PROTOCOLS

type RegisteredProvider = (
    ModelProviderDefinition
    | EnvironmentManagementDefinition
    | ConnectorProviderDefinition
    | WebProviderDefinition
    | MemoryProviderDefinition
    | BrowserProviderDefinition
)

type ProviderKind = Literal["model", "environment", "connector", "web", "memory", "browser"]
type WebOperation = Literal["search", "scrape"]


class ProviderTypeRef(BaseModel):
    """Public identity of a Provider definition, without its schemas or callbacks."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: ProviderKind
    type: str

    @classmethod
    def of(cls, definition: RegisteredProvider) -> "ProviderTypeRef":
        match definition:
            case ModelProviderDefinition():
                return cls(kind="model", type=definition.type)
            case EnvironmentManagementDefinition():
                return cls(kind="environment", type=definition.type)
            case ConnectorProviderDefinition():
                return cls(kind="connector", type=definition.type)
            case WebProviderDefinition():
                return cls(kind="web", type=definition.type)
            case MemoryProviderDefinition():
                return cls(kind="memory", type=definition.type)
            case BrowserProviderDefinition():
                return cls(kind="browser", type=definition.type)
            case _:
                raise ValueError(f"Unsupported provider definition: {type(definition).__name__}")


def web_operations(definition: WebProviderDefinition) -> tuple[WebOperation, ...]:
    """The web tool operations a web provider type serves."""
    served: tuple[tuple[WebOperation, bool], ...] = (
        ("search", definition.supports_search),
        ("scrape", definition.supports_scrape),
    )
    return tuple(operation for operation, supported in served if supported)


@dataclass(frozen=True)
class Registry:
    models: ProviderCatalog[ModelProviderDefinition]
    environments: ProviderCatalog[EnvironmentManagementDefinition]
    connectors: ProviderCatalog[ConnectorProviderDefinition]
    web: ProviderCatalog[WebProviderDefinition]
    memory: ProviderCatalog[MemoryProviderDefinition]
    browsers: ProviderCatalog[BrowserProviderDefinition]
    # The settings schema of each calling API a model type offers, derived once, at assembly.
    model_settings: Mapping[str, Mapping[str, JsonValue]]
    auto_prompt_cache: AutoPromptCachePolicy = DEFAULT_AUTO_PROMPT_CACHE
    app_owners: Mapping[ProviderTypeRef, str] = field(default_factory=lambda: MappingProxyType({}))

    @classmethod
    def of(
        cls,
        definitions: Iterable[RegisteredProvider],
        *,
        auto_prompt_cache: AutoPromptCachePolicy = DEFAULT_AUTO_PROMPT_CACHE,
        app_providers: Iterable[tuple[str, RegisteredProvider]] = (),
        reserved: Iterable[ProviderTypeRef] = (),
    ) -> "Registry":
        """Group definitions by domain; a duplicate type within a domain or an unknown domain fails assembly.

        Deriving the settings schemas imports each calling API's SDK, here rather than inside a request.
        """
        models: list[ModelProviderDefinition] = []
        environments: list[EnvironmentManagementDefinition] = []
        connectors: list[ConnectorProviderDefinition] = []
        web: list[WebProviderDefinition] = []
        memory: list[MemoryProviderDefinition] = []
        browsers: list[BrowserProviderDefinition] = []
        core = tuple(definitions)
        apps = tuple(app_providers)
        reserved_types = {*reserved, *(ProviderTypeRef.of(definition) for definition in core)}
        owners: dict[ProviderTypeRef, str] = {}
        for app_id, definition in apps:
            ref = ProviderTypeRef.of(definition)
            if ref in reserved_types:
                raise ValueError(f"App {app_id} Provider type {ref.kind}:{ref.type} is reserved")
            if ref in owners:
                raise ValueError(f"Duplicate Provider type {ref.kind}:{ref.type} in Apps {owners[ref]} and {app_id}")
            if isinstance(definition, ModelProviderDefinition) and definition.oauth is not None:
                raise ValueError(f"App {app_id} Model Provider {ref.type} cannot declare OAuth")
            owners[ref] = app_id
        for definition in (*core, *(definition for _, definition in apps)):
            match definition:
                case ModelProviderDefinition():
                    models.append(definition)
                case EnvironmentManagementDefinition():
                    environments.append(definition)
                case ConnectorProviderDefinition():
                    connectors.append(definition)
                case WebProviderDefinition():
                    web.append(definition)
                case MemoryProviderDefinition():
                    memory.append(definition)
                case BrowserProviderDefinition():
                    browsers.append(definition)
                case _:
                    raise ValueError(f"Unsupported provider definition: {type(definition).__name__}")
        apis = {api for definition in models for api in definition.supported_model_apis}
        apis.update(
            api for api, protocol in PROTOCOLS.items() if any(model.type == protocol.provider for model in models)
        )
        return cls(
            ProviderCatalog(models),
            ProviderCatalog(environments),
            ProviderCatalog(connectors),
            ProviderCatalog(web),
            ProviderCatalog(memory),
            ProviderCatalog(browsers),
            {api: settings_schema(api) for api in sorted(apis)},
            auto_prompt_cache=auto_prompt_cache,
            app_owners=MappingProxyType(owners),
        )

    def owner_app_id(self, kind: ProviderKind, type_: str) -> str | None:
        return self.app_owners.get(ProviderTypeRef(kind=kind, type=type_))

    def catalog(self, kind: ProviderKind) -> Mapping[str, RegisteredProvider]:
        match kind:
            case "model":
                return self.models
            case "environment":
                return self.environments
            case "connector":
                return self.connectors
            case "web":
                return self.web
            case "memory":
                return self.memory
            case "browser":
                return self.browsers

    def types(self, kind: ProviderKind) -> list[RegisteredProvider]:
        return sorted(self.catalog(kind).values(), key=lambda definition: definition.type)

    @overload
    def get(self, kind: Literal["model"], type_: str) -> ModelProviderDefinition: ...
    @overload
    def get(self, kind: Literal["environment"], type_: str) -> EnvironmentManagementDefinition: ...
    @overload
    def get(self, kind: Literal["connector"], type_: str) -> ConnectorProviderDefinition: ...
    @overload
    def get(self, kind: Literal["web"], type_: str) -> WebProviderDefinition: ...
    @overload
    def get(self, kind: Literal["memory"], type_: str) -> MemoryProviderDefinition: ...
    @overload
    def get(self, kind: Literal["browser"], type_: str) -> BrowserProviderDefinition: ...
    @overload
    def get(self, kind: ProviderKind, type_: str) -> RegisteredProvider: ...
    def get(self, kind: ProviderKind, type_: str) -> RegisteredProvider:
        """The definition a resource's `type` selects; an unregistered type is an unavailable dependency."""
        definition = self.catalog(kind).get(type_)
        if definition is None:
            raise ServiceError(
                "unavailable", f"Provider type {kind}:{type_} is not available", {"dependency": f"{kind}:{type_}"}
            )
        return definition

    def check_model_settings(
        self, model_api: str, settings: Mapping[str, JsonValue], *, field: str
    ) -> dict[str, JsonValue]:
        """Refuse settings the calling API does not accept, naming the most relevant failing path under `field`; an
        API no model type offers any more is an unavailable dependency, as an unregistered type is."""
        schema = self.model_settings.get(model_api)
        if schema is None:
            raise ServiceError(
                "unavailable", f"Model API {model_api} is not available", {"dependency": f"model_api:{model_api}"}
            )
        return check_settings(schema, settings, field=field)

    def environment_endpoint(self, type_: str, config: Mapping[str, JsonValue]) -> str | None:
        """The URL of the endpoint an environment account names that Service processes dial, a remote Docker
        engine; None when the account reaches only a backend the operator chose."""
        definition = self.get("environment", type_)
        if definition.dialed_endpoint is None:
            return None
        return definition.dialed_endpoint(definition.configuration_model.model_validate(config))

    async def check_environment_endpoint(
        self, type_: str, config: Mapping[str, JsonValue], policy: EndpointPolicy
    ) -> None:
        """Refuse, before any dial, an environment account whose endpoint the operator's policy denies."""
        endpoint = self.environment_endpoint(type_, config)
        if endpoint is not None:
            await check_endpoint(type_, endpoint, policy)

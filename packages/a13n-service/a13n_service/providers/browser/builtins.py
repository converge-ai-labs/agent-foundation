"""Built-in Browser definitions bound to operator-owned local runtime settings."""

from pathlib import Path

from a13n_harness.providers.endpoint_policy import EndpointPolicy
from docker import DockerClient
from pydantic import BaseModel, model_validator

from a13n_service.providers.browser import cloud, docker, kubernetes, native
from a13n_service.providers.browser.definition import BrowserProviderDefinition
from a13n_service.providers.browser.selfhost import Recipe, blocking
from a13n_service.settings import Browsers


def builtins(
    settings: Browsers, response_bytes: int = 16777216, *, include_unconfigured: bool = False
) -> tuple[BrowserProviderDefinition, ...]:
    async def open_browserbase(
        config: cloud.BrowserbaseConfiguration, credential: cloud.CloudCredential | None, policy: EndpointPolicy
    ):
        assert credential is not None
        return cloud.Browserbase(config, cloud.CloudAPI("browserbase", credential, policy, max_bytes=response_bytes))

    async def open_kernel(
        config: cloud.KernelConfiguration, credential: cloud.CloudCredential | None, policy: EndpointPolicy
    ):
        assert credential is not None
        return cloud.Kernel(config, cloud.CloudAPI("kernel", credential, policy, max_bytes=response_bytes))

    async def open_browser_use(
        config: cloud.BrowserUseConfiguration, credential: cloud.CloudCredential | None, policy: EndpointPolicy
    ):
        assert credential is not None
        return cloud.BrowserUse(config, cloud.CloudAPI("browser_use", credential, policy, max_bytes=response_bytes))

    async def open_cloudflare(
        config: cloud.CloudflareConfiguration, credential: cloud.CloudCredential | None, policy: EndpointPolicy
    ):
        assert credential is not None
        return cloud.Cloudflare(config, cloud.CloudAPI("cloudflare", credential, policy, max_bytes=response_bytes))

    definitions: list[BrowserProviderDefinition] = [
        BrowserProviderDefinition(
            type="cloudflare",
            display_name="Cloudflare Browser Run",
            configuration_model=cloud.CloudflareConfiguration,
            credential_model=cloud.CloudCredential,
            recipe_model=cloud.CloudflareRecipe,
            backend_identity=lambda config: {"account_id": config.account_id},
            provider_factory=open_cloudflare,
        ),
        BrowserProviderDefinition(
            type="browserbase",
            display_name="Browserbase",
            configuration_model=cloud.BrowserbaseConfiguration,
            credential_model=cloud.CloudCredential,
            recipe_model=cloud.BrowserbaseRecipe,
            backend_identity=lambda config: {"project_id": config.project_id},
            provider_factory=open_browserbase,
        ),
        BrowserProviderDefinition(
            type="browser_use",
            display_name="Browser Use Cloud",
            configuration_model=cloud.BrowserUseConfiguration,
            credential_model=cloud.CloudCredential,
            recipe_model=cloud.BrowserUseRecipe,
            backend_identity=lambda config: {"project_id": config.project_id},
            provider_factory=open_browser_use,
        ),
        BrowserProviderDefinition(
            type="kernel",
            display_name="Kernel",
            configuration_model=cloud.KernelConfiguration,
            credential_model=cloud.CloudCredential,
            recipe_model=cloud.KernelRecipe,
            backend_identity=lambda config: {
                "organization_id": config.organization_id,
                "project_id": config.project_id,
            },
            provider_factory=open_kernel,
        ),
    ]
    clusters = settings.kubernetes_clusters
    if clusters or include_unconfigured:

        class Configuration(kubernetes.Configuration):
            @model_validator(mode="after")
            def allowed(self):
                cluster = clusters.get(self.cluster)
                if cluster is None or self.namespace not in cluster.namespaces:
                    raise ValueError("Select an operator-configured Browser cluster and its allowed workload namespace")
                return self

        async def open_kubernetes(config: Configuration, credential: BaseModel | None, policy: EndpointPolicy):
            return await kubernetes.open_provider(config, clusters)

        definitions.append(
            BrowserProviderDefinition(
                type="kubernetes",
                display_name="Kubernetes Browser",
                configuration_model=Configuration,
                recipe_model=kubernetes.Recipe,
                backend_identity=lambda config: kubernetes.identity(config, clusters),
                provider_factory=open_kubernetes,
                supports_stop=True,
                supports_viewer=True,
                supports_resize=True,
            )
        )
    if settings.root is None and not include_unconfigured:
        return tuple(definitions)
    # Unconfigured definitions are constructed only to reserve their type names.
    root = settings.root or Path(".")

    async def open_docker(config: docker.Configuration, credential: BaseModel | None, policy: EndpointPolicy):
        client = await blocking(
            DockerClient, base_url=settings.docker_host or "unix:///var/run/docker.sock", timeout=30
        )
        return docker.Docker(root / "docker", client, config)

    async def open_native(config: native.Configuration, credential: BaseModel | None, policy: EndpointPolicy):
        return native.Native(root / "native", settings.native_chromium)

    definitions.append(
        BrowserProviderDefinition(
            type="docker",
            display_name="Docker browser",
            configuration_model=docker.Configuration,
            recipe_model=Recipe,
            backend_identity=lambda config: {"root": str(root), "engine": settings.docker_host},
            provider_factory=open_docker,
            supports_stop=True,
            supports_files=True,
            supports_viewer=True,
            supports_resize=True,
        )
    )
    if settings.native_enabled or include_unconfigured:
        definitions.append(
            BrowserProviderDefinition(
                type="native",
                display_name="Native browser (Linux debugging)",
                configuration_model=native.Configuration,
                recipe_model=Recipe,
                backend_identity=lambda config: {"root": str(root), "chromium": settings.native_chromium},
                provider_factory=open_native,
                supports_stop=True,
                supports_files=True,
                supports_viewer=True,
                supports_resize=True,
            )
        )
    return tuple(definitions)

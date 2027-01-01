"""Built-in Web Provider definitions."""

from ..authentication import Authentication, CredentialMode
from .configuration import ApiKeyCredential, EmptyConfiguration
from .definition import WebProviderDefinition
from .vendors import (
    brave,
    deepseek,
    duckduckgo,
    exa,
    firecrawl,
    jina,
    keenable,
    olostep,
    parallel,
    perplexity,
    searchapi,
    serpapi,
    sofya,
    specstream,
    tavily,
    tinyfish,
)


def built_in_web_providers() -> tuple[WebProviderDefinition, ...]:
    definitions: list[WebProviderDefinition] = [
        WebProviderDefinition(
            type="duckduckgo",
            display_name="DuckDuckGo",
            setup_url="https://duckduckgo.com/",
            configuration_model=EmptyConfiguration,
            search=duckduckgo.search,
        ),
        WebProviderDefinition(
            type="keenable",
            display_name="Keenable",
            setup_url="https://keenable.ai",
            configuration_model=EmptyConfiguration,
            credential_model=ApiKeyCredential,
            # Works without a key (free public endpoint); a key raises limits.
            authentication=Authentication(mode=CredentialMode.optional),
            search=keenable.search,
        ),
    ]
    for provider_type, display_name, setup_url, search, scrape in (
        ("brave", "Brave Search", "https://api-dashboard.search.brave.com/", brave.search, None),
        ("deepseek", "DeepSeek", "https://platform.deepseek.com/api_keys", deepseek.search, deepseek.scrape),
        ("exa", "Exa", "https://dashboard.exa.ai/api-keys", exa.search, exa.scrape),
        ("parallel", "Parallel", "https://platform.parallel.ai/", parallel.search, parallel.scrape),
        ("tavily", "Tavily", "https://app.tavily.com/", tavily.search, tavily.scrape),
        ("firecrawl", "Firecrawl", "https://www.firecrawl.dev/app", firecrawl.search, firecrawl.scrape),
        ("jina", "Jina", "https://jina.ai/reader/", jina.search, jina.scrape),
        ("olostep", "Olostep", "https://www.olostep.com/dashboard/api-keys", olostep.search, olostep.scrape),
        ("perplexity", "Perplexity", "https://www.perplexity.ai/settings/api", perplexity.search, None),
        ("searchapi", "SearchApi", "https://www.searchapi.io/api_tokens", searchapi.search, None),
        ("serpapi", "SerpApi", "https://serpapi.com/manage-api-key", serpapi.search, None),
        ("sofya", "Sofya", "https://sofya.co/dashboard", sofya.search, sofya.scrape),
        (
            "specstream",
            "SpecStream",
            "https://specstream.ai/workspace",
            specstream.search,
            specstream.scrape,
        ),
        (
            "tinyfish",
            "TinyFish",
            "https://agent.tinyfish.ai/api-keys",
            tinyfish.search,
            tinyfish.scrape,
        ),
    ):
        definitions.append(
            WebProviderDefinition(
                type=provider_type,
                display_name=display_name,
                setup_url=setup_url,
                configuration_model=EmptyConfiguration,
                credential_model=ApiKeyCredential,
                search=search,
                scrape=scrape,
            )
        )
    return tuple(definitions)

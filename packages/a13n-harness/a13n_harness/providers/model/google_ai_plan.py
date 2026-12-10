"""Definition for Google's separately authorized AI Plan provider."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from ..authentication import Authentication, CredentialMode
from .definition import GoogleAIPlanModelOAuth, ModelProviderDefinition
from .headers import ExtraHeaders, validate_header_names
from .oauth.google_ai_plan import GoogleAIPlanClient
from .types import ProviderConfiguration

if TYPE_CHECKING:
    import httpx2
    from pydantic_ai.providers import Provider

    from .oauth.google_ai_plan import GoogleAIPlanCredentialSource


BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
RESERVED_HEADERS = (
    "accept",
    "accept-encoding",
    "authorization",
    "content-encoding",
    "content-type",
    "dpop",
    "x-goog-api-key",
    "x-goog-api-client",
    "x-goog-user-project",
)
InferenceUserAgent = Annotated[str, StringConstraints(pattern=r"^[!-~](?:[ -~]*[!-~])?$", min_length=1, max_length=256)]


class GoogleAIPlanInference(BaseModel):
    """Inference-only settings; separate from the identity binding and OAuth transport."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    user_agent: InferenceUserAgent | None = None
    extra_headers: ExtraHeaders | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def safe_headers(self) -> Self:
        validate_header_names(self.extra_headers or {}, reserved=RESERVED_HEADERS)
        return self

    @classmethod
    def resolve(cls, user_agent: str | None, headers: dict[str, str] | None) -> Self:
        if headers is None:
            raw_headers = os.environ.get("A13N_GOOGLE_AI_PLAN_EXTRA_HEADERS")
            headers = TypeAdapter(ExtraHeaders, config=ConfigDict(hide_input_in_errors=True)).validate_json(
                raw_headers if raw_headers is not None else "{}"
            )
        return cls(
            user_agent=os.environ.get("A13N_GOOGLE_AI_PLAN_USER_AGENT") if user_agent is None else user_agent,
            extra_headers=headers,
        )


MODEL_SUGGESTIONS = (
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen"),
    ("gemini-4-neon", "Gemini 4 Neon"),
    ("gemini-4-carbon", "Gemini 4 Carbon"),
    ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite"),
    ("gemini-flash-lite-latest", "Gemini Flash-Lite Latest"),
)


class Config(ProviderConfiguration):
    base_url: str | None = Field(default=None, exclude=True, json_schema_extra={"enum": [None]})
    forward_context_headers: bool = Field(default=False, exclude=True, json_schema_extra={"enum": [False]})
    user_agent: InferenceUserAgent | None = Field(
        default=None,
        title="Inference User-Agent",
        description="Optional application identity sent only to Google AI Plan inference.",
    )

    @model_validator(mode="after")
    def fixed_endpoint(self) -> Self:
        if self.base_url is not None or self.session_affinity_header is not None:
            raise ValueError("Google AI Plan does not support endpoint or session affinity overrides.")
        if self.forward_context_headers:
            raise ValueError("Google AI Plan does not forward request context headers.")
        return self


def _provider(
    source: GoogleAIPlanCredentialSource,
    client: httpx2.AsyncClient,
    configuration: ProviderConfiguration,
    headers: dict[str, str] | None,
) -> Provider[Any]:
    from ...models.google_ai_plan import GoogleAIPlanProvider

    assert isinstance(configuration, Config)
    return GoogleAIPlanProvider(client, source=source, user_agent=configuration.user_agent, headers=headers)


DEFINITION = ModelProviderDefinition(
    type="google_ai_plan",
    display_name="Google AI Plan",
    configuration_model=Config,
    credential_model=GoogleAIPlanClient,
    authentication=Authentication(mode=CredentialMode.optional),
    supported_model_apis=("google.interactions",),
    oauth=GoogleAIPlanModelOAuth(build_provider=_provider),
    endpoint=BASE_URL,
    reserved_headers=RESERVED_HEADERS,
)

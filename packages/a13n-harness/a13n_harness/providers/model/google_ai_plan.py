"""Definition for Google's separately authorized AI Plan provider."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from typing import TYPE_CHECKING, Annotated, Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    TypeAdapter,
    field_validator,
    model_validator,
)

from ..authentication import Authentication, CredentialMode
from .definition import GoogleAIPlanModelOAuth, ModelProviderDefinition
from .headers import ExtraHeaders, validate_header_names
from .types import ProviderConfiguration

if TYPE_CHECKING:
    import httpx2
    from pydantic_ai.providers import Provider

    from .oauth.google_ai_plan import GoogleAIPlanCredentialSource


SCHEME = "google-ai-plan"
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


class GoogleAIPlanClient(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    client_id: str = Field(min_length=1, max_length=256, title="Client ID")
    client_secret: SecretStr = Field(min_length=1, max_length=1024, repr=False, title="Client secret")

    @field_validator("client_id")
    @classmethod
    def _validate_client_id(cls, value: str) -> str:
        if not _registration_value(value, limit=256):
            raise ValueError("Enter a valid OAuth client ID without spaces.")
        return value

    @field_validator("client_secret")
    @classmethod
    def _validate_client_secret(cls, value: SecretStr) -> SecretStr:
        if not _registration_value(value.get_secret_value(), limit=1024):
            raise ValueError("Enter a valid OAuth client secret without spaces.")
        return value

    @property
    def binding(self) -> str:
        """Identify the full registration within the private OAuth store."""
        registration = json.dumps([self.client_id, self.client_secret.get_secret_value()]).encode()
        return base64.urlsafe_b64encode(hashlib.sha256(registration).digest()).decode().rstrip("=")

    @classmethod
    def configured(cls, client_id: str | None, client_secret: str | None) -> Self:
        if not _registration_value(client_id, limit=256) or not _registration_value(client_secret, limit=1024):
            from .oauth.models import ModelAuthenticationError

            raise ModelAuthenticationError(SCHEME, "Configure an approved Google AI Plan OAuth client ID and secret.")
        assert client_id is not None and client_secret is not None
        return cls(client_id=client_id, client_secret=SecretStr(client_secret))

    @classmethod
    def from_environment(cls) -> Self:
        return cls.configured(
            os.environ.get("A13N_GOOGLE_AI_PLAN_CLIENT_ID"), os.environ.get("A13N_GOOGLE_AI_PLAN_CLIENT_SECRET")
        )


def _registration_value(value: str | None, *, limit: int) -> bool:
    return bool(
        value and len(value) <= limit and value.isascii() and value.isprintable() and not any(map(str.isspace, value))
    )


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
        title="User-Agent",
        description="Sent with model requests only.",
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

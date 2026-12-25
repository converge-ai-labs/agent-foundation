"""Native TypeSafe model with Run authorization before decision history is converted."""

from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.typesafe import TypeSafeModel
from pydantic_ai.profiles import ModelProfileSpec
from pydantic_ai.providers import Provider
from pydantic_ai.settings import ModelSettings
from typesafe_sdk import AsyncTypeSafeClient

from ..configuration import RunConfiguration
from .configuration import validate_model_media


class ConfiguredTypeSafeModel(TypeSafeModel):
    def __init__(
        self,
        model_name: str,
        provider: Provider[AsyncTypeSafeClient],
        *,
        configuration: RunConfiguration,
        profile: ModelProfileSpec | None = None,
    ) -> None:
        super().__init__(model_name, provider=provider, profile=profile)
        self._run_configuration = configuration

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        # DecisionModel.request_stream dispatches through the same request method.
        validate_model_media(messages, self._run_configuration)
        return await super().request(messages, model_settings, model_request_parameters)

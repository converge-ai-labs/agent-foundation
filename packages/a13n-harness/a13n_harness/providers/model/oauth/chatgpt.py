"""Host adapters that use Pydantic AI's ChatGPT OAuth credential type."""

from typing import Annotated

from pydantic import BeforeValidator
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTCredentials

from .chatgpt_state import ChatGPTAuthorization, credential_metadata, normalize_stored_credentials

type StoredChatGPTCredentials = Annotated[OpenAIChatGPTCredentials, BeforeValidator(normalize_stored_credentials)]

__all__ = ("ChatGPTAuthorization", "StoredChatGPTCredentials", "credential_metadata")

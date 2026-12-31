"""Mandatory Thread affinity defaults for upstream model requests."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from copy import copy
from dataclasses import dataclass
from typing import cast

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.settings import ModelSettings, merge_model_settings

from a13n_harness._graph_only import GraphOnlyCapability
from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.model_affinity import derive_model_affinity_id, validate_session_affinity_header
from a13n_harness.models.inference import _merge_headers

MODEL_REQUEST_HEADERS_CAPABILITY_ID = "a13n.model.request-headers"
MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV = "A13N_HARNESS_MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED"

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


@dataclass(frozen=True, slots=True)
class ModelRequestPatchConfiguration:
    """Build-scoped snapshot of independently controlled request defaults."""

    session_affinity_header: str | None = None
    openai_prompt_cache_key_enabled: bool = True

    @classmethod
    def from_environment(
        cls,
        *,
        environ: Mapping[str, str] | None = None,
        session_affinity_header: str | None = None,
        openai_prompt_cache_key_enabled: bool | None = None,
    ) -> ModelRequestPatchConfiguration:
        """Snapshot explicit affinity and independent cache policy."""

        source = os.environ if environ is None else environ
        try:
            header = (
                validate_session_affinity_header(session_affinity_header)
                if session_affinity_header is not None
                else None
            )
        except ValueError as exc:
            raise DefinitionError(str(exc), code="model_request_patch_configuration_invalid") from exc
        return cls(
            session_affinity_header=header,
            openai_prompt_cache_key_enabled=_resolve_enabled(
                openai_prompt_cache_key_enabled,
                source=source,
                parameter="openai_prompt_cache_key_enabled",
                environment_name=MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV,
            ),
        )


def _resolve_enabled(
    override: bool | None,
    *,
    source: Mapping[str, str],
    parameter: str,
    environment_name: str,
    default: bool = True,
) -> bool:
    if override is None:
        value = source.get(environment_name)
        return default if value is None else _parse_enabled(value, name=environment_name)
    if not isinstance(override, bool):
        raise DefinitionError(
            f"{parameter} must be a boolean or None.",
            code="model_request_patch_configuration_invalid",
            details={"name": parameter},
        )
    return override


def _parse_enabled(value: object, *, name: str) -> bool:
    if value is None:
        return True
    if not isinstance(value, str) or value != value.strip():
        raise DefinitionError(
            "The model-request patch environment value is invalid.",
            code="model_request_patch_environment_invalid",
            details={"name": name},
        )
    normalized = value.lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise DefinitionError(
        "The model-request patch environment value is invalid.",
        code="model_request_patch_environment_invalid",
        details={"name": name},
    )


@dataclass(init=False)
class ModelRequestHeadersCapability(GraphOnlyCapability[AgentContext]):
    """Apply stable Thread affinity defaults without overriding explicit settings."""

    id = MODEL_REQUEST_HEADERS_CAPABILITY_ID

    def __init__(self, configuration: ModelRequestPatchConfiguration) -> None:
        if not isinstance(configuration, ModelRequestPatchConfiguration):
            raise TypeError("configuration must be a ModelRequestPatchConfiguration")
        self._configuration = configuration

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="innermost", wrapped_by=(AbstractCapability,))

    async def prepare_model_request(
        self,
        ctx: RunContext[AgentContext],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        thread_id = ctx.deps.thread_id
        settings = self.settings_with_cache_key(thread_id, request_context)
        if (header := self._configuration.session_affinity_header) is not None:
            effective = merge_model_settings(request_context.model.settings, settings) or {}
            settings = cast(
                ModelSettings,
                {
                    **(settings or {}),
                    "extra_headers": _merge_headers(
                        {header: derive_model_affinity_id(thread_id)},
                        cast(Mapping[str, str] | None, effective.get("extra_headers")),
                    ),
                },
            )
        if settings is request_context.model_settings:
            return request_context
        updated = copy(request_context)
        updated.model_settings = settings
        return updated

    def settings_with_cache_key(self, thread_id: str, request_context: ModelRequestContext) -> ModelSettings | None:
        """Project prompt cache affinity without copying underlying model headers into settings."""
        settings = request_context.model_settings
        # A fallback's defaults may be merged later. Test presence so an explicit key always wins.
        # The name filter is a conservative policy, not endpoint capability detection.
        if (
            self._configuration.openai_prompt_cache_key_enabled
            and "openai_prompt_cache_key" not in (settings or {})
            and "openai_prompt_cache_key" not in (request_context.model.settings or {})
            and re.match(r"(?:openai/)?gpt-[0-9]", request_context.model.model_name) is not None
        ):
            return cast(
                ModelSettings, {**(settings or {}), "openai_prompt_cache_key": derive_model_affinity_id(thread_id)}
            )
        return settings


__all__ = [
    "MODEL_REQUEST_HEADERS_CAPABILITY_ID",
    "MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV",
    "ModelRequestHeadersCapability",
    "ModelRequestPatchConfiguration",
]

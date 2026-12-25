"""Harness extension of the native Pydantic AI AgentSpec."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_serializer
from pydantic_ai.agent.spec import AgentSpec as PydanticAgentSpec
from pydantic_ai.agent.spec import CapabilityNamespace
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.providers import Provider
from pydantic_ai.usage import UsageLimits

from a13n_harness.audio_input import AudioInputPolicy
from a13n_harness.capability_types import first_party_declarative_capability_types
from a13n_harness.filters.cold_start import ColdStartFilterConfiguration
from a13n_harness.image_input import ImageInputPolicy
from a13n_harness.media_profile import MediaProfileOverride
from a13n_harness.video_input import UrlInputSupport, VideoInputPolicy, VideoUrlType


class ModelCapability(StrEnum):
    """Harness-owned capabilities of the active Agent model."""

    IMAGE_UNDERSTANDING = "image_understanding"
    VIDEO_UNDERSTANDING = "video_understanding"
    AUDIO_UNDERSTANDING = "audio_understanding"
    # PDF documents as native content.
    DOCUMENT_UNDERSTANDING = "document_understanding"


_DEFAULT_IMAGE_INPUT = ImageInputPolicy()
_DEFAULT_URL_INPUT = UrlInputSupport()
_DEFAULT_VIDEO_INPUT = VideoInputPolicy()
_DEFAULT_AUDIO_INPUT = AudioInputPolicy()


class HarnessModelCharacteristics(BaseModel):
    """Resolved Harness characteristics of the active Agent model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    capabilities: frozenset[ModelCapability] = Field(default_factory=frozenset)
    media_profile: MediaProfileOverride | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Native file-input profile overrides for the model; null fields inherit provider defaults.",
    )
    image_input: ImageInputPolicy | None = Field(
        default_factory=ImageInputPolicy,
        exclude_if=lambda value: value == _DEFAULT_IMAGE_INPUT,
        description="Image preparation policy; omitted uses native defaults, null disables automatic preparation.",
    )
    url_input: UrlInputSupport = Field(
        default_factory=UrlInputSupport, exclude_if=lambda value: value == _DEFAULT_URL_INPUT
    )
    video_input: VideoInputPolicy = Field(
        default_factory=VideoInputPolicy, exclude_if=lambda value: value == _DEFAULT_VIDEO_INPUT
    )
    audio_input: AudioInputPolicy = Field(
        default_factory=AudioInputPolicy, exclude_if=lambda value: value == _DEFAULT_AUDIO_INPUT
    )
    context_window_tokens: int | None = Field(default=None, gt=0)
    proactive_context_management_threshold: float | None = Field(default=0.65, ge=0.0, le=1.0)
    compact_threshold: float = Field(default=0.90, gt=0.0, le=1.0)

    @field_serializer("capabilities", when_used="json")
    def _serialize_capabilities(self, capabilities: frozenset[ModelCapability]) -> list[str]:
        """Keep snapshots and content digests independent of set iteration order."""
        return sorted(capability.value for capability in capabilities)

    @property
    def summary_reminder_tokens(self) -> int | None:
        """Return the absolute proactive summarize threshold when it is known."""
        if self.context_window_tokens is None or self.proactive_context_management_threshold is None:
            return None
        return int(self.context_window_tokens * self.proactive_context_management_threshold)


def _default_usage_limits() -> UsageLimits:
    return UsageLimits(request_limit=1000)


class FileUnderstandingPolicy(BaseModel):
    """Bound request-time descriptions of files the serving model cannot read."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    max_files_per_request: int = Field(default=4, gt=0)
    max_output_chars: int = Field(default=16_384, gt=0)


class AgentSpec(PydanticAgentSpec):
    """Native AgentSpec plus Harness-owned run and model characteristics."""

    model_config = ConfigDict(populate_by_name=True)

    system_prompt: str | list[str] | None = None
    toolset_instructions: bool = True
    cold_start_filter: ColdStartFilterConfiguration | None = Field(default_factory=ColdStartFilterConfiguration)
    usage_limits: UsageLimits = Field(default_factory=_default_usage_limits)
    model_characteristics: HarnessModelCharacteristics | None = None
    file_understanding: FileUnderstandingPolicy | None = Field(default=None, exclude_if=lambda value: value is None)
    reference_duplicate_images: bool = Field(default=False, exclude_if=lambda value: not value)

    def with_updates(
        self,
        updates: Mapping[str, object] | None = None,
        /,
        **overrides: object,
    ) -> Self:
        """Return a fully validated deep copy with selected top-level fields replaced."""

        requested: dict[str, object] = {}
        if updates is not None:
            if not isinstance(updates, Mapping) or not all(isinstance(key, str) for key in updates):
                raise TypeError("updates must be a mapping with string keys")
            requested.update(updates)
        for key, value in overrides.items():
            if key in requested:
                raise ValueError(f"AgentSpec update field {key!r} was supplied more than once")
            requested[key] = value

        fields = type(self).model_fields
        aliases = {field.alias: name for name, field in fields.items() if field.alias is not None}
        replacements: dict[str, object] = {}
        sources: dict[str, str] = {}
        for key, value in requested.items():
            field_name = key if key in fields else aliases.get(key)
            if field_name is None:
                raise ValueError(f"AgentSpec has no updateable field {key!r}")
            previous = sources.get(field_name)
            if previous is not None:
                raise ValueError(f"AgentSpec field {field_name!r} was supplied through both {previous!r} and {key!r}")
            sources[field_name] = key
            replacements[field_name] = value

        values = {name: deepcopy(getattr(self, name)) for name in fields}
        values.update({name: deepcopy(value) for name, value in replacements.items()})
        return type(self).model_validate(values)

    @classmethod
    def model_json_schema_with_capabilities(
        cls,
        custom_capability_types: Sequence[type[AbstractCapability[Any]]] = (),
        capability_namespace: CapabilityNamespace | None = None,
        custom_provider_types: Sequence[type[Provider[Any]]] = (),
    ) -> dict[str, Any]:
        """Include Harness model characteristics in the native strict AgentSpec schema."""
        schema = super().model_json_schema_with_capabilities(
            (*first_party_declarative_capability_types(), *custom_capability_types),
            capability_namespace=capability_namespace,
            custom_provider_types=custom_provider_types,
        )
        definitions = schema.setdefault("$defs", {})
        model_characteristics_schema = HarnessModelCharacteristics.model_json_schema()
        definitions.update(model_characteristics_schema.pop("$defs", {}))
        definitions["HarnessModelCharacteristics"] = model_characteristics_schema
        schema["properties"]["system_prompt"] = {
            "anyOf": [
                {"type": "string"},
                {"items": {"type": "string"}, "type": "array"},
                {"type": "null"},
            ],
            "default": None,
        }
        schema["properties"]["toolset_instructions"] = {
            "type": "boolean",
            "default": True,
        }
        definitions["ColdStartFilterConfiguration"] = ColdStartFilterConfiguration.model_json_schema()
        schema["properties"]["cold_start_filter"] = {
            "anyOf": [
                {"$ref": "#/$defs/ColdStartFilterConfiguration"},
                {"type": "null"},
            ],
            "default": ColdStartFilterConfiguration().model_dump(mode="json"),
        }
        usage_limits_schema = TypeAdapter(UsageLimits).json_schema()
        usage_limits_schema["default"] = TypeAdapter(UsageLimits).dump_python(
            _default_usage_limits(),
            mode="json",
        )
        schema["properties"]["usage_limits"] = usage_limits_schema
        schema["properties"]["model_characteristics"] = {
            "anyOf": [
                {"$ref": "#/$defs/HarnessModelCharacteristics"},
                {"type": "null"},
            ],
            "default": None,
        }
        schema["properties"]["reference_duplicate_images"] = {"type": "boolean", "default": False}
        return schema


__all__ = [
    "AgentSpec",
    "AudioInputPolicy",
    "FileUnderstandingPolicy",
    "HarnessModelCharacteristics",
    "ImageInputPolicy",
    "MediaProfileOverride",
    "ModelCapability",
    "UrlInputSupport",
    "VideoInputPolicy",
    "VideoUrlType",
]

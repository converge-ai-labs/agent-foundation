from __future__ import annotations

import asyncio
import io

import a13n_harness.toolsets.file_media as file_media_module
import pytest
from a13n_harness.toolsets import (
    AUDIO_UNDERSTANDING_MODEL_ENV,
    IMAGE_UNDERSTANDING_MODEL_ENV,
    VIDEO_UNDERSTANDING_MODEL_ENV,
    AgentMediaUnderstandingProvider,
    MediaUnderstandingError,
    MediaUnderstandingRequest,
)
from PIL import Image
from pydantic import ValidationError
from pydantic_ai import BinaryContent
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, SystemPromptPart, TextPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("kind", "media_type", "model_environment"),
    (
        ("image", "image/png", IMAGE_UNDERSTANDING_MODEL_ENV),
        ("video", "video/mp4", VIDEO_UNDERSTANDING_MODEL_ENV),
        ("audio", "audio/mpeg", AUDIO_UNDERSTANDING_MODEL_ENV),
    ),
)
async def test_environment_provider_runs_default_agent_for_each_media_kind(
    kind: str,
    media_type: str,
    model_environment: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[ModelMessage]] = []

    def understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append(messages)
        assert info.model_settings is not None
        assert info.model_settings["temperature"] == 0.1
        return ModelResponse(
            parts=[TextPart(f"understood {kind}")],
            model_name=f"{kind}-model",
            provider_name="function",
            usage=RequestUsage(input_tokens=7, output_tokens=2, output_audio_tokens=4),
        )

    selected: list[str] = []
    model = FunctionModel(understand)

    def infer_model(model_key: str):
        selected.append(model_key)
        return model

    monkeypatch.setattr(file_media_module, "infer_model", infer_model)
    provider = AgentMediaUnderstandingProvider.from_environment({model_environment: f"test:{kind}-model"})

    assert provider is not None
    source_bytes = b"media-bytes"
    if kind == "image":
        with Image.new("RGB", (16, 16), "red") as image:
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            source_bytes = buffer.getvalue()
    result = await provider.understand(
        MediaUnderstandingRequest(
            kind=kind,
            media_type=media_type,
            source_name=f"sample.{kind}",
            source_bytes=source_bytes,
        )
    )

    assert selected == [f"test:{kind}-model"]
    assert result.text == f"understood {kind}"
    assert len(result.usage) == 1
    assert result.usage[0].product == model.model_name
    assert {measure.unit: measure.quantity for measure in result.usage[0].measures} == {
        "requests": 1,
        "input_tokens": 7,
        "output_tokens": 2,
        "output_audio_tokens": 4,
    }
    binary = _binary_content(calls[0])
    assert binary.data == source_bytes
    assert binary.media_type == media_type
    system_prompt = next(
        part.content
        for message in calls[0]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, SystemPromptPart)
    )
    assert "<anti-hallucination>" in system_prompt
    default_instruction = next(
        item
        for message in calls[0]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, list)
        for item in part.content
        if isinstance(item, str)
    )
    assert "Unclear or Omitted" in default_instruction


async def test_default_agent_retries_invalid_output_within_its_own_budget() -> None:
    calls = 0

    def understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        del messages, info
        calls += 1
        return ModelResponse(parts=[TextPart("   " if calls < 3 else "valid analysis")])

    provider = AgentMediaUnderstandingProvider(models={"image": FunctionModel(understand)})
    result = await provider.understand(
        MediaUnderstandingRequest(
            kind="image",
            media_type="image/png",
            source_name="sample.png",
            source_bytes=b"media-bytes",
        )
    )

    assert result.text == "valid analysis"
    assert calls == 3


async def test_default_agent_maps_timeout_without_fabricating_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    exited = 0

    class CleanupFailingFunctionModel(FunctionModel):
        async def __aexit__(self, *args):
            nonlocal exited
            exited += 1
            await super().__aexit__(*args)
            raise RuntimeError("cleanup failed")

    async def understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del messages, info
        started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    # The model never answers, so the budget only needs to outlast agent setup on a loaded machine.
    monkeypatch.setitem(file_media_module._TIMEOUT_SECONDS_BY_KIND, "image", 0.05)
    provider = AgentMediaUnderstandingProvider(models={"image": CleanupFailingFunctionModel(understand)})

    with pytest.raises(MediaUnderstandingError) as exc_info:
        await provider.understand(
            MediaUnderstandingRequest(
                kind="image",
                media_type="image/png",
                source_name="sample.png",
                source_bytes=b"media-bytes",
            )
        )

    assert started.is_set()
    assert exc_info.value.code == "media_understanding_timeout"
    assert len(exc_info.value.usage) == 1
    assert exc_info.value.usage[0].cost is None
    assert dict((m.unit, m.quantity) for m in exc_info.value.usage[0].measures) == {"requests": 1}
    assert exited == 1


async def test_default_agent_preserves_external_cancellation_and_closes_model() -> None:
    started = asyncio.Event()
    entered = 0
    exited = 0

    class LifecycleFunctionModel(FunctionModel):
        async def __aenter__(self):
            nonlocal entered
            entered += 1
            return await super().__aenter__()

        async def __aexit__(self, *args):
            nonlocal exited
            exited += 1
            await super().__aexit__(*args)
            raise RuntimeError("cleanup failed")

    async def understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del messages, info
        started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    provider = AgentMediaUnderstandingProvider(models={"image": LifecycleFunctionModel(understand)})
    task = asyncio.create_task(
        provider.understand(
            MediaUnderstandingRequest(
                kind="image",
                media_type="image/png",
                source_name="sample.png",
                source_bytes=b"media-bytes",
            )
        )
    )
    await started.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert entered == 1
    assert exited == 1


def test_environment_provider_maps_invalid_model_selection_to_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reject_model(model_key: str):
        del model_key
        raise ValueError("invalid model")

    monkeypatch.setattr(file_media_module, "infer_model", reject_model)

    with pytest.raises(MediaUnderstandingError) as exc_info:
        AgentMediaUnderstandingProvider.from_environment(
            {IMAGE_UNDERSTANDING_MODEL_ENV: "invalid:model"},
            kind="image",
        )

    assert exc_info.value.code == "media_understanding_configuration_invalid"


def _binary_content(messages: list[ModelMessage]) -> BinaryContent:
    return next(
        item
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, list)
        for item in part.content
        if isinstance(item, BinaryContent)
    )


@pytest.mark.parametrize(
    "kind,maximum", [("image", 100 * 1024 * 1024), ("audio", 16 * 1024 * 1024), ("video", 16 * 1024 * 1024)]
)
@pytest.mark.parametrize("extra", [0, 1])
def test_media_request_validates_kind_specific_source_limit(kind, maximum, extra):
    data = b"x" * (maximum + extra)
    arguments = dict(kind=kind, media_type=f"{kind}/test", source_name="media", source_bytes=data)
    if extra:
        with pytest.raises(ValidationError):
            MediaUnderstandingRequest(**arguments)
    else:
        request = MediaUnderstandingRequest(**arguments)
        assert request.source_bytes is data
        assert MediaUnderstandingRequest.model_validate(request).source_bytes is data

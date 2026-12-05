from __future__ import annotations

import io
import json
from wave import open as open_wave

import pytest
from PIL import Image
from pydantic_ai import Agent, BinaryContent
from pydantic_ai.exceptions import ModelFeatureUnsupportedError, ModelHTTPError
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from scripts import probe_model_media as media_probe

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("slot", media_probe.SLOTS)
@pytest.mark.parametrize(
    ("result", "status"),
    [
        ("RED", "read"),
        ("NO_FILE", "ignored"),
        ("I am unsure", "inconclusive"),
        (ModelFeatureUnsupportedError("fixture", "image", "adapter denies image"), "rejected_by_adapter"),
        (ModelHTTPError(400, "fixture", body={"message": "unsupported image format"}), "rejected_by_provider"),
        (ModelHTTPError(415, "fixture"), "rejected_by_provider"),
        (ModelHTTPError(400, "fixture", body={"message": "invalid sampling setting"}), "inconclusive"),
        (ModelHTTPError(401, "fixture", body={"message": "secret"}), "inconclusive"),
        (ModelHTTPError(429, "fixture"), "inconclusive"),
        (ModelHTTPError(503, "fixture"), "inconclusive"),
        (TimeoutError(), "inconclusive"),
    ],
)
async def test_probe_classifies_native_slots(slot, result, status):
    image = BinaryContent(b"synthetic image", media_type="image/png")
    calls = []

    def reply(messages, _info):
        calls.append(messages)
        if isinstance(result, Exception):
            raise result
        return ModelResponse(parts=[TextPart(result)])

    model = FunctionModel(reply)
    assert await media_probe.probe(Agent(model, retries=0), model, slot, image, "Name the color.", "red") == status
    (history,) = calls
    parts = [part for message in history if isinstance(message, ModelRequest) for part in message.parts]
    if slot == "tool_return":
        assert any(isinstance(part, ToolReturnPart) and part.content == image for part in parts)
        assert any(isinstance(part, UserPromptPart) and "Name the color." in part.content for part in parts)
    else:
        assert any(isinstance(part, UserPromptPart) and image in part.content for part in parts)


async def test_probe_detects_tool_file_replaced_before_provider_call():
    def unexpected(*_):
        pytest.fail("unsupported file should not be sent to the provider")

    model = FunctionModel(unexpected, profile={"supported_image_media_types": frozenset()})
    file = BinaryContent(b"synthetic image", media_type="image/png")
    assert await media_probe.probe(Agent(model), model, "tool_return", file, "Name the color.", "red") == (
        "rejected_by_adapter"
    )


@pytest.mark.parametrize("kind", media_probe.FORMATS)
def test_probe_fixtures_are_tiny_and_have_native_bytes(kind):
    file, question, answer = media_probe.fixture(kind)
    assert 0 < len(file.data) < 200_000
    assert answer.casefold() not in question.casefold()
    if file.is_image:
        with Image.open(io.BytesIO(file.data)) as decoded:
            assert decoded.size == (160, 64)
            assert decoded.format == kind
    elif kind == "PDF":
        assert file.data.startswith(b"%PDF-1.4\n")
        assert file.data.index(b"xref\n") == int(file.data.split(b"startxref\n")[1].splitlines()[0])
    elif kind == "WAV":
        with open_wave(io.BytesIO(file.data), "rb") as decoded:
            assert decoded.getframerate() == 8000
    else:
        assert file.data.startswith(b"\xff\xe3")


async def test_report_contains_no_provider_error_key_or_endpoint(monkeypatch):
    key = "test-key-secret"
    endpoint = "https://secret.gateway.example/"

    def reply(*_):
        raise ModelHTTPError(401, "fixture", body=f"sensitive error: {key} at {endpoint}")

    async def build(*_args, **kwargs):
        assert kwargs["base_url"] == endpoint and kwargs["http_retry"] is None
        return FunctionModel(reply)

    monkeypatch.setattr(media_probe, "build_api_key_model", build)
    monkeypatch.setattr(media_probe, "FORMATS", ("PNG",))
    report = await media_probe.run("openai-responses:fixture", key, endpoint)
    assert report["matrix"] == {"PNG": {"user_prompt": "inconclusive", "tool_return": "inconclusive"}}
    encoded = json.dumps(report)
    assert all(value not in encoded for value in (key, endpoint, "sensitive error"))

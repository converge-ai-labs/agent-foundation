from __future__ import annotations

import json

import pytest
from a13n_harness import AgentSpec, HarnessModelCharacteristics, ModelCapability


@pytest.mark.parametrize(
    "capabilities",
    [(), (ModelCapability.VIDEO_UNDERSTANDING,), tuple(ModelCapability)],
)
def test_capabilities_have_canonical_json_without_changing_python_sets(capabilities):
    characteristics = HarnessModelCharacteristics(capabilities=frozenset(capabilities))
    expected = sorted(capability.value for capability in capabilities)

    assert characteristics.model_dump()["capabilities"] == frozenset(capabilities)
    assert isinstance(characteristics.model_dump()["capabilities"], frozenset)
    assert characteristics.model_dump(mode="json")["capabilities"] == expected
    assert json.loads(characteristics.model_dump_json())["capabilities"] == expected
    restored = HarnessModelCharacteristics.model_validate_json(characteristics.model_dump_json())
    assert restored == characteristics
    assert restored.model_dump_json() == characteristics.model_dump_json()
    spec = AgentSpec(model_characteristics=characteristics)
    assert spec.model_dump(mode="json")["model_characteristics"]["capabilities"] == expected


def test_capabilities_json_order_is_independent_of_set_iteration_order():
    # Set iteration order follows the hash seed; an explicitly unsorted input makes this check deterministic.
    unsorted = HarnessModelCharacteristics.model_construct(capabilities=list(reversed(ModelCapability)))

    assert json.loads(unsorted.model_dump_json())["capabilities"] == sorted(
        capability.value for capability in ModelCapability
    )


def test_media_profile_omission_and_explicit_empty_set():
    from a13n_harness import MediaProfileOverride
    from a13n_harness.media_profile import apply_media_profile
    from pydantic_ai.profiles import ModelProfile

    omitted = HarnessModelCharacteristics()
    assert "media_profile" not in omitted.model_dump()
    assert omitted.model_dump_json() == HarnessModelCharacteristics(media_profile=None).model_dump_json()
    assert omitted.model_dump_json() == (
        '{"capabilities":[],"context_window_tokens":null,'
        '"proactive_context_management_threshold":0.65,"compact_threshold":0.9}'
    )
    override = MediaProfileOverride(
        supports_audio_file_input=False,
        supported_image_media_types=frozenset(),
        supported_document_media_types=frozenset({"text/plain", "application/pdf"}),
    )
    characteristics = HarnessModelCharacteristics(media_profile=override)
    dumped = characteristics.model_dump(mode="json")
    assert dumped["media_profile"]["supported_image_media_types"] == []
    assert dumped["media_profile"]["supported_document_media_types"] == ["application/pdf", "text/plain"]
    assert HarnessModelCharacteristics.model_validate(dumped) == characteristics
    base = ModelProfile(
        supports_video_input=True, supports_audio_file_input=True, supported_image_media_types={"image/png"}
    )
    assert apply_media_profile(base, None) is base
    merged = apply_media_profile(base, override)
    assert merged["supports_video_input"] is True
    assert merged["supports_audio_file_input"] is False
    assert merged["supported_image_media_types"] == frozenset()
    assert base["supported_image_media_types"] == {"image/png"}

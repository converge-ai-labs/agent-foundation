from __future__ import annotations

from typing import Self

import pytest
from a13n_harness import DefinitionError
from a13n_harness.tools import HarnessToolMetadata, ToolOutputPolicy
from a13n_harness.tools.metadata import normalize_harness_tool_metadata
from pydantic import ValidationError


def test_harness_tool_metadata_is_detached_and_normalized() -> None:
    policy = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=1024)
    metadata = normalize_harness_tool_metadata(
        {
            "tool_id": " files.read ",
            "output_policy": policy.model_dump(),
            "superseded_by_tool_ids": [" tools.shell "],
        }
    )

    assert isinstance(metadata, HarnessToolMetadata)
    assert metadata.tool_id == "files.read"
    assert metadata.output_policy is not policy
    assert metadata.superseded_by_tool_ids == frozenset({"tools.shell"})


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        {"tool_id": " ", "output_policy": {"max_inline_bytes": 1, "max_output_bytes": 1}},
        {"tool_id": "x", "output_policy": {"max_inline_bytes": 2, "max_output_bytes": 1}},
        {"tool_id": "x", "output_policy": {}, "unexpected": True},
    ],
)
def test_invalid_reserved_metadata_fails_instead_of_downgrading(value: object) -> None:
    with pytest.raises(DefinitionError) as exc_info:
        normalize_harness_tool_metadata(value)
    assert exc_info.value.code == "tool_metadata_invalid"


def test_tool_cannot_declare_self_supersession() -> None:
    with pytest.raises(DefinitionError) as exc_info:
        HarnessToolMetadata(
            tool_id="files.read",
            output_policy=ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=1024),
            superseded_by_tool_ids=frozenset({"files.read"}),
        )

    assert exc_info.value.code == "tool_supersession_self_reference"


def test_output_policy_requires_finite_ordered_limits() -> None:
    with pytest.raises(ValidationError):
        ToolOutputPolicy(max_inline_bytes=1024, max_output_bytes=128)


def test_exact_metadata_normalization_reuses_output_policy() -> None:
    supplied = ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=1024)
    metadata = HarnessToolMetadata(tool_id="files.read", output_policy=supplied)
    assert metadata.output_policy is not supplied
    assert normalize_harness_tool_metadata(metadata) is metadata
    assert normalize_harness_tool_metadata(metadata).output_policy is metadata.output_policy


@pytest.mark.anyio
async def test_harness_tool_reuses_method_schema_without_retaining_instances(monkeypatch: pytest.MonkeyPatch) -> None:
    import gc
    import weakref

    from a13n_harness.tools.metadata import HarnessTool
    from pydantic_ai import _function_schema

    calls = 0
    original = _function_schema.function_schema

    def counted_schema(*args: object, **kwargs: object) -> _function_schema.FunctionSchema:
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(_function_schema, "function_schema", counted_schema)

    class SampleToolset:
        def __init__(self, prefix: str) -> None:
            self.prefix = prefix

        async def echo(self, text: str) -> str:
            """Return prefixed text."""
            return f"{self.prefix}:{text}"

    metadata = HarnessToolMetadata(
        tool_id="sample.echo",
        output_policy=ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=1024),
    )

    first_owner = SampleToolset("one")
    first_ref = weakref.ref(first_owner)
    first_tool = HarnessTool(first_owner.echo, harness_metadata=metadata, name="echo")
    assert calls == 1
    assert await first_tool.function_schema.call({"text": "a"}, None) == "one:a"  # type: ignore[arg-type]
    first_tool.function_schema.json_schema["x-mutated"] = True

    del first_tool
    del first_owner
    gc.collect()
    assert first_ref() is None

    second_owner = SampleToolset("two")
    second_tool = HarnessTool(second_owner.echo, harness_metadata=metadata, name="echo")
    assert calls == 1
    assert "x-mutated" not in second_tool.function_schema.json_schema
    assert await second_tool.function_schema.call({"text": "b"}, None) == "two:b"  # type: ignore[arg-type]

    unbound_ref = weakref.ref(SampleToolset.echo)
    cls_ref = weakref.ref(SampleToolset)
    del second_tool
    del second_owner
    del SampleToolset
    gc.collect()
    assert unbound_ref() is None
    assert cls_ref() is None


@pytest.mark.anyio
async def test_harness_tool_method_schema_isolates_subclasses_returning_self() -> None:
    from a13n_harness.tools.metadata import HarnessTool
    from pydantic import BaseModel

    class BasePayload(BaseModel):
        kind: str = "base"

        def clone(self) -> Self:
            return self

        @classmethod
        async def label(cls) -> str:
            return cls.__name__

    class ChildPayload(BasePayload):
        extra: int = 1

    metadata = HarnessToolMetadata(
        tool_id="sample.clone",
        output_policy=ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=1024),
    )
    base_tool = HarnessTool(BasePayload().clone, harness_metadata=metadata)
    child_tool = HarnessTool(ChildPayload().clone, harness_metadata=metadata)
    assert "extra" not in base_tool.function_schema.return_schema.get("properties", {})
    assert "extra" in child_tool.function_schema.return_schema.get("properties", {})

    base_cls_tool = HarnessTool(BasePayload.label, harness_metadata=metadata)
    child_cls_tool = HarnessTool(ChildPayload.label, harness_metadata=metadata)
    assert await base_cls_tool.function_schema.call({}, None) == "BasePayload"  # type: ignore[arg-type]
    assert await child_cls_tool.function_schema.call({}, None) == "ChildPayload"  # type: ignore[arg-type]

"""Validate emitted wire events against the frozen, closed AG-UI 1.0 contract."""

import json
from pathlib import Path

import pytest
from a13n_stream_protocol import HarnessAguiObserver
from jsonschema import Draft202012Validator


def _event_type_const(defs: dict, ref: str) -> str | None:
    name = ref.removeprefix("#/$defs/")
    definition = defs.get(name)
    if not isinstance(definition, dict):
        return None
    for branch in (definition, *definition.get("allOf", ())):
        props = branch.get("properties") if isinstance(branch, dict) else None
        if isinstance(props, dict) and isinstance(props.get("type"), dict) and "const" in props["type"]:
            return props["type"]["const"]
    return None


@pytest.fixture(scope="session")
def wire_validator():
    schema = json.loads((Path(__file__).parent / "fixtures/agui-1.0/schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    defs = schema.get("$defs", {})
    refs_by_type: dict[str, str] = {}
    for branch in defs.get("Event", {}).get("oneOf", ()):
        ref = branch.get("$ref")
        event_type = _event_type_const(defs, ref) if isinstance(ref, str) else None
        if event_type is not None:
            refs_by_type[event_type] = ref

    fallback: Draft202012Validator | None = None
    by_type: dict[str, Draft202012Validator] = {}
    seen: set[str] = set()

    def validate(payload: dict) -> None:
        nonlocal fallback
        key = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if key in seen:
            return
        event_type = payload.get("type") if isinstance(payload, dict) else None
        if isinstance(event_type, str) and event_type in refs_by_type:
            validator = by_type.get(event_type)
            if validator is None:
                subschema = {
                    "$schema": schema["$schema"],
                    "$id": schema["$id"],
                    "$ref": refs_by_type[event_type],
                    "$defs": defs,
                }
                validator = Draft202012Validator(subschema)
                by_type[event_type] = validator
        else:
            if fallback is None:
                fallback = Draft202012Validator(schema)
            validator = fallback
        validator.validate(payload)
        seen.add(key)

    return validate


@pytest.fixture(autouse=True)
def validate_emitted_wire(monkeypatch, wire_validator):
    observe = HarnessAguiObserver.observe

    def validated(self, item):
        events = observe(self, item)
        for event in events:
            wire_validator(event.model_dump(mode="json", by_alias=True))
        return events

    monkeypatch.setattr(HarnessAguiObserver, "observe", validated)

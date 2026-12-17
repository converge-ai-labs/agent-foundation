"""Regression: Service must not publish rounded Pydantic integer bounds."""

import json
from copy import deepcopy
from functools import partial
from pathlib import Path

import pytest
from a13n_envd_client.eip.v1.models import SessionLifecyclePolicy
from a13n_service.app import contract
from a13n_service.runs.environments.project_files import Browse
from a13n_service.runs.stream import frames_schema
from a13n_service.runs.thread_stream import frames_schema as thread_frames_schema
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

UINT64_MAX = 2**64 - 1
INT64_MAX = 2**63 - 1
PROTO = Path(__file__).resolve().parents[2] / "proto/a13n-service"


def lifecycle_bounds(schemas):
    fields = schemas["SessionLifecyclePolicy"]["properties"]
    return fields["idle_timeout_ms"], fields["max_lifetime_ms"]["anyOf"][0]


def test_published_integer_bounds_match_runtime_and_stream():
    schemas = json.loads((PROTO / "openapi.json").read_text())["components"]["schemas"]
    stream = json.loads((PROTO / "session-stream.schema.json").read_text())
    assert frames_schema() == stream
    assert thread_frames_schema() == json.loads((PROTO / "thread-stream.schema.json").read_text())
    for field, source in zip(lifecycle_bounds(schemas), lifecycle_bounds(stream["$defs"]), strict=True):
        assert type(field["maximum"]) is type(source["maximum"]) is int
        assert field["maximum"] == source["maximum"] == UINT64_MAX
        assert field["minimum"] == source["minimum"] == 1
    offset = schemas["Browse"]["properties"]["offset"]
    assert type(offset["maximum"]) is int and offset["maximum"] == INT64_MAX

    for name in ("idle_timeout_ms", "max_lifetime_ms"):
        for value in (1, UINT64_MAX):
            SessionLifecyclePolicy(**{"idle_timeout_ms": 1, name: value})
        for value in (0, UINT64_MAX + 1, 1.0, True):
            with pytest.raises(ValidationError):
                SessionLifecyclePolicy(**{"idle_timeout_ms": 1, name: value})
    assert SessionLifecyclePolicy(idle_timeout_ms=1, max_lifetime_ms=None).max_lifetime_ms is None


def integer_bounds(document):
    schemas = document["components"]["schemas"]
    return *lifecycle_bounds(schemas), schemas["Browse"]["properties"]["offset"]


def test_service_openapi_restores_exact_integer_bounds_and_serializes_them(monkeypatch):
    # The standalone app has none of the operations in the Service HTTP metadata allowlists.
    monkeypatch.setattr("a13n_service.infra.http._RATE_LIMITED", set())
    monkeypatch.setattr("a13n_service.infra.http._SAFE_REPEAT_POSTS", set())
    app = FastAPI()
    app.openapi = partial(contract, app, locally_authenticated=())

    @app.post("/lifecycle")
    def lifecycle(policy: SessionLifecyclePolicy) -> SessionLifecyclePolicy:
        return policy

    @app.post("/browse")
    def browse(request: Browse) -> Browse:
        return request

    with monkeypatch.context() as patch:
        patch.setattr("a13n_service.app.preserve_integer_schema_bounds", lambda *_: None)
        rounded = app.openapi()
    app.openapi_schema = None
    corrected = app.openapi()
    for raw, exact, maximum in zip(
        integer_bounds(rounded), integer_bounds(corrected), (UINT64_MAX, UINT64_MAX, INT64_MAX), strict=True
    ):
        assert type(raw["maximum"]) is float and raw["maximum"] == float(maximum)
        assert type(exact["maximum"]) is int and exact["maximum"] == maximum
        raw["maximum"] = maximum
    assert json.dumps(rounded, sort_keys=True) == json.dumps(corrected, sort_keys=True)

    response = TestClient(app).get("/openapi.json")
    assert response.status_code == 200
    assert json.dumps(response.json(), sort_keys=True) == json.dumps(corrected, sort_keys=True)


def test_integer_restoration_preserves_ordinary_and_fractional_constraints():
    from a13n_service.infra.openapi_precision import _restore_integer_bounds

    source = {
        "properties": {
            "large": {"type": "integer", "maximum": 9007199254740993},
            "small": {"type": "integer", "minimum": 1, "maximum": 100},
            "ratio": {"type": "number", "multipleOf": 0.125},
        }
    }
    target = deepcopy(source)
    target["properties"]["large"]["maximum"] = float(9007199254740993)
    target["properties"]["small"]["minimum"] = 1.0
    target["properties"]["small"]["maximum"] = 100.0
    _restore_integer_bounds(source, target)
    assert target["properties"]["large"]["maximum"] == 9007199254740993
    assert target["properties"]["small"]["minimum"] == 1
    assert target["properties"]["small"]["maximum"] == 100
    assert target["properties"]["ratio"]["multipleOf"] == 0.125
    with pytest.raises(ValueError, match="lost numeric"):
        _restore_integer_bounds({"maximum": UINT64_MAX}, {})
    with pytest.raises(ValueError, match="array changed"):
        _restore_integer_bounds([1], [])


def test_failed_restoration_does_not_leave_unrepaired_cache(monkeypatch):
    app = FastAPI()

    def fail(*_):
        raise ValueError("no authority")

    monkeypatch.setattr("a13n_service.app.preserve_integer_schema_bounds", fail)
    with pytest.raises(ValueError, match="no authority"):
        contract(app, locally_authenticated=())
    assert app.openapi_schema is None

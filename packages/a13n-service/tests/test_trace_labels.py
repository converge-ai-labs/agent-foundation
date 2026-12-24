"""Business label projection stays bounded, queryable and independent of tenant correlation."""

import pytest
from a13n_service.infra.telemetry import attempt_observation
from a13n_service.runs.traces import parse_attribute_selectors


def test_labels_project_only_exact_safe_queryable_values():
    labels = {
        "order_id": "order:123",
        "": "empty-key",
        "empty": "",
        "password": "keep-private",
        "note": "Bearer secret-credential",
        "bad:key": "unselectable",
        "x" * 119: "too-long-key",
        "unicode": "界" * 86,
        "control": "bad\x00value",
        "surrogate": "\ud800",
        "a13n.observation.metadata.organization_id": "spoof",
        "edge": "界" * 85,
    }
    context = attempt_observation(
        organization_id="org_original",
        workspace_id="ws_original",
        session_id="ses_original",
        thread_id="thr_original",
        run_id="run_original",
        run_attempt_id="att_original",
        agent_id="ap_original",
        agent_revision_id=None,
        labels=labels,
    )
    assert context.name == "a13n_service.attempt"
    assert context.labels == ("a13n-service", "snapshot")
    assert context.root_attributes == {
        "run.label.order_id": "order:123",
        "run.label.empty": "",
        "run.label.a13n.observation.metadata.organization_id": "spoof",
        "run.label.edge": "界" * 85,
    }
    assert context.metadata["organization_id"] == "org_original"
    assert all(not key.startswith("run.label.") for key in context.metadata)
    for key, value in context.root_attributes.items():
        assert parse_attribute_selectors([f"{key}:{value}"]) == {key: value}
    labels["order_id"] = "changed"
    assert context.root_attributes["run.label.order_id"] == "order:123"


@pytest.mark.parametrize(("count", "skip_entries"), [(0, False), (32, False), (34, False), (34, True)])
def test_label_bounds_fit_harness_context(count: int, skip_entries: bool) -> None:
    labels = {"bad:key": "unselectable", "password": "keep-private"} if skip_entries else {}
    labels.update({f"key{i}": "value" for i in range(count)})
    context = attempt_observation(
        organization_id="org",
        workspace_id="ws",
        session_id="ses",
        thread_id="thr",
        run_id="run",
        run_attempt_id="att",
        agent_id="ap",
        agent_revision_id="apr",
        labels=labels,
    )
    assert context.labels == ("a13n-service", "revision")
    assert context.root_attributes == {f"run.label.key{i}": "value" for i in range(min(count, 32))}

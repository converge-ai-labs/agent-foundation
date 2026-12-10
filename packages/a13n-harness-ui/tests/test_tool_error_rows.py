import json

from a13n_harness_ui.interactive.tool_rows import failure_reason


def test_failure_row_bounds_combined_field_and_diagnostic():
    error = {"code": "invalid", "details": {"field": "x" * 500, "hint": "y" * 1000}}
    assert len(failure_reason(json.dumps({"error": error}), "failed")) <= 240

"""Value predicates shared by Host observation input and trace enrichment."""

from __future__ import annotations

from math import isfinite


def is_utf8_text(value: object, max_bytes: int | None = None) -> bool:
    """Accept NUL-free UTF-8 text within the caller's optional byte limit."""
    if not isinstance(value, str) or "\x00" in value:
        return False
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return False
    return max_bytes is None or size <= max_bytes


def is_observation_scalar(value: object, max_string_bytes: int) -> bool:
    if isinstance(value, str):
        return is_utf8_text(value, max_string_bytes)
    return (
        isinstance(value, bool)
        or (isinstance(value, int) and -(2**63) <= value < 2**63)
        or (isinstance(value, float) and isfinite(value))
    )

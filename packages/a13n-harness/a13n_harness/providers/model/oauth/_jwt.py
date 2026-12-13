"""Unverified JWT payload inspection for tokens already trusted by their transport."""

from __future__ import annotations

import base64
import json


def jwt_payload(token: str) -> dict[str, object] | None:
    try:
        segment = token.split(".")[1]
        value = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (IndexError, ValueError):
        return None
    return value if isinstance(value, dict) else None

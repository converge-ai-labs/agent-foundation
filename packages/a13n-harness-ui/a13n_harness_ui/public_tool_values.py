"""Credential projection shared by live and saved tool output."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from a13n_harness._json import is_sensitive_key, redact_bearer

_SECRET_FIELDS = frozenset(
    {
        "access_token",
        "accesstoken",
        "api_key",
        "apikey",
        "authorization",
        "client_secret",
        "clientsecret",
        "cookie",
        "credentials",
        "environment",
        "env",
        "password",
        "private_key",
        "privatekey",
        "refresh_token",
        "refreshtoken",
        "secret",
        "token",
    }
)


_URL = re.compile(r"https?://[^\s<>\"'\\]+", re.IGNORECASE)


def _safe_url(value: str, *, structured: bool) -> str:
    try:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            return value
        if (
            structured
            or parts.username is not None
            or any(is_sensitive_key(unquote_plus(pair.partition("=")[0])) for pair in parts.query.split("&"))
        ):
            return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))
    except ValueError:
        return "[invalid URL]" if structured else "[REDACTED URL]"
    return value


def public_tool_value(value: Any, *, key: str = "", embedded_depth: int = 0) -> Any:
    key = key.lower().replace("-", "_")
    if key in _SECRET_FIELDS or is_sensitive_key(key, value=value):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {name: public_tool_value(item, key=name, embedded_depth=embedded_depth) for name, item in value.items()}
    if isinstance(value, list):
        return [public_tool_value(item, embedded_depth=embedded_depth) for item in value]
    if isinstance(value, str):
        if key in {"url", "uri"}:
            return _safe_url(value, structured=True)
        # MCP tools can return a JSON object as a text block or string-valued result.
        if (
            embedded_depth < 8
            and key in {"text", "content", "result", "value", "output"}
            and value.lstrip().startswith(("{", "["))
        ):
            try:
                parsed = json.loads(value)
            except (ValueError, RecursionError):
                pass
            else:
                return json.dumps(public_tool_value(parsed, embedded_depth=embedded_depth + 1), ensure_ascii=False)
        return _URL.sub(lambda match: _safe_url(match[0], structured=False), redact_bearer(value))
    return value

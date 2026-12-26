"""Shared inline and external egress token format."""

from pydantic import SecretStr


def secret_value(value: SecretStr) -> SecretStr:
    raw = value.get_secret_value()
    if not 1 <= len(raw.encode()) <= 8192 or any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise ValueError("Credential must contain 1 to 8192 UTF-8 bytes without control characters")
    return value

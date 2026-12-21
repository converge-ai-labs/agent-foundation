"""Canonical JSON chunks without full-document or large-string allocations."""

from __future__ import annotations

import json
from collections.abc import Iterator

# Keep the options fixed across calls. JSONEncoder creates traversal state per
# encode(), so concurrent checkpoints can share these without caching user data.
_ENCODERS = {
    sort_keys: json.JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=sort_keys, separators=(",", ":"))
    for sort_keys in (False, True)
}


def _encode(value: object, *, sort_keys: bool) -> bytes:
    return _ENCODERS[sort_keys].encode(value).encode()


def iter_json_chunks(value: object, *, sort_keys: bool) -> Iterator[bytes | memoryview]:
    if isinstance(value, str) and len(value) > 32_768:
        # Each code point is escaped independently; keep only the outer quotes.
        yield b'"'
        for offset in range(0, len(value), 32_768):
            yield memoryview(_encode(value[offset : offset + 32_768], sort_keys=sort_keys))[1:-1]
        yield b'"'
    elif isinstance(value, dict) and value and all(isinstance(key, str) for key in value):
        yield b"{"
        items = sorted(value.items()) if sort_keys else value.items()
        for index, (key, item) in enumerate(items):
            if index:
                yield b","
            yield from iter_json_chunks(key, sort_keys=sort_keys)
            yield b":"
            yield from iter_json_chunks(item, sort_keys=sort_keys)
        yield b"}"
    elif isinstance(value, (list, tuple)) and value:
        yield b"["
        for offset in range(0, len(value), 64):
            if offset:
                yield b","
            batch = value[offset : offset + 64]
            if all(
                not isinstance(item, (list, dict, tuple)) and (not isinstance(item, str) or len(item) <= 1024)
                for item in batch
            ):
                yield memoryview(_encode(batch, sort_keys=sort_keys))[1:-1]
            else:
                for index, item in enumerate(batch):
                    if index:
                        yield b","
                    yield from iter_json_chunks(item, sort_keys=sort_keys)
        yield b"]"
    else:
        yield _encode(value, sort_keys=sort_keys)

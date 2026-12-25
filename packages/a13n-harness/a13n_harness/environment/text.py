"""Shared bounded text patch semantics for filesystem adapters."""

import re
from collections.abc import Iterator

from a13n_harness.environment.models import EnvironmentError

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def iter_lf_lines(text: str) -> Iterator[str]:
    """Iterate LF-only lines without constructing per-file line collections."""
    start = 0
    while start < len(text):
        end = text.find("\n", start)
        if end < 0:
            yield text[start:]
            return
        yield text[start : end + 1]
        start = end + 1


def _split_lf_lines(text: str) -> list[str]:
    """Materialize bounded patch lines while preserving LF terminators."""
    return list(iter_lf_lines(text))


def apply_unified_diff(
    original: str,
    patch: str,
    *,
    max_result_bytes: int,
) -> tuple[str, int]:
    source = _split_lf_lines(original)
    patch_lines = _split_lf_lines(patch)
    output: list[str] = []
    source_index = 0
    index = 0
    hunks = 0
    while index < len(patch_lines):
        line = patch_lines[index]
        if line.startswith(("---", "+++")):
            index += 1
            continue
        match = _HUNK.match(line)
        if match is None:
            raise EnvironmentError("Unified diff contains an invalid hunk header.", code="environment_request_invalid")
        try:
            old_line, old_count, new_line, new_count = map(int, match.groups("1"))
        except ValueError as error:
            raise EnvironmentError("Unified diff range is invalid.", code="environment_request_invalid") from error
        # Empty ranges name the preceding line, not the first line of the range.
        old_start = old_line - 1 if old_count else old_line
        new_start = new_line - 1 if new_count else new_line
        if old_start < 0 or new_start < 0:
            raise EnvironmentError("Unified diff range is invalid.", code="environment_request_invalid")
        if old_start < source_index or old_start > len(source):
            raise EnvironmentError("Unified diff hunk is out of range.", code="environment_conflict")
        output.extend(source[source_index:old_start])
        if new_start != len(output):
            raise EnvironmentError("Unified diff output position is invalid.", code="environment_request_invalid")
        source_index = old_start
        index += 1
        hunks += 1
        while index < len(patch_lines) and not patch_lines[index].startswith("@@"):
            item = patch_lines[index]
            marker, content = item[:1], item[1:]
            if marker not in {" ", "-", "+"}:
                raise EnvironmentError("Unified diff line is invalid.", code="environment_request_invalid")
            index += 1
            if index < len(patch_lines) and patch_lines[index].rstrip("\r\n") == "\\ No newline at end of file":
                # Only LF is framing. A trailing CR belongs to the file.
                content = content.removesuffix("\n")
                index += 1
            if not content:
                raise EnvironmentError("Unified diff line is invalid.", code="environment_request_invalid")
            if marker != "+":
                if not content.endswith("\n") and source_index != len(source) - 1:
                    raise EnvironmentError("Misplaced end-of-file marker.", code="environment_request_invalid")
                if source_index >= len(source) or source[source_index] != content:
                    raise EnvironmentError("Unified diff source does not match.", code="environment_conflict")
                source_index += 1
            if marker != "-":
                output.append(content)
        if source_index != old_start + old_count or len(output) != new_start + new_count:
            raise EnvironmentError("Unified diff hunk counts do not match.", code="environment_request_invalid")
    if hunks == 0:
        raise EnvironmentError("Unified diff must contain at least one hunk.", code="environment_request_invalid")
    output.extend(source[source_index:])
    size = 0
    for number, item in enumerate(output, start=1):
        if number < len(output) and not item.endswith("\n"):
            raise EnvironmentError("Misplaced end-of-file marker.", code="environment_request_invalid")
        size += len(item.encode("utf-8"))
        if size > max_result_bytes:
            raise EnvironmentError("Patch result exceeds configured limit.", code="environment_too_large")
    return "".join(output), hunks

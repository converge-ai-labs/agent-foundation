"""Bounded UTF-8 text paging shared by Direct Local and the Guest file helper."""

import codecs
from typing import BinaryIO


class UnsupportedTextError(ValueError):
    pass


def read_text_stream(
    file: BinaryIO,
    line_offset: int,
    line_limit: int,
    max_line_length: int,
    max_bytes: int,
) -> tuple[str, int, bool, tuple[int, ...]]:
    # Even an unbounded source line retains at most one page's character prefix.
    max_line_length = min(max_line_length, max_bytes)

    def read_line() -> tuple[str, bool, bool] | None:
        decoder = codecs.getincrementaldecoder("utf-8")("strict")
        parts: list[str] = []
        captured = 0
        truncated = False
        saw_bytes = False

        def append_text(value: str) -> None:
            nonlocal captured, truncated
            if "\x00" in value:
                raise UnsupportedTextError("Text source contains NUL.")
            remaining = max(max_line_length - captured, 0)
            if remaining:
                parts.append(value[:remaining])
                captured += min(len(value), remaining)
            if len(value) > remaining:
                truncated = True

        def decode(data: bytes, *, final: bool) -> str:
            try:
                return decoder.decode(data, final=final)
            except UnicodeDecodeError as exc:
                raise UnsupportedTextError("Text source is not valid UTF-8.") from exc

        while True:
            raw = file.readline(65_536)
            if not raw:
                if not saw_bytes:
                    return None
                append_text(decode(b"", final=True))
                return "".join(parts), False, truncated
            saw_bytes = True
            terminated = raw.endswith(b"\n")
            content = raw[:-1] if terminated else raw
            append_text(decode(content, final=terminated))
            if terminated:
                return "".join(parts), True, truncated

    selected: list[str] = []
    selected_bytes = 0
    truncated_lines: list[int] = []
    line_index = 0
    while line_index < line_offset:
        if read_line() is None:
            return "", 0, False, ()
        line_index += 1

    while len(selected) < line_limit and selected_bytes < max_bytes:
        line = read_line()
        if line is None:
            return "".join(selected), len(selected), False, tuple(truncated_lines)
        preview, terminated, truncated = line
        encoded = preview.encode("utf-8")
        required = len(encoded) + int(terminated)
        if selected_bytes + required > max_bytes:
            if selected:
                # Leave the next whole line for the caller's next page.
                return "".join(selected), len(selected), True, tuple(truncated_lines)
            # Preserve LF and discard only a split code point at the byte bound.
            preview = encoded[: max_bytes - int(terminated)].decode("utf-8", errors="ignore")
            required = len(preview.encode("utf-8")) + int(terminated)
            truncated = True
        selected.append(preview + ("\n" if terminated else ""))
        selected_bytes += required
        if truncated:
            truncated_lines.append(line_index + 1)
        line_index += 1

    has_more = bool(file.read(1))
    return "".join(selected), len(selected), has_more, tuple(truncated_lines)

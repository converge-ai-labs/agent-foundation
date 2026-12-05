from __future__ import annotations

import pytest
from a13n_harness.providers.memory import FileFormat, MemoryStoreError, describe, validate_directory, validate_path

FORMAT = FileFormat(max_file_bytes=256, description_chars=20, frontmatter_bytes=64, path_bytes=16)


def test_valid_paths_are_canonical() -> None:
    for path in ("notes.md", "a/b/c.md", ".hidden", "café.md", "x" * 16):
        assert validate_path(path, FORMAT) == path


def test_paths_are_nfc_normalized() -> None:
    assert validate_path("café.md", FORMAT) == "café.md"


def test_invalid_paths_are_rejected() -> None:
    for path in (
        "",
        "/abs.md",
        "dir/",
        "a//b.md",
        "./a.md",
        "a/../b.md",
        "..",
        "a\\b.md",
        "tab\t.md",
        "nul\x00.md",
        "x" * 17,
    ):
        with pytest.raises(MemoryStoreError) as caught:
            validate_path(path, FORMAT)
        assert caught.value.code == "invalid_path", path


def test_path_limit_counts_utf8_bytes() -> None:
    with pytest.raises(MemoryStoreError):
        validate_path("é" * 9, FORMAT)


def test_directories_are_empty_or_end_with_a_slash() -> None:
    for path, expected in (("", ""), ("notes/", "notes/"), ("a/b/", "a/b/")):
        assert validate_directory(path, FORMAT) == expected


def test_invalid_directories_are_rejected() -> None:
    for path in ("notes", "/notes/", "a/../", "a//"):
        with pytest.raises(MemoryStoreError) as caught:
            validate_directory(path, FORMAT)
        assert caught.value.code == "invalid_path", path


def test_description_comes_from_frontmatter_or_the_first_line() -> None:
    for text, description in (
        ("---\ndescription: Tea preferences\n---\nlikes tea\n", "Tea preferences"),
        ("---\ntags: [a]\n---\n\n  first line  \nsecond\n", "first line"),
        ("---\n---\nbody\n", "body"),
        ("\n\nplain first line\n", "plain first line"),
        ("a very long first line that is cut\n", "a very long first li"),
        ("", None),
        ("---\ndescription: null\n---\n", None),
        ("---\r\ndescription: Tea preferences\r\n---\r\nlikes tea\r\n", "Tea preferences"),
        ("---\r\ntags: [a]\r\n---\r\n\r\n  first line  \r\nsecond\r\n", "first line"),
        ("---\r\n---\r\nbody\r\n", "body"),
        ("---\ndescription: Tea preferences\n---", "Tea preferences"),
        ("---\r\ndescription: Tea preferences\r\n---", "Tea preferences"),
    ):
        assert describe(text, FORMAT) == description, text


def test_invalid_files_are_rejected() -> None:
    for text, code in (
        ("x" * 257, "too_large"),
        ("---\ndescription: unclosed\n", "invalid_file"),
        ("---\n" + "k: v\n" * 20 + "---\n", "invalid_file"),
        ("---\n[unbalanced\n---\n", "invalid_file"),
        ("---\n- a list\n---\n", "invalid_file"),
        ("---\ndescription: 7\n---\n", "invalid_file"),
        ("---\ndescription: '   '\n---\n", "invalid_file"),
        ("---\ndescription: |\n  two\n  lines\n---\n", "invalid_file"),
        ("---\ndescription: longer than twenty characters\n---\n", "invalid_file"),
        ("---\r\ndescription: unclosed\r\n", "invalid_file"),
        ("---\r\n[unbalanced\r\n---\r\n", "invalid_file"),
        ("---\r\ndescription: Tea\r\n---suffix", "invalid_file"),
        ("---\r\n" + "k: v\r\n" * 20 + "---\r\n", "invalid_file"),
    ):
        with pytest.raises(MemoryStoreError) as caught:
            describe(text, FORMAT)
        assert caught.value.code == code, text


def test_crlf_frontmatter_limit_counts_the_original_utf8_bytes() -> None:
    for ending in ("", "\r\n"):
        text = f"---\r\ndescription: café\r\n---{ending}"
        size = len(text.encode())
        assert describe(text, FileFormat(frontmatter_bytes=size)) == "café"
        with pytest.raises(MemoryStoreError) as caught:
            describe(text, FileFormat(frontmatter_bytes=size - 1))
        assert caught.value.code == "invalid_file"

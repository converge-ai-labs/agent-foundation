"""Advisory matching against validated Harness tool arguments."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from pathlib import PurePosixPath
from typing import Any

from a13n_harness.capabilities._skill_policy import FilePathTrigger, ShellCommandTrigger, SkillTrigger, ToolTrigger
from a13n_harness.environment._mount_path import parse_mount_path
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.providers import BoundEnvironment

_FILE_ARGUMENTS = {
    "filesystem.view": "file_path",
    "filesystem.edit": "file_path",
    "filesystem.multi_edit": "file_path",
    "filesystem.write": "file_path",
    "filesystem.ls": "path",
    "filesystem.glob": "root",
    "filesystem.grep": "root",
    "environment.read_text": "path",
}
_ENV_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_REDIRECTION = re.compile(r"<<<|<<-?|>>|<>|[<>][&|]?")


def file_read_path(tool_id: str, args: Mapping[str, Any]) -> str | None:
    if tool_id in {"filesystem.view", "environment.read_text"}:
        path = args.get(_FILE_ARGUMENTS[tool_id])
        return path if isinstance(path, str) else None
    return None


def _file_paths(tool_id: str, args: Mapping[str, Any]) -> Iterator[str]:
    if key := _FILE_ARGUMENTS.get(tool_id):
        path = args.get(key, "." if key == "root" else None)
        if isinstance(path, str):
            yield path
    elif tool_id in {"filesystem.mkdir", "filesystem.remove"}:
        paths = args.get("paths")
        if isinstance(paths, (tuple, list)):
            yield from (path for path in paths if isinstance(path, str))
    elif tool_id in {"filesystem.move", "filesystem.copy"}:
        from a13n_harness.toolsets.files import FilePathPair

        pairs = args.get("pairs")
        if isinstance(pairs, (tuple, list)):
            for pair in pairs:
                if isinstance(pair, FilePathPair):
                    yield pair.src
                    yield pair.dst
                elif isinstance(pair, dict):
                    for key in ("src", "dst"):
                        if isinstance(path := pair.get(key), str):
                            yield path


def file_path_key(path: str, mount_path: str | None) -> str:
    return path.casefold() if mount_path is not None and parse_mount_path(mount_path).flavor == "windows" else path


def _command_segments(command: str) -> Iterator[list[str]]:
    """Tokenize literal POSIX calls, skipping redirects and literal here-doc bodies."""
    quote = word = redirect = ""
    in_word = quoted_word = False
    words: list[str] = []
    heredocs: list[tuple[str, bool]] = []

    def flush() -> None:
        nonlocal word, in_word, quoted_word, redirect
        if in_word:
            if redirect in {"<<", "<<-"}:
                heredocs.append((word, redirect == "<<-"))
            elif not redirect:
                words.append(word)
            word = redirect = ""
            in_word = quoted_word = False

    cursor = 0
    while cursor < len(command):
        char = command[cursor]
        cursor += 1
        if char == "\\" and quote != "'":
            if cursor < len(command):
                escaped = command[cursor]
                cursor += 1
                if escaped != "\n":
                    word += escaped
                    in_word = quoted_word = True
        elif quote:
            if char == quote:
                quote = ""
            else:
                word += char
        elif char in "'\"":
            quote = char
            in_word = quoted_word = True
        elif char == "#" and not in_word:
            newline = command.find("\n", cursor)
            cursor = len(command) if newline < 0 else newline
        elif char in "<>":
            if not redirect and not quoted_word and word.isascii() and word.isdecimal():
                word, in_word = "", False  # An adjacent file descriptor, not an argument.
            flush()
            operator = _REDIRECTION.match(command, cursor - 1)
            assert operator is not None
            redirect, cursor = operator.group(), operator.end()
        elif char.isspace() or char in ";&|":
            flush()
            if char in "\n;&|":
                if words:
                    yield words
                    words = []
                redirect = ""
                if char == "\n":
                    for delimiter, strip_tabs in heredocs:
                        while cursor < len(command):
                            newline = command.find("\n", cursor)
                            end = len(command) if newline < 0 else newline
                            line = command[cursor:end]
                            cursor = end + 1
                            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                                break
                    heredocs.clear()
        else:
            word += char
            in_word = True
    if not quote:
        flush()
        if words:
            yield words


def _shell_calls(command: str) -> Iterator[tuple[str, tuple[str, ...]]]:
    for words in _command_segments(command):
        index = 0
        while index < len(words) and _ENV_ASSIGNMENT.match(words[index]):
            index += 1
        if index < len(words) and words[index].rsplit("/", 1)[-1] == "env":
            index += 2 if words[index + 1 : index + 2] == ["--"] else 1
            while index < len(words) and _ENV_ASSIGNMENT.match(words[index]):
                index += 1
        if index < len(words) and words[index] == "command":
            index += 2 if words[index + 1 : index + 2] == ["--"] else 1
        if index < len(words):
            yield words[index].rsplit("/", 1)[-1], tuple(words[index + 1 : index + 5])


def matching_skills(
    rules: Mapping[str, tuple[SkillTrigger, ...]], environment: BoundEnvironment, tool_id: str, args: Mapping[str, Any]
) -> tuple[str, ...]:
    command = args.get("command")
    shell_calls = (
        tuple(_shell_calls(command)) if tool_id == "environment.shell_exec" and isinstance(command, str) else ()
    )
    paths = []
    for path in _file_paths(tool_id, args):
        try:
            paths.append(environment.select_files(path))
        except EnvironmentError:
            continue

    def matches(rule: SkillTrigger) -> bool:
        if isinstance(rule, ToolTrigger):
            pattern = rule.tool_id
            return tool_id.startswith(pattern[:-1]) if pattern.endswith((".*", "/*")) else tool_id == pattern
        if isinstance(rule, ShellCommandTrigger):
            return any(
                exe == rule.executable and parts[: len(rule.subcommands)] == rule.subcommands
                for exe, parts in shell_calls
            )
        if isinstance(rule, FilePathTrigger) and paths:
            try:
                pattern_path = environment.select_files(rule.path)
            except EnvironmentError:
                return False
            return any(
                candidate.resolved_path.mount_id == pattern_path.resolved_path.mount_id
                and PurePosixPath(file_path_key(candidate.resolved_path.path, candidate.mount_path)).full_match(
                    file_path_key(pattern_path.resolved_path.path, pattern_path.mount_path)
                )
                for candidate in paths
            )
        return False

    return tuple(name for name, triggers in rules.items() if any(matches(trigger) for trigger in triggers))

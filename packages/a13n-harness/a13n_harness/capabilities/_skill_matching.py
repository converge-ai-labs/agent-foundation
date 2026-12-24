"""Advisory matching against validated Harness tool arguments."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Hashable, Iterator, Mapping
from dataclasses import dataclass
from glob import translate
from pathlib import PurePosixPath
from types import MappingProxyType
from typing import Any

from a13n_harness.capabilities._skill_policy import (
    FilePathTrigger,
    ShellCommandTrigger,
    SkillTrigger,
    ToolGroupTrigger,
    ToolTrigger,
)
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.providers import BoundEnvironment, DeferredFilePath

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
_TOOL_SEPARATOR = re.compile(r"[./]")
_REDIRECTION = re.compile(r"<<<|<<-?|>>|<>|[<>][&|]?")


def file_read_path(tool_id: str, args: Mapping[str, Any]) -> str | None:
    if tool_id in {"filesystem.view", "environment.read_text"}:
        path = args.get(_FILE_ARGUMENTS[tool_id])
        return path if isinstance(path, str) else None
    return None


def _file_paths(tool_id: str, args: Mapping[str, Any]) -> Iterator[tuple[str, str | None]]:
    alias = args.get("alias")
    if key := _FILE_ARGUMENTS.get(tool_id):
        path = args.get(key, "." if key == "root" else None)
        if isinstance(path, str):
            yield path, alias
    elif tool_id in {"filesystem.mkdir", "filesystem.remove"}:
        paths = args.get("paths")
        if isinstance(paths, (tuple, list)):
            yield from ((path, alias) for path in paths if isinstance(path, str))
    elif tool_id in {"filesystem.move", "filesystem.copy"}:
        from a13n_harness.toolsets.files import FilePathPair

        pairs = args.get("pairs")
        if isinstance(pairs, (tuple, list)):
            for pair in pairs:
                if isinstance(pair, FilePathPair):
                    pair = pair.model_dump()
                if isinstance(pair, dict):
                    for key in ("src", "dst"):
                        if isinstance(path := pair.get(key), str):
                            yield path, pair.get(f"{key}_alias") if tool_id == "filesystem.copy" else alias


def file_path_key(path: str, path_style: str | None) -> str:
    return path.casefold() if path_style == "windows" else path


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


type _FileRouteSpace = tuple[str, bool]  # Mount ID and whether paths are mount-relative until activation.


def _resolved_file_path(
    environment: BoundEnvironment, path: str, alias: str | None
) -> tuple[_FileRouteSpace, str] | None:
    try:
        selection = environment.select_files(path, alias=alias)
    except EnvironmentError:
        return None
    resolved = selection.resolved_path
    if isinstance(resolved, DeferredFilePath):
        if resolved.relative_path is None:
            return None
        return (resolved.mount_id, True), file_path_key(f"/{resolved.relative_path}", selection.path_style)
    return (resolved.mount_id, False), file_path_key(resolved.path, selection.path_style)


def _glob_path(path: str) -> str:
    normalized = PurePosixPath(path)
    return str(normalized) if normalized.parts else ""


def _resolved_file_glob(
    environment: BoundEnvironment, rule: FilePathTrigger
) -> tuple[_FileRouteSpace, re.Pattern[str]] | None:
    if (resolved := _resolved_file_path(environment, rule.path, rule.alias)) is None:
        return None
    mount, pattern = resolved
    # Compile with the same component glob semantics as PurePosixPath.full_match.
    return mount, re.compile(translate(_glob_path(pattern), recursive=True, include_hidden=True, seps="/"))


def _freeze_buckets[T](buckets: dict[str, list[T]]) -> Mapping[str, tuple[T, ...]]:
    return MappingProxyType({key: tuple(entries) for key, entries in buckets.items()})


@dataclass(frozen=True, slots=True)
class _SkillTriggerIndex:
    """Frozen effective rules indexed by their relevant invocation surface."""

    names: tuple[str, ...]
    exact: Mapping[str, tuple[int, ...]]
    prefixes: Mapping[str, tuple[int, ...]]
    groups: Mapping[str, tuple[int, ...]]
    shell: Mapping[str, tuple[tuple[int, tuple[str, ...]], ...]]
    files: tuple[tuple[int, FilePathTrigger, tuple[_FileRouteSpace, re.Pattern[str]] | None], ...]
    file_route_stamp: Hashable | None

    @classmethod
    def build(cls, rules: Mapping[str, tuple[SkillTrigger, ...]], environment: BoundEnvironment) -> _SkillTriggerIndex:
        exact: dict[str, list[int]] = defaultdict(list)
        prefixes: dict[str, list[int]] = defaultdict(list)
        groups: dict[str, list[int]] = defaultdict(list)
        shell: dict[str, list[tuple[int, tuple[str, ...]]]] = defaultdict(list)
        files: list[tuple[int, FilePathTrigger, tuple[_FileRouteSpace, re.Pattern[str]] | None]] = []
        file_route_stamp = environment._file_route_stamp
        for index, triggers in enumerate(rules.values()):
            for rule in triggers:
                if isinstance(rule, ToolTrigger):
                    if rule.tool_id.endswith((".*", "/*")):
                        prefixes[rule.tool_id[:-1]].append(index)
                    else:
                        exact[rule.tool_id].append(index)
                elif isinstance(rule, ToolGroupTrigger):
                    groups[rule.group].append(index)
                elif isinstance(rule, ShellCommandTrigger):
                    shell[rule.executable].append((index, rule.subcommands))
                elif isinstance(rule, FilePathTrigger):
                    files.append((index, rule, _resolved_file_glob(environment, rule)))
        return cls(
            tuple(rules),
            _freeze_buckets(exact),
            _freeze_buckets(prefixes),
            _freeze_buckets(groups),
            _freeze_buckets(shell),
            tuple(files),
            file_route_stamp,
        )

    def match(
        self, environment: BoundEnvironment, tool_id: str, args: Mapping[str, Any], *, group: str | None = None
    ) -> tuple[str, ...]:
        matched = set(self.exact.get(tool_id, ()))
        if self.prefixes:
            for separator in _TOOL_SEPARATOR.finditer(tool_id):
                matched.update(self.prefixes.get(tool_id[: separator.end()], ()))
        if group is not None:
            matched.update(self.groups.get(group, ()))
        if self.shell and tool_id == "environment.shell_exec" and isinstance(command := args.get("command"), str):
            for executable, parts in _shell_calls(command):
                for index, prefix in self.shell.get(executable, ()):
                    if parts[: len(prefix)] == prefix:
                        matched.add(index)
        if self.files:
            self._match_files(environment, _file_paths(tool_id, args), matched)
        return tuple(self.names[index] for index in sorted(matched))

    def _match_files(
        self, environment: BoundEnvironment, paths: Iterator[tuple[str, str | None]], matched: set[int]
    ) -> None:
        candidates: dict[_FileRouteSpace, list[str]] = defaultdict(list)
        for path, alias in paths:
            if (resolved := _resolved_file_path(environment, path, alias)) is not None:
                mount, relative_path = resolved
                candidates[mount].append(_glob_path(relative_path))
        if not candidates:
            return
        same_routes = self.file_route_stamp is not None and self.file_route_stamp == environment._file_route_stamp
        for index, rule, resolved in self.files:
            if index in matched:
                continue
            if not same_routes:
                resolved = _resolved_file_glob(environment, rule)
            if resolved is not None:
                mount, pattern = resolved
                if any(pattern.match(candidate) for candidate in candidates.get(mount, ())):
                    matched.add(index)

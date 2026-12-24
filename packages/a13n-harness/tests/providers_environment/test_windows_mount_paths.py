from types import SimpleNamespace

import pytest
from a13n_envd_client.eip import v1 as eip
from a13n_harness.environment._mount_path import (
    is_path_within,
    normalize_operation_path,
    operation_path_parent,
)
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment.eip.files import EIPFileOperator
from a13n_harness.providers.environment.eip.paths import from_eip_path, to_eip_path
from a13n_harness.providers.environment.eip.processes import convert_command_request


@pytest.mark.parametrize(
    "path,parent",
    [
        ("C:/one.txt", "C:/"),
        ("C:/dir/one.txt", "C:/dir"),
        ("//server/share/one.txt", "//server/share/"),
        ("/C:/one.txt", "/C:"),
        ("/UNC/server/share/one.txt", "/UNC/server/share"),
        ("/dir/one.txt", "/dir"),
        ("one.txt", ""),
    ],
)
def test_operation_parent_keeps_windows_anchors(path, parent):
    assert operation_path_parent(path) == parent


@pytest.mark.parametrize(
    "path,canonical,wire",
    [
        (r"C:\repo\folder\a.txt", "C:/repo/folder/a.txt", "/C:/repo/folder/a.txt"),
        ("C:/", "C:/", "/C:/"),
        (r"\\server\share\test.txt", "//server/share/test.txt", "/UNC/server/share/test.txt"),
        ("data", "C:/repo/data", "/C:/repo/data"),
        ("/", "/", "/"),
    ],
)
def test_windows_eip_round_trip(path, canonical, wire):
    assert to_eip_path(path, cwd="C:/repo", windows=True) == wire
    assert from_eip_path(wire, windows=True) == canonical
    assert from_eip_path(wire, windows=False) == wire


@pytest.mark.parametrize(
    "path",
    [
        r"C:relative",
        r"\drive-relative",
        "/.",
        r"\\?\C:\x",
        r"a\..\b",
        "//server",
        "///server/share/dir",
        r"\\\server\share\dir",
    ],
)
def test_windows_rejects_ambiguous_paths(path):
    with pytest.raises(ValueError):
        to_eip_path(path, cwd="C:/repo", windows=True)


def test_posix_paths_have_one_root_separator_even_when_they_look_like_unc():
    assert normalize_operation_path("//README.md") == "/README.md"
    assert normalize_operation_path("///work//secret.py") == "/work/secret.py"
    assert not is_path_within("//README.md", "/")
    assert not is_path_within("/valid", "//invalid")


@pytest.mark.parametrize(
    "name,wire",
    [
        ("tool.exe", None),
        ("C:/bin/tool.exe", "/C:/bin/tool.exe"),
        (r"C:\bin\tool.exe", "/C:/bin/tool.exe"),
        (r"\\host\share\tool.exe", "/UNC/host/share/tool.exe"),
        ("//host/share/tool.exe", "/UNC/host/share/tool.exe"),
        (r"bin\tool.exe", "/C:/repo/bin/tool.exe"),
        ("bin/tool.exe", "/C:/repo/bin/tool.exe"),
    ],
)
def test_windows_executable_paths_use_the_session_adapter(name, wire):
    descriptor = SimpleNamespace(path_style=eip.PathStyle.WINDOWS, working_directory="/C:/repo")
    files = EIPFileOperator(
        session=SimpleNamespace(descriptor=descriptor), environment_id="env", execution_id="exec", generation="1"
    )
    request = CommandRequest(
        command=ArgvCommand(executable=name),
        output_policy=EnvironmentOutputPolicy(max_inline_bytes=16, max_output_bytes=32, overflow="retain"),
    )
    spec = convert_command_request(request, files=files).command.executable_spec
    if wire is None:
        assert spec == eip.ExecutableName(kind="name", name=name)
    else:
        assert spec == eip.ExecutablePath(kind="path", path=eip.EIPPath(path=wire))

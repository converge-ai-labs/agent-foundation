import pytest
from a13n_harness.environment._mount_path import (
    operation_path_parent,
)
from a13n_harness.providers.environment.eip.paths import from_eip_path, to_eip_path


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


@pytest.mark.parametrize("path", [r"C:relative", r"\drive-relative", r"\\?\C:\x", r"a\..\b", "//server"])
def test_windows_rejects_ambiguous_paths(path):
    with pytest.raises(ValueError):
        to_eip_path(path, cwd="C:/repo", windows=True)

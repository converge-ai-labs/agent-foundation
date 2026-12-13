"""Open the native folder picker and reveal paths in Finder or Explorer."""

import asyncio
import os
import sys
from pathlib import Path
from typing import Literal

from anyio import run_process

from a13n_harness_ui.errors import HarnessUiError

type FileManager = Literal["finder", "explorer"]


def platform_file_manager() -> FileManager | None:
    if sys.platform == "darwin":
        return "finder"
    return "explorer" if sys.platform == "win32" else None


async def pick_directory(manager: FileManager) -> str | None:
    if manager == "finder":
        command = [
            "/usr/bin/osascript",
            "-e",
            'try\nactivate\nreturn POSIX path of (choose folder)\non error number -128\nreturn ""\nend try',
        ]
    else:
        command = [
            str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
            "-NoProfile",
            "-STA",
            "-Command",
            "$ErrorActionPreference = 'Stop'; Add-Type -AssemblyName System.Windows.Forms; "
            "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
            "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog; "
            "if ($dialog.ShowDialog() -eq 'OK') { [Console]::Write($dialog.SelectedPath) }",
        ]
    try:
        selection = await run_process(command, check=False)
    except OSError as exc:
        raise HarnessUiError("Could not open the folder picker.", code="host_files_io_error") from exc
    if selection.returncode:
        raise HarnessUiError("Could not open the folder picker.", code="host_files_io_error")
    path = selection.stdout.decode().removesuffix("\n")
    return str(Path(path)) if path else None


async def reveal_file(manager: FileManager, path: str) -> None:
    try:
        if manager == "finder":
            process = await asyncio.create_subprocess_exec("/usr/bin/open", "-R", path)
            if await process.wait():
                raise OSError("Finder could not reveal the item.")
        else:
            await asyncio.create_subprocess_exec(
                str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "explorer.exe"), "/select,", path
            )
    except OSError as exc:
        raise HarnessUiError("Could not reveal the item.", code="host_files_io_error") from exc

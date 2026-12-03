"""Run selected workspace tests once per package, keeping package processes separate."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Generator
from pathlib import Path
from statistics import median

LOCK_VARIABLE = "A13N_TEST_LOCK"


def default_workers(owner: Path) -> int:
    if owner == Path("packages/a13n-service/tests"):
        return 7
    # Leave headroom for the editor, the dev stack and a second checkout on the same machine.
    return max(2, min(8, (os.cpu_count() or 4) - 2))


def selected_files(selections: list[str]) -> set[Path]:
    """The test files a selection covers; each is one xdist group, so extra workers would idle."""
    files: set[Path] = set()
    for selection in selections:
        path = Path(selection.split("::", 1)[0])
        files.update(
            (file for file in path.rglob("*.py") if file.match("test_*.py") or file.match("*_test.py"))
            if path.is_dir()
            else (path,)
        )
    return files


def balanced_shards(files: list[str], count: int, durations: dict[str, float]) -> list[list[str]]:
    """Balance whole files by historical seconds; timings never select or exclude tests."""
    known = [durations[path] for path in files if path in durations]
    fallback = median(known) if known else 1.0
    weights = {path: durations.get(path, fallback) for path in files}
    shards: list[list[str]] = [[] for _ in range(count)]
    totals = [0.0] * count
    for path in sorted(files, key=lambda path: (-weights[path], path)):
        shard = min(range(count), key=lambda index: (totals[index], len(shards[index]), index))
        shards[shard].append(path)
        totals[shard] += weights[path]
    return shards


@contextlib.contextmanager
def full_run_lock(enabled: bool) -> Generator[None]:
    """Serialize whole-workspace runs on one machine so concurrent checkouts do not starve each other."""
    if not enabled or os.name == "nt":
        yield
        return
    import fcntl

    path = Path(os.environ.get(LOCK_VARIABLE) or Path(tempfile.gettempdir()) / "a13n-python-tests.lock")
    with path.open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"waiting for another full test run holding {path}", flush=True)
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, help="Override each suite's worker count; 0 runs without xdist")
    parser.add_argument("--no-lock", action="store_true", help="Do not serialize whole-workspace runs per machine")
    parser.add_argument(
        "--shard",
        nargs=2,
        type=int,
        metavar=("INDEX", "COUNT"),
        help="Run one file shard of an explicit suite (1-based)",
    )
    parser.add_argument("--durations", type=Path, help="JSON file of historical file seconds for balanced --shard")
    parser.add_argument(
        "paths", nargs="*", help="Workspace test directories, files, or pytest node IDs (@FILE reads one per line)"
    )
    args = parser.parse_args(argv)
    if args.workers is not None and args.workers < 0:
        parser.error("--workers must be non-negative")
    if args.durations is not None and args.shard is None:
        parser.error("--durations requires --shard")
    requested: list[str] = []
    for entry in args.paths:
        if entry.startswith("@"):
            requested.extend(line.strip() for line in Path(entry[1:]).read_text().splitlines() if line.strip())
        else:
            requested.append(entry)

    if args.shard is not None:
        index, count = args.shard
        if not 1 <= index <= count:
            parser.error("--shard requires 1 <= INDEX <= COUNT")
        if len(requested) != 1 or not Path(requested[0]).is_dir():
            parser.error("--shard requires exactly one test directory")
        # Keep each file's fixtures together; discover new files on every run instead of keeping an allowlist.
        files = sorted(path.as_posix() for path in selected_files(requested))
        if args.durations is None:
            requested = files[index - 1 :: count]
        else:
            durations = json.loads(args.durations.read_text())
            requested = balanced_shards(files, count, durations)[index - 1]
        if not requested:
            parser.error("test shard is empty")
        print(f"shard {index}/{count}: {len(requested)} of {len(files)} test files", flush=True)

    roots = [*sorted(Path("packages").glob("*/tests")), Path("scripts/tests")]
    batches: dict[Path, list[str]] = {}
    for selection in requested or [str(root) for root in roots]:
        path = Path(selection.split("::", 1)[0]).resolve()
        owner = next((root for root in roots if path.is_relative_to(root.resolve())), None)
        if owner is None or not path.exists():
            parser.error(f"not a workspace test path: {selection}")
        batches.setdefault(owner, []).append(selection)

    with full_run_lock(enabled=not requested and not args.no_lock):
        for owner, selections in batches.items():
            workers = args.workers
            if workers is None:
                workers = min(default_workers(owner), len(selected_files(selections)))
                # One file runs in one process anyway; skip starting and collecting in a worker.
                workers = 0 if workers == 1 else workers
            print(f"\n==> {owner} ({workers or 'no'} workers)", flush=True)
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-n", str(workers), "--dist", "loadgroup", *selections],
                check=False,
            )
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

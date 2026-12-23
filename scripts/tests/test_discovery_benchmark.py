import asyncio
from pathlib import PurePosixPath

from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy

from dev.harness import benchmark_discovery


def test_guidance_benchmark_counts_discovered_entrypoints(tmp_path):
    for shape in ("shallow", "wide", "nested"):
        (tmp_path / shape).mkdir()
    (tmp_path / "shallow" / "project").mkdir()
    (tmp_path / "shallow" / "project" / "AGENTS.md").touch()
    (tmp_path / "shallow" / "project" / ".agents" / "skills").mkdir(parents=True)
    (tmp_path / "wide" / ".agents" / "skills").mkdir(parents=True)
    files = LocalFileOperator(
        root=tmp_path, policy=_DirectLocalFilePolicy(2 * 1024 * 1024), execution_id="benchmark", generation="1"
    )
    rows = []
    asyncio.run(
        benchmark_discovery.suite(
            rows, benchmark_discovery.Meter(0), files, PurePosixPath("/"), "local", None, None, 1, {"guidance"}
        )
    )
    assert {row["shape"]: row["result_count"] for row in rows} == {"shallow": 2, "wide": 1, "nested": 0}

"""Synthetic Harness UI storage baseline. Every run owns a fresh temporary data root."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import os
import random
import tempfile
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter, time
from typing import Any
from unittest.mock import patch

import httpx
import zstandard
from a13n_harness import HarnessState
from a13n_harness_ui.app import HarnessUiApp
from a13n_harness_ui.display_history import DisplayHistory, import_display_history
from a13n_harness_ui.storage.continuations import ContinuationDisplay, ContinuationState
from a13n_harness_ui.storage.contracts import (
    CompactChildDisplay,
    ReferencedContinuation,
    StoredChildCheckpoint,
    StoredThreadInitialState,
    ThreadReadModel,
)
from a13n_harness_ui.storage.display import DisplayArchive, DisplaySegment, seal_display
from a13n_harness_ui.storage.objects import ImmutableObjectStore, ObjectKind, ObjectRef
from a13n_harness_ui.surfaces import TranscriptPage
from benchmark_webui_latency import run_server, write_config
from pydantic import BaseModel
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from sqlalchemy import event

_HEAVY = (1856, 3679, 15000, 27000)
_LONG_TAIL = ((28465, 368), (12180, 20), (14884, 1094))
_AT = datetime(2026, 6, 1, tzinfo=UTC)


def history(entries: int, turns: int, label: str, large_entry: str = "") -> DisplayHistory:
    messages: list[ModelMessage] = []
    quotient, remainder = divmod(entries, turns)
    for turn in range(turns):
        instant = _AT + timedelta(minutes=turn)
        messages.append(ModelRequest(parts=[UserPromptPart(f"{label}: input {turn}")], timestamp=instant))
        for position in range(quotient + (turn < remainder) - 1):
            payload = large_entry if turn == turns - 1 and position == 0 else "Synthetic response. " * 8
            messages.append(ModelResponse(parts=[TextPart(payload)], timestamp=instant))
    return import_display_history(messages)


async def publish(objects: ImmutableObjectStore, kind: ObjectKind, value: BaseModel) -> ObjectRef:
    return (await objects.publish_model(object_kind=kind, value=value)).ref


async def checkpoint(
    objects: ImmutableObjectStore,
    state: HarnessState,
    composition: ObjectRef,
    checkpoint_id: str,
    archive: DisplayArchive,
) -> ObjectRef:
    native = await publish(
        objects,
        ObjectKind.continuation_state,
        ContinuationState(
            checkpoint_id=checkpoint_id,
            harness_state=state,
        ),
    )
    display = await publish(
        objects,
        ObjectKind.continuation_display,
        ContinuationDisplay(
            checkpoint_id=checkpoint_id,
            archive=archive,
        ),
    )
    return await publish(
        objects,
        ObjectKind.continuation,
        ReferencedContinuation(
            harness_release="synthetic",
            run_composition=composition,
            created_at=_AT,
            checkpoint_id=checkpoint_id,
            native_state=native,
            display=display,
        ),
    )


async def seed(app: HarnessUiApp, scale: float) -> tuple[list[tuple[str, int, int]], dict[str, Any]]:
    root_count, child_count, superseded, segment_goal = [max(1, round(n * scale)) for n in _HEAVY]
    root_count = max(3, root_count)
    store = app._store
    objects = store.objects
    first = await app.create_thread(title="Synthetic thread 0")
    captured = await app._root_runs._executor.capture(thread_id=first.thread_id, prompt="Synthetic setup")
    recipe = captured.published.value
    first_row = await store.threads.get(first.thread_id)
    assert first_row is not None
    big = base64.b85encode(random.Random(416).randbytes(154 * 1024)).decode()
    big_entry_bytes = len(zstandard.ZstdCompressor().compress(big.encode()))
    plans = [(max(20, round(n * scale)), max(2, round(t * scale))) for n, t in _LONG_TAIL]
    roots = [first.thread_id]
    recipes = []
    measured: list[tuple[str, int, int]] = []
    remaining = superseded
    extra_segments = 0
    segment_slots = max(0, segment_goal - sum(math.ceil(entries / 256) for entries, _ in plans))
    for index in range(root_count):
        if index == 0:
            thread_id = first.thread_id
            source = first_row
        else:
            thread_id = f"thread_synthetic{index:06d}"
            source = await app._threads._create(
                thread_id=thread_id,
                configuration=first_row.configuration,
                title=f"Synthetic thread {index}",
            )
            roots.append(thread_id)
        composition = await publish(
            objects, ObjectKind.run_composition, recipe.model_copy(update={"thread_id": thread_id})
        )
        recipes.append(composition)
        n, turns = plans[index] if index < len(plans) else (6, 2)
        display = history(n, turns, thread_id, big if index == 1 else "")
        state = HarnessState.new(thread_id=thread_id)
        async with store.publish_gate.shared():
            archive = await seal_display(objects, DisplayArchive(tail=display))
            final = await checkpoint(objects, state, composition, f"synthetic_{index}_selected", archive)
            await store.threads.select_continuation(
                thread_id=thread_id,
                expected=source.continuation,
                replacement=final,
                read_model=ThreadReadModel(),
                completed_run_id=f"run_selected{index}",
            )
        if index < len(plans):
            measured.append((thread_id, n, turns))
        # Current and superseded graphs reuse display prefixes. Historical branches
        # hold additional chains, with unselected prefixes left for the inventory.
        prefix = archive.prefix
        (slot, leftover) = divmod(segment_slots, root_count)
        for position in range(slot + (index < leftover)):
            prefix = await publish(
                objects,
                ObjectKind.display_segment,
                DisplaySegment(
                    previous=prefix,
                    display=history(2, 1, f"segment {index}.{position}"),
                ),
            )
            extra_segments += 1
        allocated, extra = divmod(superseded, root_count)
        for position in range(min(remaining, allocated + (index < extra))):
            await checkpoint(
                objects,
                state,
                composition,
                f"synthetic_{index}_{position}",
                archive.model_copy(
                    update={"prefix": prefix if position % 2 == 0 else archive.prefix},
                ),
            )
            remaining -= 1
    child_configuration = first_row.configuration.model_copy(update={"working_directory_mode": "custom"})
    for index in range(child_count):
        parent = index % root_count
        thread_id = f"thread_child{index:06d}"
        state = HarnessState.new(thread_id=thread_id)
        execution_id, run_id = f"execution_synthetic{index}", f"run_child{index}"
        async with store.publish_gate.shared():
            initial = await publish(
                objects,
                ObjectKind.thread_initial_state,
                StoredThreadInitialState(
                    harness_state=state,
                    created_at=_AT,
                ),
            )
            await store.threads.create(
                thread_id=thread_id,
                parent_thread_id=roots[parent],
                configuration=child_configuration,
                initial_state=initial,
                title=f"Synthetic child {index}",
            )
            await store.child_executions.create(
                execution_id=execution_id,
                child_thread_id=thread_id,
                parent_thread_id=roots[parent],
                child_run_id=run_id,
                run_composition=recipes[parent],
            )
            child = await publish(
                objects,
                ObjectKind.child_checkpoint,
                StoredChildCheckpoint(
                    harness_release="synthetic",
                    execution_id=execution_id,
                    child_thread_id=thread_id,
                    child_run_id=run_id,
                    segment_index=0,
                    run_composition=recipes[parent],
                    harness_state=state,
                    display=CompactChildDisplay(),
                    terminal=True,
                    created_at=_AT,
                ),
            )
            await store.child_executions.finish(
                execution_id=execution_id,
                status="succeeded",
                expected_checkpoint=None,
                checkpoint=child,
            )
    old = time() - 2 * 86400
    for path in store.layout.objects.glob("*/*/*/*.json.zst"):
        os.utime(path, (old, old))
    # Include a recent unreachable object to exercise the grace classification.
    await publish(objects, ObjectKind.display_segment, DisplaySegment(display=history(2, 1, "fresh orphan")))
    return measured, {
        "roots": root_count,
        "children": child_count,
        "superseded_manifests": superseded - remaining,
        "display_segments": len(await objects.references(ObjectKind.display_segment)),
        "short_history_segments": extra_segments,
        "large_entry_compressed_text_bytes": big_entry_bytes,
        "long_tail": [{"entries": n, "turns": t} for _, n, t in measured],
    }


def percentile(values: Sequence[float], fraction: float) -> float:
    return round(sorted(values)[max(0, math.ceil(fraction * len(values)) - 1)], 3)


def stats(values: Sequence[float]) -> dict[str, float | int]:
    return {"samples": len(values), **{f"p{p}": percentile(values, p / 100) for p in (50, 95, 99)}}


async def sweep_benchmark(app: HarnessUiApp, holds: list[float]) -> dict[str, Any]:
    store = app._store
    inventory = store.object_inventory()
    before = await inventory.mark()
    assert before.report.graph_complete
    holds.clear()
    started = perf_counter()
    result = await store.checkpoints.sweep()
    seconds = perf_counter() - started
    writer_hold = stats(holds)
    after = await inventory.mark()
    assert after.report.graph_complete
    lost = before.reachable - after.reachable
    assert not lost and before.reachable == after.reachable
    assert result.reclaimed.objects > 0
    # Recheck actual immutable bytes independently of the warmed edge cache.
    verified = await store.objects.references()
    for ref in verified:
        await store.objects.read(ref)
    return {
        **asdict(result),
        "seconds": round(seconds, 3),
        "objects_per_second": round(result.reclaimed.objects / seconds, 2),
        "apparent_mib_per_second": round(result.reclaimed.apparent_bytes / seconds / 2**20, 2),
        "allocated_mib_per_second": (
            None
            if result.reclaimed.allocated_bytes is None
            else round(result.reclaimed.allocated_bytes / seconds / 2**20, 2)
        ),
        "sqlite_writer_hold_ms": writer_hold,
        "reachable_objects": len(before.reachable),
        "reachable_objects_lost": len(lost),
        "candidates_before": len(before.candidates),
        "candidates_after": len(after.candidates),
        "objects_verified": len(verified),
        "verification_pass_percent": 100,
    }


async def measure(scale: float, repeats: int, *, sweep: bool = False) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="a13n-object-baseline-") as temporary:
        root = Path(temporary)
        async with run_server(root, write_config(root)) as (base_url, _, app):
            fixture, shape = await seed(app, scale)
            store = app._store
            readings = {
                key: {"ms": [], "object_reads": [], "decompressed_bytes": []}
                for key in ("cold_open", "warm_open", "scroll")
            }
            holds: list[float] = []
            started: float | None = None
            counters = [0, 0]
            decompress = ImmutableObjectStore._decompress_path
            engine = store.database.writer_engine
            commit = engine.dialect.do_commit

            def count(self: ImmutableObjectStore, path: Path) -> bytes:
                data = decompress(self, path)
                counters[0] += 1
                counters[1] += len(data)
                return data

            def acquired(_connection, _cursor, statement, *_args):
                nonlocal started
                if statement == "BEGIN IMMEDIATE":
                    started = perf_counter()

            def committed(connection):
                nonlocal started
                commit(connection)
                if started is not None:
                    holds.append((perf_counter() - started) * 1000)
                    started = None

            async with httpx.AsyncClient(
                base_url=base_url,
                headers={"Authorization": "Bearer bench-key"},
                trust_env=False,
                timeout=120,
            ) as api:

                async def page(thread_id: str, bucket: str, cursor: str | None = None) -> TranscriptPage:
                    start_reads, start_bytes = counters
                    start = perf_counter()
                    params = {"limit": "50"}
                    if cursor:
                        params["cursor"] = cursor
                    response = await api.get(f"/api/threads/{thread_id}/transcript", params=params)
                    response.raise_for_status()
                    data = TranscriptPage.model_validate_json(response.content)
                    readings[bucket]["ms"].append((perf_counter() - start) * 1000)
                    readings[bucket]["object_reads"].append(counters[0] - start_reads)
                    readings[bucket]["decompressed_bytes"].append(counters[1] - start_bytes)
                    return data

                event.listen(engine, "after_cursor_execute", acquired)
                try:
                    with (
                        patch.object(ImmutableObjectStore, "_decompress_path", count),
                        patch.object(
                            engine.dialect,
                            "do_commit",
                            committed,
                        ),
                    ):
                        if sweep:
                            return {"scale": scale, "fixture": shape, "sweep": await sweep_benchmark(app, holds)}
                        for _ in range(repeats):
                            for thread_id, entries, _turns in fixture:
                                await store.inspections.prune(max_bytes=0, keep_recent=0)
                                cold = await page(thread_id, "cold_open")
                                assert cold.total == entries, (cold.total, entries)
                                warm = await page(thread_id, "warm_open")
                                cursor = warm.next_cursor
                                for _ in range(10):
                                    if cursor is None:
                                        break
                                    cursor = (await page(thread_id, "scroll", cursor)).next_cursor
                        request_holds = holds[:]
                        holds.clear()
                        passes = {}
                        for name in ("cold", "warm"):
                            start = perf_counter()
                            result = await store.object_inventory().run()
                            assert result.graph_complete, result
                            passes[name] = {"ms": round((perf_counter() - start) * 1000, 3), **asdict(result)}
                finally:
                    event.remove(engine, "after_cursor_execute", acquired)
            return {
                "scale": scale,
                "fixture": shape,
                "api": {
                    name: {metric: stats(samples) for metric, samples in metrics.items() if samples}
                    for name, metrics in readings.items()
                },
                "sqlite_writer_hold_ms": {"open_scroll_and_eviction": stats(request_holds), "inventory": stats(holds)},
                "inventory": passes,
            }


def markdown(result: dict[str, Any]) -> str:
    fixture = result["fixture"]
    lines = [
        f"# Harness UI object storage baseline (scale {result['scale']:g})",
        "",
        f"{fixture['roots']:,} roots, {fixture['children']:,} children, "
        f"{fixture['superseded_manifests']:,} superseded manifests, {fixture['display_segments']:,} display segments.",
        "",
    ]
    if "sweep" in result:
        sweep = result["sweep"]
        usage, holds = sweep["reclaimed"], sweep["sqlite_writer_hold_ms"]
        lines += [
            f"- Bounded pass: {sweep['status']}; {usage['objects']:,} objects in {sweep['seconds']} s "
            f"({sweep['objects_per_second']:,} objects/s).",
            f"- Apparent bytes: {usage['apparent_bytes']:,} ({sweep['apparent_mib_per_second']} MiB/s); "
            f"allocated bytes: {usage['allocated_bytes']} ({sweep['allocated_mib_per_second']} MiB/s).",
            f"- SQLite writer hold p50/p95: {holds['p50']} / {holds['p95']} ms ({holds['samples']} transactions).",
            f"- Lost {sweep['reachable_objects_lost']} of {sweep['reachable_objects']:,} reachable objects; "
            f"verified {sweep['objects_verified']:,} remaining objects ({sweep['verification_pass_percent']}%).",
            f"- Candidates: {sweep['candidates_before']:,} before, {sweep['candidates_after']:,} after.",
        ]
        return "\n".join(lines) + "\n"
    lines += [
        "| API operation | Samples | p50 / p95 / p99 (ms) | p50 objects read | p50 decompressed bytes |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for name, data in result["api"].items():
        if "ms" not in data:
            continue
        ms = data["ms"]
        lines.append(
            f"| {name} | {ms['samples']} | {ms['p50']} / {ms['p95']} / {ms['p99']} | "
            f"{data['object_reads']['p50']:,.0f} | {data['decompressed_bytes']['p50']:,.0f} |"
        )
    lines.append("")
    for name, data in result["sqlite_writer_hold_ms"].items():
        lines.append(f"- SQLite writer hold ({name}), p50/p95: {data['p50']} / {data['p95']} ms.")
    for name, data in result["inventory"].items():
        lines.append(
            f"- Inventory {name}: {data['ms']:,.1f} ms, {data['verified_reads']:,} verified reads, "
            f"{data['cache_hits']:,} cache hits."
        )
    lines += ["", "| Kind | Class | Objects | Apparent bytes | Allocated bytes |", "| --- | --- | ---: | ---: | ---: |"]
    for kind, buckets in result["inventory"]["warm"]["by_kind"].items():
        for name, usage in buckets.items():
            allocated = usage["allocated_bytes"]
            allocated_label = f"{allocated:,}" if allocated is not None else "unavailable"
            lines.append(
                f"| {kind} | {name} | {usage['objects']:,} | {usage['apparent_bytes']:,} | {allocated_label} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", type=float, default=0.01, help="1 = the heavy-user preset")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--sweep", action="store_true", help="Measure one warm-cache sweep and verify all survivors")
    parser.add_argument("--json", type=Path, help="Optional report path; JSON is otherwise printed")
    parser.add_argument("--markdown", type=Path, help="Optional report path; Markdown is otherwise printed")
    args = parser.parse_args()
    if not math.isfinite(args.scale) or args.scale <= 0 or args.repeats < 1:
        parser.error("scale must be positive and finite, and repeats must be positive")
    result = asyncio.run(measure(args.scale, args.repeats, sweep=args.sweep))
    for path, report in ((args.json, json.dumps(result, indent=2) + "\n"), (args.markdown, markdown(result))):
        if path:
            path.write_text(report, encoding="utf-8")
        else:
            print(report, end="")


if __name__ == "__main__":
    main()

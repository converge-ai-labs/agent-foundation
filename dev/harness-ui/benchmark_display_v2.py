"""Compare legacy transcript inspection and DisplayReader on disposable heavy histories."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import random
import sqlite3
import tempfile
from collections import defaultdict
from collections.abc import Awaitable, Callable
from contextlib import closing, suppress
from functools import partial
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import zstandard
from a13n_harness import HarnessState
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.display_reader import DisplayAccess
from a13n_harness_ui.saved_output_models import RootOutputLocation, SavedOutputTarget
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage.contracts import ThreadReadModel
from a13n_harness_ui.storage.display import DisplayArchive, seal_display
from a13n_harness_ui.storage.objects import ImmutableObjectStore, ObjectKind
from benchmark_object_inventory import _LONG_TAIL, checkpoint, history, publish, stats
from benchmark_webui_latency import write_config
from pydantic import BaseModel
from sqlalchemy import event


async def _pass(*_args: object) -> None:
    pass


def _bytes(root: Path) -> int:
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file())


def _db_bytes(path: Path) -> dict:
    wal = path.with_name(f"{path.name}-wal")
    with closing(sqlite3.connect(path)) as database:
        pages = database.execute("PRAGMA page_count").fetchone()[0]
        page_size = database.execute("PRAGMA page_size").fetchone()[0]
        freelist = database.execute("PRAGMA freelist_count").fetchone()[0]
        result = dict(
            logical_bytes=pages * page_size,
            freelist_bytes=freelist * page_size,
            main_file_bytes=path.stat().st_size,
            wal_bytes=wal.stat().st_size if wal.exists() else 0,
        )
        with suppress(sqlite3.OperationalError):
            result["display_dbstat_bytes"] = dict(
                database.execute("SELECT name, sum(pgsize) FROM dbstat WHERE name LIKE 'display_%' GROUP BY name")
            )
        return result


async def measure(repeats: int, legacy_repeats: int) -> dict:
    with (
        tempfile.TemporaryDirectory(prefix="a13n-display-v2-") as temporary,
        patch.object(HarnessUiApp, "_migrate_display_sidecars", _pass),
        patch.object(HarnessUiApp, "_maintain_read_models", _pass),
    ):
        root = Path(temporary)
        settings = HarnessUiSettings(storage=StorageSettings(data_root=root / "data"), pricing_auto_update=False)
        async with open_harness_ui_app(settings, configuration_path=write_config(root)) as app:
            store = app._store
            reader = store.display_reader
            scope = DisplayAccess(_pass)
            big = base64.b85encode(random.Random(416).randbytes(154 * 1024)).decode()
            fixture = []
            for index, (entries, turns) in enumerate(_LONG_TAIL):
                thread = await app.create_thread(title=f"Display benchmark {index}")
                thread_id = thread.thread_id
                capture = await app._root_runs._executor.capture(thread_id=thread_id, prompt="Synthetic setup")
                recipe = await publish(store.objects, ObjectKind.run_composition, capture.published.value)
                archive = await seal_display(
                    store.objects, DisplayArchive(tail=history(entries, turns, str(index), big))
                )
                ref = await checkpoint(
                    store.objects, HarnessState.new(thread_id=thread_id), recipe, str(index), archive
                )
                await store.threads.select_continuation(
                    thread_id=thread_id,
                    expected=None,
                    replacement=ref,
                    read_model=ThreadReadModel(),
                    completed_run_id=f"run_benchmark{index}",
                )
                last_input_row = entries - (entries // turns)
                fixture.append((thread_id, ref.logical_digest, entries, turns, last_input_row))

            samples: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
            writer: dict[str, list[float]] = defaultdict(list)
            counters = dict(object_reads=0, decompressed_bytes=0, full_rebuilds=0, content_reads=0)
            phase = "legacy"
            acquired = None
            engine = store.database.writer_engine
            commit = engine.dialect.do_commit
            decompress = ImmutableObjectStore._decompress_path
            rebuild = app._projections._rebuild_inspection

            def count(objects: ImmutableObjectStore, path: Path) -> bytes:
                data = decompress(objects, path)
                counters["object_reads"] += 1
                counters["decompressed_bytes"] += len(data)
                counters["content_reads"] += int(ObjectKind.display_content.value in path.parts)
                return data

            async def count_rebuild(*args):
                counters["full_rebuilds"] += 1
                return await rebuild(*args)

            def begin(_connection, _cursor, statement, *_args):
                nonlocal acquired
                if statement == "BEGIN IMMEDIATE":
                    acquired = perf_counter()

            def committed(connection):
                nonlocal acquired
                commit(connection)
                if acquired is not None:
                    writer[phase].append((perf_counter() - acquired) * 1000)
                    acquired = None

            async def sample[T: BaseModel](name: str, operation: Callable[[], Awaitable[T]]) -> T:
                before = counters.copy()
                start = perf_counter()
                value = await operation()
                payload = value.model_dump_json().encode()
                group = samples[f"{phase}.{name}"]
                group["ms"].append((perf_counter() - start) * 1000)
                group["payload_bytes"].append(len(payload))
                for key in counters:
                    group[key].append(counters[key] - before[key])
                return value

            async def cold_cache() -> None:
                # Close SQLite pooled readers. The OS file cache is deliberately left warm.
                await store.database.engine.dispose()
                await asyncio.to_thread(engine.dispose)

            event.listen(engine, "after_cursor_execute", begin)
            migration = {}
            try:
                with (
                    patch.object(ImmutableObjectStore, "_decompress_path", count),
                    patch.object(app._projections, "_rebuild_inspection", count_rebuild),
                    patch.object(engine.dialect, "do_commit", committed),
                ):
                    for _ in range(legacy_repeats):
                        for thread_id, source, entries, _turns, last_input in fixture:
                            phase = "legacy_eviction"
                            await store.inspections.prune(max_bytes=0, keep_recent=0)
                            await cold_cache()
                            phase = "legacy"

                            transcript = partial(app.get_thread_transcript, thread_id=thread_id, limit=64)

                            assert (await sample("cold_open", transcript)).total == entries
                            page = await sample("warm_open", transcript)
                            for _ in range(8):
                                assert page.next_cursor is not None
                                page = await sample("scroll", partial(transcript, cursor=page.next_cursor))
                            target = SavedOutputTarget(
                                producing_thread_id=thread_id,
                                source_id=source,
                                location=RootOutputLocation(message=last_input + 1, part=0),
                            )

                            async def legacy_field(thread_id=thread_id, target=target):
                                offset = 0
                                parts = []
                                while True:
                                    value = await app.read_saved_output(thread_id, target, offset=offset)
                                    parts.append(value.text)
                                    if value.next_offset is None:
                                        assert "".join(parts) == big
                                        return value.model_copy(update={"text": "".join(parts)})
                                    offset = value.next_offset

                            await sample("field", legacy_field)

                    migration["sqlite_before"] = _db_bytes(store.layout.database)
                    phase = "foreground_migration"
                    thread_id, source, entries, _, _ = fixture[0]
                    start_bytes = _bytes(store.layout.root)
                    start_objects = _bytes(store.layout.objects)
                    start = perf_counter()
                    await reader.materialize(thread_id, source)
                    seconds = perf_counter() - start
                    migration[phase] = dict(
                        seconds=seconds,
                        entries_per_second=entries / seconds,
                        store_delta_bytes=_bytes(store.layout.root) - start_bytes,
                        object_delta_bytes=_bytes(store.layout.objects) - start_objects,
                    )
                    phase = "background_migration"
                    start_bytes = _bytes(store.layout.root)
                    start_objects = _bytes(store.layout.objects)
                    start = perf_counter()
                    for _ in fixture[1:]:
                        assert await reader.migrate_next()
                    seconds = perf_counter() - start
                    assert all(
                        [await store.display_index.sidecar(thread_id, source) for thread_id, source, *_ in fixture]
                    )
                    migration[phase] = dict(
                        seconds=seconds,
                        entries_per_second=sum(item[2] for item in fixture[1:]) / seconds,
                        store_delta_bytes=_bytes(store.layout.root) - start_bytes,
                        object_delta_bytes=_bytes(store.layout.objects) - start_objects,
                    )
                    migration["sqlite_after"] = _db_bytes(store.layout.database)
                    phase = "migrated"
                    for _ in range(repeats):
                        for thread_id, source, _, _, last_input in fixture:
                            window = partial(reader.read_window, scope, thread_id, source, limit=64)

                            await cold_cache()
                            await sample("cold_open", window)
                            page = await sample("warm_open", window)
                            for _ in range(8):
                                assert page.earlier_cursor is not None
                                page = await sample("scroll", partial(window, cursor=page.earlier_cursor))
                            # This fixture has one item per legacy message; ordinals start at one.
                            async with reader._selected(thread_id, source) as (_, display):
                                ordinal = last_input + 2
                                _, item = await anext(reader._range(display, ordinal, ordinal))
                            ref = item.content_refs["text"]
                            field = await sample(
                                "field",
                                partial(
                                    reader.read_field_content,
                                    scope,
                                    thread_id,
                                    source,
                                    item.id,
                                    item.ordinal,
                                    "text",
                                    ref.id,
                                ),
                            )
                            assert field.value == big
            finally:
                event.remove(engine, "after_cursor_execute", begin)
            return dict(
                fixture={
                    "threads": _LONG_TAIL,
                    "large_entry_compressed_bytes": len(zstandard.ZstdCompressor().compress(big.encode())),
                },
                phases={
                    name: {metric: {**stats(values), "max": max(values)} for metric, values in metrics.items()}
                    for name, metrics in samples.items()
                },
                sqlite_writer_hold_ms={name: stats(values) for name, values in writer.items()},
                migration=migration,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--legacy-repeats", type=int, help="Override repetitions for expensive legacy reads")
    args = parser.parse_args()
    if args.repeats < 1 or (args.legacy_repeats is not None and args.legacy_repeats < 1):
        parser.error("repeats must be positive")
    print(json.dumps(asyncio.run(measure(args.repeats, args.legacy_repeats or args.repeats)), indent=2))


if __name__ == "__main__":
    main()

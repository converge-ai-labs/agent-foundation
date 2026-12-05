from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path

import pytest
from pydantic_ai import prices


@pytest.fixture(autouse=True)
def isolated_user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "isolated-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("GROK_HOME", str(home / ".grok"))
    monkeypatch.delenv("GROK_AUTH_PATH", raising=False)
    monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local/share"))


@pytest.fixture(autouse=True)
def no_background_price_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prices, "update_in_background", nullcontext)
    monkeypatch.setenv("A13N_OFFICIAL_MODELS_AUTO_UPDATE", "0")


@pytest.fixture(autouse=True)
def no_model_directory_network(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui import model_catalog

    async def bundled():
        return model_catalog.bundled_models()

    monkeypatch.setattr(model_catalog, "fetch_directory", bundled)


@pytest.fixture(autouse=True)
def no_background_subscription_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    from a13n_harness_ui.model_accounts.usage_cache import SubscriptionUsage
    from anyio import sleep_forever

    async def idle(self) -> None:
        await sleep_forever()

    async def unavailable(self, account):
        raise ValueError("Subscription usage network is disabled in unit tests")

    monkeypatch.setattr(SubscriptionUsage, "poll", idle)
    monkeypatch.setattr(SubscriptionUsage, "_read_provider", unavailable)


@pytest.fixture(autouse=True)
def no_automatic_host_browser(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Native browser scenarios opt in themselves; ordinary App tests never launch Host programs."""
    if request.node.path.stem in {"test_host_browser_linux", "test_host_browser_macos"}:
        return
    from unittest.mock import AsyncMock

    from a13n_harness.capabilities.browser import BrowserError
    from a13n_harness_ui import browser

    monkeypatch.setattr(
        browser, "require_browser", AsyncMock(side_effect=BrowserError("Host components are unavailable in unit tests"))
    )


@pytest.fixture(autouse=True)
def no_automatic_bot_introduction(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Startup scenarios use scripted Models; ordinary App tests control their own first input."""
    if request.node.path.stem == "test_bot_onboarding":
        return
    from unittest.mock import AsyncMock

    from a13n_harness_ui.bot import BotController

    monkeypatch.setattr(BotController, "introduce_workspace", AsyncMock())


@pytest.fixture(scope="session")
def _cached_entry_points():
    import importlib.metadata

    snapshot = importlib.metadata.entry_points()

    def entry_points(**params):
        return snapshot.select(**params) if params else snapshot

    return entry_points


@pytest.fixture(autouse=True)
def fast_entry_points(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, _cached_entry_points) -> None:
    """Avoid rescanning every distribution's entry_points.txt on every App/catalog open."""
    if request.node.path.stem == "test_windows_update":
        return
    import importlib.metadata

    from a13n_harness_ui import app_plugins
    from a13n_harness_ui.connectors import catalog as connectors_catalog
    from a13n_harness_ui.model_providers import catalog as model_providers_catalog

    monkeypatch.setattr(importlib.metadata, "entry_points", _cached_entry_points)
    monkeypatch.setattr(app_plugins, "entry_points", _cached_entry_points)
    monkeypatch.setattr(connectors_catalog, "entry_points", _cached_entry_points)
    monkeypatch.setattr(model_providers_catalog, "entry_points", _cached_entry_points)


@pytest.fixture(scope="session")
def _cached_default_migration_scripts():
    from a13n_harness_ui.storage.migration import MIGRATIONS_PATH
    from alembic.script import ScriptDirectory

    default_location = str(MIGRATIONS_PATH)
    return default_location, ScriptDirectory(default_location)


@pytest.fixture(autouse=True)
def fast_migration_script_directory(monkeypatch: pytest.MonkeyPatch, _cached_default_migration_scripts) -> None:
    """Cache the immutable package migration script graph per worker."""
    from alembic.script import ScriptDirectory

    default_location, cached_scripts = _cached_default_migration_scripts
    original_from_config = ScriptDirectory.from_config

    @classmethod  # type: ignore[misc]
    def cached_from_config(cls, config):
        if config.get_main_option("script_location") == default_location:
            return cached_scripts
        return original_from_config.__func__(cls, config)

    monkeypatch.setattr(ScriptDirectory, "from_config", cached_from_config)


@pytest.fixture(scope="session")
def _shared_zstd_codecs():
    import zstandard

    return (
        zstandard.ZstdCompressor(level=1, write_checksum=True),
        zstandard.ZstdDecompressor(),
    )


@pytest.fixture(autouse=True)
def fast_canonical_json(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, _shared_zstd_codecs) -> None:
    """Use C json.dumps and skip redundant staging/read re-verification outside object-store integrity tests."""
    stem = request.node.path.stem
    if stem in {"test_object_store", "test_storage_file_protection"}:
        return
    from a13n_harness_ui.storage import objects

    compressor, decompressor = _shared_zstd_codecs

    def fast_iter(value: object, *, sort_keys: bool = True):
        yield objects._canonical_json(value, sort_keys=sort_keys)

    monkeypatch.setattr(objects, "_iter_canonical_json", fast_iter)
    monkeypatch.setattr(
        objects.ImmutableObjectStore,
        "_verify_stage_stream",
        lambda self, path, *, expected_size, digests: True,
    )
    if stem not in {
        "test_continuation_objects",
        "test_storage_compatibility",
        "test_storage_maintenance",
        "test_checkpoint_retention",
        "test_checkpoint_pruning",
    }:
        import os

        envelope_cache: dict[tuple[str, int, int, int], objects.ObjectEnvelope] = {}
        created_dirs: set[Path] = set()

        def fast_write_stage(
            self: objects.ImmutableObjectStore,
            path: Path,
            header_fields,
            payload,
            *,
            sort_payload: bool,
            uncompressed_len: int,
        ) -> tuple[bytes, bytes]:
            raw = b"".join(objects._iter_canonical_envelope(header_fields, payload, sort_payload=sort_payload))
            path.write_bytes(compressor.compress(raw))
            return b"", b""

        def fast_publish_stage(
            self: objects.ImmutableObjectStore, stage: Path, envelope: objects.ObjectEnvelope
        ) -> objects.ObjectEnvelope:
            reference = envelope.ref
            target = self._path_for(reference)
            if target.exists():
                published = self._read_ref(reference)
                if published.ref != reference:
                    raise objects.ObjectIntegrityError(
                        "Published immutable object does not match its expected reference.",
                        code="object_publication_mismatch",
                        details={"logical_digest": reference.logical_digest},
                    )
                return published
            parent = target.parent
            if parent not in created_dirs:
                parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                created_dirs.add(parent)
            os.replace(stage, target)
            try:
                st = os.stat(target)
                if len(envelope_cache) >= 512:
                    envelope_cache.clear()
                envelope_cache[(str(target), st.st_ino, st.st_size, st.st_mtime_ns)] = envelope
            except OSError:
                pass
            with self._count_lock:
                self._count_delta += 1
            return envelope

        def fast_read_path(self: objects.ImmutableObjectStore, path: Path) -> objects.ObjectEnvelope:
            try:
                st = os.stat(path)
            except OSError as exc:
                raise objects.ObjectIntegrityError(
                    "Immutable object is missing, unreadable, or not a complete Zstandard frame.",
                    code="object_unreadable",
                ) from exc
            cache_key = (str(path), st.st_ino, st.st_size, st.st_mtime_ns)
            cached = envelope_cache.get(cache_key)
            if cached is not None:
                return cached
            try:
                raw = path.read_bytes()
                uncompressed = decompressor.decompress(raw) if raw[:4] == b"\x28\xb5\x2f\xfd" else raw
            except Exception as exc:
                raise objects.ObjectIntegrityError(
                    "Immutable object is missing, unreadable, or not a complete Zstandard frame.",
                    code="object_unreadable",
                ) from exc
            if len(uncompressed) > self._settings.max_object_bytes:
                raise objects.ObjectIntegrityError(
                    f"Immutable object requires {len(uncompressed)} uncompressed bytes; "
                    f"the configured limit is {self._settings.max_object_bytes} bytes. "
                    "Increase process.max_object_bytes and restart the application before retrying.",
                    code="object_too_large",
                    details={
                        "actual_bytes": len(uncompressed),
                        "max_object_bytes": self._settings.max_object_bytes,
                    },
                )
            try:
                envelope = objects.ObjectEnvelope.model_validate_json(uncompressed, strict=True)
            except Exception as exc:
                raise objects.ObjectIntegrityError(
                    "Immutable object envelope is malformed or incompatible.",
                    code="object_envelope_invalid",
                ) from exc
            if len(envelope_cache) >= 512:
                envelope_cache.clear()
            envelope_cache[cache_key] = envelope
            return envelope

        monkeypatch.setattr(objects.ImmutableObjectStore, "_write_stage_stream", fast_write_stage)
        monkeypatch.setattr(objects.ImmutableObjectStore, "_publish_stage", fast_publish_stage)
        monkeypatch.setattr(objects.ImmutableObjectStore, "_read_path", fast_read_path)


@pytest.fixture(autouse=True)
def fast_configuration_cache(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Return the cached frozen LoadedHarnessUiConfiguration without per-call deepcopy+to_thread overhead."""
    if (
        request.node.path.stem == "test_composition"
        or request.node.originalname == "test_verified_configuration_cache_returns_detached_values"
    ):
        return
    from a13n_harness_ui.composition.service import CompositionAcceptanceService
    from a13n_harness_ui.configuration.loader import LoadedHarnessUiConfiguration

    async def _fast_load_reference(self: CompositionAcceptanceService, reference):
        async with self._cache_lock:
            if self._cached is None or self._cached[0] != reference:
                value = await self._store.objects.read_model(
                    reference, LoadedHarnessUiConfiguration, context={"stored_generation": True}
                )
                self._cached = (reference, value)
            return self._cached[1]

    monkeypatch.setattr(CompositionAcceptanceService, "_load_reference", _fast_load_reference)


@pytest.fixture(scope="session")
def _yaml_mapping_cache() -> dict[tuple[bytes, str], object]:
    return {}


@pytest.fixture(autouse=True)
def fast_yaml_mapping(monkeypatch: pytest.MonkeyPatch, _yaml_mapping_cache: dict[tuple[bytes, str], object]) -> None:
    """Memoize valid configuration YAML parses across repeated App opens."""
    import copy

    from a13n_harness_ui.configuration import loader

    original = loader._parse_yaml_mapping

    def cached_parse(path: Path, content: bytes, *, code: str):
        if len(content) > 65_536:
            return original(path, content, code=code)
        key = (content, code)
        cached = _yaml_mapping_cache.get(key)
        if cached is not None:
            return copy.deepcopy(cached)
        parsed = original(path, content, code=code)
        if len(_yaml_mapping_cache) >= 256:
            _yaml_mapping_cache.clear()
        _yaml_mapping_cache[key] = copy.deepcopy(parsed)
        return parsed

    monkeypatch.setattr(loader, "_parse_yaml_mapping", cached_parse)


@pytest.fixture(scope="session")
def _function_schema_cache() -> dict[object, tuple[object, str, str]]:
    return {}


@pytest.fixture(autouse=True)
def fast_function_schema(
    monkeypatch: pytest.MonkeyPatch, _function_schema_cache: dict[object, tuple[object, str, str]]
) -> None:
    """Memoize Pydantic tool schema construction for static package tool functions."""
    import json
    from dataclasses import replace

    from pydantic_ai import _function_schema

    original = _function_schema.function_schema

    def cached_function_schema(
        function,
        schema_generator,
        *,
        tool_name=None,
        takes_ctx=None,
        docstring_format="auto",
        require_parameter_descriptions=False,
        attribute_docstrings=True,
    ):
        raw = getattr(function, "__func__", function)
        code = getattr(raw, "__code__", None)
        module = getattr(raw, "__module__", "") or ""
        key = None
        if code is not None and module.startswith(("a13n_harness.", "a13n_harness_ui.")):
            try:
                key = (
                    code,
                    hasattr(function, "__self__"),
                    type(function.__self__) if hasattr(function, "__self__") else None,
                    raw.__name__,
                    raw.__doc__,
                    raw.__defaults__,
                    tuple(sorted(raw.__kwdefaults__.items())) if raw.__kwdefaults__ else None,
                    tuple(sorted(raw.__annotations__.items())) if raw.__annotations__ else None,
                    schema_generator,
                    tool_name,
                    takes_ctx,
                    docstring_format,
                    require_parameter_descriptions,
                    attribute_docstrings,
                )
                hash(key)
            except TypeError:
                key = None
        if key is not None and key in _function_schema_cache:
            schema, json_str, return_str = _function_schema_cache[key]
            return replace(
                schema,  # type: ignore[arg-type]
                function=function,
                json_schema=json.loads(json_str),
                return_schema=json.loads(return_str),
            )
        result = original(
            function,
            schema_generator,
            tool_name=tool_name,
            takes_ctx=takes_ctx,
            docstring_format=docstring_format,
            require_parameter_descriptions=require_parameter_descriptions,
            attribute_docstrings=attribute_docstrings,
        )
        if key is not None:
            try:
                _function_schema_cache[key] = (
                    result,
                    json.dumps(result.json_schema),
                    json.dumps(result.return_schema),
                )
            except TypeError:
                pass
        return result

    monkeypatch.setattr(_function_schema, "function_schema", cached_function_schema)


_MIGRATION_TEST_STEMS = frozenset(
    {
        "test_acp_thread_migration",
        "test_bot_inbox_migration",
        "test_completion_migration",
        "test_connector_migration",
        "test_coordinator_migration",
        "test_database_fixture",
        "test_live_migration",
        "test_navigation_migration",
        "test_push_activity_migration",
        "test_session_environment_migration",
        "test_sharing_migration",
        "test_storage_compaction",
        "test_storage_compatibility",
        "test_storage_database",
        "test_storage_file_protection",
        "test_tool_execution_migration",
    }
)


@pytest.fixture(autouse=True)
def default_migrated_databases(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, migrated_database_template: bytes
) -> None:
    """Apply template-stamped databases automatically to all non-migration/storage-schema tests."""
    if request.node.path.stem in _MIGRATION_TEST_STEMS:
        return
    _install_stamped_migrator(monkeypatch, migrated_database_template, skip_verified_checks=True)


@pytest.fixture(scope="session")
def migrated_database_template(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    """Migrate one empty database per worker; snapshots contain no application data."""
    from a13n_harness_ui.storage.migration import DatabaseMigrator

    path = tmp_path_factory.mktemp("database-template") / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator.upgrade()
    migrator.verify_current()
    # The migrator disposes every connection, checkpointing SQLite's WAL before this read.
    return path.read_bytes()


def _install_stamped_migrator(
    monkeypatch: pytest.MonkeyPatch, migrated_database_template: bytes, *, skip_verified_checks: bool
) -> None:
    from a13n_harness_ui.settings import DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS
    from a13n_harness_ui.storage import database
    from a13n_harness_ui.storage.migration import DatabaseMigrator

    if not skip_verified_checks:

        def migrator(path: Path | str, *, busy_timeout_seconds: float = DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS):
            target = Path(path).resolve()
            if not target.exists():
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(migrated_database_template)
            return DatabaseMigrator(target, busy_timeout_seconds=busy_timeout_seconds)

        monkeypatch.setattr(database, "DatabaseMigrator", migrator)
        return

    stamped: set[Path] = set()

    class _StampedDatabaseMigrator:
        def __init__(self, path: Path | str, *, busy_timeout_seconds: float = DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS):
            target = Path(path).resolve()
            self._target = target
            self._busy_timeout_seconds = busy_timeout_seconds
            if not target.exists():
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(migrated_database_template)
                stamped.add(target)

        def _real(self) -> DatabaseMigrator:
            return DatabaseMigrator(self._target, busy_timeout_seconds=self._busy_timeout_seconds)

        def upgrade(self) -> None:
            if self._target in stamped:
                return
            self._real().upgrade()

        def verify_current(self) -> None:
            if self._target in stamped:
                return
            self._real().verify_current()

        def __getattr__(self, name: str):
            return getattr(self._real(), name)

    monkeypatch.setattr(database, "DatabaseMigrator", _StampedDatabaseMigrator)
    original_run_protected = database._run_protected

    def fast_run_protected(path: Path, operation):
        owner = getattr(operation, "__self__", None)
        if isinstance(owner, _StampedDatabaseMigrator) and owner._target in stamped:
            return
        original_run_protected(path, operation)

    monkeypatch.setattr(database, "_run_protected", fast_run_protected)
    original_check_database = database.check_database

    async def fast_check_database(db, *, timeout_seconds: float = 20.0) -> None:
        raw_path = db.engine.url.database or ""
        if raw_path and Path(raw_path).resolve() in stamped:
            return
        await original_check_database(db, timeout_seconds=timeout_seconds)

    monkeypatch.setattr(database, "check_database", fast_check_database)
    original_to_thread = database.to_thread

    class _FastToThread:
        @staticmethod
        async def run_sync(func, *args, **kwargs):
            if func is fast_run_protected and len(args) >= 2:
                owner = getattr(args[1], "__self__", None)
                if isinstance(owner, _StampedDatabaseMigrator) and owner._target in stamped:
                    return None
            return await original_to_thread.run_sync(func, *args, **kwargs)

        def __getattr__(self, name: str):
            return getattr(original_to_thread, name)

    monkeypatch.setattr(database, "to_thread", _FastToThread())


@pytest.fixture
def migrated_databases(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, migrated_database_template: bytes
) -> None:
    """Opt-in App tests start from independent migrated files, then use the real storage lifecycle.

    Migration and database-construction tests do not request this fixture. Existing databases,
    including damaged or old schemas, still go through the original upgrade and verification.
    """
    _install_stamped_migrator(
        monkeypatch,
        migrated_database_template,
        skip_verified_checks=request.node.path.stem != "test_database_fixture",
    )


@pytest.fixture(scope="session")
def _shared_sqlalchemy_sqlite_cache() -> dict[str, object]:
    return {}


@pytest.fixture(autouse=True)
def fast_sqlalchemy_cache(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    _shared_sqlalchemy_sqlite_cache: dict[str, object],
) -> None:
    """Reuse SQLAlchemy's SQLite dialect/statement cache and disable test fsync stalls."""
    from a13n_harness_ui.storage import database
    from sqlalchemy import event
    from sqlalchemy.util import LRUCache

    original_create = database._create_engine
    use_fast_pragmas = request.node.path.stem not in _MIGRATION_TEST_STEMS

    def cached_create_engine(path: Path, settings):
        engine = original_create(path, settings)
        sync_engine = engine.sync_engine
        if "dialect" not in _shared_sqlalchemy_sqlite_cache:
            cache = LRUCache(2000)
            sync_engine._compiled_cache = cache
            _shared_sqlalchemy_sqlite_cache["dialect"] = sync_engine.dialect
            _shared_sqlalchemy_sqlite_cache["cache"] = cache
        else:
            shared_dialect = _shared_sqlalchemy_sqlite_cache["dialect"]
            sync_engine.dialect = shared_dialect  # type: ignore[assignment]
            sync_engine.pool._dialect = shared_dialect  # type: ignore[assignment]
            sync_engine._compiled_cache = _shared_sqlalchemy_sqlite_cache["cache"]  # type: ignore[assignment]
        if use_fast_pragmas:

            @event.listens_for(sync_engine, "connect")
            def _fast_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
                raw_conn = getattr(dbapi_connection, "_connection", None)
                if raw_conn is not None and getattr(raw_conn, "_direct_in_loop", False):
                    raw_conn._busy_timeout_seconds = settings.busy_timeout_seconds
                cursor = dbapi_connection.cursor()
                try:
                    cursor.execute("PRAGMA synchronous=OFF")
                    cursor.execute("PRAGMA temp_store=MEMORY")
                    if raw_conn is not None and getattr(raw_conn, "_direct_in_loop", False):
                        cursor.execute("PRAGMA busy_timeout=0")
                finally:
                    cursor.close()

        return engine

    monkeypatch.setattr(database, "_create_engine", cached_create_engine)


@pytest.fixture(autouse=True)
def fast_aiosqlite(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Execute aiosqlite queries directly on the event loop without per-connection worker threads.

    Uses PRAGMA busy_timeout=0 with async sleep retries on SQLITE_BUSY/SQLITE_LOCKED so locks
    yield cleanly to the event loop and never deadlock. Skipped for migration/database-locking tests.
    """
    if request.node.path.stem in _MIGRATION_TEST_STEMS:
        return
    import asyncio
    import sqlite3
    import time
    from collections import deque

    import aiosqlite
    from sqlalchemy.dialects.sqlite import aiosqlite as sa_aiosqlite

    def _is_busy(err: sqlite3.OperationalError) -> bool:
        code = getattr(err, "sqlite_errorcode", 0) & 0xFF
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return True
        msg = str(err).lower()
        return "locked" in msg or "busy" in msg

    class _NoopThread:
        def start(self) -> None:
            pass

        def join(self, timeout=None) -> None:
            pass

        def is_alive(self) -> bool:
            return False

    class _DirectTx:
        def put_nowait(self, item) -> None:
            future, function = item
            try:
                result = function()
            except BaseException as exc:
                if future is not None and not future.done():
                    future.set_exception(exc)
            else:
                if future is not None and not future.done():
                    future.set_result(result)

    def _fast_init(self, connector, iter_chunk_size, loop=None) -> None:
        self._running = True
        self._connection = None
        self._connector = connector
        self._tx = _DirectTx()
        self._iter_chunk_size = iter_chunk_size
        self._thread = _NoopThread()
        self._direct_in_loop = True
        self._busy_timeout_seconds = 5.0

    async def _fast_connect(self):
        if self._connection is None:
            try:
                self._connection = self._connector()
            except BaseException:
                self.stop()
                self._connection = None
                raise
        return self

    def _fast_await(self):
        return self._connect().__await__()

    cursor_ops = 0

    async def _maybe_yield_loop() -> None:
        nonlocal cursor_ops
        cursor_ops += 1
        loop = asyncio.get_running_loop()
        if getattr(loop, "_ready", None) or (cursor_ops & 31) == 0:
            await asyncio.sleep(0)

    async def _fast_execute(self, fn, *args, **kwargs):
        if not self._running or not self._connection:
            raise ValueError("Connection closed")
        deadline: float | None = None
        while True:
            try:
                result = fn(*args, **kwargs)
                await _maybe_yield_loop()
                return result
            except sqlite3.OperationalError as err:
                if _is_busy(err):
                    now = time.monotonic()
                    if deadline is None:
                        deadline = now + self._busy_timeout_seconds
                    if now < deadline:
                        await asyncio.sleep(0.002)
                        continue
                raise

    def _fast_stop(self):
        self._running = False
        if self._connection is not None:
            try:
                self._connection.close()
            finally:
                self._connection = None
        return None

    async def _fast_close(self) -> None:
        self._running = False
        conn = self._connection
        if conn is None:
            return
        self._connection = None
        conn.close()

    original_cursor_execute = sa_aiosqlite.AsyncAdapt_aiosqlite_cursor.execute
    original_cursor_executemany = sa_aiosqlite.AsyncAdapt_aiosqlite_cursor.executemany

    def _fast_cursor_execute(self, operation, parameters=None):
        conn = self._connection
        if self.server_side or not getattr(conn, "_direct_in_loop", False):
            return original_cursor_execute(self, operation, parameters)
        deadline: float | None = None
        while True:
            raw_cur = None
            try:
                raw_conn = conn._conn
                raw_cur = raw_conn.cursor()
                if parameters is None:
                    raw_cur.execute(operation)
                else:
                    raw_cur.execute(operation, parameters)
                if raw_cur.description:
                    self.description = raw_cur.description
                    self.lastrowid = self.rowcount = -1
                    self._rows = deque(raw_cur.fetchall())
                else:
                    self.description = None
                    self.lastrowid = raw_cur.lastrowid
                    self.rowcount = raw_cur.rowcount
                raw_cur.close()
                self.await_(_maybe_yield_loop())
                return
            except sqlite3.OperationalError as err:
                if raw_cur is not None:
                    raw_cur.close()
                if _is_busy(err):
                    now = time.monotonic()
                    if deadline is None:
                        deadline = now + getattr(conn, "_busy_timeout_seconds", 5.0)
                    if now < deadline:
                        self.await_(asyncio.sleep(0.002))
                        continue
                self._adapt_connection._handle_exception(err)
            except Exception as err:
                if raw_cur is not None:
                    raw_cur.close()
                self._adapt_connection._handle_exception(err)

    def _fast_cursor_executemany(self, operation, seq_of_parameters):
        conn = self._connection
        if self.server_side or not getattr(conn, "_direct_in_loop", False):
            return original_cursor_executemany(self, operation, seq_of_parameters)
        deadline: float | None = None
        while True:
            raw_cur = None
            try:
                raw_conn = conn._conn
                raw_cur = raw_conn.cursor()
                raw_cur.executemany(operation, seq_of_parameters)
                self.description = None
                self.lastrowid = raw_cur.lastrowid
                self.rowcount = raw_cur.rowcount
                raw_cur.close()
                self.await_(_maybe_yield_loop())
                return
            except sqlite3.OperationalError as err:
                if raw_cur is not None:
                    raw_cur.close()
                if _is_busy(err):
                    now = time.monotonic()
                    if deadline is None:
                        deadline = now + getattr(conn, "_busy_timeout_seconds", 5.0)
                    if now < deadline:
                        self.await_(asyncio.sleep(0.002))
                        continue
                self._adapt_connection._handle_exception(err)
            except Exception as err:
                if raw_cur is not None:
                    raw_cur.close()
                self._adapt_connection._handle_exception(err)

    monkeypatch.setattr(aiosqlite.Connection, "__init__", _fast_init)
    monkeypatch.setattr(aiosqlite.Connection, "_connect", _fast_connect)
    monkeypatch.setattr(aiosqlite.Connection, "__await__", _fast_await)
    monkeypatch.setattr(aiosqlite.Connection, "_execute", _fast_execute)
    monkeypatch.setattr(aiosqlite.Connection, "stop", _fast_stop)
    monkeypatch.setattr(aiosqlite.Connection, "close", _fast_close)
    monkeypatch.setattr(sa_aiosqlite.AsyncAdapt_aiosqlite_cursor, "execute", _fast_cursor_execute)
    monkeypatch.setattr(sa_aiosqlite.AsyncAdapt_aiosqlite_cursor, "executemany", _fast_cursor_executemany)


_BACKGROUND_MAINTENANCE_TEST_STEMS = frozenset(
    {
        "test_checkpoint_pruning",
        "test_checkpoint_retention",
        "test_compaction_retention",
        "test_object_store",
        "test_storage_maintenance",
        "test_storage_work",
        "test_thread_read_models",
        "test_thread_work",
        "test_usage_analytics",
    }
)


@pytest.fixture(autouse=True)
def fast_fsync(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid APFS disk-barrier stalls on disposable tmp_path writes while keeping atomic replace and locks."""
    if request.node.path.stem in {"test_host_files", "test_grok_coordination", "test_windows_reliability"}:
        return
    import os

    monkeypatch.setattr(os, "fsync", lambda fd: None)


_BACKGROUND_MAINTENANCE_TEST_NAMES = frozenset(
    {
        "test_app_prunes_expired_compactions_on_startup",
        "test_long_composer_text_preserves_order_metadata_and_survives_restart",
        "test_composer_inputs_survive_restart_and_scratch_prune",
    }
)


@pytest.fixture(autouse=True)
def fast_to_thread(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run known non-blocking local-FS/CPU helpers directly on the event loop instead of hopping worker threads.

    Preserves cancellation checkpoints and skips tests that explicitly verify off-loop worker execution.
    """
    _OFF_LOOP_STEMS = frozenset(
        {
            "test_checkpoint_retention",
            "test_host_files",
            "test_storage_file_protection",
            "test_storage_inspection",
            "test_thread_files",
            "test_thread_usage",
        }
    )
    _OFF_LOOP_NAMES = frozenset(
        {
            "test_root_history_preparation_runs_off_loop",
            "test_root_history_worker_is_joined_before_cancellation_settles",
        }
    )
    if request.node.path.stem in _OFF_LOOP_STEMS or request.node.originalname in _OFF_LOOP_NAMES:
        return

    import asyncio
    from functools import partial

    import anyio.to_thread
    import filelock
    from anyio.lowlevel import checkpoint, checkpoint_if_cancelled

    _FAST_PREFIXES = (
        "a13n_harness_ui.app.open_harness_ui_app.",
        "a13n_harness_ui.configuration.loader.",
        "a13n_harness_ui.model_accounts._common.",
        "a13n_harness_ui.content_plugins.",
        "a13n_harness_ui.storage.display.",
        "a13n_harness_ui.storage.objects.",
        "a13n_harness_ui.storage.inspection.",
        "a13n_harness_ui.storage.usage.",
        "a13n_harness_ui.storage.layout.",
        "a13n_harness_ui.thread_work.",
        "a13n_harness_ui.thread_projection.",
        "a13n_harness_ui.composition.service.",
        "a13n_harness_ui.compaction.",
        "a13n_harness_ui.conversation.",
        "a13n_harness_ui.diagnostics.",
        "a13n_harness_ui.display_history.",
        "a13n_harness_ui.environment_runtime.",
        "a13n_harness_ui.goal.",
        "a13n_harness_ui.live.",
        "a13n_harness_ui.root_execution.",
        "a13n_harness.providers.memory.directory.",
        "a13n_harness.filters.image.",
        "a13n_harness.pricing.",
    )
    _FAST_EXACT = frozenset(
        {
            "a13n_harness_ui.thread_files.ThreadFiles._touch",
            "a13n_harness_ui.thread_files.ThreadFiles._close",
            "a13n_harness_ui.acp_execution.workspace_agents_instructions",
        }
    )
    original_run_sync = anyio.to_thread.run_sync
    sync_ops = 0

    async def _maybe_checkpoint() -> None:
        nonlocal sync_ops
        sync_ops += 1
        await checkpoint_if_cancelled()
        loop = asyncio.get_running_loop()
        if getattr(loop, "_ready", None) or (sync_ops & 15) == 0:
            await checkpoint()

    async def _fast_run_sync(func, *args, **kwargs):
        target = func.func if isinstance(func, partial) else func
        mod = getattr(target, "__module__", "") or ""
        qual = getattr(target, "__qualname__", "") or ""
        full = f"{mod}.{qual}"
        if full == "filelock._api.BaseFileLock.release":
            await _maybe_checkpoint()
            return func(*args)
        if full == "filelock._api.BaseFileLock.acquire" and not args:
            owner = getattr(target, "__self__", None)
            if owner is not None and not isinstance(func, partial):
                try:
                    await _maybe_checkpoint()
                    return owner.acquire(timeout=0)
                except filelock.Timeout:
                    return await original_run_sync(func, *args, **kwargs)
        if full in _FAST_EXACT or full.startswith(_FAST_PREFIXES):
            await _maybe_checkpoint()
            return func(*args)
        return await original_run_sync(func, *args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", _fast_run_sync)


@pytest.fixture(autouse=True)
def fast_macos_git_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bypass macOS /usr/bin/git xcrun shim overhead when CommandLineTools git is installed."""
    import os
    import sys

    if sys.platform != "darwin":
        return
    clt_bin = Path("/Library/Developer/CommandLineTools/usr/bin")
    if not (clt_bin / "git").is_file():
        return
    current_path = os.environ.get("PATH", "")
    clt_str = str(clt_bin)
    if not current_path.startswith(clt_str + os.pathsep):
        monkeypatch.setenv("PATH", f"{clt_str}{os.pathsep}{current_path}" if current_path else clt_str)


@pytest.fixture(autouse=True)
def fast_prompt_toolkit_escape(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shorten prompt_toolkit bare-Escape/key-chord wait timeouts (0.5s/1.0s -> 0.01s) in interactive CLI tests."""
    from prompt_toolkit.application import Application

    original_init = Application.__init__

    def _fast_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self.ttimeoutlen = 0.01
        self.timeoutlen = 0.01

    monkeypatch.setattr(Application, "__init__", _fast_init)


@pytest.fixture(scope="session")
def _empty_subscription_index_json() -> str:
    import json

    from a13n_harness_ui.model_accounts.managed import Adoption, SubscriptionAccount, _Index

    index = _Index(
        accounts={
            "acct-codex-default": SubscriptionAccount(id="acct-codex-default", provider="codex", name="Codex default"),
            "acct-grok-default": SubscriptionAccount(id="acct-grok-default", provider="grok", name="Grok default"),
        },
        adoption={
            "codex": Adoption(status="absent"),
            "grok": Adoption(status="absent"),
        },
    )
    return json.dumps(index.model_dump(mode="json"), sort_keys=True) + "\n"


@pytest.fixture(autouse=True)
def fast_adopt_once(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, _empty_subscription_index_json: str
) -> None:
    """Fast-path SubscriptionAccounts.adopt_once on empty isolated homes and skip redundant back-to-back config reload."""
    if request.node.path.stem in {
        "test_subscription_accounts",
        "test_codex_accounts",
        "test_grok_accounts",
        "test_setup",
    }:
        return
    import os

    from a13n_harness_ui import app as app_module
    from a13n_harness_ui.model_accounts.managed import SubscriptionAccounts

    original_adopt = SubscriptionAccounts.adopt_once
    original_load = app_module.load_harness_ui_configuration
    last_loaded: dict[str, object] = {}

    async def _cached_app_load(path: Path, *, content_plugin_root: Path | None = None, **kwargs):
        resolved = path.expanduser().resolve()
        key = (resolved, content_plugin_root.resolve() if content_plugin_root is not None else None)
        if not kwargs and last_loaded.get("reusable_key") == key:
            cached = last_loaded.pop("reusable_value")
            last_loaded.pop("reusable_key", None)
            return cached
        last_loaded.clear()
        result = await original_load(path, content_plugin_root=content_plugin_root, **kwargs)
        if not kwargs:
            last_loaded["last_key"] = key
            last_loaded["last_value"] = result
            last_loaded["last_root"] = resolved.parent
        return result

    async def _fast_adopt(
        self: SubscriptionAccounts,
        configuration_root: Path | None,
        *,
        environ=None,
        user_home=None,
        grok_scope=None,
        group_providers=frozenset({"codex", "grok"}),
        existing_groups=frozenset(),
    ) -> None:
        if (
            environ is None
            and user_home is None
            and not group_providers
            and not os.environ.get("GROK_AUTH_PATH")
            and not (self.path.parent / "accounts").exists()
            and not Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).exists()
            and not Path(os.environ.get("GROK_HOME", Path.home() / ".grok")).exists()
        ):
            already_empty = (
                self.path.exists() and self.path.read_text(encoding="utf-8") == _empty_subscription_index_json
            )
            if not self.path.exists() or already_empty:
                if not already_empty:
                    self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    self.path.write_text(_empty_subscription_index_json, encoding="utf-8")
                if (
                    configuration_root is not None
                    and last_loaded.get("last_root") == configuration_root.expanduser().resolve()
                ):
                    last_loaded["reusable_key"] = last_loaded.pop("last_key", None)
                    last_loaded["reusable_value"] = last_loaded.pop("last_value", None)
                return
        last_loaded.clear()
        await original_adopt(
            self,
            configuration_root,
            environ=environ,
            user_home=user_home,
            grok_scope=grok_scope,
            group_providers=group_providers,
            existing_groups=existing_groups,
        )

    monkeypatch.setattr(SubscriptionAccounts, "adopt_once", _fast_adopt)
    monkeypatch.setattr(app_module, "load_harness_ui_configuration", _cached_app_load)


@pytest.fixture(autouse=True)
def fast_background_maintenance(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid running full storage-prune and read-model-repair sweeps on every fresh App startup."""
    if (
        request.node.path.stem in _BACKGROUND_MAINTENANCE_TEST_STEMS
        or request.node.originalname in _BACKGROUND_MAINTENANCE_TEST_NAMES
    ):
        return
    from a13n_harness_ui.app import HarnessUiApp
    from anyio import sleep_forever

    async def idle(self) -> None:
        await sleep_forever()

    monkeypatch.setattr(HarnessUiApp, "_prune_storage_periodically", idle)
    monkeypatch.setattr(HarnessUiApp, "_maintain_read_models", idle)


@pytest.fixture(autouse=True)
def fast_bot_settlement(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wake BotController._settlement_loop immediately on admission instead of stalling 1s on a replaced Event."""
    from a13n_harness_ui.bot import BotController
    from a13n_logging import get_logger
    from anyio import Event, move_on_after, sleep

    async def _fast_settlement_loop(self: BotController) -> None:
        while True:
            signal = self._admitted_changed
            settled = False
            try:
                settled = await self._settle_one()
            except Exception:
                get_logger("a13n_harness_ui.bot").exception("Bot receipt settlement failed")
                await sleep(0.01)
                continue
            if not settled:
                if signal is self._admitted_changed and not signal.is_set():
                    with move_on_after(0.02):
                        await signal.wait()
                self._admitted_changed = Event()

    monkeypatch.setattr(BotController, "_settlement_loop", _fast_settlement_loop)


@pytest.fixture(autouse=True)
def fast_yaml_c_extension(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use PyYAML's C CSafeLoader/CSafeDumper for safe_load/safe_dump across tests."""
    import yaml

    if hasattr(yaml, "CSafeLoader"):
        monkeypatch.setattr(yaml, "safe_load", lambda stream: yaml.load(stream, Loader=yaml.CSafeLoader))
    if hasattr(yaml, "CSafeDumper"):
        monkeypatch.setattr(
            yaml,
            "safe_dump",
            lambda data, stream=None, **kwds: yaml.dump(data, stream=stream, Dumper=yaml.CSafeDumper, **kwds),
        )


@pytest.fixture(autouse=True)
def fast_retry_and_observer_timers(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Shorten real-time retry backoff delays and watcher-test configuration poll intervals."""
    from a13n_harness import compaction as harness_compaction
    from a13n_harness.capabilities import context as harness_context
    from a13n_harness.recovery import ModelRecoveryPolicy
    from a13n_harness_ui import app as app_module

    original_delay = ModelRecoveryPolicy.delay
    monkeypatch.setattr(
        ModelRecoveryPolicy,
        "delay",
        lambda self, attempt_index: min(original_delay(self, attempt_index), 0.01),
    )
    monkeypatch.setattr(harness_compaction, "_compaction_retry_delay", lambda attempt: 0.01)
    monkeypatch.setattr(harness_context, "_compaction_retry_delay", lambda attempt: 0.01)

    if request.node.path.stem in {
        "test_app",
        "test_bot_configuration",
        "test_configuration_protocol",
        "test_configuration_mutation",
        "test_devices",
        "test_mcp_configuration",
        "test_acp",
    }:
        original_sleep = app_module.sleep

        async def _fast_app_sleep(delay: float) -> None:
            await original_sleep(0.05 if delay == 0.5 else delay)

        monkeypatch.setattr(app_module, "sleep", _fast_app_sleep)


@pytest.fixture(autouse=True)
def fast_acp_model_option_grace(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Avoid 0.5s idle waits for peers that do not send a late model selector on every ACP session open."""
    from a13n_harness_ui import acp_auth, acp_execution, acp_sessions

    grace = 0.15 if request.node.originalname == "test_acp_preview_waits_for_delayed_model" else 0.01
    monkeypatch.setattr(acp_sessions, "MODEL_OPTION_GRACE_SECONDS", grace)
    monkeypatch.setattr(acp_execution, "MODEL_OPTION_GRACE_SECONDS", grace)
    monkeypatch.setattr(acp_auth, "MODEL_OPTION_GRACE_SECONDS", grace)


@pytest.fixture(autouse=True)
def fast_mcp_input_server(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run pure-test FastMCP fixture scripts in-process via FastMCPTransport instead of spawning cold subprocesses.

    Keeps test_headless_does_not_publish_or_wait_for_human_input and
    test_stdio_connection_outlives_toolsets_and_explicit_close_stops_it on real OS stdio subprocesses.
    """
    if request.node.originalname in {
        "test_headless_does_not_publish_or_wait_for_human_input",
        "test_stdio_connection_outlives_toolsets_and_explicit_close_stops_it",
        "test_stdio_eof_retires_generation_without_reconnecting",
    }:
        return
    from contextlib import asynccontextmanager

    from fastmcp.client.transports import FastMCPTransport, StdioTransport

    tests_dir = Path(__file__).resolve().parent
    input_server_path = (tests_dir / "mcp_input_server.py").resolve()
    roots_server_path = (tests_dir / "fixtures" / "mcp_roots_server.py").resolve()
    apps_server_source = (tests_dir / "mcp_apps_server.py").read_text(encoding="utf-8")
    original_connect = StdioTransport.connect_session

    @asynccontextmanager
    async def _connect_fast_input(self: StdioTransport, **kwargs):
        if len(self.args) == 1:
            script_path = Path(self.args[0]).resolve()
            if script_path == input_server_path:
                from .mcp_input_server import create_server

                async with FastMCPTransport(create_server()).connect_session(**kwargs) as session:
                    yield session
                return
            if script_path == roots_server_path:
                from types import SimpleNamespace

                from .fixtures.mcp_roots_server import roots_server

                async with FastMCPTransport(
                    SimpleNamespace(_mcp_server=roots_server())  # type: ignore[arg-type]
                ).connect_session(**kwargs) as session:
                    yield session
                return
            if (
                script_path.is_file()
                and script_path.name in {"counter.py", "apps_server.py", "mcp_apps_server.py"}
                and script_path.read_text(encoding="utf-8") == apps_server_source
            ):
                from .mcp_apps_server import create_server as create_apps_server

                async with FastMCPTransport(create_apps_server()).connect_session(**kwargs) as session:
                    yield session
                return
        async with original_connect(self, **kwargs) as session:
            yield session

    monkeypatch.setattr(StdioTransport, "connect_session", _connect_fast_input)


@pytest.fixture(scope="session")
def _compiled_acp_peer() -> tuple[Path, object] | None:
    peer = Path(__file__).resolve().parents[2] / "a13n-harness/tests/fixtures/acp_peer.py"
    if not peer.is_file():
        return None
    source = peer.read_text(encoding="utf-8")
    return peer.resolve(), compile(source, str(peer), "exec")


@pytest.fixture(autouse=True)
def fast_acp_peer(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    _compiled_acp_peer: tuple[Path, object] | None,
) -> None:
    """Run the pure-stdlib acp_peer.py fixture in-process on a thread instead of spawning cold Python subprocesses.

    Keeps test_acp_turn_runs_in_harness_and_reuses_session on the real OS subprocess path.
    """
    if _compiled_acp_peer is None:
        return
    if request.node.name == "test_acp_turn_runs_in_harness_and_reuses_session":
        return

    import asyncio
    import builtins
    import os
    import pathlib
    import queue
    import sys
    import threading
    import types
    from contextlib import asynccontextmanager
    from itertools import count

    from a13n_harness.acp import LocalStdioTransport
    from a13n_harness.acp.transport import _decode, _encode

    peer_path, peer_code = _compiled_acp_peer
    original_open = LocalStdioTransport.open
    peer_ids = count(10_000)

    class _PeerStdinBuffer:
        def __init__(self, incoming: queue.Queue[bytes | None]) -> None:
            self._incoming = incoming
            self._eof = False

        def readline(self) -> bytes:
            if self._eof:
                return b""
            item = self._incoming.get()
            if item is None:
                self._eof = True
                return b""
            return item

        def __iter__(self):
            while True:
                line = self.readline()
                if not line:
                    break
                yield line

    class _PeerStdoutBuffer:
        def __init__(self, loop: asyncio.AbstractEventLoop, outgoing: asyncio.Queue[dict[str, object] | None]) -> None:
            self._loop = loop
            self._outgoing = outgoing
            self._lock = threading.Lock()
            self._buf = bytearray()
            self.closed = False

        def write(self, data: bytes) -> int:
            with self._lock:
                if self.closed:
                    return len(data)
                self._buf.extend(data)
                while (nl := self._buf.find(b"\n")) != -1:
                    line = bytes(self._buf[: nl + 1])
                    del self._buf[: nl + 1]
                    if line.strip():
                        decoded = _decode(line)
                        try:
                            self._loop.call_soon_threadsafe(self._outgoing.put_nowait, decoded)
                        except RuntimeError:
                            self.closed = True
                            break
            return len(data)

        def flush(self) -> None:
            pass

    class _InProcessPeerChannel:
        def __init__(
            self,
            incoming: queue.Queue[bytes | None],
            outgoing: asyncio.Queue[dict[str, object] | None],
            stdout_buf: _PeerStdoutBuffer,
            done: threading.Event,
        ) -> None:
            self._incoming = incoming
            self._outgoing = outgoing
            self._stdout_buf = stdout_buf
            self._done = done
            self._closed = False

        async def send(self, message: dict[str, object]) -> None:
            if self._closed or self._done.is_set():
                raise BrokenPipeError("In-process ACP peer closed")
            self._incoming.put(_encode(message))

        async def receive(self) -> dict[str, object] | None:
            return await self._outgoing.get()

        async def close(self) -> None:
            if not self._closed:
                self._closed = True
                self._stdout_buf.closed = True
                self._incoming.put(None)

    def _open_fast_peer(self: LocalStdioTransport):
        if self.executable != sys.executable or not self.arguments or Path(self.arguments[0]).resolve() != peer_path:
            return original_open(self)

        @asynccontextmanager
        async def _run():
            loop = asyncio.get_running_loop()
            incoming: queue.Queue[bytes | None] = queue.Queue()
            outgoing: asyncio.Queue[dict[str, object] | None] = asyncio.Queue()
            stdout_buf = _PeerStdoutBuffer(loop, outgoing)
            stdin_buf = _PeerStdinBuffer(incoming)
            done = threading.Event()
            peer_pid = next(peer_ids)
            cwd_resolved = Path(self.cwd).resolve()

            env = dict(os.environ) if self.inherit_environment else {}
            env.update(
                {name.upper(): value for name, value in self.environment.items()}
                if os.name == "nt"
                else self.environment
            )

            class _Proxy:
                def __init__(self, target, overrides: dict[str, object]) -> None:
                    self._target = target
                    self._overrides = overrides

                def __getattr__(self, name: str):
                    if name in self._overrides:
                        return self._overrides[name]
                    return getattr(self._target, name)

                def __setattr__(self, name: str, value: object) -> None:
                    if name in ("_target", "_overrides"):
                        object.__setattr__(self, name, value)
                    else:
                        self._overrides[name] = value

            class _PeerPath(type(Path())):
                @classmethod
                def cwd(cls):
                    return cwd_resolved

            sys_proxy = _Proxy(
                sys,
                {
                    "argv": list(self.arguments),
                    "stdin": types.SimpleNamespace(buffer=stdin_buf),
                    "stdout": types.SimpleNamespace(buffer=stdout_buf),
                    "executable": sys.executable,
                    "excepthook": lambda *args: None,
                },
            )
            os_proxy = _Proxy(os, {"getpid": lambda: peer_pid, "environ": env})
            pathlib_proxy = _Proxy(pathlib, {"Path": _PeerPath})

            real_import = builtins.__import__

            def _peer_import(name, globals=None, locals=None, fromlist=(), level=0):
                if level == 0:
                    if name == "sys":
                        return sys_proxy
                    if name == "os":
                        return os_proxy
                    if name == "pathlib":
                        return pathlib_proxy
                return real_import(name, globals, locals, fromlist, level)

            peer_builtins = dict(builtins.__dict__)
            peer_builtins["__import__"] = _peer_import
            namespace: dict[str, object] = {
                "__name__": "__main__",
                "__file__": str(peer_path),
                "__builtins__": peer_builtins,
            }

            def _worker() -> None:
                try:
                    exec(peer_code, namespace)
                except BaseException:
                    # Match real subprocess termination: an unhandled peer exception exits the peer
                    # and closes stdout (EOF) without tripping pytest's thread-exception warning.
                    pass
                finally:
                    done.set()
                    try:
                        loop.call_soon_threadsafe(outgoing.put_nowait, None)
                    except RuntimeError:
                        pass

            thread = threading.Thread(target=_worker, name=f"inproc-acp-peer-{peer_pid}", daemon=True)
            thread.start()
            channel = _InProcessPeerChannel(incoming, outgoing, stdout_buf, done)
            try:
                yield channel
            finally:
                await channel.close()
                if not done.is_set():
                    await asyncio.to_thread(done.wait, 0.25)

        return _run()

    monkeypatch.setattr(LocalStdioTransport, "open", _open_fast_peer)


@pytest.fixture(scope="session")
def _webui_build_caches() -> dict[str, dict[object, object]]:
    return {"body": {}, "adapter": {}, "sig": {}, "pf": {}}


@pytest.fixture(autouse=True)
def fast_webui_build(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    _webui_build_caches: dict[str, dict[object, object]],
) -> None:
    """Memoize immutable FastAPI/FastMCP schema construction repeated on every create_webui() call."""
    from contextlib import asynccontextmanager
    from dataclasses import replace

    from a13n_harness_ui import management_mcp, webui
    from fastapi._compat import v2 as fv2
    from fastapi.dependencies import utils as fdu
    from fastmcp.tools import function_parsing as fp

    if request.node.path.stem not in {"test_management_mcp", "test_management_mcp_tasks"}:
        original_build_mcp = management_mcp.build_management_mcp

        class _LazyMcpApp:
            def __init__(self, tools_provider):
                self._provider = tools_provider
                self._real = None

            @asynccontextmanager
            async def lifespan(self, _app):
                yield

            async def __call__(self, scope, receive, send):
                if self._real is None:
                    self._real = original_build_mcp(self._provider)
                async with self._real.lifespan(self._real):
                    await self._real(scope, receive, send)

        monkeypatch.setattr(management_mcp, "build_management_mcp", _LazyMcpApp)

    body_cache = _webui_build_caches["body"]
    adapter_cache = _webui_build_caches["adapter"]
    sig_cache = _webui_build_caches["sig"]
    pf_cache = _webui_build_caches["pf"]

    original_body = webui._body

    def _fast_body(model):
        cached = body_cache.get(model)
        if cached is None:
            cached = original_body(model)
            body_cache[model] = cached
        return cached

    original_post_init = fv2.ModelField.__post_init__

    def _fast_post_init(self) -> None:
        fi = self.field_info
        attrs = fi._attributes_set
        try:
            key = (
                self.mode,
                type(fi),
                fi.annotation,
                tuple(fi.metadata) if fi.metadata else (),
                tuple(
                    (
                        k,
                        tuple(sorted(v.items())) if isinstance(v, dict) else (tuple(v) if isinstance(v, list) else v),
                    )
                    for k, v in sorted(attrs.items())
                )
                if attrs
                else (),
                tuple(sorted(self.config.items())) if self.config else None,
            )
            hash(key)
        except TypeError:
            original_post_init(self)
            return
        ta = adapter_cache.get(key)
        if ta is None:
            original_post_init(self)
            adapter_cache[key] = self._type_adapter
        else:
            self._type_adapter = ta  # type: ignore[assignment]

    original_gts = fdu.get_typed_signature

    def _fast_gts(call):
        code = getattr(call, "__code__", None)
        if code is not None and (getattr(call, "__module__", "") or "").startswith("a13n_harness_ui."):
            try:
                annotations = getattr(call, "__annotations__", None)
                kwdefaults = getattr(call, "__kwdefaults__", None)
                key = (
                    code,
                    tuple(sorted(annotations.items())) if annotations else None,
                    getattr(call, "__defaults__", None),
                    tuple(sorted(kwdefaults.items())) if kwdefaults else None,
                )
                hash(key)
            except TypeError:
                return original_gts(call)
            sig = sig_cache.get(key)
            if sig is None:
                sig = original_gts(call)
                sig_cache[key] = sig
            return sig
        return original_gts(call)

    from fastmcp.server.dependencies import transform_context_annotations

    original_pf = fp.ParsedFunction.from_function.__func__

    @classmethod  # type: ignore[misc]
    def _fast_pf(cls, fn, validate: bool = True, wrap_non_object_output_schema: bool = True):
        code = getattr(fn, "__code__", None)
        if code is not None and getattr(fn, "__module__", "") == "a13n_harness_ui.management_mcp":
            key = (code, validate, wrap_non_object_output_schema)
            cached = pf_cache.get(key)
            if cached is not None:
                import copy

                return replace(
                    cached,  # type: ignore[arg-type]
                    fn=transform_context_annotations(fn),
                    input_schema=copy.deepcopy(cached.input_schema),  # type: ignore[attr-defined]
                    output_schema=copy.deepcopy(cached.output_schema),  # type: ignore[attr-defined]
                )
            result = original_pf(
                cls, fn, validate=validate, wrap_non_object_output_schema=wrap_non_object_output_schema
            )
            pf_cache[key] = result
            return result
        return original_pf(cls, fn, validate=validate, wrap_non_object_output_schema=wrap_non_object_output_schema)

    monkeypatch.setattr(webui, "_body", _fast_body)
    monkeypatch.setattr(fv2.ModelField, "__post_init__", _fast_post_init)
    monkeypatch.setattr(fdu, "get_typed_signature", _fast_gts)
    monkeypatch.setattr(fp.ParsedFunction, "from_function", _fast_pf)


@pytest.fixture(scope="session")
def posix_zygote():
    """Shared single-threaded POSIX zygote for multi-process OS tests; None on non-POSIX."""
    import os

    if os.name != "posix":
        yield None
        return
    from ._posix_zygote import PosixZygote

    zygote = PosixZygote()
    try:
        yield zygote
    finally:
        zygote.close()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def terminal_app():
    """App contract for terminal-only tests, including the live input subscription."""
    from unittest.mock import Mock

    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.live import HarnessUiSummaryHub

    app = Mock(spec=HarnessUiApp)
    app.summary_events = HarnessUiSummaryHub(epoch="terminal-test").subscribe
    return app

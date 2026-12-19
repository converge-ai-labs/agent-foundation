"""Exercise configuration checks and App source ownership against isolated local storage."""

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.cli import cli
from a13n_harness_ui.configuration import ResourceMutationRequest, load_harness_ui_configuration
from a13n_harness_ui.errors import ConfigurationError, StoreConflictError
from a13n_harness_ui.extensions import LOCAL_ENVD_ADAPTER_KEY
from a13n_harness_ui.storage import ImmutableObjectStore, ObjectKind, StorageLayout
from a13n_harness_ui.storage.migration import DatabaseMigrator
from alembic import command
from anyio import fail_after
from click.testing import CliRunner

from .app_test_support import _settings, _write_configuration
from .test_subscription_accounts import _external


def _config(root: Path, data: Path, action: str, *, exit_code: int = 0) -> dict:
    result = CliRunner().invoke(
        cli,
        ["--config", str(root), "--data-root", str(data), "config", action, "--format", "json"],
        catch_exceptions=False,
    )
    assert result.exit_code == exit_code, result.output
    return json.loads(result.stdout)


def test_config_checks_do_not_bootstrap_the_app(tmp_path: Path) -> None:
    _external(tmp_path / "isolated-home")
    data = tmp_path / "state"
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text("not: [valid\n")
    assert _config(root, data, "path") == {"configuration_path": str(root.resolve()), "data_root": str(data.resolve())}
    assert _config(root, data, "validate", exit_code=1)["valid"] is False
    _write_configuration(tmp_path)
    result = _config(root, data, "validate")
    assert result["valid"] and result["candidate_generation_digest"]
    assert result["accepted_generation_digest"] is None
    assert not data.exists()

    async def start() -> None:
        async with open_harness_ui_app(_settings(data), configuration_path=root) as app:
            assert (await app.status()).accepted_generation_digest == result["candidate_generation_digest"]
            assert (await app.subscription_accounts.get("acct-codex-default")).upstream_account_id == "upstream-codex"

    asyncio.run(start())


@pytest.mark.anyio
async def test_validation_uses_candidate_not_the_open_apps_head(tmp_path: Path) -> None:
    root = _write_configuration(tmp_path)
    data = tmp_path / "state"
    candidate = tmp_path / "other" / root.name
    candidate.parent.mkdir()
    _write_configuration(candidate.parent, instructions="Other Agent")
    async with open_harness_ui_app(_settings(data), configuration_path=root) as app:
        original = await app.current_configuration()
        assert original is not None
        result = await asyncio.to_thread(_config, candidate, data, "validate")
        assert result["candidate_generation_digest"] != original.source_digest
        assert await app.current_configuration() == original
        profile = candidate.parent / "extensions" / "custom.yaml"
        profile.parent.mkdir()
        profile.write_text(
            'schema_version: "1"\nkind: environment_profile\nid: environment-custom\nname: Custom\n'
            f"provider_key: absent_provider\nadapter_key: {LOCAL_ENVD_ADAPTER_KEY}\n"
        )
        invalid = await asyncio.to_thread(_config, candidate, data, "validate", exit_code=1)
        assert invalid["error"]["code"] == "environment_provider_missing"
        with pytest.raises(StoreConflictError, match="--data-root"):
            async with open_harness_ui_app(_settings(data), configuration_path=candidate):
                pytest.fail("A different source took over the data root")
        assert await app.current_configuration() == original


@pytest.mark.anyio
async def test_concurrent_first_open_binds_one_path_and_allows_same_source(tmp_path: Path) -> None:
    settings = _settings(tmp_path / "state")
    roots = (tmp_path / "a.yaml", tmp_path / "b.yaml")
    for root in roots:
        root.write_text('schema_version: "1"\n')

    async def start(path: Path) -> Path | None:
        try:
            async with open_harness_ui_app(settings, configuration_path=path):
                return path
        except StoreConflictError as exc:
            assert exc.code == "configuration_source_conflict"
            return None

    results = await asyncio.gather(*(start(path) for path in roots))
    (winner,) = [path for path in results if path is not None]
    async with (
        open_harness_ui_app(settings, configuration_path=winner) as first,
        open_harness_ui_app(settings, configuration_path=winner) as second,
    ):
        winner.write_text('schema_version: "1"\ndisplay: {show_status: false}\n')
        updated = await first.reload_configuration()
        assert updated is not None and not updated.document.display.show_status
        assert await second.current_configuration() == updated


@pytest.mark.anyio
async def test_legacy_root_name_guards_first_binding_and_historical_loads(tmp_path: Path) -> None:
    settings = _settings(tmp_path / "state")
    root = _write_configuration(tmp_path)
    historical = await load_harness_ui_configuration(root)
    layout = StorageLayout.from_root(settings.storage.data_root)
    layout.prepare()
    objects = ImmutableObjectStore(layout, settings.storage, producer_release="test-release")
    generation = await objects.publish_model(object_kind=ObjectKind.configuration_generation, value=historical)
    DatabaseMigrator(layout.database)._run(lambda config: command.upgrade(config, "dd917ec76698"), write=True)
    with closing(sqlite3.connect(layout.database)) as db, db:
        db.execute(
            "INSERT INTO accepted_configuration (generation_digest, object_schema_version, object_digest, accepted_at) "
            "VALUES (?, ?, ?, CURRENT_TIMESTAMP)",
            (historical.source_digest, generation.ref.object_schema_version, generation.ref.logical_digest),
        )
        db.execute("INSERT INTO current_configuration VALUES (1, ?)", (historical.source_digest,))
        db.execute(
            "INSERT INTO configuration_source (generation_digest, relative_path, source_digest, resource_kind) "
            "VALUES (?, ?, ?, 'root')",
            (historical.source_digest, root.name, historical.root_digest),
        )
    wrong = tmp_path / "different.yaml"
    wrong.write_bytes(root.read_bytes())
    with pytest.raises(StoreConflictError, match="--data-root"):
        async with open_harness_ui_app(settings, configuration_path=wrong):
            pytest.fail("Overrode the existing root filename")
    root.write_text(root.read_text() + "display: {show_status: false}\n")
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        current = await app.current_configuration()
        assert current is not None and current.source_digest != historical.source_digest
    async with open_harness_ui_app(settings) as reopened:
        assert await reopened.current_configuration() == current
        assert await reopened._configurations.load(historical.source_digest) == historical


@pytest.mark.anyio
async def test_pathless_onboarding_does_not_claim_a_synthetic_filename(tmp_path: Path) -> None:
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings):
        pass
    root = tmp_path / "custom.yaml"
    root.write_text('schema_version: "1"\n')
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        assert await app.current_configuration() == await load_harness_ui_configuration(root)


@pytest.mark.anyio
async def test_bound_yaml_retarget_keeps_accepted_head_and_rejects_mutations(tmp_path: Path) -> None:
    configuration = _write_configuration(tmp_path)
    alias = tmp_path / "alias.yaml"
    try:
        alias.symlink_to(configuration)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    other = tmp_path / "other" / configuration.name
    other.parent.mkdir()
    _write_configuration(other.parent, instructions="Different Agent")
    other_contents = other.read_bytes()
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=alias) as app:
        original = await app.current_configuration()
        assert original is not None
        async with app.summary_events() as events:
            configuration.unlink()
            configuration.symlink_to(other)
            with fail_after(5):
                while (await app.status()).candidate_error_code != "configuration_source_conflict":
                    await events.receive()
            assert app.configuration_root == configuration.parent.resolve()
            assert await app.reload_configuration() == original
            with pytest.raises(ConfigurationError, match="--data-root"):
                await app.mutate_configuration(
                    relative_path=configuration.name, request=ResourceMutationRequest(content='schema_version: "1"\n')
                )
            assert other.read_bytes() == other_contents
            assert await app.current_configuration() == original
            configuration.unlink()
            _write_configuration(tmp_path, instructions="Repaired Agent")
            with fail_after(5):
                while (await app.status()).candidate_error_code is not None:
                    await events.receive()
            assert await app.current_configuration() == await load_harness_ui_configuration(configuration)
    async with open_harness_ui_app(settings, configuration_path=configuration) as reopened:
        assert await reopened.current_configuration() == await load_harness_ui_configuration(configuration)

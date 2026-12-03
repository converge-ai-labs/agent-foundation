import json
from math import inf
from pathlib import Path

import anyio
import pytest
from a13n_harness_ui import dictation_workspace
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.dictation import DictationResult
from a13n_harness_ui.environment_bindings import EnvironmentBindingSelection
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.surfaces import NewThreadDefaults

from .test_app import _settings, _write_configuration
from .test_device_configuration import device
from .test_dictation import recording
from .test_subscription_routing import _accounts

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("selection", ["account", "group", "default"])
async def test_explicit_subscription_source_without_model_resources(tmp_path: Path, monkeypatch, selection):
    data = tmp_path / "data"
    catalog, accounts, group = await _accounts(data)
    config = tmp_path / "config.yaml"
    options = {"model": "gpt-5.6-luna"}
    if selection == "account":
        options["account"] = accounts[1].id
    elif selection == "group":
        options["group"] = group.id
        directory = tmp_path / "subscription_groups"
        directory.mkdir()
        (directory / "test.yaml").write_text(group.model_dump_json())
    config.write_text(json.dumps({"schema_version": "1", "dictation": {"backend": "codex", "codex": options}}))
    captured = []

    async def transcribe(request, selected_group, selected_accounts, usage, model_name, **kwargs):
        captured.append((tuple(member.account for member in selected_group.accounts), model_name))
        return DictationResult(text="Insert this.")

    monkeypatch.setattr("a13n_harness_ui.app.transcribe_subscription", transcribe)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=data), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        if selection == "default":
            # The default group refers to the native default login, not every account.
            native = app.subscription_accounts.store(await app.subscription_accounts.get("acct-codex-default"))
            native.policy.path.parent.mkdir(parents=True, exist_ok=True)
            native.policy.path.write_bytes(catalog.store(accounts[0]).policy.path.read_bytes())
        assert (await app.transcribe(recording())).text == "Insert this."
        assert len(captured) == 1 and captured[0][1] == "gpt-5.6-luna"
        if selection == "account":
            assert captured[0][0] == (accounts[1].id,)
        elif selection == "group":
            assert captured[0][0] == tuple(account.id for account in accounts)
        else:
            assert captured[0][0] == ("acct-codex-default",)
        assert not (tmp_path / "models").exists()
        if selection == "default":
            assert any(g.id == "codex-default" for g in (await app.subscriptions()).groups)


async def test_login_does_not_enable_dictation(tmp_path: Path, monkeypatch):
    data = tmp_path / "data"
    await _accounts(data)
    config = tmp_path / "config.yaml"
    config.write_text('schema_version: "1"\n')

    async def unexpected(*args, **kwargs):
        pytest.fail("Login alone must not activate the Codex backend")

    monkeypatch.setattr("a13n_harness_ui.app.transcribe_subscription", unexpected)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=data), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        with pytest.raises(HarnessUiError) as error:
            await app.transcribe(recording())
        assert error.value.code == "dictation_unconfigured"


async def test_deleted_default_group_is_not_recreated_for_dictation(tmp_path: Path):
    await _accounts(tmp_path / "data")
    config = tmp_path / "config.yaml"
    config.write_text('schema_version: "1"\ndictation:\n  backend: codex\n')
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config):
        pass
    default = tmp_path / "subscription_groups" / "codex-default.yaml"
    default.unlink()
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        with pytest.raises(HarnessUiError) as error:
            await app.transcribe(recording())
        assert error.value.code == "dictation_unconfigured"
        assert not default.exists()


@pytest.mark.parametrize("unavailable", ["signed_out", "disabled", "exhausted"])
async def test_unavailable_account_has_structured_error(tmp_path: Path, monkeypatch, unavailable):
    from a13n_harness.models.codex_dictation import CodexDictationError

    data = tmp_path / "data"
    catalog, accounts, _ = await _accounts(data)
    account = accounts[0]
    if unavailable == "signed_out":
        catalog.store(account).policy.path.unlink()
    elif unavailable == "disabled":
        await catalog.update(account.id, enabled=False)
    config = tmp_path / "config.yaml"
    config.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "dictation": {"backend": "codex", "codex": {"account": account.id}},
            }
        )
    )
    calls = []

    async def rejected(*args, **kwargs):
        calls.append(True)
        raise CodexDictationError("rate limited", status_code=429)

    monkeypatch.setattr("a13n_harness.models.codex_dictation.transcribe", rejected)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=data), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        with pytest.raises(HarnessUiError) as error:
            await app.transcribe(recording())
        assert error.value.code == "subscription_group_unavailable"
        assert len(calls) == (1 if unavailable == "exhausted" else 0)


async def test_workspace_uses_only_selected_project_or_saved_thread_scope(tmp_path, monkeypatch):
    # Exercise scope selection independently of the best-effort lookup deadline.
    monkeypatch.setattr("a13n_harness_ui.app._DICTATION_REFERENCE_SECONDS", inf)
    config = _write_configuration(tmp_path)
    with config.open("a") as stream:
        stream.write("dictation: {backend: codex}\n")
    (tmp_path / "AGENTS.md").write_text("Global spelling: Harness.", encoding="utf-8")
    devices = tmp_path / "devices"
    devices.mkdir()
    (devices / "build.yaml").write_text(device().model_dump_json(), encoding="utf-8")
    configured = tmp_path / "workspace"
    one, two, linked = (tmp_path / label for label in ("first", "second", "linked"))
    for root in (configured, one, two, linked):
        root.mkdir(exist_ok=True)
        (root / "AGENTS.md").write_text(f"{root.name} terms", encoding="utf-8")
        (root / f"{root.name}-vocabulary").mkdir()
    captured = []

    async def transcribe(request, *args, reference, **kwargs):
        with anyio.fail_after(10):
            captured.append(json.loads(await reference())["workspace_context"])
        return DictationResult(text="ok")

    monkeypatch.setattr("a13n_harness_ui.app.transcribe_subscription", transcribe)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=config, share_computer=True, instrumentation=None
    ) as app:
        thread = await app.create_thread(
            defaults=NewThreadDefaults(local_roots=(str(one), str(two)), default_environment="workspace-2")
        )
        empty = await app.create_thread(defaults=NewThreadDefaults(local_roots=()))
        thread_files = await app.create_thread(defaults=NewThreadDefaults(default_environment="thread-files"))
        remote = await app.create_thread(
            defaults=NewThreadDefaults(
                environment_bindings=(
                    EnvironmentBindingSelection(device_id="device-build", alias="remote", working_directory="/code"),
                ),
                default_environment="remote",
            )
        )
        await app._thread_links.link(thread.thread_id, "worktree", str(linked), None, allow_host_git=False)
        for thread_id, project_id in (
            (None, "project-main"),
            (None, "project-deleted"),
            ("thread-missing", "project-main"),
            (empty.thread_id, None),
            (thread_files.thread_id, None),
            (remote.thread_id, None),
            (thread.thread_id, "project-deleted"),
            (BOT_THREAD_ID, "project-main"),
        ):
            assert (await app.transcribe(recording(thread_id=thread_id, project_id=project_id))).text == "ok"
        assert await app._store.threads.get(BOT_THREAD_ID) is None
        assert not (tmp_path / "bot").exists()
        await app._threads.bot_thread()
        (tmp_path / "bot" / "AGENTS.md").write_text("Bot terms", encoding="utf-8")
        await app.transcribe(recording(thread_id=BOT_THREAD_ID, project_id="project-main"))

    global_only = {"global_guidance": "Global spelling: Harness."}
    project_only = {**global_only, "project": "Main"}
    if not dictation_workspace._DIRECTORY_FDS:
        for item in captured:
            assert "directories" not in item and "project_guidance" not in item
    expected = [
        {
            **project_only,
            "root": "workspace",
            "project_guidance": "workspace terms",
            "directories": ["workspace-vocabulary"],
        },
        global_only,
        global_only,
        project_only,
        project_only,
        project_only,
        {**project_only, "root": "second", "project_guidance": "second terms", "directories": ["second-vocabulary"]},
        global_only,
        {**global_only, "root": "bot", "project_guidance": "Bot terms"},
    ]
    if not dictation_workspace._DIRECTORY_FDS:
        expected = [
            {key: value for key, value in item.items() if key not in {"directories", "project_guidance"}}
            for item in expected
        ]
    assert captured == expected


@pytest.mark.parametrize("words", [0, 10])
async def test_context_word_budget_and_host_sharing_gate(tmp_path, monkeypatch, words):
    config = _write_configuration(tmp_path)
    with config.open("a") as stream:
        stream.write(f"dictation: {{backend: codex, context_words: {words}}}\n")
    (tmp_path / "AGENTS.md").write_text("Global spelling: Harness.", encoding="utf-8")

    async def transcribe(request, *args, reference, **kwargs):
        assert request.title == "Keep title"
        assert request.context == "Explicit quote"
        assert request.draft.selected == "Explicit selection"
        if words:
            assert request.focus_names == ["capture.diff"]
            assert json.loads(await reference())["workspace_context"] == {
                "global_guidance": "Global spelling: Harness.",
                "project": "Main",
                "root": "workspace",
            }
        else:
            assert reference is None
            assert not request.focus_names
        return DictationResult(text="ok")

    async def read_nothing(path):
        pytest.fail("Host filesystem collection was not authorized")

    monkeypatch.setattr("a13n_harness_ui.app.transcribe_subscription", transcribe)
    monkeypatch.setattr("a13n_harness_ui.app.local_workspace_reference", read_nothing)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=config, share_computer=not words, instrumentation=None
    ) as app:
        await app.transcribe(
            recording(
                project_id="project-main",
                focus_names=["/private/capture.diff"],
                title="Keep title",
                context="Explicit quote",
                draft={"selected": "Explicit selection"},
            )
        )


@pytest.mark.parametrize("failure", ["slow", "error"])
async def test_slow_or_broken_workspace_preserves_metadata_and_global_guidance(tmp_path, monkeypatch, failure):
    config = _write_configuration(tmp_path)
    (tmp_path / "AGENTS.md").write_text("Global reference", encoding="utf-8")
    entered = anyio.Event()
    done = anyio.Event()

    async def collect(path):
        entered.set()
        try:
            if failure == "error":
                raise OSError("unreadable")
            await anyio.sleep_forever()
        finally:
            done.set()

    monkeypatch.setattr("a13n_harness_ui.app.local_workspace_reference", collect)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=config, share_computer=True, instrumentation=None
    ) as app:
        source = await app.current_configuration()
        assert source is not None
        with anyio.fail_after(1):
            workspace = await app._dictation_reference(recording(project_id="project-main"), source)
        assert entered.is_set() and done.is_set()
        assert json.loads(workspace)["workspace_context"] == {
            "project": "Main",
            "root": "workspace",
            "global_guidance": "Global reference",
        }


async def test_shielded_thread_lookup_can_finish_after_dictation_budget(tmp_path, monkeypatch):
    config = _write_configuration(tmp_path)
    (tmp_path / "AGENTS.md").write_text("Global reference", encoding="utf-8")
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=config, instrumentation=None
    ) as app:
        source = await app.current_configuration()
        assert source is not None
        entered, release, finished = anyio.Event(), anyio.Event(), anyio.Event()

        async def slow_get(thread_id):
            with anyio.CancelScope(shield=True):
                entered.set()
                await release.wait()
                finished.set()
            return None

        monkeypatch.setattr(app._store.threads, "get", slow_get)
        try:
            with anyio.fail_after(1):
                workspace = await app._dictation_reference(
                    recording(thread_id="thread-slow", project_id="project-main"), source
                )
            assert entered.is_set() and not finished.is_set()
            assert json.loads(workspace)["workspace_context"] == {"global_guidance": "Global reference"}
        finally:
            release.set()
        with anyio.fail_after(1):
            await finished.wait()

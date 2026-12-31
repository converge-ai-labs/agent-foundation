import json
from base64 import b64decode, b64encode
from contextlib import asynccontextmanager
from math import inf
from pathlib import Path

import anyio
import httpx
import pytest
from a13n_harness_ui import dictation_workspace
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.dictation import DictationResult
from a13n_harness_ui.environment_bindings import EnvironmentBindingSelection
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.surfaces import NewThreadDefaults
from a13n_harness_ui.webui import create_webui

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


@asynccontextmanager
async def dictation_server(tmp_path: Path, *, backend: str, context_words: int = 2000):
    data = tmp_path / "data"
    _, accounts, _ = await _accounts(data)
    config = tmp_path / "config.yaml"
    config.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "dictation": {"backend": backend, "context_words": context_words, "codex": {"account": accounts[0].id}},
            }
        )
    )
    server = create_webui(
        lambda: open_harness_ui_app(_settings(data), configuration_path=config, instrumentation=None),
        api_key="dictation-test-key",
    )
    async with server.router.lifespan_context(server):
        yield server, accounts[0].id


@pytest.mark.parametrize("context_words", [0, 20])
async def test_codex_incremental_http_separates_recognition_and_cleanup(tmp_path, monkeypatch, context_words):
    audio = recording().audio
    calls = []

    async def recognize(wav, credentials, *, configuration, response_headers):
        assert wav == b64decode(audio)
        calls.append(("asr", (await credentials.load()).account_id))
        return ""

    async def workspace(self, request, source):
        calls.append(("workspace", request.thread_id, request.project_id))
        return "workspace reference"

    async def clean(request, transcript, model, *, workspace):
        calls.append(("cleanup", transcript, request.focus_names, workspace))
        if transcript == "keep the original":
            raise RuntimeError("Provider unavailable")
        assert request.title == "Checkout"
        assert request.context == "Nearby message"
        assert request.draft.selected == "Current selection"
        return DictationResult(text="Cleaned text")

    monkeypatch.setattr("a13n_harness.models.codex_dictation.transcribe", recognize)
    monkeypatch.setattr("a13n_harness_ui.app.HarnessUiApp._dictation_reference", workspace)
    monkeypatch.setattr("a13n_harness_ui.dictation.clean_transcript", clean)
    async with (
        dictation_server(tmp_path, backend="codex", context_words=context_words) as (server, account),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost") as client,
    ):
        chunk = "/api/dictation/chunk"
        finalize = "/api/dictation/finalize"
        for route, body in ((chunk, {"audio": audio}), (finalize, {"transcript": "some words"})):
            assert (await client.post(route, json=body)).status_code == 401
        client.headers["Authorization"] = "Bearer dictation-test-key"
        for invalid_audio in ("invalid-encoding!!!", "YXNkZg==", "A" * 2_500_004):
            invalid = await client.post(chunk, json={"audio": invalid_audio})
            assert invalid.json()["error"]["code"] == "request_invalid"
        result = await client.post(chunk, json={"audio": audio})
        assert result.json() == {"text": ""}
        assert calls == [("asr", account)]
        calls.clear()

        empty = await client.post(finalize, json={"transcript": "  "})
        assert empty.json() == {"text": "", "warning": None}
        invalid = await client.post(finalize, json={"transcript": "hello", "focus_names": ["file.txt"] * 9})
        assert invalid.json()["error"]["code"] == "request_invalid"
        assert calls == []
        payload = {
            "transcript": " first segment. second segment. ",
            "thread_id": "thread-fixture",
            "project_id": "project-fixture",
            "focus_names": ["/private/checkout.ts"],
            "title": "Checkout",
            "context": "Nearby message",
            "draft": {"selected": "Current selection"},
        }
        result = await client.post(finalize, json=payload)
        assert result.json() == {"text": "Cleaned text", "warning": None}
        assert calls == (
            [
                ("workspace", "thread-fixture", "project-fixture"),
                ("cleanup", "first segment. second segment.", ["checkout.ts"], "workspace reference"),
            ]
            if context_words
            else [("cleanup", "first segment. second segment.", [], "")]
        )
        result = await client.post(finalize, json={"transcript": "keep the original"})
        assert result.json() == {"text": "keep the original", "warning": "cleanup_failed"}


async def test_incremental_http_rejects_model_backend(tmp_path):
    async with (
        dictation_server(tmp_path, backend="model") as (server, _),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server),
            base_url="http://localhost",
            headers={"Authorization": "Bearer dictation-test-key"},
        ) as client,
    ):
        for path, payload in (
            ("/api/dictation/chunk", {"audio": recording().audio}),
            ("/api/dictation/finalize", {"transcript": "some words"}),
        ):
            result = await client.post(path, json=payload)
            assert not result.is_success
            assert result.json()["error"]["code"] == "dictation_unconfigured"


async def test_finalize_http_disconnect_cancels_cleanup(tmp_path, monkeypatch):
    started = anyio.Event()
    cancelled = anyio.Event()

    async def cleanup(*args, **kwargs):
        started.set()
        try:
            await anyio.sleep_forever()
        finally:
            cancelled.set()

    monkeypatch.setattr("a13n_harness_ui.dictation.clean_transcript", cleanup)
    body_sent = False

    async def receive():
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": b'{"transcript":"some words"}'}
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(_event):
        pass

    async with dictation_server(tmp_path, backend="codex", context_words=0) as (server, _):
        with anyio.fail_after(5):
            await server(
                {
                    "type": "http",
                    "http_version": "1.1",
                    "method": "POST",
                    "scheme": "http",
                    "path": "/api/dictation/finalize",
                    "query_string": b"",
                    "headers": [(b"authorization", b"Bearer dictation-test-key")],
                    "client": ("127.0.0.1", 1234),
                    "server": ("localhost", 80),
                },
                receive,
                send,
            )
    assert cancelled.is_set()


async def test_dictation_chunk_accepts_full_audio_limit_and_bounds_request(tmp_path, monkeypatch):
    wav = b64decode(recording().audio).ljust(1_875_000, b"\0")
    audio = b64encode(wav).decode()
    assert len(audio) == 2_500_000
    recognized = []

    async def recognize(body, *args, **kwargs):
        recognized.append(body)
        return "Recognized."

    monkeypatch.setattr("a13n_harness_ui.app.recognize_subscription", recognize)
    async with (
        dictation_server(tmp_path, backend="codex") as (server, _),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server),
            base_url="http://localhost",
            headers={"Authorization": "Bearer dictation-test-key"},
        ) as client,
    ):
        path = "/api/dictation/chunk"
        accepted = await client.post(path, json={"audio": audio})
        assert accepted.json() == {"text": "Recognized."}
        rejected = await client.post(path, json={"audio": "A" * (3 * 1024 * 1024)})
        assert rejected.json()["error"]["code"] == "request_too_large"
    assert recognized == [wav]

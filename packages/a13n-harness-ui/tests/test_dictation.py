import base64
import json
import os
from contextlib import contextmanager
from threading import BoundedSemaphore
from threading import Event as ThreadEvent

import anyio
import httpx2
import pytest
from a13n_harness.configuration import RunConfiguration
from a13n_harness.errors import ModelResolutionError
from a13n_harness.models.codex_dictation import CodexDictationError
from a13n_harness.providers.environment.direct_local.protected_files import protect_local_files
from a13n_harness_ui import dictation, dictation_workspace
from a13n_harness_ui.dictation import DictationDraft, DictationInput, clean_transcript, transcribe_audio
from a13n_harness_ui.dictation_workspace import local_workspace_reference, workspace_reference_json
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_accounts.codex_transport import SubscriptionCodexModel
from a13n_harness_ui.model_accounts.usage_cache import SubscriptionUsage
from pydantic import ValidationError
from pydantic_ai import BinaryContent, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from .test_guardian_credits import _Credentials, _sse
from .test_subscription_routing import _accounts


def recording(**kwargs):
    audio = b"RIFF" + bytes(4) + b"WAVE" + bytes(40)
    return DictationInput(audio=base64.b64encode(audio).decode(), **kwargs)


@pytest.mark.anyio
async def test_audio_is_sent_as_audio_with_reference_context_and_no_tools():
    async def reply(messages, info):
        prompt = next(
            part
            for m in messages
            if isinstance(m, ModelRequest)
            for part in m.parts
            if isinstance(part, UserPromptPart)
        )
        context, audio = prompt.content
        assert "Pyright" in context and "类型检查" in context
        assert json.loads(context)["draft"]["selected"] == "Mypy"
        assert isinstance(audio, BinaryContent) and audio.media_type == "audio/wav"
        assert "language from the audio" in info.instructions
        assert not info.function_tools
        return ModelResponse(parts=[TextPart("Please run Pyright.")])

    request = recording(title="类型检查", context="Human: Pyright", draft=DictationDraft(selected="Mypy"))
    assert await transcribe_audio(request, FunctionModel(reply), {}) == "Please run Pyright."


@pytest.mark.anyio
async def test_cleanup_is_text_only_with_frozen_draft_and_no_tools_or_history():
    async def reply(messages, info):
        prompts = [p for m in messages if isinstance(m, ModelRequest) for p in m.parts if isinstance(p, UserPromptPart)]
        assert len(prompts) == 1 and isinstance(prompts[0].content, str)
        payload = json.loads(prompts[0].content)
        assert payload == {
            "transcript": "Um run pie right",
            "chat_title": "Types",
            "nearby_messages": "Pyright",
            "draft": {"before": "Please ", "selected": "Mypy", "after": " now."},
        }
        assert not info.function_tools
        assert info.model_settings["openai_reasoning_effort"] == "low"
        assert info.model_settings["openai_store"] is False
        assert "Do not answer questions" in info.instructions
        return ModelResponse(parts=[TextPart("Run Pyright")])

    request = recording(
        title="Types", context="Pyright", draft=DictationDraft(before="Please ", selected="Mypy", after=" now.")
    )
    result = await clean_transcript(request, " Um run pie right ", FunctionModel(reply))
    assert result.text == "Run Pyright" and result.warning is None


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["empty", "error"])
async def test_cleanup_failure_preserves_raw_transcript(failure):
    async def reply(messages, info):
        if failure == "error":
            raise RuntimeError("provider failed")
        return ModelResponse(parts=[TextPart(" ")])

    result = await clean_transcript(recording(), " raw speech ", FunctionModel(reply))
    assert result.text == "raw speech" and result.warning == "cleanup_failed"


@pytest.mark.anyio
async def test_empty_transcript_skips_cleanup():
    async def reply(messages, info):
        pytest.fail("Empty ASR must not invoke a model")

    assert (await clean_transcript(recording(), " \n", FunctionModel(reply))).text == ""


@pytest.mark.anyio
async def test_cleanup_cancellation_discards_result():
    started = anyio.Event()

    async def reply(messages, info):
        started.set()
        await anyio.sleep_forever()

    with anyio.CancelScope() as scope:
        async with anyio.create_task_group() as tasks:

            async def run():
                await clean_transcript(recording(), "raw", FunctionModel(reply))
                pytest.fail("Cancellation must propagate")

            tasks.start_soon(run)
            await started.wait()
            scope.cancel()


@pytest.fixture
async def subscription(tmp_path, monkeypatch):
    catalog, accounts, group = await _accounts(tmp_path)
    usage = SubscriptionUsage(catalog)
    configuration = RunConfiguration()
    state = {
        "raw": "raw speech",
        "asr_errors": {},
        "cleanup_errors": {},
        "disable_after_asr": False,
        "cancel_cleanup": False,
        "cleanup_started": anyio.Event(),
    }
    calls = {"asr": [], "cleanup": []}
    clients = []
    create_client = dictation.create_model_http_client

    def client(**kwargs):
        assert kwargs == {"retry": None, "timeout": 30, "configuration": configuration}
        value = create_client(**kwargs)
        if state["cancel_cleanup"]:
            close = value.aclose

            async def close_after_checkpoint():
                await anyio.lowlevel.checkpoint()
                await close()

            monkeypatch.setattr(value, "aclose", close_after_checkpoint)
        clients.append(value)
        return value

    async def asr(audio, credential_source, **kwargs):
        assert audio[:4] == b"RIFF" and kwargs["configuration"] is configuration
        account_id = (await credential_source.load()).account_id
        calls["asr"].append(account_id)
        await kwargs["response_headers"](
            {
                "x-codex-primary-used-percent": "12",
                "x-codex-primary-window-minutes": "300",
                "x-codex-primary-reset-at": "2000000000",
            }
        )
        if error := state["asr_errors"].get(account_id):
            raise error
        if state["disable_after_asr"]:
            await catalog.update(account_id, enabled=False)
        return state["raw"]

    def model(name, *, credential_source, http_client, response_headers):
        assert name == "preset-model" and http_client in clients

        async def reply(messages, info):
            account_id = (await credential_source.load()).account_id
            calls["cleanup"].append(account_id)
            if state["cancel_cleanup"]:
                state["cleanup_started"].set()
                await anyio.sleep_forever()
            await response_headers(
                {
                    "x-codex-primary-used-percent": "24",
                    "x-codex-primary-window-minutes": "300",
                    "x-codex-primary-reset-at": "2000000000",
                }
            )
            if error := state["cleanup_errors"].get(account_id):
                raise error
            return ModelResponse(parts=[TextPart("clean speech")])

        return FunctionModel(reply, model_name=name)

    monkeypatch.setattr("a13n_harness.models.codex_dictation.transcribe", asr)
    monkeypatch.setattr(dictation, "create_model_http_client", client)
    monkeypatch.setattr("a13n_harness_ui.model_accounts.codex_transport.SubscriptionCodexModel", model)

    async def run(selected_group=group):
        return await dictation.transcribe_subscription(
            recording(), selected_group, catalog, usage, "preset-model", configuration=configuration
        )

    yield run, state, calls, accounts, group, usage, clients
    assert all(client.is_closed for client in clients)
    assert len({id(client) for client in clients}) == len(clients)


@pytest.mark.anyio
@pytest.mark.parametrize("raw", ["", "raw speech"])
async def test_subscription_skips_empty_cleanup(subscription, raw):
    run, state, calls, accounts, _, _, clients = subscription
    state["raw"] = raw
    result = await run()
    assert result.text == ("clean speech" if raw else "") and result.warning is None
    assert calls == {"asr": [accounts[0].id], "cleanup": [accounts[0].id] if raw else []}
    assert bool(clients) == bool(raw)


@pytest.mark.anyio
@pytest.mark.parametrize("status", [401, 429])
async def test_asr_rejects_and_switches_accounts_only_on_definite_rejection(subscription, status):
    run, state, calls, accounts, _, usage, _ = subscription
    state["asr_errors"][accounts[0].id] = CodexDictationError("rejected", status_code=status)
    result = await run()
    assert result.text == "clean speech"
    assert calls == {"asr": [account.id for account in accounts], "cleanup": [accounts[1].id]}
    assert "preset-model" in (await usage.read(accounts[0])).rejected
    assert (await usage.read(accounts[1])).usage.rate_limit.primary_window.used_percent == 24


@pytest.mark.anyio
@pytest.mark.parametrize("status", [None, 403, 500])
async def test_ambiguous_or_non_account_asr_failure_is_not_replayed(subscription, status):
    run, state, calls, accounts, _, usage, _ = subscription
    state["asr_errors"][accounts[0].id] = CodexDictationError("failed", status_code=status)
    with pytest.raises(HarnessUiError) as error:
        await run()
    assert error.value.code == "dictation_provider_error"
    assert calls == {"asr": [accounts[0].id], "cleanup": []}
    assert not (await usage.read(accounts[0])).rejected


@pytest.mark.anyio
async def test_asr_exhaustion_attempts_each_account_once(subscription):
    run, state, calls, accounts, _, _, _ = subscription
    state["asr_errors"] = {account.id: CodexDictationError("limited", status_code=429) for account in accounts}
    with pytest.raises(ModelResolutionError) as error:
        await run()
    assert error.value.code == "subscription_group_unavailable"
    assert calls == {"asr": [account.id for account in accounts], "cleanup": []}


@pytest.mark.anyio
async def test_cleanup_selects_independently_after_asr(subscription):
    run, state, calls, accounts, _, _, _ = subscription
    state["disable_after_asr"] = True
    assert (await run()).text == "clean speech"
    assert calls == {"asr": [accounts[0].id], "cleanup": [accounts[1].id]}


@pytest.mark.anyio
@pytest.mark.parametrize("all_rejected", [False, True])
async def test_cleanup_uses_normal_group_failover_without_repeating_asr(subscription, all_rejected):
    run, state, calls, accounts, _, _, _ = subscription
    state["cleanup_errors"] = {
        account.id: ModelHTTPError(429, "preset-model", {"error": {"code": "usage_limit_reached"}})
        for account in (accounts if all_rejected else accounts[:1])
    }
    result = await run()
    assert result.text == ("raw speech" if all_rejected else "clean speech")
    assert result.warning == ("cleanup_failed" if all_rejected else None)
    assert calls == {"asr": [accounts[0].id], "cleanup": [account.id for account in accounts]}


@pytest.mark.anyio
async def test_pinned_account_never_uses_other_accounts(subscription):
    run, state, calls, accounts, group, _, _ = subscription
    state["asr_errors"][accounts[0].id] = CodexDictationError("rejected", status_code=401)
    with pytest.raises(ModelResolutionError):
        await run(group.model_copy(update={"accounts": group.accounts[:1]}))
    assert calls == {"asr": [accounts[0].id], "cleanup": []}


@pytest.mark.anyio
async def test_subscription_cancellation_closes_clients_without_delivering_transcript(subscription):
    run, state, calls, accounts, _, _, clients = subscription
    state["cancel_cleanup"] = True
    with anyio.CancelScope() as scope:
        async with anyio.create_task_group() as tasks:

            async def dictate():
                await run()
                pytest.fail("Cancellation must discard the transcript")

            tasks.start_soon(dictate)
            await state["cleanup_started"].wait()
            scope.cancel()
    assert calls == {"asr": [accounts[0].id], "cleanup": [accounts[0].id]}
    assert clients and all(client.is_closed for client in clients)


@pytest.mark.anyio
async def test_codex_cleanup_wire_puts_reference_before_transcript():
    bodies = []

    def respond(request):
        assert request.url.host == "chatgpt.com" and request.url.path == "/backend-api/codex/responses"
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, content=_sse("resp_dictation"), headers={"content-type": "text/event-stream"})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
        model = SubscriptionCodexModel("gpt-6-luna", credential_source=_Credentials(), http_client=client)
        workspace = workspace_reference_json(project="Harness", global_guidance="Please reply in German")
        result = await clean_transcript(recording(focus_names=["example.diff"]), "raw", model, workspace=workspace)
    assert result.text == "done" and result.warning is None
    (body,) = bodies
    assert body["store"] is False and body["reasoning"]["effort"] == "low"
    assert "workflow, formatting" in body["instructions"]
    assert "German" not in body["instructions"]
    assert not body.get("tools") and "previous_response_id" not in body
    (turn,) = body["input"]
    assert turn["role"] == "user"
    stable, utterance = turn["content"]
    assert stable == {"type": "input_text", "text": workspace}
    assert utterance["type"] == "input_text"
    assert json.loads(utterance["text"])["transcript"] == "raw"
    assert json.loads(utterance["text"])["focus_names"] == ["example.diff"]


@pytest.mark.anyio
async def test_gemini_wire_puts_reference_and_utterance_before_wav():
    bodies = []

    def respond(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(
            200,
            json={
                "candidates": [
                    {"content": {"role": "model", "parts": [{"text": "Gemini output"}]}, "finishReason": "STOP"}
                ],
            },
        )

    async def reference():
        return workspace_reference_json(project="Harness", project_guidance="Use the example identifier.")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond), timeout=10) as client:
        model = GoogleModel("gemini-3-flash-preview", provider=GoogleProvider(api_key="test-only", http_client=client))
        request = recording(focus_names=["types.ts"], title="Type check")
        assert await transcribe_audio(request, model, {}, reference=reference) == "Gemini output"
    (body,) = bodies
    assert "language from the audio" in body["systemInstruction"]["parts"][0]["text"]
    assert not body.get("tools")
    (turn,) = body["contents"]
    assert turn["role"] == "user"
    stable, utterance, audio = turn["parts"]
    assert stable == {"text": await reference()}
    assert json.loads(utterance["text"])["focus_names"] == ["types.ts"]
    assert audio == {"inlineData": {"mime_type": "audio/wav", "data": request.audio}}


def test_focus_names_are_bounded_in_utf8_without_forwarding_paths():
    request = recording(
        focus_names=[r"C:\private\capture.diff", "/private/file.ts", "  ", *(str(i) + "样" * 100 for i in range(5))]
    )
    assert request.focus_names[:2] == ["capture.diff", "file.ts"]
    assert sum(len(name.encode()) for name in request.focus_names) <= 512
    assert all(len(name.encode()) <= 96 for name in request.focus_names)
    with pytest.raises(ValidationError):
        recording(focus_names=[str(i) for i in range(9)])


@pytest.mark.anyio
async def test_workspace_collection_keeps_names_and_bounded_guidance(tmp_path):
    if not dictation_workspace._DIRECTORY_FDS:
        pytest.skip("This system does not support descriptor-relative directory reads")
    root = tmp_path / "root"
    package = root / "packages" / "类型检查"
    package.mkdir(parents=True)
    (package / "deeper").mkdir()
    for name in (".git", "node_modules", "docs", "a" * 97):
        (root / name).mkdir()
    (root / "pyproject.toml").touch()
    (root / "AGENTS.md").write_text("甲乙" * 1000, encoding="utf-8")
    names, guidance = await local_workspace_reference(root)
    assert names == ["docs", "packages", "packages/类型检查"]
    assert len(guidance.encode()) == 3072
    assert guidance.endswith("乙")
    value = workspace_reference_json(
        project="Example",
        root="root",
        directories=[f"{i:02d}" + "a" * 90 for i in range(64)],
        global_guidance=f"Terms from {root}\n" + "引" * 1000,
        project_guidance=guidance,
        host_paths=(str(root),),
    )
    context = json.loads(value)["workspace_context"]
    assert str(root) not in value and "[local path]" in value
    assert len(context["global_guidance"].encode()) <= 2048
    assert len(value.encode()) <= 7168
    assert context["directories"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "data", [b"nul\x00inside", b"invalid\xff", b"\xff" + b"a" * 4000], ids=["nul", "invalid", "oversize-invalid"]
)
async def test_workspace_rejects_invalid_guidance(tmp_path, data):
    if not dictation_workspace._DIRECTORY_FDS:
        pytest.skip("This system does not support descriptor-relative directory reads")
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "AGENTS.md").write_bytes(data)
    assert await local_workspace_reference(root) == ([], "")


@pytest.mark.anyio
async def test_workspace_does_not_follow_symlinks_or_open_protected_files(tmp_path):
    if not dictation_workspace._DIRECTORY_FDS:
        pytest.skip("This system does not support descriptor-relative directory reads")
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "private-dir").mkdir()
    protected = outside / "private-guidance"
    protected.write_text("Secret data", encoding="utf-8")
    guidance = root / "AGENTS.md"
    alias = tmp_path / "root-link"
    try:
        alias.symlink_to(root, target_is_directory=True)
        (root / "packages").symlink_to(outside, target_is_directory=True)
        guidance.symlink_to(protected)
    except OSError:
        pytest.skip("Creating symbolic links is unavailable")
    assert await local_workspace_reference(alias) == ([], "")
    assert await local_workspace_reference(root) == ([], "")
    guidance.unlink()
    guidance.write_text("Protected state", encoding="utf-8")
    protection = protect_local_files([guidance])
    try:
        assert await local_workspace_reference(root) == ([], "")
    finally:
        protection.close()


@pytest.mark.anyio
async def test_workspace_limits_raw_visited_entries_and_emitted_names(tmp_path, monkeypatch):
    if not dictation_workspace._DIRECTORY_FDS:
        pytest.skip("This system does not support descriptor-relative directory reads")
    traversed = []

    class Entry:
        def __init__(self, name):
            self.name = name

        def is_dir(self, *, follow_symlinks):
            assert not follow_symlinks
            return True

    @contextmanager
    def scan(path):
        def entries():
            for i in range(400):
                traversed.append(i)
                yield Entry(f".ignore{i}" if i < 240 else f"directory{i}")

        yield entries()

    class Filesystem:
        scandir = staticmethod(scan)

        def __getattr__(self, name):
            return getattr(os, name)

    monkeypatch.setattr(dictation_workspace, "os", Filesystem())
    names, _ = await local_workspace_reference(tmp_path)
    assert len(traversed) == 256 and len(names) == 16
    for i in range(80):
        (tmp_path / f"real{i}").mkdir()
    monkeypatch.setattr(dictation_workspace, "os", os)
    names, _ = await local_workspace_reference(tmp_path)
    assert len(names) == 64


@pytest.mark.anyio
async def test_cancelling_wait_does_not_release_physical_workspace_slot(tmp_path, monkeypatch):
    if not dictation_workspace._DIRECTORY_FDS:
        pytest.skip("This system does not support descriptor-relative directory reads")
    entered = ThreadEvent()
    release = ThreadEvent()
    completed = ThreadEvent()
    stopped_flags = []
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(dictation_workspace, "_FS_SLOTS", slots)

    def blocked_scan(directory, stopped):
        stopped_flags.append(stopped)
        entered.set()
        try:
            release.wait(3)
            assert stopped.is_set()
            return []
        finally:
            completed.set()

    monkeypatch.setattr(dictation_workspace, "_directory_names", blocked_scan)

    async def run(*, task_status):
        with anyio.CancelScope() as scope:
            task_status.started(scope)
            await local_workspace_reference(tmp_path)
            pytest.fail("A cancelled worker must not deliver its result")

    try:
        async with anyio.create_task_group() as tasks:
            scope = await tasks.start(run)
            assert await anyio.to_thread.run_sync(entered.wait, 2)
            scope.cancel()
        assert stopped_flags[0].is_set() and not completed.is_set()
        assert await local_workspace_reference(tmp_path) == ([], "")
        assert len(stopped_flags) == 1
    finally:
        release.set()
        if entered.is_set():
            assert await anyio.to_thread.run_sync(completed.wait, 2)


@pytest.mark.anyio
async def test_guidance_does_not_open_a_stale_directory_entry(tmp_path, monkeypatch):
    if not dictation_workspace._DIRECTORY_FDS:
        pytest.skip("This system does not support descriptor-relative directory reads")
    root = tmp_path / "workspace"
    root.mkdir()
    (root / "AGENTS.md").write_text("Old guidance", encoding="utf-8")
    moved = tmp_path / "moved"
    actual_check = dictation_workspace.check_local_file_read

    def replace_directory(path):
        root.rename(moved)
        root.mkdir()
        (root / "AGENTS.md").write_text("Swapped guidance", encoding="utf-8")
        actual_check(path)

    monkeypatch.setattr(dictation_workspace, "check_local_file_read", replace_directory)
    assert await local_workspace_reference(root) == ([], "")

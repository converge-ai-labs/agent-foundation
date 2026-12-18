from __future__ import annotations

import json
import os
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path

import pytest
from a13n_harness.image_formats import register_heif_opener
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.environment_bindings import local_root_aliases
from a13n_harness_ui.input_images import image_bytes
from a13n_harness_ui.interactive.attachments import read_attachment
from a13n_harness_ui.interactive.backend import SessionBackend
from a13n_harness_ui.interactive.pastes import PendingPastes
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.thread_files import AttachmentUpload, ComposerAttachment, ComposerInput, ThreadFiles
from anyio import Event, create_task_group, fail_after, to_thread, wait_all_tasks_blocked
from PIL import Image
from pydantic_ai import BinaryContent
from pydantic_ai.messages import ModelRequest, TextContent, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from .test_interactive import _seed

pytestmark = pytest.mark.usefixtures("migrated_databases")


def _expire(path: Path) -> None:
    for item in (*path.rglob("*"), path):
        os.utime(item, (1, 1), follow_symlinks=False)


@pytest.mark.anyio
async def test_attachment_copy_publishes_only_complete_directories(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness_ui import thread_files

    files = ThreadFiles(tmp_path, retention_seconds=1)
    source, target = "thread-source", "thread-target"
    attachment = await files.stage(source, AttachmentUpload("notes.txt", b"draft"))
    uploads = files.root / target / "tmp" / "uploads"
    destination = uploads / attachment.attachment_id
    original_write = thread_files._write_file

    def fail_metadata(directory, name, data):
        if name == "metadata.json":
            assert not destination.exists()
            raise OSError("injected metadata failure")
        original_write(directory, name, data)

    with monkeypatch.context() as patch:
        patch.setattr(thread_files, "_write_file", fail_metadata)
        with pytest.raises(OSError, match="injected metadata failure"):
            await files.copy_attachments_from(files, source, target, [attachment.attachment_id])
    assert list(uploads.iterdir()) == []
    assert (await files.read(source, attachment.attachment_id))[1] == b"draft"

    # Empty or half-written leftover directories are not proof that this handle was copied.
    destination.mkdir()
    (destination / "content.txt").write_bytes(b"partial")
    for _ in range(2):
        await files.copy_attachments_from(files, source, target, [attachment.attachment_id])
        assert (await files.read(target, attachment.attachment_id))[1] == b"draft"
        assert list(uploads.iterdir()) == [destination]


@pytest.mark.anyio
async def test_scratch_is_lazy_reused_and_pruned_without_retained_inputs(tmp_path: Path) -> None:
    files = ThreadFiles(tmp_path, retention_seconds=1)
    assert not files.root.exists()
    first = await files.stage("thread-one", AttachmentUpload("../notes.txt", b"notes"))
    second = await files.stage("thread-one", AttachmentUpload("notes.txt", b"other"))
    assert first.name == second.name == "notes.txt"
    assert first.attachment_id != second.attachment_id
    assert (await files.retain("thread-one", first.attachment_id))[1] == b"notes"
    assert (await files.retain("thread-one", first.attachment_id))[1] == b"notes"
    directory = await files.touch("thread-one")
    (directory / "tmp" / "script.py").write_text("print('hello')")
    assert await files.touch("thread-one") == directory
    other = ThreadFiles(tmp_path, retention_seconds=1)
    assert await other.prune() == ()
    _expire(directory / "tmp")
    assert await other.prune(retained=frozenset({"thread-one"})) == ()
    assert await other.prune() == ("thread-one",)
    assert not (directory / "tmp").exists()
    assert (await other.read("thread-one", first.attachment_id))[1] == b"notes"
    with pytest.raises(ValueError, match="expired"):
        await other.read("thread-one", second.attachment_id)


@pytest.mark.anyio
async def test_touching_many_threads_leaves_no_live_file_handles_or_lock_files(tmp_path: Path) -> None:
    files = ThreadFiles(tmp_path)
    for thread_id in range(128):
        await files.touch(f"thread-{thread_id}")
    assert not list(tmp_path.rglob("*.lock"))
    descriptors = Path("/proc/self/fd")
    if descriptors.is_dir():
        for fd in descriptors.iterdir():
            try:
                target = Path(os.readlink(fd))
            except FileNotFoundError:
                continue
            assert not target.is_relative_to(tmp_path)


@pytest.mark.anyio
async def test_recent_nested_write_protects_old_tmp_directory(tmp_path: Path) -> None:
    files = ThreadFiles(tmp_path, retention_seconds=3600)
    scratch = (await files.touch("thread-one")) / "tmp"
    nested = scratch / "subdir"
    nested.mkdir()
    output = nested / "output.txt"
    output.write_text("first")
    _expire(scratch)
    output.write_text("running tool updated this file")
    assert await files.prune() == ()
    _expire(scratch)
    assert await files.prune() == ("thread-one",)


@pytest.mark.anyio
async def test_thread_files_reject_escape_oversize_and_symlink_reads(tmp_path: Path) -> None:
    files = ThreadFiles(tmp_path)
    with pytest.raises(ValueError, match="identifier"):
        await files.touch("../outside")
    with pytest.raises(ValueError, match="10 MiB"):
        await files.stage("thread-one", AttachmentUpload("big.bin", b"x" * (10 * 1024 * 1024 + 1)))
    attachment = await files.stage("thread-one", AttachmentUpload("small.txt", b"safe"))
    assert attachment.storage_name == "content.txt"
    outside = tmp_path / "outside"
    outside.write_bytes(b"secret")
    target = tmp_path / "threads/thread-one/tmp/uploads" / attachment.attachment_id / attachment.storage_name
    target.unlink()
    target.symlink_to(outside)
    with pytest.raises(ValueError, match="symbolic"):
        await files.read("thread-one", attachment.attachment_id)
    with pytest.raises(ValueError, match="missing"):
        await files.read("thread-two", attachment.attachment_id)


def test_long_pastes_expand_exactly_once_and_delete_as_blocks() -> None:
    pastes = PendingPastes()
    assert pastes.insert("short\r\ntext") == "short\ntext"
    first = pastes.insert("large\n" * 250)
    second = pastes.insert(first + "x" * 1100)
    assert first != second
    assert pastes.expand("prefix " + first + second) == "prefix " + "large\n" * 250 + first + "x" * 1100
    assert pastes.deletion(first, len(first), backward=True) == len(first)
    assert pastes.deletion(first, 0, backward=False) == len(first)
    pastes.retain((second,))
    assert pastes.expand(first) == first
    assert pastes.expand(second) == first + "x" * 1100


def test_file_acquisition_keeps_original_name_and_validates_images(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("hello")
    assert read_attachment(path) == AttachmentUpload("notes.txt", b"hello", "text/plain")
    path = tmp_path / "fake.png"
    path.write_bytes(b"not an image")
    with pytest.raises(ValueError, match="valid"):
        read_attachment(path)


@pytest.mark.anyio
async def test_composer_inputs_survive_restart_and_scratch_prune(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import a13n_harness_ui.model_accounts.codex_transport as runtime

    path = await _seed(tmp_path, monkeypatch)
    image = BytesIO()
    Image.new("RGB", (2, 2), "white").save(image, format="PNG")
    second_image = BytesIO()
    Image.new("RGB", (2, 2), "red").save(second_image, format="PNG")
    observed = []

    async def stream_model(messages, info):
        observed.append(messages)
        yield "Received"

    monkeypatch.setattr(
        runtime,
        "SubscriptionCodexModel",
        lambda *args, **kwargs: FunctionModel(stream_function=stream_model, profile={"supports_thinking": True}),
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data", scratch_retention_seconds=1.0))
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        backend = SessionBackend(app, CliRequest(), tmp_path, Status())
        await backend.initialize()
        text = "long pasted source\n" * 200
        await backend.execute(
            StreamRenderer(backend.status),
            prompt=ComposerInput(
                parts=(
                    text,
                    ComposerAttachment(AttachmentUpload("clipboard.png", image.getvalue()), "image#1"),
                    " compare with ",
                    ComposerAttachment(AttachmentUpload("second.png", second_image.getvalue()), "image#2"),
                    " using ",
                    ComposerAttachment(AttachmentUpload("notes.txt", b"notes"), "file#3"),
                    " end",
                ),
                source_id="input-composer-test",
            ),
        )
        assert backend.thread_id is not None
        thread_id = backend.thread_id
        transcript = await app.get_thread_transcript(thread_id=thread_id)
        serialized = transcript.model_dump_json()
        assert "clipboard.png" in serialized and "notes.txt" in serialized
        assert "input-composer-test" in serialized
        retained = tuple((tmp_path / "data/threads" / thread_id / "attachments").iterdir())
        assert len(retained) == 3
        with pytest.raises(ValueError, match="blank"):
            await app.submit_thread(thread_id=thread_id, prompt=ComposerInput(()))
    scratch = tmp_path / "data/threads" / thread_id / "tmp"
    _expire(scratch)
    pruned = Event()
    prune = ThreadFiles.prune

    async def observe_prune(self, *, retained=frozenset()):
        result = await prune(self, retained=retained)
        pruned.set()
        return result

    monkeypatch.setattr(ThreadFiles, "prune", observe_prune)
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        with fail_after(5):
            await pruned.wait()
        assert not scratch.exists()  # Automatic background startup janitor.
        assert all(item.is_dir() for item in retained)
        for item in retained:
            metadata, data = await app.read_thread_attachment(thread_id=thread_id, attachment_id=item.name)
            assert (
                data
                == {"clipboard.png": image.getvalue(), "second.png": second_image.getvalue(), "notes.txt": b"notes"}[
                    metadata.name
                ]
            )
        from a13n_harness_ui.interactive.history import restore_transcript

        history = StreamRenderer(Status())
        restore_transcript(history, await app.get_thread_transcript(thread_id=thread_id))
        sources = [block.source for block in history.transcript.blocks.values()]
        assert "> " + text + "[image#1] compare with [image#2] using [file#3: notes.txt] end" in sources
        assert not any("attachments/" in source or "image/png" in source for source in sources)
        history.transcript.close()
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Recall both inputs")
        await app.wait_root_operation(receipt.receipt_id)
    assert len(observed) == 2
    contents = [
        item
        for message in observed[-1]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
        for item in part.content
    ]
    assert any(isinstance(item, BinaryContent) and item.data == image.getvalue() for item in contents)
    assert any(isinstance(item, TextContent) and item.content == text for item in contents)
    authored = [
        item.content if isinstance(item, TextContent) else item.data
        for item in contents
        if isinstance(item, BinaryContent)
        or (isinstance(item, TextContent) and item.content in {text, " compare with ", " using ", " end"})
    ]
    assert authored == [text, image.getvalue(), " compare with ", second_image.getvalue(), " using ", " end"]


@pytest.mark.anyio
async def test_staging_rejects_symlinked_upload_directory(tmp_path: Path) -> None:
    files = ThreadFiles(tmp_path)
    directory = await files.touch("thread-one")
    outside = tmp_path / "outside"
    outside.mkdir()
    (directory / "tmp/uploads").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic"):
        await files.stage("thread-one", AttachmentUpload("notes.txt", b"notes"))
    assert tuple(outside.iterdir()) == ()


@pytest.mark.anyio
async def test_active_read_blocks_retention_and_skips_scratch_pruning(tmp_path: Path, monkeypatch) -> None:
    import threading

    files = ThreadFiles(tmp_path, retention_seconds=1)
    other = ThreadFiles(tmp_path, retention_seconds=1)
    attachment = await files.stage("thread-active", AttachmentUpload("notes.txt", b"notes"))
    idle = (await files.touch("thread-idle")) / "tmp"
    entered, release = threading.Event(), threading.Event()
    original = files._read

    def slow_read(thread_id, attachment_id):
        entered.set()
        assert release.wait(timeout=5)
        return original(thread_id, attachment_id)

    done = Event()

    async def read() -> None:
        assert (await files.read("thread-active", attachment.attachment_id))[1] == b"notes"

    async def retain() -> None:
        assert (await other.retain("thread-active", attachment.attachment_id))[1] == b"notes"
        done.set()

    monkeypatch.setattr(files, "_read", slow_read)
    with fail_after(5):
        async with create_task_group() as group:
            group.start_soon(read)
            try:
                assert await to_thread.run_sync(entered.wait, 5)
                _expire(files.directory("thread-active") / "tmp")
                _expire(idle)
                assert await other.prune() == ("thread-idle",)
                group.start_soon(retain)
                await wait_all_tasks_blocked()
                assert not done.is_set()
            finally:
                release.set()
    assert done.is_set()


@pytest.mark.anyio
async def test_attachment_read_follows_a_competing_retain(tmp_path, monkeypatch):
    from a13n_harness_ui import thread_files

    files = ThreadFiles(tmp_path)
    attachment = await files.stage("thread-one", AttachmentUpload("notes.txt", b"notes"))
    thread = files.directory("thread-one")
    source = thread / "tmp/uploads" / attachment.attachment_id
    target = thread / "attachments" / attachment.attachment_id
    target.parent.mkdir()
    open_directory = thread_files._directory

    @contextmanager
    def concurrent_move(root, parts, **kwargs):
        if parts == ("tmp", "uploads", attachment.attachment_id):
            source.rename(target)
        with open_directory(root, parts, **kwargs) as directory:
            yield directory

    monkeypatch.setattr(thread_files, "_directory", concurrent_move)
    assert await files.read("thread-one", attachment.attachment_id) == (attachment, b"notes")


@pytest.mark.anyio
async def test_retain_accepts_a_competing_completed_rename(tmp_path, monkeypatch):
    files = ThreadFiles(tmp_path)
    attachment = await files.stage("thread-one", AttachmentUpload("notes.txt", b"notes"))
    rename = os.rename

    def competing_rename(*args, **kwargs):
        rename(*args, **kwargs)
        rename(*args, **kwargs)  # The contender already moved the staged directory.

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", competing_rename)
        assert await files.retain("thread-one", attachment.attachment_id) == (attachment, b"notes")
    assert (files.directory("thread-one") / attachment.relative_path).read_bytes() == b"notes"


@pytest.mark.anyio
async def test_native_generated_image_is_saved_in_thread_scratch_and_replayed_as_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64
    import json

    import a13n_harness_ui.model_accounts.codex_transport as runtime
    import httpx2
    import yaml
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    path = await _seed(tmp_path, monkeypatch)
    agent_path = path.parent / "agents" / "codex.yaml"
    agent = yaml.safe_load(agent_path.read_text())
    agent["capabilities"].append({"capability": "native_image_generation", "configuration": {}})
    agent_path.write_text(yaml.safe_dump(agent))
    image = BytesIO()
    Image.new("RGB", (2, 2), "green").save(image, format="PNG")
    encoded = base64.b64encode(image.getvalue()).decode()
    item = {
        "id": "ig_1",
        "type": "image_generation_call",
        "status": "completed",
        "result": encoded,
        "output_format": "png",
    }
    response = {
        "id": "resp_1",
        "created_at": 1,
        "object": "response",
        "model": "gpt-4.1",
        "output": [item],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "status": "completed",
    }
    events = [
        {"type": "response.output_item.done", "sequence_number": 0, "output_index": 0, "item": item},
        {"type": "response.completed", "sequence_number": 1, "response": response},
    ]
    sse = "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()
    requests = []

    def transport(request):
        requests.append(json.loads(request.content))
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=sse)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(transport)) as client:
        monkeypatch.setattr(
            runtime,
            "SubscriptionCodexModel",
            lambda *args, **kwargs: OpenAIResponsesModel(
                "gpt-4.1", provider=OpenAIProvider(api_key="test", http_client=client)
            ),
        )
        settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
        async with open_harness_ui_app(settings, configuration_path=path) as app:
            backend = SessionBackend(app, CliRequest(), tmp_path, Status())
            await backend.initialize()
            await backend.execute(StreamRenderer(backend.status), prompt="Draw a green square")
            assert backend.thread_id is not None
            thread_id = backend.thread_id
            scratch = tmp_path / "data/threads" / thread_id / "tmp"
            generated = tuple(scratch.glob("image-*.png"))
            assert len(generated) == 1 and generated[0].read_bytes() == image.getvalue()
            assert not (scratch.parent / "attachments").exists()
            transcript = (await app.get_thread_transcript(thread_id=thread_id)).model_dump_json()
            assert generated[0].name in transcript
            assert encoded not in transcript
        async with open_harness_ui_app(settings, configuration_path=path) as app:
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Remember the square")
            await app.wait_root_operation(receipt.receipt_id)
        assert generated[0].name in json.dumps(requests[1]["input"])
        assert encoded not in json.dumps(requests[1]["input"])


@pytest.mark.anyio
@pytest.mark.parametrize("image_only", [False, True])
async def test_terminal_steering_retains_uploads_and_delivers_native_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, image_only: bool
) -> None:
    import a13n_harness_ui.model_accounts.codex_transport as runtime

    path = await _seed(tmp_path, monkeypatch)
    image = BytesIO()
    Image.new("RGB", (2, 2), "red").save(image, format="PNG")
    started, release = Event(), Event()
    observed = []

    async def model(messages, info):
        observed.append(messages)
        started.set()
        await release.wait()
        yield "Received"

    monkeypatch.setattr(runtime, "SubscriptionCodexModel", lambda *args, **kwargs: FunctionModel(stream_function=model))
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        backend = SessionBackend(app, CliRequest(), tmp_path, Status())
        await backend.initialize()

        async def execute() -> None:
            await backend.execute(StreamRenderer(backend.status), prompt="Start working")

        async with create_task_group() as tasks:
            tasks.start_soon(execute)
            with fail_after(10):
                await started.wait()
            receipt = backend.receipt_id
            assert receipt is not None and backend.thread_id is not None
            upload = ComposerAttachment(AttachmentUpload("steer.png", image.getvalue()), "image#1")
            parts = (
                (upload,)
                if image_only
                else (
                    "before ",
                    upload,
                    " after ",
                    ComposerAttachment(AttachmentUpload("binary.bin", b"\x00" * (65 * 1024)), "file#2"),
                )
            )
            try:
                with pytest.raises(ValueError, match="eight"):
                    await backend.steer(ComposerInput((upload,) * 9), receipt_id=receipt)
                with pytest.raises(ValueError, match="20 MiB"):
                    await backend.steer(
                        ComposerInput(
                            tuple(
                                ComposerAttachment(AttachmentUpload("large.bin", b"x" * (7 * 1024 * 1024)), "file#1")
                                for _ in range(3)
                            )
                        ),
                        receipt_id=receipt,
                    )
                assert await backend.steer(ComposerInput(parts), receipt_id=receipt) == "Guidance sent."
            finally:
                release.set()
        assert len(observed) == 2
        contents = [
            item
            for message in observed[-1]
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
            for item in part.content
        ]
        assert any(isinstance(item, BinaryContent) and item.data == image.getvalue() for item in contents)
        transcript = await app.get_thread_transcript(thread_id=backend.thread_id)
        assert "steer.png" in transcript.model_dump_json()
        retained = tmp_path / "data/threads" / backend.thread_id / "attachments"
        assert len(tuple(retained.iterdir())) == (1 if image_only else 2)
        for item in retained.iterdir():
            metadata, data = await app.read_thread_attachment(thread_id=backend.thread_id, attachment_id=item.name)
            assert data == (image.getvalue() if metadata.name == "steer.png" else b"\x00" * (65 * 1024))
        with pytest.raises(ValueError, match="not accepted"):
            await backend.steer(ComposerInput(parts), receipt_id=receipt)


@pytest.mark.anyio
@pytest.mark.parametrize(("with_project", "canonical_paths"), [(False, False), (True, True)])
async def test_root_and_child_tool_results_use_their_own_thread_scratch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_project: bool, canonical_paths: bool
) -> None:
    import json

    import yaml
    from a13n_harness.toolsets.output import create_tool_output_disclosure
    from a13n_harness_ui.extensions.environment_adapters import NativeProjectAdapter
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall

    from .test_app import _write_configuration

    monkeypatch.setattr(NativeProjectAdapter, "preserves_host_paths", property(lambda self: canonical_paths))
    path = _write_configuration(tmp_path, allow_agent_creation=True)
    if not with_project:
        path.write_text(path.read_text().replace("  project: project-main\n", ""))
    agent_path = tmp_path / "agents/assistant.yaml"
    parent = yaml.safe_load(agent_path.read_text())
    parent["subagents"] = [{"agent": "agent-worker"}]
    agent_path.write_text(yaml.safe_dump(parent))
    (tmp_path / "agents/worker.yaml").write_text(
        yaml.safe_dump(
            {"schema_version": "1", "kind": "agent", "id": "agent-worker", "name": "Worker", "model": "model-primary"}
        )
    )
    observed: dict[str, list[Path]] = {}
    payload = {"content": "large result\n" * 2000}

    async def stream_model(messages, info):
        if "delegate" not in {tool.name for tool in info.function_tools}:
            yield "Child completed."
            return
        returned = {
            part.tool_name
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        }
        if "delegate" not in returned:
            name, args = "delegate", {"subagent_name": "agent-worker", "prompt": "Produce a result"}
        elif "wait_subagent" not in returned:
            name, args = "wait_subagent", {"timeout_seconds": 10}
        else:
            yield "Root completed."
            return
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"call-{name}")}

    async def resolve(self, context, model_id):
        deps = context.deps
        scratch = tmp_path / "data/threads" / deps.thread_id / "tmp"
        expected_directory = (
            (scratch / "tool-results").as_posix() if canonical_paths else "/environment/thread-files/tmp/tool-results"
        )
        assert deps.tool_result_directory == expected_directory
        assert deps.environment.snapshot.default_mount == (
            local_root_aliases((str(tmp_path / "workspace"),))[0] if with_project else "thread-files"
        )
        sentinel = scratch / "keep.txt"
        sentinel.write_text("ordinary scratch")
        disclosure = await create_tool_output_disclosure(deps, payload, content_complete=True)
        assert disclosure["output_file_path"] is not None
        output_path = disclosure["output_file_path"]
        assert output_path.startswith(expected_directory + "/run-")
        saved = scratch / "tool-results" / output_path.removeprefix(expected_directory + "/")
        assert json.loads(await deps.environment.files.read_bytes(output_path)) == payload
        observed.setdefault(deps.thread_id, []).append(saved)
        return FunctionModel(stream_function=stream_model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Delegate once")
        with fail_after(30):
            operation = await app.wait_root_operation(receipt.receipt_id)
        assert operation.status is RootOperationStatus.completed, operation.failure
        assert operation.outcome is not None and operation.outcome.execution.output == "Root completed."
        assert thread.thread_id in observed and len(observed) == 2
        for thread_id, saved in observed.items():
            scratch = tmp_path / "data/threads" / thread_id / "tmp"
            assert all(not item.exists() for item in saved)
            assert list((scratch / "tool-results").iterdir()) == []
            assert (scratch / "keep.txt").read_text() == "ordinary scratch"
    assert not (tmp_path / "workspace/.a13n").exists()
    assert not list((tmp_path / "data/threads").glob("*/.a13n"))


@pytest.mark.anyio
async def test_draft_attachment_validation_reads_metadata_only_and_counts_repeated_selections(tmp_path, monkeypatch):
    import a13n_harness_ui.thread_files as module

    files = ThreadFiles(tmp_path)
    attachment = await files.stage("thread-one", AttachmentUpload("large.bin", b"x" * (8 * 1024 * 1024)))
    original = module._read_file
    reads = []

    def read(directory, name, limit):
        reads.append(name)
        assert name == "metadata.json"
        return original(directory, name, limit)

    monkeypatch.setattr(module, "_read_file", read)
    await files.validate_attachments("thread-one", (attachment.attachment_id,) * 2)
    assert reads == ["metadata.json"]
    with pytest.raises(ValueError, match="20 MiB"):
        await files.validate_attachments("thread-one", (attachment.attachment_id,) * 3)
    with pytest.raises(ValueError, match="missing"):
        await files.validate_attachments("thread-other", (attachment.attachment_id,))


@pytest.mark.anyio
@pytest.mark.parametrize("damage", ["size", "identity", "symlink", "missing", "oversize", "directory"])
async def test_draft_attachment_validation_rejects_changed_or_unsafe_files(tmp_path, damage):
    files = ThreadFiles(tmp_path)
    attachment = await files.stage("thread-one", AttachmentUpload("small.bin", b"safe"))
    directory = files.directory("thread-one") / "tmp/uploads" / attachment.attachment_id
    content = directory / attachment.storage_name
    if damage == "size":
        content.write_bytes(b"changed")
    elif damage == "identity":
        (directory / "metadata.json").write_text(
            attachment.model_copy(update={"attachment_id": "other"}).model_dump_json()
        )
    elif damage == "oversize":
        with content.open("wb") as stream:
            stream.truncate(11 * 1024 * 1024)
    else:
        content.unlink()
        if damage == "symlink":
            outside = tmp_path / "outside"
            outside.write_bytes(b"safe")
            content.symlink_to(outside)
        elif damage == "directory":
            content.mkdir()
    with pytest.raises((ValueError, IsADirectoryError)):
        await files.validate_attachments("thread-one", (attachment.attachment_id,))


@pytest.mark.anyio
async def test_retired_comment_capture_remains_an_ordinary_retained_file(tmp_path: Path) -> None:
    files = ThreadFiles(tmp_path)
    attachment = await files.stage("thread-one", AttachmentUpload("Feedback.txt", b"Saved output and feedback"))
    await files.retain("thread-one", attachment.attachment_id)
    metadata_path = files.directory("thread-one") / "attachments" / attachment.attachment_id / "metadata.json"
    metadata = json.loads(metadata_path.read_text())
    metadata["source"] = {"kind": "comment_reference", "comment_id": "comment-old"}
    metadata["comment"] = {"author": "Reader", "version": 1, "preview": "feedback"}
    metadata_path.write_text(json.dumps(metadata))
    restored, content = await files.read("thread-one", attachment.attachment_id)
    assert restored.source is None
    assert restored.name == attachment.name
    assert content == b"Saved output and feedback"
    assert "comment" not in restored.model_dump()


@pytest.mark.anyio
async def test_attachment_storage_extensions_and_legacy_content_compatibility(tmp_path: Path) -> None:
    files = ThreadFiles(tmp_path)
    png = BytesIO()
    Image.new("RGB", (2, 2), "blue").save(png, format="PNG")
    image = await files.stage("thread-one", AttachmentUpload("Photo.PNG", png.getvalue(), "image/png"))
    assert image.storage_name == "content.png"
    assert image.relative_path == f"attachments/{image.attachment_id}/content.png"

    pdf = await files.stage("thread-one", AttachmentUpload("Report.PDF", b"%PDF-1.4", "application/pdf"))
    assert pdf.storage_name == "content.pdf"

    inferred = await files.stage("thread-one", AttachmentUpload("notes", b"hello", "text/plain"))
    assert inferred.storage_name == "content.txt"

    sanitized = await files.stage(
        "thread-one", AttachmentUpload("weird.toolongextension", b"raw", "application/x-unknown-type")
    )
    assert sanitized.storage_name == "content"

    # Legacy attachment stored as "content" without storage_name in metadata.json still reads cleanly.
    legacy_id = "attachment-legacy1234"
    legacy_dir = files.directory("thread-one") / "attachments" / legacy_id
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "content").write_bytes(b"legacy-bytes")
    (legacy_dir / "metadata.json").write_text(
        json.dumps(
            {
                "attachment_id": legacy_id,
                "name": "old.txt",
                "media_type": "text/plain",
                "size": len(b"legacy-bytes"),
            }
        )
    )
    restored, data = await files.read("thread-one", legacy_id)
    assert restored.storage_name == "content"
    assert restored.relative_path == f"attachments/{legacy_id}/content"
    assert data == b"legacy-bytes"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "format_name,name,expected_mime",
    [
        ("AVIF", "photo.avif", "image/avif"),
        ("BMP", "drawing.bmp", "image/bmp"),
        ("TIFF", "scan.tiff", "image/tiff"),
        ("HEIF", "phone.heic", "image/heic"),
        ("HEIF", "phone.heif", "image/heif"),
    ],
)
async def test_raster_ingress_validates_and_keeps_originals(tmp_path, format_name, name, expected_mime):
    register_heif_opener()
    path = tmp_path / name
    with Image.new("RGB", (24, 30), "red") as image:
        image.save(path, format=format_name)
    original = path.read_bytes()
    terminal = read_attachment(path)
    assert terminal == image_bytes(name, original) == AttachmentUpload(name, original, expected_mime)

    files = ThreadFiles(tmp_path / "data")
    # Browser/OS file pickers can have no registered MIME for the original format.
    attachment = await files.stage("thread-one", AttachmentUpload(name, original, "application/octet-stream"))
    assert attachment.media_type == expected_mime
    assert (await files.read("thread-one", attachment.attachment_id))[1] == original


def test_image_input_rejects_nonraster_and_keeps_pixel_limit():
    output = BytesIO()
    with Image.new("RGB", (8, 8)) as image:
        image.save(output, format="EPS")
    with pytest.raises(ValueError, match="not a valid supported image"):
        image_bytes("image.tiff", output.getvalue())
    output = BytesIO()
    with Image.new("1", (6000, 5400)) as image:
        image.save(output, format="PNG")
    with pytest.raises(ValueError, match="exceeds 32 megapixels"):
        image_bytes("large.png", output.getvalue())


def test_image_input_checks_later_pages_without_reencoding():
    output = BytesIO()
    with Image.new("1", (8, 8)) as first, Image.new("1", (6000, 5400)) as second:
        first.save(output, format="TIFF", save_all=True, append_images=[second], compression="tiff_lzw")
    with pytest.raises(ValueError, match="exceeds 32 megapixels"):
        image_bytes("scan.tiff", output.getvalue())


@pytest.mark.anyio
async def test_retained_audio_webm_stores_with_weba_extension_and_bounded_reads(tmp_path):
    from a13n_harness_ui.thread_files import read_retained_attachment

    files = ThreadFiles(tmp_path)
    thread_id = "thread-audio"
    data = b"audio-only WebM"
    attachment = await files.stage(thread_id, AttachmentUpload("voice.webm", data, "audio/webm"))
    video = await files.stage(thread_id, AttachmentUpload("video.webm", data, "video/webm"))
    assert attachment.storage_name == "content.weba" and video.storage_name == "content.webm"
    directory = files.directory(thread_id)
    assert read_retained_attachment(directory, attachment, max_bytes=len(data)) is None  # still a draft
    await files.retain(thread_id, attachment.attachment_id)
    assert read_retained_attachment(directory, attachment, max_bytes=len(data)) == data
    assert read_retained_attachment(directory, attachment, max_bytes=len(data) - 1) is None
    if os.name == "posix":
        outside = tmp_path / "outside"
        outside.write_bytes(data)
        retained = directory / attachment.relative_path
        retained.unlink()
        retained.symlink_to(outside)
        assert read_retained_attachment(directory, attachment, max_bytes=len(data)) is None


@pytest.mark.anyio
@pytest.mark.parametrize("declared", [None, "application/octet-stream"])
async def test_weba_attachment_inference_without_an_os_mime_mapping(tmp_path, monkeypatch, declared):
    monkeypatch.setattr("a13n_harness_ui.thread_files.mimetypes.guess_type", lambda _: (None, None))
    clip = tmp_path / "clip.weba"
    clip.write_bytes(b"audio bytes")
    assert read_attachment(clip).media_type == "audio/webm"
    files = ThreadFiles(tmp_path / "data")
    staged = await files.stage("thread-audio", AttachmentUpload(clip.name, clip.read_bytes(), declared))
    assert staged.media_type == "audio/webm" and staged.storage_name == "content.weba"

"""Attachments: how assets and URL content reach the model, as message content or as files of the primary
environment, and the refusal of a file a run could not read."""

import asyncio
import base64
import hashlib
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from a13n_harness.image_formats import register_heif_opener
from a13n_harness.pricing import PricingCatalog
from a13n_service.distribution import OSS
from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError
from a13n_service.resources.models import pricing as model_pricing
from a13n_service.runs.attachments import INLINE_TEXT_BYTES, Recipient
from a13n_service.runs.checkpoints import StatePointer, load_state
from a13n_service.runs.tables import RunRow, UsageRecordRow
from a13n_service.settings import LocalProvisioning, Provisioning, Settings
from fastapi import FastAPI
from fastapi.responses import Response
from PIL import Image
from sqlalchemy import select

from .conftest import domain_http
from .test_model_pricing import entry

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(runtime):
    async with domain_http(runtime, *OSS.routers) as served:
        yield served


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
ARCHIVE = b"PK\x03\x04 a fictional archive"
PDF = b"%PDF-1.7 a fictional document"
BLOCKED = b"PK\x03\x04 a fictional archive the environment refuses"


async def _model(
    service, scripted_model, *capabilities: str, prepare_images: bool = True, key: str = "scripted", media_profile=None
) -> str:  # type: ignore[no-untyped-def]
    provider = await service.client.post(
        f"{service.api}/model-providers",
        json={
            "type": "openai",
            "name": f"Provider {key}",
            "config": {"base_url": scripted_model.url},
            "credential": {"api_key": "sk-scripted"},
        },
    )
    assert provider.status_code == 201, provider.text
    characteristics: dict[str, Any] = {"capabilities": list(capabilities)}
    if not prepare_images:
        characteristics["image_input"] = None
    if media_profile is not None:
        characteristics["media_profile"] = media_profile
    config = {
        "model_name": key,
        "model_api": "openai.chat_completions",
        "characteristics": characteristics,
    }
    model = await service.client.post(
        f"{service.api}/models",
        json={"provider_id": provider.json()["id"], "key": key, "name": key, "config": config},
    )
    assert model.status_code == 201, model.text
    return model.json()["key"]


async def _asset(service, runs_kit, name: str, content_type: str, data: bytes) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    upload = await service.client.post(
        f"{service.api}/uploads", files={"file": (name, data, content_type)}, headers=runs_kit.fresh_key()
    )
    assert upload.status_code == 201, upload.text
    asset = await service.client.post(
        f"{service.api}/assets", json={"upload_id": upload.json()["upload_id"], "name": name}
    )
    assert asset.status_code == 201, asset.text
    return asset.json()


def _message(agent: dict[str, Any], *parts: dict[str, Any], **fields: Any) -> dict[str, Any]:
    return {
        "agent_id": agent["id"],
        "input": {"content": [{"type": "text", "text": "see attached"}, *parts]},
        **fields,
    }


def _attached(asset: dict[str, Any]) -> dict[str, Any]:
    return {"type": "asset", "asset_id": asset["id"]}


def _user_parts(request: dict[str, Any]) -> list[dict[str, Any]]:
    """The content parts of the request's user messages, a plain string as a text part."""
    parts: list[dict[str, Any]] = []
    for message in request["messages"]:
        if message["role"] == "user":
            content = message["content"]
            parts.extend([{"type": "text", "text": content}] if isinstance(content, str) else content)
    return parts


def _user_texts(request: dict[str, Any]) -> list[str]:
    return [part["text"] for part in _user_parts(request) if part["type"] == "text"]


async def _local_template(service, root: Path) -> str:  # type: ignore[no-untyped-def]
    provider = await service.client.post(
        f"{service.api}/environment-providers", json={"type": "local", "name": "Local"}
    )
    assert provider.status_code == 201, provider.text
    template = await service.client.post(
        f"{service.api}/environment-templates",
        json={
            "name": "Local",
            "provider_id": provider.json()["id"],
            "config": {"recipe": {"root": {"path": str(root)}}},
        },
    )
    assert template.status_code == 201, template.text
    return template.json()["id"]


def _with_local_environments(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "provisioning": Provisioning(
                local=LocalProvisioning(enabled=True, root=settings.objects.root.parent / "environments")
            )
        }
    )


async def test_the_model_reads_what_it_understands_natively_and_text_inline(
    service, scripted_model, runs_kit, listen
) -> None:  # type: ignore[no-untyped-def]
    await runs_kit.pause_sweeps(service)
    model = await _model(service, scripted_model, "image_understanding", "document_understanding")
    agent = await runs_kit.add_agent(service, "viewer", model, default_environment_template_id=None)
    icon = await _asset(service, runs_kit, "favicon.ico", "image/x-icon", b"not native")
    refused = await service.client.post(
        f"{service.api}/threads", json=_message(agent, _attached(icon)), headers=runs_kit.fresh_key()
    )
    assert refused.status_code == 400 and refused.json()["error"]["details"]["media_type"] == "image/x-icon"

    image = await _asset(service, runs_kit, "swatch.png", "image/png", PNG)
    register_heif_opener()
    rasters = []
    for format_name, extension, media_type in (
        ("AVIF", "avif", "image/avif"),
        ("BMP", "bmp", "image/bmp"),
        ("TIFF", "tiff", "image/tiff"),
        ("HEIF", "heic", "image/heic"),
        ("HEIF", "heif", "image/heif"),
    ):
        output = BytesIO()
        with Image.new("RGB", (24, 30), "blue") as source:
            source.save(output, format=format_name)
        rasters.append(_attached(await _asset(service, runs_kit, f"photo.{extension}", media_type, output.getvalue())))
    report = await _asset(service, runs_kit, "report.pdf", "application/pdf", PDF)
    notes = await _asset(service, runs_kit, "notes.csv", "text/csv", b"team,done\natlas,42\n")
    vector = await _asset(service, runs_kit, "logo.svg", "image/svg+xml", b"<svg/>")
    # URL text is decoded with its charset and, with no environment to place it in, inlined truncated.
    app = FastAPI()
    long = b"\xe9" * (INLINE_TEXT_BYTES + 1)
    app.get("/notes.txt")(lambda: Response(long, media_type="text/plain; charset=iso-8859-1"))
    async with listen(app) as origin:
        started = await service.client.post(
            f"{service.api}/threads",
            json=_message(
                agent,
                _attached(image),
                *rasters,
                _attached(report),
                _attached(notes),
                _attached(vector),
                {"type": "url", "url": f"{origin}/notes.txt"},
            ),
            headers=runs_kit.fresh_key(),
        )
        assert started.status_code == 201, started.text
        run_id = started.json()["run"]["id"]
        scripted_model.say("Seen")
        await (await runs_kit.attempt(service))
    request = await scripted_model.request()
    assert (await runs_kit.get_run(service, run_id))["status"] == "completed"
    images = [part["image_url"]["url"] for part in _user_parts(request) if part["type"] == "image_url"]
    assert images[0] == f"data:image/png;base64,{base64.b64encode(PNG).decode()}"
    for data_uri, format_name in zip(images[1:], ("JPEG", "PNG", "PNG", "JPEG", "JPEG"), strict=True):
        header, data = data_uri.split(",", 1)
        assert header == f"data:image/{format_name.lower()};base64"
        with Image.open(BytesIO(base64.b64decode(data))) as prepared:
            assert prepared.format == format_name and prepared.size == (24, 30)
    documents = [part["file"]["file_data"] for part in _user_parts(request) if part["type"] == "file"]
    assert documents == [f"data:application/pdf;base64,{base64.b64encode(PDF).decode()}"]
    texts = _user_texts(request)
    assert 'Attachment "notes.csv" (text/csv, 19 bytes):\nteam,done\natlas,42\n' in texts
    assert 'Attachment "logo.svg" (image/svg+xml, 6 bytes):\n<svg/>' in texts
    truncated = (
        f'Attachment "notes.txt" (text/plain, {len(long)} bytes), truncated to its first {INLINE_TEXT_BYTES} bytes'
    )
    assert f"{truncated}:\n{'é' * INLINE_TEXT_BYTES}" in texts
    # Viewers see the attachments themselves, not the text the model reads for them.
    displayed = runs_kit.texts(await runs_kit.items(service, run_id))
    assert not [text for _, text in displayed if text.startswith("Attachment")], displayed


async def test_run_config_and_overrides_control_duplicate_image_references(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    model = await _model(service, scripted_model, "image_understanding")
    agent = await runs_kit.add_agent(service, "Image viewer", model, reference_duplicate_images=True)
    first = await _asset(service, runs_kit, "first.png", "image/png", PNG)
    second = await _asset(service, runs_kit, "second.png", "image/png", PNG)
    assert first["id"] != second["id"]

    for override, expected in ((None, 1), (False, 2), (True, 1)):
        fields = {} if override is None else {"options": {"overrides": {"reference_duplicate_images": override}}}
        started = await service.client.post(
            f"{service.api}/threads",
            json=_message(agent, _attached(first), _attached(second), **fields),
            headers=runs_kit.fresh_key(),
        )
        assert started.status_code == 201, started.text
        run_id = started.json()["run"]["id"]
        scripted_model.say("Seen")
        await (await runs_kit.attempt(service))
        run = await runs_kit.get_run(service, run_id)
        assert run["status"] == "completed"
        if override is not None:
            assert run["options"]["overrides"]["reference_duplicate_images"] is override
        request = await scripted_model.request()
        assert sum(part["type"] == "image_url" for part in _user_parts(request)) == expected
        text = "\n".join(_user_texts(request))
        assert ("Duplicate image omitted: identical to [image:img-1]" in text) == (expected == 1)

        async with short_session(service.runtime.storage) as session:
            pointer = StatePointer.model_validate((await session.get_one(RunRow, run_id)).checkpoint)
        state = await load_state(service.runtime.objects, pointer)
        assert state is not None
        assert "[image:img-" not in state.harness.model_dump_json()


async def test_a_large_attachment_is_saved_once_and_read_again_by_the_next_run(
    service, scripted_model, runs_kit
) -> None:  # type: ignore[no-untyped-def]
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.add_agent(service, "reader", await _model(service, scripted_model, "document_understanding"))
    large = PDF + bytes(service.runtime.settings.worker.content_bytes)
    report = await _asset(service, runs_kit, "report.pdf", "application/pdf", large)
    started = await service.client.post(
        f"{service.api}/threads", json=_message(agent, _attached(report)), headers=runs_kit.fresh_key()
    )
    assert started.status_code == 201, started.text
    thread_id, run_id = started.json()["thread"]["id"], started.json()["run"]["id"]
    scripted_model.say("Read")
    await (await runs_kit.attempt(service))

    # The checkpoint references the document instead of holding it, and the sealed run keeps what it references.
    async with short_session(service.runtime.storage) as session:
        pointer = StatePointer.model_validate((await session.get_one(RunRow, run_id)).checkpoint)
    (ref,) = pointer.refs
    assert "/contents/" in ref.key and ref.size < len(large)
    assert await service.runtime.objects.get(ref.key) is not None
    state = await load_state(service.runtime.objects, pointer)
    assert state is not None and len(state.harness.model_dump_json()) < len(large)

    submitted = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "once more"))
    assert submitted.status_code == 201, submitted.text
    scripted_model.say("Again")
    await (await runs_kit.attempt(service))
    async with short_session(service.runtime.storage) as session:
        assert StatePointer.model_validate(
            (await session.get_one(RunRow, submitted.json()["run"]["id"])).checkpoint
        ).refs == (ref,)
    document = f"data:application/pdf;base64,{base64.b64encode(large).decode()}"
    for request in (await scripted_model.request(), await scripted_model.request()):
        assert [part["file"]["file_data"] for part in _user_parts(request) if part["type"] == "file"] == [document]


@pytest.mark.parametrize("error_type", ["pool_timeout", "lease_lost"])
async def test_attachment_save_failure_preserves_the_causal_attempt_error(
    service, scripted_model, runs_kit, monkeypatch, error_type
) -> None:
    from a13n_harness import HarnessRunStream
    from a13n_service.runs.attempts import LeaseLost
    from a13n_service.runs.checkpoints import RunObjects
    from a13n_service.runs.execute import _own
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.add_agent(service, "reader", await _model(service, scripted_model, "document_understanding"))
    large = PDF + bytes(service.runtime.settings.worker.content_bytes)
    report = await _asset(service, runs_kit, "report.pdf", "application/pdf", large)
    started = await service.client.post(
        f"{service.api}/threads", json=_message(agent, _attached(report)), headers=runs_kit.fresh_key()
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["run"]["id"]
    error = LeaseLost() if error_type == "lease_lost" else PoolTimeout()
    save = RunObjects.save
    exit_stream = HarnessRunStream.__aexit__
    injected = False
    diagnostics = []

    async def fail_once(self, data, kind):
        nonlocal injected
        if not injected:
            injected = True
            raise error
        return await save(self, data, kind)

    async def capture(self, *args):
        try:
            await exit_stream(self, *args)
        finally:
            diagnostics.append(self.diagnostic_error)

    monkeypatch.setattr(RunObjects, "save", fail_once)
    monkeypatch.setattr(HarnessRunStream, "__aexit__", capture)
    task = await runs_kit.attempt(service)
    if isinstance(error, LeaseLost):
        with pytest.raises(LeaseLost):
            await task
        assert (await runs_kit.get_run(service, run_id))["status"] == "running"
    else:
        await task
        assert (await runs_kit.get_run(service, run_id))["status"] == "accepted"
    (diagnostic,) = diagnostics
    assert isinstance(diagnostic, Exception) and _own(diagnostic) is error


async def test_a_file_the_run_cannot_read_is_refused_when_submitted_or_edited(
    service, scripted_model, runs_kit
) -> None:  # type: ignore[no-untyped-def]
    agent = await runs_kit.add_agent(service, "reader", await _model(service, scripted_model))
    unreadable = {
        "application/zip": await _asset(service, runs_kit, "notes.zip", "application/zip", ARCHIVE),
        # The model declares no understanding, and a text larger than a text part is not read inline.
        "image/png": await _asset(service, runs_kit, "swatch.png", "image/png", PNG),
        "application/pdf": await _asset(service, runs_kit, "report.pdf", "application/pdf", PDF),
        "text/plain": await _asset(service, runs_kit, "long.txt", "text/plain", b"x" * (INLINE_TEXT_BYTES + 1)),
    }
    for media_type, asset in unreadable.items():
        refused = await service.client.post(
            f"{service.api}/threads", json=_message(agent, _attached(asset)), headers=runs_kit.fresh_key()
        )
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["details"] == {
            "fields": [{"field": "content.1.asset_id", "reason": "environment_required"}],
            "media_type": media_type,
        }
    assert (await service.client.get(f"{service.api}/threads")).json()["items"] == []

    # A text file within a text part's size is read inline, whatever the run mounts.
    short = await _asset(service, runs_kit, "short.txt", "text/plain", b"x" * INLINE_TEXT_BYTES)
    thread_id = (await runs_kit.start_thread(service, agent, "first"))["thread"]["id"]
    queued = await runs_kit.submit(service, thread_id, _message(agent, _attached(short), delivery="next_run"))
    assert queued.status_code == 201, queued.text
    entry = f"{service.api}/threads/{thread_id}/inbox/{queued.json()['entry']['id']}"
    edit = {"input": {"content": [_attached(unreadable["application/zip"])]}}
    thread = runs_kit.if_match(await runs_kit.get_thread(service, thread_id))
    edited = await service.client.patch(entry, json=edit, headers=thread)
    assert (
        edited.status_code == 400 and edited.json()["error"]["details"]["fields"][0]["field"] == "content.0.asset_id"
    ), edited.text


async def test_other_files_are_placed_in_the_primary_environment(
    serve, settings: Settings, scripted_model, runs_kit, listen, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    """The model reads a reference to a file placed in the run's primary environment under a name that is one
    safe path segment. Offering the same bytes again, here in a steer, writes the file again only if its size
    changed, and a steer whose file the environment refuses fails alone."""
    app = FastAPI()
    app.get("/files/{name}")(lambda name: Response(b"\x00\x01binary", media_type="application/octet-stream"))
    async with listen(app) as origin, serve(settings=_with_local_environments(settings)) as service:
        await runs_kit.pause_sweeps(service)
        agent = await runs_kit.add_agent(
            service,
            "unpacker",
            await _model(service, scripted_model),
            **runs_kit.LOOKUP,
            default_environment_template_id=await _local_template(service, tmp_path),
        )
        # A name longer than a file name may be is cut to 200 UTF-8 bytes, keeping its extension.
        archive = await _asset(service, runs_kit, "报告" * 60 + ".zip", "application/zip", ARCHIVE)
        name = ("报告" * 60)[:65] + ".zip"
        # The model does not declare document understanding, so a PDF is a file like any other.
        report = await _asset(service, runs_kit, "report.pdf", "application/pdf", PDF)
        blocked = await _asset(service, runs_kit, "blocked.zip", "application/zip", BLOCKED)
        gate = asyncio.Event()
        runs_kit.lookup(scripted_model, call_id="call_find", gate=gate)
        scripted_model.say("Unpacked")
        # Control characters in a URL's last segment are left out of the name.
        url = {"type": "url", "url": f"{origin}/files/data%0A%00.bin"}
        started = await service.client.post(
            f"{service.api}/threads",
            json=_message(agent, _attached(archive), _attached(report), url),
            headers=runs_kit.fresh_key(),
        )
        assert started.status_code == 201, started.text
        run = started.json()["run"]
        [mount] = run["environment_mounts"]
        attachments = tmp_path / mount["environment_id"] / ".a13n" / "attachments"

        running = await runs_kit.attempt(service)
        first = await scripted_model.request()
        digest = hashlib.sha256(ARCHIVE).hexdigest()
        placed = attachments / digest / name
        assert placed.read_bytes() == ARCHIVE
        fetched = attachments / hashlib.sha256(b"\x00\x01binary").hexdigest() / "data.bin"
        assert fetched.read_bytes() == b"\x00\x01binary"
        document = attachments / hashlib.sha256(PDF).hexdigest() / "report.pdf"
        assert document.read_bytes() == PDF
        assert not [part for part in _user_parts(first) if part["type"] == "file"]
        reference = (
            f'Attachment "{name}" (application/zip, {len(ARCHIVE)} bytes), placed in the environment at: '
            f"alias=workspace, path={placed}"
        )
        assert reference in _user_texts(first)
        assert any(
            text.startswith('Attachment "data.bin" (application/octet-stream, 8 bytes)') for text in _user_texts(first)
        )

        # The agent changed its copy's size, and a directory stands where the blocked file would go.
        placed.write_bytes(b"changed by the agent")
        (attachments / hashlib.sha256(BLOCKED).hexdigest() / "blocked.zip").mkdir(parents=True)
        thread_id = run["thread_id"]
        again = await runs_kit.submit(service, thread_id, _message(agent, _attached(archive)))
        refused = await runs_kit.submit(service, thread_id, _message(agent, _attached(blocked)))
        assert again.status_code == 201 and refused.status_code == 201, (again.text, refused.text)
        gate.set()
        await running
        following = await scripted_model.request()
        assert (await runs_kit.get_run(service, run["id"]))["status"] == "completed"
        assert _user_texts(following).count(reference) == 2
        assert placed.read_bytes() == ARCHIVE
        assert [path.name for path in placed.parent.iterdir()] == [name]
        entries = {entry["id"]: entry for entry in await runs_kit.inbox(service, thread_id)}
        failed = entries[refused.json()["entry"]["id"]]
        assert failed["status"] == "failed" and failed["failure"]["code"] == "invalid_argument", failed
        assert entries[again.json()["entry"]["id"]]["status"] == "consumed"


async def test_acceptance_refuses_a_queued_file_its_run_could_not_read(
    serve, settings: Settings, scripted_model, runs_kit, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    """A file accepted for a thread that mounted a primary environment fails in place if the mount is gone by the
    time its run would start."""
    async with serve(settings=_with_local_environments(settings)) as service:
        await runs_kit.pause_sweeps(service)
        agent = await runs_kit.add_agent(service, "reader", await _model(service, scripted_model))
        template_id = await _local_template(service, tmp_path)
        reserved = await service.client.post(f"{service.api}/environments", json={"template_id": template_id})
        assert reserved.status_code == 201, reserved.text
        mounts = [{"name": "workspace", "environment_id": reserved.json()["id"]}]
        started = await runs_kit.start_thread(service, agent, "first", environments=mounts)
        thread_id = started["thread"]["id"]
        archive = await _asset(service, runs_kit, "notes.zip", "application/zip", ARCHIVE)
        queued = await runs_kit.submit(service, thread_id, _message(agent, _attached(archive), delivery="next_run"))
        assert queued.status_code == 201, queued.text

        thread = runs_kit.if_match(await runs_kit.get_thread(service, thread_id))
        removed = await service.client.delete(
            f"{service.api}/threads/{thread_id}/environments/workspace", headers=thread
        )
        assert removed.status_code == 204, removed.text
        scripted_model.say("Done")
        await (await runs_kit.attempt(service))
        assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"

        (_, entry) = await runs_kit.inbox(service, thread_id)
        assert entry["status"] == "failed" and entry["failure"]["code"] == "invalid_argument", entry
        assert (await runs_kit.get_thread(service, thread_id))["current_run_id"] is None


@pytest.mark.parametrize("read_in_flight", [False, True])
async def test_slow_checkpoint_finishes_attachment_steering_before_environment_teardown(
    serve, settings, scripted_model, runs_kit, tmp_path, monkeypatch, read_in_flight
) -> None:
    from a13n_service.runs import execute as execution
    from a13n_service.runs.boundaries import Boundaries
    from a13n_service.runs.execute import _Attempt

    async def unexpected_retry(runtime, lease, error):
        raise AssertionError("A completed model must not retry after attachment steering") from error

    monkeypatch.setattr(execution, "_release", unexpected_retry)
    finishing, release, reading, model_gate = (asyncio.Event() for _ in range(4))
    drain, commit, read = Boundaries.drain, _Attempt._commit, _Attempt._read

    async def delayed_read(self, entry, environment):
        if release.is_set():  # Only the steer, not the initial assigned input.
            reading.set()
            await finishing.wait()
        return await read(self, entry, environment)

    async def draining(self):
        finishing.set()
        await drain(self)

    async def delayed(self, state, **kwargs):
        if kwargs.get("outcome") is None:
            await release.wait()
        return await commit(self, state, **kwargs)

    monkeypatch.setattr(Boundaries, "drain", draining)
    monkeypatch.setattr(_Attempt, "_commit", delayed)
    monkeypatch.setattr(_Attempt, "_read", delayed_read)
    async with serve(settings=_with_local_environments(settings)) as service:
        await runs_kit.pause_sweeps(service)
        agent = await runs_kit.add_agent(
            service,
            "reader",
            await _model(service, scripted_model),
            default_environment_template_id=await _local_template(service, tmp_path),
        )
        archive = await _asset(service, runs_kit, "late.zip", "application/zip", ARCHIVE)
        scripted_model.say("Done", gate=model_gate if read_in_flight else None)
        submitted = await runs_kit.start_thread(service, agent, "finish quickly")
        run = submitted["run"]
        running = await runs_kit.attempt(service)
        async with asyncio.timeout(10):
            if read_in_flight:
                await scripted_model.request()
            else:
                await finishing.wait()
            steer = await runs_kit.submit(service, run["thread_id"], _message(agent, _attached(archive)))
            assert steer.status_code == 201, steer.text
            release.set()
            if read_in_flight:
                await reading.wait()
                model_gate.set()
            await running
        result = await runs_kit.get_run(service, run["id"])
        assert (result["status"], result["output"]) == ("completed", "Done"), result
        attempts = (await service.client.get(f"{service.api}/runs/{run['id']}/attempts")).json()["items"]
        assert len(attempts) == 1 and attempts[0]["status"] == "succeeded"
        mount = run["environment_mounts"][0]
        placed = (
            tmp_path
            / mount["environment_id"]
            / ".a13n"
            / "attachments"
            / hashlib.sha256(ARCHIVE).hexdigest()
            / "late.zip"
        )
        if read_in_flight:
            assert placed.read_bytes() == ARCHIVE
        else:
            assert not placed.exists()
        entries = {entry["id"]: entry for entry in await runs_kit.inbox(service, run["thread_id"])}
        assert entries[steer.json()["entry"]["id"]]["status"] != "failed"


@pytest.mark.parametrize("primary", [False, True])
async def test_extended_raster_is_a_file_without_image_preparation(
    serve, settings, scripted_model, runs_kit, tmp_path, primary
):
    async with serve(settings=_with_local_environments(settings)) as service:
        await runs_kit.pause_sweeps(service)
        model = await _model(service, scripted_model, "image_understanding", prepare_images=False)
        agent = await runs_kit.add_agent(
            service,
            "viewer",
            model,
            default_environment_template_id=await _local_template(service, tmp_path) if primary else None,
        )
        output = BytesIO()
        with Image.new("RGB", (12, 12), "red") as image:
            image.save(output, format="TIFF")
        original = output.getvalue()
        asset = await _asset(service, runs_kit, "swatch.tiff", "image/tiff", original)
        png = await _asset(service, runs_kit, "swatch.png", "image/png", PNG)
        started = await service.client.post(
            f"{service.api}/threads",
            json=_message(agent, _attached(asset), _attached(png)),
            headers=runs_kit.fresh_key(),
        )
        if not primary:
            assert started.status_code == 400, started.text
            assert started.json()["error"]["details"]["fields"][0]["reason"] == "environment_required"
            return
        assert started.status_code == 201, started.text
        run = started.json()["run"]
        [mount] = run["environment_mounts"]
        scripted_model.say("Seen")
        await (await runs_kit.attempt(service))
        request = await scripted_model.request()
        [image] = [part for part in _user_parts(request) if part["type"] == "image_url"]
        assert image["image_url"]["url"].startswith("data:image/png;base64,")
        digest = hashlib.sha256(original).hexdigest()
        path = f".a13n/attachments/{digest}/swatch.tiff"
        assert any(
            f"alias=workspace, path={tmp_path / mount['environment_id'] / path}" in text
            for text in _user_texts(request)
        )
        assert (tmp_path / mount["environment_id"] / path).read_bytes() == original


@pytest.mark.parametrize("selection", ["enabled", "absent_reader", "disabled", "incompatible_reader"])
async def test_optional_pdf_reader_controls_attachment_admission_without_environment(
    service, scripted_model, runs_kit, monkeypatch, selection
):
    await runs_kit.pause_sweeps(service)
    monkeypatch.setenv("A13N_HARNESS_DOCUMENT_UNDERSTANDING_MODEL", "openai-chat:ambient-not-authorized")
    model = await _model(service, scripted_model, media_profile={"supports_document_input": False})
    reader = await _model(
        service,
        scripted_model,
        "document_understanding",
        key="pdf-reader",
        media_profile={"supports_document_input": selection != "incompatible_reader"},
    )
    agent = await runs_kit.add_agent(
        service,
        "reader",
        model,
        default_environment_template_id=None,
        file_understanding={"enabled": selection != "disabled"},
        media_understanding={"document": reader} if selection != "absent_reader" else {},
    )
    asset = await _asset(service, runs_kit, "report.pdf", "application/pdf", PDF)
    started = await service.client.post(
        f"{service.api}/threads", json=_message(agent, _attached(asset)), headers=runs_kit.fresh_key()
    )
    if selection != "enabled":
        assert started.status_code == 400, started.text
        assert started.json()["error"]["details"]["fields"][0]["reason"] == "environment_required"
        return
    assert started.status_code == 201, started.text
    scripted_model.say("The PDF describes an attachment workflow.")
    scripted_model.say("I read the description.")
    await (await runs_kit.attempt(service))
    run = await runs_kit.get_run(service, started.json()["run"]["id"])
    assert run["status"] == "completed", run
    auxiliary = await scripted_model.request()
    primary = await scripted_model.request()
    assert [auxiliary["model"], primary["model"]] == [reader, model]
    assert any(part["type"] == "file" for part in _user_parts(auxiliary))
    assert all(part["type"] == "text" for part in _user_parts(primary))
    assert any("The PDF describes an attachment workflow." in text for text in _user_texts(primary))


@pytest.mark.parametrize("prepares_images", [False, True])
async def test_extended_raster_reader_admission_matches_image_preparation(
    service, scripted_model, runs_kit, prepares_images, monkeypatch
):
    await runs_kit.pause_sweeps(service)
    model = await _model(service, scripted_model, media_profile={"supports_image_input": False})
    reader = await _model(
        service,
        scripted_model,
        "image_understanding",
        key="image-reader",
        prepare_images=prepares_images,
        media_profile={"supported_image_media_types": ["image/jpeg", "image/png"]},
    )
    agent = await runs_kit.add_agent(
        service,
        "reader",
        model,
        default_environment_template_id=None,
        file_understanding={},
        media_understanding={"image": reader},
    )
    output = BytesIO()
    with Image.new("RGB", (8, 8), "red") as source:
        source.save(output, "AVIF")
    asset = await _asset(service, runs_kit, "swatch.avif", "image/avif", output.getvalue())
    started = await service.client.post(
        f"{service.api}/threads", json=_message(agent, _attached(asset)), headers=runs_kit.fresh_key()
    )
    if not prepares_images:
        assert started.status_code == 400, started.text
        assert started.json()["error"]["details"]["fields"][0]["reason"] == "environment_required"
        return
    assert started.status_code == 201, started.text
    revision = "r1"

    def lookup():
        prices = [entry("openai", model, revision=revision), entry("openai", reader, rate="15", revision=revision)]
        return PricingCatalog({item.key: item for item in prices})

    monkeypatch.setattr(model_pricing, "get_current_pricing_catalog", lookup)
    gate = asyncio.Event()
    scripted_model.say("A red swatch.", gate=gate)
    scripted_model.say("I read the description.")
    task = await runs_kit.attempt(service)
    auxiliary = await scripted_model.request()
    revision = "r2"
    gate.set()
    await task
    run_id = started.json()["run"]["id"]
    assert (await runs_kit.get_run(service, run_id))["status"] == "completed"
    primary = await scripted_model.request()
    async with short_session(service.runtime.storage) as session:
        records = (
            await session.scalars(
                select(UsageRecordRow).where(
                    UsageRecordRow.run_id == run_id,
                    UsageRecordRow.record["kind"].astext == "model",
                )
            )
        ).all()
    assert len(records) == 2
    assert {r.record["cost_source"] for r in records} == {"catalog"}
    assert {(r.price_snapshot["model"], r.price_snapshot["source_revision"]) for r in records} == {
        (model, "r1"),
        (reader, "r1"),
    }
    assert [auxiliary["model"], primary["model"]] == [reader, model]
    [image] = [part for part in _user_parts(auxiliary) if part["type"] == "image_url"]
    assert image["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert all(part["type"] == "text" for part in _user_parts(primary))
    assert any("A red swatch." in text for text in _user_texts(primary))


async def test_reader_transport_limits_admission_without_environment(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    model = await _model(service, scripted_model)
    reader = await _model(
        service,
        scripted_model,
        "video_understanding",
        key="video-reader",
        media_profile={"supports_video_input": True},
    )
    agent = await runs_kit.add_agent(
        service,
        "reader",
        model,
        default_environment_template_id=None,
        file_understanding={},
        media_understanding={"video": reader},
    )
    asset = await _asset(service, runs_kit, "clip.mp4", "video/mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16)
    started = await service.client.post(
        f"{service.api}/threads", json=_message(agent, _attached(asset)), headers=runs_kit.fresh_key()
    )
    assert started.status_code == 400, started.text
    assert started.json()["error"]["details"]["fields"][0]["reason"] == "environment_required"


def test_video_reader_respects_serving_model_byte_budget():
    recipient = Recipient(
        capabilities=frozenset(),
        primary=False,
        prepares_images=False,
        max_video_raw_bytes=6,
        max_audio_raw_bytes=6,
        serving_profile={},
        readers={"video": ({"supports_video_input": True}, False)},
    )
    assert recipient.receives("video/mp4", 6, field="asset") == "native"
    with pytest.raises(ServiceError) as exc:
        recipient.receives("video/mp4", 7, field="asset")
    assert exc.value.details == {
        "fields": [{"field": "asset", "reason": "environment_required"}],
        "media_type": "video/mp4",
    }


async def test_document_reader_binding_requires_document_understanding(service, scripted_model):
    model = await _model(service, scripted_model, "image_understanding")
    response = await service.client.post(
        f"{service.api}/agents",
        json={"name": "reader", "config": {"model": model, "media_understanding": {"document": model}}},
    )
    assert response.status_code == 400, response.text
    assert "document_understanding" in response.text


@pytest.mark.parametrize(
    "case",
    [
        "native",
        "oversized",
        "unsupported",
        "reader",
        "openrouter-reader",
        "same-model",
        "incompatible-reader",
        "no-opt-in",
    ],
)
async def test_audio_attachment_admission_uses_static_profiles_and_budget(case):
    from types import SimpleNamespace
    from typing import cast

    from a13n_harness import FileUnderstandingPolicy
    from a13n_service.providers.registry import Registry
    from a13n_service.resources.models.schemas import ModelConfig
    from a13n_service.resources.models.service import ResolvedModel
    from a13n_service.runs.attachments import Attached, attach
    from pydantic_ai import BinaryContent

    def model(name, api, *, provider="openai", policy=None):
        return cast(
            ResolvedModel,
            SimpleNamespace(
                provider=SimpleNamespace(id=provider, type=provider),
                config=ModelConfig(
                    model_name=name,
                    model_api=f"{provider}.{api}",
                    characteristics={
                        "capabilities": ["audio_understanding"],
                        "audio_input": {"max_audio_bytes": 4},
                        "media_profile": policy,
                    },
                ),
            ),
        )

    serving = model("gpt-audio", "chat_completions") if case in {"native", "oversized"} else model("gpt-5", "responses")
    if case == "openrouter-reader":
        serving = model("openai/gpt-5", "chat_completions", provider="openrouter")
    if case == "same-model":
        reader = serving
    elif case == "incompatible-reader":
        reader = model("gpt-audio", "chat_completions", policy={"supported_audio_media_types": ["audio/mpeg"]})
    elif case in {"reader", "openrouter-reader", "no-opt-in", "oversized"}:
        reader = model("gpt-audio", "chat_completions")
    else:
        reader = None
    kwargs = dict(
        registry=Registry.of(OSS.providers),
        policy=FileUnderstandingPolicy(enabled=case != "no-opt-in"),
        readers={} if reader is None else {"audio": reader},
    )
    recipient = Recipient.for_model(serving, primary=False, **kwargs)
    audio_type = "Audio/X-WAV; rate=16000"
    data = b"yes" if case == "native" else b"too big for inline"
    if case in {"native", "reader", "openrouter-reader"}:

        async def read():
            return data

        attached = await attach(recipient, None, Attached("clip.wav", audio_type, len(data), "asset", "source", read))
        assert isinstance(attached, BinaryContent) and attached.data == data and attached.media_type == "audio/wav"
        boundary = 3 if case == "native" else 16 * 1024 * 1024
        assert recipient.receives(audio_type, boundary, field="asset") == "native"
        with pytest.raises(ServiceError):
            recipient.receives(audio_type, boundary + 1, field="asset")
    else:
        with pytest.raises(ServiceError) as exc:
            recipient.receives(audio_type, len(data), field="asset")
        assert exc.value.details["fields"][0]["reason"] == "environment_required"
        assert (
            Recipient.for_model(serving, primary=True, **kwargs).receives(audio_type, len(data), field="asset")
            == "file"
        )


def test_realtime_audio_receives_the_original_native_mime_set():
    from a13n_harness import ModelCapability

    recipient = Recipient(
        capabilities=frozenset({ModelCapability.AUDIO_UNDERSTANDING}),
        primary=False,
        prepares_images=False,
        max_video_raw_bytes=3,
        max_audio_raw_bytes=3,
        serving_profile=None,
        readers={},
    )
    assert recipient.receives("audio/wav", 1000, field="asset") == "native"
    for mime in ("audio/webm", "audio/mp4", "Audio/X-WAV; rate=16000"):
        with pytest.raises(ServiceError) as exc:
            recipient.receives(mime, 1, field="asset")
        assert exc.value.details["fields"][0]["reason"] == "environment_required"

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.host_file_transfers import (
    TRANSFER_TTL_SECONDS,
    FileTransferRequest,
    FileTransfers,
    byte_range,
    stream_response,
)
from a13n_harness_ui.host_files import FILE_CHUNK_BYTES, FileReadRequest, HostFiles
from starlette.requests import HTTPConnection
from starlette.types import Message

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("items=0-1", None),
        ("bytes=0-1,4-5", None),
        ("bytes=0-3", (0, 3)),
        ("bytes=8-99", (8, 9)),
        ("bytes=3-", (3, 9)),
        ("bytes=-3", (7, 9)),
        ("bytes=-99", (0, 9)),
    ],
)
def test_byte_ranges(header: str | None, expected: tuple[int, int] | None) -> None:
    assert byte_range(header, 10) == expected


@pytest.mark.parametrize("header", ["bytes=-", "bytes=-0", "bytes=10-", "bytes=3-2", "bytes=bad"])
def test_unsatisfiable_ranges(header: str) -> None:
    with pytest.raises(ValueError):
        byte_range(header, 10)
    with pytest.raises(ValueError):
        byte_range("bytes=0-", 0)


def test_transfer_capabilities_are_signed_scoped_expiring_and_listener_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("a13n_harness_ui.host_file_transfers.time.time", lambda: 1000)
    transfers = FileTransfers()
    selected = FileTransferRequest(path="/tmp/clip.mp4", expected_revision="reviewed", disposition="inline")
    access = transfers.issue(selected, Path(selected.path))
    token = parse_qs(urlsplit(access.url).query)["token"][0]
    claims = transfers.verify(token)
    assert claims.path == selected.path and claims.expected_revision == "reviewed"
    assert claims.disposition == "inline" and claims.media_type == "video/mp4"
    assert access.expires_at == 1000 + TRANSFER_TTL_SECONDS
    for invalid in ("", token + "x", "x" + token, token.replace(".", ".x")):
        with pytest.raises(HarnessUiError, match="expired or is invalid"):
            transfers.verify(invalid)
    with pytest.raises(HarnessUiError):
        FileTransfers().verify(token)
    monkeypatch.setattr("a13n_harness_ui.host_file_transfers.time.time", lambda: access.expires_at)
    with pytest.raises(HarnessUiError):
        transfers.verify(token)


def test_unknown_and_active_types_remain_downloadable_even_when_inline_is_requested() -> None:
    transfers = FileTransfers()
    for name in ("page.html", "graphic.svg", "document.pdf", "file.unknown-format", "image.png.gz"):
        for disposition in ("inline", "attachment"):
            access = transfers.issue(
                FileTransferRequest(path=f"/tmp/{name}", expected_revision="one", disposition=disposition), Path(name)
            )
            token = parse_qs(urlsplit(access.url).query)["token"][0]
            claims = transfers.verify(token)
            assert claims.disposition == "attachment"
            assert claims.media_type == "application/octet-stream"


def test_inline_access_uses_resolved_standard_library_mime_types() -> None:
    transfers = FileTransfers()
    selected = FileTransferRequest(path="/tmp/latest", expected_revision="one", disposition="inline")
    access = transfers.issue(selected, Path("/tmp/clip.MP4"))
    token = parse_qs(urlsplit(access.url).query)["token"][0]
    assert transfers.verify(token).media_type == "video/mp4"
    for extension, media_type in {
        "png": "image/png",
        "JPG": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
        "avif": "image/avif",
        "bmp": "image/bmp",
        "oga": "audio/ogg",
    }.items():
        selected = FileTransferRequest(path=f"/tmp/image.{extension}", expected_revision="one", disposition="inline")
        access = transfers.issue(selected, Path(selected.path))
        token = parse_qs(urlsplit(access.url).query)["token"][0]
        assert transfers.verify(token).media_type == media_type


async def test_file_info_observes_the_resolved_revision_without_reading_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import a13n_harness_ui.host_files as module

    target = tmp_path / "image.avif"
    target.write_bytes(b"not decoded by the server")
    link = tmp_path / "latest"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Native symlinks are unavailable")
    opened = []
    original = module._open_stream

    def track(request):
        handle = original(request)
        opened.append(handle)
        return handle

    def no_read(*args):
        raise AssertionError("File info must not read content")

    monkeypatch.setattr(module, "_open_stream", track)
    monkeypatch.setattr(module.FileStream, "read", no_read)
    monkeypatch.setattr(module, "_snapshot", no_read)
    files = HostFiles(enabled=True)
    info = await files.info(FileReadRequest(path=str(link)))
    assert info.resolved_path == str(target)
    assert info.entry.path == str(target)
    assert info.media_type == "image/avif"
    assert all(handle.stream.closed for handle in opened)
    with pytest.raises(HarnessUiError, match="changed"):
        await files.info(FileReadRequest(path=str(link), expected_revision="stale"))
    with pytest.raises(HarnessUiError):
        await HostFiles(enabled=False).info(FileReadRequest(path=str(link)))


def test_transfer_mime_resolution_is_not_an_extension_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "a13n_harness_ui.host_files.mimetypes.guess_file_type", lambda *args, **kwargs: ("video/new-format", None)
    )
    access = FileTransfers()
    selected = access.issue(
        FileTransferRequest(path="/tmp/unknown", expected_revision="one", disposition="inline"), Path("/tmp/unknown")
    )
    token = parse_qs(urlsplit(selected.url).query)["token"][0]
    assert access.verify(token).media_type == "video/new-format"
    assert access.verify(token).disposition == "inline"


def connection(method: str = "GET", **headers: str) -> HTTPConnection:
    return HTTPConnection(
        {
            "type": "http",
            "method": method,
            "path": "/api/host/files/transfer",
            "asgi": {"spec_version": "2.4"},
            "headers": [(key.replace("_", "-").encode(), value.encode()) for key, value in headers.items()],
        }
    )


async def receive() -> Message:
    return {"type": "http.disconnect"}


async def test_large_transfers_remain_chunk_bounded_and_close_on_success(tmp_path: Path) -> None:
    path = tmp_path / "large.mp4"
    size = 15_047_567
    with path.open("wb") as stream:
        stream.truncate(size)
    files = HostFiles(enabled=True)
    opened = await files.open_stream(FileReadRequest(path=str(path)))
    request = connection()
    response = await stream_response(request, opened, files.read_stream, filename=path.name)
    total = 0

    async def send(message: Message) -> None:
        nonlocal total
        if message["type"] == "http.response.body":
            assert len(message["body"]) <= FILE_CHUNK_BYTES
            total += len(message["body"])

    await response(request.scope, receive, send)
    assert total == size
    assert opened.stream.closed
    assert response.headers["content-length"] == str(size)
    assert response.headers["content-disposition"].startswith("attachment;")


@pytest.mark.parametrize(
    ("method", "header", "status", "content"),
    [
        ("GET", "bytes=2-4", 206, b"234"),
        ("GET", "bytes=-2", 206, b"89"),
        ("GET", "bytes=20-", 416, b""),
        ("HEAD", "bytes=2-4", 200, b""),
    ],
)
async def test_range_delivery_and_head_close_handles(
    tmp_path: Path, method: str, header: str, status: int, content: bytes
) -> None:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"0123456789")
    files = HostFiles(enabled=True)
    opened = await files.open_stream(FileReadRequest(path=str(path)))
    request = connection(method, range=header)
    response = await stream_response(
        request, opened, files.read_stream, filename=path.name, media_type="video/mp4", inline=True
    )
    chunks: list[bytes] = []

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            chunks.append(message["body"])

    await response(request.scope, receive, send)
    assert response.status_code == status
    assert b"".join(chunks) == content
    assert opened.stream.closed
    if status == 416:
        assert response.headers["content-range"] == "bytes */10"


async def test_stream_stops_on_a_changed_revision_and_closes_on_disconnect(tmp_path: Path) -> None:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"a" * (FILE_CHUNK_BYTES + 1))
    files = HostFiles(enabled=True)
    opened = await files.open_stream(FileReadRequest(path=str(path)))
    request = connection()
    response = await stream_response(request, opened, files.read_stream, filename=path.name)
    sent: list[bytes] = []

    async def changed(message: Message) -> None:
        if message["type"] == "http.response.body" and message["body"]:
            sent.append(message["body"])
            path.write_bytes(b"b" * (FILE_CHUNK_BYTES + 1))

    with pytest.raises(HarnessUiError, match="File content changed"):
        await response(request.scope, receive, changed)
    assert sent == [b"a" * FILE_CHUNK_BYTES]
    assert opened.stream.closed
    opened = await files.open_stream(FileReadRequest(path=str(path)))
    response = await stream_response(request, opened, files.read_stream, filename=path.name)

    async def disconnected(_message: Message) -> None:
        raise RuntimeError("Disconnected before the body iterator started")

    with pytest.raises(RuntimeError, match="Disconnected"):
        await response(request.scope, receive, disconnected)
    assert opened.stream.closed


async def test_stream_rejects_stale_open_and_first_read(tmp_path: Path) -> None:
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"old")
    files = HostFiles(enabled=True)
    opened = await files.open_stream(FileReadRequest(path=str(path)))
    revision = opened.entry.revision
    before = path.stat()
    path.write_bytes(b"new")
    # Filesystems can coalesce timestamps for two writes within one clock tick.
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
    with pytest.raises(HarnessUiError, match="File content changed"):
        await stream_response(connection(), opened, files.read_stream, filename=path.name)
    assert opened.stream.closed
    with pytest.raises(HarnessUiError, match="File content changed"):
        await files.open_stream(FileReadRequest(path=str(path), expected_revision=revision))
    with pytest.raises(HarnessUiError, match="share-computer"):
        await HostFiles().open_stream(FileReadRequest(path=str(path)))


@pytest.mark.parametrize("name", ["archive.zip", "data.bin", "large.txt", "clip.mp4"])
async def test_download_ranges_have_no_whole_file_limit(tmp_path: Path, name: str) -> None:
    path = tmp_path / name
    size = 5 * 1024**3 + 7
    path.touch()
    if sys.platform == "win32":
        # NTFS needs an explicit sparse flag before extending the file.
        # Keep the real >5 GiB range check without writing gigabytes of zeros.
        subprocess.run(["fsutil", "sparse", "setflag", str(path)], check=True, capture_output=True)
    with path.open("r+b") as stream:
        # Extend by writing the tail; Windows truncate fills the intervening bytes.
        stream.seek(size - 4)
        stream.write(b"TAIL")
    assert path.stat().st_size == size
    files = HostFiles(enabled=True)
    reviewed = await files.metadata(str(path))
    selected = FileTransferRequest(path=str(path), expected_revision=reviewed.revision, disposition="attachment")
    transfers = FileTransfers()
    access = transfers.issue(selected, path)
    claims = transfers.verify(parse_qs(urlsplit(access.url).query)["token"][0])
    opened = await files.open_stream(FileReadRequest(path=claims.path, expected_revision=claims.expected_revision))
    request = connection(range="bytes=-4")
    response = await stream_response(request, opened, files.read_stream, filename=name, media_type=claims.media_type)
    content = bytearray()

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            content.extend(message["body"])

    await response(request.scope, receive, send)
    assert response.status_code == 206
    assert response.headers["content-range"] == f"bytes {size - 4}-{size - 1}/{size}"
    assert response.headers["content-type"] == "application/octet-stream"
    assert content == b"TAIL"
    assert opened.stream.closed


@pytest.mark.parametrize("path", [Path("/proc/version"), Path("/sys/devices/system/cpu/online")])
@pytest.mark.parametrize("method", ["GET", "HEAD"])
async def test_native_regular_files_with_unreliable_stat_sizes(path: Path, method: str) -> None:
    if not path.is_file():
        pytest.skip("Native pseudo-files are unavailable on this platform")
    expected = path.read_bytes()
    assert path.stat().st_size != len(expected)
    files = HostFiles(enabled=True)
    opened = await files.open_stream(FileReadRequest(path=str(path)))
    request = connection(method, range="bytes=0-3")
    response = await stream_response(request, opened, files.read_stream, filename=path.name)
    content = bytearray()

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            assert len(message["body"]) <= FILE_CHUNK_BYTES
            content.extend(message["body"])

    await response(request.scope, receive, send)
    assert response.status_code == 200
    assert response.headers["accept-ranges"] == "none"
    assert "content-length" not in response.headers
    assert "content-range" not in response.headers
    assert content == (expected if method == "GET" else b"")
    assert opened.stream.closed


@pytest.mark.parametrize("method", ["GET", "HEAD"])
async def test_empty_disk_files_are_complete_zero_byte_transfers(tmp_path: Path, method: str) -> None:
    path = tmp_path / "empty"
    path.touch()
    files = HostFiles(enabled=True)
    opened = await files.open_stream(FileReadRequest(path=str(path)))
    request = connection(method)
    response = await stream_response(request, opened, files.read_stream, filename=path.name)
    content = bytearray()

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            content.extend(message["body"])

    await response(request.scope, receive, send)
    assert response.status_code == 200
    assert response.headers["content-length"] == "0"
    assert response.headers["accept-ranges"] == "bytes"
    assert not content and opened.stream.closed


@pytest.mark.usefixtures("migrated_databases")
async def test_transfer_http_scope_ranges_cas_and_capture(tmp_path: Path) -> None:
    import httpx

    from .app_test_support import _write_configuration, asgi_app

    configuration = _write_configuration(tmp_path)
    with configuration.open("a", encoding="utf-8") as file:
        file.write("browser: {mode: disabled}\n")
    media = tmp_path / "workspace/clip.mp4"
    data = b"HEAD\x00\xffTAIL"
    media.write_bytes(data)
    html = tmp_path / "workspace/page.html"
    html.write_text("<script>active content</script>", encoding="utf-8")
    issue = "/api/host/files/transfers"
    async with asgi_app(tmp_path, configuration_path=configuration, sharing=True) as (api, _):
        features = (await api.get("/api/status")).json()["features"]
        assert features["host_files"] and features["host_git"]
        assert features["host_terminal"] is (os.name == "posix")
        thread = await api.post("/api/threads", json={})
        assert thread.status_code == 200, thread.text
        prefix = f"/api/threads/{thread.json()['thread_id']}"
        assert (await api.get(prefix + "/browser")).json()["status"] == "disabled"
        capture = prefix + "/host-file-captures"
        async with httpx.AsyncClient(transport=api._transport, base_url=api.base_url) as unsigned:
            assert (await unsigned.post(issue, json={})).status_code == 401
            assert (await unsigned.get("/api/host/files/transfer")).status_code == 401

            async def request_url(path: Path) -> tuple[dict[str, str], str]:
                info = await api.get("/api/host/files/info", params={"path": str(path)})
                assert info.status_code == 200, info.text
                body = {"path": str(path), "expected_revision": info.json()["entry"]["revision"]}
                issued = await api.post(issue, json={**body, "disposition": "inline"})
                assert issued.status_code == 200, issued.text
                return body, issued.json()["url"]

            body, url = await request_url(media)
            assert set(parse_qs(urlsplit(url).query)) == {"token"}
            token = parse_qs(urlsplit(url).query)["token"][0]
            assert (await unsigned.get(url, headers={"Origin": "https://untrusted.invalid"})).status_code == 403
            assert (
                await api.post(issue, json=body, headers={"Origin": "https://untrusted.invalid"})
            ).status_code == 403
            assert (await unsigned.put(url)).status_code == 401
            assert (
                await unsigned.get("/api/host/files", params={"path": str(media.parent), "token": token})
            ).status_code == 401
            assert (await unsigned.get(url + "x")).status_code == 401

            for header, expected, content in (
                ("bytes=0-3", f"bytes 0-3/{len(data)}", b"HEAD"),
                ("bytes=-4", f"bytes 6-9/{len(data)}", b"TAIL"),
                ("bytes=6-", f"bytes 6-9/{len(data)}", b"TAIL"),
            ):
                response = await unsigned.get(url, headers={"Range": header})
                assert response.status_code == 206 and response.content == content
                assert response.headers["content-range"] == expected
                assert response.headers["content-type"] == "video/mp4"
                assert response.headers["content-disposition"].startswith("inline;")
                assert response.headers["cache-control"] == "no-store"
            head = await unsigned.head(url, headers={"Range": "bytes=0-3"})
            assert head.status_code == 200 and head.content == b""
            assert head.headers["content-length"] == str(len(data))
            assert head.headers["etag"] == f'"{body["expected_revision"]}"'
            invalid = await unsigned.get(url, headers={"Range": f"bytes={len(data)}-"})
            assert invalid.status_code == 416 and invalid.headers["content-range"] == f"bytes */{len(data)}"
            conditional = await unsigned.get(url, headers={"Range": "bytes=0-3", "If-Range": '"other-revision"'})
            assert conditional.status_code == 200 and conditional.content == data
            assert (
                await unsigned.get(url, headers={"Range": "bytes=0-3", "If-Range": head.headers["etag"]})
            ).status_code == 206

            media.write_bytes(data + b" changed")
            assert (await unsigned.head(url)).status_code == 409
            assert (await api.post(issue, json={**body, "disposition": "inline"})).status_code == 409
            assert (await api.post(capture, json=body)).status_code == 409
            with media.open("wb") as file:
                file.truncate(11 * 1024 * 1024)
            large_body, _ = await request_url(media)
            assert (await api.post(capture, json=large_body)).status_code == 413

            html_body, document = await request_url(html)
            detached = await unsigned.get(document)
            assert detached.status_code == 200 and detached.content == html.read_bytes()
            assert detached.headers["content-disposition"].startswith("attachment;")
            assert detached.headers["content-type"] == "application/octet-stream"
            assert "sandbox" in detached.headers["content-security-policy"]
            first = await api.put("/api/host/files/text", json={**html_body, "text": "updated"})
            assert first.status_code == 200, first.text
            assert (await api.put("/api/host/files/text", json={**html_body, "text": "stale"})).status_code == 409
            updated = await api.post(capture, json={**html_body, "expected_revision": first.json()["revision"]})
            assert updated.status_code == 200, updated.text
            assert "updated" in updated.json()["prompt_text"]

        for method, status in (("GET", 404), ("HEAD", 405)):
            assert (
                await api.request(method, "/api/host/files/content", params={"path": str(media)})
            ).status_code == status
        uploaded = await api.put("/api/host/files/content", params={"path": str(media)}, content=data)
        assert uploaded.status_code == 409  # existing destination requires its revision
        target = media.with_name("uploaded.bin")
        uploaded = await api.put("/api/host/files/content", params={"path": str(target)}, content=data)
        assert uploaded.status_code == 200, uploaded.text
        transferred = await api.post(
            issue,
            json={"path": str(target), "expected_revision": uploaded.json()["revision"], "disposition": "attachment"},
        )
        assert transferred.status_code == 200, transferred.text
        assert (await api.get(transferred.json()["url"])).content == data
        listing = await api.get("/api/host/files", params={"path": str(target.parent), "limit": 1})
        assert listing.status_code == 200, listing.text
        page = listing.json()
        following = await api.get(
            "/api/host/files",
            params={
                "path": str(target.parent),
                "limit": 1,
                "offset": page["next_offset"],
                "revision": page["directory"]["revision"],
            },
        )
        assert following.status_code == 200 and following.json()["entries"] != page["entries"]
        moved = await api.post(
            "/api/host/files/move",
            json={
                "path": str(target),
                "destination": str(target.with_name("moved.bin")),
                "expected_revision": uploaded.json()["revision"],
            },
        )
        assert moved.status_code == 200, moved.text
        deleted = await api.post(
            "/api/host/files/delete", json={"path": moved.json()["path"], "expected_revision": moved.json()["revision"]}
        )
        assert deleted.status_code == 200 and deleted.json()["removed_entries"] == 1


@pytest.mark.usefixtures("migrated_databases")
async def test_transfer_listener_closes_open_file_on_real_client_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.host_files import FileStream
    from anyio import Event, fail_after, sleep_forever

    from .protocol_test_support import listener

    path = tmp_path / "clip.mp4"
    path.write_bytes(b"a" * (FILE_CHUNK_BYTES + 1))
    reading_next, closed = Event(), Event()
    read = HarnessUiApp.read_host_file_stream
    close = FileStream.close
    interrupted: FileStream | None = None

    async def gated_read(self, opened: FileStream, offset: int, count: int) -> bytes:
        nonlocal interrupted
        if offset:
            interrupted = opened
            reading_next.set()
            await sleep_forever()
        return await read(self, opened, offset, count)

    async def observe_close(self: FileStream) -> None:
        await close(self)
        if self is interrupted:
            closed.set()

    monkeypatch.setattr(HarnessUiApp, "read_host_file_stream", gated_read)
    monkeypatch.setattr(FileStream, "close", observe_close)
    async with listener(tmp_path) as (origin, _):
        async with httpx.AsyncClient(
            base_url=origin, headers={"Authorization": "Bearer test-only-key"}, trust_env=False
        ) as api:
            info = await api.get("/api/host/files/info", params={"path": str(path)})
            assert info.status_code == 200, info.text
            access = await api.post(
                "/api/host/files/transfers",
                json={
                    "path": str(path),
                    "expected_revision": info.json()["entry"]["revision"],
                    "disposition": "inline",
                },
            )
            assert access.status_code == 200, access.text
        endpoint = urlsplit(origin)
        assert endpoint.hostname is not None and endpoint.port is not None
        with fail_after(10):
            reader, writer = await asyncio.open_connection(endpoint.hostname, endpoint.port)
            try:
                writer.write(f"GET {access.json()['url']} HTTP/1.1\r\nHost: {endpoint.netloc}\r\n\r\n".encode("ascii"))
                await writer.drain()
                headers = await reader.readuntil(b"\r\n\r\n")
                assert headers.startswith(b"HTTP/1.1 200 ")
                assert await reader.readexactly(FILE_CHUNK_BYTES) == b"a" * FILE_CHUNK_BYTES
                await reading_next.wait()
                # Send FIN while the response is still incomplete. Closing a socket
                # with unread response bytes can cause an abortive reset on Windows.
                writer.write_eof()
                assert await reader.read() == b""
                await closed.wait()
            finally:
                writer.close()
                await writer.wait_closed()
        assert isinstance(interrupted, FileStream) and interrupted.stream.closed

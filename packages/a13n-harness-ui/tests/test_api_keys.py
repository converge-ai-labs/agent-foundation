from __future__ import annotations

import os
from pathlib import Path

import anyio
import pytest
from a13n_harness_ui.configuration import ApiKeyAuthentication
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput, ApiKeyStore
from a13n_harness_ui.model_accounts.auth import HostAuthDocument
from pydantic import SecretStr, ValidationError

pytestmark = pytest.mark.anyio


async def test_api_keys_are_private_atomic_and_reference_only(tmp_path: Path) -> None:
    store = ApiKeyStore(tmp_path / "host" / "auth.json")
    assert await store.list() == ()
    async with anyio.create_task_group() as group:
        for ref in ("key-first", "key-second"):
            group.start_soon(store.put, ApiKeyInput(credential_ref=ref, key=SecretStr("secret-" + ref)))
    assert [value.credential_ref for value in await store.list()] == ["key-first", "key-second"]
    assert "secret-" not in repr(await store.list())
    assert await store.load("key-first") == "secret-key-first"
    await store.put(ApiKeyInput(credential_ref="key-first", key=SecretStr("replacement")))
    assert await store.load("key-first") == "replacement"
    await store.delete("key-first")
    assert await store.load("key-first") is None
    assert await store.load("key-second") == "secret-key-second"
    if os.name != "nt":
        assert store.path.stat().st_mode & 0o777 == 0o600
        assert store.path.parent.stat().st_mode & 0o777 == 0o700


async def test_monitoring_auth_read_is_cancellable_single_flight_and_independent(tmp_path, monkeypatch):
    import threading

    store = ApiKeyStore(tmp_path / "auth.json")
    started = anyio.Event()
    release = threading.Event()
    finished = threading.Event()
    original = store.document._read

    def stalled():
        anyio.from_thread.run_sync(started.set)
        release.wait()
        finished.set()
        return original()

    monkeypatch.setattr(store.document, "_read", stalled)
    try:
        with anyio.fail_after(2):
            async with anyio.create_task_group() as group:

                async def observe():
                    await store.load("key-test", observation=True)

                group.start_soon(observe)
                await started.wait()
                group.cancel_scope.cancel()
        # The read outlives cancellation, but later polls never start another.
        monkeypatch.setattr(store.document, "_read", original)
        for _ in range(10):
            with pytest.raises(HarnessUiError) as error:
                await store.load("key-test", observation=True)
            assert error.value.code == "auth_observation_pending"
        assert not finished.is_set()
        assert await store.load("key-test") is None
    finally:
        release.set()
        await anyio.to_thread.run_sync(finished.wait)


@pytest.mark.parametrize("windows", [False, True])
@pytest.mark.parametrize("observation", [False, True])
async def test_auth_read_coordinates_with_windows_publication(tmp_path, monkeypatch, windows, observation):
    from a13n_harness_ui.model_accounts import auth
    from filelock import FileLock

    monkeypatch.setattr(auth, "_WINDOWS", windows)
    document = HostAuthDocument(tmp_path / "missing" / "auth.json")
    assert await document.read(observation=observation) == {"version": 1, "keys": {}}
    assert not document.path.parent.exists()
    await document.update(lambda value: value.update(extension={"retained": True}))

    def immediate_lock(path, **kwargs):
        return FileLock(path, **{**kwargs, "timeout": 0})

    monkeypatch.setattr(auth, "FileLock", immediate_lock)
    with FileLock(str(document.path) + ".lock", timeout=0):
        if windows:
            with pytest.raises(HarnessUiError) as caught:
                await document.read(observation=observation)
            assert caught.value.code == "api_key_store_unavailable"
        else:
            assert (await document.read(observation=observation))["extension"] == {"retained": True}
    assert (await document.read(observation=observation))["extension"] == {"retained": True}


async def test_api_key_invalid_store_is_not_overwritten(tmp_path: Path) -> None:
    store = ApiKeyStore(tmp_path / "auth.json")
    original = '{"version":2,"keys":{"key-test":"private-material"}}'
    store.path.write_text(original)
    with pytest.raises(HarnessUiError) as caught:
        await store.put(ApiKeyInput(credential_ref="key-test", key=SecretStr("new-key")))
    assert "private-material" not in str(caught.value)
    assert store.path.read_text() == original


async def test_api_key_authentication_has_one_source() -> None:
    assert ApiKeyAuthentication(kind="api_key", env="OPENAI_API_KEY").credential_ref is None
    assert ApiKeyAuthentication(kind="api_key", credential_ref="key-openai").env is None
    for values in ({}, {"env": "OPENAI_API_KEY", "credential_ref": "key-openai"}):
        with pytest.raises(ValidationError):
            ApiKeyAuthentication(kind="api_key", **values)


async def test_api_key_store_rejects_oversized_publication_without_poisoning_reads(tmp_path: Path) -> None:
    import json

    store = ApiKeyStore(tmp_path / "auth.json")
    original = json.dumps({"version": 1, "keys": {f"key-{i}": "x" * 32768 for i in range(63)}})
    store.path.write_text(original)
    with pytest.raises(HarnessUiError):
        await store.put(ApiKeyInput(credential_ref="key-overflow", key=SecretStr("y" * 32768)))
    assert store.path.read_text() == original
    assert len(await store.list()) == 63
    await store.delete("key-0")
    assert len(await store.list()) == 62


@pytest.mark.parametrize("keys", [[], {"key-test": {"token": "private-material"}}])
async def test_api_key_malformed_known_fields_raise_safe_errors_without_overwrite(tmp_path, keys):
    import json

    store = ApiKeyStore(tmp_path / "auth.json")
    original = json.dumps({"version": 1, "keys": keys})
    store.path.write_text(original)
    for operation in (store.list, lambda: store.load("key-test")):
        with pytest.raises(HarnessUiError) as caught:
            await operation()
        assert "private-material" not in str(caught.value)
    assert store.path.read_text() == original


@pytest.mark.xdist_group("harness-ui-posix-zygote")
async def test_api_keys_and_oauth_updates_are_serialized_across_processes(tmp_path: Path, posix_zygote) -> None:
    import json
    import sys

    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"version": 1, "keys": {}, "extension": {"retained": True}}))
    script = """
import sys
from pathlib import Path
import anyio
from pydantic import SecretStr
from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput, ApiKeyStore
from a13n_harness_ui.model_accounts.chatgpt import ChatGPTAccountStore

async def main():
    path, role = Path(sys.argv[1]), sys.argv[2]
    path.with_name("ready-" + role).touch()
    with anyio.fail_after(20):
        while not path.with_name("start").exists():
            await anyio.sleep(0.002)
    for index in range(6):
        if role == "oauth":
            await ChatGPTAccountStore(path).begin(f"attempt-{index}", "http://127.0.0.1:1456/auth/callback")
        else:
            await ApiKeyStore(path).put(ApiKeyInput(
                credential_ref=f"key-{role}-{index}", key=SecretStr("synthetic-key")))

try:
    anyio.run(main)
except Exception as error:
    # Production errors deliberately hide credential-bearing exception messages.
    # Retain syscall codes and frame locations for this synthetic concurrency test.
    import traceback
    while error is not None:
        print(type(error).__name__, file=sys.stderr)
        if isinstance(error, OSError):
            print("errno", error.errno, "winerror", getattr(error, "winerror", None), file=sys.stderr)
        for frame in traceback.extract_tb(error.__traceback__):
            print(frame.filename, frame.lineno, frame.name, file=sys.stderr)
        error = error.__cause__ or error.__context__
    raise SystemExit(1)
"""
    finished = set()

    async def write(role: str) -> None:
        if posix_zygote is not None:
            result = await posix_zygote.async_run(script, argv=["-c", str(path), role], timeout=30)
        else:
            result = await anyio.run_process([sys.executable, "-c", script, str(path), role], check=False)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        finished.add(role)

    roles = ("first", "second", "oauth")
    with anyio.fail_after(30):
        async with anyio.create_task_group() as tasks:
            for role in roles:
                tasks.start_soon(write, role)
            while not all((tmp_path / ("ready-" + role)).exists() for role in roles):
                await anyio.sleep(0.002)
            (tmp_path / "start").touch()
            # Production readers must see a complete document during publication.
            # Windows readers share the writer's lock; POSIX readers remain lock-free.
            reader = HostAuthDocument(path)
            while len(finished) < len(roles):
                document = await reader.read()
                assert document["extension"] == {"retained": True}
                await anyio.sleep(0.002)
    store = ApiKeyStore(path)
    assert {key.credential_ref for key in await store.list()} == {
        f"key-{role}-{index}" for role in roles[:2] for index in range(6)
    }
    document = json.loads(path.read_text())
    assert document["openai_chatgpt"]["attempt_id"] == "attempt-5"
    assert document["openai_chatgpt"]["pending"]["redirect_uri"] == "http://127.0.0.1:1456/auth/callback"
    assert document["extension"] == {"retained": True}

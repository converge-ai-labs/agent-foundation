"""SDK process ownership and native resource filtering without provider credentials."""

import asyncio
import base64
import json
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace as Row
from urllib.parse import urlsplit
from uuid import UUID

import pytest
from a13n_service.providers.secret_stores import _sdk_process, _sdk_worker
from a13n_service.providers.secret_stores._sdk_proxy import bitwarden_proxy
from a13n_service.providers.secret_stores.bitwarden import BitwardenConfig, BitwardenSM, BitwardenToken
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector, SecretStoreError
from a13n_service.providers.secret_stores.onepassword import OnePasswordConfig
from a13n_service.providers.secret_stores.onepassword_sdk import OnePasswordSDK, OnePasswordServiceAccount
from pydantic import ValidationError

pytestmark = pytest.mark.anyio

_CONTEXT = BackendContext("sstore_test", 1, None, ())
_ORG = UUID("00000000-0000-0000-0000-000000000000")
_PROJECT = UUID("10000000-0000-0000-0000-000000000000")
_ITEM = UUID("20000000-0000-0000-0000-000000000000")
_VAULT = "a" * 26
_OP_ITEM = "b" * 26


def _op_token(payload: str) -> str:
    return "ops_" + base64.b64encode(payload.encode()).decode().rstrip("=")


_OP_TOKEN = _op_token('{"signInAddress":"account-name.1password.com"}')


def _bitwarden_input(item_id: UUID | None = _ITEM) -> dict:
    return {
        "backend": "bitwarden_sm",
        "token": "fixture-token",
        "organization_id": str(_ORG),
        "project_id": str(_PROJECT),
        "item_id": str(item_id) if item_id is not None else None,
        "api_url": "https://api.bitwarden.com",
        "identity_url": "https://identity.bitwarden.com",
    }


def test_bitwarden_validates_project_org_item_and_never_persists_token(monkeypatch):
    import bitwarden_sdk

    secret = Row(id=_ITEM, organization_id=_ORG, project_id=_PROJECT, value="selected")
    project = Row(id=_PROJECT, organization_id=_ORG)
    calls = []

    def login(token, state):
        calls.append((token, state))
        return Row(data=Row(authenticated=True))

    def client(settings):
        assert settings.api_url == "https://api.bitwarden.com"
        return Row(
            auth=lambda: Row(login_access_token=login),
            secrets=lambda: Row(get=lambda _: Row(data=secret)),
            projects=lambda: Row(get=lambda _: Row(data=project)),
        )

    monkeypatch.setattr(bitwarden_sdk, "BitwardenClient", client)
    assert _sdk_worker.run(json.dumps(_bitwarden_input()).encode()) == {"value": "selected"}
    assert _sdk_worker.run(json.dumps(_bitwarden_input(None)).encode()) == {"value": None}
    assert calls == [("fixture-token", None)] * 2
    secret.project_id = None
    assert _sdk_worker.run(json.dumps(_bitwarden_input()).encode()) == {"error": "secret_not_found"}
    secret.project_id, secret.organization_id = _PROJECT, _ITEM
    assert _sdk_worker.run(json.dumps(_bitwarden_input()).encode()) == {"error": "secret_not_found"}
    secret.organization_id, secret.id = _ORG, _PROJECT
    assert _sdk_worker.run(json.dumps(_bitwarden_input()).encode()) == {"error": "secret_not_found"}
    project.organization_id = _ITEM
    assert _sdk_worker.run(json.dumps(_bitwarden_input(None)).encode()) == {"error": "secret_access_denied"}


def test_onepassword_sdk_reads_item_with_immutable_ids_and_refuses_otp(monkeypatch):
    import onepassword

    item = Row(
        id=_OP_ITEM,
        vault_id=_VAULT,
        fields=[
            Row(id="password", title="Password", section_id="s", field_type=Row(value="Concealed"), value="selected"),
            Row(id="otp", title="OTP", section_id="s", field_type=Row(value="Totp"), value="seed"),
        ],
        sections=[Row(id="s", title="Section")],
    )
    calls = []

    async def get(vault, item_id):
        calls.append((vault, item_id))
        return item

    async def get_overview(vault):
        return Row(id=vault)

    async def authenticate(**kwargs):
        assert kwargs["auth"] == _OP_TOKEN
        return Row(items=Row(get=get), vaults=Row(get_overview=get_overview))

    monkeypatch.setattr(onepassword.Client, "authenticate", authenticate)
    data = {
        "backend": "onepassword_sdk",
        "token": _OP_TOKEN,
        "vault_id": _VAULT,
        "item_id": _OP_ITEM,
        "field": "Section.password",
    }

    def run(**changes):
        return _sdk_worker.run(json.dumps({**data, **changes}).encode())

    assert run() == {"value": "selected"}
    assert calls == [(_VAULT, _OP_ITEM)]
    assert run(item_id=None, field=None) == {"value": None}
    assert run(field="s.otp") == {"error": "secret_format_invalid"}
    assert run(item_id="mutable item title") == {"error": "secret_format_invalid"}
    item.vault_id = _OP_ITEM
    assert run() == {"error": "secret_not_found"}


@pytest.mark.parametrize("region", ["com", "ca", "eu"])
@pytest.mark.parametrize(
    "address", ["account-name.1password.{}", "https://account-name.1password.{}", "https://account-name.1password.{}/"]
)
def test_onepassword_accepts_cloud_service_account_credential(region, address):
    token = _op_token(json.dumps({"signInAddress": address.format(region)}))
    assert OnePasswordServiceAccount(mode="token", token=token).token.get_secret_value() == token


_OP_STANDARD = _op_token('{"signInAddress":"https://account.1password.com/","name":"xx\u083e\u083f"}')


def test_onepassword_accepts_standard_unpadded_base64():
    assert "+" in _OP_STANDARD and "/" in _OP_STANDARD
    assert OnePasswordServiceAccount(mode="token", token=_OP_STANDARD).token.get_secret_value() == _OP_STANDARD


@pytest.mark.parametrize(
    "token",
    [
        "ops_malformed",
        _OP_STANDARD.replace("+", "-"),
        _OP_STANDARD.replace("/", "_"),
        _OP_STANDARD + "=",
        _op_token("{}"),
        _op_token('{"signInAddress":"storage.example.test"}'),
        _op_token('{"signInAddress":"account.1password.com.example.test"}'),
        _op_token('{"signInAddress":"account.1password.com:443"}'),
        _op_token('{"signInAddress":"http://account.1password.com"}'),
        _op_token('{"signInAddress":"https://account.1password.com/path"}'),
        _op_token('{"signInAddress":"https://account.1password.com/?query=x"}'),
        _op_token('{"signInAddress":"https://account.1password.com/#fragment"}'),
        _op_token('{"signInAddress":"https://user@account.1password.com/"}'),
        _op_token('{"signInAddress":"https://outside.example.test/"}'),
        _op_token('{"signInAddress":"account.1password.com","SIGNINADDRESS":"account.1password.ca"}'),
    ],
)
def test_onepassword_rejects_credentials_without_one_cloud_address(token):
    with pytest.raises(ValidationError):
        OnePasswordServiceAccount(mode="token", token=token)
    request = {"backend": "onepassword_sdk", "token": token, "vault_id": _VAULT}
    assert _sdk_worker.run(json.dumps(request).encode()) == {"error": "secret_format_invalid"}


def test_sdk_config_requires_exact_native_boundaries():
    bitwarden = BitwardenSM()
    config = BitwardenConfig(
        organization_id=_ORG,
        project_id=_PROJECT,
        api_url="https://example.test/api",
        identity_url="https://identity.example.test/identity",
    )
    token = BitwardenToken(mode="token", token="placeholder")
    with pytest.raises(SecretStoreError, match="secret_store_endpoint_denied"):
        bitwarden.open_backend(config, token, replace(_CONTEXT, allowed_origins=("https://example.test",)))
    context = replace(_CONTEXT, allowed_origins=("https://example.test", "https://identity.example.test"))
    bitwarden.open_backend(config, token, context)
    profile = replace(_CONTEXT, profile_scope=str(_PROJECT))
    bitwarden.open_backend(config.model_copy(update={"project_id": None}), token, profile)
    with pytest.raises(ValidationError):
        BitwardenConfig(organization_id=_ORG, project_id=_PROJECT, api_url="https://example.test/api")
    with pytest.raises(ValidationError):
        BitwardenConfig(
            organization_id=_ORG,
            project_id=_PROJECT,
            api_url="http://localhost/api",
            identity_url="https://example.test/identity",
        )
    with pytest.raises(SecretStoreError, match="secret_format_invalid"):
        bitwarden.validate_selector(SecretSelector(key=_ITEM.hex))
    with pytest.raises(SecretStoreError, match="secret_format_invalid"):
        bitwarden.profile_scope("{workspace_id}", {}, None)
    with pytest.raises(ValidationError):
        OnePasswordConfig(vault_id="mutable-vault-name")
    with pytest.raises(SecretStoreError, match="secret_format_invalid"):
        OnePasswordSDK().validate_selector(SecretSelector(key="mutable-item-name", field="password"))


async def test_loopback_proxy_refuses_wrong_targets_and_tears_down_immediately():
    allowed = ("https://api.example.test", "https://identity.example.test")
    async with bitwarden_proxy(_CONTEXT, allowed) as url:
        port = urlsplit(url).port
        for line in (
            "GET https://api.example.test/ HTTP/1.1",
            "CONNECT outsider.example.test:443 HTTP/1.1",
            "CONNECT api.example.test:444 HTTP/1.1",
            "CONNECT 169.254.169.254:443 HTTP/1.1",
        ):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                writer.write(f"{line}\r\n\r\n".encode())
                await writer.drain()
                assert await reader.readline() == b"HTTP/1.1 403 Forbidden\r\n"
            finally:
                writer.close()
                await writer.wait_closed()
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)


@pytest.mark.parametrize(("configured", "expected"), [(True, b"200"), (False, b"403")])
async def test_profile_can_tunnel_only_its_configured_private_origin(configured, expected):
    async def close(_reader, writer):
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_server(close, "127.0.0.1", 0) as server:
        upstream = server.sockets[0].getsockname()[1]
        origins = (f"https://127.0.0.1:{upstream}", "https://identity.example.test")
        profile = replace(_CONTEXT, profile_scope=str(_PROJECT))
        async with bitwarden_proxy(profile, origins, configured=configured) as url:
            reader, writer = await asyncio.open_connection("127.0.0.1", urlsplit(url).port)
            try:
                writer.write(f"CONNECT 127.0.0.1:{upstream} HTTP/1.1\r\n\r\n".encode())
                await writer.drain()
                assert (await reader.readline()).split()[1] == expected
            finally:
                writer.close()
                await writer.wait_closed()


async def test_probe_backlog_cannot_block_runtime_resolution(monkeypatch):
    probes_running = 0
    probes_queued = asyncio.Event()
    release = asyncio.Event()

    async def run(payload, _proxy):
        nonlocal probes_running
        if json.loads(payload)["item_id"] is not None:
            return b'{"value":"live"}'
        probes_running += 1
        await release.wait()
        return b'{"value":null}'

    async def probe(last):
        if last:
            probes_queued.set()
        return await _sdk_process.run_worker(_CONTEXT, {"item_id": None})

    monkeypatch.setattr(_sdk_process, "_run", run)
    probes = [asyncio.create_task(probe(last)) for last in (False, False, True)]
    try:
        await probes_queued.wait()
        assert await _sdk_process.run_worker(_CONTEXT, {"item_id": str(_ITEM)}) == "live"
        assert probes_running == 2
    finally:
        release.set()
        await asyncio.gather(*probes)


@pytest.mark.parametrize("cancel", [False, True])
async def test_subprocess_timeout_or_cancellation_hard_kills_and_reaps(cancel, tmp_path, monkeypatch):
    (tmp_path / "fake_wait.py").write_text("import time\ntime.sleep(120)\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_sdk_process, "_WORKER", "fake_wait")
    monkeypatch.setenv("UNRELATED_PARENT_CREDENTIAL", "do-not-inherit")
    real_spawn = asyncio.create_subprocess_exec
    launched = asyncio.Event()
    processes = []

    async def launch(*args, **kwargs):
        assert args == (sys.executable, "-m", "fake_wait")
        assert "UNRELATED_PARENT_CREDENTIAL" not in kwargs["env"]
        assert "private-stdin-only" not in repr(kwargs)
        process = await real_spawn(*args, **kwargs)
        processes.append(process)
        launched.set()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    context = replace(_CONTEXT, operation_seconds=10.0 if cancel else 1.0)
    pending = asyncio.create_task(_sdk_process.run_worker(context, {"token": "private-stdin-only"}))
    await asyncio.wait_for(launched.wait(), 2)
    if cancel:
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    else:
        with pytest.raises(SecretStoreError, match=r"^secret_store_timeout$"):
            await pending
    assert len(processes) == 1 and processes[0].returncode not in {None, 0}


@pytest.mark.parametrize("fd", [1, 2])
async def test_worker_caps_stdout_and_stderr_without_returning_raw_data(fd, tmp_path, monkeypatch):
    (tmp_path / "fake_oversized.py").write_text(f"import os\nos.write({fd}, b'private' * 50000)\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_sdk_process, "_WORKER", "fake_oversized")
    with pytest.raises(SecretStoreError, match=r"^secret_format_invalid$"):
        await _sdk_process.run_worker(_CONTEXT, {})


def test_service_help_does_not_import_native_secret_libraries():
    code = """
import sys
from a13n_service.cli import main
try:
    main(['--help'])
except SystemExit as e:
    assert e.code == 0
assert not any(x == 'bitwarden_sdk' or x.startswith('onepassword') for x in sys.modules)
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert "Usage:" in result.stdout

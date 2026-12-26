"""Vault wire behavior and strict destination/selector boundaries."""

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
from a13n_harness.providers.http_transport import EnvironmentProxyClient
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector, SecretStoreError
from a13n_service.providers.secret_stores.vault_kv2 import VaultConfig, VaultCredential, VaultKV2, _read_token
from a13n_service.settings import Secrets
from pydantic import ValidationError

pytestmark = pytest.mark.anyio


@pytest.fixture
def vault_http(monkeypatch):
    from a13n_service.providers.secret_stores import vault_kv2

    mock = SimpleNamespace(
        value="test-token", status=200, deletion_time="", destroyed=False, requests=[], before_read=None
    )

    async def request(req):
        mock.requests.append(req)
        if req.url.path.endswith("/login"):
            return httpx2.Response(200, json={"auth": {"client_token": "lease-token", "lease_duration": 90}})
        if req.url.path == "/v1/auth/token/lookup-self":
            return httpx2.Response(200, json={"data": {}})
        if mock.before_read is not None:
            await mock.before_read()
        if mock.status != 200:
            return httpx2.Response(mock.status, json={"errors": ["opaque upstream secret-bearing body"]})
        return httpx2.Response(
            200,
            json={
                "data": {
                    "data": {"token": mock.value},
                    "metadata": {"destroyed": mock.destroyed, "deletion_time": mock.deletion_time},
                }
            },
        )

    @asynccontextmanager
    async def open_http(policy, *, timeout, max_bytes, origin, direct_only):
        assert max_bytes == 256 * 1024 and direct_only
        assert policy.validate_syntax(origin)[0] == origin
        mock.timeout = timeout
        async with EnvironmentProxyClient(
            httpx2.MockTransport(request), follow_redirects=False, trust_env=False
        ) as client:
            yield client

    monkeypatch.setattr(vault_kv2, "open_http", open_http)
    return mock


def backend(
    definition=None, *, version=1, profile=None, cred=None, url="https://vault.example", namespace=None, origins=()
):
    definition = definition or VaultKV2()
    return definition.open_backend(
        VaultConfig(url=url, mount="kv/app", namespace=namespace, key_prefix="shared"),
        VaultCredential.model_validate(cred or {"mode": "token", "token": "fixture-only"}),
        BackendContext("store", version, profile, origins),
    )


async def test_vault_token_scope_and_probe(vault_http):
    vault = backend(profile="workspaces/ws_fixture", namespace="org/team")
    selector = SecretSelector(key="github/app", field="token", version=3)
    assert (await vault.resolve(selector)).get_secret_value() == vault_http.value
    request = vault_http.requests[-1]
    assert request.url.path == "/v1/kv/app/data/shared/workspaces/ws_fixture/github/app"
    assert request.url.params["version"] == "3"
    assert request.headers["x-vault-token"] == "fixture-only"
    assert request.headers["x-vault-namespace"] == "org/team"
    await vault.probe()
    assert vault_http.requests[-1].url.path == "/v1/auth/token/lookup-self"


async def test_approle_reuses_token_only_for_current_version_and_invalidates_on_denial(vault_http):
    definition = VaultKV2()
    cred = {"mode": "approle", "role_id": "fixture-role", "secret_id": "fixture-access"}
    one = backend(definition, cred=cred)
    selector = SecretSelector(key="item", field="token")
    await one.resolve(selector)
    await one.resolve(selector)
    version_two = backend(definition, version=2, cred=cred)
    await version_two.resolve(selector)
    vault_http.status = 403
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        await version_two.resolve(selector)
    vault_http.status = 200
    await version_two.resolve(selector)
    logins = [r for r in vault_http.requests if r.url.path.endswith("/login")]
    assert len(logins) == 3 and json.loads(logins[0].content) == {
        "role_id": "fixture-role",
        "secret_id": "fixture-access",
    }
    assert [r.headers.get("x-vault-token") for r in vault_http.requests if r.method == "GET"] == ["lease-token"] * 5


async def test_kubernetes_requires_operator_profile_and_caches_login_until_denial(vault_http, tmp_path):
    path = tmp_path / "jwt"
    path.write_text("placeholder.jwt.token\n")
    cred = {"mode": "kubernetes", "role": "fixture-role", "token_file": str(path)}
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        backend(cred=cred)
    assert not vault_http.requests
    vault = backend(cred=cred, profile="workspaces/ws_fixture")
    selector = SecretSelector(key="item", field="token")
    await vault.resolve(selector)
    path.write_text("rotated.jwt.token\n")
    await vault.resolve(selector)
    vault_http.status = 403
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        await vault.resolve(selector)
    vault_http.status = 200
    await vault.resolve(selector)
    logins = [req for req in vault_http.requests if req.url.path == "/v1/auth/kubernetes/login"]
    assert [json.loads(request.content) for request in logins] == [
        {"jwt": "placeholder.jwt.token", "role": "fixture-role"},
        {"jwt": "rotated.jwt.token", "role": "fixture-role"},
    ]


def test_kubernetes_token_reader_rejects_special_files():
    with pytest.raises(ValueError, match="regular file"):
        _read_token(Path(os.devnull))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"destroyed": True}, "secret_not_found"),
        ({"deletion_time": "2026-12-25T00:00:00Z"}, "secret_not_found"),
        ({"status": 404}, "secret_not_found"),
        ({"status": 302}, "secret_store_endpoint_denied"),
        ({"status": 503}, "secret_store_unavailable"),
        ({"value": 123}, "secret_format_invalid"),
    ],
)
async def test_vault_errors_classify_without_returning_body(vault_http, change, expected):
    vars(vault_http).update(change)
    with pytest.raises(SecretStoreError, match=expected) as observed:
        await backend().resolve(SecretSelector(key="item", field="token"))
    assert str(observed.value) == expected
    assert observed.value.retryable is (expected == "secret_store_unavailable")


async def test_vault_refuses_missing_field_and_private_network(vault_http, monkeypatch):
    with pytest.raises(SecretStoreError, match="secret_field_missing"):
        await backend().resolve(SecretSelector(key="item", field="other"))
    monkeypatch.undo()
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    with pytest.raises(SecretStoreError, match="secret_store_endpoint_denied"):
        await backend(url="https://127.0.0.1:1").probe()
    with pytest.raises(SecretStoreError, match="secret_store_endpoint_denied"):
        backend(url="http://127.0.0.1:1")
    allowed = backend(url="http://127.0.0.1:1", origins=("http://127.0.0.1:1",))
    # The real transport reaches the admitted loopback; an unopened socket is a transport failure, not a policy denial.
    with pytest.raises(SecretStoreError, match="secret_store_unavailable"):
        await allowed.probe()

    profile = backend(url="http://127.0.0.1:1", profile="workspaces/ws_fixture")
    with pytest.raises(SecretStoreError, match="secret_store_unavailable"):
        await profile.probe()
    metadata = backend(url="https://169.254.169.254", profile="workspaces/ws_fixture")
    with pytest.raises(SecretStoreError, match="secret_store_endpoint_denied"):
        await metadata.probe()


@pytest.mark.parametrize(
    "value", ["a\x00b", "a\\b", " leading", "trail ", "/root", "key/", "a//b", "a/../b", ".", "a/%2eb"]
)
def test_selector_rejects_ambiguous_paths(value):
    with pytest.raises(ValidationError):
        SecretSelector(key=value)


@pytest.mark.parametrize(
    "value",
    [
        "https://a.example/path",
        "http://private.example",
        "https://a.example#",
        "https://name@a.example",
        "https://a.example:0",
    ],
)
def test_operator_origin_requires_exact_https_or_loopback(value):
    with pytest.raises(ValidationError):
        Secrets(allowed_origins=(value,))
    assert Secrets(allowed_origins=("https://VAULT.Example:443/", "http://[::1]:8200")).allowed_origins == (
        "https://vault.example",
        "http://[::1]:8200",
    )

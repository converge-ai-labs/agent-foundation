"""Wire-level tests for distribution-owned HTTPS secret adapters."""

import base64
import json
import logging
import os
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import httpx2
import pytest
from a13n_harness.providers.http_transport import EnvironmentProxyClient
from a13n_service.distribution import OSS
from a13n_service.providers.secret_stores import _http
from a13n_service.providers.secret_stores._identity import _read
from a13n_service.providers.secret_stores.aws import AwsConfig, AwsCredential, AwsSecretsManager, AwsSSM, _signer
from a13n_service.providers.secret_stores.azure import AzureConfig, AzureCredential, AzureKeyVault
from a13n_service.providers.secret_stores.definition import (
    BackendContext,
    SecretSelector,
    SecretStoreError,
    SecretStoreRegistry,
)
from a13n_service.providers.secret_stores.doppler import Doppler, DopplerConfig, DopplerCredential
from a13n_service.providers.secret_stores.gcp import GcpConfig, GcpCredential, GcpSecretManager
from a13n_service.providers.secret_stores.infisical import Infisical, InfisicalConfig, InfisicalCredential
from a13n_service.providers.secret_stores.onepassword import (
    OnePasswordConnect,
    OnePasswordConnectConfig,
    OnePasswordToken,
)
from a13n_service.resources.secret_stores.backends import SecretStores
from a13n_service.settings import Secrets

pytestmark = pytest.mark.anyio

_CONTEXT = BackendContext("sstore_test", 1, None, ("https://connect.example",), "org_1", "ws_1")
_NATIVE_ID = "12345678-1234-1234-1234-123456789abc"
_VAULT = "a" * 26
_ITEM = "b" * 26
_TOKEN = {"mode": "token", "token": "example-test-token"}
_AWS_KEY = {"mode": "static", "access_key_id": "test", "secret_access_key": "test-secret"}


@pytest.fixture
def wire(monkeypatch):
    calls, replies = [], []

    async def send_private(self, request):
        assert self.follow_redirects is False
        assert self.trust_env is False
        calls.append(request)
        status, doc, headers = replies.pop(0)
        data = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        return httpx2.Response(status, stream=httpx2.ByteStream(data), headers=headers)

    monkeypatch.setattr(EnvironmentProxyClient, "send_private", send_private)
    return calls, replies


def test_distribution_registers_all_secret_store_adapters():
    stores = SecretStores(SecretStoreRegistry.from_factories(OSS.secret_stores), Secrets())
    assert {item.type for item in stores.types("ws_" + "0" * 20)} == {
        "vault_kv2",
        "aws_secrets_manager",
        "aws_ssm",
        "gcp_secret_manager",
        "azure_key_vault",
        "onepassword_connect",
        "infisical",
        "doppler",
        "bitwarden_sm",
        "onepassword_sdk",
    }


@pytest.mark.parametrize("definition", [AwsSecretsManager, AwsSSM])
async def test_aws_signed_read_probe_version_and_safe_missing(wire, definition):
    calls, replies = wire
    adapter = definition()
    backend = adapter.open_backend(
        AwsConfig(region="us-east-1", key_prefix="team"), AwsCredential.model_validate(_AWS_KEY), _CONTEXT
    )
    sm = definition is AwsSecretsManager
    version = "a" * 32 if sm else 4
    response = '{"token":"test-value"}'
    replies.extend(
        [
            (200, {"SecretString": response} if sm else {"Parameter": {"Value": response}}, {}),
            (200, {}, {}),
            (
                400,
                {
                    "message": "private upstream detail",
                    "__type": "aws#" + ("ResourceNotFoundException" if sm else "ParameterNotFound"),
                },
                {},
            ),
        ]
    )
    selector = SecretSelector(key="app", field="token", version=version)
    assert (await backend.resolve(selector)).get_secret_value() == "test-value"
    first = calls[0]
    if sm:
        assert first.headers["x-amz-target"] == "secretsmanager.GetSecretValue"
        assert json.loads(first.content) == {"SecretId": "team/app", "VersionId": version}
    else:
        assert first.headers["x-amz-target"] == "AmazonSSM.GetParameter"
        assert json.loads(first.content) == {"Name": "/team/app:4", "WithDecryption": True}
    assert first.headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=test/")
    assert "test-secret" not in str(first.headers)
    await backend.probe()
    assert calls[1].headers["x-amz-target"].endswith("ListSecrets" if sm else "DescribeParameters")
    with pytest.raises(SecretStoreError, match=r"^secret_not_found$"):
        await backend.resolve(selector)
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        product = "secretsmanager" if sm else "ssm"
        await backend.resolve(SecretSelector(key=f"arn:aws:{product}:us-east-1:000000000001:secret:outside"))
    assert len(calls) == 3


def test_aws_signing_does_not_log_session_token_at_debug(caplog):
    token = "fixture-only-aws-session-token"
    request = httpx2.Request("POST", "https://secretsmanager.us-east-1.amazonaws.com/", content=b"{}")
    with caplog.at_level(logging.DEBUG, logger="botocore.auth"):
        _signer("secretsmanager", "us-east-1", ("fixture-key", "fixture-secret", token))(request)
    assert request.headers["X-Amz-Security-Token"] == token
    assert all(token not in record.getMessage() for record in caplog.records)


def test_projected_token_reader_requires_regular_file():
    with pytest.raises(ValueError, match="projected token file"):
        _read(Path(os.devnull))


async def test_aws_assume_role_signs_sts_with_bound_external_id(wire):
    calls, replies = wire
    replies.extend(
        [
            (
                200,
                b"<Response><Credentials><AccessKeyId>delegated</AccessKeyId><SecretAccessKey>local</SecretAccessKey>"
                b"<SessionToken>session</SessionToken><Expiration>2100-01-01T00:00:00Z</Expiration></Credentials></Response>",
                {},
            ),
            (200, {"SecretString": "ok"}, {}),
        ]
    )
    backend = AwsSecretsManager().open_backend(
        AwsConfig(region="us-east-1"),
        AwsCredential.model_validate(
            {
                "mode": "assume_role",
                "role_arn": "arn:aws:iam::123456789012:role/tenant",
                "source": _AWS_KEY,
            }
        ),
        _CONTEXT,
    )
    await backend.resolve(SecretSelector(key="credential"))
    assert calls[0].url.host == "sts.us-east-1.amazonaws.com"
    assert b"ExternalId=a13n%3Aorg_1%3Aws_1" in calls[0].content
    assert calls[1].headers["x-amz-security-token"] == "session"


@pytest.mark.parametrize(
    "error,headers",
    [
        ({"__type": "com.amazonaws.service#ExpiredTokenException"}, {}),
        ({}, {"x-amzn-errortype": "ExpiredTokenException:client"}),
    ],
)
async def test_aws_reacquires_sts_credentials_after_http_400_expiration(wire, error, headers):
    calls, replies = wire

    def sts(session):
        return (
            200,
            (
                f"<Response><Credentials><AccessKeyId>delegated</AccessKeyId><SecretAccessKey>local</SecretAccessKey>"
                f"<SessionToken>{session}</SessionToken><Expiration>2100-01-01T00:00:00Z</Expiration></Credentials></Response>"
            ).encode(),
            {},
        )

    replies.extend(
        [
            sts("first"),
            (200, {"SecretString": "ok"}, {}),
            (400, error, headers),
            sts("new"),
            (200, {"SecretString": "ok"}, {}),
        ]
    )
    backend = AwsSecretsManager().open_backend(
        AwsConfig(region="us-east-1"),
        AwsCredential.model_validate(
            {"mode": "assume_role", "role_arn": "arn:aws:iam::123456789012:role/tenant", "source": _AWS_KEY}
        ),
        _CONTEXT,
    )
    key = SecretSelector(key="credential")
    assert (await backend.resolve(key)).get_secret_value() == "ok"
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        await backend.resolve(key)
    assert (await backend.resolve(key)).get_secret_value() == "ok"
    assert [request.url.host for request in calls] == [
        "sts.us-east-1.amazonaws.com",
        "secretsmanager.us-east-1.amazonaws.com",
        "secretsmanager.us-east-1.amazonaws.com",
        "sts.us-east-1.amazonaws.com",
        "secretsmanager.us-east-1.amazonaws.com",
    ]
    assert calls[2].headers["x-amz-security-token"] == "first"
    assert calls[-1].headers["x-amz-security-token"] == "new"


@pytest.mark.parametrize("suffix", [".", ".."])
async def test_aws_ecs_dot_segments_are_denied_before_http(wire, monkeypatch, suffix):
    calls, _ = wire
    monkeypatch.delenv("AWS_WEB_IDENTITY_TOKEN_FILE", raising=False)
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", f"/v2/credentials/{suffix}")
    backend = AwsSecretsManager().open_backend(
        AwsConfig(region="us-east-1"),
        AwsCredential.model_validate({"mode": "ambient"}),
        replace(_CONTEXT, profile_scope="workspace"),
    )
    with pytest.raises(SecretStoreError, match="secret_store_endpoint_denied"):
        await backend.resolve(SecretSelector(key="credential"))
    assert calls == []


@pytest.mark.parametrize(
    "definition, config, credential",
    [
        (AwsSecretsManager(), AwsConfig(region="us-east-1"), AwsCredential.model_validate({"mode": "ambient"})),
        (GcpSecretManager(), GcpConfig(project="secret-project"), GcpCredential.model_validate({"mode": "ambient"})),
        (AzureKeyVault(), AzureConfig(vault="example"), AzureCredential.model_validate({"mode": "ambient"})),
    ],
)
def test_ambient_modes_reject_tenant_rows(definition, config, credential):
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        definition.open_backend(config, credential, _CONTEXT)


@pytest.mark.parametrize(
    "profile_type, config, bindings",
    [
        ("gcp_secret_manager", {"project": "example"}, {"a": "team", "b": "team-west"}),
        ("azure_key_vault", {"vault": "example"}, {"a": "PROD", "b": "prod"}),
        ("azure_key_vault", {"vault": "example"}, {"a": "external_name"}),
        ("gcp_secret_manager", {"project": "example"}, {"a": "outside/path"}),
    ],
)
def test_flat_profile_scope_rejects_collisions_and_native_invalid_names(profile_type, config, bindings):
    settings = Secrets.model_validate(
        {
            "profiles": {
                "shared": {
                    "type": profile_type,
                    "config": config,
                    "credential": {"mode": "ambient"},
                    "workspace_bindings": bindings,
                }
            }
        }
    )
    with pytest.raises(ValueError, match="Invalid secret store profile: shared"):
        SecretStores(SecretStoreRegistry.from_factories(OSS.secret_stores), settings)


@pytest.mark.parametrize(
    "profile_type, config, credential, scope",
    [
        (
            "infisical",
            {"project_id": _NATIVE_ID, "environment": "dev"},
            _TOKEN,
            {"workspace_bindings": {"a": "valid", "b": "not.valid"}},
        ),
        (
            "infisical",
            {"project_id": _NATIVE_ID, "environment": "dev"},
            _TOKEN,
            {"key_prefix_template": "not.valid/{workspace_id}"},
        ),
        (
            "aws_secrets_manager",
            {"region": "us-east-1"},
            _AWS_KEY,
            {"workspace_bindings": {"a": "valid", "b": "not:valid"}},
        ),
        ("aws_secrets_manager", {"region": "us-east-1"}, _AWS_KEY, {"key_prefix_template": "not:valid/{workspace_id}"}),
        ("aws_ssm", {"region": "us-east-1"}, _AWS_KEY, {"workspace_bindings": {"a": "valid", "b": "Aws"}}),
        ("aws_ssm", {"region": "us-east-1"}, _AWS_KEY, {"key_prefix_template": "ssm/{workspace_id}"}),
    ],
)
def test_path_profile_validates_each_native_binding_and_rendered_template(profile_type, config, credential, scope):
    settings = Secrets.model_validate(
        {"profiles": {"shared": {"type": profile_type, "config": config, "credential": credential, **scope}}}
    )
    with pytest.raises(ValueError, match="Invalid secret store profile: shared"):
        SecretStores(SecretStoreRegistry.from_factories(OSS.secret_stores), settings)


@pytest.mark.parametrize("version", ["stable", "LATEST", "0", "01"])
async def test_gcp_rejects_unsupported_versions_before_http(wire, version):
    calls, _ = wire
    backend = GcpSecretManager().open_backend(
        GcpConfig(project="test-project"),
        GcpCredential.model_validate({"mode": "ambient"}),
        replace(_CONTEXT, profile_scope="workspace"),
    )
    with pytest.raises(SecretStoreError, match="secret_format_invalid"):
        await backend.resolve(SecretSelector(key="credential", version=version))
    assert calls == []


async def test_gcp_access_base64_token_reuse_and_invalidation(wire, monkeypatch):
    import a13n_service.providers.secret_stores.gcp as module

    calls, replies = wire
    monkeypatch.setattr(module, "_assertion", lambda _: "test-assertion")
    payload = base64.b64encode(b'{"token":"selected"}').decode()
    replies.extend(
        [
            (200, {"access_token": "first", "expires_in": 600}, {}),
            (200, {"payload": {"data": payload}}, {}),
            (403, {}, {}),
            (200, {"access_token": "replacement", "expires_in": 60}, {}),
            (200, {"payload": {"data": payload}}, {}),
        ]
    )
    backend = GcpSecretManager().open_backend(
        GcpConfig(project="test-project", key_prefix="team"),
        GcpCredential.model_validate(
            {
                "mode": "service_account",
                "service_account": {
                    "type": "service_account",
                    "client_email": "app@test-project.iam.gserviceaccount.com",
                    "private_key": "unused",
                },
            }
        ),
        _CONTEXT,
    )
    key = SecretSelector(key="APP", field="token", version=2)
    assert (await backend.resolve(key)).get_secret_value() == "selected"
    assert calls[0].url.host == "oauth2.googleapis.com"
    assert calls[1].url.path.endswith("/secrets/team-APP/versions/2:access")
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        await backend.resolve(key)
    assert (await backend.resolve(key)).get_secret_value() == "selected"
    assert calls[-1].headers["authorization"] == "Bearer replacement"


async def test_azure_version_token_and_disabled_secret(wire):
    calls, replies = wire
    replies.extend(
        [
            (200, {"access_token": "token", "expires_in": 120}, {}),
            (200, {"value": "test-value", "attributes": {"enabled": True}}, {}),
            (200, {"value": "must not be returned", "attributes": {"enabled": False}}, {}),
            (403, {"error": {"code": "Forbidden", "innererror": {"code": "SecretDisabled"}}}, {}),
            (403, {"error": {"code": "Forbidden", "innererror": {"code": "ForbiddenByRbac"}}}, {}),
            (200, {"access_token": "refreshed", "expires_in": 120}, {}),
            (403, b"not a JSON response", {}),
            (200, {"access_token": "refreshed-again", "expires_in": 120}, {}),
            (403, b"x" * (256 * 1024 + 1), {}),
        ]
    )
    definition = AzureKeyVault()
    workspace = "ws_" + "a" * 20
    scope = definition.profile_scope("tenant-{workspace_id}", {}, workspace)
    backend = definition.open_backend(
        AzureConfig(vault="My-Vault", key_prefix="project"),
        AzureCredential.model_validate(
            {"mode": "client_credentials", "tenant_id": _NATIVE_ID, "client_id": _NATIVE_ID, "client_secret": "test"}
        ),
        replace(_CONTEXT, profile_scope=scope),
    )
    key = SecretSelector(key="user", version="b" * 32)
    assert (await backend.resolve(key)).get_secret_value() == "test-value"
    assert calls[1].url.host == "my-vault.vault.azure.net"
    assert calls[1].url.path == "/secrets/project-tenant-ws-" + "a" * 20 + "-user/" + "b" * 32
    assert calls[1].url.params["api-version"] == "7.4"
    for expected in ("secret_not_found", "secret_not_found", *("secret_access_denied",) * 3):
        with pytest.raises(SecretStoreError, match=expected):
            await backend.resolve(key)
    assert [call.url.host for call in calls].count("login.microsoftonline.com") == 3


@pytest.mark.parametrize(
    "status, payload, expected",
    [
        (302, {}, "secret_store_endpoint_denied"),
        (200, "over-limit", "secret_format_invalid"),
        (404, {}, "secret_not_found"),
        (429, {}, "secret_store_unavailable"),
    ],
)
async def test_fixed_http_bounds_and_sanitizes_provider_errors(wire, status, payload, expected):
    calls, replies = wire
    doc = b"x" * (256 * 1024 + 1) if payload == "over-limit" else payload
    replies.append((status, doc, {"location": "http://169.254.169.254/"}))
    backend = Doppler().open_backend(
        DopplerConfig(project="proj", config="dev"), DopplerCredential.model_validate(_TOKEN), _CONTEXT
    )
    with pytest.raises(SecretStoreError, match=f"^{expected}$"):
        await backend.resolve(SecretSelector(key="APP_KEY"))
    assert len(calls) == 1


@pytest.mark.parametrize("visibility", ["masked", "restricted"])
async def test_doppler_raw_value_and_container_binding(wire, visibility):
    calls, replies = wire
    replies.extend(
        [
            (200, {}, {}),
            (
                200,
                {"name": "ACCESS", "rawVisibility": visibility, "value": {"raw": "${other}", "computed": "outside"}},
                {},
            ),
            (200, {"name": "ACCESS", "rawVisibility": visibility, "value": {"raw": None, "computed": "outside"}}, {}),
        ]
    )
    adapter = Doppler()
    scope = adapter.profile_scope(None, {"workspace": "dev_workspace"}, "workspace")
    backend = adapter.open_backend(
        DopplerConfig(project="test"), DopplerCredential.model_validate(_TOKEN), replace(_CONTEXT, profile_scope=scope)
    )
    await backend.probe()
    assert (await backend.resolve(SecretSelector(key="ACCESS"))).get_secret_value() == "${other}"
    assert calls[-1].url.params["config"] == "dev_workspace"
    assert calls[-1].url.params["project"] == "test"
    with pytest.raises(SecretStoreError, match="secret_access_denied"):
        await backend.resolve(SecretSelector(key="ACCESS"))


@pytest.mark.parametrize("mode", ["token", "universal_auth"])
async def test_infisical_disables_imports_checks_identity_and_never_probes_values(wire, mode):
    calls, replies = wire
    if mode == "universal_auth":
        replies.append((200, {"accessToken": "temporary", "expiresIn": 60}, {}))
    returned = {
        "workspace": _NATIVE_ID,
        "environment": "dev",
        "secretPath": "/maintainer",
        "secretKey": "API_KEY",
        "type": "shared",
        "secretValueHidden": False,
        "secretValue": "literal",
    }
    replies.extend(
        [
            (200, {"secret": returned}, {}),
            (200, {"secrets": []}, {}),
            (200, {"secret": {**returned, "secretPath": "/other"}}, {}),
        ]
    )
    definition = Infisical()
    creds = _TOKEN if mode == "token" else {"mode": mode, "client_id": _NATIVE_ID, "client_secret": "secret"}
    backend = definition.open_backend(
        InfisicalConfig(project_id=UUID(_NATIVE_ID), environment="dev", secret_path="/maintainer"),
        InfisicalCredential.model_validate(creds),
        _CONTEXT,
    )
    selector = SecretSelector(key="API_KEY")
    assert (await backend.resolve(selector)).get_secret_value() == "literal"
    await backend.probe()
    assert calls[-1].url.params["viewSecretValue"] == "false"
    assert calls[-1].url.params["includeImports"] == "false"
    assert calls[-2].url.params["expandSecretReferences"] == "false"
    with pytest.raises(SecretStoreError, match="secret_not_found"):
        await backend.resolve(selector)


@pytest.mark.parametrize("explicit_url", [False, True])
async def test_infisical_profile_trusts_only_an_explicit_url(wire, monkeypatch, explicit_url):
    _, replies = wire
    replies.extend([(200, {"accessToken": "temporary", "expiresIn": 60}, {}), (200, {"secrets": []}, {})])
    open_http = _http.open_http
    access = []

    def capture(policy, **kwargs):
        access.append(policy.effective_private_network_access)
        return open_http(policy, **kwargs)

    monkeypatch.setattr(_http, "open_http", capture)
    settings = {"url": "https://app.infisical.com"} if explicit_url else {}
    backend = Infisical().open_backend(
        InfisicalConfig(project_id=UUID(_NATIVE_ID), environment="dev", **settings),
        InfisicalCredential.model_validate(
            {"mode": "universal_auth", "client_id": _NATIVE_ID, "client_secret": "test"}
        ),
        replace(_CONTEXT, profile_scope="workspace"),
    )
    await backend.probe()
    assert access == ["allow_local" if explicit_url else "deny"] * 2


async def test_connect_fields_and_cross_vault_rejection(wire):
    calls, replies = wire
    body = {
        "id": _ITEM,
        "vault": {"id": _VAULT},
        "fields": [
            {"id": "secret", "label": "example", "value": "first", "type": "CONCEALED", "section": {"id": "s"}},
            {"id": "secret", "label": "example", "value": "second", "type": "TOTP"},
        ],
        "sections": [{"id": "s", "label": "section"}],
    }
    replies.extend([(200, body, {})] * 4 + [(200, {**body, "vault": {"id": "z" * 26}}, {})])
    backend = OnePasswordConnect().open_backend(
        OnePasswordConnectConfig(url="https://connect.example", vault_id=_VAULT),
        OnePasswordToken.model_validate(_TOKEN),
        _CONTEXT,
    )
    assert (await backend.resolve(SecretSelector(key=_ITEM, field="section.example"))).get_secret_value() == "first"
    assert calls[0].url.path == f"/v1/vaults/{_VAULT}/items/{_ITEM}"
    for field, error in [
        ("secret", "secret_format_invalid"),
        ("missing", "secret_field_missing"),
        ("example", "secret_format_invalid"),
        ("secret", "secret_not_found"),
    ]:
        with pytest.raises(SecretStoreError, match=error):
            await backend.resolve(SecretSelector(key=_ITEM, field=field))


@pytest.mark.parametrize(
    "definition, cfg, auth",
    [
        (
            AwsSecretsManager(),
            AwsConfig(region="us-east-1", endpoint_url="http://127.0.0.1:8200"),
            AwsCredential.model_validate(_AWS_KEY),
        ),
        (
            Infisical(),
            InfisicalConfig(url="http://127.0.0.1:8200", project_id=UUID(_NATIVE_ID), environment="dev"),
            InfisicalCredential.model_validate(_TOKEN),
        ),
        (
            OnePasswordConnect(),
            OnePasswordConnectConfig(url="http://127.0.0.1:8200", vault_id=_VAULT),
            OnePasswordToken.model_validate(_TOKEN),
        ),
    ],
)
async def test_configurable_origins_trusted_only_by_profile_or_shared_allowlist(definition, cfg, auth, wire):
    with pytest.raises(SecretStoreError, match="secret_store_endpoint_denied"):
        definition.open_backend(cfg, auth, _CONTEXT)

    calls, replies = wire
    replies.append((503, {}, {}))
    context = replace(_CONTEXT, profile_scope="profile")
    if isinstance(cfg, OnePasswordConnectConfig):
        context = replace(context, profile_scope=cfg.vault_id)
        cfg = cfg.model_copy(update={"vault_id": None})
    with pytest.raises(SecretStoreError, match="secret_store_unavailable"):
        await definition.open_backend(cfg, auth, context).probe()
    assert len(calls) == 1 and calls[0].url.host == "127.0.0.1"

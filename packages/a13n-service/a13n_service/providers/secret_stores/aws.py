"""AWS Secrets Manager and Parameter Store using bounded, origin-pinned SigV4 requests."""

import json
import logging
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlencode
from xml.etree import ElementTree

import httpx2
from pydantic import Field, RootModel, SecretStr

from a13n_service.providers.secret_stores._http import (
    LoginCache,
    Model,
    Origin,
    Stateless,
    Token,
    allow_custom,
    bearer,
    check,
    error_object,
    object_field,
    object_json,
    request,
    select_value,
)
from a13n_service.providers.secret_stores._identity import Metadata, metadata, read_token_file
from a13n_service.providers.secret_stores.definition import BackendContext, SecretPath, SecretSelector, SecretStoreError

_REGION = r"^[a-z]{2}(-[a-z0-9]+){1,3}-[1-9][0-9]?$"
_ROLE = r"^arn:aws(-cn|-us-gov)?:iam::[0-9]{12}:role/[A-Za-z0-9+=,.@_/-]{1,512}$"
_SM_NAME = re.compile(r"[A-Za-z0-9/_+=.@-]{1,512}")
_SSM_NAME = re.compile(r"[A-Za-z0-9/_.-]{1,1011}")
_VERSION = re.compile(r"[A-Za-z0-9_.-]+")
_AWS_ARN = re.compile(r"arn:aws(?:-cn|-us-gov)?:(?:secretsmanager|ssm):[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9/_+=.@:-]+")
_AWS_ERRORS = frozenset({400, 404})
_MISSING = {"ParameterNotFound", "ParameterVersionNotFound", "ResourceNotFoundException"}
_RETRY = {"RequestLimitExceeded", "Throttling", "ThrottlingException", "TooManyRequestsException"}
_AUTH_REFUSAL = {
    "AccessDeniedException",
    "ExpiredToken",
    "ExpiredTokenException",
    "IncompleteSignatureException",
    "InvalidSignatureException",
    "UnrecognizedClientException",
}


class AwsConfig(Model):
    region: str = Field(pattern=_REGION)
    endpoint_url: Origin | None = None
    key_prefix: SecretPath | None = None


class AwsKey(Model):
    mode: Literal["static"]
    access_key_id: Token
    secret_access_key: Token
    session_token: Token | None = None


class AwsAssumeRole(Model):
    mode: Literal["assume_role"]
    role_arn: str = Field(pattern=_ROLE)
    source: AwsKey | None = None


class AwsAmbient(Model):
    mode: Literal["ambient"]


class AwsCredential(RootModel[Annotated[AwsKey | AwsAssumeRole | AwsAmbient, Field(discriminator="mode")]]):
    pass


type Keys = tuple[str, str, str | None]


def _origin(service: str, region: str) -> str:
    return f"https://{service}.{region}.amazonaws.com" + (".cn" if region.startswith("cn-") else "")


def _static(auth: AwsKey) -> Keys:
    return (
        auth.access_key_id.get_secret_value(),
        auth.secret_access_key.get_secret_value(),
        auth.session_token.get_secret_value() if auth.session_token is not None else None,
    )


def _safe_auth_log(record: logging.LogRecord) -> bool:
    # SigV4 debug records include the canonical request, which can contain a session token.
    return record.levelno > logging.DEBUG


def _signer(service: str, region: str, keys: Keys) -> Callable[[httpx2.Request], None]:
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials

    logging.getLogger("botocore.auth").addFilter(_safe_auth_log)

    def sign(outbound: httpx2.Request) -> None:
        signed = AWSRequest(
            method=outbound.method,
            url=str(outbound.url),
            data=outbound.content,
            headers={
                key: outbound.headers[key]
                for key in ("host", "content-type", "x-amz-target")
                if key in outbound.headers
            },
        )
        SigV4Auth(Credentials(*keys), service, region).add_auth(signed)
        outbound.headers.update(signed.headers.items())

    return sign


def _expires(value: str) -> float:
    try:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is not None:
            return (instant - datetime.now(UTC)).total_seconds()
    except ValueError:
        pass
    raise SecretStoreError("secret_format_invalid")


async def _sts(context: BackendContext, region: str, data: dict[str, str], keys: Keys | None) -> tuple[Keys, float]:
    payload = urlencode({"Version": "2011-06-15", **data}).encode()
    response = await request(
        context,
        _origin("sts", region),
        "POST",
        "/",
        content=payload,
        headers={"content-type": "application/x-www-form-urlencoded"},
        sign=_signer("sts", region, keys) if keys is not None else None,
        read_statuses=_AWS_ERRORS,
    )
    _check_aws(response, _aws_error_code(response))
    try:
        root = ElementTree.fromstring(response.content)
    except ElementTree.ParseError:
        raise SecretStoreError("secret_format_invalid") from None
    credentials = root.find(".//{*}Credentials")
    if credentials is None:
        raise SecretStoreError("secret_format_invalid")
    return (
        (
            bearer(credentials.findtext("{*}AccessKeyId")),
            bearer(credentials.findtext("{*}SecretAccessKey")),
            bearer(credentials.findtext("{*}SessionToken")),
        ),
        _expires(bearer(credentials.findtext("{*}Expiration"))),
    )


async def _ambient(context: BackendContext, region: str) -> tuple[Keys, float]:
    if context.profile_scope is None:
        raise SecretStoreError("secret_access_denied")
    if token_file := os.getenv("AWS_WEB_IDENTITY_TOKEN_FILE"):
        role = os.getenv("AWS_ROLE_ARN", "")
        if not re.fullmatch(_ROLE, role):
            raise SecretStoreError("secret_access_denied")
        token = await read_token_file(token_file)
        return await _sts(
            context,
            region,
            {
                "Action": "AssumeRoleWithWebIdentity",
                "RoleArn": role,
                "RoleSessionName": "a13n-secret-store",
                "WebIdentityToken": token,
            },
            None,
        )
    if relative := os.getenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"):
        body = await metadata(context, Metadata.AWS_ECS, relative)
    elif full := os.getenv("AWS_CONTAINER_CREDENTIALS_FULL_URI"):
        endpoints = {
            "http://169.254.170.23/v1/credentials": Metadata.AWS_EKS,
            "http://[fd00:ec2::23]/v1/credentials": Metadata.AWS_EKS_IPV6,
        }
        if (endpoint := endpoints.get(full)) is None:
            raise SecretStoreError("secret_store_endpoint_denied")
        if path := os.getenv("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE"):
            token = await read_token_file(path)
        else:
            token = bearer(os.getenv("AWS_CONTAINER_AUTHORIZATION_TOKEN"))
        body = await metadata(context, endpoint, "/v1/credentials", headers={"Authorization": token})
    else:
        raise SecretStoreError("secret_access_denied")
    return (
        (bearer(body.get("AccessKeyId")), bearer(body.get("SecretAccessKey")), bearer(body.get("Token"))),
        _expires(bearer(body.get("Expiration"))),
    )


async def _credentials(
    context: BackendContext, config: AwsConfig, auth: AwsAssumeRole | AwsAmbient
) -> tuple[Keys, float]:
    if isinstance(auth, AwsAmbient):
        return await _ambient(context, config.region)
    source = _static(auth.source) if auth.source is not None else (await _ambient(context, config.region))[0]
    if not context.organization_id or not context.workspace_id:
        raise SecretStoreError("secret_access_denied")
    return await _sts(
        context,
        config.region,
        {
            "Action": "AssumeRole",
            "RoleArn": auth.role_arn,
            "RoleSessionName": "a13n-secret-store",
            "ExternalId": f"a13n:{context.organization_id}:{context.workspace_id}",
        },
        source,
    )


def _aws_error_code(response: httpx2.Response) -> str:
    if response.status_code not in _AWS_ERRORS:
        return ""
    if code := response.headers.get("x-amzn-errortype", "").partition(":")[0]:
        return code.rpartition("#")[2]
    body = error_object(response)
    value = body.get("__type", body.get("code"))
    return value.rpartition("#")[2] if isinstance(value, str) else ""


def _check_aws(response: httpx2.Response, code: str, *, lookup: bool = False) -> None:
    if lookup and (code in _MISSING or (not code and response.status_code == 404)):
        raise SecretStoreError("secret_not_found")
    if code in _RETRY:
        raise SecretStoreError("secret_store_unavailable", retryable=True)
    check(response)


def _ssm_reserved(name: str) -> bool:
    return name.lower().startswith(("aws/", "ssm/"))


class _AwsDefinition:
    configuration_model = AwsConfig
    credential_model = AwsCredential
    requires_field = False
    product: Literal["secretsmanager", "ssm"]

    def __init__(self) -> None:
        self.cache: LoginCache[Keys] = LoginCache()

    def validate_configuration(self, config: AwsConfig, credential: AwsCredential, context: BackendContext) -> None:
        allow_custom(config.endpoint_url, context)
        uses_identity = isinstance(credential.root, AwsAmbient) or (
            isinstance(credential.root, AwsAssumeRole) and credential.root.source is None
        )
        if uses_identity and (context.profile_scope is None or config.endpoint_url is not None):
            raise SecretStoreError("secret_access_denied")
        prefix = "/".join(part for part in (config.key_prefix, context.profile_scope) if part is not None)
        if prefix and not self.name_pattern.fullmatch(f"{prefix}/x"):
            raise SecretStoreError("secret_format_invalid")
        if prefix and self.product == "ssm" and _ssm_reserved(f"{prefix}/x"):
            raise SecretStoreError("secret_access_denied")

    @property
    def name_pattern(self) -> re.Pattern[str]:
        return _SSM_NAME if self.product == "ssm" else _SM_NAME

    def validate_selector(self, selector: SecretSelector) -> None:
        if not self.name_pattern.fullmatch(selector.key) and not _AWS_ARN.fullmatch(selector.key):
            raise SecretStoreError("secret_format_invalid")
        if selector.version is not None:
            version = str(selector.version)
            if not _VERSION.fullmatch(version) or (self.product == "secretsmanager" and not 32 <= len(version) <= 64):
                raise SecretStoreError("secret_format_invalid")

    def open_backend(self, config: AwsConfig, credential: AwsCredential, context: BackendContext) -> "AwsBackend":
        self.validate_configuration(config, credential, context)
        return AwsBackend(self, config, credential.root, context)


class AwsSecretsManager(_AwsDefinition):
    type = "aws_secrets_manager"
    product = "secretsmanager"


class AwsSSM(_AwsDefinition):
    type = "aws_ssm"
    product = "ssm"


class AwsBackend(Stateless):
    def __init__(
        self,
        definition: _AwsDefinition,
        config: AwsConfig,
        auth: AwsKey | AwsAssumeRole | AwsAmbient,
        context: BackendContext,
    ):
        self.definition, self.config, self.auth, self.context = definition, config, auth, context

    @property
    def prefix(self) -> str:
        return "/".join(part for part in (self.config.key_prefix, self.context.profile_scope) if part is not None)

    def _name(self, key: str) -> str:
        prefix = self.prefix
        product = self.definition.product
        if key.startswith("arn:"):
            if prefix or not _AWS_ARN.fullmatch(key) or key.split(":")[2] != product:
                raise SecretStoreError("secret_access_denied")
            return key
        name = f"{prefix}/{key}" if prefix else key
        if not self.definition.name_pattern.fullmatch(name):
            raise SecretStoreError("secret_format_invalid")
        if product == "ssm" and "/" in name:
            if _ssm_reserved(name):
                raise SecretStoreError("secret_access_denied")
            return f"/{name}"
        return name

    async def _call(self, operation: str, payload: dict[str, Any], *, lookup: bool = False) -> dict[str, Any]:
        if isinstance(self.auth, AwsKey):
            keys = _static(self.auth)
        else:
            auth = self.auth
            keys = await self.definition.cache.get(self.context, lambda: _credentials(self.context, self.config, auth))
        product, region = self.definition.product, self.config.region
        target = "AmazonSSM" if product == "ssm" else "secretsmanager"
        response = await request(
            self.context,
            self.config.endpoint_url or _origin(product, region),
            "POST",
            "/",
            headers={"content-type": "application/x-amz-json-1.1", "x-amz-target": f"{target}.{operation}"},
            content=json.dumps(payload, separators=(",", ":")).encode(),
            sign=_signer(product, region, keys),
            read_statuses=_AWS_ERRORS,
            configured=self.config.endpoint_url is not None,
        )
        code = _aws_error_code(response)
        if response.status_code in {401, 403} or (response.status_code == 400 and code in _AUTH_REFUSAL):
            self.definition.cache.invalidate(self.context, keys)
        _check_aws(response, code, lookup=lookup)
        return object_json(response.content)

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        name = self._name(selector.key)
        version = str(selector.version) if selector.version is not None else None
        if self.definition.product == "ssm":
            if version is not None:
                name = f"{name}:{version}"
            body = await self._call("GetParameter", {"Name": name, "WithDecryption": True}, lookup=True)
            value = object_field(body.get("Parameter")).get("Value")
        else:
            payload = {"SecretId": name}
            if version is not None:
                payload["VersionId"] = version
            value = (await self._call("GetSecretValue", payload, lookup=True)).get("SecretString")
        return select_value(value, selector.field)

    async def probe(self) -> None:
        if self.definition.product == "ssm":
            payload: dict[str, Any] = {"MaxResults": 1}
            if self.prefix:
                payload["ParameterFilters"] = [{"Key": "Name", "Option": "BeginsWith", "Values": [f"/{self.prefix}/"]}]
            await self._call("DescribeParameters", payload)
        else:
            payload = {"MaxResults": 1}
            if self.prefix:
                payload["Filters"] = [{"Key": "name", "Values": [f"{self.prefix}/"]}]
            await self._call("ListSecrets", payload)

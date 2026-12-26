"""Private child process entry point. The native SDKs are loaded only in this module's operations."""

import asyncio
import json
import os
import sys
from importlib.metadata import version
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, TypeAdapter, ValidationError

from a13n_service.providers.secret_stores._http import MAX_BYTES, Model, Token
from a13n_service.providers.secret_stores.definition import SecretPath, SecretStoreError
from a13n_service.providers.secret_stores.onepassword import (
    CloudServiceAccountToken,
    ItemField,
    ItemID,
    extract_field,
    field_parts,
)


class BitwardenRequest(Model):
    backend: Literal["bitwarden_sm"]
    token: Token
    api_url: str
    identity_url: str
    organization_id: UUID
    project_id: UUID
    item_id: UUID | None = None


class OnePasswordRequest(Model):
    backend: Literal["onepassword_sdk"]
    token: CloudServiceAccountToken
    vault_id: ItemID
    item_id: ItemID | None = None
    field: SecretPath | None = None


_REQUEST = TypeAdapter(Annotated[BitwardenRequest | OnePasswordRequest, Field(discriminator="backend")])


def _bitwarden(request: BitwardenRequest) -> str | None:
    from bitwarden_sdk import BitwardenClient, ClientSettings

    client = BitwardenClient(ClientSettings(api_url=request.api_url, identity_url=request.identity_url))
    login = client.auth().login_access_token(request.token.get_secret_value(), None)
    if login.data is None or not login.data.authenticated:
        raise SecretStoreError("secret_access_denied")
    if request.item_id is None:
        project = client.projects().get(str(request.project_id)).data
        if project is None or (project.id, project.organization_id) != (request.project_id, request.organization_id):
            raise SecretStoreError("secret_access_denied")
        return None
    secret = client.secrets().get(str(request.item_id)).data
    if secret is None or (secret.id, secret.organization_id, secret.project_id) != (
        request.item_id,
        request.organization_id,
        request.project_id,
    ):
        raise SecretStoreError("secret_not_found")
    return secret.value


async def _onepassword(request: OnePasswordRequest) -> str | None:
    from onepassword import Client
    from onepassword.errors import AuthExpiredException, RateLimitExceededException

    try:
        client = await Client.authenticate(
            auth=request.token.get_secret_value(),
            integration_name="a13n-service",
            integration_version=version("a13n-service"),
        )
        if request.item_id is None:
            if (await client.vaults.get_overview(request.vault_id)).id != request.vault_id:
                raise SecretStoreError("secret_access_denied")
            return None
        item = await client.items.get(request.vault_id, request.item_id)
    except AuthExpiredException:
        raise SecretStoreError("secret_access_denied") from None
    except RateLimitExceededException:
        raise SecretStoreError("secret_store_unavailable", retryable=True) from None
    if item.vault_id != request.vault_id or item.id != request.item_id:
        raise SecretStoreError("secret_not_found")
    return extract_field(
        request.field,
        [
            ItemField(
                item_field.id,
                item_field.title,
                item_field.section_id,
                item_field.field_type.value,
                item_field.value,
            )
            for item_field in item.fields
        ],
        {section.id: section.title for section in item.sections},
    )


def run(data: bytes) -> dict[str, str | None]:
    if len(data) > MAX_BYTES:
        return {"error": "secret_format_invalid"}
    try:
        request = _REQUEST.validate_json(data)
        if isinstance(request, BitwardenRequest):
            value = _bitwarden(request)
        else:
            if request.item_id is not None:
                field_parts(request.field)
            value = asyncio.run(_onepassword(request))
        if value is not None and not isinstance(value, str):
            return {"error": "secret_format_invalid"}
        return {"value": value}
    except ValidationError:
        return {"error": "secret_format_invalid"}
    except SecretStoreError as error:
        return {"error": error.code}
    except Exception:
        # SDK exceptions can contain credentials or full upstream responses; never forward or log them.
        return {"error": "secret_store_unavailable"}


def main() -> None:
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as protocol, open(os.devnull, "wb") as discard:
        os.dup2(discard.fileno(), sys.stdout.fileno())
        os.dup2(discard.fileno(), sys.stderr.fileno())
        response = json.dumps(
            run(sys.stdin.buffer.read(MAX_BYTES + 1)), ensure_ascii=True, separators=(",", ":")
        ).encode()
        if len(response) > MAX_BYTES:
            response = b'{"error":"secret_format_invalid"}'
        protocol.write(response)


if __name__ == "__main__":
    main()

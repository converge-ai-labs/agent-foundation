"""1Password cloud service accounts via a one-shot native SDK worker."""

from pydantic import SecretStr

from a13n_service.providers.secret_stores._http import Stateless, text_field
from a13n_service.providers.secret_stores._scope import scope_container
from a13n_service.providers.secret_stores._sdk_process import run_worker
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector
from a13n_service.providers.secret_stores.onepassword import (
    CloudServiceAccountToken,
    OnePasswordConfig,
    OnePasswordDefinition,
    OnePasswordToken,
)


class OnePasswordServiceAccount(OnePasswordToken):
    token: CloudServiceAccountToken


class OnePasswordSDK(OnePasswordDefinition):
    type = "onepassword_sdk"
    configuration_model = OnePasswordConfig
    credential_model = OnePasswordServiceAccount

    def validate_configuration(
        self, config: OnePasswordConfig, credential: OnePasswordServiceAccount, context: BackendContext
    ) -> None:
        scope_container(config.vault_id, context)

    def open_backend(
        self, config: OnePasswordConfig, credential: OnePasswordServiceAccount, context: BackendContext
    ) -> "OnePasswordBackend":
        return OnePasswordBackend(scope_container(config.vault_id, context), credential, context, self)


class OnePasswordBackend(Stateless):
    def __init__(
        self, vault: str, credential: OnePasswordServiceAccount, context: BackendContext, definition: OnePasswordSDK
    ):
        self.vault, self.credential, self.context, self.definition = vault, credential, context, definition

    async def _call(self, selector: SecretSelector | None) -> str | None:
        return await run_worker(
            self.context,
            {
                "backend": "onepassword_sdk",
                "token": self.credential.token.get_secret_value(),
                "vault_id": self.vault,
                "item_id": selector.key if selector is not None else None,
                "field": selector.field if selector is not None else None,
            },
        )

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        return SecretStr(text_field(await self._call(selector)))

    async def probe(self) -> None:
        await self._call(None)

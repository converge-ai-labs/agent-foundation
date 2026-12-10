"""Package-owned Google AI Plan integration through the Host account store."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, Self
from uuid import uuid4

from a13n_harness.providers.model.google_ai_plan import (
    MODEL_SUGGESTIONS,
    RESERVED_HEADERS,
    GoogleAIPlanInference,
    InferenceUserAgent,
)
from a13n_harness.providers.model.headers import HeaderName, HeaderValue, normalize_header_names, validate_header_names
from a13n_harness.providers.model.oauth.google_ai_plan import (
    CALLBACK_PATH,
    LOGIN_TIMEOUT,
    RECONNECT_MESSAGE,
    SCHEME,
    GoogleAIPlanClient,
    GoogleAIPlanConsentRequired,
    GoogleAIPlanCredentials,
    GoogleAIPlanFlow,
    GoogleAIPlanReconnectRequired,
    refresh_google_ai_plan,
)
from a13n_harness.providers.model.oauth.models import ModelAuthenticationError
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

from a13n_harness_ui.model_accounts._common import read_json_snapshot, write_json_if_unchanged
from a13n_harness_ui.model_accounts.coordination import store_lock
from a13n_harness_ui.model_accounts.models import AccountStoreError

from .sdk import (
    AuthorizedAccount,
    BuildModelContext,
    CallbackChallenge,
    LoopbackCallbackSpec,
    ModelProviderDeclaration,
    ModelProviderPlugin,
    OAuthClientUnconfigured,
    OAuthContext,
    OAuthReauthenticationRequired,
    PluginModelSuggestion,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

    from pydantic_ai.models import Model


class GoogleAIPlanClientStatus(BaseModel):
    source: Literal["stored", "deployment", "unconfigured"]
    client_id: str | None = None


class GoogleAIPlanInferenceStatus(BaseModel):
    saved: bool
    user_agent: str | None = None
    header_names: tuple[str, ...] = ()


class GoogleAIPlanInferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    user_agent: InferenceUserAgent | None = None
    # A full replacement can add 32 names and remove 32 old names in one patch.
    extra_headers: (
        Annotated[dict[HeaderName, HeaderValue | None], Field(max_length=64), BeforeValidator(normalize_header_names)]
        | None
    ) = None

    @model_validator(mode="after")
    def safe_header_changes(self) -> Self:
        updates = self.extra_headers or {}
        validate_header_names(
            (key for key, value in updates.items() if value is not None or key in RESERVED_HEADERS),
            reserved=RESERVED_HEADERS,
        )
        return self


class _RegistrationState(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    registration: GoogleAIPlanClient | None = None
    inference: GoogleAIPlanInference | None = None
    consent_binding: str | None = None
    revision: str | None = None

    def private_document(self) -> dict:
        document = self.model_dump(exclude={"registration"}, exclude_none=True)
        if (registration := self.registration) is not None:
            document["registration"] = {
                "client_id": registration.client_id,
                "client_secret": registration.client_secret.get_secret_value(),
            }
        return document


class _HostCredentials(GoogleAIPlanCredentials):
    registration_revision: str | None = None


class GoogleAIPlanPlugin(ModelProviderPlugin):
    def __init__(self, registration: GoogleAIPlanClient | None = None) -> None:
        self._registration = registration
        self._path: Path | None = None

    def bind_store(self, oauth_root: Path) -> None:
        self._path = oauth_root / "google-ai-plan-client.json"

    async def _snapshot(self) -> tuple[_RegistrationState, str | None]:
        if self._path is None:
            return _RegistrationState(), None
        snapshot = await read_json_snapshot(self._path, provider=SCHEME)
        try:
            return _RegistrationState.model_validate(snapshot.document or {}), snapshot.digest
        except ValidationError:
            raise AccountStoreError(
                "The Google AI Plan OAuth registration could not be read.",
                code="account_store_incompatible",
                provider=SCHEME,
            ) from None

    def _client(self, state: _RegistrationState) -> GoogleAIPlanClient:
        try:
            return state.registration or self._registration or GoogleAIPlanClient.from_environment()
        except ModelAuthenticationError:
            raise OAuthClientUnconfigured from None

    async def client_status(self) -> GoogleAIPlanClientStatus:
        state, _ = await self._snapshot()
        try:
            client = self._client(state)
        except OAuthClientUnconfigured:
            return GoogleAIPlanClientStatus(source="unconfigured")
        return GoogleAIPlanClientStatus(
            source="stored" if state.registration is not None else "deployment", client_id=client.client_id
        )

    async def update_client(self, registration: GoogleAIPlanClient | None) -> GoogleAIPlanClientStatus:
        assert self._path is not None
        async with store_lock(self._path):
            state, digest = await self._snapshot()
            if state.registration != registration:
                state.registration = registration
                state.revision = uuid4().hex
                state.consent_binding = None
                await write_json_if_unchanged(self._path, state.private_document(), digest, provider=SCHEME)
        return await self.client_status()

    async def load_inference(self) -> GoogleAIPlanInference:
        state, _ = await self._snapshot()
        saved = state.inference or GoogleAIPlanInference()
        return GoogleAIPlanInference.resolve(saved.user_agent, saved.extra_headers)

    async def inference_status(self) -> GoogleAIPlanInferenceStatus:
        state, _ = await self._snapshot()
        if (inference := state.inference) is None:
            return GoogleAIPlanInferenceStatus(saved=False)
        return GoogleAIPlanInferenceStatus(
            saved=True, user_agent=inference.user_agent, header_names=tuple(sorted(inference.extra_headers or {}))
        )

    async def update_inference(self, changes: GoogleAIPlanInferenceUpdate | None) -> GoogleAIPlanInferenceStatus:
        assert self._path is not None
        async with store_lock(self._path):
            state, digest = await self._snapshot()
            before = state.inference
            if changes is None:
                state.inference = None
            else:
                saved = before or GoogleAIPlanInference()
                user_agent = changes.user_agent if "user_agent" in changes.model_fields_set else saved.user_agent
                headers = saved.extra_headers
                if "extra_headers" in changes.model_fields_set:
                    if changes.extra_headers is None:
                        headers = None
                    elif changes.extra_headers:
                        updated = dict(headers or {})
                        for name, value in changes.extra_headers.items():
                            if value is None:
                                updated.pop(name, None)
                            else:
                                updated[name] = value
                        if headers is not None or updated:
                            headers = updated
                if user_agent != saved.user_agent or headers != saved.extra_headers:
                    state.inference = GoogleAIPlanInference(user_agent=user_agent, extra_headers=headers)
            if state.inference != before:
                await write_json_if_unchanged(self._path, state.private_document(), digest, provider=SCHEME)
        return await self.inference_status()

    async def _set_consent(self, client: GoogleAIPlanClient, revision: str | None, required: bool) -> None:
        if self._path is None:
            return
        async with store_lock(self._path):
            state, digest = await self._snapshot()
            if revision != state.revision or client != self._client(state):
                raise OAuthReauthenticationRequired("The Google OAuth client changed. Start a new sign-in.")
            binding = client.binding if required else None
            if state.consent_binding != binding:
                state.consent_binding = binding
                await write_json_if_unchanged(self._path, state.private_document(), digest, provider=SCHEME)

    def declaration(self) -> ModelProviderDeclaration:
        return ModelProviderDeclaration(
            provider_key=SCHEME,
            display_name="Google AI Plan",
            login_methods=("browser", "manual_callback"),
            loopback_callback=LoopbackCallbackSpec(path=CALLBACK_PATH),
            allowed_origins=(
                "https://accounts.google.com",
                "https://oauth2.googleapis.com",
                "https://www.googleapis.com",
                "https://generativelanguage.googleapis.com",
            ),
            models=tuple(PluginModelSuggestion(model_id=key, label=label) for key, label in MODEL_SUGGESTIONS),
            default_model=MODEL_SUGGESTIONS[0][0],
        )

    async def _flow(self, ctx: OAuthContext) -> tuple[GoogleAIPlanFlow, str | None]:
        if ctx.redirect_uri is None or ctx.pkce is None:
            raise ValueError("Google AI Plan requires a Host callback and PKCE context.")
        state, _ = await self._snapshot()
        client = self._client(state)
        flow = GoogleAIPlanFlow(
            client,
            ctx.http_client,
            redirect_uri=ctx.redirect_uri,
            state=ctx.pkce.state,
            code_verifier=ctx.pkce.verifier,
            nonce=ctx.pkce.nonce,
            request_consent=state.consent_binding == client.binding,
        )
        return flow, state.revision

    async def begin_callback_login(self, ctx: OAuthContext) -> CallbackChallenge:
        flow, revision = await self._flow(ctx)
        return CallbackChallenge(
            authorization_url=flow.authorization_url(),
            expires_in=LOGIN_TIMEOUT,
            state=[flow.registration.binding, revision],
        )

    async def complete_callback_login(
        self,
        ctx: OAuthContext,
        challenge: CallbackChallenge,
        callback_params: Mapping[str, str],
    ) -> AuthorizedAccount:
        flow, revision = await self._flow(ctx)
        if challenge.state != [flow.registration.binding, revision]:
            raise OAuthReauthenticationRequired("The Google OAuth client changed. Start a new sign-in.")
        try:
            credentials = await flow.exchange_code(callback_params["code"])
        except GoogleAIPlanConsentRequired as error:
            await self._set_consent(flow.registration, revision, True)
            raise OAuthReauthenticationRequired(str(error)) from None
        return _account(credentials, revision)

    async def check_account(self, current: AuthorizedAccount) -> None:
        credentials = _HostCredentials.model_validate(current.credentials)
        if credentials.grant_expired:
            raise OAuthReauthenticationRequired(RECONNECT_MESSAGE)
        state, _ = await self._snapshot()
        try:
            matched = credentials.registration_revision == state.revision and credentials.matches_registration(
                self._client(state)
            )
        except OAuthClientUnconfigured:
            matched = False
        if not matched:
            raise OAuthReauthenticationRequired("The Google OAuth client changed. Sign in again.")

    @asynccontextmanager
    async def publish_grant(self, account: AuthorizedAccount, *, new_login: bool = False) -> AsyncIterator[None]:
        if self._path is None:
            await self.check_account(account)
            yield
            return
        async with store_lock(self._path):
            await self.check_account(account)
            yield
            if new_login:
                state, digest = await self._snapshot()
                if state.consent_binding is not None:
                    state.consent_binding = None
                    await write_json_if_unchanged(self._path, state.private_document(), digest, provider=SCHEME)

    async def refresh_credentials(self, ctx: OAuthContext, current: AuthorizedAccount) -> AuthorizedAccount:
        credentials = _HostCredentials.model_validate(current.credentials)
        if credentials.account_id != current.upstream_account_id:
            raise ValueError("Google AI Plan account binding does not match the credentials.")
        state, _ = await self._snapshot()
        client = self._client(state)
        if credentials.registration_revision != state.revision:
            raise OAuthReauthenticationRequired("The Google OAuth client changed. Sign in again.")
        try:
            updated = await refresh_google_ai_plan(client, ctx.http_client, credentials)
        except GoogleAIPlanConsentRequired as error:
            await self._set_consent(client, state.revision, True)
            raise OAuthReauthenticationRequired(str(error)) from None
        except GoogleAIPlanReconnectRequired as error:
            raise OAuthReauthenticationRequired(str(error)) from None
        return _account(updated, state.revision)

    def build_model(self, ctx: BuildModelContext) -> Model:
        from a13n_harness.models.google_ai_plan import GoogleAIPlanModel, GoogleAIPlanProvider

        return GoogleAIPlanModel(
            ctx.model_id,
            provider=GoogleAIPlanProvider(ctx.http_client, auth=ctx.bearer_auth(), load_inference=self.load_inference),
        )


def _account(credentials: GoogleAIPlanCredentials, revision: str | None) -> AuthorizedAccount:
    return AuthorizedAccount(
        upstream_account_id=credentials.account_id,
        credentials={**credentials.model_dump(mode="json"), "registration_revision": revision},
        expires_at=credentials.expires_at,
    )

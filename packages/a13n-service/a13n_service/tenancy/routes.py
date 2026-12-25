"""The public account flows and the caller's own account over HTTP."""

from urllib.parse import parse_qs

from fastapi import APIRouter, Request, Response
from starlette.responses import RedirectResponse

from a13n_service.infra import images
from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.http import LOGIN_SESSION_ONLY, IfMatch, PageLimit, answer_headers, etag_responses, tagged
from a13n_service.settings import Settings, oidc_endpoint_policy
from a13n_service.tenancy import api_keys, invite_links, oidc, users
from a13n_service.tenancy.access import Authenticated, login_session_required, organization_count
from a13n_service.tenancy.audit import list_account_events
from a13n_service.tenancy.authenticate import (
    Login,
    check_origin,
    clear_session_cookie,
    login,
    session_cookie,
    session_csrf,
    set_session_cookie,
)
from a13n_service.tenancy.bootstrap import AlreadyBootstrapped, BootstrapInput, bootstrap, initialized
from a13n_service.tenancy.invitations import accept_invitation
from a13n_service.tenancy.requests import (
    Actor,
    Credential,
    CurrentRuntime,
    ImageBody,
    limit_guessing,
    limit_oidc_backchannel,
    limit_oidc_start,
)
from a13n_service.tenancy.schemas import (
    AccountDisable,
    ApiKey,
    ApiKeyPage,
    AuditPage,
    AuthConfiguration,
    EmailChangeConfirm,
    InvitationAccept,
    InviteLinkRedeem,
    InviteLinkRedeemResult,
    InviteLinkRegister,
    IssuedKey,
    LoginInput,
    LoginOutput,
    LoginSessionPage,
    LogoutRedirect,
    OIDCSignIn,
    PasswordChange,
    PasswordReset,
    PasswordResetConfirm,
    Profile,
    ProfileUpdate,
    SessionProfile,
    UserKeyCreate,
)

router = APIRouter(prefix="/api/v1")


def _require_passwords(settings: Settings) -> None:
    if not settings.auth.password_enabled:
        raise ServiceError("forbidden", "Password sign-in is disabled")


async def _limit_password_check(request: Request, actor_id: str) -> None:
    """Every route that verifies the caller's current password shares one budget."""
    await limit_guessing(request, "current_password", f"principal:{actor_id}")


def _session_id(credential: Authenticated) -> str | None:
    return credential.credential_id if credential.kind == "session" else None


def _signed_in(response: Response, result: Login, settings: Settings) -> LoginOutput:
    set_session_cookie(response, result.secret, settings)
    response.headers["Cache-Control"] = "no-store"
    return LoginOutput(principal_id=result.principal.id, csrf_token=result.csrf_token)


@router.post("/auth/login", response_model=LoginOutput, tags=["auth"])
async def password_login(
    request: Request, response: Response, body: LoginInput, runtime: CurrentRuntime
) -> LoginOutput:
    _require_passwords(runtime.settings)
    check_origin(request, runtime.settings)
    await limit_guessing(request, "login", f"email:{body.email}")
    result = await login(
        runtime.storage,
        runtime.access,
        email=body.email,
        password=body.password.get_secret_value(),
        session_seconds=runtime.settings.auth.session_seconds,
    )
    return _signed_in(response, result, runtime.settings)


@router.post("/auth/bootstrap", response_model=LoginOutput, tags=["auth"])
async def bootstrap_administrator(
    request: Request, response: Response, body: BootstrapInput, runtime: CurrentRuntime
) -> LoginOutput:
    """Public only until initialized: creates the first administrator, as the `bootstrap` command does, signed in."""
    _require_passwords(runtime.settings)
    check_origin(request, runtime.settings)
    await limit_guessing(request, "bootstrap")
    already = ServiceError("already_exists", "The Service is already initialized", {"kind": "organization"})
    # Checked before hashing, so an initialized Service spends nothing on the attempt.
    if await initialized(runtime.storage):
        raise already
    try:
        await bootstrap(
            runtime.storage,
            body,
            apps=runtime.apps,
            enable_apps=runtime.settings.plugins.bootstrap_enabled_apps,
            on_created=runtime.workspace_created,
        )
    except AlreadyBootstrapped:
        raise already from None
    result = await login(
        runtime.storage,
        runtime.access,
        email=body.email,
        password=body.password.get_secret_value(),
        session_seconds=runtime.settings.auth.session_seconds,
    )
    return _signed_in(response, result, runtime.settings)


@router.post(
    "/auth/logout",
    response_model=LogoutRedirect,
    responses={204: {"description": "Local logout"}},
    tags=["auth"],
    openapi_extra=LOGIN_SESSION_ONLY,
)
async def logout(
    request: Request, response: Response, credential: Credential, runtime: CurrentRuntime
) -> LogoutRedirect | Response:
    """End the local session and, when available, return the provider's browser logout URL."""
    await runtime.access.authenticator.logout(request, response, credential)
    response.headers["Cache-Control"] = "no-store"
    settings = runtime.settings
    provider_id = credential.oidc_provider_id
    if provider_id is not None and (provider := settings.auth.oidc.providers.get(provider_id)) is not None:
        url = await oidc.logout_redirect(
            provider,
            policy=oidc_endpoint_policy(provider.issuer, deployment=settings.providers.endpoint_policy),
            post_logout_redirect_uri=f"{settings.server.public_origin}/login",
        )
        if url is not None:
            return LogoutRedirect(logout_url=url)
    response.status_code = 204
    return response


@router.get("/auth/session", response_model=SessionProfile, tags=["auth"], openapi_extra=LOGIN_SESSION_ONLY)
async def session_profile(request: Request, credential: Credential, runtime: CurrentRuntime) -> SessionProfile:
    """Restores a browser session; the CSRF token is stable for the session's lifetime."""
    secret = request.cookies.get(session_cookie(runtime.settings))
    if credential.kind != "session" or secret is None:
        raise login_session_required()
    user = await users.get_profile(runtime.storage, credential.principal)
    return SessionProfile(user=user, csrf_token=session_csrf(secret))


@router.get("/auth/configuration", response_model=AuthConfiguration, tags=["auth"])
async def auth_configuration(response: Response, runtime: CurrentRuntime) -> AuthConfiguration:
    auth = runtime.settings.auth
    response.headers["Cache-Control"] = "no-store"
    async with short_session(runtime.storage) as session:
        count = await organization_count(session)
    return AuthConfiguration(
        password_enabled=auth.password_enabled,
        oidc_providers=[
            OIDCSignIn(id=name, label=provider.label, brand=provider.sign_in_brand(name))
            for name, provider in auth.oidc.providers.items()
        ],
        email_delivery=auth.password_enabled and auth.mail.smtp_host is not None,
        initialized=count > 0,
        manual_password_reset=auth.password_enabled and count == 1,
    )


_OIDC_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def _oidc_redirect(target: str) -> RedirectResponse:
    return RedirectResponse(target, status_code=303, headers=_OIDC_HEADERS)


def _oidc_callback_url(settings: Settings, provider_id: str) -> str:
    return f"{settings.server.public_origin}/api/v1/auth/oidc/{provider_id}/callback"


def _oidc_cookie_name(settings: Settings, provider_id: str) -> str:
    # __Host- prevents a sibling subdomain from setting a fixed browser-binding cookie.
    return f"{'__Host-' if settings.server.https else ''}a13n_oidc_{provider_id}"


@router.get("/auth/oidc/{provider_id}/start", response_class=RedirectResponse, status_code=303, tags=["auth"])
async def start_oidc_sign_in(request: Request, provider_id: str, runtime: CurrentRuntime) -> RedirectResponse:
    """Start sign-in at the configured identity provider in the top-level browser window."""
    settings = runtime.settings
    provider = settings.auth.oidc.providers.get(provider_id)
    stage = oidc.Stage.START
    try:
        await limit_oidc_start(request, runtime)
        if provider is None:
            raise oidc.Failure(stage, oidc.Reason.UNKNOWN_PROVIDER)
        if not await initialized(runtime.storage):
            raise oidc.Failure(stage, oidc.Reason.NOT_INITIALIZED)
        destinations = request.query_params.getlist("return_to")
        target, browser = await oidc.start(
            runtime.redis,
            provider_id,
            provider,
            policy=oidc_endpoint_policy(provider.issuer, deployment=settings.providers.endpoint_policy),
            redirect_uri=_oidc_callback_url(settings, provider_id),
            return_to=destinations[0] if len(destinations) == 1 else "/",
        )
    except Exception as error:
        oidc.log_failure(provider_id if provider is not None else None, stage, error)
        return _oidc_redirect("/login?oidc=failed")
    response = _oidc_redirect(target)
    response.set_cookie(
        _oidc_cookie_name(settings, provider_id),
        browser,
        max_age=oidc.FLOW_SECONDS,
        secure=settings.server.https,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@router.get("/auth/oidc/{provider_id}/callback", response_class=RedirectResponse, status_code=303, tags=["auth"])
async def finish_oidc_sign_in(request: Request, provider_id: str, runtime: CurrentRuntime) -> RedirectResponse:
    """Consume a browser-bound OIDC callback and establish an ordinary Service browser session."""
    settings = runtime.settings
    provider = settings.auth.oidc.providers.get(provider_id)
    stage = oidc.Stage.CALLBACK_STATE
    cookie = _oidc_cookie_name(settings, provider_id) if provider is not None else None
    consumed = False
    try:
        if provider is None or cookie is None:
            raise oidc.Failure(stage, oidc.Reason.UNKNOWN_PROVIDER)
        browser = request.cookies.get(cookie)
        if browser is None:
            raise oidc.Failure(stage, oidc.Reason.MISSING_COOKIE)
        states = request.query_params.getlist("state")
        if len(states) != 1:
            raise oidc.Failure(stage, oidc.Reason.INVALID_STATE)
        redirect_uri = _oidc_callback_url(settings, provider_id)
        flow = await oidc.consume(
            runtime.redis, provider_id, provider, redirect_uri=redirect_uri, state=states[0], browser=browser
        )
        consumed = True

        stage = oidc.Stage.CALLBACK_ERROR
        errors = request.query_params.getlist("error")
        if errors:
            raise oidc.Failure(stage, oidc.Reason.PROVIDER_ERROR, provider_error=oidc.callback_error_code(errors))
        codes = request.query_params.getlist("code")
        if len(codes) != 1 or not codes[0]:
            raise oidc.Failure(stage, oidc.Reason.INVALID_CODE)
        issuers = request.query_params.getlist("iss")
        if issuers and issuers != [provider.issuer]:
            raise oidc.Failure(stage, oidc.Reason.ISSUER_MISMATCH)

        stage = oidc.Stage.TOKEN_EXCHANGE
        identity = await oidc.exchange(
            provider,
            flow,
            policy=oidc_endpoint_policy(provider.issuer, deployment=settings.providers.endpoint_policy),
            redirect_uri=redirect_uri,
            code=codes[0],
        )
        stage = oidc.Stage.PROVISION
        result = await oidc.sign_in(runtime.storage, runtime.access, settings, provider_id, provider, identity)
        response = _oidc_redirect(flow.return_to)
        set_session_cookie(response, result.secret, settings, seconds=settings.auth.oidc.session_seconds)
    except Exception as error:
        # Do not let callback data reach the general exception logger (or a server traceback).
        oidc.log_failure(provider_id if provider is not None else None, stage, error)
        response = _oidc_redirect("/login?oidc=failed")
    if consumed and cookie is not None:
        response.delete_cookie(cookie, secure=settings.server.https, httponly=True, samesite="lax", path="/")
    return response


@router.post(
    "/auth/oidc/{provider_id}/backchannel-logout",
    response_class=Response,
    responses={400: {"description": "Invalid logout request"}, 429: {"description": "Rate limit exceeded"}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/x-www-form-urlencoded": {
                    "schema": {
                        "type": "object",
                        "properties": {"logout_token": {"type": "string"}},
                        "required": ["logout_token"],
                    }
                }
            },
        }
    },
    tags=["auth"],
)
async def oidc_backchannel_logout(request: Request, provider_id: str, runtime: CurrentRuntime) -> Response:
    """Revoke OIDC login sessions on receipt of a signed Logout Token from their provider."""
    headers = {"Cache-Control": "no-store"}
    settings = runtime.settings
    provider = settings.auth.oidc.providers.get(provider_id)
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if provider is None or content_type != "application/x-www-form-urlencoded":
        return Response(status_code=400, headers=headers)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 64 * 1024:
            return Response(status_code=400, headers=headers)
        body.extend(chunk)
    try:
        tokens = parse_qs(body.decode("ascii"), keep_blank_values=True).get("logout_token", [])
        if len(tokens) != 1 or not tokens[0]:
            return Response(status_code=400, headers=headers)
        # Apply the separate IdP budget after parsing the form, before fetching discovery or JWKS.
        await limit_oidc_backchannel(request, runtime, provider_id)
        target = await oidc.verify_logout_token(
            provider,
            tokens[0],
            policy=oidc_endpoint_policy(provider.issuer, deployment=settings.providers.endpoint_policy),
        )
    except (UnicodeDecodeError, oidc.Failure):
        return Response(status_code=400, headers=headers)
    await oidc.revoke_logout_sessions(runtime.storage, provider_id, provider, target)
    return Response(status_code=200, headers=headers)


@router.post("/auth/password-reset", status_code=204, tags=["auth"])
async def request_password_reset(request: Request, body: PasswordReset, runtime: CurrentRuntime) -> None:
    _require_passwords(runtime.settings)
    check_origin(request, runtime.settings)
    await limit_guessing(request, "password_reset", f"email:{body.email}")
    await users.request_password_reset(runtime.storage, runtime.keys, runtime.settings, body.email)


@router.post("/auth/password-reset/confirm", status_code=204, tags=["auth"])
async def confirm_password_reset(request: Request, body: PasswordResetConfirm, runtime: CurrentRuntime) -> None:
    _require_passwords(runtime.settings)
    check_origin(request, runtime.settings)
    await limit_guessing(request, "password_reset_confirm")
    await users.confirm_password_reset(runtime.storage, body)


@router.post("/auth/email-change/confirm", status_code=204, tags=["auth"])
async def confirm_email_change(request: Request, body: EmailChangeConfirm, runtime: CurrentRuntime) -> None:
    _require_passwords(runtime.settings)
    check_origin(request, runtime.settings)
    await limit_guessing(request, "email_change_confirm")
    await users.confirm_email_change(runtime.storage, body.token)


@router.post("/invitations/{invitation_id}/accept", response_model=LoginOutput, tags=["auth"])
async def accept(
    request: Request, response: Response, invitation_id: str, body: InvitationAccept, runtime: CurrentRuntime
) -> LoginOutput:
    """Public by token: creates or joins the invited account and starts a login session."""
    _require_passwords(runtime.settings)
    check_origin(request, runtime.settings)
    await limit_guessing(request, "invitation_accept", f"invitation:{invitation_id}")
    result = await accept_invitation(runtime.storage, runtime.access, runtime.settings, invitation_id, body)
    return _signed_in(response, result, runtime.settings)


@router.post("/invite-links/{link_id}/register", response_model=LoginOutput, tags=["auth"])
async def register_with_invite_link(
    request: Request, response: Response, link_id: str, body: InviteLinkRegister, runtime: CurrentRuntime
) -> LoginOutput:
    answer_headers(request).headers["Cache-Control"] = "no-store"
    check_origin(request, runtime.settings)
    _require_passwords(runtime.settings)
    await limit_guessing(request, "invite_link_register", f"email:{body.email}")
    result = await invite_links.register(runtime.storage, runtime.access, runtime.settings, link_id, body)
    return _signed_in(response, result, runtime.settings)


@router.post(
    "/invite-links/{link_id}/redeem",
    response_model=InviteLinkRedeemResult,
    tags=["tenancy"],
    openapi_extra=LOGIN_SESSION_ONLY,
)
async def redeem_invite_link(
    link_id: str, body: InviteLinkRedeem, actor: Actor, runtime: CurrentRuntime
) -> InviteLinkRedeemResult:
    return await invite_links.redeem(runtime.storage, runtime.access, actor, link_id, body.token)


@router.get("/users/me", response_model=Profile, tags=["tenancy"], responses=etag_responses())
async def get_profile(response: Response, actor: Actor, runtime: CurrentRuntime) -> Profile:
    return tagged(response, await users.get_profile(runtime.storage, actor))


@router.patch(
    "/users/me", response_model=Profile, tags=["tenancy"], openapi_extra=LOGIN_SESSION_ONLY, responses=etag_responses()
)
async def update_profile(
    request: Request,
    response: Response,
    body: ProfileUpdate,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Profile:
    if "email" in body.model_fields_set:
        _require_passwords(runtime.settings)
        await _limit_password_check(request, actor.id)
    return tagged(
        response,
        await users.update_profile(runtime.storage, runtime.keys, runtime.settings, actor, body, if_match=if_match),
    )


@router.put(
    "/users/me/avatar",
    response_model=Profile,
    tags=["tenancy"],
    openapi_extra={**images.UPLOAD, **LOGIN_SESSION_ONLY},
    responses=etag_responses(),
)
async def put_user_avatar(
    response: Response, data: ImageBody, actor: Actor, runtime: CurrentRuntime, if_match: IfMatch = None
) -> Profile:
    return tagged(response, await users.change_avatar(runtime.storage, runtime.objects, actor, data, if_match=if_match))


@router.delete(
    "/users/me/avatar",
    response_model=Profile,
    tags=["tenancy"],
    openapi_extra=LOGIN_SESSION_ONLY,
    responses=etag_responses(),
)
async def delete_user_avatar(
    response: Response, actor: Actor, runtime: CurrentRuntime, if_match: IfMatch = None
) -> Profile:
    return tagged(response, await users.change_avatar(runtime.storage, runtime.objects, actor, None, if_match=if_match))


@router.get("/users/{user_id}/avatar", response_class=Response, responses=images.CONTENT, tags=["tenancy"])
async def get_user_avatar(user_id: str, actor: Actor, runtime: CurrentRuntime) -> Response:
    return await images.serve(runtime.objects, user_id, await users.get_avatar(runtime.storage, actor, user_id))


@router.get("/users/me/audit-events", response_model=AuditPage, tags=["tenancy"], openapi_extra=LOGIN_SESSION_ONLY)
async def list_account_audit_events(
    actor: Actor, runtime: CurrentRuntime, limit: PageLimit = 50, cursor: str | None = None
) -> AuditPage:
    """The caller's own trail, account-wide events included; requires a login session."""
    return await list_account_events(runtime.storage, actor, limit=limit, cursor=cursor)


@router.post("/users/me/password", status_code=204, tags=["tenancy"], openapi_extra=LOGIN_SESSION_ONLY)
async def change_password(
    request: Request, body: PasswordChange, credential: Credential, runtime: CurrentRuntime
) -> None:
    _require_passwords(runtime.settings)
    await _limit_password_check(request, credential.principal.id)
    await users.change_password(runtime.storage, credential.principal, body, current_session_id=_session_id(credential))


@router.post("/users/me/disable", status_code=204, tags=["tenancy"], openapi_extra=LOGIN_SESSION_ONLY)
async def disable_account(
    request: Request, body: AccountDisable, credential: Credential, runtime: CurrentRuntime
) -> None:
    """Disable the caller's own account, proven by the current password; no route enables it again."""
    await _limit_password_check(request, credential.principal.id)
    await users.disable_account(runtime.storage, runtime.access, credential.principal, body)
    if _session_id(credential) is not None:
        clear_session_cookie(answer_headers(request), runtime.settings)


@router.get(
    "/users/me/login-sessions", response_model=LoginSessionPage, tags=["tenancy"], openapi_extra=LOGIN_SESSION_ONLY
)
async def list_login_sessions(
    credential: Credential, runtime: CurrentRuntime, limit: PageLimit = 50, cursor: str | None = None
) -> LoginSessionPage:
    return await users.list_login_sessions(
        runtime.storage,
        credential.principal,
        current_session_id=_session_id(credential),
        limit=limit,
        cursor=cursor,
    )


@router.delete(
    "/users/me/login-sessions/{session_id}", status_code=204, tags=["tenancy"], openapi_extra=LOGIN_SESSION_ONLY
)
async def revoke_login_session(
    request: Request, session_id: str, credential: Credential, runtime: CurrentRuntime
) -> None:
    await users.revoke_login_session(runtime.storage, credential.principal, session_id)
    if session_id == _session_id(credential):
        clear_session_cookie(answer_headers(request), runtime.settings)


@router.get("/users/me/keys", response_model=ApiKeyPage, tags=["tenancy"])
async def list_user_keys(
    actor: Actor,
    runtime: CurrentRuntime,
    workspace_id: str | None = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> ApiKeyPage:
    return await api_keys.list_user_keys(runtime.storage, actor, workspace_id=workspace_id, limit=limit, cursor=cursor)


@router.post(
    "/users/me/keys", response_model=IssuedKey, status_code=201, tags=["tenancy"], openapi_extra=LOGIN_SESSION_ONLY
)
async def create_user_key(body: UserKeyCreate, actor: Actor, runtime: CurrentRuntime) -> IssuedKey:
    """Needs a login session: an API key never issues keys, so a leaked key cannot outlive its revocation."""
    return await api_keys.create_user_key(runtime.storage, runtime.access, actor, body)


@router.delete("/users/me/keys/{key_id}", response_model=ApiKey, tags=["tenancy"], responses=etag_responses())
async def revoke_user_key(
    response: Response, key_id: str, actor: Actor, runtime: CurrentRuntime, if_match: IfMatch = None
) -> ApiKey:
    return tagged(response, await api_keys.revoke_user_key(runtime.storage, actor, key_id, if_match=if_match))

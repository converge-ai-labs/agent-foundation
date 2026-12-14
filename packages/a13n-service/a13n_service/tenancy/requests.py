"""The assembled runtime, who is calling, the workspace they act in, and the images they send, as FastAPI
dependencies; they return values and never yield SQL sessions."""

from typing import Annotated

from fastapi import Depends, Header, Request

from a13n_service.infra.errors import ServiceError, invalid
from a13n_service.infra.http import answer_headers
from a13n_service.infra.ids import ObjectId
from a13n_service.infra.redis import rate_limit
from a13n_service.tenancy.access import Authenticated, unauthenticated
from a13n_service.tenancy.authorize import Principal
from a13n_service.tenancy.runtime import Runtime


async def current_runtime(request: Request) -> Runtime:
    """The runtime serving `request`; code that holds a request instead of a dependency awaits this directly."""
    return request.app.state.runtime


CurrentRuntime = Annotated[Runtime, Depends(current_runtime)]


def cached_credential(request: Request) -> Authenticated | None:
    """The credential already authenticated in this HTTP request, including before an MCP mount."""
    return getattr(request.state, "credential", None)


async def current_credential(request: Request, runtime: CurrentRuntime) -> Authenticated:
    """The request's credential. What authentication sets on the answer, such as a renewed login cookie, and
    `Cache-Control: no-store` reach every response to the request, including a route's own and an error."""
    answer = answer_headers(request)
    credential = cached_credential(request)
    if credential is None:
        credential = await runtime.access.authenticator.authenticate(request, answer)
    if credential is None:
        raise unauthenticated()
    request.state.credential = credential
    answer.headers["Cache-Control"] = "no-store"
    return credential


async def current_principal(credential: Annotated[Authenticated, Depends(current_credential)]) -> Principal:
    return credential.principal


async def origin_run(credential: Annotated[Authenticated, Depends(current_credential)]) -> str | None:
    """The Run whose platform credential sent the request; none for any other credential."""
    return credential.platform.run_id if credential.platform is not None else None


Credential = Annotated[Authenticated, Depends(current_credential)]
Actor = Annotated[Principal, Depends(current_principal)]
OriginRun = Annotated[str | None, Depends(origin_run)]


async def current_workspace(
    actor: Actor,
    selected: Annotated[
        ObjectId | None,
        Header(
            alias="X-Workspace-ID",
            description="The workspace ID a login session acts in; required with a login session. An API key acts "
            "in its own workspace and needs none; naming another is forbidden.",
        ),
    ] = None,
) -> str:
    """The workspace a business request acts in: an API key's own, or the one a login session names in
    `X-Workspace-ID`. Authorization still checks the caller's grants there."""
    if actor.confinement is None:
        if selected is None:
            raise invalid("X-Workspace-ID", "a login session names the workspace it acts in")
        return selected
    if selected not in {None, actor.confinement.workspace_id}:
        raise ServiceError("forbidden", "X-Workspace-ID names a workspace other than the API key's")
    return actor.confinement.workspace_id


WorkspaceId = Annotated[str, Depends(current_workspace)]


async def limit_guessing(request: Request, flow: str, *identities: str) -> None:
    """Bounded attempts per client address and per named identity for each credential-guessing flow."""
    runtime = await current_runtime(request)
    config = runtime.settings.auth
    peer = request.client.host if request.client else "unknown"
    for identity in (f"peer:{peer}", *identities):
        await rate_limit(
            runtime.redis, f"{flow}:{identity}", limit=config.login_limit, window_seconds=config.login_window_seconds
        )


async def limit_oidc_start(request: Request, runtime: Runtime) -> None:
    # Uvicorn resolves the client only through configured trusted proxies; never read forwarded headers here.
    peer = request.client.host if request.client else "unknown"
    config = runtime.settings.auth.oidc
    await rate_limit(
        runtime.redis,
        f"oidc_start:peer:{peer}",
        limit=config.start_limit,
        window_seconds=config.start_window_seconds,
    )


async def limit_oidc_backchannel(request: Request, runtime: Runtime, provider_id: str) -> None:
    """Bound pre-verification upstream traffic without consuming the browser sign-in budget."""
    peer = request.client.host if request.client else "unknown"
    await rate_limit(runtime.redis, f"oidc_backchannel:{provider_id}:peer:{peer}", limit=600, window_seconds=60)


async def limit_app_webhook(request: Request, runtime: Runtime, app_id: str) -> None:
    """Bound unauthenticated third-party webhook ingress per App and client address."""
    peer = request.client.host if request.client else "unknown"
    await rate_limit(runtime.redis, f"app_webhook:{app_id}:peer:{peer}", limit=600, window_seconds=60)


async def limit_uploads(request: Request, principal_id: str) -> None:
    """One per-principal budget for workspace uploads and images, since stored bytes are never reclaimed."""
    runtime = await current_runtime(request)
    limits = runtime.settings.objects
    await rate_limit(
        runtime.redis, f"upload:{principal_id}", limit=limits.upload_limit, window_seconds=limits.upload_window_seconds
    )


async def image_body(request: Request, actor: Actor, runtime: CurrentRuntime) -> bytes:
    """An image sent as the raw request body, bounded and budgeted like an upload."""
    await limit_uploads(request, actor.id)
    limits = runtime.settings.objects
    data = await request.body()
    bound = min(1024 * 1024, limits.upload_bytes, limits.max_bytes)
    if len(data) > bound:
        raise ServiceError("payload_too_large", "Image exceeds its byte limit", {"limit": bound})
    return data


ImageBody = Annotated[bytes, Depends(image_body)]

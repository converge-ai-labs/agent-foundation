"""Explicit WebUI DCR login; pending browser state is process-local and short lived."""

from __future__ import annotations

import asyncio
import base64
import secrets
import time
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit
from uuid import uuid4

import httpx2
from anyio import Event, fail_after
from mcp.client.auth import OAuthFlowError
from mcp.client.auth.oauth2 import PKCEParameters, check_registration_usable
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    create_client_registration_request,
    create_oauth_metadata_request,
    extract_field_from_www_auth,
    extract_resource_metadata_from_www_auth,
    extract_scope_from_www_auth,
    get_client_metadata_scopes,
    handle_auth_metadata_response,
    handle_protected_resource_response,
    handle_registration_response,
    handle_token_response_scopes,
    issuers_match,
    validate_authorization_response_iss,
)
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthMetadata,
    OAuthToken,
    ProtectedResourceMetadata,
)
from mcp.shared.auth_utils import calculate_token_expiry, check_resource_allowed, resource_url_from_server_url
from mcp.shared.inbound import MCP_PROTOCOL_VERSION_HEADER
from mcp.types.version import LATEST_HANDSHAKE_VERSION
from pydantic import AnyUrl

from a13n_harness_ui.composition.models import ResolvedMcpRecipe
from a13n_harness_ui.configuration.models import McpRemoteTransport

from .models import OAuthBinding, OAuthBundle, OAuthError, OAuthLoginStatus, require_scopes
from .service import McpOAuth, require_secure_url

CALLBACK_PATH = "/oauth/mcp/callback"


@dataclass
class _Attempt:
    binding: OAuthBinding
    origin: str
    owner: str
    cookie: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    attempt_id: str = field(default_factory=lambda: uuid4().hex)
    state: Literal["connecting", "waiting", "connected", "failed", "cancelled"] = "connecting"
    authorization_url: str | None = None
    error: str | None = None
    callback: AuthorizationCodeResult | None = field(default=None, repr=False)
    ready: Event = field(default_factory=Event)
    received: Event = field(default_factory=Event)
    task: asyncio.Task[None] | None = None
    created_at: float = field(default_factory=time.monotonic)

    def status(self) -> OAuthLoginStatus:
        return OAuthLoginStatus(
            attempt_id=self.attempt_id, state=self.state, authorization_url=self.authorization_url, error=self.error
        )


class Logins:
    def __init__(self, service: McpOAuth) -> None:
        self.service = service
        service.cancel_logins = self.cancel_owner
        self._attempts: dict[str, _Attempt] = {}

    async def start(self, recipe: ResolvedMcpRecipe, origin: str) -> tuple[OAuthLoginStatus, str]:
        if (
            recipe.oauth_binding is None
            or not isinstance(recipe.transport, McpRemoteTransport)
            or recipe.transport.oauth is None
        ):
            raise OAuthError("This server is not configured for MCP OAuth.", code="mcp_oauth_not_configured")
        # Bound pending state; finished records remain available for polling for ten minutes.
        for identity, old in tuple(self._attempts.items()):
            if time.monotonic() - old.created_at > 600:
                await self.cancel(identity)
                self._attempts.pop(identity, None)
        if len(self._attempts) >= 32:
            raise OAuthError("Too many pending MCP logins; cancel an existing login.", code="mcp_oauth_login_limit")
        account = await self.service.repository.get(recipe.oauth_binding)
        for old in tuple(self._attempts.values()):
            if old.binding.binding_id == recipe.oauth_binding.binding_id and old.state in {"connecting", "waiting"}:
                await self.cancel(old.attempt_id)
        # Re-read after cancellation, which may have retired the same generation.
        current = await self.service.repository.bind(
            account.owner,
            account.configuration_digest,
        )
        binding = await self.service.repository.replace(current)
        attempt = _Attempt(binding, origin, account.owner)
        self._attempts[attempt.attempt_id] = attempt
        attempt.task = asyncio.create_task(self._run(attempt, recipe.transport))
        await attempt.ready.wait()
        return attempt.status(), attempt.cookie

    def current(self, owner: str) -> OAuthLoginStatus | None:
        matching = [
            attempt
            for attempt in self._attempts.values()
            if attempt.owner == owner and time.monotonic() - attempt.created_at < 600
        ]
        return matching[-1].status() if matching else None

    def status(self, attempt_id: str) -> OAuthLoginStatus:
        return self._get(attempt_id).status()

    def _get(self, attempt_id: str) -> _Attempt:
        attempt = self._attempts.get(attempt_id)
        if attempt is None:
            raise OAuthError("This login is unavailable; start again.", code="mcp_oauth_login_missing")
        return attempt

    async def cancel(self, attempt_id: str) -> None:
        attempt = self._get(attempt_id)
        if attempt.state not in {"connecting", "waiting"}:
            return
        attempt.state = "cancelled"
        if attempt.task is not None:
            attempt.task.cancel()
            await asyncio.gather(attempt.task, return_exceptions=True)
        try:
            await self.service.repository.replace(attempt.binding)
        except OAuthError:
            pass  # Removal/replacement already invalidated this attempt.
        attempt.ready.set()

    def receive(
        self, *, state: str, cookie: str | None, origin: str, code: str, issuer: str | None, error: str | None
    ) -> str:
        for attempt in self._attempts.values():
            expected = parse_qs(urlsplit(attempt.authorization_url or "").query).get("state", [""])[0]
            if not expected or not secrets.compare_digest(expected, state):
                continue
            if (
                attempt.state != "waiting"
                or attempt.received.is_set()
                or time.monotonic() - attempt.created_at > 600
                or origin != attempt.origin
                or not cookie
                or not secrets.compare_digest(cookie, attempt.cookie)
            ):
                break
            if error or not code:
                attempt.error = "Authorization was declined; start again."
                attempt.received.set()
            else:
                attempt.callback = AuthorizationCodeResult(code=code, state=state, iss=issuer)
                attempt.received.set()
            return attempt.attempt_id
        raise OAuthError("This authorization callback is invalid or expired.", code="mcp_oauth_callback_invalid")

    def cookie_name(self, state: str) -> str:
        for attempt in self._attempts.values():
            expected = parse_qs(urlsplit(attempt.authorization_url or "").query).get("state", [""])[0]
            if expected and secrets.compare_digest(expected, state):
                return f"mcpa_{attempt.attempt_id}"
        return "mcpa_missing"

    async def cancel_owner(self, owner: str) -> None:
        for identity, attempt in tuple(self._attempts.items()):
            if attempt.owner == owner:
                await self.cancel(identity)

    async def close(self) -> None:
        for identity in tuple(self._attempts):
            await self.cancel(identity)
        self._attempts.clear()

    async def _run(self, attempt: _Attempt, transport: McpRemoteTransport) -> None:
        assert transport.oauth is not None
        requested_scope = transport.oauth.scope
        try:
            from a13n_harness_ui.mcp_adapters import resolve_mcp_values

            headers = await resolve_mcp_values(transport.headers, self.service.configuration_root)
            with fail_after(600):
                async with self.service.client_factory() as http:
                    challenged, metadata_url, challenge_scope = await _probe(http, transport.url, headers)
                    protected, metadata = await _discover(http, transport.url, metadata_url, challenged=challenged)
                    issuer = str(metadata.issuer)
                    resource = str(protected.resource) if protected else resource_url_from_server_url(transport.url)
                    redirect_uri = attempt.origin + CALLBACK_PATH
                    grant_types = ["authorization_code", "refresh_token"]
                    scope = requested_scope
                    if scope is None:
                        scope = get_client_metadata_scopes(challenge_scope, protected, metadata, grant_types)
                    client = await _register(
                        http,
                        metadata,
                        OAuthClientMetadata(
                            redirect_uris=[AnyUrl(redirect_uri)],
                            client_name="Harness UI",
                            token_endpoint_auth_method="none",
                            grant_types=grant_types,
                            scope=scope,
                            application_type="native"
                            if urlsplit(attempt.origin).hostname in {"localhost", "127.0.0.1", "::1"}
                            else "web",
                        ),
                    )
                    bundle = OAuthBundle(
                        resource_url=transport.url,
                        issuer=issuer,
                        metadata=metadata,
                        resource_metadata=protected,
                        protocol_version=LATEST_HANDSHAKE_VERSION,
                        client=client,
                        tokens=None,
                        requested_scope=requested_scope,
                        expires_at=None,
                    )
                    await self.service.repository.save(attempt.binding, bundle, expected_version=0)

                    pkce = PKCEParameters.generate()
                    attempt.authorization_url = _authorization_url(
                        str(metadata.authorization_endpoint),
                        {
                            "response_type": "code",
                            "client_id": client.client_id,
                            "redirect_uri": redirect_uri,
                            "state": secrets.token_urlsafe(32),
                            "code_challenge": pkce.code_challenge,
                            "code_challenge_method": "S256",
                            "resource": resource,
                            **({"scope": scope} if scope else {}),
                        },
                    )
                    attempt.state = "waiting"
                    attempt.ready.set()
                    await attempt.received.wait()
                    if attempt.callback is None:
                        raise OAuthError("Authorization was declined; start again.", code="mcp_oauth_login_declined")
                    try:
                        validate_authorization_response_iss(attempt.callback.iss, metadata)
                    except OAuthFlowError:
                        raise OAuthError(
                            "The authorization callback did not identify the expected issuer.",
                            code="mcp_oauth_callback_invalid",
                        ) from None
                    tokens = await _exchange_code(
                        http,
                        str(metadata.token_endpoint),
                        client,
                        {
                            "grant_type": "authorization_code",
                            "code": attempt.callback.code,
                            "redirect_uri": redirect_uri,
                            "code_verifier": pkce.code_verifier,
                            "resource": resource,
                        },
                    )
                    require_scopes(tokens, requested_scope)
                    if tokens.scope is None:
                        tokens.scope = scope
                    # The SDK started persisting token binding fields in 2.4.
                    if "bound_issuer" in OAuthToken.model_fields:
                        tokens.bound_issuer = issuer
                    if "bound_client_id" in OAuthToken.model_fields:
                        tokens.bound_client_id = client.client_id
                    bundle.tokens = tokens
                    bundle.expires_at = calculate_token_expiry(tokens.expires_in)
                    await self.service.repository.save(attempt.binding, bundle, expected_version=1)
                    attempt.state = "connected"
        except asyncio.CancelledError:
            raise
        except OAuthError as exc:
            attempt.state = "failed"
            attempt.error = str(exc)
        except Exception:
            # Upstream failures can contain URLs, state, codes or credentials.
            attempt.state = "failed"
            attempt.error = "Could not connect. Check DCR support and authorization, then start again."
        finally:
            attempt.ready.set()


async def _probe(http: httpx2.AsyncClient, url: str, headers: dict[str, str]) -> tuple[bool, str | None, str | None]:
    require_secure_url(url)
    # Tenant/routing headers belong only to this original request. Close the stream without
    # consuming it: only the response status and challenge matter, and SSE can stay open.
    request = httpx2.Request(
        "POST",
        url,
        headers={
            "Accept": "application/json, text/event-stream",
            MCP_PROTOCOL_VERSION_HEADER: LATEST_HANDSHAKE_VERSION,
            **headers,
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": LATEST_HANDSHAKE_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "Harness UI", "version": "1"},
            },
        },
    )
    response = await http.send(request, stream=True, follow_redirects=False)
    try:
        metadata_url = extract_resource_metadata_from_www_auth(response)
        scope = extract_scope_from_www_auth(response)
        if response.status_code == 401 or (
            response.status_code == 403
            and (metadata_url or scope or extract_field_from_www_auth(response, "error") == "insufficient_scope")
        ):
            return True, metadata_url, scope
        if response.is_success:
            return False, None, None
        raise OAuthError(
            f"MCP initialization returned HTTP {response.status_code}; check the server URL.",
            code="mcp_oauth_probe_failed",
        )
    finally:
        await response.aclose()


async def _discover(
    http: httpx2.AsyncClient, url: str, metadata_url: str | None, *, challenged: bool
) -> tuple[ProtectedResourceMetadata | None, OAuthMetadata]:
    protected = None
    unavailable = False
    for candidate in build_protected_resource_metadata_discovery_urls(metadata_url, url):
        response = await _send(http, create_oauth_metadata_request(candidate))
        unavailable |= response.status_code == 429 or response.status_code >= 500
        protected = await handle_protected_resource_response(response)
        if protected is not None:
            resource = str(protected.resource)
            require_secure_url(resource)
            if not check_resource_allowed(url, resource):
                raise OAuthError(
                    "Protected resource metadata does not match the MCP server.", code="mcp_oauth_resource"
                )
            break
    if protected is None:
        if unavailable:
            raise OAuthError(
                "The MCP server's protected resource metadata is temporarily unavailable; try again.",
                code="mcp_oauth_resource_metadata_failed",
            )
        if not challenged:
            raise OAuthError(
                "The MCP server did not challenge initialization or publish protected resource metadata.",
                code="mcp_oauth_resource_metadata_required",
            )

    issuer = str(protected.authorization_servers[0]) if protected else None
    if issuer is not None:
        require_secure_url(issuer)
    origin = urlsplit(str(httpx2.URL(url)))._replace(path="", query="", fragment="").geturl()
    for candidate in build_oauth_authorization_server_metadata_discovery_urls(issuer, url):
        found, metadata = await handle_auth_metadata_response(
            await _send(http, create_oauth_metadata_request(candidate))
        )
        if metadata is not None:
            actual = str(metadata.issuer)
            # Only legacy discovery infers an issuer from the MCP URL's origin.
            matches = actual == issuer if issuer is not None else issuers_match(actual, origin)
            if not matches:
                raise OAuthError("Authorization server metadata has an unexpected issuer.", code="mcp_oauth_issuer")
            if metadata.registration_endpoint is None:
                raise OAuthError(
                    "The provider does not advertise DCR; this server is unsupported.", code="mcp_oauth_dcr_required"
                )
            if "S256" not in (metadata.code_challenge_methods_supported or ()):
                raise OAuthError("The provider does not advertise PKCE S256.", code="mcp_oauth_pkce_required")
            require_secure_url(str(metadata.authorization_endpoint))
            require_secure_url(str(metadata.token_endpoint))
            return protected, metadata
        if not found:
            break
    raise OAuthError("Could not find authorization server metadata.", code="mcp_oauth_server_metadata_required")


async def _register(
    http: httpx2.AsyncClient, metadata: OAuthMetadata, client_metadata: OAuthClientMetadata
) -> OAuthClientInformationFull:
    issuer = str(metadata.issuer)
    request = create_client_registration_request(metadata, client_metadata, issuer)
    response = await _send(http, request)
    if response.status_code not in {200, 201}:
        raise OAuthError("The provider rejected client registration.", code="mcp_oauth_login_failed")
    try:
        client = await handle_registration_response(response)
        check_registration_usable(client)
    except OAuthFlowError:
        raise OAuthError(
            "The provider returned unusable client registration data.", code="mcp_oauth_login_failed"
        ) from None
    client.issuer = issuer
    return client


def _authorization_url(endpoint: str, params: dict[str, str]) -> str:
    parsed = urlsplit(endpoint)
    existing = parse_qsl(parsed.query, keep_blank_values=True)
    if "offline_access" in params.get("scope", "").split():
        # OIDC expects consent when offline access is requested. Keep other configured prompts.
        prompts = dict(existing).get("prompt", "").split()
        params["prompt"] = " ".join(dict.fromkeys([*(prompt for prompt in prompts if prompt != "none"), "consent"]))
    query = urlencode([*((key, value) for key, value in existing if key not in params), *params.items()])
    url = parsed._replace(query=query).geturl()
    require_secure_url(url)
    return url


async def _exchange_code(
    http: httpx2.AsyncClient, endpoint: str, client: OAuthClientInformationFull, form: dict[str, str]
) -> OAuthToken:
    form = {**form, "client_id": client.client_id}
    headers = {"Accept": "application/json"}
    if client.client_secret is not None:
        if client.token_endpoint_auth_method == "client_secret_basic":
            pair = f"{quote(client.client_id, safe='')}:{quote(client.client_secret, safe='')}"
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
        elif client.token_endpoint_auth_method == "client_secret_post":
            form["client_secret"] = client.client_secret
    response = await _send(http, httpx2.Request("POST", endpoint, data=form, headers=headers))
    if retry := await _retry_without_client_id(response.request, response):
        response = await _send(http, retry)
    if response.status_code not in {200, 201}:
        raise OAuthError("The provider rejected authorization; start again.", code="mcp_oauth_login_failed")
    try:
        tokens = await handle_token_response_scopes(response)
    except OAuthFlowError:
        raise OAuthError("The provider returned invalid authorization data.", code="mcp_oauth_login_failed") from None
    if not tokens.access_token:
        raise OAuthError("The provider returned an empty access token.", code="mcp_oauth_login_failed")
    return tokens


async def _retry_without_client_id(request: httpx2.Request, response: httpx2.Response) -> httpx2.Request | None:
    # Some issuers consider a form client_id alongside HTTP Basic a second authentication method.
    if response.status_code != 400 or not request.headers.get("Authorization", "").startswith("Basic "):
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict) or body.get("error") != "invalid_request":
        return None
    content = await request.aread()
    filtered = b"&".join(field for field in content.split(b"&") if not field.startswith(b"client_id="))
    if filtered == content:
        return None
    headers = request.headers.copy()
    headers["Content-Length"] = str(len(filtered))
    return httpx2.Request(request.method, request.url, content=filtered, headers=headers, extensions=request.extensions)


def _next_same_origin_redirect(response: httpx2.Response) -> httpx2.Request | None:
    # HTTPX resolves Location and preserves the method/body for 307/308.
    target = response.next_request
    source = response.request
    if target is None or target.method != source.method:
        return None
    if response.status_code not in {307, 308} and not (
        source.method == "GET" and response.status_code in {301, 302, 303}
    ):
        return None
    if (source.url.scheme, source.url.netloc) != (target.url.scheme, target.url.netloc):
        return None
    require_secure_url(str(target.url))
    return target


async def _send(http: httpx2.AsyncClient, request: httpx2.Request) -> httpx2.Response:
    remaining = 5
    while True:
        require_secure_url(str(request.url))
        response = await http.send(request, follow_redirects=False)
        if remaining == 0 or (redirect := _next_same_origin_redirect(response)) is None:
            return response
        await response.aclose()
        request = redirect
        remaining -= 1

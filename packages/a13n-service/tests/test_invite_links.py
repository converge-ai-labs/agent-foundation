"""Shareable invite links through the real Service HTTP and storage boundaries."""

from contextlib import AsyncExitStack
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from a13n_service.distribution import OSS, Distribution
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.crypto import secret_hash
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.http import etag
from a13n_service.settings import OIDC, Authentication, OIDCGrantSpec, OIDCRoleRule
from a13n_service.tenancy import invite_links, oidc
from a13n_service.tenancy.access import RoleGrant
from a13n_service.tenancy.authenticate import session_cookie
from a13n_service.tenancy.authorize import Principal
from a13n_service.tenancy.expiry import expire_credentials
from a13n_service.tenancy.tables import GrantRow, InviteLinkRow, PrincipalRow
from sqlalchemy import select

from .conftest import pause_sweeps
from .test_oidc_sign_in import PROVIDER
from .test_tenancy import ADMIN, MEMBER_PASSWORD, PASSWORD, if_match, join, new_client

pytestmark = pytest.mark.anyio


async def create_link(client: httpx2.AsyncClient, scope: str, role: str = "viewer") -> tuple[dict, str]:
    response = await client.post(f"{scope}/invite-links", json={"role": role})
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    receipt = response.json()
    item = receipt["invite_link"]
    url = urlsplit(receipt["invite_url"])
    assert url.path == f"/join/{item['id']}" and url.query == ""
    [token] = parse_qs(url.fragment)["token"]
    return item, token


def action(item: dict, name: str) -> str:
    return f"/api/v1/invite-links/{item['id']}/{name}"


def assert_conflict(response: httpx2.Response, reason: str) -> None:
    assert response.status_code == 409, response.text
    assert response.json()["error"]["details"]["reason"] == reason


async def revoke(client: httpx2.AsyncClient, scope: str, item: dict) -> dict:
    result = await client.post(f"{scope}/invite-links/{item['id']}/revoke", headers=if_match(item))
    assert result.status_code == 200, result.text
    revoked = result.json()
    assert revoked["revoked_at"] and result.headers["etag"] == etag(revoked["id"], revoked["version"])
    return revoked


@pytest.mark.parametrize("kind", ["organization", "workspace"])
async def test_manage_links(service: SimpleNamespace, kind: str) -> None:
    await pause_sweeps(service)
    scope = getattr(service, kind)
    other = service.workspace if kind == "organization" else service.organization
    client = service.client
    assert (await client.post(f"{scope}/invite-links", json={"role": "missing"})).status_code == 400
    item, token = await create_link(client, scope, "admin")
    second, _ = await create_link(client, scope, "builder")
    assert item["role"] == "admin" and item["created_by_id"] == service.tenant.principal_id
    assert item["workspace_id"] == (service.tenant.workspace_id if kind == "workspace" else None)
    first_page = (await client.get(f"{scope}/invite-links", params={"limit": 1})).json()
    next_page = (await client.get(f"{scope}/invite-links", params={"cursor": first_page["next_cursor"]})).json()
    listed = first_page["items"] + next_page["items"]
    assert sorted(entry["id"] for entry in listed) == sorted([item["id"], second["id"]])
    assert all("token_hash" not in entry and "invite_url" not in entry for entry in listed)
    assert (await client.get(f"{other}/invite-links")).json()["items"] == []
    suffix = f"/invite-links/{item['id']}/revoke"
    assert (await client.post(other + suffix, headers=if_match(item))).status_code == 404
    assert (await client.post(scope + suffix)).status_code == 428
    revoked = await revoke(client, scope, item)
    assert revoked["version"] == item["version"] + 1
    assert (await client.post(scope + suffix, headers=if_match(item))).status_code == 412
    assert_conflict(await client.post(scope + suffix, headers=if_match(revoked)), "revoked")
    async with short_session(service.runtime.storage) as session:
        row = await session.get_one(InviteLinkRow, item["id"])
        assert row.token_hash == secret_hash(token)
        lifetime = (row.expires_at - row.created_at).total_seconds()
        assert 0 <= lifetime - service.runtime.settings.auth.invitation_seconds <= 2
        events = dict(
            (
                await session.execute(
                    select(AuditEventRow.action, AuditEventRow.details).where(AuditEventRow.target_id == row.id)
                )
            )
            .tuples()
            .all()
        )
    assert events == {"invite_link.create": {"role": "admin"}, "invite_link.revoke": {}}


async def test_session_only_creation_and_redeem(service: SimpleNamespace) -> None:
    key = await service.client.post(
        "/api/v1/users/me/keys", json={"workspace_id": service.tenant.workspace_id, "name": "workspace key"}
    )
    assert key.status_code == 201, key.text
    bearer = {"Authorization": f"Bearer {key.json()['secret']}"}
    item, token = await create_link(service.client, service.workspace)
    for path, body in (
        (f"{service.workspace}/invite-links", {"role": "admin"}),
        (action(item, "redeem"), {"token": token}),
    ):
        denied = await service.client.post(path, json=body, headers=bearer)
        assert (
            denied.status_code == 403 and denied.json()["error"]["message"] == "This operation requires a login session"
        )
    async with new_client(service) as anonymous:
        assert (await anonymous.post(action(item, "redeem"), json={"token": token})).status_code == 401
    for headers in ({"X-CSRF-Token": ""}, {"Origin": "https://other.example.com"}):
        assert (
            await service.client.post(action(item, "redeem"), json={"token": token}, headers=headers)
        ).status_code == 403


async def test_register_multiple_users_and_keep_existing_credentials(service: SimpleNamespace) -> None:
    item, token = await create_link(service.client, service.workspace, "builder")
    path = action(item, "register")
    body = {"token": token, "password": MEMBER_PASSWORD}
    users = []
    for email in ("Alice@Example.com", "bob@example.com"):
        async with new_client(service) as guest:
            signed_in = await guest.post(path, json={**body, "email": email, "name": "New member"})
            assert signed_in.status_code == 200 and signed_in.headers["cache-control"] == "no-store"
            assert signed_in.json()["csrf_token"]
            assert session_cookie(service.runtime.settings) in guest.cookies
            profile = (await guest.get("/api/v1/users/me")).json()
            assert (profile["email"], profile["name"]) == (email.lower(), "New member")
            assert (await guest.get(service.workspace)).json()["permissions"] == ["read", "run", "write"]
            users.append(profile["id"])
    async with new_client(service) as guest:
        registered = await guest.post(path, json={**body, "email": ADMIN.upper()})
        assert_conflict(registered, "email_registered")
        assert registered.headers["cache-control"] == "no-store" and "set-cookie" not in registered.headers
        assert (await guest.post("/api/v1/auth/login", json={"email": ADMIN, "password": PASSWORD})).status_code == 200
    async with short_session(service.runtime.storage) as session:
        events = list(await session.scalars(select(AuditEventRow).where(AuditEventRow.actor_id.in_(users))))
    for user in users:
        grant = next(event for event in events if event.action == "grant.create" and event.actor_id == user)
        assert grant.details["invite_link_id"] == item["id"] and grant.details["invited_by_id"] == item["created_by_id"]
        event = next(event for event in events if event.action == "invite_link.redeem" and event.actor_id == user)
        assert event.target_id == item["id"] and event.details == {"mode": "register", "principal_id": user}


async def test_invalid_links_do_not_hash_passwords(service: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    await pause_sweeps(service)
    item, token = await create_link(service.client, service.workspace)
    expired, expired_token = await create_link(service.client, service.workspace)
    await revoke(service.client, service.workspace, item)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(InviteLinkRow, expired["id"])
        row.expires_at = await now(session) - timedelta(seconds=1)
    hashing = AsyncMock()
    monkeypatch.setattr(invite_links, "hash_password", hashing)
    body = {"email": "guest@example.com", "password": MEMBER_PASSWORD}
    async with new_client(service) as guest:
        for path, supplied in (
            (action(item, "register"), {}),
            (action(item, "register"), {"token": "wrong"}),
            (action({"id": "inl_missing"}, "register"), {"token": token}),
        ):
            assert (await guest.post(path, json=body | supplied)).status_code == 404
        assert (
            await guest.post(
                action(item, "register"), json=body | {"token": token}, headers={"Origin": "https://other.example.com"}
            )
        ).status_code == 403
        assert_conflict(await guest.post(action(item, "register"), json=body | {"token": token}), "revoked")
        assert_conflict(await guest.post(action(expired, "register"), json=body | {"token": expired_token}), "expired")
    assert hashing.await_count == 0
    assert_conflict(await service.client.post(action(item, "redeem"), json={"token": token}), "revoked")
    assert_conflict(await service.client.post(action(expired, "redeem"), json={"token": expired_token}), "expired")


async def test_rate_limits_use_peer_and_normalized_email_not_link_id(
    service: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = service.runtime
    settings = runtime.settings.model_copy(update={"auth": runtime.settings.auth.model_copy(update={"login_limit": 2})})
    monkeypatch.setattr(service.app.state, "runtime", replace(runtime, settings=settings))
    item, token = await create_link(service.client, service.workspace)
    path = action(item, "register")
    async with AsyncExitStack() as stack:
        guests = [
            await stack.enter_async_context(
                httpx2.AsyncClient(
                    transport=httpx2.ASGITransport(app=service.app, client=(peer, 1000)),
                    base_url="https://service.test",
                )
            )
            for peer in ("192.0.2.1", "192.0.2.2", "192.0.2.3")
        ]
        body = {"password": MEMBER_PASSWORD, "token": "wrong"}
        for email in ("Blocked@Example.com", "blocked@example.com"):
            assert (await guests[0].post(path, json=body | {"email": email})).status_code == 404
        assert (await guests[0].post(path, json=body | {"email": "peer@example.com"})).status_code == 429
        assert (await guests[1].post(path, json=body | {"email": "blocked@EXAMPLE.com"})).status_code == 429
        result = await guests[2].post(path, json=body | {"email": "new@example.com", "token": token})
        assert result.status_code == 200, result.text


async def test_rechecks_link_after_hashing(service: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    await pause_sweeps(service)
    item, token = await create_link(service.client, service.workspace)

    async def revoke_while_hashing(_: str) -> str:
        await revoke(service.client, service.workspace, item)
        return "unused hash"

    monkeypatch.setattr(invite_links, "hash_password", revoke_while_hashing)
    async with new_client(service) as guest:
        denied = await guest.post(
            action(item, "register"), json={"token": token, "email": "guest@example.com", "password": MEMBER_PASSWORD}
        )
    assert_conflict(denied, "revoked")


async def test_inviter_must_still_administer_the_scope(service: SimpleNamespace) -> None:
    async with AsyncExitStack() as stack:
        deputy = await join(service, stack, "deputy@example.com", "admin", scope=service.organization)
        item, token = await create_link(deputy, service.workspace)
        grants_url = f"{service.organization}/grants"
        [deputy_grant] = [
            g
            for g in (await service.client.get(grants_url)).json()["items"]
            if g["principal"]["email"] == "deputy@example.com"
        ]
        assert (await service.client.delete(f"{grants_url}/{deputy_grant['id']}")).status_code == 204
        guest = await stack.enter_async_context(new_client(service))
        denied = await guest.post(
            action(item, "register"), json={"token": token, "email": "guest@example.com", "password": MEMBER_PASSWORD}
        )
        assert_conflict(denied, "inviter_lost_authority")
        assert_conflict(
            await service.client.post(action(item, "redeem"), json={"token": token}), "inviter_lost_authority"
        )
    async with short_session(service.runtime.storage) as session:
        assert await session.scalar(select(PrincipalRow).where(PrincipalRow.email == "guest@example.com")) is None


async def test_redeem_never_changes_existing_grants(service: SimpleNamespace) -> None:
    organization_link, org_token = await create_link(service.client, service.organization, "builder")
    workspace_link, workspace_token = await create_link(service.client, service.workspace, "builder")
    async with AsyncExitStack() as stack:
        for item, token in ((organization_link, org_token), (workspace_link, workspace_token)):
            result = await service.client.post(action(item, "redeem"), json={"token": token})
            assert result.status_code == 200 and result.json()["status"] == "already_member"
        [admin] = (await service.client.get(f"{service.organization}/grants")).json()["items"]
        assert admin["role"] == "admin"

        exact = await join(service, stack, "workspace-viewer@example.com", "viewer")
        result = await exact.post(action(workspace_link, "redeem"), json={"token": workspace_token})
        assert result.status_code == 200 and result.json()["status"] == "already_member"
        assert (await exact.get(service.workspace)).json()["permissions"] == ["read"]

        inherited = await join(service, stack, "org-viewer@example.com", "viewer", scope=service.organization)
        result = await inherited.post(action(workspace_link, "redeem"), json={"token": workspace_token})
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        assert result.json() == {
            "organization_id": service.tenant.organization_id,
            "workspace_id": service.tenant.workspace_id,
            "role": "builder",
            "status": "joined",
        }
        actor = (await inherited.get("/api/v1/users/me")).json()["id"]
        assert (await inherited.get(service.workspace)).json()["permissions"] == ["read", "run", "write"]
        assert (await inherited.post(action(workspace_link, "redeem"), json={"token": workspace_token})).json()[
            "status"
        ] == "already_member"
    async with short_session(service.runtime.storage) as session:
        events = list(await session.scalars(select(AuditEventRow).where(AuditEventRow.action == "invite_link.redeem")))
        grant_events = list(await session.scalars(select(AuditEventRow).where(AuditEventRow.action == "grant.create")))
    [event] = events
    assert event.actor_id == actor and event.details == {"mode": "redeem", "principal_id": actor}
    [grant_event] = [event for event in grant_events if event.details.get("invite_link_id") is not None]
    assert grant_event.actor_id == actor and grant_event.details["invite_link_id"] == workspace_link["id"]


async def test_workspace_read_does_not_cover_an_organization_viewer_link(service: SimpleNamespace) -> None:
    second = await service.client.post(f"{service.organization}/workspaces", json={"name": "Second"})
    assert second.status_code == 201, second.text
    second_path = f"/api/v1/workspaces/{second.json()['id']}"
    item, token = await create_link(service.client, service.organization, "viewer")
    async with AsyncExitStack() as stack:
        member = await join(service, stack, "workspace-only@example.com", "viewer")
        assert (await member.get(second_path)).status_code == 403
        result = await member.post(action(item, "redeem"), json={"token": token})
        assert result.status_code == 200 and result.json()["status"] == "joined"
        assert (await member.get(second_path)).json()["permissions"] == ["read"]


async def test_external_grant_sources_require_a_preexisting_session_for_links(serve) -> None:  # type: ignore[no-untyped-def]
    email = "directory-member@example.com"

    class Directory:
        scope: tuple[str, str] | None = None

        async def grants_for(self, principal: Principal) -> tuple[RoleGrant, ...]:
            if self.scope is not None and principal.email == email:
                return (RoleGrant(*self.scope, "runner"),)
            return ()

    directory = Directory()
    distribution = OSS.extend(Distribution(name="directory-test", grant_sources=(directory,)))
    async with serve(distribution=distribution) as service, AsyncExitStack() as stack:
        directory.scope = (service.tenant.organization_id, service.tenant.workspace_id)
        item, token = await create_link(service.client, service.workspace, "viewer")
        async with new_client(service) as guest:
            denied = await guest.post(
                action(item, "register"), json={"token": token, "email": email, "password": MEMBER_PASSWORD}
            )
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "forbidden"
        assert "set-cookie" not in denied.headers
        async with short_session(service.runtime.storage) as session:
            assert await session.scalar(select(PrincipalRow.id).where(PrincipalRow.email == email)) is None

        member = await join(service, stack, email, "viewer", scope=service.organization)
        result = await member.post(action(item, "redeem"), json={"token": token})
        assert result.status_code == 200 and result.json()["status"] == "already_member"
        assert (await member.get(service.workspace)).json()["permissions"] == ["read", "run"]
        member_id = (await member.get("/api/v1/users/me")).json()["id"]
        async with short_session(service.runtime.storage) as session:
            assert list(
                await session.scalars(select(GrantRow.workspace_id).where(GrantRow.principal_id == member_id))
            ) == [None]


async def test_sourced_grants_keep_their_role_and_surface_dependency_unavailability(
    service: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, tenant = service.runtime, service.tenant
    async with AsyncExitStack() as stack:
        member = await join(service, stack, "sourced@example.com", "viewer", scope=service.organization)
        member_id = (await member.get("/api/v1/users/me")).json()["id"]
        item, token = await create_link(service.client, service.workspace, "builder")
        available = True

        class Source:
            async def grants_for(self, principal: Principal) -> tuple[RoleGrant, ...]:
                if principal.id == member_id:
                    return (RoleGrant(tenant.organization_id, tenant.workspace_id, "viewer"),)
                if not available and principal.id == tenant.principal_id:
                    raise ServiceError("unavailable", "Grant source unavailable")
                return ()

        access = replace(runtime.access, sources=(Source(),))
        monkeypatch.setattr(service.app.state, "runtime", replace(runtime, access=access))
        result = await member.post(action(item, "redeem"), json={"token": token})
        assert result.status_code == 200 and result.json()["status"] == "already_member"
        available = False
        unavailable = await member.post(action(item, "redeem"), json={"token": token})
        assert unavailable.status_code == 503 and unavailable.json()["error"]["code"] == "unavailable"
    async with short_session(runtime.storage) as session:
        assert list(await session.scalars(select(GrantRow.workspace_id).where(GrantRow.principal_id == member_id))) == [
            None
        ]


async def test_oidc_only_sessions_can_manage_and_redeem_without_overriding_sso(
    service: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = await service.client.post(f"{service.organization}/workspaces", json={"name": "Second"})
    assert second.status_code == 201, second.text
    second_path = f"/api/v1/workspaces/{second.json()['id']}"
    runtime, tenant = service.runtime, service.tenant
    provider = PROVIDER.model_copy(
        update={
            "role_rules": [
                OIDCRoleRule(organization_id=tenant.organization_id, role="admin", match={"role": "admins"}),
                OIDCRoleRule(workspace_id=tenant.workspace_id, role="viewer", match={"role": "users"}),
            ]
        }
    )
    settings = runtime.settings.model_copy(
        update={"auth": Authentication(password_enabled=False, oidc=OIDC(providers={"team": provider}))}
    )
    monkeypatch.setattr(service.app.state, "runtime", replace(runtime, settings=settings))

    async def sign_in(client: httpx2.AsyncClient, name: str, grant: OIDCGrantSpec) -> str:
        result = await oidc.sign_in(
            runtime.storage, runtime.access, settings, "team", provider, oidc.Identity(name, name, None, (grant,))
        )
        client.cookies.set(session_cookie(settings), result.secret)
        client.headers["x-csrf-token"] = result.csrf_token
        return result.principal.id

    async with new_client(service) as admin, new_client(service) as member:
        await sign_in(admin, "Admin", OIDCGrantSpec(organization_id=tenant.organization_id, role="admin"))
        member_id = await sign_in(member, "Member", OIDCGrantSpec(workspace_id=tenant.workspace_id, role="viewer"))
        exact, exact_token = await create_link(admin, service.workspace, "admin")
        fresh, fresh_token = await create_link(admin, second_path, "runner")
        assert (
            await member.post(
                action(fresh, "register"),
                json={"token": fresh_token, "email": "new@example.com", "password": MEMBER_PASSWORD},
            )
        ).status_code == 403
        unchanged = await member.post(action(exact, "redeem"), json={"token": exact_token})
        assert unchanged.json()["status"] == "already_member"
        assert (await member.get(service.workspace)).json()["permissions"] == ["read"]
        joined = await member.post(action(fresh, "redeem"), json={"token": fresh_token})
        assert joined.json()["status"] == "joined"
        assert (await member.get(second_path)).json()["permissions"] == ["read", "run"]
    async with short_session(runtime.storage) as session:
        [manual_workspace] = list(
            await session.scalars(select(GrantRow.workspace_id).where(GrantRow.principal_id == member_id))
        )
    assert manual_workspace == second.json()["id"]


async def test_archive_and_bounded_expiry_sweep(service: SimpleNamespace) -> None:
    await pause_sweeps(service)
    workspace = (await service.client.get(service.workspace)).json()
    archived, token = await create_link(service.client, service.workspace)
    expired, _ = await create_link(service.client, service.organization)
    active, _ = await create_link(service.client, service.organization)
    storage = service.runtime.storage
    async with transaction(storage) as session:
        row = await session.get_one(InviteLinkRow, expired["id"])
        row.expires_at = await now(session) - timedelta(seconds=1)
    response = await service.client.post(f"{service.workspace}/archive", headers=if_match(workspace))
    assert response.status_code == 200, response.text
    assert (await service.client.post(f"{service.workspace}/invite-links", json={"role": "viewer"})).status_code == 422
    [revoked] = (await service.client.get(f"{service.workspace}/invite-links")).json()["items"]
    assert revoked["id"] == archived["id"] and revoked["revoked_at"] == response.json()["archived_at"]
    again = await service.client.post(
        f"{service.workspace}/invite-links/{revoked['id']}/revoke", headers=if_match(revoked)
    )
    assert_conflict(again, "revoked")
    assert_conflict(await service.client.post(action(revoked, "redeem"), json={"token": token}), "revoked")
    async with short_session(storage) as session:
        event = await session.scalar(select(AuditEventRow).where(AuditEventRow.action == "workspace.archive"))
        assert event and event.details["revoked_invite_links"] == 1
    assert await expire_credentials(storage, limit=1) == 1
    assert await expire_credentials(storage, limit=1) == 1
    assert await expire_credentials(storage, limit=1) == 0
    async with short_session(storage) as session:
        assert list(await session.scalars(select(InviteLinkRow.id))) == [active["id"]]
    assert (await service.client.post(action(revoked, "redeem"), json={"token": token})).status_code == 404

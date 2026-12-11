"""Reusable grant links scoped to an organization or workspace."""

import hmac
from datetime import timedelta

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.audit import record
from a13n_service.infra.crypto import secret_hash
from a13n_service.infra.db import Storage, lock, now, short_session, transaction, violated_constraint
from a13n_service.infra.errors import ServiceError, conflict, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.settings import Settings
from a13n_service.tenancy.access import (
    Access,
    AdminPath,
    administering,
    lock_organization,
    principal_for,
    require_login_session,
)
from a13n_service.tenancy.authenticate import Login, open_session, session_csrf
from a13n_service.tenancy.authorize import Principal, Scope, allowed_verbs
from a13n_service.tenancy.credentials import hash_password, new_secret, set_password
from a13n_service.tenancy.grants import add_grant
from a13n_service.tenancy.mail import link
from a13n_service.tenancy.schemas import (
    InviteLink,
    InviteLinkCreate,
    InviteLinkPage,
    InviteLinkReceipt,
    InviteLinkRedeemResult,
    InviteLinkRegister,
)
from a13n_service.tenancy.tables import InviteLinkRow, PrincipalRow


async def list_invite_links(
    storage: Storage, access: Access, actor: Principal, path: AdminPath, *, limit: int, cursor: str | None
) -> InviteLinkPage:
    async with administering(storage, access, actor, path, action="invite_link.list", reading=True) as (session, scope):
        rows, next_cursor = await cursors.id_page(
            session,
            select(InviteLinkRow).where(
                InviteLinkRow.organization_id == scope.organization_id,
                InviteLinkRow.workspace_id.is_not_distinct_from(scope.workspace_id),
            ),
            InviteLinkRow.id,
            kind="invite_links",
            owner=scope.workspace_id or scope.organization_id,
            cursor=cursor,
            limit=limit,
        )
    return InviteLinkPage(items=[InviteLink.model_validate(row) for row in rows], next_cursor=next_cursor)


async def create_invite_link(
    storage: Storage, access: Access, settings: Settings, actor: Principal, path: AdminPath, body: InviteLinkCreate
) -> InviteLinkReceipt:
    require_login_session(actor)
    token = new_secret()
    async with administering(storage, access, actor, path, action="invite_link.create") as (session, scope):
        access.check_role(body.role)
        row = InviteLinkRow(
            id=new_object_id("inl"),
            organization_id=scope.organization_id,
            workspace_id=scope.workspace_id,
            role=body.role,
            token_hash=secret_hash(token),
            created_by_id=actor.id,
            expires_at=await now(session) + timedelta(seconds=settings.auth.invitation_seconds),
        )
        session.add(row)
        await session.flush()
        record(
            session,
            scope,
            actor_id=actor.id,
            action="invite_link.create",
            target_kind="invite_link",
            target_id=row.id,
            details={"role": row.role},
        )
        return InviteLinkReceipt(
            invite_link=InviteLink.model_validate(row),
            invite_url=link(settings.server.public_url, f"/join/{row.id}", token),
        )


async def revoke_invite_link(
    storage: Storage, access: Access, actor: Principal, path: AdminPath, link_id: str, *, if_match: str | None
) -> InviteLink:
    async with administering(storage, access, actor, path, action="invite_link.revoke", require_active=False) as (
        session,
        scope,
    ):
        row = await lock(session, InviteLinkRow, link_id)
        if row is None or (row.organization_id, row.workspace_id) != (scope.organization_id, scope.workspace_id):
            raise not_found("invite_link", link_id)
        require_match(if_match, row.id, row.version)
        if row.revoked_at is not None:
            raise conflict("invite_link", row.id, "revoked")
        row.revoked_at = await now(session)
        await session.flush()
        await session.refresh(row)
        record(
            session, scope, actor_id=actor.id, action="invite_link.revoke", target_kind="invite_link", target_id=row.id
        )
        return InviteLink.model_validate(row)


async def register(
    storage: Storage, access: Access, settings: Settings, link_id: str, body: InviteLinkRegister
) -> Login:
    if access.sources:
        raise ServiceError(
            "forbidden", "Shareable link registration is unavailable when external grant sources are enabled"
        )
    organization_id = await _link_organization(storage, link_id, body.token)
    password_hash = await hash_password(body.password.get_secret_value())
    try:
        async with transaction(storage) as session:
            row = await _lock_redeemable(session, access, organization_id, link_id, body.token)
            principal = PrincipalRow(
                id=new_object_id("usr"), kind="user", email=body.email, name=body.name or body.email.split("@")[0]
            )
            session.add(principal)
            await session.flush()
            await set_password(session, principal.id, password_hash)
            await _grant(session, row, principal, mode="register")
            secret = await open_session(session, principal.id, seconds=settings.auth.session_seconds)
            recipient = await principal_for(session, access, principal.id)
    except IntegrityError as error:
        if violated_constraint(error) == "uq_principals_email":
            raise conflict("invite_link", link_id, "email_registered") from None
        raise
    return Login(recipient, secret, session_csrf(secret))


async def redeem(
    storage: Storage, access: Access, actor: Principal, link_id: str, token: SecretStr | None
) -> InviteLinkRedeemResult:
    require_login_session(actor)
    organization_id = await _link_organization(storage, link_id, token)
    async with transaction(storage) as session:
        row = await _lock_redeemable(session, access, organization_id, link_id, token)
        recipient = await principal_for(session, access, actor.id, share=True)
        scope = Scope(row.organization_id, row.workspace_id)
        exact_grant = any(
            (grant.organization_id, grant.workspace_id) == (scope.organization_id, scope.workspace_id)
            for grant in recipient.grants
        )
        inherited = scope.workspace_id is not None and access.roles[row.role] <= allowed_verbs(recipient, scope)
        if exact_grant or inherited:
            status = "already_member"
        else:
            await _grant(session, row, await session.get_one(PrincipalRow, recipient.id), mode="redeem")
            status = "joined"
        return InviteLinkRedeemResult(
            organization_id=scope.organization_id, workspace_id=scope.workspace_id, role=row.role, status=status
        )


async def _link_organization(storage: Storage, link_id: str, token: SecretStr | None) -> str:
    async with short_session(storage) as session:
        row = await _verify_live(session, await session.get(InviteLinkRow, link_id), link_id, token)
        return row.organization_id


async def _verify_live(
    session: AsyncSession, row: InviteLinkRow | None, link_id: str, token: SecretStr | None
) -> InviteLinkRow:
    if row is None or token is None or not hmac.compare_digest(row.token_hash, secret_hash(token.get_secret_value())):
        raise not_found("invite_link", link_id)
    if row.revoked_at is not None:
        raise conflict("invite_link", row.id, "revoked")
    if row.expires_at <= await now(session):
        raise conflict("invite_link", row.id, "expired")
    return row


async def _lock_redeemable(
    session: AsyncSession, access: Access, organization_id: str, link_id: str, token: SecretStr | None
) -> InviteLinkRow:
    await lock_organization(session, organization_id)
    row = await _verify_live(session, await lock(session, InviteLinkRow, link_id), link_id, token)
    scope = Scope(row.organization_id, row.workspace_id)
    try:
        creator = await principal_for(session, access, row.created_by_id, share=True)
    except ServiceError as error:
        if error.code not in {"unauthenticated", "forbidden"}:
            raise
        raise conflict("invite_link", row.id, "inviter_lost_authority") from error
    if "admin" not in allowed_verbs(creator, scope):
        raise conflict("invite_link", row.id, "inviter_lost_authority")
    access.check_role(row.role)
    return row


async def _grant(session: AsyncSession, row: InviteLinkRow, principal: PrincipalRow, *, mode: str) -> None:
    scope = Scope(row.organization_id, row.workspace_id)
    await add_grant(
        session,
        principal,
        scope,
        row.role,
        actor_id=principal.id,
        details={"invite_link_id": row.id, "invited_by_id": row.created_by_id},
    )
    record(
        session,
        scope,
        actor_id=principal.id,
        action="invite_link.redeem",
        target_kind="invite_link",
        target_id=row.id,
        details={"principal_id": principal.id, "mode": mode},
    )

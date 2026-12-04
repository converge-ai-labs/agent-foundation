"""Workspace administrators choose which connections a service account can call directly."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.audit import record
from a13n_service.infra.errors import not_found
from a13n_service.resources.connections.tables import ConnectionRow
from a13n_service.resources.providers.tables import ConnectorProviderRow
from a13n_service.resources.rows import find_row
from a13n_service.resources.runtime import Runtime
from a13n_service.tenancy.access import administering_workspace, require_login_session
from a13n_service.tenancy.authorize import Principal
from a13n_service.tenancy.service_accounts import lock_service_account
from a13n_service.tenancy.tables import AccountConnectionRow, PrincipalRow

type AccessMode = Literal["all", "limited", "none"]


class ConnectionAccess(BaseModel):
    connection_id: str
    name: str
    created_at: datetime
    access: AccessMode


class ConnectionAccessPage(BaseModel):
    items: list[ConnectionAccess]
    next_cursor: str | None


class ConnectionAccessUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    allowed: bool


def _mode(override: bool | None, configured: tuple[str, ...]) -> AccessMode:
    if override is None:
        return "limited" if configured else "none"
    return "all" if override else "none"


async def permits(session: AsyncSession, runtime: Runtime, account_id: str, connection_id: str, tool: str) -> bool:
    override = await session.get(AccountConnectionRow, (account_id, connection_id))
    if override is not None:
        return override.allowed
    return tool in runtime.settings.providers.direct_tool_grants.get(account_id, {}).get(connection_id, ())


async def list_access(
    runtime: Runtime, actor: Principal, ws: str, account_id: str, *, limit: int, cursor: str | None, ready_only: bool
) -> ConnectionAccessPage:
    async with administering_workspace(
        runtime.storage, runtime.access, actor, ws, action="service_account.connections.read", reading=True
    ) as (session, scope):
        account = await session.scalar(
            select(PrincipalRow.id).where(
                PrincipalRow.id == account_id,
                PrincipalRow.kind == "service_account",
                PrincipalRow.home_workspace_id == ws,
            )
        )
        if not account:
            raise not_found("service_account", account_id)
        kind = "ready_service_account_connections" if ready_only else "service_account_connections"
        after = cursors.id_position(cursor, kind, account_id)
        query = (
            select(ConnectionRow.id, ConnectionRow.name, ConnectionRow.created_at, AccountConnectionRow.allowed)
            .outerjoin(
                AccountConnectionRow,
                and_(
                    AccountConnectionRow.account_id == account_id,
                    AccountConnectionRow.connection_id == ConnectionRow.id,
                ),
            )
            .where(ConnectionRow.workspace_id == scope.workspace_id, ConnectionRow.id > after)
        )
        if ready_only:
            enabled_providers = select(ConnectorProviderRow.id).where(
                ConnectorProviderRow.workspace_id == ws, ConnectorProviderRow.enabled
            )
            query = query.where(
                ConnectionRow.status == "ready",
                ConnectionRow.enabled,
                ~ConnectionRow.archived,
                ConnectionRow.connector_provider_id.is_(None)
                | ConnectionRow.connector_provider_id.in_(enabled_providers),
            )
        rows = (await session.execute(query.order_by(ConnectionRow.id).limit(limit + 1))).all()
        configured = runtime.settings.providers.direct_tool_grants.get(account_id, {})
        items = [
            ConnectionAccess(
                connection_id=cid, name=name, created_at=created_at, access=_mode(allowed, configured.get(cid, ()))
            )
            for cid, name, created_at, allowed in rows[:limit]
        ]
        return ConnectionAccessPage(
            items=items,
            next_cursor=cursors.encode(kind, account_id, items[-1].connection_id) if len(rows) > limit else None,
        )


async def set_access(
    runtime: Runtime, actor: Principal, ws: str, account_id: str, connection_id: str, allowed: bool
) -> ConnectionAccess:
    require_login_session(actor)
    action = "service_account.connections.update"
    async with administering_workspace(
        runtime.storage, runtime.access, actor, ws, action=action, require_active=allowed
    ) as (session, scope):
        await lock_service_account(session, scope, account_id)
        connection = await find_row(session, actor, ConnectionRow, scope, connection_id, "read", lock=True)
        row = await session.get(AccountConnectionRow, (account_id, connection_id))
        configured = runtime.settings.providers.direct_tool_grants.get(account_id, {}).get(connection_id, ())
        before = _mode(row.allowed if row else None, configured)
        after = _mode(allowed, ())
        if before != after:
            if row is None:
                session.add(AccountConnectionRow(account_id=account_id, connection_id=connection_id, allowed=allowed))
            else:
                row.allowed = allowed
            record(
                session,
                scope,
                actor_id=actor.id,
                action=action,
                target_kind="service_account",
                target_id=account_id,
                details={"connection_id": connection_id, "access": after},
            )
        return ConnectionAccess(
            connection_id=connection_id, name=connection.name, created_at=connection.created_at, access=after
        )

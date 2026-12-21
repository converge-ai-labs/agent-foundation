"""PostgreSQL session and transaction behavior."""

import pytest
from a13n_service.infra.db import Storage, now, transaction
from a13n_service.tenancy.bootstrap import Bootstrapped
from a13n_service.tenancy.tables import WorkspaceRow
from sqlalchemy import select


@pytest.mark.anyio
async def test_database_clock_does_not_flush_pending_changes(storage: Storage, stored_tenant: Bootstrapped) -> None:
    async with transaction(storage) as session:
        workspace = await session.get_one(WorkspaceRow, stored_tenant.workspace_id)
        original = workspace.name
        workspace.name = f"{original} renamed"
        await now(session)
        # Read through the connection so the observation itself cannot autoflush.
        connection = await session.connection()
        name = select(WorkspaceRow.name).where(WorkspaceRow.id == workspace.id)
        assert await connection.scalar(name) == original
        await session.flush()
        assert await connection.scalar(name) == workspace.name

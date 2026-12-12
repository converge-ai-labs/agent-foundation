"""Workspace authorization and durable state transitions for managed gateways."""

from datetime import timedelta
from hashlib import sha256
from secrets import token_hex, token_urlsafe
from typing import cast
from urllib.parse import urlsplit

from packaging.version import Version
from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra import cursors
from a13n_service.infra.audit import record
from a13n_service.infra.crypto import SecretLocation
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError, conflict, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.environment import envd_policy
from a13n_service.providers.environment.envd_release import VERSION as ENVD_VERSION
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.resources.rows import audit_row, record_update
from a13n_service.runs.environments.provider_connections import _references
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import canonical_json
from a13n_service.tenancy.access import refuse_archived, workspace_scope
from a13n_service.tenancy.authorize import Principal, WorkspaceScope
from a13n_service.tenancy.cloudflare_deployments import DeploymentRow
from a13n_service.tenancy.tables import WorkspaceRow

from .remote import GATEWAY_REVISION, current_worker_digest
from .schemas import (
    Deployment,
    DeploymentCreate,
    DeploymentList,
    DeploymentOperation,
    DeploymentRetry,
    DeploymentStatus,
    DeploymentUpgrade,
    UpgradeTarget,
)

CLEANUP = ("smoke", "application", "namespace", "worker", "image")
OPERATION_STATUS = {"deploy": "deploying", "upgrade": "upgrading", "retire": "retiring"}
ACTIVE = tuple(OPERATION_STATUS.values())
MAX_ATTEMPTS = 6
LEASE = timedelta(minutes=8)


def location(row: DeploymentRow, column: str) -> SecretLocation:
    return SecretLocation(row.organization_id, row.__tablename__, column, row.id)


def service_origin(runtime: Runtime) -> str | None:
    url = urlsplit(runtime.settings.server.public_url)
    return f"https://{url.netloc}" if url.scheme == "https" else None


def image_envd_version(image: str) -> str | None:
    return None if "@" in image else image.rsplit(":", 1)[1].removesuffix("-slim")


def target_fingerprint(runtime: Runtime) -> str:
    target = (
        runtime.settings.provisioning.cloudflare.image,
        GATEWAY_REVISION,
        current_worker_digest(),
        service_origin(runtime),
    )
    return sha256(canonical_json(target)).hexdigest()


def upgrade_availability(runtime: Runtime, row: DeploymentRow) -> tuple[bool, bool]:
    image = runtime.settings.provisioning.cloudflare.image
    target = image_envd_version(image)
    uploaded_version = row.resources.get("uploaded_envd_version") or row.envd_version
    if target is None:
        envd = image != row.source_image and uploaded_version in {None, ENVD_VERSION}
    else:
        envd = envd_policy.update_required(row.envd_version, target) and (
            uploaded_version is None or Version(target) >= Version(uploaded_version)
        )
    if GATEWAY_REVISION < max(row.gateway_revision, row.resources.get("uploaded_gateway_revision", 0)):
        return False, False
    worker = row.gateway_revision < GATEWAY_REVISION or (
        row.gateway_revision == GATEWAY_REVISION
        and (row.worker_digest != current_worker_digest() or row.service_origin != service_origin(runtime))
    )
    return worker, envd


def view(runtime: Runtime, row: DeploymentRow) -> Deployment:
    available = runtime.settings.provisioning.cloudflare.enabled
    worker, envd = upgrade_availability(runtime, row)
    return Deployment(
        id=row.id,
        version=row.version,
        provider_id=row.provider_id,
        name=row.name,
        account_id=row.account_id,
        worker_name=row.worker_name,
        source_image=row.source_image,
        status=cast(DeploymentStatus, row.status),
        operation=cast(DeploymentOperation, row.operation),
        created_at=row.created_at,
        updated_at=row.updated_at,
        attempts=row.attempts,
        max_attempts=MAX_ATTEMPTS,
        due_at=row.due_at,
        in_flight=row.claim is not None,
        envd_version=row.envd_version,
        target_envd_version=image_envd_version(runtime.settings.provisioning.cloudflare.image),
        envd_update_available=available and envd,
        gateway_revision=row.gateway_revision,
        target_gateway_revision=GATEWAY_REVISION,
        target_fingerprint=target_fingerprint(runtime),
        worker_update_available=available and worker,
        upgrade_target=cast(UpgradeTarget | None, row.upgrade_target),
        cancel_requested=row.cancel_requested,
        stage=row.stage,
        endpoint=row.resources.get("endpoint"),
        error=row.error,
        cleanup={
            key: "not_created"
            if row.resources.get(f"removed_{key}") == "not_created"
            else "removed"
            if row.resources.get(f"removed_{key}")
            else "pending"
            for key in CLEANUP
        },
    )


def audit(session: AsyncSession, row: DeploymentRow, action: str, actor: Principal | None = None) -> None:
    record(
        session,
        WorkspaceScope(row.organization_id, row.workspace_id),
        actor_id=actor.id if actor else None,
        action=action,
        target_kind=row.KIND,
        target_id=row.id,
    )


def require_enabled(runtime: Runtime) -> None:
    if not runtime.settings.provisioning.cloudflare.enabled:
        raise ServiceError("unavailable", "Managed Cloudflare deployment is disabled on this Service")


async def list_deployments(
    runtime: Runtime, actor: Principal, workspace_id: str, *, limit: int, cursor: str | None
) -> DeploymentList:
    async with short_session(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "admin")
        rows, next_cursor = await cursors.keyset_page(
            session,
            select(DeploymentRow).where(DeploymentRow.workspace_id == workspace_id, DeploymentRow.status != "retired"),
            (DeploymentRow.created_at, DeploymentRow.id),
            kind="cloudflare_deployments",
            owner=workspace_id,
            cursor=cursor,
            limit=limit,
            newest_first=True,
        )
        return DeploymentList(
            available=runtime.settings.provisioning.cloudflare.enabled,
            items=[view(runtime, row) for row in rows],
            next_cursor=next_cursor,
        )


async def find(session: AsyncSession, workspace_id: str, deployment_id: str, *, lock: bool = False) -> DeploymentRow:
    query = select(DeploymentRow).where(DeploymentRow.workspace_id == workspace_id, DeploymentRow.id == deployment_id)
    if lock:
        query = query.with_for_update()
    row = await session.scalar(query)
    if row is None:
        raise not_found(DeploymentRow.KIND, deployment_id)
    return row


async def get_deployment(runtime: Runtime, actor: Principal, workspace_id: str, deployment_id: str) -> Deployment:
    async with short_session(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "admin")
        return view(runtime, await find(session, workspace_id, deployment_id))


async def create(runtime: Runtime, actor: Principal, workspace_id: str, body: DeploymentCreate) -> Deployment:
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "admin")
        query = select(DeploymentRow).where(
            DeploymentRow.workspace_id == workspace_id, DeploymentRow.request_id == str(body.request_id)
        )
        existing = await session.scalar(query)
        if existing is None:
            require_enabled(runtime)
            workspace = await session.get_one(WorkspaceRow, workspace_id, with_for_update=True, populate_existing=True)
            refuse_archived(workspace)
            image = runtime.settings.provisioning.cloudflare.image
            row = DeploymentRow(
                id=new_object_id("cfd"),
                workspace_id=workspace_id,
                organization_id=scope.organization_id,
                request_id=str(body.request_id),
                account_id=body.account_id,
                name=body.name,
                worker_name=f"a13n-env-{token_hex(16)}",
                source_image=image,
                service_origin=service_origin(runtime),
                envd_version=image_envd_version(image),
                gateway_revision=GATEWAY_REVISION,
                status="deploying",
                operation="deploy",
                stage="preflight",
                resources={
                    "pending_target_fingerprint": target_fingerprint(runtime),
                    "pending_worker_digest": current_worker_digest(),
                },
                due_at=await now(session),
                attempts=0,
            )
            row.deployment_token = runtime.keys.protect(
                body.api_token.get_secret_value().encode(), location(row, "deployment_token")
            ).model_dump()
            row.gateway_token = runtime.keys.protect(
                token_urlsafe(32).encode(), location(row, "gateway_token")
            ).model_dump()
            columns = type(row).__table__.columns.keys()
            values = {key: row.__dict__[key] for key in columns if key in row.__dict__}
            created = await session.scalar(
                insert(DeploymentRow)
                .values(**values)
                .on_conflict_do_nothing(index_elements=[DeploymentRow.workspace_id, DeploymentRow.request_id])
                .returning(DeploymentRow)
            )
            if created is not None:
                audit(session, created, "create", actor)
                return view(runtime, created)
            existing = (await session.scalars(query)).one()
        if (existing.name, existing.account_id) != (body.name, body.account_id):
            raise conflict(existing.KIND, existing.id, "deployment_request_changed")
        return view(runtime, existing)


async def retry(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    deployment_id: str,
    body: DeploymentRetry,
    if_match: str | None,
) -> Deployment:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "admin")
        require_enabled(runtime)
        row = await find(session, workspace_id, deployment_id, lock=True)
        require_match(if_match, row.id, row.version)
        if (
            row.cancel_requested
            or row.claim is not None
            or not (
                row.status == "needs_attention"
                or (row.status in ACTIVE and (row.attempts > 0 or body.api_token is not None))
            )
        ):
            raise conflict(row.KIND, row.id, "deployment_not_waiting_for_retry")
        replace_token(runtime, row, body)
        row.status = OPERATION_STATUS[row.operation]
        row.attempts, row.error, row.due_at = 0, None, await now(session)
        if row.stage == "smoke" and (row.resources.get("smoke_polls") or row.resources.get("smoke_replacements")):
            row.resources = {**row.resources, "smoke_polls": 0, "smoke_replacements": 0}

        audit(session, row, "retry", actor)
        await session.flush()
        return view(runtime, row)


def replace_token(runtime: Runtime, row: DeploymentRow, body: DeploymentRetry) -> None:
    if body.api_token is not None:
        row.deployment_token = runtime.keys.protect(
            body.api_token.get_secret_value().encode(), location(row, "deployment_token")
        ).model_dump()


def begin_retire(row: DeploymentRow) -> None:
    row.operation, row.status, row.stage = "retire", "retiring", "smoke"
    row.cancel_requested = False


def finish_upgrade(row: DeploymentRow) -> None:
    row.operation, row.status, row.stage = "deploy", "ready", "complete"
    row.upgrade_target = None
    row.cancel_requested = False
    row.resources = {key: value for key, value in row.resources.items() if not key.startswith("pending_")}


async def upgrade(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    deployment_id: str,
    body: DeploymentUpgrade,
    if_match: str | None,
) -> Deployment:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "admin")
        require_enabled(runtime)
        row = await find(session, workspace_id, deployment_id, lock=True)
        require_match(if_match, row.id, row.version)
        if row.status != "ready":
            raise conflict(row.KIND, row.id, "deployment_in_progress")
        if body.target_fingerprint is not MISSING and body.target_fingerprint != target_fingerprint(runtime):
            raise conflict(row.KIND, row.id, "target_changed")
        worker, envd = upgrade_availability(runtime, row)
        if (body.target in {"worker", "all"} and not worker) or (body.target in {"envd", "all"} and not envd):
            raise conflict(row.KIND, row.id, "deployment_upgrade_unavailable")
        replace_token(runtime, row, body)
        row.resources = {
            **row.resources,
            "pending_gateway_revision": GATEWAY_REVISION,
            "pending_worker_digest": current_worker_digest(),
            "pending_service_origin": service_origin(runtime),
        }
        if body.target in {"envd", "all"}:
            image = runtime.settings.provisioning.cloudflare.image
            row.resources.update(pending_source_image=image, pending_envd_version=image_envd_version(image))
        row.operation, row.status, row.stage = "upgrade", "upgrading", "preflight"
        row.upgrade_target = body.target
        row.attempts, row.error, row.due_at = 0, None, await now(session)
        audit(session, row, "upgrade", actor)
        await session.flush()
        return view(runtime, row)


async def cancel_upgrade(
    runtime: Runtime, actor: Principal, workspace_id: str, deployment_id: str, if_match: str | None
) -> Deployment:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "admin")
        row = await find(session, workspace_id, deployment_id, lock=True)
        require_match(if_match, row.id, row.version)
        if row.operation != "upgrade":
            raise conflict(row.KIND, row.id, "deployment_not_upgrading")
        if row.claim is None:
            finish_upgrade(row)
            row.attempts, row.error, row.due_at = 0, None, await now(session)
        else:
            row.cancel_requested = True
        audit(session, row, "cancel_upgrade", actor)
        await session.flush()
        return view(runtime, row)


async def retire(
    runtime: Runtime, actor: Principal, workspace_id: str, deployment_id: str, if_match: str | None
) -> Deployment:
    async with transaction(runtime.storage) as session:
        await workspace_scope(session, actor, workspace_id, "admin")
        row = await find(session, workspace_id, deployment_id, lock=True)
        require_match(if_match, row.id, row.version)
        if row.operation == "retire":
            return view(runtime, row)
        require_enabled(runtime)
        if row.operation != "deploy" or row.status not in {"deploying", "ready", "needs_attention"}:
            raise conflict(row.KIND, row.id, "deployment_in_progress")
        if row.provider_id:
            # Serialize with ordinary Provider edits and new references before disabling it.
            provider = await session.get(EnvironmentProviderRow, row.provider_id, with_for_update=True)
            assert provider is not None
            refs = await _references(session, workspace_id, provider.id)
            if refs.template_count or refs.environment_count:
                raise conflict(provider.KIND, provider.id, "provider_in_use", references=refs.model_dump(mode="json"))
            if provider.enabled:
                provider.enabled = False
                record_update(session, actor, provider, ["enabled"])
        if row.claim is None:
            begin_retire(row)
            row.attempts, row.error, row.due_at = 0, None, await now(session)
        else:
            row.cancel_requested = True
        audit(session, row, "retire", actor)
        await session.flush()
        return view(runtime, row)


async def remove_provider(session: AsyncSession, row: DeploymentRow) -> None:
    if row.provider_id is None:
        return
    provider = await session.get(EnvironmentProviderRow, row.provider_id, with_for_update=True)
    assert provider is not None
    refs = await _references(session, row.workspace_id, provider.id)
    if refs.template_count or refs.environment_count or provider.enabled:
        raise conflict(provider.KIND, provider.id, "provider_in_use")
    row.provider_id = None
    await session.flush()
    audit_row(session, None, provider, "delete")
    await session.delete(provider)

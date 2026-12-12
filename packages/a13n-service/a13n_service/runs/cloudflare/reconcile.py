"""Reconcile one durable stage with a bounded, fenced claim."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from functools import partial

import httpx2
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_logging import get_logger
from pydantic import SecretStr
from sqlalchemy import and_, or_, select

from a13n_service.infra.crypto import Envelope
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.sweeps import Sweep
from a13n_service.providers.environment._backend import ManagementBackend
from a13n_service.resources.providers.schemas import ProviderCreate
from a13n_service.resources.providers.service import insert_provider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.runtime import Runtime
from a13n_service.tenancy.authorize import WorkspaceScope
from a13n_service.tenancy.cloudflare_deployments import DeploymentRow

from .remote import GATEWAY_REVISION, Cloud, CloudFailure, DeploymentCancelled, current_worker_digest
from .service import (
    ACTIVE,
    CLEANUP,
    LEASE,
    MAX_ATTEMPTS,
    audit,
    begin_retire,
    finish_upgrade,
    location,
    remove_provider,
    target_fingerprint,
)

logger = get_logger(__name__)
SMOKE_INTERVAL = timedelta(seconds=4)
MAX_SMOKE_POLLS = 45


@dataclass(slots=True)
class Claim:
    row: DeploymentRow
    fence: str


async def claim(runtime: Runtime) -> Claim | None:
    async with transaction(runtime.storage) as session:
        current = await now(session)
        row = await session.scalar(
            select(DeploymentRow)
            .where(
                DeploymentRow.status.in_(ACTIVE),
                or_(
                    DeploymentRow.operation != "upgrade",
                    DeploymentRow.cancel_requested,
                    DeploymentRow.stage.in_(("smoke", "remove_smoke", "finalize_upgrade")),
                    (DeploymentRow.resources["pending_gateway_revision"].as_integer() == GATEWAY_REVISION)
                    & (DeploymentRow.resources["pending_worker_digest"].as_string() == current_worker_digest()),
                ),
                or_(
                    DeploymentRow.operation != "deploy",
                    DeploymentRow.stage.in_(("smoke", "remove_smoke", "publish")),
                    DeploymentRow.cancel_requested,
                    DeploymentRow.resources["pending_target_fingerprint"].astext == target_fingerprint(runtime),
                    # Historical in-flight rows stored their accepted build in the row itself,
                    # or have no digest at all if they predate that column.
                    and_(
                        DeploymentRow.resources["pending_target_fingerprint"].astext.is_(None),
                        or_(
                            (DeploymentRow.gateway_revision == GATEWAY_REVISION)
                            & (DeploymentRow.worker_digest == current_worker_digest()),
                            (DeploymentRow.gateway_revision <= GATEWAY_REVISION)
                            & DeploymentRow.worker_digest.is_(None),
                        ),
                    ),
                ),
                DeploymentRow.due_at <= current,
                or_(DeploymentRow.claim.is_(None), DeploymentRow.claim_until <= current),
            )
            .order_by(DeploymentRow.due_at, DeploymentRow.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return None
        # Persist the forward fence before dispatch: Wrangler can finish remotely even if its receipt is lost.
        if row.operation == "upgrade" and row.stage == "worker" and not row.cancel_requested:
            resources = dict(row.resources)
            resources["uploaded_gateway_revision"] = GATEWAY_REVISION
            if "pending_image_digest" in resources:
                resources["image_digest"] = resources["pending_image_digest"]
                resources["uploaded_envd_version"] = resources["pending_envd_version"] or (
                    resources.get("uploaded_envd_version") or row.envd_version
                )
            row.resources = resources
        if row.operation == "deploy" and not row.cancel_requested:
            if row.stage == "worker" and "pending_target_fingerprint" in row.resources:
                # Since every eligible uploader has the same pinned build, a later claim can recover this
                # exact identity from the durable intent once it verifies the owned Worker, app and route.
                row.resources = {**row.resources, "initial_upload_dispatched": True}
            elif (
                row.stage in {"preflight", "image"}
                and row.worker_digest is None
                and "pending_target_fingerprint" not in row.resources
            ):
                # A pre-migration deployment can select a build before Worker upload is possible.
                # Keep the accepted source image and Service origin. This pin is not an upload receipt.
                row.gateway_revision, row.worker_digest = GATEWAY_REVISION, current_worker_digest()
        fence = new_object_id("op")
        row.claim, row.claim_until = fence, current + LEASE
        return Claim(row, fence)


async def cancelled(runtime: Runtime, job: Claim) -> bool:
    async with short_session(runtime.storage) as session:
        status = await session.scalar(
            select(DeploymentRow.cancel_requested).where(
                DeploymentRow.id == job.row.id, DeploymentRow.claim == job.fence
            )
        )
    return status is not False


def reveal(runtime: Runtime, row: DeploymentRow, column: str) -> str:
    value = row.deployment_token if column == "deployment_token" else row.gateway_token
    return runtime.keys.reveal(Envelope.model_validate(value), location(row, column)).decode()


type SmokeFactory = Callable[[str, str, SecretStr, EndpointPolicy], ManagementBackend]


def smoke(runtime: Runtime, row: DeploymentRow, factory: SmokeFactory) -> ManagementBackend:
    return factory(
        row.resources["endpoint"],
        row.resources["smoke_id"],
        SecretStr(reveal(runtime, row, "gateway_token")),
        runtime.endpoint_policy,
    )


async def remove_smoke(runtime: Runtime, row: DeploymentRow, factory: SmokeFactory) -> None:
    management = smoke(runtime, row, factory)
    await management.destroy()
    if await management.inspect() != "absent":
        raise CloudFailure("smoke_removal_unconfirmed")


async def provision(runtime: Runtime, row: DeploymentRow, cloud: Cloud, resources: dict, factory: SmokeFactory) -> str:
    match row.stage:
        case "preflight":
            if row.operation == "upgrade":
                if not await cloud.worker_exists():
                    raise CloudFailure("worker_missing", terminal=True)
                namespace = await cloud.namespace(resources["namespace_id"])
                if not namespace or not await cloud.application(namespace, resources["application_id"]):
                    raise CloudFailure("application_missing", terminal=True)
                # An interrupted upgrade may still have a scratch container. Retain its ID until
                # cleanup is confirmed before allocating another (it also has a provider-side idle limit).
                if resources.get("smoke_id") and not resources.get("removed_smoke"):
                    await remove_smoke(runtime, row, factory)
                    resources["removed_smoke"] = True
                return "image" if row.upgrade_target in {"envd", "all"} else "worker"
            resources["endpoint"] = await cloud.endpoint()
            if await cloud.worker_exists(owned=False) or await cloud.namespace() is not None:
                raise CloudFailure("worker_name_in_use", terminal=True)
            if await cloud.image_digest(await cloud.registry_password()) is not None:
                raise CloudFailure("image_name_in_use", terminal=True)
            resources["image_attempted"] = True
            return "image"
        case "image":
            digest_key = "pending_image_digest" if row.operation == "upgrade" else "image_digest"
            resources[digest_key] = await cloud.mirror()
            resources["worker_attempted"] = True
            return "worker"
        case "worker":
            if row.operation == "upgrade":
                await cloud.upload(
                    reveal(runtime, row, "gateway_token"),
                    resources["pending_service_origin"],
                    resources.get("pending_image_digest", resources["image_digest"]),
                )
                resources.pop("removed_smoke", None)
                resources.update(smoke_id=new_object_id("env"), smoke_polls=0, smoke_replacements=0)
                return "smoke"
            namespace = await cloud.namespace() if await cloud.worker_exists() else None
            application = await cloud.application(namespace) if namespace else None
            route, _ = (
                await cloud.request("GET", cloud.script + "/subdomain", optional=True) if application else (None, {})
            )
            if not application or not isinstance(route, dict) or route.get("enabled") is not True:
                await cloud.upload(reveal(runtime, row, "gateway_token"), row.service_origin, resources["image_digest"])
                resources.update(gateway_revision=GATEWAY_REVISION, worker_digest=current_worker_digest())
                if not await cloud.worker_exists():
                    raise CloudFailure("worker_creation_unconfirmed")
                namespace = await cloud.namespace()
                application = await cloud.application(namespace) if namespace else None
            if not namespace or not application:
                raise CloudFailure("application_creation_unconfirmed")
            if resources.get("initial_upload_dispatched"):
                resources.update(gateway_revision=GATEWAY_REVISION, worker_digest=resources["pending_worker_digest"])
            resources.update(namespace_id=namespace, application_id=application, smoke_id=new_object_id("env"))
            return "smoke"
        case "smoke":
            management = smoke(runtime, row, factory)
            await management.create()  # Stage the normal Provider's fixed Environment state.
            try:
                if await management.create() is not None:
                    resources["smoke_polls"] = resources.get("smoke_polls", 0) + 1
                    if resources["smoke_polls"] >= MAX_SMOKE_POLLS:
                        raise CloudFailure("smoke_container_timeout", terminal=True)
                    return "smoke"
            except EnvironmentProviderError as error:
                if error.code != "environment_lost":
                    raise
                # A lost Environment ID is terminal. Tombstone it before
                # trying a new scratch ID; cap replacements so a bad image stays bounded.
                if resources.get("smoke_replacements", 0) >= 2:
                    raise CloudFailure("smoke_container_lost", terminal=True) from None
                await remove_smoke(runtime, row, factory)
                resources["smoke_replacements"] = resources.get("smoke_replacements", 0) + 1
                resources["smoke_id"] = new_object_id("env")
                return "smoke"
            return "remove_smoke"
        case "remove_smoke":
            await remove_smoke(runtime, row, factory)
            resources["removed_smoke"] = True
            return "finalize_upgrade" if row.operation == "upgrade" else "publish"
        case _:
            raise RuntimeError("Unknown deployment stage")


async def cleanup(runtime: Runtime, row: DeploymentRow, cloud: Cloud, resources: dict, factory: SmokeFactory) -> str:
    stage = row.stage
    receipt = f"removed_{stage}"
    if not resources.get(receipt):
        match stage:
            case "smoke":
                if resources.get("smoke_id"):
                    try:
                        if not await cloud.worker_exists():
                            raise CloudFailure("worker_missing")
                        await remove_smoke(runtime, row, factory)
                    except EnvironmentProviderError:
                        resources["smoke_waiting_for_namespace"] = True
                    except CloudFailure as error:
                        if error.code != "worker_missing":
                            raise
                        resources["smoke_waiting_for_namespace"] = True
            case "application" | "namespace" | "worker":
                if not resources.get("worker_attempted"):
                    resources[receipt] = "not_created"
                else:
                    owned = await cloud.worker_exists()
                    recorded = resources.get("namespace_id")
                    namespace = await cloud.namespace(recorded)
                    if namespace and not (recorded or owned):
                        raise CloudFailure("namespace_ownership_mismatch", terminal=True)
                    target = namespace or recorded
                    if stage == "application" and target:
                        application = await cloud.application(target, resources.get("application_id"))
                        if application:
                            await cloud.request("DELETE", f"/containers/applications/{application}", optional=True)
                        if await cloud.application(target):
                            raise CloudFailure("application_removal_unconfirmed")
                        resources["namespace_id"] = target
                    elif stage == "namespace":
                        if namespace:
                            if await cloud.application(namespace):
                                raise CloudFailure("application_removal_unconfirmed")
                            await cloud.remove_namespace()
                        if await cloud.namespace(recorded):
                            raise CloudFailure("namespace_removal_unconfirmed")
                        if resources.pop("smoke_waiting_for_namespace", False):
                            resources["removed_smoke"] = True
                    elif stage == "worker":
                        if namespace:
                            raise CloudFailure("namespace_removal_unconfirmed")
                        if owned:
                            await cloud.request("DELETE", cloud.script, optional=True)
                        if await cloud.worker_exists():
                            raise CloudFailure("worker_removal_unconfirmed")
            case "image":
                if resources.get("image_attempted"):
                    await cloud.remove_image()
                else:
                    resources[receipt] = "not_created"
            case _:
                raise RuntimeError("Unknown cleanup stage")
        if stage == "smoke" and not resources.get("smoke_id"):
            resources[receipt] = "not_created"
        elif not resources.get("smoke_waiting_for_namespace") or stage != "smoke":
            resources.setdefault(receipt, True)
    index = CLEANUP.index(stage) + 1
    return CLEANUP[index] if index < len(CLEANUP) else "finish"


async def publish(runtime: Runtime, session, row: DeploymentRow) -> None:
    provider = await insert_provider(
        session,
        None,
        EnvironmentProviderRow,
        WorkspaceScope(row.organization_id, row.workspace_id),
        ProviderCreate(
            type="cloudflare",
            name=row.name,
            config={"endpoint": row.resources["endpoint"]},
            credential={"api_key": reveal(runtime, row, "gateway_token")},
        ),
        registry=runtime.registry,
        keys=runtime.keys,
    )
    row.provider_id, row.status, row.stage = provider.id, "ready", "complete"
    resources = dict(row.resources)
    row.gateway_revision = resources.pop("gateway_revision", row.gateway_revision)
    # Legacy acceptance metadata cannot identify the Worker after a lost upload receipt.
    row.worker_digest = resources.pop("worker_digest", None)
    resources.pop("pending_target_fingerprint", None)
    resources.pop("pending_worker_digest", None)
    resources.pop("initial_upload_dispatched", None)
    row.resources = resources
    audit(session, row, "ready")


def finalize_upgrade(row: DeploymentRow) -> None:
    resources = row.resources
    if "pending_image_digest" in resources:
        row.source_image = resources["pending_source_image"]
        row.envd_version = resources["pending_envd_version"]
        row.resources = {**resources, "image_digest": resources["pending_image_digest"]}
    row.gateway_revision = resources["pending_gateway_revision"]
    row.worker_digest = resources["pending_worker_digest"]
    row.service_origin = resources["pending_service_origin"]
    finish_upgrade(row)


async def reconcile(runtime: Runtime, factory: SmokeFactory) -> None:
    if not runtime.settings.provisioning.cloudflare.enabled or (job := await claim(runtime)) is None:
        return
    row = job.row
    resources = dict(row.resources)
    next_stage = row.stage
    failure = None
    try:
        if row.cancel_requested:
            raise DeploymentCancelled
        if row.stage not in {"publish", "finalize_upgrade", "finish"}:
            async with asyncio.timeout(390), httpx2.AsyncClient(timeout=15, trust_env=False) as client:
                cloud = Cloud(
                    client,
                    runtime.settings.provisioning.cloudflare,
                    row.account_id,
                    row.worker_name,
                    row.id,
                    resources.get("pending_source_image", row.source_image),
                    reveal(runtime, row, "deployment_token"),
                    cancelled=partial(cancelled, runtime, job),
                )
                step = cleanup if row.operation == "retire" else provision
                next_stage = await step(runtime, row, cloud, resources, factory)
    except DeploymentCancelled:
        pass  # The fenced write below observes the durable cancellation request.
    except CloudFailure as error:
        failure = error
    except EnvironmentProviderError as error:
        code = {
            "cloudflare_envd_handshake_failed": "smoke_envd_handshake_failed",
            "environment_lost": "smoke_container_lost",
        }.get(error.code, "smoke_gateway_unavailable")
        logger.warning(
            "Cloudflare deployment probe failed",
            extra={
                "deployment_id": row.id,
                "stage": row.stage,
                "provider_error": error.code,
                "category": error.category,
            },
        )
        failure = CloudFailure(code)
    except ServiceError:
        failure = CloudFailure("deployment_encryption_unavailable", terminal=True)
    except TimeoutError:
        failure = CloudFailure("deployment_step_timed_out")

    async with transaction(runtime.storage) as session:
        current = await now(session)
        active = await session.scalar(
            select(DeploymentRow)
            .where(
                DeploymentRow.id == row.id,
                DeploymentRow.claim == job.fence,
                DeploymentRow.claim_until > current,
            )
            .with_for_update()
        )
        if active is None:
            return
        if active.cancel_requested:
            active.resources = resources
            if active.operation == "deploy":
                begin_retire(active)
            else:
                finish_upgrade(active)
            active.attempts, active.error, active.due_at = 0, None, current
            active.claim = active.claim_until = None
            return
        if failure is None:
            try:
                async with session.begin_nested():
                    if row.stage == "publish":
                        await publish(runtime, session, active)
                    elif row.stage == "finalize_upgrade":
                        finalize_upgrade(active)
                        audit(session, active, "upgraded")
                    elif row.stage == "finish":
                        await remove_provider(session, active)
                        active.status, active.stage = "retired", "complete"
                        active.deployment_token = active.gateway_token = None
                        audit(session, active, "retired")
                    else:
                        active.resources, active.stage = resources, next_stage
            except ServiceError:
                await session.refresh(active)
                failure = CloudFailure("provider_finalization_failed", terminal=True)
        if failure is not None:
            active.attempts += 1
            active.error = failure.code
            if failure.terminal or active.attempts >= MAX_ATTEMPTS:
                active.status = "needs_attention"
                audit(session, active, "needs_attention")
            active.due_at = current + timedelta(seconds=min(60, 2**active.attempts))
        else:
            due_at = current + SMOKE_INTERVAL if row.stage == "smoke" and next_stage == "smoke" else current
            active.attempts, active.error, active.due_at = 0, None, due_at
        active.claim = active.claim_until = None


def sweep(runtime: Runtime, *, factory: SmokeFactory) -> Sweep:
    return Sweep("cloudflare-deployments", every=2, run=partial(reconcile, runtime, factory), timeout=405)

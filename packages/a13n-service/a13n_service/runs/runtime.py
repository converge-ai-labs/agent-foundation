"""The process-wide dependencies run operations use, assembled once by `app.py`."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import cached_property, partial
from typing import TYPE_CHECKING

from a13n_harness import HarnessInstrumentation
from a13n_harness.environment import EnvironmentMount
from a13n_harness.plugin_factories import HarnessPluginFactoryCatalog
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.environment.modal.pool import TransportPool
from a13n_harness.tool_execution import RetainedScope
from pydantic_ai.models import Model
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppCatalog
from a13n_service.infra.crypto import KeyRing
from a13n_service.infra.db import Storage, after_commit
from a13n_service.infra.objects.interface import ObjectStore
from a13n_service.infra.redis import wake
from a13n_service.infra.tasks import Tasks
from a13n_service.infra.telemetry import meter
from a13n_service.providers.metrics import Queries
from a13n_service.providers.registry import Registry
from a13n_service.providers.traces import TraceProvider
from a13n_service.resources.builtin_skills import BuiltinPackage, BuiltinSkillName
from a13n_service.resources.secret_stores.backends import SecretStores
from a13n_service.resources.secret_stores.resolver import SecretResolver
from a13n_service.runs.admission import AdmissionPolicy
from a13n_service.runs.mailbox import Mailbox
from a13n_service.runs.realtime_transport import Bridge
from a13n_service.settings import Settings
from a13n_service.tenancy.access import Access
from a13n_service.tenancy.workspaces import WorkspaceCreated

if TYPE_CHECKING:
    from a13n_service.app_sdk.hooks import EnvironmentLifecycleHook, EnvironmentRunHook
    from a13n_service.platform_tools import Definition
    from a13n_service.runs.compaction_model import BackgroundCompaction
    from a13n_service.runs.environments.clients.connections import Connections
    from a13n_service.runs.environments.clients.routing import Routing
    from a13n_service.runs.environments.clients.sessions import Sessions
    from a13n_service.runs.environments.contexts import Contexts
    from a13n_service.runs.environments.monitoring.proxy import Proxy
    from a13n_service.runs.tool_executions.owner import Executions


POST_RUN_DROPPED = meter.create_counter("a13n.worker.post_run.dropped", unit="{session}")


@dataclass(frozen=True)
class Runtime:
    storage: Storage
    objects: ObjectStore
    redis: Redis
    client_routing: Routing
    keys: KeyRing
    settings: Settings
    registry: Registry
    platform_mounts: dict[str, EnvironmentMount]
    platform_writes: dict[str, Definition]
    builtin_skills: dict[BuiltinSkillName, BuiltinPackage]
    # Who may call and what their grants mean: the distribution's authenticator, roles and grant sources.
    access: Access
    tasks: Tasks
    secret_stores: SecretStores
    secret_resolver: SecretResolver
    # Dedicated S3 client for checkpoint cleanup; local storage reuses objects.
    cleanup_objects: ObjectStore | None = None
    # Dedicated small database pool for lease and tool-execution supervision on worker/all roles.
    supervisor_storage: Storage | None = None
    modal_transports: TransportPool | None = field(default=None, repr=False)
    metrics_queries: Queries = field(default_factory=Queries)
    metrics_proxy: Proxy | None = None
    workspace_created: WorkspaceCreated | None = None
    admission: AdmissionPolicy | None = None
    # Records Harness spans and metrics of worker attempts; None when tracing and metrics are both off.
    instrumentation: HarnessInstrumentation | None = None
    # The Harness plugin factories the deployment installed; agent configurations select instances of them.
    plugins: HarnessPluginFactoryCatalog = field(default_factory=lambda: HarnessPluginFactoryCatalog(()))
    apps: AppCatalog = field(default_factory=AppCatalog)
    environment_hooks: tuple[tuple[str, EnvironmentLifecycleHook], ...] = ()
    environment_run_hooks: tuple[tuple[str, EnvironmentRunHook], ...] = ()
    has_environment_subscribers: bool = False
    # The backend trace queries read; None when tracing is off.
    traces: TraceProvider | None = None
    realtime_bridge: Bridge | None = field(default=None, repr=False)

    @cached_property
    def post_run_tasks(self) -> set[asyncio.Task[None]]:
        return set()

    def start_post_run(
        self, run_id: str, model_scope: RetainedScope[dict[str, Model]], work: Callable[[], Awaitable[None]]
    ) -> None:
        """Hand off the model lifetime before returning the Worker slot."""
        if self.tasks.stopping:
            return
        if len(self.post_run_tasks) >= self.settings.worker.post_run_concurrency:
            POST_RUN_DROPPED.add(1, {"reason": "capacity"})
            return
        release = model_scope.retain()

        async def finish() -> None:
            try:
                async with asyncio.timeout(self.settings.worker.post_run_seconds):
                    await work()
            finally:
                await release()

        task = self.tasks.start(finish(), name=f"post-run:{run_id}")
        self.post_run_tasks.add(task)

        task.add_done_callback(self.post_run_tasks.discard)

    @cached_property
    def environment_publish_tasks(self) -> set[asyncio.Task[None]]:
        return set()

    @cached_property
    def seal_publish_tasks(self) -> set[asyncio.Task[None]]:
        return set()

    @cached_property
    def mailbox(self) -> Mailbox:
        return Mailbox(self.storage, interval=self.settings.worker.authority_seconds)

    @cached_property
    def environment_contexts(self) -> Contexts:
        from a13n_service.runs.environments.contexts import Contexts

        return Contexts(self)

    @cached_property
    def client_connections(self) -> Connections:
        from a13n_service.runs.environments.clients.connections import Connections

        return Connections(self)

    @cached_property
    def client_sessions(self) -> Sessions:
        from a13n_service.runs.environments.clients.sessions import Sessions

        return Sessions(self)

    @cached_property
    def executions(self) -> Executions:
        from a13n_service.runs.tool_executions.owner import Executions

        return Executions(self)

    @cached_property
    def compactions(self) -> BackgroundCompaction:
        from a13n_service.runs.compaction_model import BackgroundCompaction

        return BackgroundCompaction(self)

    @property
    def endpoint_policy(self) -> EndpointPolicy:
        """Which provider and connection endpoints outbound requests may reach."""
        return self.settings.providers.endpoint_policy

    def wake_workers(self, session: AsyncSession) -> None:
        """After commit, tell idle workers to scan now; the periodic scan covers a lost wakeup."""
        after_commit(session, partial(wake, self.redis, timeout=self.settings.redis.timeout))

"""What a build contributes, listed explicitly: no package scanning, no import-time registration.

A distribution extends the core by `OSS.extend(Distribution(...))`; duplicate tables, routes, settings
sections and roles fail at assembly, so an extension can never silently shadow a core operation. Background
work, the outbox deliveries included, is wired here from settings.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from types import MappingProxyType

from a13n_harness.providers.connector.builtins import BUILT_IN_CONNECTOR_PROVIDERS
from a13n_harness.providers.memory import BUILT_IN_MEMORY_PROVIDERS
from a13n_harness.providers.model.builtins import BUILT_IN_MODEL_PROVIDERS
from a13n_harness.providers.web.builtins import built_in_web_providers
from fastapi import APIRouter
from sqlalchemy import MetaData, Table

from a13n_service.app_database import APP_PREFIX
from a13n_service.app_database import DatabaseRow as AppDatabaseRow
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import Base, schema_rules, table_rules
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.outbox import Delivery, Handler, OutboxKind, OutboxRow, purge_settled
from a13n_service.infra.sweeps import Sweep
from a13n_service.platform_catalog import catalog as platform_catalog
from a13n_service.platform_tools import Definition
from a13n_service.providers.environments import BUILT_IN_ENVIRONMENT_PROVIDERS
from a13n_service.providers.environments.cloudflare import smoke_gateway
from a13n_service.providers.registry import RegisteredProvider
from a13n_service.providers.secret_stores.aws import AwsSecretsManager, AwsSSM
from a13n_service.providers.secret_stores.azure import AzureKeyVault
from a13n_service.providers.secret_stores.bitwarden import BitwardenSM
from a13n_service.providers.secret_stores.definition import DefinitionFactory
from a13n_service.providers.secret_stores.doppler import Doppler
from a13n_service.providers.secret_stores.gcp import GcpSecretManager
from a13n_service.providers.secret_stores.infisical import Infisical
from a13n_service.providers.secret_stores.onepassword import OnePasswordConnect
from a13n_service.providers.secret_stores.onepassword_sdk import OnePasswordSDK
from a13n_service.providers.secret_stores.vault_kv2 import VaultKV2
from a13n_service.provisioning.tables import WorkspaceProvisioningRow
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.agents.tables import AgentRevisionRow, AgentRow
from a13n_service.resources.assets.routes import router as assets_router
from a13n_service.resources.assets.routes import storage_router
from a13n_service.resources.assets.tables import AssetRow
from a13n_service.resources.budgets.tables import BudgetRow
from a13n_service.resources.connections.operations import recover_operations
from a13n_service.resources.connections.routes import router as connections_router
from a13n_service.resources.connections.tables import ConnectionRow
from a13n_service.resources.connector_providers.routes import router as connector_providers_router
from a13n_service.resources.dashboards.routes import router as dashboards_router
from a13n_service.resources.dashboards.tables import DashboardRow
from a13n_service.resources.egress_credentials.routes import router as egress_credentials_router
from a13n_service.resources.egress_credentials.tables import CredentialRow as EgressCredentialRow
from a13n_service.resources.environment_instances.tables import EnvironmentBootstrapSnapshotRow
from a13n_service.resources.environment_templates.routes import router as environment_templates_router
from a13n_service.resources.environment_templates.tables import EnvironmentTemplateRow
from a13n_service.resources.memories.purge import MemoryPurger
from a13n_service.resources.memories.routes import router as memories_router
from a13n_service.resources.memories.service import PURGE as MEMORY_PURGE
from a13n_service.resources.memories.space_routes import router as memory_spaces_router
from a13n_service.resources.memories.tables import (
    MemoryFileRevisionRow,
    MemoryFileRow,
    MemoryFileStoreRow,
    MemoryRecordSourceRow,
    MemoryRow,
    MemorySpaceRow,
)
from a13n_service.resources.metrics_data_sources.routes import router as metrics_data_sources_router
from a13n_service.resources.metrics_data_sources.tables import DataSourceRow
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.models.tables import ModelRow
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.resources.providers.tables import (
    BrowserProviderRow,
    ConnectorProviderRow,
    EnvironmentProviderRow,
    MemoryProviderRow,
    ModelProviderOAuthRow,
    ModelProviderRow,
    WebProviderRow,
)
from a13n_service.resources.secret_stores.routes import router as secret_stores_router
from a13n_service.resources.secret_stores.tables import SecretStoreRow
from a13n_service.resources.skills.routes import router as skills_router
from a13n_service.resources.skills.tables import SkillRevisionRow, SkillRow
from a13n_service.resources.subscriptions.delivery import WebhookSender
from a13n_service.resources.subscriptions.routes import router as subscriptions_router
from a13n_service.resources.subscriptions.tables import SubscriptionRow
from a13n_service.resources.uploads.routes import router as uploads_router
from a13n_service.resources.uploads.tables import UploadRow
from a13n_service.runs.accept import ThreadAdvancer
from a13n_service.runs.admission import AdmissionPolicy
from a13n_service.runs.asset_listing import router as asset_listing_router
from a13n_service.runs.backlog import REPORT_SECONDS, BacklogReporter
from a13n_service.runs.browsers.delivery import handbacks
from a13n_service.runs.browsers.maintenance import control_sweep as browser_control_sweep
from a13n_service.runs.browsers.maintenance import sweep as browser_sweep
from a13n_service.runs.browsers.routes import router as browsers_router
from a13n_service.runs.browsers.tables import (
    BrowserBlockedRow,
    BrowserDownloadRow,
    BrowserOperationRow,
    BrowserRow,
    BrowserSelectionRow,
    BrowserTabRow,
    ThreadBrowserRow,
)
from a13n_service.runs.budgets.sweeps import evaluate_budgets, prune_budget_usage
from a13n_service.runs.budgets.tables import BudgetAlertRow, BudgetUsageRow
from a13n_service.runs.checkpoints import CLEANUP, clean
from a13n_service.runs.children import child_results
from a13n_service.runs.cloudflare.reconcile import sweep as cloudflare_deployment_sweep
from a13n_service.runs.cloudflare.routes import router as cloudflare_deployments_router
from a13n_service.runs.compactions import sweep as compaction_sweep
from a13n_service.runs.connector_events.maintenance import delivery_sweep as connector_delivery_sweep
from a13n_service.runs.connector_events.maintenance import subscription_sweep as connector_subscription_sweep
from a13n_service.runs.connector_events.routes import router as connector_events_router
from a13n_service.runs.connector_events.tables import EventRow as ConnectorEventRow
from a13n_service.runs.connector_events.triggers.tables import TriggerRow as ConnectorTriggerRow
from a13n_service.runs.devices.routes import router as devices_router
from a13n_service.runs.devices.tables import DeviceRow
from a13n_service.runs.environments.clients.pairing_routes import router as client_pairing_router
from a13n_service.runs.environments.clients.routes import router as client_environments_router
from a13n_service.runs.environments.clients.tables import ClientSettingsRow
from a13n_service.runs.environments.daytona_snapshots import DaytonaDesktopSnapshotRow
from a13n_service.runs.environments.desktop.delivery import handbacks as desktop_handbacks
from a13n_service.runs.environments.desktop.maintenance import sweep as desktop_control_sweep
from a13n_service.runs.environments.desktop.routes import router as desktop_control_router
from a13n_service.runs.environments.desktop.tables import (
    DesktopBlockedRow,
    DesktopControlRow,
    DesktopViewerRow,
)
from a13n_service.runs.environments.e2b_templates import E2BDesktopTemplateRow
from a13n_service.runs.environments.egress.routes import router as credential_sessions_router
from a13n_service.runs.environments.egress.tables import SessionCredentialRow
from a13n_service.runs.environments.maintenance import maintenance_sweep, renewal_sweep
from a13n_service.runs.environments.modal_images import ModalDesktopImageRow
from a13n_service.runs.environments.provider_routes import router as environment_provider_lifecycle_router
from a13n_service.runs.environments.routes import router as environments_router
from a13n_service.runs.environments.tables import (
    EnvironmentRow,
    ThreadEnvironmentRow,
    ThreadExecutionContextRow,
    ThreadSessionBindingRow,
)
from a13n_service.runs.environments.vercel_snapshots import VercelDesktopSnapshotRow
from a13n_service.runs.findings.automation import finding_automation_sweep
from a13n_service.runs.findings.routes import router as findings_router
from a13n_service.runs.findings.tables import (
    AnalysisRow,
    FindingAutomationRow,
    FindingDispatchRow,
    FindingRecurrenceRow,
    FindingRow,
)
from a13n_service.runs.memories.organization import organization_sweep
from a13n_service.runs.memories.organization_routes import router as memory_organizations_router
from a13n_service.runs.memories.organization_tables import (
    FileOrganizationRow,
    OrganizationProgressRow,
    SpaceOrganizationRow,
)
from a13n_service.runs.memories.organization_tables import OrganizationRow as MemoryOrganizationRow
from a13n_service.runs.memories.routes import router as thread_memories_router
from a13n_service.runs.memories.space_routes import router as space_execution_router
from a13n_service.runs.memories.tables import ThreadMemoryRow
from a13n_service.runs.object_store import ThreadObjectCleaner
from a13n_service.runs.provider_routes import router as provider_deletion_router
from a13n_service.runs.routes import router as runs_router
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schedules.routes import router as schedules_router
from a13n_service.runs.schedules.sweep import schedule_sweep
from a13n_service.runs.schedules.tables import OccurrenceRow, ScheduleRow
from a13n_service.runs.seal import LeaseExpirer
from a13n_service.runs.tables import (
    AttemptRow,
    CompactionRow,
    InboxEntryRow,
    ModelDispatchRow,
    PendingAnswerRow,
    RealtimeCallRow,
    RealtimeTicketRow,
    RunItemPageRow,
    RunRow,
    SessionRow,
    ThreadCodeActRow,
    ThreadObjectRow,
    ThreadRow,
    ToolExecutionRow,
    UsageRecordRow,
)
from a13n_service.runs.tool_executions.cleanup import prune as prune_tool_results
from a13n_service.runs.tool_executions.cleanup import reconcile as reconcile_tool_executions
from a13n_service.runs.tool_executions.delivery import tool_results
from a13n_service.runs.tool_executions.mcp import poll_mcp_tasks
from a13n_service.runs.tool_executions.routes import router as tool_executions_router
from a13n_service.runs.trace_routes import router as traces_router
from a13n_service.settings import Section
from a13n_service.tenancy.access import Access, Authenticator, GrantSource
from a13n_service.tenancy.authenticate import LocalAuthenticator
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, Verb
from a13n_service.tenancy.cloudflare_deployments import DeploymentRow as CloudflareDeploymentRow
from a13n_service.tenancy.expiry import expire_credentials
from a13n_service.tenancy.mail import SmtpMailer, deliver_mail
from a13n_service.tenancy.member_routes import router as member_router
from a13n_service.tenancy.organization_routes import router as organization_router
from a13n_service.tenancy.routes import router as tenancy_router
from a13n_service.tenancy.tables import (
    AccountConnectionRow,
    ApiKeyRow,
    GrantRow,
    InvitationRow,
    InviteLinkRow,
    OIDCGrantRow,
    OrganizationRow,
    PasswordRow,
    PrincipalRow,
    TokenRow,
    WorkspaceRow,
)
from a13n_service.usage.budgets import router as budgets_router
from a13n_service.usage.routes import router as usage_router

# Background work needs the assembled runtime, so a distribution lists factories.
type SweepFactory = Callable[[Runtime], Sweep]


@dataclass(frozen=True)
class Distribution:
    name: str
    routers: tuple[APIRouter, ...] = ()
    tables: tuple[type[Base], ...] = ()
    migrations: tuple[Path, ...] = ()
    settings: Mapping[str, type[Section]] = field(default_factory=dict)
    platform_tools: tuple[Callable[[], tuple[Definition, ...]], ...] = ()
    sweeps: tuple[SweepFactory, ...] = ()
    providers: tuple[RegisteredProvider, ...] = ()
    secret_stores: tuple[DefinitionFactory, ...] = ()
    admission: AdmissionPolicy | None = None
    # None keeps the local password/session/API-key authenticator.
    authenticator: Authenticator | None = None
    grant_sources: tuple[GrantSource, ...] = ()
    # Role name to the verbs it grants; stored and sourced grants naming any other role fail closed.
    roles: Mapping[str, frozenset[Verb]] = field(default_factory=dict)

    def extend(self, extension: "Distribution") -> "Distribution":
        for name, mine, theirs in (
            ("settings section", self.settings, extension.settings),
            ("role", self.roles, extension.roles),
        ):
            if duplicate := set(mine) & set(theirs):
                raise ValueError(f"Duplicate {name}: {sorted(duplicate)}")
        if self.admission is not None and extension.admission is not None:
            raise ValueError("Only one admission policy may be installed")
        if self.authenticator is not None and extension.authenticator is not None:
            raise ValueError("Only one authenticator may be installed")
        return Distribution(
            name=extension.name,
            routers=self.routers + extension.routers,
            tables=self.tables + extension.tables,
            migrations=self.migrations + extension.migrations,
            settings=MappingProxyType({**self.settings, **extension.settings}),
            platform_tools=self.platform_tools + extension.platform_tools,
            sweeps=self.sweeps + extension.sweeps,
            providers=self.providers + extension.providers,
            secret_stores=self.secret_stores + extension.secret_stores,
            admission=extension.admission or self.admission,
            authenticator=extension.authenticator or self.authenticator,
            grant_sources=self.grant_sources + extension.grant_sources,
            roles=MappingProxyType({**self.roles, **extension.roles}),
        )

    def access(self) -> Access:
        """Who may call and what their grants mean; invalid role definitions fail here, at assembly."""
        return Access(self.authenticator or LocalAuthenticator(), self.roles, self.grant_sources)

    def metadata(self) -> MetaData:
        """The composed schema: table definitions and the rules each table declares in `info`."""
        metadata = MetaData(naming_convention=Base.metadata.naming_convention)
        for row in self.tables:
            table = row.__table__
            if not isinstance(table, Table):
                raise TypeError("Distribution rows must own concrete tables")
            if table.name.startswith(APP_PREFIX):
                raise ValueError(f"Distribution tables cannot use the reserved App namespace: {table.name}")
            if table.key in metadata.tables:
                raise ValueError(f"Duplicate table: {table.key}")
            table.to_metadata(metadata)
        return metadata

    def rules(self) -> list[str]:
        """Every rule in creation order, for schemas built from metadata (tests)."""
        return schema_rules(self.tables)

    def table_rules(self) -> dict[str, list[str]]:
        """Rules by table, for rendering into the migration that creates each table."""
        return {row.__tablename__: table_rules(row) for row in self.tables}


def _advance_threads(runtime: Runtime) -> Sweep:
    control = runtime.settings.control
    return Sweep(
        name="advance_threads",
        every=control.scan_seconds,
        run=ThreadAdvancer(runtime, batch=control.sweep_batch),
        timeout=max(30, control.scan_seconds * 10),
    )


def _realtime_cleanup(runtime: Runtime) -> Sweep:
    from a13n_service.runs.realtime_cleanup import reconcile

    return Sweep(
        name="realtime_cleanup",
        every=runtime.settings.worker.authority_seconds,
        run=partial(reconcile, runtime),
        timeout=max(30, runtime.settings.worker.lease_seconds),
    )


def _expire_leases(runtime: Runtime) -> Sweep:
    worker = runtime.settings.worker
    return Sweep(
        name="expire_leases",
        every=worker.authority_seconds,
        run=LeaseExpirer(runtime, batch=runtime.settings.control.sweep_batch),
        timeout=max(30, worker.lease_seconds),
    )


def _reconcile_tool_executions(runtime: Runtime) -> Sweep:
    return Sweep(
        name="reconcile_tool_executions",
        every=runtime.settings.worker.authority_seconds,
        run=partial(reconcile_tool_executions, runtime, limit=runtime.settings.control.sweep_batch),
        timeout=max(30, runtime.settings.worker.lease_seconds),
    )


def _poll_mcp_tasks(runtime: Runtime) -> Sweep:
    return Sweep(
        name="poll_mcp_tasks",
        every=runtime.settings.control.scan_seconds,
        run=partial(poll_mcp_tasks, runtime, limit=runtime.settings.control.sweep_batch),
        timeout=60,
    )


def _prune_tool_results(runtime: Runtime) -> Sweep:
    return Sweep(
        name="prune_tool_results",
        every=runtime.settings.control.scan_seconds,
        run=partial(prune_tool_results, runtime, limit=runtime.settings.control.sweep_batch),
        timeout=60,
    )


def _expire_credentials(runtime: Runtime) -> Sweep:
    return Sweep(
        name="expire_credentials",
        every=runtime.settings.auth.expiry_scan_seconds,
        run=partial(expire_credentials, runtime.storage, limit=runtime.settings.control.sweep_batch),
        timeout=60,
    )


def _recover_connection_operations(runtime: Runtime) -> Sweep:
    return Sweep(
        name="recover_connection_operations",
        every=runtime.settings.providers.operation_scan_seconds,
        run=partial(recover_operations, runtime.storage, limit=runtime.settings.control.sweep_batch),
        timeout=60,
    )


def _clean_thread_objects(runtime: Runtime) -> Sweep:
    return Sweep(name="clean_thread_objects", every=60, run=ThreadObjectCleaner(runtime), timeout=60)


def _reconcile_compactions(runtime: Runtime) -> Sweep:
    return Sweep(
        name="reconcile_compactions",
        every=runtime.settings.control.scan_seconds,
        run=partial(compaction_sweep, runtime, limit=runtime.settings.control.sweep_batch),
        timeout=60,
    )


_OUTBOX_KINDS: tuple[OutboxKind, ...] = (
    "webhook",
    "child_result",
    "tool_result",
    "browser_handback",
    "desktop_handback",
    "email",
    MEMORY_PURGE,
    CLEANUP,
)


def _deliver_outbox(runtime: Runtime, *, kind: OutboxKind) -> Sweep:
    settings = runtime.settings
    control = settings.control
    policies = dict(settings.outbox.policies)
    if kind == CLEANUP and settings.objects.backend == "s3":
        cleanup = policies[CLEANUP]
        # Bound claims before leasing: queued handlers would spend their I/O
        # budgets and leases waiting for this process's reserved connections.
        policies[CLEANUP] = cleanup.model_copy(
            update={"parallel": min(cleanup.parallel, settings.objects.cleanup_max_pool_connections)}
        )
    handlers: dict[OutboxKind, Callable[[], Handler]] = {
        "webhook": lambda: WebhookSender(
            runtime.storage, runtime.keys, runtime.endpoint_policy, timeout=control.webhook_timeout
        ),
        "child_result": lambda: child_results(runtime),
        "tool_result": lambda: tool_results(runtime),
        "browser_handback": lambda: handbacks(runtime),
        "desktop_handback": lambda: desktop_handbacks(runtime),
        "email": lambda: partial(deliver_mail, runtime.storage, runtime.keys, SmtpMailer(settings.auth.mail)),
        MEMORY_PURGE: lambda: MemoryPurger(runtime),
        CLEANUP: lambda: partial(clean, runtime),
    }
    return Sweep(
        name=f"deliver_outbox:{kind}",
        every=control.scan_seconds,
        run=Delivery(runtime.storage, {kind: handlers[kind]()}, owner=new_object_id("ctl"), policies=policies),
        timeout=2 * policies[kind].lease_seconds,
    )


def _report_backlog(runtime: Runtime) -> Sweep:
    return Sweep(
        name="report_backlog",
        every=REPORT_SECONDS,
        run=BacklogReporter(runtime.storage, runtime.settings.outbox.policies),
        timeout=10,
    )


def _purge_outbox(runtime: Runtime) -> Sweep:
    config = runtime.settings.outbox
    return Sweep(
        name="purge_outbox",
        every=config.purge_interval_seconds,
        run=partial(
            purge_settled,
            runtime.storage,
            policies=config.policies,
            limit=config.purge_batch,
            budget_seconds=config.purge_budget_seconds,
        ),
        timeout=60,
    )


def _evaluate_budgets(runtime: Runtime) -> Sweep:
    return Sweep(
        "evaluate_budgets", runtime.settings.control.scan_seconds, partial(evaluate_budgets, runtime), timeout=60
    )


def _prune_budget_usage(runtime: Runtime) -> Sweep:
    return Sweep("prune_budget_usage", 3600, partial(prune_budget_usage, runtime), timeout=60)


OSS = Distribution(
    platform_tools=(platform_catalog,),
    name="oss",
    tables=(
        AppDatabaseRow,
        OrganizationRow,
        WorkspaceRow,
        WorkspaceProvisioningRow,
        CloudflareDeploymentRow,
        PrincipalRow,
        PasswordRow,
        GrantRow,
        InvitationRow,
        InviteLinkRow,
        OIDCGrantRow,
        AccountConnectionRow,
        ApiKeyRow,
        TokenRow,
        AuditEventRow,
        OutboxRow,
        ModelProviderRow,
        ModelProviderOAuthRow,
        ModelRow,
        WebProviderRow,
        ConnectorProviderRow,
        ConnectorTriggerRow,
        ConnectorEventRow,
        EnvironmentProviderRow,
        BrowserProviderRow,
        BrowserRow,
        ThreadBrowserRow,
        BrowserTabRow,
        BrowserSelectionRow,
        BrowserDownloadRow,
        BrowserOperationRow,
        BrowserBlockedRow,
        EnvironmentTemplateRow,
        SecretStoreRow,
        EgressCredentialRow,
        SessionCredentialRow,
        ConnectionRow,
        SubscriptionRow,
        DataSourceRow,
        DashboardRow,
        DeviceRow,
        ScheduleRow,
        OccurrenceRow,
        UploadRow,
        AssetRow,
        SkillRow,
        SkillRevisionRow,
        AgentRow,
        FindingRow,
        AnalysisRow,
        FindingRecurrenceRow,
        FindingAutomationRow,
        FindingDispatchRow,
        AgentRevisionRow,
        MemoryProviderRow,
        MemoryRow,
        MemorySpaceRow,
        MemoryFileStoreRow,
        MemoryFileRow,
        MemoryFileRevisionRow,
        MemoryRecordSourceRow,
        RealtimeCallRow,
        RealtimeTicketRow,
        SessionRow,
        SpaceOrganizationRow,
        FileOrganizationRow,
        OrganizationProgressRow,
        MemoryOrganizationRow,
        ThreadRow,
        ThreadObjectRow,
        ThreadCodeActRow,
        ToolExecutionRow,
        EnvironmentRow,
        EnvironmentBootstrapSnapshotRow,
        ClientSettingsRow,
        E2BDesktopTemplateRow,
        ModalDesktopImageRow,
        DaytonaDesktopSnapshotRow,
        VercelDesktopSnapshotRow,
        DesktopBlockedRow,
        DesktopControlRow,
        DesktopViewerRow,
        ThreadEnvironmentRow,
        ThreadExecutionContextRow,
        ThreadSessionBindingRow,
        ThreadMemoryRow,
        InboxEntryRow,
        RunRow,
        PendingAnswerRow,
        RunItemPageRow,
        AttemptRow,
        CompactionRow,
        ModelDispatchRow,
        UsageRecordRow,
        BudgetRow,
        BudgetUsageRow,
        BudgetAlertRow,
    ),
    routers=(
        tenancy_router,
        organization_router,
        member_router,
        providers_router,
        environment_provider_lifecycle_router,
        cloudflare_deployments_router,
        provider_deletion_router,
        models_router,
        agents_router,
        uploads_router,
        assets_router,
        asset_listing_router,
        storage_router,
        skills_router,
        subscriptions_router,
        metrics_data_sources_router,
        dashboards_router,
        egress_credentials_router,
        secret_stores_router,
        credential_sessions_router,
        devices_router,
        schedules_router,
        runs_router,
        tool_executions_router,
        usage_router,
        budgets_router,
        traces_router,
        findings_router,
        environment_templates_router,
        environments_router,
        client_pairing_router,
        client_environments_router,
        browsers_router,
        desktop_control_router,
        memories_router,
        memory_spaces_router,
        thread_memories_router,
        space_execution_router,
        memory_organizations_router,
        connections_router,
        connector_providers_router,
        connector_events_router,
    ),
    migrations=(Path(__file__).parent / "migrations" / "versions",),
    sweeps=(
        _evaluate_budgets,
        _prune_budget_usage,
        schedule_sweep,
        _advance_threads,
        organization_sweep,
        finding_automation_sweep,
        _expire_leases,
        _realtime_cleanup,
        _reconcile_compactions,
        _clean_thread_objects,
        _reconcile_tool_executions,
        _poll_mcp_tasks,
        _prune_tool_results,
        desktop_control_sweep,
        browser_sweep,
        browser_control_sweep,
        _expire_credentials,
        maintenance_sweep,
        partial(cloudflare_deployment_sweep, factory=smoke_gateway),
        renewal_sweep,
        _recover_connection_operations,
        connector_delivery_sweep,
        connector_subscription_sweep,
        *(partial(_deliver_outbox, kind=kind) for kind in _OUTBOX_KINDS),
        _purge_outbox,
        _report_backlog,
    ),
    providers=(
        *BUILT_IN_MODEL_PROVIDERS,
        *built_in_web_providers(),
        *BUILT_IN_CONNECTOR_PROVIDERS,
        *BUILT_IN_ENVIRONMENT_PROVIDERS,
        *BUILT_IN_MEMORY_PROVIDERS,
    ),
    secret_stores=(
        VaultKV2,
        AwsSecretsManager,
        AwsSSM,
        GcpSecretManager,
        AzureKeyVault,
        OnePasswordConnect,
        Infisical,
        Doppler,
        BitwardenSM,
        OnePasswordSDK,
    ),
    roles=BUILT_IN_ROLES,
)

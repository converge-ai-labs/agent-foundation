"""Invariants every table of the composed schema keeps, checked on metadata rather than table by table."""

from a13n_service.distribution import OSS
from sqlalchemy import ForeignKeyConstraint, String

# Join tables are keyed by what they join, usage facts by the Harness's own record IDs, and a memory's store and
# revisions by the memory, provider authorization by its provider, provisioning facts by workspace/component, and a
# run's display pages by ordinal and pending answers by tool call. Memory organization state is keyed by Space or Memory;
# successful history consumption is keyed by target Memory and source Run;
# model dispatches are keyed by Harness call ID. Browser bindings use Thread/Browser pairs; tabs and selections use
# Browser/target and Browser/Thread pairs; downloads use Browser/generation/GUID. Every other row has a Service object ID.
NOT_OBJECT_KEYED = {
    "app_databases",  # Deployment namespace ownership is keyed by the installed App ID.
    "browser_downloads",
    "budget_usage",  # Budget, period, reset generation and stripe key the projection.
    "client_environment_settings",
    "environment_bootstrap_snapshots",
    "browser_tabs",
    "browser_selections",
    "thread_browsers",
    "finding_automation",
    "finding_dispatches",
    "memory_file_revisions",
    "memory_file_stores",
    "memory_record_sources",
    "model_provider_oauth",
    "model_dispatches",
    "passwords",
    "pending_answers",
    "realtime_calls",
    "realtime_tickets",
    "run_item_pages",
    "service_account_connections",
    "memory_space_organizations",
    "memory_file_organizations",
    "memory_organization_progress",
    "thread_codeact",
    "thread_environments",
    "thread_execution_contexts",
    "thread_session_bindings",
    "thread_session_credentials",
    "thread_memories",
    "usage_records",
    "workspace_provisioning",
}


def test_rows_have_object_ids_unless_keyed_by_another_owner() -> None:
    metadata = OSS.metadata()
    keyed = {
        name
        for name, table in metadata.tables.items()
        if [column.name for column in table.primary_key.columns] == ["id"]
        and isinstance(table.c.id.type, String)
        and table.c.id.type.length == 72
    }
    assert set(metadata.tables) - keyed == NOT_OBJECT_KEYED
    assert list(metadata.tables["service_account_connections"].primary_key.columns.keys()) == [
        "account_id",
        "connection_id",
    ]
    assert list(metadata.tables["budget_usage"].primary_key.columns.keys()) == [
        "budget_id",
        "period_start",
        "reset_seq",
        "stripe",
    ]
    assert list(metadata.tables["realtime_calls"].primary_key.columns.keys()) == ["run_id"]
    assert list(metadata.tables["realtime_tickets"].primary_key.columns.keys()) == ["digest"]
    assert list(metadata.tables["client_environment_settings"].primary_key.columns.keys()) == ["environment_id"]
    assert list(metadata.tables["environment_bootstrap_snapshots"].primary_key.columns.keys()) == [
        "environment_id",
        "working_directory",
    ]
    assert [column.name for column in metadata.tables["thread_browsers"].primary_key.columns] == [
        "thread_id",
        "browser_id",
    ]
    assert [column.name for column in metadata.tables["browser_downloads"].primary_key.columns] == [
        "browser_id",
        "generation",
        "guid",
    ]
    assert [column.name for column in metadata.tables["browser_tabs"].primary_key.columns] == [
        "browser_id",
        "target_id",
    ]
    assert [column.name for column in metadata.tables["browser_selections"].primary_key.columns] == [
        "browser_id",
        "thread_id",
    ]
    assert list(metadata.tables["finding_automation"].primary_key.columns.keys()) == ["workspace_id"]
    assert list(metadata.tables["finding_dispatches"].primary_key.columns.keys()) == [
        "workspace_id",
        "principal_id",
        "request_key",
    ]
    assert [column.name for column in metadata.tables["model_dispatches"].primary_key.columns] == ["call_id"]
    assert [column.name for column in metadata.tables["thread_codeact"].primary_key.columns] == ["thread_id"]
    assert [column.name for column in metadata.tables["thread_execution_contexts"].primary_key.columns] == ["thread_id"]
    assert list(metadata.tables["thread_session_credentials"].primary_key.columns.keys()) == [
        "thread_id",
        "environment_id",
        "binding_name",
        "session_version",
        "env",
    ]
    assert [column.name for column in metadata.tables["memory_space_organizations"].primary_key.columns] == ["space_id"]
    assert [column.name for column in metadata.tables["memory_file_organizations"].primary_key.columns] == ["memory_id"]
    assert [column.name for column in metadata.tables["memory_organization_progress"].primary_key.columns] == [
        "memory_id",
        "source_run_id",
    ]
    assert [column.name for column in metadata.tables["memory_record_sources"].primary_key.columns] == [
        "memory_id",
        "record_id",
    ]
    assert [column.name for column in metadata.tables["pending_answers"].primary_key.columns] == [
        "run_id",
        "tool_call_id",
    ]


def test_workspace_owned_rows_reference_their_workspace_by_tenant_pair() -> None:
    """A row can never name a workspace of another organization: its workspace reference includes the organization."""
    missing = []
    for name, table in OSS.metadata().tables.items():
        if name == "workspaces" or not {"organization_id", "workspace_id"} <= set(table.c.keys()):
            continue
        pairs = {
            (tuple(fk.column_keys), tuple(element.target_fullname for element in fk.elements))
            for fk in table.constraints
            if isinstance(fk, ForeignKeyConstraint)
        }
        if (("organization_id", "workspace_id"), ("workspaces.organization_id", "workspaces.id")) not in pairs:
            missing.append(name)
    assert missing == []

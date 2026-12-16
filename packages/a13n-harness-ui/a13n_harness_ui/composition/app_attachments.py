"""Capture App rules at admission and reconstruct only the captured identities."""

from a13n_harness.errors import PluginError
from a13n_harness.plugin_factories import HarnessPluginFactoryContext
from a13n_harness.plugins import PluginSource

from a13n_harness_ui.app_plugin_types import AppHost, AppIngress, AppPurpose, AttachTarget
from a13n_harness_ui.app_plugins import AppPluginCatalog, NativeAttachment
from a13n_harness_ui.errors import CompositionError

from .models import DependencyProvenance, ResolvedAgentNode, ResolvedPluginRecipe, ResolvedRunComposition

_DEFAULT_INGRESS: dict[AppHost, AppIngress] = {
    "webui": "owner_browser",
    "terminal": "terminal",
    "cli": "cli",
    "acp_stdio": "acp_client",
    "embedded": "system",
}


def _provenance(attachment: NativeAttachment) -> DependencyProvenance:
    factory = attachment.registration
    return DependencyProvenance(
        kind="app_attachment",
        key=attachment.plugin_id,
        source="installed" if attachment.app.distribution is not None else "host",
        class_module=factory.class_module,
        class_qualname=factory.class_qualname,
        import_target=factory.import_target,
        distribution_name=factory.distribution_name,
        distribution_version=factory.distribution_version,
        app_version=attachment.app.definition.version,
    )


def capture_app_attachments(
    catalog: AppPluginCatalog | None,
    composition: ResolvedRunComposition,
    *,
    ingress: AppIngress | None = None,
    parent: ResolvedRunComposition | None = None,
    root_thread_id: str | None = None,
) -> ResolvedRunComposition:
    node = composition.root
    if catalog is None:
        return composition
    ingress = ingress or (parent.app_ingress if parent is not None else None) or _DEFAULT_INGRESS[catalog.host]
    if not isinstance(node, ResolvedAgentNode):
        return composition.model_copy(update={"app_host": catalog.host, "app_ingress": ingress})
    if node.source_kind == "computer":
        return composition
    purpose: AppPurpose = "conversation"
    if node.source_kind == "memory":
        purpose = "memory_organization"
    elif node.source_kind == "bot":
        purpose = "bot"
    elif node.source_kind == "live":
        purpose = "live_executor"
    lineage = parent or composition
    if lineage.owner_app_id is not None:
        purpose = "app_thread"
    coordinator_id = lineage.app_coordinator_thread_id or lineage.coordinator_thread_id
    if coordinator_id is None and lineage.role == "coordinator":
        coordinator_id = lineage.thread_id
    target = AttachTarget(
        host=catalog.host,
        ingress=ingress,
        purpose=purpose,
        role="subagent" if parent is not None else composition.role or "ordinary",
        source_kind=node.source_kind,
        source_id=node.source_id,
        base_agent_id=node.base_agent_id,
        roster_name=node.roster_name,
        thread_id=composition.thread_id,
        root_thread_id=root_thread_id or composition.thread_id,
        project_id=composition.project_id,
        parent_thread_id=parent.thread_id if parent is not None else None,
        coordinator_thread_id=coordinator_id,
        owner_app_id=lineage.owner_app_id,
        app_key=lineage.app_key,
    )
    recipes = [item for item in node.harness_plugins if item.app_id is None]
    dependencies = [item for item in composition.dependencies if item.kind != "app_attachment"]
    plugin_ids = {item.plugin_id for item in recipes}
    for attachment in catalog.select(target):
        if attachment.plugin_id in plugin_ids or len(recipes) >= 128:
            catalog.report_attachment_unavailable(attachment)
            continue
        recipe = ResolvedPluginRecipe(
            plugin_id=attachment.plugin_id,
            plugin_key=attachment.registration.plugin_key,
            app_id=attachment.app.definition.app_id,
            configuration=dict(attachment.configuration),
        )
        try:
            _plugin_source(attachment, recipe, host=catalog.host, ingress=ingress).factory()
        except Exception as exc:
            # Harness sanitizes factory errors for callers; retain the original traceback in process logs.
            cause = exc.__context__ if isinstance(exc, PluginError) and exc.__suppress_context__ else None
            catalog.report_attachment_failed(attachment, cause or exc)
            continue
        recipes.append(recipe)
        dependencies.append(_provenance(attachment))
    return composition.model_copy(
        update={
            "root": node.model_copy(update={"harness_plugins": tuple(recipes)}),
            "dependencies": tuple(dependencies),
            "app_host": catalog.host,
            "app_ingress": ingress,
            "app_coordinator_thread_id": coordinator_id,
            "owner_app_id": lineage.owner_app_id,
            "app_key": lineage.app_key,
        }
    )


def _plugin_source(
    attachment: NativeAttachment,
    recipe: ResolvedPluginRecipe,
    *,
    host: AppHost | None,
    ingress: AppIngress | None,
) -> PluginSource:
    return attachment.factory.plugin_source(
        HarnessPluginFactoryContext(
            plugin_key=recipe.plugin_key,
            plugin_id=recipe.plugin_id,
            configuration=recipe.configuration,
            extensions={"app_id": recipe.app_id, "host": host, "ingress": ingress},
        )
    )


def reconstruct_app_attachments(
    catalog: AppPluginCatalog | None,
    composition: ResolvedRunComposition,
) -> tuple[PluginSource, ...]:
    node = composition.require_native_root()
    provenance = {item.key: item for item in composition.dependencies if item.kind == "app_attachment"}
    result = []
    for recipe in node.harness_plugins:
        if recipe.app_id is None:
            continue
        attachment = None if catalog is None else catalog.attachments.get(recipe.plugin_id)
        if (
            attachment is None
            or recipe.app_id != attachment.app.definition.app_id
            or recipe.plugin_key != attachment.registration.plugin_key
            or provenance.get(recipe.plugin_id) != _provenance(attachment)
        ):
            raise CompositionError(
                "A captured App Plugin attachment is unavailable or incompatible; restore the matching App to continue.",
                code="app_attachment_incompatible",
                details={"app_id": recipe.app_id, "plugin_id": recipe.plugin_id},
            )
        result.append(_plugin_source(attachment, recipe, host=composition.app_host, ingress=composition.app_ingress))
    return tuple(result)


def retain_deferred_app_attachments(
    catalog: AppPluginCatalog | None,
    composition: ResolvedRunComposition,
    previous: ResolvedRunComposition,
) -> ResolvedRunComposition:
    if not isinstance(previous.root, ResolvedAgentNode):
        return composition
    recipes = tuple(item for item in previous.root.harness_plugins if item.app_id is not None)
    root = composition.root
    try:
        if not isinstance(root, ResolvedAgentNode):
            if not recipes:
                return composition
            raise CompositionError(
                "The current Agent cannot restore the captured App attachments.",
                code="app_attachment_incompatible",
                details={"app_id": recipes[0].app_id, "plugin_id": recipes[0].plugin_id},
            )
        reconstruct_app_attachments(catalog, previous)
        if {item.plugin_id for item in recipes} & {item.plugin_id for item in root.harness_plugins} or len(
            root.harness_plugins
        ) + len(recipes) > 128:
            raise CompositionError("Captured App Plugin instance conflict.", code="app_attachment_incompatible")
    except CompositionError as exc:
        raise CompositionError(
            "The deferred tool surface changed. Restore the captured App Plugin before resolving this decision.",
            code="deferred_surface_mismatch",
            details=exc.details,
        ) from exc
    return composition.model_copy(
        update={
            "root": root.model_copy(update={"harness_plugins": (*root.harness_plugins, *recipes)}),
            "dependencies": (
                *composition.dependencies,
                *(item for item in previous.dependencies if item.kind == "app_attachment"),
            ),
            "app_host": previous.app_host,
            "app_ingress": previous.app_ingress,
            "app_coordinator_thread_id": previous.app_coordinator_thread_id,
        }
    )

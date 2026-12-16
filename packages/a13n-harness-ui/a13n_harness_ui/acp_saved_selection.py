"""Match a durable ACP observation to the currently selected Agent and cwd."""

from __future__ import annotations

from a13n_harness_ui.acp_sessions import AcpSessionState, acp_options_scope, acp_session_digest
from a13n_harness_ui.composition import ResolvedRunComposition
from a13n_harness_ui.composition.models import ResolvedAcpNode
from a13n_harness_ui.errors import StoreIntegrityError
from a13n_harness_ui.storage import LocalStore, Thread
from a13n_harness_ui.storage.continuations import ContinuationPayload
from a13n_harness_ui.thread_files import ThreadFiles


async def saved_acp_selection_matches(
    store: LocalStore, thread_files: ThreadFiles | None, thread: Thread, saved: AcpSessionState, scope: str
) -> bool:
    if saved.options_scope is not None:
        return saved.options_scope == scope
    # Preview and fork snapshots can store the scope directly, without a peer session.
    if saved.digest == scope:
        return True
    # An older executed session stores an execution digest; verify it against the selected Run.
    if thread.continuation is None or saved.session_id is None:
        return False
    try:
        manifest = (await store.objects.read_model(thread.continuation, ContinuationPayload)).root
        composition = await store.objects.read_model(manifest.run_composition, ResolvedRunComposition)
    except StoreIntegrityError:
        return False
    if composition.thread_id != thread.thread_id or not isinstance(composition.root, ResolvedAcpNode):
        return False
    roots = composition.project_roots
    files = thread_files.directory(thread.thread_id) if thread_files is not None else None
    if roots:
        cwd = roots[0]
    elif files is not None:
        cwd = str(files / "tmp")
    else:
        return False
    return acp_options_scope(composition.root.resource, roots[0] if roots else None) == scope and (
        acp_session_digest(composition.root, cwd, roots[1:], files, composition.role, composition) == saved.digest
    )

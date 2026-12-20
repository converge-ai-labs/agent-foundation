import errno
import sys
from pathlib import Path
from uuid import uuid4

from a13n_harness_ui.storage.continuations import ContinuationDisplay, ContinuationState
from a13n_harness_ui.storage.contracts import Continuation, ReferencedContinuation
from a13n_harness_ui.storage.objects import ImmutableObjectStore, ObjectKind, ObjectRef


def unlink_permission_error(path: Path, message: str, winerror: int | None) -> PermissionError:
    if winerror is None:
        return PermissionError(errno.EACCES, message, str(path))
    if sys.platform == "win32":
        return PermissionError(errno.EACCES, message, str(path), winerror)
    # The exception constructor ignores its winerror argument on POSIX.
    error = PermissionError(errno.EACCES, message, str(path))
    error.winerror = winerror
    return error


async def publish_v1_display(objects: ImmutableObjectStore, value: Continuation) -> ObjectRef:
    """Publish the released graph for regression tests of legacy reachability."""
    checkpoint_id = uuid4().hex
    native = await objects.publish_model(
        object_kind=ObjectKind.continuation_state,
        value=ContinuationState(checkpoint_id=checkpoint_id, harness_state=value.harness_state),
    )
    display = None
    if value.display is not None:
        display = (
            await objects.publish_model(
                object_kind=ObjectKind.continuation_display,
                payload_codec_version="1",
                value=ContinuationDisplay(
                    checkpoint_id=checkpoint_id,
                    archive=value.display,
                    recent_prefix=value.display.recent_prefix,
                    sealed_prefixes=value.display.sealed_prefixes,
                ),
            )
        ).ref
    fields = value.model_dump(exclude={"harness_state", "display"})
    manifest = ReferencedContinuation.model_validate(
        dict(
            **fields,
            checkpoint_id=checkpoint_id,
            native_state=native.ref,
            display=display,
        )
    )
    return (await objects.publish_model(object_kind=ObjectKind.continuation, value=manifest)).ref

"""Render a compact snapshot using the live stream's replay frames."""

from a13n_harness_ui.interactive.rendering import StreamRenderer
from a13n_harness_ui.live import _RootStream
from a13n_stream_protocol.display import DisplayFold


def render_snapshot(renderer: StreamRenderer, fold: DisplayFold) -> None:
    replay = _RootStream("thread", fold.run_id, None, items=fold.items, position=fold.position).capture()
    renderer.begin_display_snapshot()
    for batch in replay.batches():
        for event in batch:
            renderer.ingest(event.event_type, event.payload, run_id=fold.run_id)

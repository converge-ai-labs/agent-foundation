"""Logical preview budgets must not become physical terminal-row truncation."""

from a13n_harness_ui.interactive.rows import RowStore
from a13n_harness_ui.interactive.transcript import Transcript, TranscriptControl


def text(transcript, width=40):
    transcript.render(width)
    return "\n".join("".join(fragment[1] for fragment in row) for row in transcript.rows)


def test_wrapped_preview_pages_are_reused_and_cleaned_on_resize_replace_and_close():
    transcript = Transcript(max_rows=8)
    try:
        block_id = transcript.append("full details", kind="tool")
        transcript.preview(block_id, "Run " + "x" * 900)
        first = text(transcript, 20)
        store = transcript.blocks[block_id].preview_rows
        assert isinstance(store, RowStore)
        assert len(store) > 8 and len(store.pages) <= 2
        text(transcript, 20)
        assert transcript.blocks[block_id].preview_rows is store
        TranscriptControl(transcript).create_content(30, 5)
        assert store.closed and not store.path.exists()
        current = transcript.blocks[block_id].preview_rows
        assert isinstance(current, RowStore)
        assert "x" * 900 == first.replace("\n", "").removeprefix("Run ")
        transcript.replace(block_id, "updated details")
        assert current.closed and not current.path.exists()
        text(transcript, 30)
        final = transcript.blocks[block_id].preview_rows
    finally:
        transcript.close()
    assert isinstance(final, RowStore) and final.closed and not final.path.exists()

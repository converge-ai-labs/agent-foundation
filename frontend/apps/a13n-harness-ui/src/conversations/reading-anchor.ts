type Candidate = { id: string; contentTop: number };

export type ReadingAnchor = Candidate & {
  item?: { id: string; ordinal: number };
  turn?: string;
  alternatives?: Candidate[];
};

export function captureReadingAnchor(
  reader: HTMLElement,
): ReadingAnchor | undefined {
  const top = reader.getBoundingClientRect().top;
  const bottom = top + reader.clientHeight;
  const container = reader.closest("[data-execution-reader]");
  const alternatives: Candidate[] = [];
  let anchor: ReadingAnchor | undefined;
  for (const row of reader.querySelectorAll<HTMLElement>(
    "[data-reading-anchor]",
  )) {
    // Clipped Work log rows belong to their own reader.
    if (row.closest("[data-execution-reader]") !== container) continue;
    const rect = row.getBoundingClientRect();
    if (rect.top >= bottom) break;
    if (!rect.height || rect.bottom <= top) continue;
    const candidate = {
      id: row.dataset.readingAnchor!,
      contentTop: rect.top - top + reader.scrollTop,
    };
    if (!anchor) {
      anchor = {
        ...candidate,
        item:
          row.dataset.readingItem && row.dataset.readingOrdinal
            ? {
                id: row.dataset.readingItem,
                ordinal: Number(row.dataset.readingOrdinal),
              }
            : undefined,
        turn: row.closest<HTMLElement>("[data-turn-id]")?.dataset.turnId,
        alternatives,
      };
    } else {
      alternatives.push(candidate);
      if (alternatives.length === 2) break;
    }
  }
  return anchor;
}

// Only compensate for content moving above the reader. Its current scrollTop
// includes any compositor movement since the last scroll event.
export function restoreReadingAnchor(
  reader: HTMLElement,
  anchor?: ReadingAnchor,
  prependHeight = 0,
) {
  if (anchor) {
    const container = reader.closest("[data-execution-reader]");
    for (const candidate of [anchor, ...(anchor.alternatives ?? [])]) {
      const selector = `[data-reading-anchor="${CSS.escape(candidate.id)}"]`;
      for (const target of reader.querySelectorAll<HTMLElement>(selector)) {
        if (target.closest("[data-execution-reader]") !== container) continue;
        const rect = target.getBoundingClientRect();
        if (!rect.height) continue;
        const delta =
          rect.top -
          reader.getBoundingClientRect().top +
          reader.scrollTop -
          candidate.contentTop;
        if (delta) reader.scrollTop += delta;
        return !delta && candidate === anchor;
      }
    }
  }
  if (prependHeight > 0) reader.scrollTop += prependHeight;
  return false;
}

export type EarlierRead = { source: string; boundary: string; height: number };

// A height fallback is safe only on the commit that actually extended this
// window. Bot history and publications can extend it in separate commits.
export function prependHeight(
  pending: { current: EarlierRead | null },
  reader: HTMLElement,
  source: string,
  boundary: string,
  fetching: boolean,
) {
  const previous = pending.current;
  if (!previous) return 0;
  const height = reader.scrollHeight;
  pending.current =
    fetching && previous.source === source
      ? { source, boundary, height }
      : null;
  return previous.source === source && previous.boundary !== boundary
    ? height - previous.height
    : 0;
}

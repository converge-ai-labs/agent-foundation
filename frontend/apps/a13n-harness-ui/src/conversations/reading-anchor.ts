export type ReadingAnchor = {
  id: string;
  item?: { id: string; ordinal: number };
  turn?: string;
  offset: number;
};

export function captureReadingAnchor(
  reader: HTMLElement,
): ReadingAnchor | undefined {
  const top = reader.getBoundingClientRect().top;
  const row = [
    ...reader.querySelectorAll<HTMLElement>("[data-reading-anchor]"),
  ].find((element) => {
    // Nested execution readers own their anchors; their clipped rows must not
    // become anchors for the surrounding conversation.
    if (
      element.closest("[data-execution-reader]") !==
      reader.closest("[data-execution-reader]")
    )
      return false;
    const rect = element.getBoundingClientRect();
    return rect.height > 0 && rect.bottom > top;
  });
  return row
    ? {
        id: row.dataset.readingAnchor!,
        item:
          row.dataset.readingItem && row.dataset.readingOrdinal
            ? {
                id: row.dataset.readingItem,
                ordinal: Number(row.dataset.readingOrdinal),
              }
            : undefined,
        turn: row.closest<HTMLElement>("[data-turn-id]")?.dataset.turnId,
        offset: row.getBoundingClientRect().top - top,
      }
    : undefined;
}

export function restoreReadingAnchor(
  reader: HTMLElement,
  anchor?: ReadingAnchor,
) {
  if (!anchor) return false;
  const container = reader.closest("[data-execution-reader]");
  const selector = `[data-reading-anchor="${CSS.escape(anchor.id)}"]`;
  let target = reader.querySelector<HTMLElement>(selector);
  if (target && target.closest("[data-execution-reader]") !== container)
    target =
      Array.from(reader.querySelectorAll<HTMLElement>(selector)).find(
        (candidate) =>
          candidate.closest("[data-execution-reader]") === container,
      ) ?? null;
  let rect = target?.getBoundingClientRect();
  const exact = !!rect?.height;
  if (!exact && anchor.turn !== undefined)
    rect = reader
      .querySelector<HTMLElement>(`[data-turn-id="${CSS.escape(anchor.turn)}"]`)
      ?.getBoundingClientRect();
  if (rect?.height) {
    const offset = exact ? anchor.offset : 16;
    const delta = rect.top - reader.getBoundingClientRect().top - offset;
    if (delta) reader.scrollTop += delta;
  }
  return exact;
}

export type PrependAnchor = {
  top: number;
  height: number;
  reading?: ReadingAnchor;
};

export function capturePrependAnchor(reader: HTMLElement): PrependAnchor {
  return {
    top: reader.scrollTop,
    height: reader.scrollHeight,
    reading: captureReadingAnchor(reader),
  };
}

export function restorePrependAnchor(
  reader: HTMLElement,
  anchor: PrependAnchor,
) {
  if (!restoreReadingAnchor(reader, anchor.reading))
    reader.scrollTop = anchor.top + reader.scrollHeight - anchor.height;
}

import type { LineRange } from "./buffer";
import type { PatchLayout, PatchRow, PatchSide } from "./patch";

export type SelectionSide = PatchSide | "unified";
export type PatchSelection = {
  side: SelectionSide;
  start: number;
  end: number;
  from: number;
  to: number;
  kind: "text" | "gutter";
};

export function patchCell(
  layout: PatchLayout,
  side: SelectionSide,
  index: number,
) {
  return side === "old" ? layout.rows[index]?.old : layout.rows[index]?.new;
}

function position(container: Node, offset: number) {
  const element =
    container.nodeType === Node.ELEMENT_NODE
      ? (container as Element)
      : container.parentElement;
  const cell = element?.closest<HTMLElement>("[data-patch-text]");
  if (!cell) return;
  const range = cell.ownerDocument.createRange();
  range.selectNodeContents(cell);
  range.setEnd(container, offset);
  return {
    cell,
    index: Number(cell.dataset.patchText),
    offset: range.toString().length,
    side: cell.dataset.patchSide as SelectionSide,
  };
}

export function nativePatchSelection(
  root: HTMLElement,
  selection: Selection | null,
  layout: PatchLayout,
): PatchSelection | undefined {
  const endpoints = nativePatchEndpoints(root, selection);
  if (!endpoints || selection?.isCollapsed) return;
  const { from, to } = endpoints;
  let end = to.index;
  let lastOffset = to.offset;
  if (end > from.index && !lastOffset) {
    do {
      end--;
    } while (end > from.index && !patchCell(layout, from.side, end));
    lastOffset = patchCell(layout, from.side, end)?.text.length ?? 0;
  }
  return {
    side: from.side,
    start: from.index,
    end,
    from: from.offset,
    to: lastOffset,
    kind: "text",
  };
}

export function nativePatchEndpoints(
  root: HTMLElement,
  selection: Selection | null,
) {
  if (!selection || selection.rangeCount !== 1) return;
  const range = selection.getRangeAt(0);
  const from = position(range.startContainer, range.startOffset);
  const to = position(range.endContainer, range.endOffset);
  if (
    from &&
    to &&
    root.contains(from.cell) &&
    root.contains(to.cell) &&
    from.side === to.side
  )
    return { from, to };
}

export function selectionDetails(
  layout: PatchLayout,
  unified: PatchLayout,
  selection: PatchSelection,
) {
  const { start, end, side } = selection;
  const first = patchCell(layout, side, start);
  const last = patchCell(layout, side, end);
  if (!first || !last) return;
  const range: LineRange = {
    start_line: Math.min(first.rawPatchLine, last.rawPatchLine),
    end_line: Math.max(first.rawPatchLine, last.rawPatchLine),
  };
  let newLine: number | undefined;
  if (side !== "old") {
    for (let i = start; i <= end && newLine == null; i++)
      newLine = patchCell(layout, side, i)?.newLine;
  }
  const opposite = side === "old" ? "addition" : "deletion";
  const includesPaired =
    side !== "unified" &&
    unified.rows.some(
      ({ new: row }) =>
        row &&
        row.rawPatchLine > range.start_line &&
        row.rawPatchLine < range.end_line &&
        row.kind === opposite,
    );
  return { range, newLine, includesPaired };
}

export function selectedPatchText(
  layout: PatchLayout,
  selection: PatchSelection,
) {
  const { start, end, side, from, to, kind } = selection;
  const lines: string[] = [];
  for (let i = start; i <= end; i++) {
    const row = patchCell(layout, side, i);
    if (!row || row.kind === "hunk" || row.kind === "marker") continue;
    lines.push(
      row.text.slice(
        kind === "text" && i === start ? from : 0,
        kind === "text" && i === end ? to : undefined,
      ),
    );
  }
  return lines.join("\n");
}

export function isCodeRow(row: PatchRow) {
  return (
    row.kind === "context" || row.kind === "addition" || row.kind === "deletion"
  );
}

import { diffChars, diffWordsWithSpace } from "diff";
import { supportsLineRanges } from "./buffer";

export type DiffMode = "unified" | "split";
export type PatchSide = "old" | "new";
export type Span = readonly [from: number, to: number];
export type PatchRow = {
  kind: "context" | "addition" | "deletion" | "hunk" | "marker" | "raw";
  rawPatchLine: number;
  text: string;
  oldLine?: number;
  newLine?: number;
  side?: PatchSide;
};
export type PatchHunk = {
  header: PatchRow;
  rows: PatchRow[];
};
export type PatchMetadata =
  | { kind: "mode"; from?: string; to?: string }
  | { kind: "rename" | "copy"; from: string; to: string }
  | { kind: "submodule"; from?: string; to?: string; dirty: boolean };
export type ParsedPatch = {
  metadata: PatchMetadata[];
  hunks: PatchHunk[];
  raw?: PatchRow[];
  fallback?: "conflict" | "unrecognized" | "large";
  supportsRanges: boolean;
  added: number;
  deleted: number;
  hasLongLines: boolean;
};

// Keep the document well below browser layout height limits, even at large
// code sizes. The extreme fallback keeps the complete patch downloadable.
const MAX_ROWS = 60_000;
export const MAX_DISPLAY_CHARS = 8_000;
const RAW_PREVIEW_ROWS = 300;
const hunkPattern = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: (.*))?$/;
const gitlink = "160000";

export function hunkLabel(text: string, side: PatchSide | "unified") {
  const match = hunkPattern.exec(text);
  if (!match) return { range: text, context: "" };
  const [, old, oldCount, newer, newCount, context] = match;
  const oldRange = `-${old}${oldCount == null ? "" : `,${oldCount}`}`;
  const newRange = `+${newer}${newCount == null ? "" : `,${newCount}`}`;
  const ranges =
    side === "old"
      ? oldRange
      : side === "new"
        ? newRange
        : `${oldRange} ${newRange}`;
  return {
    range: `@@ ${ranges} @@`,
    context: side !== "old" && context != null ? ` ${context}` : "",
  };
}

type Section = {
  fromMode?: string;
  toMode?: string;
  indexMode?: string;
  transfer?: "rename" | "copy";
  fromPath?: string;
  toPath?: string;
  hunks: PatchHunk[];
};

function newSection(): Section {
  return { hunks: [] };
}

export function parsePatch(
  text: string,
  path = "",
  originalPath?: string | null,
): ParsedPatch {
  // Git delimits patch records with LF. Match Python's capture line numbers
  // only when additional separators don't split a Git record into two.
  const supportsRanges = supportsLineRanges(text) && !/\r(?!\n)/.test(text);
  const patch: ParsedPatch = {
    metadata: [],
    hunks: [],
    supportsRanges,
    added: 0,
    deleted: 0,
    hasLongLines: false,
  };
  const sections: Section[] = [];
  let section = newSection();
  let hunk: PatchHunk | undefined;
  let remainingOld = 0;
  let remainingNew = 0;
  let oldLine = 0;
  let newLine = 0;
  let previous: PatchRow | undefined;
  let rawPatchLine = 0;
  const fallback = (
    reason: NonNullable<ParsedPatch["fallback"]>,
  ): ParsedPatch => {
    const raw: PatchRow[] = [];
    let at = 0;
    let line = 0;
    while (
      at < text.length &&
      raw.length < (reason === "large" ? RAW_PREVIEW_ROWS : MAX_ROWS)
    ) {
      const next = text.indexOf("\n", at);
      const end = next < 0 ? text.length : next;
      raw.push({
        kind: "raw",
        rawPatchLine: ++line,
        text: text.slice(at, end).replace(/\r$/, ""),
      });
      at = end + 1;
    }
    return {
      metadata: [],
      hunks: [],
      raw,
      fallback: at < text.length ? "large" : reason,
      supportsRanges,
      added: 0,
      deleted: 0,
      hasLongLines: raw.some((row) => row.text.length > MAX_DISPLAY_CHARS),
    };
  };
  for (let at = 0; at < text.length;) {
    if (++rawPatchLine > MAX_ROWS) return fallback("large");
    const next = text.indexOf("\n", at);
    const end = next < 0 ? text.length : next;
    const content = text.slice(at, end);
    const line =
      next >= 0 && content.endsWith("\r") ? content.slice(0, -1) : content;
    at = end + 1;
    patch.hasLongLines ||= line.length > MAX_DISPLAY_CHARS;
    if (hunk && previous && line === "\\ No newline at end of file") {
      hunk.rows.push({
        kind: "marker",
        rawPatchLine,
        text: line,
        side:
          previous.kind === "addition"
            ? "new"
            : previous.kind === "deletion"
              ? "old"
              : undefined,
      });
      previous = undefined;
      continue;
    }
    if (hunk && (remainingOld || remainingNew)) {
      const row: PatchRow = {
        kind: "context",
        rawPatchLine,
        text: line.slice(1),
      };
      if (line.startsWith("-") && remainingOld) {
        row.kind = "deletion";
        row.oldLine = oldLine++;
        remainingOld--;
      } else if (line.startsWith("+") && remainingNew) {
        row.kind = "addition";
        row.newLine = newLine++;
        remainingNew--;
      } else if (
        (line.startsWith(" ") || line === "") &&
        remainingOld &&
        remainingNew
      ) {
        row.oldLine = oldLine++;
        row.newLine = newLine++;
        remainingOld--;
        remainingNew--;
      } else return fallback("unrecognized");
      hunk.rows.push(row);
      previous = row;
      continue;
    }
    if (/^(?:diff --(?:cc|combined) |\* Unmerged path |@@@ )/.test(line))
      return fallback("conflict");
    const header = hunkPattern.exec(line);
    if (header) {
      oldLine = Number(header[1]);
      newLine = Number(header[3]);
      remainingOld = Number(header[2] ?? 1);
      remainingNew = Number(header[4] ?? 1);
      hunk = { header: { kind: "hunk", rawPatchLine, text: line }, rows: [] };
      section.hunks.push(hunk);
      previous = undefined;
      continue;
    }
    if (line.startsWith("diff --git ")) {
      if (rawPatchLine !== 1) sections.push(section);
      section = newSection();
      hunk = undefined;
      previous = undefined;
      continue;
    }
    if (hunk) return fallback("unrecognized");
    const mode =
      /^(old mode|new mode|new file mode|deleted file mode) ([0-7]{6})$/.exec(
        line,
      );
    const index = /^index [\da-f]+\.\.[\da-f]+(?: ([0-7]{6}))?$/.exec(line);
    const transfer = /^(rename|copy) (from|to) (.+)$/.exec(line);
    if (mode) {
      const [, label, value] = mode;
      if (label === "old mode" || label === "deleted file mode")
        section.fromMode = value;
      else section.toMode = value;
    } else if (index) section.indexMode = index[1];
    else if (transfer) {
      section.transfer = transfer[1] as "rename" | "copy";
      if (transfer[2] === "from") section.fromPath = transfer[3];
      else section.toPath = transfer[3];
    } else if (!/^(?:--- |\+\+\+ |(?:dis)?similarity index \d+%$)/.test(line))
      return fallback("unrecognized");
  }
  if (remainingOld || remainingNew) return fallback("unrecognized");
  sections.push(section);
  for (const item of sections) {
    const { fromMode, toMode, indexMode, transfer, fromPath, toPath } = item;
    if (transfer && fromPath && toPath) {
      patch.metadata.push({
        kind: transfer,
        from: originalPath ?? fromPath,
        to: path || toPath,
      });
    }
    if (
      (fromMode || toMode) &&
      (!item.hunks.length ||
        (fromMode && toMode && fromMode !== toMode) ||
        (fromMode && fromMode !== "100644") ||
        (toMode && toMode !== "100644"))
    )
      patch.metadata.push({ kind: "mode", from: fromMode, to: toMode });
    if ([fromMode, toMode, indexMode].includes(gitlink)) {
      let from: string | undefined;
      let to: string | undefined;
      let dirty = false;
      for (const { rows } of item.hunks)
        for (const row of rows) {
          const commit = /^Subproject commit ([\da-f]+)(-dirty)?$/.exec(
            row.text,
          );
          if (!commit) continue;
          if (row.oldLine != null) from = commit[1];
          if (row.newLine != null) {
            to = commit[1];
            dirty ||= Boolean(commit[2]);
          }
        }
      patch.metadata.push({ kind: "submodule", from, to, dirty });
      continue;
    }
    patch.hunks.push(...item.hunks);
    for (const { rows } of item.hunks)
      for (const row of rows) {
        if (row.kind === "addition") patch.added++;
        if (row.kind === "deletion") patch.deleted++;
      }
  }
  if (!patch.hunks.length && !patch.metadata.length)
    return fallback("unrecognized");
  return patch;
}

export type DisplayRow = { old?: PatchRow; new?: PatchRow };
export type PatchLayout = {
  rows: DisplayRow[];
  hunkRows: number[];
  emphasis: Map<number, Span[]>;
};

function groupChanges(rows: PatchRow[], start: number) {
  const old: PatchRow[][] = [];
  const newer: PatchRow[][] = [];
  let end = start;
  for (; end < rows.length; end++) {
    const row = rows[end]!;
    if (row.kind === "deletion") old.push([row]);
    else if (row.kind === "addition") newer.push([row]);
    else if (row.kind === "marker" && row.side) {
      const groups = row.side === "old" ? old : newer;
      if (!groups.length) break;
      groups.at(-1)!.push(row);
    } else break;
  }
  return { old, newer, end };
}

const MAX_PAIR_LINE = 2_000;
const PAIR_LOOKAHEAD = 3;
const MAX_PAIR_ATTEMPTS = 1_000;

function compareLines(a: PatchRow, b: PatchRow) {
  if (Math.max(a.text.length, b.text.length) > MAX_PAIR_LINE) return;
  const words = diffWordsWithSpace(a.text, b.text, {
    maxEditLength: 100,
    timeout: 4,
  });
  if (!words) return;
  const common = words.reduce(
    (n, part) =>
      n + (!part.added && !part.removed ? part.value.trim().length : 0),
    0,
  );
  const size = Math.max(a.text.trim().length, b.text.trim().length, 1);
  if (common / size >= 0.42) return { score: common / size, parts: words };
  // A replacement inside one word may have no shared word tokens.
  if (a.text.length + b.text.length > 240) return;
  const chars = diffChars(a.text, b.text, { maxEditLength: 32, timeout: 2 });
  if (!chars) return;
  const same = chars.reduce(
    (n, part) =>
      n + (!part.added && !part.removed ? part.value.trim().length : 0),
    0,
  );
  if (same / size >= 0.55) return { score: same / size, parts: chars };
}

function markPair(
  emphasis: Map<number, Span[]>,
  old: PatchRow,
  newer: PatchRow,
  parts: NonNullable<ReturnType<typeof diffWordsWithSpace>>,
) {
  const oldSpans: Span[] = [];
  const newSpans: Span[] = [];
  let a = 0;
  let b = 0;
  for (const { added, removed, value } of parts) {
    const length = value.length;
    if (removed) oldSpans.push([a, a + length]);
    if (added) newSpans.push([b, b + length]);
    if (!added) a += length;
    if (!removed) b += length;
  }
  if (oldSpans.length) emphasis.set(old.rawPatchLine, oldSpans);
  if (newSpans.length) emphasis.set(newer.rawPatchLine, newSpans);
}

export function layoutPatch(patch: ParsedPatch): Record<DiffMode, PatchLayout> {
  const emphasis = new Map<number, Span[]>();
  const unified: PatchLayout = { rows: [], hunkRows: [], emphasis };
  const split: PatchLayout = { rows: [], hunkRows: [], emphasis };
  if (patch.raw) {
    unified.rows = patch.raw.map((row) => ({ new: row }));
    return { unified, split: unified };
  }
  let attempts = MAX_PAIR_ATTEMPTS;
  const deadline = performance.now() + 16;
  const canPair = () =>
    attempts > 0 &&
    (attempts > MAX_PAIR_ATTEMPTS - 12 || performance.now() < deadline);
  for (const hunk of patch.hunks) {
    unified.hunkRows.push(unified.rows.length);
    split.hunkRows.push(split.rows.length);
    unified.rows.push({ new: hunk.header });
    split.rows.push({ old: hunk.header, new: hunk.header });
    for (const row of hunk.rows) unified.rows.push({ new: row });
    for (let i = 0; i < hunk.rows.length;) {
      const row = hunk.rows[i]!;
      if (row.kind !== "addition" && row.kind !== "deletion") {
        split.rows.push({ old: row, new: row });
        i++;
        continue;
      }
      const { old, newer, end } = groupChanges(hunk.rows, i);
      i = end;
      let a = 0;
      let b = 0;
      const emit = (left?: PatchRow[], right?: PatchRow[]) => {
        for (
          let j = 0;
          j < Math.max(left?.length ?? 0, right?.length ?? 0);
          j++
        ) {
          split.rows.push({ old: left?.[j], new: right?.[j] });
        }
      };
      const zipTo = (left: number, right: number) => {
        while (a < left || b < right)
          emit(
            a < left ? old[a++] : undefined,
            b < right ? newer[b++] : undefined,
          );
      };
      let scan = a;
      while (scan < old.length && b < newer.length && canPair()) {
        let best:
          | {
              left: number;
              right: number;
              score: number;
              parts: NonNullable<ReturnType<typeof diffWordsWithSpace>>;
            }
          | undefined;
        for (
          let x = scan;
          x < Math.min(scan + PAIR_LOOKAHEAD, old.length);
          x++
        ) {
          for (
            let y = b;
            y < Math.min(b + PAIR_LOOKAHEAD, newer.length) && canPair();
            y++
          ) {
            attempts--;
            const match = compareLines(old[x]![0]!, newer[y]![0]!);
            const score = match && match.score - (x - scan + y - b) * 0.09;
            if (match && score != null && score > (best?.score ?? 0))
              best = { left: x, right: y, score, parts: match.parts };
          }
        }
        if (!best) {
          scan++;
          continue;
        }
        zipTo(best.left, best.right);
        markPair(emphasis, old[a]![0]!, newer[b]![0]!, best.parts);
        emit(old[a++], newer[b++]);
        scan = a;
      }
      zipTo(old.length, newer.length);
    }
  }
  return { unified, split };
}

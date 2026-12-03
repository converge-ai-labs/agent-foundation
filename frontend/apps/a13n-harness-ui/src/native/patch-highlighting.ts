import { useEffect, useMemo, useRef, useState } from "react";
import { fileLanguage } from "../configuration/file-language";
import {
  highlightService,
  type TokenRange,
} from "../configuration/highlight-service";
import type { ParsedPatch, PatchSide, PatchHunk, PatchRow } from "./patch";

const PATCH_BUDGET = 256 * 1024;
const HUNK_BUDGET = 32 * 1024;

function lineNumber(row: PatchRow, side: PatchSide) {
  return side === "old" ? row.oldLine : row.newLine;
}

function job(hunk: PatchHunk, side: PatchSide, language: string, key: string) {
  const parts: string[] = [];
  const offsets: { raw: number; offset: number; length: number }[] = [];
  let offset = 0;
  for (const row of hunk.rows) {
    if (lineNumber(row, side) == null) continue;
    if (offset + row.text.length > HUNK_BUDGET) return;
    offsets.push({ raw: row.rawPatchLine, offset, length: row.text.length });
    offset += row.text.length + 1;
    parts.push(row.text);
  }
  if (parts.length)
    return {
      side,
      language,
      offsets,
      code: parts.join("\n"),
      key,
      priority: 2,
    };
}

type RowTokens = Map<number, TokenRange[]>;
type HighlightJob = NonNullable<ReturnType<typeof job>>;

function project(
  { offsets }: HighlightJob,
  tokens: readonly TokenRange[],
): RowTokens {
  const rows: RowTokens = new Map();
  let index = 0;
  for (const [from, to, role] of tokens) {
    while (
      index < offsets.length &&
      from >= offsets[index]!.offset + offsets[index]!.length
    )
      index++;
    const row = offsets[index];
    if (!row) break;
    if (from < row.offset || to > row.offset + row.length) continue;
    const current = rows.get(row.raw);
    const range: TokenRange = [from - row.offset, to - row.offset, role];
    if (current) current.push(range);
    else rows.set(row.raw, [range]);
  }
  return rows;
}

export function usePatchHighlighting(
  patch: ParsedPatch,
  text: string,
  revision: string,
  path: string,
  originalPath: string | null | undefined,
  firstHunk: number,
  lastHunk: number,
) {
  const subscribed = useRef(new Map<string, () => void>());
  const [painted, setPainted] = useState(() => new Map<string, RowTokens>());
  const languages = useMemo(() => {
    if (
      text.length > PATCH_BUDGET ||
      new TextEncoder().encode(text).length > PATCH_BUDGET ||
      !patch.hunks.length
    )
      return;
    const firstLines: Partial<Record<PatchSide, string>> = {};
    for (const { rows } of patch.hunks)
      for (const row of rows) {
        if (row.oldLine === 1 && firstLines.old == null)
          firstLines.old = row.text;
        if (row.newLine === 1 && firstLines.new == null)
          firstLines.new = row.text;
        if (firstLines.old != null && firstLines.new != null) break;
      }
    return {
      old: fileLanguage(originalPath ?? path, firstLines.old),
      new: fileLanguage(path, firstLines.new),
    };
  }, [patch, text, path, originalPath]);
  const jobs = useMemo(() => {
    if (!languages || typeof Worker === "undefined") return [];
    const jobs: HighlightJob[] = [];
    for (let i = firstHunk; i <= lastHunk; i++) {
      const hunk = patch.hunks[i];
      if (!hunk) continue;
      for (const side of ["old", "new"] as const) {
        const language = languages[side];
        if (!language) continue;
        const entry = job(
          hunk,
          side,
          language,
          JSON.stringify([revision, i, side, language]),
        );
        if (entry) jobs.push(entry);
      }
    }
    return jobs;
  }, [languages, patch, revision, firstHunk, lastHunk]);
  useEffect(() => {
    const active = subscribed.current;
    return () => {
      for (const stop of active.values()) stop();
      active.clear();
    };
  }, []);
  useEffect(() => {
    const active = subscribed.current;
    const keys = new Set(jobs.map(({ key }) => key));
    for (const [key, stop] of active) {
      if (keys.has(key)) continue;
      stop();
      active.delete(key);
    }
    setPainted((previous) => {
      const kept = new Map(previous);
      for (const key of kept.keys()) if (!keys.has(key)) kept.delete(key);
      return previous.size === kept.size ? previous : kept;
    });
    for (const entry of jobs) {
      const { code, key, language, priority } = entry;
      if (!active.has(key))
        active.set(
          key,
          highlightService.request(
            { code, key, language, priority },
            (tokens) => {
              const rows = project(entry, tokens);
              setPainted((previous) => new Map(previous).set(key, rows));
            },
          ),
        );
    }
  }, [jobs]);
  return useMemo(() => {
    const result = {
      old: new Map<number, TokenRange[]>(),
      new: new Map<number, TokenRange[]>(),
    };
    for (const entry of jobs) {
      const rows = painted.get(entry.key);
      const cached = rows ? undefined : highlightService.peek(entry.key);
      for (const [raw, ranges] of rows ??
        (cached && project(entry, cached)) ??
        [])
        result[entry.side].set(raw, ranges);
    }
    return result;
  }, [jobs, painted]);
}

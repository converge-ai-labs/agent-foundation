import type { Citation } from "a13n-ui/citations";
import type { Schema } from "../transport/client";
import { acpHostToolName } from "./stream";

export const FINISH_SILENTLY_MARKER = "[FINISH_SILENTLY]";
export const GOAL_COMPLETE_MARKER = "[GOAL_COMPLETE]";
export const GOAL_BLOCKED_MARKER = "[GOAL_BLOCKED]";

export type GoalMarkerKind = "complete" | "blocked";
export type CodePointRange = readonly [number, number];

const CONTROL_MARKERS = [
  GOAL_COMPLETE_MARKER,
  GOAL_BLOCKED_MARKER,
  FINISH_SILENTLY_MARKER,
] as const;

const FENCE_OPEN_RE = /^[ ]{0,3}(`{3,}|~{3,})([^\r\n]*)$/;

function isIndentedCode(line: string): boolean {
  let columns = 0;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === " ") {
      columns += 1;
    } else if (ch === "\t") {
      columns += 4 - (columns % 4);
    } else {
      break;
    }
    if (columns >= 4) return true;
  }
  return false;
}

function isFenceClose(line: string, char: string, length: number): boolean {
  const stripped = line.trim();
  if (stripped.length < length) return false;
  for (let i = 0; i < stripped.length; i++) {
    if (stripped[i] !== char) return false;
  }
  return true;
}

function matchSingleMarkerFence(
  lines: readonly string[],
  start: number,
  char: string,
  length: number,
  infoString: string,
): [string, number] | null {
  let index = start + 1;
  while (index < lines.length && !lines[index].trim()) index++;
  if (index >= lines.length) return null;
  const candidate = lines[index].trim();
  if (!(CONTROL_MARKERS as readonly string[]).includes(candidate)) return null;
  // Quiet completion fences must be bare so runtime prefix buffering and
  // presentation stay aligned without delaying language-tagged code blocks.
  if (candidate === FINISH_SILENTLY_MARKER && infoString.trim()) return null;
  index++;
  while (index < lines.length && !lines[index].trim()) index++;
  if (index >= lines.length || !isFenceClose(lines[index], char, length))
    return null;
  return [candidate, index + 1];
}

function splitLinesKeepEnds(text: string): string[] {
  const lines: string[] = [];
  let start = 0;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === "\n") {
      lines.push(text.slice(start, i + 1));
      start = i + 1;
    } else if (text[i] === "\r") {
      if (text[i + 1] === "\n") {
        lines.push(text.slice(start, i + 2));
        i++;
      } else {
        lines.push(text.slice(start, i + 1));
      }
      start = i + 1;
    }
  }
  if (start < text.length) lines.push(text.slice(start));
  return lines;
}

function removedBefore(
  position: number,
  removedRanges: readonly CodePointRange[],
): number {
  let total = 0;
  for (const [start, end] of removedRanges) {
    if (end <= position) {
      total += end - start;
    } else if (start < position) {
      total += position - start;
      break;
    } else {
      break;
    }
  }
  return total;
}

export function stripControlMarkersWithRanges(
  text: string,
  options?: { streaming?: boolean },
): {
  text: string;
  goalMarker?: GoalMarkerKind;
  removedRanges: readonly CodePointRange[];
} {
  if (!text) return { text: "", removedRanges: [] };
  const streaming = options?.streaming === true;
  const lines = splitLinesKeepEnds(text);
  const offsets: [number, number][] = [];
  let cursor = 0;
  for (const line of lines) {
    const length = [...line].length;
    offsets.push([cursor, cursor + length]);
    cursor += length;
  }
  const totalCodePoints = cursor;

  const keptIndices: number[] = [];
  let goalMarker: GoalMarkerKind | undefined;
  let removed = false;
  let inFence: [string, number] | null = null;

  const recordMarker = (marker: string) => {
    if (marker === GOAL_BLOCKED_MARKER) goalMarker = "blocked";
    else if (marker === GOAL_COMPLETE_MARKER && goalMarker !== "blocked")
      goalMarker = "complete";
  };

  for (let index = 0; index < lines.length;) {
    const line = lines[index];
    if (inFence) {
      keptIndices.push(index);
      if (isFenceClose(line, inFence[0], inFence[1])) inFence = null;
      index++;
      continue;
    }
    if (isIndentedCode(line)) {
      keptIndices.push(index);
      index++;
      continue;
    }
    const match = FENCE_OPEN_RE.exec(line.replace(/[\r\n]+$/, ""));
    if (match) {
      const fence = match[1];
      const infoString = match[2];
      const single = matchSingleMarkerFence(
        lines,
        index,
        fence[0],
        fence.length,
        infoString,
      );
      if (single) {
        recordMarker(single[0]);
        removed = true;
        index = single[1];
        continue;
      }
      inFence = [fence[0], fence.length];
      keptIndices.push(index);
      index++;
      continue;
    }
    const stripped = line.trim();
    const isUnterminatedLast =
      streaming &&
      index === lines.length - 1 &&
      !line.endsWith("\n") &&
      !line.endsWith("\r");
    if ((CONTROL_MARKERS as readonly string[]).includes(stripped)) {
      if (isUnterminatedLast) {
        // Wait for line termination or stream completion before locking in a Goal badge.
        removed = true;
        index++;
        continue;
      }
      recordMarker(stripped);
      removed = true;
      index++;
      continue;
    }
    if (isUnterminatedLast) {
      const tail = line.trimStart();
      if (
        tail &&
        CONTROL_MARKERS.some(
          (marker) => marker.startsWith(tail) && tail.length < marker.length,
        )
      ) {
        removed = true;
        index++;
        continue;
      }
    }
    keptIndices.push(index);
    index++;
  }

  if (!removed) return { text, goalMarker, removedRanges: [] };
  while (
    keptIndices.length &&
    !lines[keptIndices[keptIndices.length - 1]].trim()
  )
    keptIndices.pop();
  while (keptIndices.length && !lines[keptIndices[0]].trim())
    keptIndices.shift();

  const keptSpans: [number, number][] = keptIndices.map((idx) => [
    offsets[idx][0],
    offsets[idx][1],
  ]);
  const rawCleaned = keptIndices.map((idx) => lines[idx]).join("");
  const cleaned = rawCleaned.replace(/[\r\n]+$/, "");
  if (cleaned.length < rawCleaned.length && keptSpans.length) {
    const trimmed = [...rawCleaned.slice(cleaned.length)].length;
    const last = keptSpans[keptSpans.length - 1];
    keptSpans[keptSpans.length - 1] = [
      last[0],
      Math.max(last[0], last[1] - trimmed),
    ];
  }

  const removedRanges: [number, number][] = [];
  let pos = 0;
  for (const [start, end] of keptSpans) {
    if (start > pos) removedRanges.push([pos, start]);
    pos = Math.max(pos, end);
  }
  if (pos < totalCodePoints) removedRanges.push([pos, totalCodePoints]);
  return { text: cleaned, goalMarker, removedRanges };
}

export function stripControlMarkers(
  text: string,
  options?: { streaming?: boolean },
): { text: string; goalMarker?: GoalMarkerKind } {
  const { text: cleaned, goalMarker } = stripControlMarkersWithRanges(
    text,
    options,
  );
  return { text: cleaned, goalMarker };
}

export function remapCitations(
  citations: readonly Citation[] | undefined,
  removedRanges: readonly CodePointRange[],
  cleanedLength: number,
): readonly Citation[] | undefined {
  if (!citations?.length || !removedRanges.length) return citations;
  return citations.map((citation) => {
    const anchor = citation.anchor;
    if (!anchor) return citation;
    const start = Math.max(
      0,
      Math.min(
        cleanedLength,
        anchor.start - removedBefore(anchor.start, removedRanges),
      ),
    );
    const end = Math.max(
      0,
      Math.min(
        cleanedLength,
        anchor.end - removedBefore(anchor.end, removedRanges),
      ),
    );
    return {
      ...citation,
      anchor: end > start ? { ...anchor, start, end } : null,
    };
  });
}

function parseWrappedHostToolName(args: unknown): string | undefined {
  let value = args;
  if (typeof value === "string") {
    try {
      value = JSON.parse(value);
    } catch {
      return undefined;
    }
  }
  if (!value || typeof value !== "object" || Array.isArray(value))
    return undefined;
  const record = value as Record<string, unknown>;
  if (record.ServerName !== "harness-host") return undefined;
  if (typeof record.ToolName !== "string" || !record.ToolName) return undefined;
  return acpHostToolName(record.ToolName);
}

export function isQuietCompletionTool(
  name: string | null | undefined,
  acp: unknown,
  args?: unknown,
  options?: { acpPeer?: boolean },
): boolean {
  if (name === "finish_silently") {
    if (acp == null) return options?.acpPeer !== true;
    return (
      typeof acp === "object" && "hostTool" in acp && acp.hostTool === true
    );
  }
  if (name === "call_mcp_tool" && args !== undefined) {
    return parseWrappedHostToolName(args) === "finish_silently";
  }
  return false;
}

export function quietCompletionParts(
  entries: readonly Schema<"TranscriptEntry">[],
): Set<Schema<"TranscriptPart">> {
  const hidden = new Set<Schema<"TranscriptPart">>();
  const pendingByDisplay = new Map<
    string,
    readonly [string | null | undefined, string | null | undefined]
  >();
  const pendingByCall = new Map<
    string,
    readonly [string | null | undefined, string | null | undefined]
  >();
  for (const entry of entries) {
    for (const part of entry.parts) {
      if (part.metadata?.["a13n.acp.scope"]) continue;
      const displayId = part.display_id || undefined;
      const callId = part.tool_call_id || undefined;
      const toolName = part.tool_name;
      const acpPeer = part.metadata?.["a13n.acp.peer_tool"] === true;
      if (part.kind === "tool_call") {
        if (
          isQuietCompletionTool(toolName, part.metadata?.acp, part.value, {
            acpPeer,
          })
        ) {
          hidden.add(part);
          if (displayId) pendingByDisplay.set(displayId, [toolName, callId]);
          if (callId) pendingByCall.set(callId, [toolName, displayId]);
        } else {
          if (displayId) {
            const removed = pendingByDisplay.get(displayId);
            pendingByDisplay.delete(displayId);
            if (removed?.[1]) pendingByCall.delete(removed[1]);
          }
          if (callId) {
            const removed = pendingByCall.get(callId);
            pendingByCall.delete(callId);
            if (removed?.[1]) pendingByDisplay.delete(removed[1]);
          }
        }
      } else if (part.kind === "tool_result") {
        let matched = false;
        if (displayId && pendingByDisplay.has(displayId)) {
          const [expectedName, linkedCall] = pendingByDisplay.get(displayId)!;
          if (expectedName === toolName) {
            pendingByDisplay.delete(displayId);
            if (linkedCall) pendingByCall.delete(linkedCall);
            matched = true;
          }
        } else if (callId && pendingByCall.has(callId)) {
          const [expectedName, linkedDisplay] = pendingByCall.get(callId)!;
          if (expectedName === toolName) {
            pendingByCall.delete(callId);
            if (linkedDisplay) pendingByDisplay.delete(linkedDisplay);
            matched = true;
          }
        } else if (
          isQuietCompletionTool(toolName, part.metadata?.acp, part.value, {
            acpPeer,
          })
        ) {
          matched = true;
        }
        if (matched) hidden.add(part);
      }
    }
  }
  return hidden;
}

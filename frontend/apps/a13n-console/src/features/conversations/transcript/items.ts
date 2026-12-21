import { mergeCitedSegments } from "a13n-ui/citations";
import { isRecord } from "../../../service-client";
import { isAssetId, type PublishedAsset } from "../projection";
import type { ActionEntry, ContentEntry, TimelineEntry } from "../timeline";
import { workState, type WorkState } from "./entry-language";

/**
 * One Chat reading of the same Run timeline the Debug level renders: the
 * agent's prose is its own block, guidance the reader sent mid-run is its own
 * block, and everything else joins the surrounding work block that the work
 * line summarizes. Chat and Debug therefore never disagree on what happened.
 */
export type TranscriptBlock =
  | { kind: "message"; id: string; entry: ContentEntry }
  | { kind: "user_input"; id: string; entry: ContentEntry }
  | { kind: "guidance"; id: string; entry: ContentEntry }
  | { kind: "publication"; id: string; asset: PublishedAsset; legacy: boolean }
  | { kind: "work"; id: string; entries: WorkEntry[] };

/** One compact row: the timeline entry itself, read against its own Run. */
export interface WorkEntry {
  id: string;
  /** Reasoning arrives as content; everything else is a step that ran. */
  entry: ActionEntry | ContentEntry;
  state: WorkState;
  /** Observed wall clock; null for a step read from a retained snapshot. */
  startedMs: number | null;
  endedMs: number | null;
}

export function transcriptBlocks(
  entries: readonly TimelineEntry[],
  runState?: string,
): TranscriptBlock[] {
  const blocks: TranscriptBlock[] = [];
  const ordered = flatten(entries);
  const observedAssets = new Set(
    ordered.flatMap((entry) =>
      entry.kind === "publication" ? [entry.asset.assetId] : [],
    ),
  );
  const shownAssets = new Set<string>();
  for (const entry of ordered) {
    if (entry.kind === "publication") {
      if (!shownAssets.has(entry.asset.assetId)) {
        blocks.push({
          kind: "publication",
          id: entry.id,
          asset: entry.asset,
          legacy: false,
        });
        shownAssets.add(entry.asset.assetId);
      }
      continue;
    }
    // Input hidden from Chat stays a Debug record.
    if (entry.kind === "hidden") continue;
    if (entry.kind === "reply" && !entry.subagentRunId) {
      blocks.push({ kind: "message", id: entry.id, entry });
      continue;
    }
    if (entry.kind === "user_input" && !entry.subagentRunId) {
      blocks.push({ kind: "user_input", id: entry.id, entry });
      continue;
    }
    if (entry.kind === "guidance" && !entry.subagentRunId) {
      blocks.push({ kind: "guidance", id: entry.id, entry });
      continue;
    }
    const work = workEntry(entry, runState);
    if (!work) continue;
    const last = blocks.at(-1);
    if (last?.kind === "work") {
      last.entries.push(work);
      last.id = work.id;
    } else blocks.push({ kind: "work", id: work.id, entries: [work] });
    const asset = legacyPublication(entry);
    if (asset && !observedAssets.has(asset.assetId))
      blocks.push({
        kind: "publication",
        id: `publication:${entry.id}`,
        asset,
        legacy: true,
      });
  }
  return mergeReplyBlocks(blocks);
}

/** New work uses its trailing entry; an existing disclosure keeps its entry on prepend or append. */
export function retainWorkBlockKeys(
  blocks: readonly TranscriptBlock[],
  previous: readonly TranscriptBlock[],
) {
  const keys = new Set(
    previous.flatMap((block) => (block.kind === "work" ? [block.id] : [])),
  );
  return blocks.map((block) => {
    if (block.kind !== "work") return block;
    const retained = block.entries.find(({ id }) => keys.has(id));
    return retained && retained.id !== block.id
      ? { ...block, id: retained.id }
      : block;
  });
}

function mergeReplyBlocks(blocks: TranscriptBlock[]): TranscriptBlock[] {
  const result: TranscriptBlock[] = [];
  for (let index = 0; index < blocks.length;) {
    const block = blocks[index++]!;
    if (
      block.kind !== "message" ||
      !block.entry.responseGroup ||
      block.entry.textPartial ||
      block.entry.failure != null
    ) {
      result.push(block);
      continue;
    }
    const group = [block];
    while (index < blocks.length) {
      const next = blocks[index];
      if (
        next?.kind !== "message" ||
        next.entry.responseGroup !== block.entry.responseGroup ||
        next.entry.textPartial ||
        next.entry.failure != null
      )
        break;
      group.push(next);
      index++;
    }
    if (
      group.length < 2 ||
      !group.some(({ entry }) => entry.citations?.length)
    ) {
      result.push(...group);
    } else {
      const last = group.at(-1)!;
      result.push({
        ...block,
        entry: {
          ...block.entry,
          ...mergeCitedSegments(group.map(({ entry }) => entry)),
          state: last.entry.state,
          endedAt: last.entry.endedAt,
        },
      });
    }
  }
  return result;
}

// Older displays only kept direct calls and their result. The attachment
// confirms the asset's run and call from workspace metadata before showing it.
export function legacyPublication(
  entry: Pick<TimelineEntry, "kind"> &
    Partial<
      Pick<
        ActionEntry,
        "name" | "state" | "failure" | "subagentRunId" | "toolCallId" | "result"
      >
    >,
): PublishedAsset | undefined {
  if (
    entry.kind === "tool" &&
    entry.name === "publish_asset" &&
    entry.state === "completed" &&
    entry.failure == null &&
    !entry.subagentRunId &&
    entry.toolCallId &&
    isRecord(entry.result) &&
    isAssetId(entry.result.asset_id)
  )
    return { assetId: entry.result.asset_id, toolCallId: entry.toolCallId };
}

/**
 * Model requests are the Debug skeleton; Chat reads what they emitted. Nested
 * calls are work in their own right and keep their place in the order.
 */
function flatten(entries: readonly TimelineEntry[]): TimelineEntry[] {
  return entries.flatMap((entry) =>
    entry.kind === "model"
      ? flatten(entry.children)
      : "children" in entry && entry.children.length
        ? [entry, ...flatten(entry.children)]
        : [entry],
  );
}

const instant = (value: string | null) => {
  const ms = value ? Date.parse(value) : Number.NaN;
  return Number.isFinite(ms) ? ms : null;
};

function workEntry(entry: TimelineEntry, runState?: string): WorkEntry | null {
  const included =
    entry.kind === "reasoning" || ("text" in entry && entry.subagentRunId)
      ? entry
      : "arguments" in entry
        ? entry
        : null;
  if (!included) return null;
  return {
    id: included.id,
    entry: included,
    state: "text" in included ? "done" : workState(included.state, runState),
    startedMs: instant(included.startedAt),
    endedMs: instant(included.endedAt),
  };
}

/** Reasoning counts toward the work line but never names it. */
const isStep = (work: WorkEntry) => "arguments" in work.entry;

export interface WorkSummary {
  /** The steps the line names, in observation order. */
  named: WorkEntry[];
  /** Everything beyond them, reasoning included. */
  more: number;
  /** Wall time from the first step to the last one that finished. */
  durationMs: number | null;
  /** The one step the reader is being asked about, when there is one. */
  waiting: ActionEntry | null;
  running: boolean;
  failed: boolean;
  /** A step the run never resolved: the line must not read as success. */
  interrupted: boolean;
  handedOff: boolean;
}

export function workSummary(
  entries: readonly WorkEntry[],
  limit = 3,
): WorkSummary {
  const named = entries.filter(isStep).slice(0, limit);
  const started = entries
    .map((entry) => entry.startedMs)
    .filter((value): value is number => value !== null);
  const ended = entries
    .map((entry) => entry.endedMs)
    .filter((value): value is number => value !== null);
  const waiting = entries.find(
    (work): work is WorkEntry & { entry: ActionEntry } =>
      work.state === "waiting" && "arguments" in work.entry,
  );
  return {
    named,
    more: entries.length - named.length,
    durationMs:
      started.length && ended.length
        ? Math.max(0, Math.max(...ended) - Math.min(...started))
        : null,
    waiting: waiting?.entry ?? null,
    running: entries.some((entry) => entry.state === "working"),
    failed: entries.some((entry) => entry.state === "failed"),
    interrupted: entries.some((entry) => entry.state === "interrupted"),
    handedOff: entries.some((entry) => entry.state === "handed_off"),
  };
}

/** Whether this run's work line needs a child thread to link to. */
export function hasDelegation(blocks: readonly TranscriptBlock[]): boolean {
  return blocks.some(
    (block) =>
      block.kind === "work" &&
      block.entries.some((work) => work.entry.kind === "subagent"),
  );
}

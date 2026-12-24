import { readAppCard, type AppCard } from "../app-plugins/contract";
import type { ContentPart } from "@ag-ui/core";
import { EventSchema } from "@ag-ui/core/schemas";
import { readContentParts } from "a13n-ui";
import {
  mergeCitations,
  readCitations,
  type Citation,
} from "a13n-ui/citations";
import {
  applyItemPatch,
  isDisplayItem,
  readToolProgress,
  isItemPatch,
  type DisplayItem,
} from "a13n-ui/display";
import type { Schema, Transport } from "../transport/client";
import { botInputId } from "../bot-identity";
import { asyncQuestionReceipts } from "./async-question-receipts";
import type { ThreadRefresh } from "./refresh";
import { ProcessObservations } from "./process-observations";
import { CodeActObservations, readCodeAct } from "./codeact";
import {
  sourceText,
  parsed,
  acpEdit,
  type AppliedEdit,
  type ToolView,
} from "./tool-presentation";

// Generated transcript chrome stays structured here so the display layer can
// translate it; backend diagnostics travel beside it and stay verbatim.
export type ContextState =
  | "summary-ready"
  | "prepared"
  | "completed"
  | "failed"
  | "cancelled"
  | "in-progress";
export type ExecutionOutcome = "cancelled" | "interrupt" | "failed";
export type ChildState = "running" | "suspended" | "completed";

export type DisplayBlock = {
  citations?: readonly Citation[];
  responseGroup?: string;
  timestamp?: string | number;
  durationMs?: number;
  id: string;
  shellCommand?: string;
  inputSource?: string;
  inputGroup?: string;
  toolCallId?: string;
  kind:
    | "assistant"
    | "user"
    | "thinking"
    | "tool"
    | "activity"
    | "media"
    | "task"
    | "question_receipt"
    | "app_card";
  card?: AppCard;
  text: string;
  name?: string;
  result?: string;
  resultParts?: ContentPart[];
  resultOmitted?: boolean;
  subagentRunId?: string;
  acpSessionId?: string;
  done?: boolean;
  outcome?: ToolView["outcome"];
  progress?: ToolView["progress"];
  codeact?: ToolView["codeact"];
  failure?: string;
  retry?: boolean;
  stopped?: boolean;
  edit?: AppliedEdit;
  hostLocations?: ToolView["hostLocations"];
  acp?: Record<string, unknown>;
  acpPeerTool?: boolean;
  images?: Schema<"ToolImageView">[];
  apps?: Schema<"AppReference">[];
  imageUnavailable?: boolean;
  provider?: string;
  metadata?: Record<string, unknown>;
  value?: unknown;
  diagnostic?: boolean;
  context?: "handoff" | "compaction";
  contextState?: ContextState;
  contextDiagnostics?: string[];
  execution?: ExecutionOutcome;
  recoveryOutcome?: string;
  environmentStatus?: EnvironmentStatus;
  childName?: string;
  childState?: ChildState;
};
type Payload = Record<string, unknown>;
function object(value: unknown): value is Payload {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
type EnvironmentStatus = {
  name: string;
  status: "unavailable" | "session_replaced";
};
export function environmentStatus(
  value: unknown,
): EnvironmentStatus | undefined {
  if (
    object(value) &&
    value.type === "environment_changed" &&
    value.kind === "availability_changed" &&
    typeof value.name === "string" &&
    (value.status === "unavailable" || value.status === "session_replaced")
  )
    return { name: value.name, status: value.status };
}
function string(value: unknown) {
  return typeof value === "string" ? value : "";
}
export function acpHostToolName(name: string) {
  return name.replace(
    /^(?:mcp__harness-host__|mcp_harness-host_|harness-host[/.])(?=.)/,
    "",
  );
}
export type FocusFrame =
  | (Schema<"FocusSnapshotFrame"> & { kind: "snapshot" })
  | (Schema<"FocusReplayFrame"> & { kind: "root_stream" })
  | (Schema<"FocusReadyFrame"> & { kind: "ready" })
  | (Schema<"FocusEventFrame"> & { kind: "event" })
  | (Schema<"ResetFrame"> & { kind: "reset" });
export function focusFrame(value: unknown): FocusFrame {
  if (!object(value)) throw new Error("Invalid chat stream frame.");
  if (
    value.kind === "snapshot" &&
    object(value.snapshot) &&
    object(value.snapshot.thread) &&
    typeof value.snapshot.epoch === "string" &&
    typeof value.snapshot.cutover_sequence === "number" &&
    (value.resume_cursor === null || typeof value.resume_cursor === "string")
  )
    return value as FocusFrame;
  if (
    value.kind === "root_stream" &&
    typeof value.run_id === "string" &&
    Array.isArray(value.events)
  )
    return value as FocusFrame;
  if (
    value.kind === "event" &&
    typeof value.resume_cursor === "string" &&
    object(value.event) &&
    typeof value.event.sequence === "number" &&
    typeof value.event.event_type === "string" &&
    (value.event.item == null || isItemPatch(value.event.item))
  )
    return value as FocusFrame;
  if (value.kind === "ready" && typeof value.resume_cursor === "string")
    return value as FocusFrame;
  if (value.kind === "reset" && typeof value.reason === "string")
    return value as FocusFrame;
  throw new Error("Invalid chat stream frame.");
}

class RootRunChanged extends Error {}

// Rendering only: history/receipt queries remain the continuation/control owners.
export class FocusDisplay {
  constructor(
    private readonly fragmentLimit = 64 * 1024 * 1024,
    readonly processes = new ProcessObservations(),
    private readonly appCards = true,
  ) {}
  // Previous visible suffix only; never consulted for cursors, controls or activity.
  retainedPresentation?: FocusDisplay;
  presentationFor(continuation: string | null | undefined) {
    const selected = continuation?.startsWith("initial:") ? null : continuation;
    if (
      selected === this.baseContinuation ||
      (selected != null && this.checkpoints.has(selected))
    ) {
      this.retainedPresentation = undefined;
      return this;
    }
    if (
      this.retainedPresentation &&
      showFocusedOutput(this.retainedPresentation, continuation)
    )
      return this.retainedPresentation;
    return this;
  }
  snapshot?: Schema<"ThreadFocusSnapshot">;
  cursor?: string;
  runId?: string;
  // Live-only activity signal retained across reconnect snapshots; the viewer owns reveal policy.
  browserActivityRunId?: string;
  explicitHostBrowserActivityRunId?: string;
  baseContinuation?: string | null;
  blocks = new Map<string, DisplayBlock>();
  private items = new Map<string, DisplayItem>();
  private codeact = new CodeActObservations();
  private displayPosition?: { attempt: number; sequence: number };
  ready = false;
  replayCount = 0;
  sequence = 0;
  gap = false;
  recoveryCheckpoint?: string;
  recovery?: {
    id: string;
    state: "retrying" | "resumed" | "ended";
    reason?: "output_token_limit";
    retries: number;
  };
  terminalFailure?: string;
  terminalFailureCode?: string;
  contextUsage?: { tokens: number; ordinal: number; recordId?: string };
  acpContext?: { used: number; size: number } | null;
  acpCost?: Schema<"PeerSessionCost">;
  acpUsageCoverage?: Schema<"PeerUsageCoverage">;
  readonly checkpoints = new Map<string, number>();
  private readonly savedBlocks = new Map<string, number>();
  blocksAfter(continuation: string | null | undefined) {
    const checkpoint = continuation
      ? this.checkpoints.get(continuation)
      : undefined;
    return [...this.blocks.values()].filter(
      (block) =>
        checkpoint === undefined ||
        (this.savedBlocks.get(block.id) ?? Infinity) > checkpoint,
    );
  }
  readonly children = new Map<
    string,
    {
      parentId: string;
      threadId: string;
      display: FocusDisplay;
    }
  >();
  childOutput(child: Schema<"ChildExecutionView">) {
    const observed = this.children.get(child.execution_id);
    return observed?.parentId === child.parent_thread_id &&
      observed.threadId === child.child_thread_id
      ? observed.display
      : undefined;
  }
  private fragments = new Map<
    string,
    { count: number; parts: string[]; size: number }
  >();
  private fragmentBytes = 0;
  reset() {
    this.snapshot = undefined;
    this.retainedPresentation = undefined;
    this.cursor = undefined;
    this.runId = undefined;
    this.baseContinuation = undefined;
    this.blocks.clear();
    this.items.clear();
    this.codeact = new CodeActObservations();
    this.displayPosition = undefined;
    this.children.clear();
    this.processes.clear();
    this.fragments.clear();
    this.fragmentBytes = 0;
    this.ready = false;
    this.replayCount = 0;
    this.sequence = 0;
    this.gap = false;
    this.contextUsage = undefined;
    this.acpContext = undefined;
    this.acpCost = undefined;
    this.acpUsageCoverage = undefined;
    this.recovery = undefined;
    this.terminalFailure = undefined;
    this.terminalFailureCode = undefined;
    this.checkpoints.clear();
    this.recoveryCheckpoint = undefined;
    this.savedBlocks.clear();
  }
  accept(frame: FocusFrame) {
    if (frame.kind === "reset") {
      this.reset();
      return;
    }
    if (frame.kind === "snapshot") {
      this.reset();
      this.snapshot = frame.snapshot;
      this.sequence = frame.snapshot.cutover_sequence;
      this.runId = frame.snapshot.root_stream?.run_id;
      this.baseContinuation = frame.snapshot.root_stream
        ? frame.snapshot.root_stream.base_continuation_id
        : frame.snapshot.thread.continuation_id;
      this.cursor = frame.resume_cursor ?? undefined;
      this.ready = !!frame.resume_cursor;
    } else if (frame.kind === "root_stream") {
      if (
        !this.snapshot?.root_stream ||
        this.ready ||
        frame.run_id !== this.runId
      )
        throw new Error("Unexpected root replay.");
      for (const event of frame.events) {
        if (event.index !== this.replayCount++)
          throw new Error("Incomplete root replay.");
        this.fold(event.event_type, event.payload, event.payload_omitted);
      }
    } else if (frame.kind === "ready") {
      if (this.ready && this.cursor === frame.resume_cursor) return;
      if (
        !this.snapshot?.root_stream ||
        this.replayCount !== this.snapshot.root_stream.event_count
      )
        throw new Error("Incomplete root replay.");
      this.cursor = frame.resume_cursor;
      this.ready = true;
    } else {
      if (!this.ready)
        throw new Error("Live output arrived before replay was ready.");
      if (frame.event.epoch !== this.snapshot?.epoch)
        throw new Error("Chat stream epoch changed.");
      if (frame.event.sequence <= this.sequence) return;
      if (
        frame.event.event_type === "CUSTOM" &&
        object(frame.event.payload) &&
        frame.event.payload.name === "a13n.harness_ui.root_settled"
      ) {
        this.sequence = frame.event.sequence;
        this.cursor = frame.resume_cursor;
        return;
      }
      if (
        frame.event.run_kind === "root" &&
        this.runId !== frame.event.run_id
      ) {
        // A live event has no base continuation. Re-bootstrap from the existing
        // observer's finite prefix instead of assigning the previous Run's base.
        this.cursor = undefined;
        throw new RootRunChanged(
          "This chat changed. Reload to see the latest.",
        );
      }
      this.sequence = frame.event.sequence; // Global sequences are sparse within one Thread.
      this.cursor = frame.resume_cursor;
      if (frame.event.root_thread_id !== this.snapshot?.thread.thread.thread_id)
        return;
      if (frame.event.run_kind === "child") {
        this.foldChild(frame.event);
        return;
      }
      this.foldRoot(frame.event);
    }
  }
  private foldRoot(event: Schema<"LiveEvent">) {
    const position = event.display_position;
    if (position) {
      if (this.displayPosition) {
        if (
          position.attempt === this.displayPosition.attempt &&
          position.sequence <= this.displayPosition.sequence
        )
          return;
        if (
          position.attempt !== this.displayPosition.attempt ||
          position.sequence !== this.displayPosition.sequence + 1
        )
          throw new Error("Missing root display suffix; reload its snapshot.");
      }
      this.displayPosition = position;
    } else if (!event.item) {
      this.fold(event.event_type, event.payload, event.payload_omitted);
      return;
    }
    for (const item of applyItemPatch(this.items, event.item)) {
      this.items.set(item.id, item);
      this.displayItem(item);
      const args = parsed(item.content.arguments);
      if (
        item.kind === "tool_call" &&
        !item.content.provider &&
        !item.content.subagentRunId &&
        (item.content.toolCallName === "browser_navigate" ||
          (item.content.toolCallName === "browser_tabs" &&
            object(args) &&
            (args.action === "new" || args.action === "select"))) &&
        item.content.outcome === "success"
      ) {
        const browser = object(args) ? args.browser : undefined;
        if (browser === "host")
          this.explicitHostBrowserActivityRunId = event.run_id;
        if (browser == null || browser === "host")
          this.browserActivityRunId = event.run_id;
      }
    }
  }
  private foldChild(event: Schema<"LiveEvent">) {
    if (
      !event.execution_id ||
      !event.parent_thread_id ||
      event.thread_id === event.root_thread_id
    )
      return;
    let child = this.children.get(event.execution_id);
    if (
      child &&
      (child.parentId !== event.parent_thread_id ||
        child.threadId !== event.thread_id)
    )
      return;
    if (child && child.display.runId !== event.run_id) {
      // One execution can start another Run after a deferred checkpoint. The
      // root-lineage stream is ordered; never concatenate two Run suffixes.
      this.processes.end(child.display.runId);
      child.display = new FocusDisplay(
        128 * 1024,
        this.processes,
        this.appCards,
      );
      child.display.runId = event.run_id;
      child.display.gap = true;
    }
    if (!child) {
      // This is an observed suffix, not a replay of the child's full Run.
      // Keep a finite set even when a root starts many sequential executions.
      if (this.children.size >= 64)
        this.children.delete(this.children.keys().next().value!);
      child = {
        parentId: event.parent_thread_id,
        threadId: event.thread_id,
        display: new FocusDisplay(128 * 1024, this.processes, this.appCards),
      };
      child.display.runId = event.run_id;
      this.children.set(event.execution_id, child);
    }
    child.display.fold(event.event_type, event.payload, event.payload_omitted);
    child.display.trimChildOutput();
  }
  private trimChildOutput() {
    const retainSaved = (id: string) => {
      if (this.savedBlocks.has(id))
        this.recoveryCheckpoint = [...this.checkpoints.keys()].at(-1);
      else this.gap = true;
    };
    // Bound both long deltas and event cardinality; saved output is fetched
    // independently and never synthesized from this lossy display window.
    while (this.blocks.size > 128) {
      const id = this.blocks.keys().next().value!;
      this.blocks.delete(id);
      retainSaved(id);
    }
    let remaining = 128 * 1024;
    for (const [key, block] of [...this.blocks].reverse()) {
      const size = JSON.stringify(block).length;
      if (remaining <= 0) {
        this.blocks.delete(key);
        retainSaved(key);
      } else if (
        size > remaining &&
        (block.kind === "assistant" || block.kind === "thinking")
      ) {
        this.blocks.set(key, {
          id: block.id,
          kind: block.kind,
          name: block.name,
          subagentRunId: block.subagentRunId,
          text: (block.result ?? block.text).slice(-remaining),
          done: block.done,
        });
        remaining = 0;
        retainSaved(key);
      } else if (size > remaining) {
        this.blocks.delete(key);
        retainSaved(key);
      } else remaining -= size;
    }
  }
  private custom(payload: Payload): Payload | undefined {
    if (payload.name !== "a13n.stream.fragment") return payload;
    const value = payload.value;
    if (
      !object(value) ||
      typeof value.id !== "string" ||
      !Number.isInteger(value.index) ||
      !Number.isInteger(value.count) ||
      typeof value.data !== "string"
    ) {
      this.gap = true;
      return;
    }
    const index = Number(value.index),
      count = Number(value.count);
    if (index === 0) {
      const old = this.fragments.get(value.id);
      if (old) this.fragmentBytes -= old.size;
      if (this.fragments.size >= 8) {
        this.gap = true;
        return;
      }
      this.fragments.set(value.id, { count, parts: [], size: 0 });
    }
    const assembly = this.fragments.get(value.id);
    const size = new TextEncoder().encode(value.data).length;
    if (
      !assembly ||
      index !== assembly.parts.length ||
      count !== assembly.count ||
      count < 1 ||
      index >= count ||
      this.fragmentBytes + size > this.fragmentLimit
    ) {
      if (assembly) this.fragmentBytes -= assembly.size;
      this.fragments.delete(value.id);
      this.gap = true;
      return;
    }
    assembly.parts.push(value.data);
    assembly.size += size;
    this.fragmentBytes += size;
    if (assembly.parts.length !== count) return;
    this.fragments.delete(value.id);
    this.fragmentBytes -= assembly.size;
    try {
      const result: unknown = JSON.parse(assembly.parts.join(""));
      if (
        object(result) &&
        result.type === "CUSTOM" &&
        result.name !== "a13n.stream.fragment" &&
        EventSchema.safeParse(result).success
      )
        return result;
    } catch {
      /* Display a gap rather than partial domain data. */
    }
    this.gap = true;
  }
  private fold(type: string, payload: Payload | null, omitted: boolean) {
    if (omitted)
      throw new Error(
        "Display delivery omitted content; reload its compact baseline.",
      );
    if (!payload) return;
    if (payload.type !== type || !EventSchema.safeParse(payload).success) {
      this.gap = true;
      return;
    }
    if (
      object(payload.metadata) &&
      payload.metadata.display === false &&
      !(
        type === "CUSTOM" &&
        !payload.subagentRunId &&
        string(payload.name).startsWith("a13n.input.") &&
        asyncQuestionReceipts(payload.metadata).length > 0
      ) &&
      !(
        type === "CUSTOM" &&
        !payload.subagentRunId &&
        ["a13n.input.user", "a13n.input.steering"].includes(
          string(payload.name),
        ) &&
        botInputId(payload.metadata)
      )
    )
      return;
    const subagentRunId = string(payload.subagentRunId) || undefined;
    if (
      !subagentRunId &&
      this.recovery &&
      (type === "RUN_FINISHED" || type === "RUN_ERROR")
    )
      this.recovery = {
        ...this.recovery,
        state:
          this.recovery.state === "resumed" || type === "RUN_FINISHED"
            ? "resumed"
            : "ended",
      };
    else if (
      !subagentRunId &&
      this.recovery?.state === "retrying" &&
      (((type === "TEXT_MESSAGE_CONTENT" ||
        type === "REASONING_MESSAGE_CONTENT") &&
        string(payload.delta)) ||
        type === "TOOL_CALL_START")
    )
      this.recovery = { ...this.recovery, state: "resumed" };
    const id = string(
      type.startsWith("TOOL_CALL_") ? payload.toolCallId : payload.messageId,
    );
    const scope = subagentRunId ? `${this.runId}:${subagentRunId}` : this.runId;
    const key = this.acpItemKey(scope, id, string(payload.acpSessionId));
    if (type === "TEXT_MESSAGE_START" || type === "REASONING_MESSAGE_START") {
      this.blocks.set(key, {
        id: key,
        timestamp:
          typeof payload.timestamp === "number" ? payload.timestamp : undefined,
        kind: type.startsWith("REASONING")
          ? "thinking"
          : payload.role === "user"
            ? "user"
            : "assistant",
        text: "",
        ...(object(payload.metadata) ? { metadata: payload.metadata } : {}),
      });
    } else if (
      type === "TEXT_MESSAGE_CONTENT" ||
      type === "REASONING_MESSAGE_CONTENT"
    ) {
      const block = this.blocks.get(key) ?? {
        id: key,
        kind: "assistant" as const,
        timestamp:
          typeof payload.timestamp === "number" ? payload.timestamp : undefined,
        text: "",
      };
      this.blocks.set(key, {
        ...block,
        text: block.text + string(payload.delta),
        ...(object(payload.metadata) ? { metadata: payload.metadata } : {}),
      });
    } else if (
      type === "TEXT_MESSAGE_END" ||
      type === "REASONING_MESSAGE_END" ||
      type === "TOOL_CALL_END"
    ) {
      const block = this.blocks.get(key);
      if (block) {
        const startedAt =
          typeof block.timestamp === "number"
            ? block.timestamp
            : typeof block.timestamp === "string"
              ? Date.parse(block.timestamp)
              : NaN;
        const durationMs =
          type === "REASONING_MESSAGE_END" &&
          Number.isFinite(startedAt) &&
          typeof payload.timestamp === "number"
            ? Math.max(0, payload.timestamp - startedAt)
            : block.durationMs;
        this.blocks.set(key, {
          ...block,
          done: true,
          durationMs,
          shellCommand: this.processes.command(
            scope ?? "",
            block.name ?? "",
            block.text,
          ),
        });
      }
    } else if (type === "TOOL_CALL_START") {
      const previous = this.blocks.get(key);
      this.blocks.set(key, {
        id: key,
        toolCallId: id,
        kind: "tool",
        name: string(payload.toolCallName),
        text: "",
        ...(previous?.codeact ? previous : {}),
        codeact: this.codeact.forTool(key) ?? previous?.codeact,
      });
    } else if (type === "TOOL_CALL_ARGS") {
      const block = this.blocks.get(key) ?? {
        id: key,
        kind: "tool" as const,
        toolCallId: id,
        text: "",
      };
      this.blocks.set(key, {
        ...block,
        text: block.text + string(payload.delta),
      });
    } else if (type === "TOOL_CALL_RESULT") {
      const block = this.blocks.get(key) ?? {
        id: key,
        kind: "tool" as const,
        toolCallId: id,
        text: "",
      };
      this.blocks.set(key, {
        ...block,
        shellCommand: this.processes.command(
          scope ?? "",
          block.name ?? "",
          block.text,
        ),
        result:
          typeof payload.content === "string" ? payload.content : undefined,
        resultParts: readContentParts(payload.content),
        done: true,
      });
      if (this.runId)
        this.processes.result(scope!, block.name, block.text, payload.content);
    } else if (type === "RUN_FINISHED" || type === "RUN_ERROR") {
      this.stopTools();
      const failed = type === "RUN_ERROR";
      const outcome = object(payload.outcome)
        ? payload.outcome.type
        : "success";
      this.terminalFailure = failed
        ? string(payload.message) || "The operation could not finish."
        : undefined;
      this.terminalFailureCode = failed
        ? string(payload.code) || undefined
        : undefined;
      const status = `${this.runId}:execution`;
      if (type === "RUN_FINISHED" && outcome === "success") {
        // Ordinary completion belongs to controls, not a temporary transcript row.
        this.blocks.delete(status);
        return;
      }
      this.blocks.set(status, {
        id: status,
        kind: "activity",
        diagnostic: failed,
        execution:
          outcome === "cancelled"
            ? "cancelled"
            : outcome === "interrupt"
              ? "interrupt"
              : "failed",
        text: string(payload.message),
      });
    } else if (
      type === "SUBAGENT_STARTED" ||
      type === "SUBAGENT_FINISHED" ||
      type === "SUBAGENT_ERROR"
    ) {
      if (type !== "SUBAGENT_STARTED") this.stopTools(subagentRunId);
      const childKey = `${this.runId}:inline:${subagentRunId}`;
      const previous = this.blocks.get(childKey);
      this.blocks.set(childKey, {
        id: childKey,
        kind: "activity",
        childName: previous?.childName || string(payload.name) || subagentRunId,
        childState:
          type === "SUBAGENT_STARTED"
            ? "running"
            : type === "SUBAGENT_ERROR"
              ? undefined
              : object(payload.outcome) && payload.outcome.type === "suspended"
                ? "suspended"
                : "completed",
        text: type === "SUBAGENT_ERROR" ? string(payload.message) : "",
        done: type !== "SUBAGENT_STARTED",
      });
    } else if (type === "CUSTOM") {
      const event = this.custom(payload);
      if (
        !event ||
        (object(event.metadata) &&
          event.metadata.display === false &&
          !(
            !event.subagentRunId &&
            string(event.name).startsWith("a13n.input.") &&
            asyncQuestionReceipts(event.metadata).length > 0
          ) &&
          !(
            !event.subagentRunId &&
            ["a13n.input.user", "a13n.input.steering"].includes(
              string(event.name),
            ) &&
            botInputId(event.metadata)
          ))
      )
        return;
      this.foldCustom(event);
    }
    if (subagentRunId) {
      const block = this.blocks.get(key);
      if (block)
        this.blocks.set(key, {
          ...block,
          subagentRunId,
          acpSessionId: string(payload.acpSessionId) || block.acpSessionId,
        });
    }
  }
  private acpItemKey(
    scope: string | undefined,
    id: string,
    acpSessionId?: string,
  ) {
    return acpSessionId
      ? JSON.stringify([this.runId, acpSessionId, id])
      : `${scope}:${id}`;
  }
  private stopTools(subagentRunId?: string) {
    this.processes.end(
      subagentRunId ? `${this.runId}:${subagentRunId}` : this.runId,
    );
    for (const [key, block] of this.blocks) {
      if (subagentRunId && block.subagentRunId !== subagentRunId) continue;
      if (block.subagentRunId)
        this.processes.end(`${this.runId}:${block.subagentRunId}`);
      if (block.kind === "tool")
        this.blocks.set(key, { ...block, stopped: true, progress: undefined });
    }
  }
  applyDisplayItems(items: readonly DisplayItem[]): DisplayBlock[] {
    for (const item of items) this.displayItem(item);
    return [...this.blocks.values()];
  }
  private displayItem(item: DisplayItem) {
    const content = item.content;
    const metadata = object(content.metadata) ? content.metadata : undefined;
    const sequence = Number(item.last_stream_id.split("-")[1]);
    if (!content.subagentRunId) {
      const receipts = asyncQuestionReceipts(metadata);
      if (receipts.length) {
        for (const receipt of receipts) {
          const key = `question-receipt:${receipt.execution_id}`;
          this.blocks.set(key, {
            id: key,
            kind: "question_receipt",
            timestamp: item.started_at,
            text: "",
            done: true,
            metadata: {
              source_id: "tool_execution.completion",
              harness_ui: { question_receipts: [receipt] },
            },
          });
          this.savedBlocks.set(key, sequence);
        }
        return;
      }
    }
    // Bot's hidden input marker joins its publication to native input. Retain
    // the marker for transcript correlation; the transcript still hides it.
    if (
      metadata?.display === false &&
      !(
        item.kind === "text_message" &&
        content.role === "user" &&
        !content.subagentRunId &&
        botInputId(metadata)
      )
    )
      return;
    if (item.kind === "observation") {
      const previous = new Map(this.blocks);
      if (content.name === "a13n.harness_ui.checkpoint") {
        const value = object(content.value) ? content.value : {};
        const source = object(value.event) ? value.event : {};
        if (
          typeof source.continuation_id === "string" &&
          typeof source.display_position === "string"
        )
          this.checkpoints.set(
            source.continuation_id,
            Number(source.display_position.split("-")[1]),
          );
      } else if (typeof content.type === "string") {
        this.fold(content.type, content, false);
      } else {
        this.foldCustom({ type: "CUSTOM", id: item.id, ...content });
      }
      for (const [id, block] of this.blocks) {
        if (previous.get(id) !== block) this.savedBlocks.set(id, sequence);
      }
      return;
    }
    if (
      !content.subagentRunId &&
      content.role !== "user" &&
      this.recovery?.state === "retrying"
    )
      this.recovery = { ...this.recovery, state: "resumed" };
    const block: DisplayBlock = {
      id: item.id,
      timestamp: item.started_at,
      durationMs: item.ended_at
        ? Math.max(0, Date.parse(item.ended_at) - Date.parse(item.started_at))
        : undefined,
      kind:
        item.kind === "tool_call"
          ? "tool"
          : item.kind === "reasoning_message"
            ? "thinking"
            : content.input_media
              ? "media"
              : content.role === "user"
                ? "user"
                : "assistant",
      text: string(
        item.kind === "tool_call" ? content.arguments : content.text,
      ),
      metadata,
      citations: readCitations(content.citations),
      responseGroup: string(content.responseGroup) || undefined,
      inputSource:
        content.role === "user"
          ? string(content.input_source) || "user"
          : undefined,
      inputGroup: string(content.input_group) || undefined,
      subagentRunId: string(content.subagentRunId) || undefined,
      acpSessionId: string(content.acpSessionId) || undefined,
      done: item.state !== "in_progress",
    };
    if (item.kind === "tool_call") {
      if (!block.done) block.progress = readToolProgress(content.progress);
      block.name = string(content.toolCallName);
      block.codeact = readCodeAct(content.codeact);
      block.toolCallId = string(content.toolCallId);
      block.result =
        string(content.result) ||
        (content.value !== undefined
          ? typeof content.value === "string"
            ? content.value
            : JSON.stringify(content.value)
          : typeof content.result === "string"
            ? content.result
            : undefined);
      block.resultParts = readContentParts(content.result_parts);
      if (
        item.state !== "in_progress" &&
        content.truncated === true &&
        block.result === undefined &&
        !block.resultParts?.length
      ) {
        block.resultParts = undefined;
        block.resultOmitted = true;
      }
      block.outcome =
        (content.outcome as ToolView["outcome"]) ||
        (item.state === "failed"
          ? "failed"
          : item.state === "interrupted"
            ? "interrupted"
            : item.state === "completed"
              ? "success"
              : undefined);
      block.failure = object(content.failure)
        ? string(content.failure.message)
        : undefined;
      block.retry = content.retry === true || content.outcome === "retried";
      if (item.state !== "in_progress") block.stopped = true;
      block.images = content.tool_images as
        Schema<"ToolImageView">[] | undefined;
      block.apps = content.mcp_apps as Schema<"AppReference">[] | undefined;
      block.acp = object(content.acp) ? content.acp : undefined;
      block.acpPeerTool = content.acpPeerTool === true || undefined;
      block.hostLocations = content.host_locations as ToolView["hostLocations"];
      block.edit =
        (content.applied_edit as AppliedEdit | undefined) ??
        acpEdit(block.acp, block.name, block.text);
      block.imageUnavailable = content.tool_image_unavailable === true;
      block.provider = string(content.provider) || undefined;
      if (!block.provider)
        block.shellCommand = this.processes.command(
          block.subagentRunId
            ? `${this.runId}:${block.subagentRunId}`
            : (this.runId ?? ""),
          block.name,
          block.text,
        );
      if (this.runId && item.state !== "in_progress")
        this.processes.result(
          block.subagentRunId
            ? `${this.runId}:${block.subagentRunId}`
            : this.runId,
          block.name,
          block.text,
          content.value ?? content.result,
        );
    } else if (content.input_media) {
      block.value = content.input_media;
    }
    this.blocks.set(item.id, block);
    this.savedBlocks.set(item.id, sequence);
  }
  private foldCustom(event: Payload) {
    const name = string(event.name);
    if (name === "a13n.app.card") {
      if (!this.appCards) return;
      const value = object(event.value) ? event.value : undefined;
      const envelope = value && object(value.event) ? value.event : undefined;
      const card = readAppCard(envelope?.card);
      if (!card) return;
      const id = `app-card:${card.id}`;
      this.blocks.set(id, {
        id,
        kind: "app_card",
        text: "",
        card,
        done: true,
      });
      return;
    }
    if (name === "a13n.display.reset")
      throw new Error(
        "Root display suffix was discarded; reload its snapshot.",
      );
    if (name === "a13n.display.snapshot") {
      const value = object(event.value) ? event.value : {};
      if (!Array.isArray(value.items) || !value.items.every(isDisplayItem))
        throw new Error("Invalid compact display snapshot.");
      for (const item of value.items) this.items.set(item.id, item);
      if (value.position == null) return;
      const position = value.position;
      if (
        !object(position) ||
        typeof position.attempt !== "number" ||
        typeof position.sequence !== "number"
      )
        throw new Error("Invalid compact display position.");
      this.displayPosition = {
        attempt: position.attempt,
        sequence: position.sequence,
      };
      for (const item of this.items.values()) this.displayItem(item);
      return;
    }
    const subagentRunId = string(event.subagentRunId) || undefined;
    const acpSessionId = string(event.acpSessionId) || undefined;
    const scope = subagentRunId ? `${this.runId}:${subagentRunId}` : this.runId;
    const setBlock = (key: string, block: DisplayBlock) =>
      this.blocks.set(key, {
        ...block,
        shellCommand: this.processes.command(
          scope ?? "",
          block.name ?? "",
          block.text,
        ),
        ...(subagentRunId ? { subagentRunId } : {}),
        ...(acpSessionId ? { acpSessionId } : {}),
      });
    const value = object(event.value) ? event.value : {};
    const source = object(value.event) ? value.event : {};
    const payload = object(source.payload) ? source.payload : {};
    if (name === "a13n.harness.diagnostic") {
      const key = this.codeact.observe(payload, (id) =>
        this.acpItemKey(scope, id, acpSessionId),
      );
      const block = key && this.blocks.get(key);
      if (block && block.kind === "tool")
        this.blocks.set(key, { ...block, codeact: this.codeact.forTool(key) });
      return;
    }
    const status =
      name === "a13n.harness.context" ? environmentStatus(payload) : undefined;
    if (status) {
      const key = JSON.stringify([
        scope,
        "environment-status",
        status.name,
        payload.sequence,
      ]);
      setBlock(key, {
        id: key,
        kind: "activity",
        text: "",
        environmentStatus: status,
      });
      return;
    }
    if (name === "a13n.text_citations") {
      const key = this.acpItemKey(
        scope,
        string(source.message_id),
        acpSessionId,
      );
      const block = this.blocks.get(key);
      const citations = readCitations(source.citations);
      if (block?.kind === "assistant" && Array.isArray(source.citations))
        this.blocks.set(key, {
          ...block,
          citations: mergeCitations(
            [
              ...(source.replace === true ? [] : (block.citations ?? [])),
              ...(citations ?? []),
            ],
            block.text,
          ),
        });
      return;
    }
    if (name === "a13n.acp.tool") {
      const id = string(value.toolCallId);
      const key = this.acpItemKey(scope, id, acpSessionId);
      const block = this.blocks.get(key);
      if (id && block?.kind === "tool") {
        const acp = { ...block.acp, ...value };
        const name =
          acpHostToolName(string(acp.name || acp.fallbackName)) || block.name;
        const text =
          "rawInput" in value ? JSON.stringify(value.rawInput) : block.text;
        setBlock(key, {
          ...block,
          name,
          text,
          acp,
          ...("rawOutput" in value
            ? {
                result:
                  typeof value.rawOutput === "string"
                    ? value.rawOutput
                    : JSON.stringify(value.rawOutput),
              }
            : {}),
          edit: acpEdit(acp, name, text) ?? block.edit,
        });
      }
      return;
    }
    if (name === "a13n.acp.usage") {
      if (!subagentRunId) {
        const cost = value.cost;
        if (
          object(cost) &&
          typeof cost.amount === "number" &&
          Number.isFinite(cost.amount) &&
          cost.amount >= 0 &&
          typeof cost.currency === "string" &&
          cost.currency.trim()
        )
          this.acpCost = { amount: cost.amount, currency: cost.currency };
        if (value.cleared === true) {
          this.acpContext = null;
        } else if (
          typeof value.used === "number" &&
          typeof value.size === "number" &&
          value.size > 0
        ) {
          this.acpContext = { used: value.used, size: value.size };
        }
      }
      return;
    }
    if (name === "a13n.acp.usage_report") {
      if (!subagentRunId)
        this.acpUsageCoverage = value as Schema<"PeerUsageCoverage">;
      return;
    }
    if (name === "a13n.acp.compaction") {
      const compactionId = string(value.compactionId);
      if (!compactionId) return;
      const key = `${subagentRunId ? `${scope}:` : ""}context:${compactionId}`;
      const rawStatus = string(value.status);
      const contextState: ContextState =
        rawStatus === "completed"
          ? "completed"
          : rawStatus === "failed"
            ? "failed"
            : rawStatus === "cancelled"
              ? "cancelled"
              : "in-progress";
      const error = string(value.error);
      setBlock(key, {
        id: key,
        kind: "activity",
        context: "compaction",
        name: "Compact Summary",
        text: "",
        contextState,
        contextDiagnostics: error ? [error] : undefined,
        result: string(value.summary),
      });
      return;
    }
    if (
      name === "a13n.acp.plan" ||
      name === "a13n.acp.notice" ||
      name === "a13n.acp.subagent" ||
      name === "a13n.acp.session_message" ||
      name === "a13n.acp.session_message_chunk"
    ) {
      const eventName =
        name === "a13n.acp.session_message_chunk"
          ? "a13n.acp.session_message"
          : name;
      const id =
        name === "a13n.acp.plan"
          ? value.planId
          : name === "a13n.acp.subagent"
            ? value.sessionId
            : name === "a13n.acp.notice"
              ? (event.id ?? event.timestamp ?? this.blocks.size)
              : value.messageId;
      const key = JSON.stringify([scope, eventName, id ?? null]);
      if (value.type === "removed" || value.omitted === true) {
        this.blocks.delete(key);
        return;
      }
      const previous = this.blocks.get(key)?.value;
      const details =
        (eventName === "a13n.acp.subagent" ||
          eventName === "a13n.acp.session_message") &&
        object(previous)
          ? { ...previous, ...value }
          : { ...value };
      if (typeof value.textDelta === "string") {
        details.text = (string(details.text) + value.textDelta).slice(
          0,
          16 * 1024,
        );
        delete details.textDelta;
      }
      setBlock(key, {
        id: key,
        kind: "activity",
        text: "",
        metadata: { "a13n.acp.observation": eventName },
        value: details,
      });
      return;
    }
    if (
      name === "a13n.shell.status" &&
      this.runId &&
      typeof source.process_id === "string" &&
      typeof source.phase === "string"
    ) {
      this.processes.status(
        scope!,
        source.process_id,
        source.phase,
        source.exit_code,
      );
      return;
    }
    if (
      name === "a13n.harness.recovery" &&
      payload.type === "context_recovery"
    ) {
      const key = `${scope}:context-recovery`;
      setBlock(key, {
        id: key,
        kind: "activity",
        text: string(payload.warning),
        recoveryOutcome: string(payload.outcome) || undefined,
        metadata: { "a13n.recovery": "context_recovery" },
      });
      return;
    }
    if (
      !subagentRunId &&
      name === "a13n.harness.recovery" &&
      payload.type === "model_retry_scheduled"
    ) {
      this.recovery = {
        id: `${this.runId}:retry:${payload.attempt}`,
        state: "retrying",
        reason:
          payload.reason === "output_token_limit" ? payload.reason : undefined,
        // Attempt 1 is the original model request, not a retry.
        retries: typeof payload.attempt === "number" ? payload.attempt - 1 : 1,
      };
      return;
    }
    if (
      !subagentRunId &&
      name === "a13n.harness_ui.checkpoint" &&
      typeof source.continuation_id === "string"
    ) {
      const ordinal = this.checkpoints.size + 1;
      if (this.gap) this.recoveryCheckpoint = source.continuation_id;
      this.checkpoints.set(source.continuation_id, ordinal);
      this.gap = false;
      for (const id of this.blocks.keys()) {
        if (!this.savedBlocks.has(id)) this.savedBlocks.set(id, ordinal);
      }
      return;
    }
    if (
      !subagentRunId &&
      payload.type === "usage_report" &&
      Array.isArray(payload.records)
    ) {
      const resumedScope =
        typeof payload.usage_id === "string" && value.run_id === this.runId;
      for (const record of payload.records) {
        if (
          !object(record) ||
          record.kind !== "model" ||
          record.usage_status === "unavailable" ||
          (record.source ?? "agent") !== "agent" ||
          (record.run_id !== this.runId && !resumedScope) ||
          record.parent_agent_instance_id != null ||
          record.delegation_id != null ||
          typeof record.response_ordinal !== "number" ||
          !object(record.request_usage)
        )
          continue;
        const { input_tokens, output_tokens } = record.request_usage;
        if (
          typeof input_tokens === "number" &&
          typeof output_tokens === "number" &&
          record.response_ordinal >= (this.contextUsage?.ordinal ?? -1)
        ) {
          this.contextUsage = {
            tokens: input_tokens + output_tokens,
            ordinal: record.response_ordinal,
            recordId:
              typeof record.record_id === "string"
                ? record.record_id
                : undefined,
          };
        }
      }
      return;
    }
    if (
      ["a13n.pydantic_ai.part_start", "a13n.pydantic_ai.part_end"].includes(
        name,
      ) &&
      object(source.part)
    ) {
      const part = source.part;
      if (
        ["builtin-tool-call", "builtin-tool-return"].includes(
          string(part.part_kind),
        ) &&
        typeof part.tool_call_id === "string"
      ) {
        const provider = string(part.provider_name) || "provider";
        const key = `${scope}:native:${provider}:${part.tool_call_id}`;
        const previous = this.blocks.get(key);
        const returned = part.part_kind === "builtin-tool-return";
        setBlock(key, {
          id: key,
          kind: "tool",
          name: string(part.tool_name),
          text: "",
          ...previous,
          provider,
          ...(returned
            ? {
                result: sourceText(part.content),
                done: true,
                outcome: [
                  "success",
                  "failed",
                  "denied",
                  "interrupted",
                  "skipped",
                ].includes(string(part.outcome))
                  ? (part.outcome as ToolView["outcome"])
                  : undefined,
              }
            : {
                text: sourceText(part.args),
                done: name === "a13n.pydantic_ai.part_end" || previous?.done,
              }),
        });
        return;
      }
    }
    if (
      name === "a13n.harness-ui.mcp_apps" &&
      typeof source.tool_call_id === "string" &&
      Array.isArray(source.apps)
    ) {
      const key = `${scope}:${source.tool_call_id}`;
      const apps = source.apps.filter(
        (value): value is Schema<"AppReference"> =>
          object(value) &&
          [
            "app_id",
            "thread_id",
            "run_id",
            "tool_call_id",
            "server_id",
            "tool_name",
          ].every((field) => typeof value[field] === "string"),
      );
      setBlock(key, {
        id: key,
        kind: "tool",
        text: "",
        ...this.blocks.get(key),
        apps,
      });
      return;
    }
    if (
      name === "a13n.harness-ui.host_locations" &&
      typeof source.tool_call_id === "string" &&
      Array.isArray(source.host_locations)
    ) {
      const key = `${scope}:${source.tool_call_id}`;
      setBlock(key, {
        id: key,
        kind: "tool",
        text: "",
        ...this.blocks.get(key),
        hostLocations: source.host_locations,
      });
      return;
    }
    if (
      name === "a13n.harness-ui.tool_images" &&
      typeof source.tool_call_id === "string" &&
      Array.isArray(source.images)
    ) {
      const key = `${scope}:${source.tool_call_id}`;
      const block = this.blocks.get(key);
      const images = source.images.filter(
        (image): image is Schema<"ToolImageView"> =>
          object(image) &&
          typeof image.thread_id === "string" &&
          object(image.attachment) &&
          typeof image.attachment.attachment_id === "string" &&
          typeof image.attachment.name === "string" &&
          typeof image.attachment.media_type === "string" &&
          typeof image.attachment.size === "number",
      );
      setBlock(key, {
        id: key,
        kind: "tool",
        text: "",
        name: "computer_observe",
        ...block,
        images,
        imageUnavailable: source.unavailable === true,
      });
      return;
    }
    if (
      name === "a13n.filesystem.edit_applied" &&
      typeof source.tool_call_id === "string" &&
      typeof source.file_path === "string" &&
      typeof source.before === "string" &&
      typeof source.after === "string"
    ) {
      const key = `${scope}:${source.tool_call_id}`;
      const block = this.blocks.get(key);
      setBlock(key, {
        id: key,
        kind: "tool",
        text: "",
        name: "edit",
        ...block,
        edit: {
          alias: string(source.alias) || undefined,
          file_path: source.file_path,
          before: source.before,
          after: source.after,
        },
      });
      return;
    }
    if (
      name === "a13n.pydantic_ai.function_tool_result" &&
      object(source.part) &&
      typeof source.part.tool_call_id === "string"
    ) {
      const part = source.part;
      if (
        part.part_kind === "tool-return" ||
        part.part_kind === "retry-prompt"
      ) {
        const key = `${scope}:${part.tool_call_id}`;
        const block = this.blocks.get(key);
        if (this.runId && part.part_kind === "tool-return")
          this.processes.result(
            scope!,
            string(part.tool_name),
            block?.text,
            part.content,
          );
        setBlock(key, {
          id: key,
          kind: "tool",
          text: "",
          name: string(part.tool_name),
          ...block,
          toolCallId: string(part.tool_call_id),
          result: sourceText(part.content),
          done: true,
          retry:
            part.part_kind === "retry-prompt" || part.outcome === "retried",
          outcome:
            part.outcome === "failed" ||
            part.outcome === "denied" ||
            part.outcome === "interrupted" ||
            part.outcome === "retried" ||
            part.outcome === "skipped" ||
            part.outcome === "success"
              ? part.outcome
              : undefined,
          failure:
            part.part_kind === "retry-prompt" || part.outcome === "retried"
              ? sourceText(part.content) || "Tool input validation failed."
              : undefined,
        });
        return;
      }
    }
    if (
      !event.subagentRunId &&
      name.startsWith("a13n.input.") &&
      object(event.metadata)
    ) {
      const receipts = asyncQuestionReceipts(event.metadata);
      if (receipts.length) {
        for (const receipt of receipts) {
          const key = `question-receipt:${receipt.execution_id}`;
          setBlock(key, {
            id: key,
            kind: "question_receipt",
            timestamp:
              typeof event.timestamp === "number" ? event.timestamp : undefined,
            text: "",
            done: true,
            metadata: {
              source_id: "tool_execution.completion",
              harness_ui: { question_receipts: [receipt] },
            },
          });
        }
        return;
      }
    }
    if (name === "a13n.input.user" || name === "a13n.input.steering") {
      const key = `${scope}:${string(source.message_id)}`;
      setBlock(key, {
        id: key,
        kind: "user",
        timestamp:
          typeof event.timestamp === "number" ? event.timestamp : undefined,
        inputSource: string(source.source) || "user",
        inputGroup: string(source.input_id) || undefined,
        text: string(source.content),
        done: true,
        metadata: object(event.metadata) ? event.metadata : undefined,
      });
      return;
    }
    if (name.startsWith("a13n.input.") && name !== "a13n.input.media") return;
    if (name === "a13n.input.media") {
      if (source.source !== "user" && source.source !== "steering") return;
      const key = `${scope}:${string(source.message_id)}`;
      setBlock(key, {
        id: key,
        kind: "media",
        timestamp:
          typeof event.timestamp === "number" ? event.timestamp : undefined,
        inputSource: string(source.source),
        inputGroup: string(source.input_id) || undefined,
        text: "",
        value: source.content,
        metadata: object(event.metadata) ? event.metadata : undefined,
      });
      return;
    }
    if (
      name === "a13n.harness.state" &&
      payload.type === "task_changed" &&
      object(payload.task)
    ) {
      const task = payload.task;
      const key = `${scope}:task:${string(task.id)}`;
      setBlock(key, {
        id: key,
        kind: "task",
        name: string(task.status),
        text: string(
          task.status === "in_progress"
            ? task.active_form || task.subject
            : task.subject,
        ),
        result: [
          string(task.owner),
          Array.isArray(task.blocked_by) && task.blocked_by.length
            ? `Blocked by ${task.blocked_by.length} tasks`
            : "",
        ]
          .filter(Boolean)
          .join(" - "),
      });
      return;
    }
    if (
      name === "a13n.harness.context" &&
      payload.type === "context_snapshot"
    ) {
      return;
    }
    if (
      (name === "a13n.harness.context" &&
        typeof payload.operation_id === "string") ||
      name === "a13n.context.compaction_summary" ||
      name === "a13n.context.handoff_summary"
    ) {
      const operation =
        name === "a13n.context.compaction_summary" ||
        name === "a13n.context.handoff_summary"
          ? source
          : payload;
      const key = `${subagentRunId ? `${scope}:` : ""}context:${string(operation.operation_id)}`;
      const previous = this.blocks.get(key);
      const summary =
        name === "a13n.context.compaction_summary" ||
        name === "a13n.context.handoff_summary";
      const context =
        name === "a13n.context.compaction_summary" ||
        string(payload.type).startsWith("compaction_")
          ? "compaction"
          : "handoff";
      const diagnostics = [
        string(payload.error_code),
        string(payload.failed_phase),
        string(payload.reason),
      ].filter(Boolean);
      setBlock(key, {
        id: key,
        kind: "activity",
        context,
        name: context === "compaction" ? "Compact Summary" : "Summary",
        text: "",
        contextState: summary
          ? previous?.contextState || "summary-ready"
          : string(payload.type).endsWith("_failed")
            ? "failed"
            : string(payload.type).endsWith("_completed")
              ? "completed"
              : string(payload.type).endsWith("_prepared")
                ? "prepared"
                : "in-progress",
        contextDiagnostics: summary
          ? previous?.contextDiagnostics
          : diagnostics.length
            ? diagnostics
            : undefined,
        result: summary ? string(source.summary) : previous?.result,
      });
      return;
    }
    // Internal stream diagnostics are not conversation content.
  }
}

export function showFocusedOutput(
  display: FocusDisplay,
  continuation: string | null | undefined,
  activeRunId?: string | null,
  replacingHistory = false,
) {
  // Transcript pages identify the immutable initial state; focused Run bases
  // use null for the same pre-continuation state. Keep the actual page ID intact.
  const selected = continuation?.startsWith("initial:") ? null : continuation;
  return (
    !!display.runId &&
    (replacingHistory ||
      selected === undefined ||
      selected === display.baseContinuation ||
      (selected != null &&
        display.checkpoints.has(selected) &&
        (!activeRunId || activeRunId === display.runId)))
  );
}

export function focusRefresh(frame: FocusFrame): ThreadRefresh | undefined {
  if (frame.kind === "reset") return "reconcile";
  if (frame.kind !== "event") return;
  const event = frame.event;
  if (["RUN_STARTED", "RUN_FINISHED", "RUN_ERROR"].includes(event.event_type))
    return "lifecycle";
  const content = object(event.payload) ? event.payload : {};
  const value = object(content.value) ? content.value : {};
  const items =
    content.name === "a13n.display.snapshot" && Array.isArray(value.items)
      ? value.items.filter(isDisplayItem)
      : (event.item?.changes.flatMap((change) =>
          change.op === "create" ? [change.item] : [],
        ) ?? []);
  if (items.length) {
    const reasons = items.flatMap((item) => {
      if (item.kind !== "observation") return [];
      const payload = item.content;
      const reason = focusRefresh({
        ...frame,
        event: {
          ...event,
          item: null,
          event_type: string(payload.type) || "CUSTOM",
          payload: payload as typeof event.payload,
        },
      });
      return reason ? [reason] : [];
    });
    const reason = reasons.includes("lifecycle")
      ? "lifecycle"
      : reasons.includes("checkpoint")
        ? "checkpoint"
        : reasons[0];
    if (reason) return reason;
  }
  const source = object(value.event) ? value.event : {};
  const payload = object(source.payload) ? source.payload : {};
  if (
    content.name === "a13n.harness_ui.root_ready" ||
    content.name === "a13n.harness_ui.root_settled"
  )
    return "lifecycle";
  if (content.name === "a13n.harness_ui.checkpoint") return "checkpoint";
  if (payload.type === "usage_report") return "usage";
}

export function matchingThreadSnapshot(
  before: Schema<"ThreadDetail">,
  after: Schema<"ThreadDetail">,
) {
  const left = before.thread;
  const right = after.thread;
  return (
    (before.continuation_id ?? null) === (after.continuation_id ?? null) &&
    left.metadata_version === right.metadata_version &&
    left.configuration.version === right.configuration.version &&
    (left.read_state_version ?? 0) === (right.read_state_version ?? 0) &&
    left.completion?.version === right.completion?.version &&
    left.root_activity?.receipt_id === right.root_activity?.receipt_id &&
    left.root_activity?.state === right.root_activity?.state &&
    left.last_execution?.execution_id === right.last_execution?.execution_id &&
    left.last_execution?.status === right.last_execution?.status
  );
}

export function watchThread(
  transport: Transport,
  threadId: string,
  display: FocusDisplay,
  changed: () => void,
  connection: (value: string) => void,
  invalidate: (reason: ThreadRefresh) => void,
  snapshotReceived?: (
    snapshot: Schema<"ThreadFocusSnapshot">,
    requestedAt: number,
  ) => boolean | void,
) {
  let failures = 0;
  let snapshotRetryAvailable = true;
  let cursorUsed = false;
  let replacement: FocusDisplay | undefined;
  let reconcileAfterReset = false;
  let snapshotReconciled = false;
  let snapshotRequestedAt = Date.now();
  const subscription = transport.realtime.subscribe({
    stream: "focus",
    root: threadId,
    cursor: () => {
      snapshotRequestedAt = Date.now();
      const value = display.cursor;
      cursorUsed = value !== undefined;
      return value;
    },
    state(value) {
      if (value === "Reconnecting") {
        display.processes.end();
        replacement = undefined;
        changed();
      }
      connection(
        value === "Live" && !display.ready ? "Loading current output" : value,
      );
    },
    receive(value) {
      let immediate = false;
      try {
        const frame = focusFrame(value);
        if (frame.kind === "reset") {
          const cursorReset =
            cursorUsed &&
            [
              "live_cursor_expired",
              "live_epoch_changed",
              "stream_cursor_invalid",
            ].includes(frame.reason);
          immediate =
            (frame.reason === "live_snapshot_changed" || cursorReset) &&
            snapshotRetryAvailable;
          snapshotRetryAvailable = false;
          throw new Error(frame.reason);
        }
        if (frame.kind === "snapshot") {
          display.cursor = undefined;
          replacement = new FocusDisplay(
            undefined,
            undefined,
            !transport.shareId,
          );
        }
        (replacement ?? display).accept(frame);
        if (frame.kind === "snapshot") {
          // Start reading the saved source during replay; keep its live suffix
          // buffered in replacement until ready.
          snapshotReconciled = !!snapshotReceived?.(
            frame.snapshot,
            snapshotRequestedAt,
          );
          if (snapshotReconciled) invalidate("reconcile");
        }
        if (replacement) {
          if (!replacement.ready) {
            connection("Loading current output");
            return;
          }
          const retained =
            display.retainedPresentation ??
            (display.runId && display.blocks.size
              ? Object.assign(new FocusDisplay(), display)
              : undefined);
          const next = replacement.snapshot!;
          const previous = display.snapshot;
          const reconcile =
            reconcileAfterReset ||
            (previous &&
              (previous.epoch !== next.epoch ||
                !matchingThreadSnapshot(previous.thread, next.thread)));
          Object.assign(display, replacement);
          display.retainedPresentation = retained;
          replacement = undefined;
          reconcileAfterReset = false;
          if (reconcile && !snapshotReconciled) invalidate("reconcile");
        }
        const reason = focusRefresh(frame);
        if (reason) invalidate(reason);
        failures = 0;
        snapshotRetryAvailable = true;
        connection(display.ready ? "Live" : "Loading current output");
        changed();
      } catch (error) {
        // Replace only this channel. Other roots and summary keep their cursors
        // and normal Run transitions never reconnect the physical socket.
        display.cursor = undefined;
        display.processes.end();
        reconcileAfterReset ||= !!display.snapshot;
        replacement = undefined;
        if (!display.ready) display.reset();
        changed();
        connection("Loading current output");
        subscription.restart(
          immediate || error instanceof RootRunChanged
            ? 0
            : Math.min(1000 * 2 ** failures++, 15000),
        );
      }
    },
  });
  function stop() {
    display.processes.end();
    subscription();
  }
  return Object.assign(stop, {
    reset() {
      failures = 0;
      replacement = undefined;
      snapshotRetryAvailable = true;
      reconcileAfterReset = false;
      display.reset();
      connection("Loading current output");
      subscription.restart();
      changed();
    },
  });
}

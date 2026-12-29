import { AppCardSlot } from "../app-plugins/slots";
import { useGuestAccess } from "../transport/context";
import { ActiveLabel } from "./active-label";
import {
  ExecutionNoticeLinks,
  useNoticeLabel,
  splitExecutionNotices,
  executionHeaders,
} from "./background-links";
import { ConnectorOffer } from "../connectors/offers";
import { InboxPost, isInboxPost } from "../inbox";
import { useConnectivity } from "../shell/connection";
import { useTranslation } from "../i18n";
import { BOT_THREAD_ID, botInputId } from "../bot-identity";
import {
  memo,
  Fragment,
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type ComponentProps,
} from "react";
import { ScrollArea } from "a13n-ui";
import {
  formatCitedCopyText,
  mergeCitedSegments,
  readCitations,
  type Citation,
} from "a13n-ui/citations";
import {
  captureReadingAnchor,
  restoreReadingAnchor,
  type ReadingAnchor,
} from "./reading-anchor";
import { useReaderScrollbar } from "./reader-fades";
import {
  ArrowClockwise,
  CalendarBlank,
  CaretRight,
  Check,
  Sparkle,
  CheckCircle,
  Circle,
  CircleHalf,
  WarningCircle,
} from "@phosphor-icons/react";
import {
  isQuietCompletionTool,
  quietCompletionParts,
  remapCitations,
  stripControlMarkers,
  stripControlMarkersWithRanges,
  type GoalMarkerKind,
} from "./control-markers";
import { executionTime } from "./execution-time";
import { ExecutionDetails, ExecutionDetailsOpen } from "./execution-details";
import { AppCard } from "../mcp-apps/app-card";
import {
  AsyncQuestionReceiptCard,
  asyncQuestionReceipts,
  type AsyncQuestionReceipt,
} from "./async-question-receipt";
import { QuestionInteraction, ToolActivity } from "./tool-call";
import {
  toolLabel,
  toolSummary,
  activityKind,
  describeTool,
  MAX_ACTIVITY_TOOLS,
  savedToolGroups,
  acpContent,
  record,
  type ToolView,
} from "./tool-presentation";
import { AnnotatedReply } from "./annotated-reply";
import { MessageText } from "./message-text";
import { MessageActionButton, MessageBranches } from "./message-branch";
import { RecoveryText } from "./run-activity";
import { CopyMessage } from "./copy-message";
import {
  SavedDisplayContent,
  SavedDisplayText,
  useDisplayTextLoader,
} from "./display-content";
import type { DisplayContentTarget, DisplayPart } from "./display-projection";
import { ContextActivity } from "./context-activity";
import { FailureNotice } from "./failure-notice";

const TerminalTurn = createContext<
  { id: string; time: string; notice?: ReactNode } | undefined
>(undefined);
const CurrentFailureRun = createContext<string | null | undefined>(undefined);
export { MessageText } from "./message-text";
import type { Schema } from "../transport/client";
import {
  environmentStatus,
  type ChildState,
  type ContextState,
  type DisplayBlock,
  type ExecutionOutcome,
  type FocusDisplay,
} from "./stream";
import {
  composerIdentity,
  InputContent,
  type InputPart,
} from "./input-content";
import { inputSource, previewInput, type LocalInput } from "./local-input";
import { DebugData } from "../shell/debug";
import styles from "./conversation.module.css";
import scheduleStyles from "../schedules/schedules.module.css";

function systemNotice(metadata?: Record<string, unknown> | null) {
  const source = metadata?.["a13n.steering-source"];
  return source === "background_process" ||
    source === "async_subagent" ||
    source === "tool_execution"
    ? source
    : undefined;
}

// Generated run, subagent and recovery chrome is translated here; backend
// messages, part kinds and outcome values stay verbatim.
function acpActivity(
  metadata: Record<string, unknown> | null | undefined,
  value: unknown,
  text?: string | null,
) {
  const name = metadata?.["a13n.acp.observation"];
  if (typeof metadata?.["a13n.acp.role"] === "string")
    return { kind: "session-message" as const, text: text ?? "" };
  if (!record(value)) return;
  if (name === "a13n.acp.notice" && typeof value.title === "string")
    return {
      kind: "notice" as const,
      title: value.title,
      description:
        typeof value.description === "string" ? value.description : undefined,
      severity:
        value.severity === "error" || value.severity === "warning"
          ? value.severity
          : ("info" as const),
    };
  if (name === "a13n.acp.subagent" && typeof value.sessionId === "string")
    return {
      kind: "session" as const,
      id: value.sessionId,
      title: typeof value.title === "string" ? value.title : undefined,
      description:
        typeof value.description === "string" ? value.description : undefined,
      state:
        record(value.state) && typeof value.state.state === "string"
          ? value.state.state
          : undefined,
    };
  if (name === "a13n.acp.session_message")
    return {
      kind: "session-message" as const,
      text: typeof value.text === "string" ? value.text : "",
    };
  if (name === "a13n.acp.plan" && value.type !== "removed")
    return {
      kind: "plan" as const,
      id: typeof value.planId === "string" ? value.planId : undefined,
      markdown:
        value.type === "markdown" && typeof value.content === "string"
          ? value.content
          : undefined,
      entries: (Array.isArray(value.entries) ? value.entries : []).flatMap(
        (entry: unknown) => {
          if (
            !entry ||
            typeof entry !== "object" ||
            !("content" in entry) ||
            typeof entry.content !== "string" ||
            !("status" in entry)
          )
            return [];
          return [{ content: entry.content, status: entry.status }];
        },
      ),
    };
  return undefined;
}

type AcpActivity = NonNullable<ReturnType<typeof acpActivity>>;

function AcpActivityContent({
  activity,
  dismiss,
}: {
  activity: AcpActivity;
  dismiss: () => void;
}) {
  const { t } = useTranslation();
  if (activity?.kind === "notice") {
    const { severity, title, description } = activity;
    return (
      <aside className={styles.activityNotice} data-severity={severity}>
        <small>
          {severity === "error"
            ? t("Error")
            : severity === "warning"
              ? t("Warning")
              : t("Information")}
        </small>
        <strong>{title}</strong>
        <button
          type="button"
          aria-label={t("Dismiss notice")}
          onClick={dismiss}
        >
          ×
        </button>
        {description && <span>{description}</span>}
      </aside>
    );
  }
  if (activity?.kind === "session-message")
    return (
      activity.text && <MessageText text={activity.text} previewHtml={false} />
    );
  if (activity?.kind === "plan")
    return (
      <details open className={styles.acpPlan}>
        <summary>
          {t("Agent plan")}
          {activity.id && (
            <small className={styles.acpPlanId}>{activity.id}</small>
          )}
        </summary>
        {activity.markdown !== undefined ? (
          <MessageText text={activity.markdown} previewHtml={false} />
        ) : (
          <ul>
            {activity.entries.map((entry, index) => {
              const StatusIcon =
                entry.status === "completed"
                  ? CheckCircle
                  : entry.status === "in_progress"
                    ? CircleHalf
                    : Circle;
              const status =
                entry.status === "completed"
                  ? t("Completed")
                  : entry.status === "in_progress"
                    ? t("In progress")
                    : t("Pending");
              return (
                <li key={index} data-status={String(entry.status)}>
                  <span role="img" aria-label={status} title={status}>
                    <StatusIcon aria-hidden="true" />
                  </span>
                  {entry.content}
                </li>
              );
            })}
          </ul>
        )}
      </details>
    );
  return null;
}

function ActivityRow({ row }: { row: Extract<Row, { kind: "activity" }> }) {
  const { t } = useTranslation();
  const [dismissed, setDismissed] = useState(false);
  if (row.environmentStatus) {
    const { name, status } = row.environmentStatus;
    const unavailable = status === "unavailable";
    return (
      <aside
        className={styles.activityNotice}
        data-severity={unavailable ? "warning" : "info"}
        role="status"
      >
        <small>{unavailable ? t("Warning") : t("Information")}</small>
        <strong>
          {unavailable
            ? t("Remote environment {{name}} is unavailable", { name })
            : t("A new session is ready for {{name}}", { name })}
        </strong>
        <span>
          {unavailable
            ? t("Reconnect the device to use this mount in a later run.")
            : t("Earlier commands were not replayed.")}
        </span>
      </aside>
    );
  }
  if (row.acp) {
    if (dismissed) return null;
    const render = (activity: AcpActivity) => (
      <AcpActivityContent
        activity={activity}
        dismiss={() => setDismissed(true)}
      />
    );
    return row.savedAcpValue ? (
      <SavedDisplayContent
        target={row.savedAcpValue.target}
        preview={row.acp}
        select={(value) => acpActivity(row.savedAcpValue?.metadata, value)}
        render={render}
      />
    ) : (
      render(row.acp)
    );
  }
  const title = row.execution
    ? row.execution === "cancelled"
      ? t("Execution cancelled")
      : row.execution === "interrupt"
        ? t("Execution suspended")
        : t("Execution failed")
    : row.childName
      ? t("Subagent - {{name}}", { name: row.childName })
      : (row.name ?? t("Activity"));
  const generated =
    row.childState === "running"
      ? t("Running")
      : row.childState === "suspended"
        ? t("Suspended")
        : row.childState === "completed"
          ? t("Completed")
          : row.execution === "interrupt"
            ? t("A response is needed before execution can continue.")
            : row.execution
              ? t(
                  "Run finished. Open its details to check follow-ups and environment results.",
                )
              : "";
  const body = [
    row.text || generated,
    row.recoveryOutcome &&
      t("Outcome: {{outcome}}.", { outcome: row.recoveryOutcome }),
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <details className={styles.activity}>
      <summary>{title}</summary>
      <pre className={styles.code}>
        {row.omitted ? `${body}\n${t("Content omitted by the server.")}` : body}
      </pre>
    </details>
  );
}

type PendingInteraction = { requestIds: string[]; content: ReactNode };

type Row = {
  publication?: boolean;
  displayId?: string;
  timestamp?: number;
  id: string;
  subagentRunId?: string;
  acpScope?: string;
  anchor?: string;
  position?: number;
  readingAnchor?: string;
  savedItem?: string;
  workId?: string;
  replySlot?: string;
  savedReplyAnchor?: string;
  turnId?: string;
} & (
  | {
      kind: "input";
      parts: InputPart[];
      status?: string;
      uncommitted?: boolean;
      actionsInRecovery?: boolean;
    }
  | {
      kind: "thinking";
      segments: {
        id: string;
        text: string;
        durationMs?: number;
        running?: boolean;
        textTarget?: DisplayContentTarget;
      }[];
    }
  | { kind: "tools"; tools: ToolView[]; nested?: boolean }
  | {
      kind: "acp-session";
      sessionId: string;
      title?: string;
      description?: string;
      state?: string;
      children: Row[];
    }
  | { kind: "origin"; childId: string }
  | { kind: "app"; reference: Schema<"AppReference">; live?: boolean }
  | { kind: "question"; tool?: ToolView; content?: ReactNode }
  | { kind: "question_receipt"; receipt: AsyncQuestionReceipt }
  | { kind: "app_card"; card: Schema<"AppCard">; live?: true }
  | { kind: "inbox"; tool: ToolView }
  | {
      kind: "assistant";
      text: string;
      textTarget?: DisplayContentTarget;
      citations?: readonly Citation[];
      responseGroup?: string;
      truncated?: boolean;
      live?: boolean;
      streaming?: boolean;
    }
  | {
      kind: "context";
      context: "handoff" | "compaction";
      text: string;
      textTarget?: DisplayContentTarget;
      valueTarget?: DisplayContentTarget;
      state?: ContextState;
      diagnostics?: string[];
    }
  | {
      kind: "notifications";
      notices: {
        id: string;
        source: string;
        text: string;
        executionIds?: unknown;
      }[];
    }
  | { kind: "failure"; text: string }
  | {
      kind: "activity";
      acp?: AcpActivity;
      savedAcpValue?: {
        target: DisplayContentTarget;
        metadata: DisplayPart["metadata"];
      };
      name?: string;
      text: string;
      omitted?: boolean;
      execution?: ExecutionOutcome;
      recoveryOutcome?: string;
      environmentStatus?: DisplayBlock["environmentStatus"];
      childName?: string;
      childState?: ChildState;
    }
);

type AssistantRow = Extract<Row, { kind: "assistant" }>;

function mergeAssistantRows(rows: Row[]): Row[] {
  const result: Row[] = [];
  for (let index = 0; index < rows.length;) {
    const first = rows[index++]!;
    if (first.kind !== "assistant") {
      result.push(first);
      continue;
    }
    const group = [first];
    while (index < rows.length) {
      const next = rows[index];
      if (
        next?.kind !== "assistant" ||
        first.subagentRunId !== next.subagentRunId ||
        first.acpScope !== next.acpScope ||
        !(first.position != null
          ? first.position === next.position
          : first.responseGroup != null &&
            first.responseGroup === next.responseGroup)
      )
        break;
      group.push(next);
      index++;
    }
    if (
      group.length === 1 ||
      group.some((row) => row.textTarget) ||
      !group.some((row) => row.citations?.length)
    ) {
      result.push(...group);
      continue;
    }
    result.push({
      ...first,
      ...mergeCitedSegments(group),
      streaming: group.some((row) => row.streaming),
      truncated: group.some((row) => row.truncated),
    });
  }
  return result;
}

function copyTextAvailable(rows: readonly AssistantRow[]) {
  return rows.some(
    (row) =>
      (row.subagentRunId || row.acpScope
        ? row.text
        : stripControlMarkers(row.text).text
      ).trim() || row.textTarget,
  );
}

function replyCopy(rows: readonly AssistantRow[], unavailable: string) {
  return formatCitedCopyText(
    mergeCitedSegments(
      rows
        .map((row) => {
          if (row.subagentRunId || row.acpScope) return row;
          const parsed = stripControlMarkersWithRanges(row.text);
          return {
            ...row,
            text: parsed.text,
            citations: remapCitations(
              row.citations,
              parsed.removedRanges,
              [...parsed.text].length,
            ),
          };
        })
        .filter((row) => row.text),
      "\n\n",
    ),
    unavailable,
  );
}

function GoalMarkerBadge({ marker }: { marker: GoalMarkerKind }) {
  const { t } = useTranslation();
  const verified = marker === "complete";
  const Icon = verified ? Check : WarningCircle;
  return (
    <div className={styles.goalMarkerRow}>
      <span
        className={styles.goalMarker}
        data-tone={verified ? "success" : "warning"}
        role="status"
      >
        <Icon aria-hidden="true" size={14} weight="bold" />
        {verified ? t("Goal verified") : t("Goal blocked")}
      </span>
    </div>
  );
}

function AssistantMessageBody({
  text,
  citations,
  streaming = false,
  previewHtml = false,
}: {
  text: string;
  citations?: readonly Citation[];
  streaming?: boolean;
  previewHtml?: boolean;
}) {
  const parsed = useMemo(
    () => stripControlMarkersWithRanges(text, { streaming }),
    [text, streaming],
  );
  const adjustedCitations = useMemo(
    () =>
      remapCitations(citations, parsed.removedRanges, [...parsed.text].length),
    [citations, parsed.removedRanges, parsed.text],
  );
  return (
    <>
      {parsed.text && (
        <MessageText
          text={parsed.text}
          citations={adjustedCitations}
          streaming={streaming}
          previewHtml={previewHtml}
        />
      )}
      {parsed.goalMarker && <GoalMarkerBadge marker={parsed.goalMarker} />}
    </>
  );
}

function ReplyCopy({
  rows,
  ...props
}: { rows: readonly AssistantRow[] } & Pick<
  ComponentProps<typeof CopyMessage>,
  "action" | "timestamp"
>) {
  const { t } = useTranslation();
  const load = useDisplayTextLoader();
  const unavailable = `[${t("Source unavailable")}]`;
  return (
    <CopyMessage
      {...props}
      text={replyCopy(rows, unavailable)}
      loadText={
        rows.some((row) => row.textTarget)
          ? async () =>
              replyCopy(
                await Promise.all(
                  rows.map(async (row) =>
                    row.textTarget
                      ? { ...row, text: await load(row.textTarget) }
                      : row,
                  ),
                ),
                unavailable,
              )
          : undefined
      }
      unavailableMessage={t("Could not load the full message.")}
      truncated={rows.some((row) => row.truncated && !row.textTarget)}
    />
  );
}

function timestampMilliseconds(value: DisplayBlock["timestamp"]) {
  return typeof value === "string" ? Date.parse(value) : value;
}

function appendInput(
  rows: Row[],
  part: InputPart,
  fallback: string,
  identity?: string,
) {
  const id = `input:${identity ?? inputSource(part) ?? fallback}`;
  const previous = rows.at(-1);
  if (previous?.kind === "input" && previous.id === id)
    previous.parts.push(part);
  else rows.push({ id, kind: "input", parts: [part] });
}

// Include the actual entry content so history replacement cannot reuse an unrelated
// row merely because it occupies the same numeric position.
function contentIdentity(target?: DisplayContentTarget) {
  return target && [target.item, target.ordinal, target.field, target.ref.id];
}

export function savedEntryIdentity(entry: Schema<"TranscriptEntry">) {
  return JSON.stringify([
    entry.position,
    entry.timestamp,
    entry.message_kind,
    entry.parts.map((value: DisplayPart) => {
      const { textTarget, valueTarget, contentTargets, ...part } = value;
      return [
        part,
        contentIdentity(textTarget),
        contentIdentity(valueTarget),
        contentTargets?.map(contentIdentity),
      ];
    }),
    entry.failures,
  ]);
}

// Keep the saved position and identity while showing the post-checkpoint payload.
function refreshAppCards(saved: Row[], live: Row[]): Row[] {
  const updates = new Map(
    live.flatMap((row) =>
      row.kind === "app_card" && row.live ? [[row.id, row.card] as const] : [],
    ),
  );
  if (!updates.size) return saved;
  return saved.map((row) => {
    const card = row.kind === "app_card" ? updates.get(row.id) : undefined;
    return row.kind === "app_card" && card ? { ...row, card, live: true } : row;
  });
}

function savedRows(
  entries: Schema<"TranscriptEntry">[],
  groups: Map<Schema<"TranscriptPart">, ToolView[] | null>,
  continuation?: string | null,
  currentFailureRunId?: string | null,
  threadId?: string,
): Row[] {
  const rows: Row[] = [];
  const seenReceipts = new Set<string>();
  const appCardIndices = new Map<string, number>();
  const quietParts = quietCompletionParts(entries);
  for (const entry of entries) {
    const identity = savedEntryIdentity(entry);
    const botInput =
      threadId === BOT_THREAD_ID
        ? entry.parts.map((part) => botInputId(part.metadata)).find(Boolean)
        : undefined;
    const start = rows.length;
    const workId = entry.parts[0]?.metadata?.["a13n.work_id"];
    const displayId = entry.parts[0]?.display_id;
    entry.parts.forEach((value, index) => {
      const part: DisplayPart = value;
      const partStart = rows.length;
      const acpScope = part.metadata?.["a13n.acp.scope"];
      const acpRole =
        typeof acpScope === "string"
          ? part.metadata?.["a13n.acp.role"]
          : undefined;
      if (part.kind === "app_card") {
        const card = part.app_card;
        if (card) {
          const previous = appCardIndices.get(card.id);
          if (previous === undefined) {
            appCardIndices.set(card.id, rows.length);
            rows.push({ id: `app-card:${card.id}`, kind: "app_card", card });
          } else {
            const existing = rows[previous];
            if (existing?.kind === "app_card")
              rows[previous] = { ...existing, card };
          }
        }
        return;
      }
      const receipts = asyncQuestionReceipts(part.metadata);
      if (receipts.length) {
        for (const receipt of receipts) {
          const receiptId = `question-receipt:${receipt.execution_id}`;
          if (seenReceipts.has(receiptId)) continue;
          seenReceipts.add(receiptId);
          rows.push({
            id: receiptId,
            kind: "question_receipt",
            receipt,
          });
        }
        return;
      }
      if (
        part.metadata?.display === false ||
        part.kind === "system" ||
        quietParts.has(part)
      )
        return;
      // Sibling parts can grow at later checkpoints without replacing this part.
      const id = `saved:${savedEntryIdentity({ ...entry, parts: [part] })}:${index}`;
      const context = part.metadata?.["a13n.context"];
      if (context === "handoff" || context === "compaction") {
        const operation = part.metadata?.operation_id;
        const rawState = part.metadata?.["a13n.context.state"];
        const state: ContextState | undefined =
          rawState === "summary-ready" ||
          rawState === "prepared" ||
          rawState === "completed" ||
          rawState === "failed" ||
          rawState === "cancelled" ||
          rawState === "in-progress"
            ? rawState
            : undefined;
        const rawDiagnostics = part.metadata?.["a13n.context.diagnostics"];
        const diagnostics = Array.isArray(rawDiagnostics)
          ? rawDiagnostics.filter(
              (item): item is string => typeof item === "string" && !!item,
            )
          : undefined;
        rows.push({
          id: typeof operation === "string" ? `context:${operation}` : id,
          kind: "context",
          context,
          text: part.text ?? "",
          textTarget: part.textTarget,
          valueTarget: part.valueTarget,
          state,
          diagnostics: diagnostics?.length ? diagnostics : undefined,
        });
      } else if (systemNotice(part.metadata)) {
        splitExecutionNotices(
          part.text ?? JSON.stringify(part.value, null, 2),
        ).forEach((text, index) => {
          rows.push({
            id: `${id}:${index}`,
            kind: "notifications",
            notices: [
              {
                id: `${id}:${index}`,
                source: systemNotice(part.metadata)!,
                executionIds: part.metadata?.execution_ids,
                text,
              },
            ],
          });
        });
      } else if (part.kind === "user" || part.kind === "media") {
        appendInput(
          rows,
          part,
          identity,
          botInput ? `bot:${botInput}` : undefined,
        );
      } else if (groups.has(part)) {
        const tools = groups.get(part);
        if (tools)
          rows.push({ id: `tools:${tools[0].id}`, kind: "tools", tools });
      } else if (part.kind === "assistant" || acpRole === "assistant") {
        const text = part.text ?? "";
        if (!acpScope && !part.textTarget && text) {
          const parsed = stripControlMarkers(text);
          if (!parsed.text && !parsed.goalMarker) return;
        }
        rows.push({
          id,
          kind: "assistant",
          displayId: part.display_id ?? undefined,
          text,
          citations: readCitations(part.citations),
          truncated: part.text_truncated,
          textTarget: part.textTarget,
        });
      } else if (part.kind === "thinking" || acpRole === "thinking") {
        rows.push({
          id,
          kind: "thinking",
          segments: [
            {
              id,
              text: part.text ?? "",
              durationMs: part.duration_ms ?? undefined,
              textTarget: part.textTarget,
            },
          ],
        });
      } else
        rows.push({
          id,
          kind: "activity",
          name:
            part.metadata?.["a13n.acp.observation"] === "a13n.acp.plan"
              ? "Agent plan"
              : part.kind,
          acp: acpActivity(part.metadata, part.value, part.text),
          savedAcpValue: part.valueTarget && {
            target: part.valueTarget,
            metadata: part.metadata,
          },
          environmentStatus:
            part.metadata?.["a13n.environment.status"] === true
              ? environmentStatus(part.value)
              : undefined,
          text: part.text ?? JSON.stringify(part.value, null, 2),
          omitted: part.value_omitted ?? undefined,
        });
      for (const reference of part.mcp_apps ?? []) {
        rows.push({ id: reference.app_id, kind: "app", reference });
      }
      if (typeof acpScope === "string")
        for (let index = partStart; index < rows.length; index++)
          rows[index].acpScope = acpScope;
    });
    for (const failure of entry.failures ?? []) {
      if (currentFailureRunId && failure.run_id === currentFailureRunId)
        continue;
      rows.push({
        id: `failure:${failure.id}`,
        kind: "failure",
        text: failure.message,
      });
    }
    for (let index = start; index < rows.length; index++) {
      rows[index].timestamp = timestampMilliseconds(
        entry.timestamp ?? undefined,
      );
      rows[index].position = entry.position;
      rows[index].savedItem = displayId ?? entry.failures?.[0]?.id;
      rows[index].readingAnchor =
        `saved:${displayId ?? entry.position}:${index - start}`;
      if (typeof workId === "string") rows[index].workId = workId;
    }
    if (rows.length > start && continuation)
      rows[start].anchor = `entry:${continuation}:${entry.position}`;
  }
  return mergeAssistantRows(rows);
}

function liveRows(
  blocks: DisplayBlock[],
  running = false,
  threadId?: string,
): Row[] {
  const rows: Row[] = [];
  const seenReceipts = new Set<string>();
  let previousChild: string | undefined;
  let workAnchor: string | undefined;
  const botInputs = new Map(
    blocks.flatMap((block) => {
      const id =
        threadId === BOT_THREAD_ID ? botInputId(block.metadata) : undefined;
      return id && block.inputGroup ? [[block.inputGroup, id] as const] : [];
    }),
  );
  for (const block of blocks) {
    if (block.kind === "app_card" && block.card) {
      rows.push({
        id: `app-card:${block.card.id}`,
        kind: "app_card",
        card: block.card,
        live: true,
      });
      continue;
    }
    if (block.kind === "question_receipt" && !block.subagentRunId) {
      for (const receipt of asyncQuestionReceipts(block.metadata)) {
        const receiptId = `question-receipt:${receipt.execution_id}`;
        if (seenReceipts.has(receiptId)) continue;
        seenReceipts.add(receiptId);
        rows.push({
          id: receiptId,
          kind: "question_receipt",
          receipt,
          timestamp: timestampMilliseconds(block.timestamp),
        });
      }
      continue;
    }
    if (
      block.diagnostic ||
      block.kind === "task" ||
      block.metadata?.display === false ||
      (block.kind === "tool" &&
        !block.subagentRunId &&
        !block.acpSessionId &&
        isQuietCompletionTool(block.name, block.acp, block.text, {
          acpPeer: block.acpPeerTool,
        }))
    )
      continue;
    const firstRow = rows.length;
    if (
      !block.acpSessionId &&
      block.subagentRunId &&
      block.subagentRunId !== previousChild
    ) {
      rows.push({
        id: `${block.id}:origin`,
        kind: "origin",
        childId: block.subagentRunId,
      });
    }
    previousChild = block.subagentRunId;
    if (block.context) {
      rows.push({
        id: block.id,
        kind: "context",
        context: block.context,
        text: block.result ?? "",
        state: block.contextState,
        diagnostics: block.contextDiagnostics,
      });
    } else if (systemNotice(block.metadata)) {
      splitExecutionNotices(block.text).forEach((text, index) => {
        rows.push({
          id: `${block.id}:${index}`,
          kind: "notifications",
          notices: [
            {
              id: `${block.id}:${index}`,
              source: systemNotice(block.metadata)!,
              executionIds: block.metadata?.execution_ids,
              text,
            },
          ],
        });
      });
    } else if (block.kind === "user" || block.kind === "media") {
      const turn = block.id.includes(":input:")
        ? block.id.slice(0, block.id.lastIndexOf(":"))
        : block.id;
      appendInput(
        rows,
        block,
        block.inputGroup ?? (block.inputSource === "user" ? block.id : turn),
        botInputs.has(block.inputGroup ?? "")
          ? `bot:${botInputs.get(block.inputGroup!)}`
          : undefined,
      );
      if (block.inputSource === "user" && !block.subagentRunId)
        rows.at(-1)!.turnId = block.inputGroup ?? block.id;
    } else if (block.kind === "tool") {
      rows.push({
        id: block.id,
        kind: "tools",
        tools: [
          {
            ...block,
            subagentRunId: block.acpSessionId ? undefined : block.subagentRunId,
            live: running,
            name: block.name || "Tool",
            input: block.text || undefined,
            inputComplete: block.done,
          },
        ],
      });
    } else if (block.kind === "thinking") {
      rows.push({
        id: block.id,
        kind: "thinking",
        segments: [
          {
            id: block.id,
            text: block.text,
            durationMs: block.durationMs,
            running: running && !block.done,
          },
        ],
      });
    } else if (block.kind === "assistant") {
      if (!block.acpSessionId && !block.subagentRunId && block.text) {
        const parsed = stripControlMarkers(block.text, {
          streaming: running && !block.done,
        });
        if (!parsed.text && !parsed.goalMarker) continue;
      }
      rows.push({
        id: block.id,
        kind: "assistant",
        displayId: block.id,
        text: block.text,
        citations: block.citations,
        responseGroup: block.responseGroup,
        live: true,
        streaming: running && !block.done,
      });
    } else
      rows.push({
        id: block.id,
        kind: "activity",
        name: block.name || undefined,
        acp: acpActivity(block.metadata, block.value),
        text: [block.text, block.result].filter(Boolean).join("\n"),
        execution: block.execution,
        recoveryOutcome: block.recoveryOutcome,
        environmentStatus: block.environmentStatus,
        childName: block.childName,
        childState: block.childState,
      });
    for (const reference of block.apps ?? []) {
      rows.push({ id: reference.app_id, kind: "app", reference, live: true });
    }
    for (let index = firstRow; index < rows.length; index++) {
      rows[index].subagentRunId = block.subagentRunId;
      rows[index].acpScope = block.acpSessionId;
      rows[index].timestamp = timestampMilliseconds(block.timestamp);
      rows[index].workId = workAnchor;
    }
    if (
      !block.subagentRunId &&
      !block.acpSessionId &&
      (((block.kind === "user" || block.kind === "assistant") && block.text) ||
        block.kind === "media")
    ) {
      workAnchor = block.id;
    }
  }
  return mergeAssistantRows(rows);
}

function questionKey(tool: ToolView) {
  const scope = tool.subagentRunId ? `child:${tool.subagentRunId}:` : "";
  return `question:${scope}${tool.provider ?? "function"}:${tool.toolCallId}`;
}

// Resume runs can contain result-only blocks. Correlate within the native Turn,
// by call identity, and keep the interaction at the original call's position.
function questionRows(rows: Row[], pending?: PendingInteraction): Row[] {
  const questions = new Map<string, Extract<Row, { kind: "question" }>>();
  const projected: Row[] = [];
  for (const row of rows) {
    if (row.kind !== "tools") {
      projected.push(row);
      continue;
    }
    if (
      !row.tools.some(
        (tool) =>
          tool.name === "ask_user_question" ||
          isInboxPost(tool) ||
          (tool.toolCallId && questions.has(questionKey(tool))),
      )
    ) {
      projected.push(row);
      continue;
    }
    for (const tool of row.tools) {
      const key = tool.toolCallId ? questionKey(tool) : undefined;
      const previous = key ? questions.get(key) : undefined;
      if (previous) {
        // A duplicate call/partial frame must not erase an observed result.
        if (tool.result !== undefined || tool.resultOmitted || tool.outcome)
          previous.tool = {
            ...previous.tool!,
            ...tool,
            id: previous.tool!.id,
            name: previous.tool!.name,
            input: tool.input || previous.tool!.input,
          };
      } else if (
        tool.name === "ask_user_question" &&
        (!tool.provider || tool.provider === "function")
      ) {
        const question: Extract<Row, { kind: "question" }> = {
          ...row,
          id: key ?? row.id,
          kind: "question",
          tool,
        };
        projected.push(question);
        if (key) questions.set(key, question);
      } else if (isInboxPost(tool))
        // Inbox posts stay visible where the agent sent them; Inbox jumps land here.
        projected.push({ ...row, id: `inbox:${tool.id}`, kind: "inbox", tool });
      else projected.push({ ...row, id: `tools:${tool.id}`, tools: [tool] });
    }
  }
  if (!pending) return projected;
  const matching = projected.filter(
    (row) =>
      row.kind === "question" &&
      !row.subagentRunId &&
      row.tool?.toolCallId &&
      pending.requestIds.includes(row.tool.toolCallId),
  );
  const anchor = matching[0];
  if (anchor?.kind === "question") anchor.content = pending.content;
  else
    projected.push({
      id: pending.requestIds.length
        ? `question:function:${pending.requestIds[0]}`
        : "pending-decisions",
      kind: "question",
      content: pending.content,
    });
  // Mixed batches keep one form and one atomic submission. Other pending
  // questions already appear inside that form; completed receipts remain distinct.
  return projected.filter((row) => row === anchor || !matching.includes(row));
}

// Group only adjacent visible items. Separate Markdown documents remain separate:
// an unfinished fence in one reasoning part cannot consume the next part.
function groupAcpRows(rows: Row[]): Row[] {
  type Session = Extract<Row, { kind: "acp-session" }>;
  const cards = new Map<string, Session>();
  const rootTools = new Set(
    rows.flatMap((row) =>
      !row.acpScope && row.kind === "tools"
        ? row.tools.map((tool) => tool.toolCallId)
        : [],
    ),
  );
  const output: Row[] = [];
  const parents = new Map<string, string>();
  for (const row of rows)
    if (
      row.kind === "activity" &&
      row.acp?.kind === "session" &&
      row.acpScope &&
      row.acpScope !== row.acp.id &&
      !parents.has(row.acp.id)
    )
      parents.set(row.acp.id, row.acpScope);
  const card = (id: string, row: Row, parent = parents.get(id)): Session => {
    let entry = cards.get(id);
    if (!entry) {
      entry = {
        id: `acp-session:${id}`,
        kind: "acp-session",
        sessionId: id,
        position: row.position,
        children: [],
      };
      cards.set(id, entry);
      const seen = new Set([id]);
      let ancestor = parent;
      while (ancestor && !seen.has(ancestor)) {
        seen.add(ancestor);
        ancestor = parents.get(ancestor);
      }
      (parent && !ancestor ? card(parent, row).children : output).push(entry);
    }
    return entry;
  };
  for (const row of rows) {
    if (row.kind === "activity" && row.acp?.kind === "session") {
      const entry = card(row.acp.id, row, row.acpScope);
      Object.assign(entry, {
        title: row.acp.title,
        description: row.acp.description,
        state: row.acp.state,
      });
      continue;
    }
    const target = row.acpScope ? card(row.acpScope, row).children : output;
    if (row.kind === "tools") {
      const nested =
        !row.acpScope &&
        row.tools.some(
          (tool) =>
            typeof tool.acp?.parentToolUseId === "string" &&
            rootTools.has(tool.acp.parentToolUseId),
        );
      target.push(nested ? { ...row, nested: true } : row);
      for (const tool of row.tools)
        for (const item of acpContent(tool.acp))
          if (item.type === "session" && typeof item.sessionId === "string")
            card(item.sessionId, row, row.acpScope);
    } else target.push(row);
  }
  return output;
}

function groupRows(rows: Row[]) {
  const grouped: Row[] = [];
  for (const row of rows) {
    const last = grouped.at(-1);
    const previous =
      last?.subagentRunId === row.subagentRunId ? last : undefined;
    if (row.kind === "notifications" && previous?.kind === "notifications") {
      grouped[grouped.length - 1] = {
        ...previous,
        notices: [...previous.notices, ...row.notices],
      };
    } else if (row.kind === "thinking" && previous?.kind === "thinking") {
      grouped[grouped.length - 1] = {
        ...previous,
        segments: [...previous.segments, ...row.segments],
      };
    } else if (
      row.kind === "tools" &&
      previous?.kind === "tools" &&
      previous.nested === row.nested &&
      previous.tools.length + row.tools.length <= MAX_ACTIVITY_TOOLS &&
      activityKind(row.tools[0]) &&
      activityKind(row.tools[0]) === activityKind(previous.tools[0])
    ) {
      grouped[grouped.length - 1] = {
        ...previous,
        tools: [...previous.tools, ...row.tools],
      };
    } else grouped.push(row);
  }
  return grouped;
}

function ThinkingBody({
  segments,
  followTail,
  className,
  autoLoad,
}: {
  segments: {
    id: string;
    text: string;
    durationMs?: number;
    running?: boolean;
    textTarget?: DisplayContentTarget;
  }[];
  followTail: boolean;
  autoLoad?: boolean;
  className: string;
}) {
  const { t } = useTranslation();
  const viewportRef = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const prevFollowTail = useRef(followTail);
  const textSignature = segments.map((segment) => segment.text).join("\n");

  useLayoutEffect(() => {
    if (followTail && !prevFollowTail.current) {
      follow.current = true;
    }
    prevFollowTail.current = followTail;
  }, [followTail]);

  useLayoutEffect(() => {
    const viewport = viewportRef.current;
    if (!followTail || !viewport || !follow.current) return;
    viewport.scrollTop = viewport.scrollHeight;
  }, [followTail, textSignature]);

  useEffect(() => {
    const viewport = viewportRef.current;
    if (!followTail || !viewport || typeof ResizeObserver === "undefined")
      return;
    const observer = new ResizeObserver(() => {
      if (follow.current) viewport.scrollTop = viewport.scrollHeight;
    });
    observer.observe(viewport);
    if (viewport.firstElementChild)
      observer.observe(viewport.firstElementChild);
    return () => observer.disconnect();
  }, [followTail]);

  useEffect(() => {
    const viewport = viewportRef.current;
    if (!viewport) return;
    const onWheel = (event: WheelEvent) => {
      if (event.deltaY < 0) follow.current = false;
    };
    const onPause = () => {
      follow.current = false;
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.key === "ArrowUp" ||
        event.key === "PageUp" ||
        event.key === "Home"
      )
        follow.current = false;
    };
    const onScroll = () => {
      follow.current =
        viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight <= 4;
    };
    viewport.addEventListener("wheel", onWheel, { passive: true });
    viewport.addEventListener("touchstart", onPause, { passive: true });
    viewport.addEventListener("pointerdown", onPause);
    viewport.addEventListener("keydown", onKeyDown);
    viewport.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      viewport.removeEventListener("wheel", onWheel);
      viewport.removeEventListener("touchstart", onPause);
      viewport.removeEventListener("pointerdown", onPause);
      viewport.removeEventListener("keydown", onKeyDown);
      viewport.removeEventListener("scroll", onScroll);
    };
  }, []);

  return (
    <ScrollArea
      autoHeight
      scrollbarGutter
      overscrollContain
      viewportRef={viewportRef}
      className={className}
      viewportProps={{
        role: "region",
        "aria-label": t("Thought content"),
        tabIndex: 0,
      }}
    >
      {segments.map((segment) =>
        segment.textTarget && autoLoad !== undefined ? (
          <SavedDisplayText
            key={segment.id}
            target={segment.textTarget}
            preview={segment.text}
            autoLoad={autoLoad}
            render={(text) => <MessageText text={text} />}
          />
        ) : (
          <MessageText key={segment.id} text={segment.text} />
        ),
      )}
    </ScrollArea>
  );
}

function Reasoning({
  segments,
  activeSegment = false,
  hasFollowingRow = false,
}: {
  segments: {
    id: string;
    text: string;
    durationMs?: number;
    running?: boolean;
    textTarget?: DisplayContentTarget;
  }[];
  activeSegment?: boolean;
  hasFollowingRow?: boolean;
}) {
  const { t } = useTranslation();
  const logOpen = useContext(ExecutionDetailsOpen);
  const hasText = segments.some(
    (segment) => segment.textTarget || segment.text.trim().length > 0,
  );
  const running = segments.some((part) => part.running) && !hasFollowingRow;
  const duration = executionTime(
    segments.every((segment) => segment.durationMs != null)
      ? segments.reduce((total, segment) => total + segment.durationMs!, 0)
      : undefined,
  );
  const autoOpen = activeSegment && !hasFollowingRow && hasText;
  const [userOverride, setUserOverride] = useState<boolean | null>(null);
  const effectiveOpen = userOverride ?? autoOpen;

  return (
    <details
      className={styles.reasoning}
      open={effectiveOpen}
      onToggle={(event) => {
        const next = event.currentTarget.open;
        if (next === effectiveOpen) return;
        setUserOverride(next);
      }}
    >
      <summary>
        <Sparkle className={styles.stepIcon} aria-hidden="true" />
        {running ? (
          <ActiveLabel running>
            {t("Thinking", { context: "active" })}
          </ActiveLabel>
        ) : (
          t("Thought")
        )}
        {duration && (
          <span className={styles.executionDuration}>
            {duration === "<1s"
              ? duration
              : t("for {{duration}}", { duration })}
          </span>
        )}
        <CaretRight aria-hidden="true" className={styles.logCaret} />
      </summary>
      <ThinkingBody
        segments={segments}
        autoLoad={logOpen && effectiveOpen}
        followTail={autoOpen && effectiveOpen}
        className={`${styles.reasoningBody} ${styles.innerReader}`}
      />
    </details>
  );
}

function AcpSessionDetails({
  row,
  children,
}: {
  row: Extract<Row, { kind: "acp-session" }>;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const parentOpen = useContext(ExecutionDetailsOpen);
  const [open, setOpen] = useState(false);
  return (
    <details
      className={styles.acpSession}
      data-acp-session-id={row.sessionId}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        {row.title || t("Peer session")}
        {row.state && <small>{row.state}</small>}
      </summary>
      {row.description && <p>{row.description}</p>}
      <ExecutionDetailsOpen value={parentOpen && open}>
        {children}
      </ExecutionDetailsOpen>
    </details>
  );
}

function Rows({
  rows,
  sectionId,
  threadId,
  continuation = false,
  output = [],
  turn,
  messageActions = false,
  activeSegment = false,
  hasFollowingSegment = false,
}: {
  rows: Row[];
  sectionId?: string;
  threadId?: string;
  continuation?: boolean;
  turn?: Schema<"TranscriptTurn">;
  messageActions?: boolean;
  output?: Extract<Row, { kind: "assistant" }>[];
  activeSegment?: boolean;
  hasFollowingSegment?: boolean;
}) {
  const { t } = useTranslation();
  const guest = useGuestAccess();
  const logOpen = useContext(ExecutionDetailsOpen);
  const actions = useContext(MessageBranches);
  const key =
    turn?.turn_id.startsWith("entry:") && turn.timestamp != null
      ? `${turn.turn_id}@${turn.timestamp}`
      : turn?.turn_id;
  const point = key && actions?.points?.[key];
  const notificationTitle = useNoticeLabel();
  return groupRows(
    guest
      ? rows.filter(
          (row) => row.kind !== "app_card" && row.kind !== "question_receipt",
        )
      : rows,
  ).map((row, index, all) => (
    <div
      key={row.id}
      data-presence-anchor={row.anchor}
      data-reading-anchor={
        row.kind === "input" ? row.id : (row.readingAnchor ?? row.id)
      }
      data-reading-item={row.savedItem}
      data-reading-ordinal={row.position}
      data-message-id={row.kind === "input" ? row.id : undefined}
      data-turn-input={
        row.kind === "input" &&
        sectionId !== undefined &&
        (turn
          ? row.position === turn.input_position ||
            row.id === `input:${turn.turn_id}`
          : row.position === undefined && row.id === `input:${sectionId}`)
          ? ""
          : undefined
      }
      data-subagent-run-id={row.acpScope ? undefined : row.subagentRunId}
      className={
        row.kind === "tools" && row.nested ? styles.acpNestedTool : undefined
      }
    >
      {row.kind === "input" ? (
        <InputContent
          actionsInRecovery={row.actionsInRecovery}
          branchKey={
            messageActions && !row.subagentRunId && !row.uncommitted
              ? row.position === undefined
                ? (row.parts.map(inputSource).find(Boolean) ?? row.turnId)
                : row.position === turn?.input_position
                  ? actions?.points?.[key ?? ""]?.edit
                    ? key
                    : (row.parts.map(inputSource).find(Boolean) ?? key)
                  : undefined
              : undefined
          }
          threadId={threadId}
          parts={row.parts}
          timestamp={row.timestamp}
          status={row.status}
          renderText={(text) => <MessageText text={text} />}
          inputPosition={row.position}
        />
      ) : row.kind === "failure" ? (
        <FailureNotice message={row.text} />
      ) : row.kind === "origin" ? (
        <div className={styles.assistantMessage}>
          <header>
            {t("Subagent output")} <small>{row.childId}</small>
          </header>
        </div>
      ) : row.kind === "thinking" ? (
        <Reasoning
          segments={row.segments}
          activeSegment={activeSegment}
          hasFollowingRow={index < all.length - 1 || hasFollowingSegment}
        />
      ) : row.kind === "question" ? (
        (row.content ?? (row.tool && <QuestionInteraction tool={row.tool} />))
      ) : row.kind === "app_card" ? (
        <AppCardSlot card={row.card} />
      ) : row.kind === "question_receipt" ? (
        <AsyncQuestionReceiptCard receipt={row.receipt} />
      ) : row.kind === "inbox" ? (
        <InboxPost tool={row.tool} />
      ) : row.kind === "app" ? (
        <AppCard reference={row.reference} live={row.live} />
      ) : row.kind === "tools" ? (
        <ToolActivity tools={row.tools} />
      ) : row.kind === "acp-session" ? (
        <AcpSessionDetails row={row}>
          <Rows rows={row.children} />
        </AcpSessionDetails>
      ) : row.kind === "assistant" && row.acpScope ? (
        row.textTarget ? (
          <SavedDisplayText
            target={row.textTarget}
            preview={row.text}
            autoLoad={logOpen}
            render={(text) => (
              <MessageText
                text={text}
                citations={row.citations}
                previewHtml={false}
              />
            )}
          />
        ) : (
          <MessageText
            text={row.text}
            citations={row.citations}
            previewHtml={false}
          />
        )
      ) : row.kind === "assistant" ? (
        <section className={styles.assistantMessage}>
          <AnnotatedReply
            source={
              row.savedReplyAnchor ??
              row.replySlot ??
              row.readingAnchor ??
              row.id
            }
            slot={row.replySlot}
          >
            {row.textTarget ? (
              <SavedDisplayText
                target={row.textTarget}
                preview={row.text}
                autoLoad={logOpen}
                render={(text, complete) =>
                  row.subagentRunId ? (
                    <MessageText
                      text={text}
                      citations={row.citations}
                      previewHtml={complete}
                    />
                  ) : (
                    <AssistantMessageBody
                      text={text}
                      citations={row.citations}
                      previewHtml={complete}
                    />
                  )
                }
              />
            ) : row.subagentRunId ? (
              <MessageText
                text={row.text}
                citations={row.citations}
                streaming={row.streaming && !row.truncated}
                previewHtml={!row.streaming && !row.truncated}
              />
            ) : (
              <AssistantMessageBody
                text={row.text}
                citations={row.citations}
                streaming={row.streaming && !row.truncated}
                previewHtml={!row.streaming && !row.truncated}
              />
            )}
          </AnnotatedReply>
          {row.truncated && !row.textTarget && (
            <small>{t("Saved preview truncated by the server.")}</small>
          )}
          {row === output.at(-1) && copyTextAvailable(output) && (
            <ReplyCopy
              rows={output}
              action={
                messageActions &&
                actions &&
                !row.subagentRunId && (
                  <MessageActionButton
                    kind="branch"
                    disabled={
                      !point || !point.branch || actions.pending || !!row.live
                    }
                    onClick={() => {
                      if (key) void actions.create(key);
                    }}
                  />
                )
              }
              timestamp={
                turn?.final_position != null ? row.timestamp : undefined
              }
            />
          )}
        </section>
      ) : row.kind === "context" ? (
        <ContextActivity
          context={row.context}
          text={row.text}
          state={row.state}
          diagnostics={row.diagnostics}
          target={row.valueTarget ?? row.textTarget}
        />
      ) : row.kind === "notifications" ? (
        (() => {
          const single = row.notices.length === 1;
          const firstKind = executionHeaders(row.notices[0].text)[0]?.kind;
          const mixed =
            !single &&
            row.notices.some(
              (notice) =>
                executionHeaders(notice.text)[0]?.kind !== firstKind ||
                (!firstKind && notice.source !== row.notices[0].source),
            );
          return (
            <details className={styles.activity}>
              <summary className={styles.noticeSummary}>
                {notificationTitle(
                  row.notices[0].text,
                  row.notices[0].source,
                  row.notices.length,
                  mixed,
                )}
                {single && (
                  <ExecutionNoticeLinks
                    text={row.notices[0].text}
                    executionIds={
                      row.notices[0].source === "async_subagent"
                        ? row.notices[0].executionIds
                        : undefined
                    }
                  />
                )}
                <CaretRight aria-hidden="true" className={styles.logCaret} />
              </summary>
              <div className={styles.noticeList}>
                {row.notices.map((notice) => (
                  <div key={notice.id} className={styles.noticeItem}>
                    {!single && (
                      <div className={styles.noticeItemHeader}>
                        <span className={styles.noticeItemKind}>
                          {notificationTitle(notice.text, notice.source)}
                        </span>
                        <ExecutionNoticeLinks
                          text={notice.text}
                          executionIds={
                            notice.source === "async_subagent"
                              ? notice.executionIds
                              : undefined
                          }
                        />
                      </div>
                    )}
                    <pre className={styles.code}>{notice.text}</pre>
                  </div>
                ))}
              </div>
            </details>
          );
        })()
      ) : (
        <ActivityRow row={row} />
      )}
    </div>
  ));
}

export const SavedEntry = memo(function SavedEntry({
  entry,
  threadId,
  toolGroups,
  continuation = false,
}: {
  continuation?: boolean;
  toolGroups?: Map<Schema<"TranscriptPart">, ToolView[] | null>;
  entry: Schema<"TranscriptEntry">;
  threadId?: string;
}) {
  const currentFailureRunId = useContext(CurrentFailureRun);
  const { t } = useTranslation();
  const guest = useGuestAccess();
  const visibleEntry =
    guest && entry.parts.some(({ kind }) => kind === "app_card")
      ? {
          ...entry,
          parts: entry.parts.filter(({ kind }) => kind !== "app_card"),
        }
      : entry;
  return (
    <article
      className={styles.entry}
      data-position={entry.position}
      data-acp-display-scope
    >
      <Rows
        rows={groupAcpRows(
          savedRows(
            [visibleEntry],
            toolGroups ?? savedToolGroups([visibleEntry]),
            undefined,
            currentFailureRunId,
            threadId,
          ),
        )}
        threadId={threadId}
        continuation={continuation}
      />
      <DebugData
        label={t("Transcript entry {{position}}", { position: entry.position })}
        value={visibleEntry}
      />
    </article>
  );
});

export type PublishedMessage = Schema<"BotMessage"> & {
  status?: string;
  local?: boolean;
};

function publicationRow(message: PublishedMessage): Row {
  return message.role === "user"
    ? {
        id: `input:bot:${message.input_id ?? message.message_id.replace(/^user-/, "")}`,
        kind: "input",
        publication: true,
        status: message.status,
        timestamp: Date.parse(message.created_at),
        parts: message.parts?.length
          ? message.parts.map((part) =>
              typeof part === "string"
                ? { kind: "text", text: part }
                : {
                    kind: "attachment",
                    metadata: { harness_ui: { attachment: part } },
                  },
            )
          : [{ kind: "text", text: message.text }],
      }
    : {
        id: message.message_id,
        kind: "assistant",
        publication: true,
        text: message.text,
        timestamp: Date.parse(message.created_at),
      };
}

// Publications fill gaps before native observation and carry proactive messages.
// Correlated native output owns its ordinary timeline position and folds.
function publishedRows(
  native: Row[],
  messages: PublishedMessage[],
  hasEarlier: boolean,
  hasLater: boolean,
  entries: Schema<"TranscriptEntry">[],
): Row[] {
  const rows = [...native];
  const local: Row[] = [];
  const inputIds = new Set(
    native.filter((row) => row.kind === "input").map((row) => row.id),
  );
  const displayIds = new Set(
    native.map((row) => row.displayId).filter(Boolean),
  );
  const oldest =
    timestampMilliseconds(
      entries.find((entry) => entry.timestamp)?.timestamp ?? undefined,
    ) ?? native.find((row) => row.timestamp !== undefined)?.timestamp;
  const newest = native.findLast(
    (row) => row.timestamp !== undefined,
  )?.timestamp;
  for (const message of messages) {
    const row = publicationRow(message);
    if (
      message.role === "user"
        ? inputIds.has(row.id)
        : message.display_ids?.some((id) => displayIds.has(id))
    )
      continue;
    // Publications written before display correlation existed have only their
    // completed reply text. Limit this compatibility join to legacy final replies.
    if (
      message.role === "assistant" &&
      !message.display_ids?.length &&
      message.message_id.startsWith("reply-") &&
      native.some(
        (item) => item.kind === "assistant" && item.text === message.text,
      )
    )
      continue;
    // Local commands have no server timestamp yet. Keep their recovery rows
    // after observed work rather than ordering them by a skewed browser clock.
    if (message.local) {
      if (!hasLater) local.push(row);
      continue;
    }
    if (hasEarlier && oldest !== undefined && row.timestamp! < oldest) continue;
    if (hasLater && (newest === undefined || row.timestamp! > newest)) continue;
    const next = rows.findIndex(
      (item) => item.timestamp !== undefined && item.timestamp > row.timestamp!,
    );
    rows.splice(next < 0 ? rows.length : next, 0, row);
  }
  return [...rows, ...local];
}

export function ConversationTranscript({
  connectorOffers = [],
  publications = [],
  hasEarlier = false,
  hasLater = false,
  entries,
  blocks,
  localInputs,
  pendingPrompt,
  pendingRecovery,
  pendingAttachments,
  continuation,
  threadId,
  gap = false,
  turns = [],
  pending,
  activity,
  currentFailureRunId,
  terminalTurn,
  running = false,
}: {
  connectorOffers?: Schema<"SetupOffer">[];
  publications?: PublishedMessage[];
  hasEarlier?: boolean;
  hasLater?: boolean;
  terminalTurn?: { id: string; time: string; notice?: ReactNode };
  running?: boolean;
  currentFailureRunId?: string | null;
  activity?: ReactNode;
  pending?: PendingInteraction;
  turns?: Schema<"TranscriptTurn">[];
  entries: Schema<"TranscriptEntry">[];
  blocks: DisplayBlock[];
  localInputs: LocalInput[];
  pendingPrompt?: Schema<"PendingPromptView"> | null;
  pendingRecovery?: boolean;
  pendingAttachments?: Map<string, Schema<"ThreadAttachment">>;
  continuation?: string | null;
  threadId: string;
  gap?: boolean;
}) {
  const { t } = useTranslation();
  const saved = useMemo(
    () =>
      savedRows(
        entries,
        savedToolGroups(entries),
        continuation,
        currentFailureRunId,
        threadId,
      ),
    [entries, continuation, currentFailureRunId, threadId],
  );
  const live = useMemo(
    () => liveRows(blocks, running, threadId),
    [blocks, running, threadId],
  );
  const savedIds = useMemo(
    () =>
      new Set(
        saved
          .filter(
            (row) =>
              row.kind === "input" ||
              row.kind === "question_receipt" ||
              row.kind === "app_card",
          )
          .map((row) => row.id),
      ),
    [saved],
  );
  const local = useMemo(
    () => new Map(localInputs.map((input) => [`input:${input.id}`, input])),
    [localInputs],
  );
  // Submission settlement can update an existing preview in place.
  const localStates = localInputs.map((input) => input.state).join(",");
  const pendingRow = useMemo<Extract<Row, { kind: "input" }> | undefined>(
    () =>
      pendingPrompt
        ? {
            id: `input:${pendingPrompt.source_id}`,
            turnId: pendingPrompt.source_id,
            kind: "input",
            uncommitted: true,
            actionsInRecovery: pendingRecovery,
            parts: previewInput(
              pendingPrompt.source_id,
              pendingPrompt.parts,
              pendingAttachments,
            ),
          }
        : undefined,
    [pendingPrompt, pendingAttachments, pendingRecovery],
  );
  const { rows, observed } = useMemo(() => {
    const seen = new Set(savedIds);
    const expected = pendingPrompt?.parts.flatMap((part, index) =>
      part === "" ? [] : [`${pendingPrompt.source_id}:${index}`],
    );
    function reconcilePending(row: Row, fromSaved: boolean): Row {
      if (row.kind !== "input" || row.id !== pendingRow?.id) return row;
      const seenParts = new Set(
        row.parts
          .filter((part) => part.metadata?.display !== false)
          .map(composerIdentity),
      );
      const complete = expected?.every((id) => seenParts.has(id));
      if (complete && fromSaved) return row;
      return {
        ...row,
        parts: complete ? row.parts : pendingRow.parts,
        turnId: fromSaved ? row.turnId : pendingRow.turnId,
        uncommitted: true,
        actionsInRecovery: pendingRow.actionsInRecovery,
      };
    }
    const savedRows = refreshAppCards(saved, live);
    const merged: Row[] = [
      ...(pendingRow
        ? savedRows.map((row) => reconcilePending(row, true))
        : savedRows),
      ...(pendingRow &&
      !seen.has(pendingRow.id) &&
      !live.some((row) => row.id === pendingRow.id)
        ? [pendingRow]
        : []),
      ...live
        .filter(
          (row) =>
            (row.kind !== "input" &&
              row.kind !== "question_receipt" &&
              row.kind !== "app_card") ||
            !savedIds.has(row.id),
        )
        .map((row): Row => {
          if (row.kind !== "input") return row;
          seen.add(row.id);
          if (row.id === pendingRow?.id) return reconcilePending(row, false);
          const input = local.get(row.id);
          // A streamed input can arrive in several frames. Keep the complete authored
          // preview until saved history supplies the authoritative expanded parts.
          return input ? { ...row, parts: input.parts } : row;
        }),
    ];
    if (pendingRow) seen.add(pendingRow.id);
    for (const [id, input] of local) {
      // An authored input is readable as soon as Send starts preparing it, so the
      // transcript echoes it immediately instead of holding the message back until
      // the server acknowledges admission. Server-observed input above remains
      // authoritative even if its HTTP acknowledgement is delayed or lost. A
      // rejected or unconfirmed input stays in the composer with its recovery
      // controls, because its delivery is still the open question.
      if (
        input.state !== "rejected" &&
        input.state !== "unknown" &&
        input.state !== "unconfirmed" &&
        !seen.has(id)
      )
        merged.push({
          id,
          kind: "input",
          parts: input.parts,
          uncommitted: input.action === "send",
          status: input.steerReceipt
            ? t("Accepted, waiting to appear")
            : undefined,
        });
    }
    return { rows: merged, observed: seen };
  }, [saved, live, savedIds, local, localStates, pendingPrompt, pendingRow, t]);
  return (
    <TerminalTurn value={terminalTurn}>
      <CurrentFailureRun value={currentFailureRunId}>
        <TurnRows
          connectorOffers={connectorOffers}
          rows={
            publications.length
              ? publishedRows(rows, publications, hasEarlier, hasLater, entries)
              : rows
          }
          entries={entries}
          turns={turns}
          localInputs={localInputs}
          threadId={threadId}
          pending={pending}
          running={running}
        />
        {activity}
        {gap && <GapNotice />}
        {localInputs.map(
          (input) =>
            input.state === "unconfirmed" &&
            !observed.has(`input:${input.id}`) && (
              <aside key={input.id}>
                <InputContent
                  threadId={threadId}
                  parts={input.parts}
                  status={t("Previous run, delivery unconfirmed")}
                  renderText={(text) => <MessageText text={text} />}
                />
              </aside>
            ),
        )}
      </CurrentFailureRun>
    </TerminalTurn>
  );
}

function TurnRows({
  connectorOffers,
  rows,
  entries,
  turns,
  localInputs,
  threadId,
  pending,
  running = false,
}: {
  connectorOffers: Schema<"SetupOffer">[];
  pending?: PendingInteraction;
  rows: Row[];
  entries: Schema<"TranscriptEntry">[];
  turns: Schema<"TranscriptTurn">[];
  localInputs: LocalInput[];
  threadId: string;
  running?: boolean;
}) {
  const indexed = useMemo(() => {
    const ordered = [...turns].sort(
      (a, b) => a.input_position - b.input_position,
    );
    const byPosition = new Map<number, Schema<"TranscriptTurn">>();
    const byTurn = new Map<string, Schema<"TranscriptEntry">[]>();
    for (const turn of ordered) byTurn.set(turn.turn_id, []);
    for (const entry of entries) {
      let low = 0;
      let high = ordered.length;
      while (low < high) {
        const middle = (low + high) >>> 1;
        if (ordered[middle].input_position <= entry.position) low = middle + 1;
        else high = middle;
      }
      const turn = ordered[low - 1];
      if (turn && entry.position < turn.end_position) {
        byPosition.set(entry.position, turn);
        byTurn.get(turn.turn_id)!.push(entry);
      }
    }
    return { byPosition, byTurn };
  }, [entries, turns]);
  const localSends = new Map(
    localInputs
      .filter((input) => input.action === "send")
      .map((input) => [`input:${input.id}`, input]),
  );
  // Composer source identity spans preview -> live -> saved, while native
  // turn identity owns navigation. They need not be the same identifier.
  const committedKeys = useRef<{ threadId: string; keys: Map<string, string> }>(
    undefined,
  );
  const presentationKeys = new Map(
    turns.map((turn) => {
      const input = indexed.byTurn
        .get(turn.turn_id)
        ?.find((entry) => entry.position === turn.input_position);
      const source = input?.parts.map(inputSource).find(Boolean);
      const previous =
        committedKeys.current?.threadId === threadId
          ? committedKeys.current.keys.get(turn.turn_id)
          : undefined;
      return [
        turn.turn_id,
        previous ?? (source ? `input:${source}` : `turn:${turn.turn_id}`),
      ] as const;
    }),
  );
  // A continuous page can initially omit its turn's input. Discovering that
  // source on prepend must not remount an already visible Work log.
  useLayoutEffect(() => {
    committedKeys.current = { threadId, keys: presentationKeys };
  });
  const groups: {
    id: string;
    presentationKey: string;
    turn?: Schema<"TranscriptTurn">;
    rows: Row[];
  }[] = [];
  for (const row of rows) {
    const turn =
      row.position === undefined
        ? undefined
        : indexed.byPosition.get(row.position);
    const local = row.kind === "input" ? localSends.get(row.id) : undefined;
    const id =
      turn?.turn_id ??
      row.turnId ??
      local?.id ??
      groups.at(-1)?.id ??
      "ungrouped";
    if (groups.at(-1)?.id !== id) {
      const source =
        row.kind === "input"
          ? row.parts.map(inputSource).find(Boolean)
          : undefined;
      const presentationKey = turn
        ? presentationKeys.get(id)!
        : source
          ? `input:${source}`
          : `turn:${id}`;
      groups.push({ id, presentationKey, turn, rows: [] });
    }
    groups.at(-1)!.rows.push(row);
  }
  for (const turn of turns) {
    if (!groups.some((group) => group.id === turn.turn_id)) {
      const next = groups.findIndex(
        (group) =>
          (group.turn?.input_position ?? Infinity) > turn.input_position,
      );
      groups.splice(next < 0 ? groups.length : next, 0, {
        id: turn.turn_id,
        presentationKey: presentationKeys.get(turn.turn_id)!,
        turn,
        rows: [],
      });
    }
  }
  if (!groups.length && pending)
    groups.push({
      id: "ungrouped",
      presentationKey: "turn:ungrouped",
      rows: [],
    });
  const anchors = new Map<string, string>();
  for (const group of groups)
    for (const row of group.rows) {
      if (row.kind === "tools")
        for (const tool of row.tools)
          if (tool.toolCallId) anchors.set(tool.toolCallId, group.id);
    }
  return (
    <>
      {groups.map((group, index) => (
        <Fragment key={group.presentationKey}>
          {group.id === "ungrouped" &&
          !pending &&
          threadId !== BOT_THREAD_ID ? (
            <div data-acp-display-scope>
              <Rows
                rows={questionRows(groupAcpRows(group.rows))}
                threadId={threadId}
                activeSegment={running && index === groups.length - 1}
                hasFollowingSegment={index < groups.length - 1}
              />
            </div>
          ) : (
            <Turn
              key={group.presentationKey}
              {...group}
              threadId={threadId}
              pending={index === groups.length - 1 ? pending : undefined}
              running={running && index === groups.length - 1}
            />
          )}
          {connectorOffers
            .filter(
              (offer) =>
                offer.tool_call_id &&
                anchors.get(offer.tool_call_id) === group.id,
            )
            .map((offer) => (
              <ConnectorOffer key={offer.offer_id} offer={offer} />
            ))}
        </Fragment>
      ))}
      {connectorOffers
        .filter(
          (offer) => !offer.tool_call_id || !anchors.has(offer.tool_call_id),
        )
        .map((offer) => (
          <ConnectorOffer key={offer.offer_id} offer={offer} />
        ))}
    </>
  );
}

type TurnProps = {
  pending?: PendingInteraction;
  running?: boolean;
  id: string;
  turn?: Schema<"TranscriptTurn">;
  rows: Row[];
  threadId: string;
};
const Turn = memo(
  function Turn(props: TurnProps) {
    const { t } = useTranslation();
    const origin = props.turn?.schedule_origin;
    const content = <TurnSegments {...props} />;
    if (!origin) return content;
    if (props.turn?.schedule_quiet) {
      return (
        <details className={scheduleStyles.scheduleQuiet}>
          <summary>
            <CalendarBlank
              size={12}
              className={scheduleStyles.provenanceIcon}
              aria-hidden="true"
            />
            <span className={scheduleStyles.provenanceKind}>
              {t("Scheduled")}
            </span>
            <span className={scheduleStyles.provenanceName}>
              {origin.name_snapshot}
            </span>
            <span className={scheduleStyles.quietTag}>{t("Quiet")}</span>
          </summary>
          {content}
        </details>
      );
    }
    return (
      <>
        <div className={scheduleStyles.scheduleProvenance}>
          <CalendarBlank
            size={12}
            className={scheduleStyles.provenanceIcon}
            aria-hidden="true"
          />
          <span className={scheduleStyles.provenanceKind}>
            {t("Scheduled")}
          </span>
          <span className={scheduleStyles.provenanceName}>
            {origin.name_snapshot}
          </span>
        </div>
        {content}
      </>
    );
  },
  (before, after) =>
    before.id === after.id &&
    before.turn === after.turn &&
    before.threadId === after.threadId &&
    before.pending === after.pending &&
    before.running === after.running &&
    before.rows.length === after.rows.length &&
    before.rows.every((row, index) => row === after.rows[index]),
);

// Presentation identity is separate from source identity. Match only the same
// text slot within an input boundary when live text becomes saved verbatim.
// Never deduplicate by text or carry state from changed saved history. The new
// row always remains authoritative.
function usePresentedRows(rows: Row[], complete: boolean) {
  const previous = useRef(new Map<string, { source: Row; presented: Row }>());
  const next = new Map<string, { source: Row; presented: Row }>();
  const sourceIds = new Set(rows.map((row) => row.id));
  let boundary = "turn";
  const ordinals = new Map<string, number>();
  const presented = rows.map((row) => {
    if (row.kind === "input") boundary = row.id;
    const group = `${boundary}:${row.subagentRunId ?? "root"}:${row.kind}`;
    const ordinal = ordinals.get(group) ?? 0;
    ordinals.set(group, ordinal + 1);
    const slot = `${group}:${ordinal}`;
    const old = previous.current.get(slot);
    const signature = (value: Row) =>
      value.kind === "assistant"
        ? value.text
        : value.kind === "thinking"
          ? value.segments.map((segment) => segment.text).join("\n")
          : value.kind === "tools"
            ? value.tools.map((tool) => tool.toolCallId ?? tool.name).join("\0")
            : value.kind === "notifications"
              ? value.notices.map((notice) => notice.text).join("\0")
              : undefined;
    const cutover =
      complete &&
      old &&
      !sourceIds.has(old.source.id) &&
      old.source.position === undefined &&
      row.position !== undefined &&
      signature(row) !== undefined &&
      signature(row) === signature(old.source);
    const retained = old && (old.source.id === row.id || cutover);
    const result = retained
      ? {
          ...row,
          id: old.presented.id,
          readingAnchor: old.presented.readingAnchor ?? old.presented.id,
          ...(row.kind === "thinking" && old.presented.kind === "thinking"
            ? {
                segments: row.segments.map((segment, index) => ({
                  ...segment,
                  id:
                    old.presented.kind === "thinking"
                      ? (old.presented.segments[index]?.id ?? segment.id)
                      : segment.id,
                })),
              }
            : {}),
        }
      : row;
    next.set(slot, { source: row, presented: result });
    // A live quotation can still find the same input-relative slot after the
    // turn is saved and remounted. Saved selections prefer exact entry offsets.
    return row.kind === "assistant" && boundary !== "turn"
      ? { ...result, replySlot: slot, savedReplyAnchor: row.readingAnchor }
      : result;
  });
  useLayoutEffect(() => {
    previous.current = next;
  });
  return presented;
}

function TurnSegments({
  id,
  turn,
  rows: sourceRows,
  threadId,
  pending,
  running = false,
}: TurnProps) {
  const { t } = useTranslation();
  const rows = usePresentedRows(
    questionRows(
      groupAcpRows(sourceRows).map((row) =>
        row.kind === "input" &&
        row.position === turn?.input_position &&
        turn &&
        !row.parts.some(inputSource)
          ? { ...row, id: `input:${turn.turn_id}` }
          : row,
      ),
      pending,
    ),
    !running,
  );
  const complete =
    turn?.final_position != null &&
    rows.every((row) => row.position !== undefined || row.publication);
  const stopped = useContext(TerminalTurn);
  const stoppedAt =
    stopped && stopped.id === turn?.turn_id ? stopped.time : undefined;
  const actions = useContext(MessageBranches);
  const lastProse = stoppedAt
    ? rows.findLast(
        (row) =>
          row.kind === "assistant" &&
          !row.subagentRunId &&
          !row.live &&
          row.text.trim(),
      )
    : undefined;
  const outputPosition =
    lastProse?.position ?? turn?.output_position ?? turn?.final_position;
  const output = rows.flatMap((row) =>
    outputPosition != null &&
    row.kind === "assistant" &&
    row.position === outputPosition
      ? [row]
      : [],
  );
  type Segment = {
    id: string;
    fallback: string;
    workKey?: string;
    kind: "visible" | "execution";
    rows: Row[];
  };
  const previousWork = useRef<Segment[]>([]);
  const segments: Segment[] = [];
  const used = new Set<string>();
  let boundary = id;
  let textIndex = 0;
  // Interactive cards and environment notices start their own visible segment.
  const standalone = (row?: Row) =>
    (row?.kind === "activity" && row.environmentStatus !== undefined) ||
    row?.kind === "question" ||
    row?.kind === "question_receipt" ||
    row?.kind === "app_card" ||
    row?.kind === "app" ||
    row?.kind === "inbox";
  for (const row of rows) {
    const kind =
      !row.subagentRunId &&
      (row.kind === "input" ||
        row.kind === "assistant" ||
        row.kind === "failure" ||
        standalone(row))
        ? "visible"
        : "execution";
    if (row.kind === "input" || standalone(row)) {
      boundary = row.id;
      textIndex = 0;
    } else if (row.kind === "assistant" && kind === "visible") textIndex++;
    const previous = segments.at(-1);
    if (kind === "execution" && previous?.kind === "execution")
      previous.rows.push(row);
    else {
      if (kind === "visible") {
        segments.push({ id: row.id, fallback: row.id, kind, rows: [row] });
        continue;
      }
      const key = row.workId && `work:${row.workId}`;
      const workKey =
        key && !segments.some((segment) => segment.workKey === key)
          ? key
          : undefined;
      const fallback = `${boundary}:execution:${textIndex}`;
      // Old saved rows may lack a work ID. Keep their live disclosure when the
      // same segment settles at its already visible boundary.
      const same =
        (workKey
          ? previousWork.current.find((segment) => segment.workKey === workKey)
          : undefined) ??
        previousWork.current.find(
          (segment) =>
            (!segment.workKey || !workKey) && segment.fallback === fallback,
        );
      const id = same && !used.has(same.id) ? same.id : (workKey ?? fallback);
      used.add(id);
      segments.push({ id, fallback, workKey, kind, rows: [row] });
    }
  }
  useLayoutEffect(() => {
    previousWork.current = segments.filter(
      (segment) => segment.kind === "execution",
    );
  });
  const visibleSegments = segments;
  return (
    <section data-turn-id={id} className={styles.turn} tabIndex={-1}>
      {visibleSegments.map((segment, segmentIndex) => {
        if (segment.kind === "visible")
          return (
            <Rows
              key={segment.id}
              sectionId={id}
              rows={segment.rows}
              threadId={threadId}
              output={stoppedAt ? [] : output}
              turn={turn}
              messageActions
            />
          );
        const isTrailing = segmentIndex === visibleSegments.length - 1;
        const activeSegment = Boolean(running && !complete && isTrailing);
        return (
          <ExecutionSegment
            key={segment.id}
            rows={segment.rows}
            threadId={threadId}
            complete={complete}
            activeSegment={activeSegment}
            hasFollowingSegment={!isTrailing}
            durationMs={
              visibleSegments.filter((item) => item.kind === "execution")
                .length === 1
                ? turn?.duration_ms
                : undefined
            }
          />
        );
      })}
      {turn && stoppedAt && (
        <div className={styles.assistantMessage}>
          {stopped?.notice}
          <ReplyCopy
            rows={output}
            timestamp={stoppedAt}
            action={
              actions?.points?.[turn.turn_id]?.branch && (
                <MessageActionButton
                  kind="branch"
                  disabled={actions.pending}
                  onClick={() => void actions.create(turn.turn_id)}
                />
              )
            }
          />
        </div>
      )}
    </section>
  );
}

function ExecutionSegment({
  rows,
  threadId,
  complete,
  activeSegment = false,
  hasFollowingSegment = false,
  durationMs,
}: {
  durationMs?: number | null;
  rows: Row[];
  threadId: string;
  complete: boolean;
  activeSegment?: boolean;
  hasFollowingSegment?: boolean;
}) {
  const { t } = useTranslation();
  const duration = executionTime(durationMs);
  const grouped = groupRows(rows);
  const hasRunningTool = grouped.some(
    (row) =>
      row.kind === "tools" &&
      row.tools.some((tool) => describeTool(tool).running),
  );
  const trailing = grouped.at(-1);
  const trailingThinking =
    activeSegment &&
    trailing?.kind === "thinking" &&
    (!hasRunningTool || trailing.segments.some((part) => part.running))
      ? trailing
      : undefined;
  const liveThinking =
    trailingThinking &&
    trailingThinking.segments.some((segment) => segment.text.trim().length > 0)
      ? trailingThinking
      : undefined;
  const { preview, running } = complete
    ? {
        preview: duration
          ? t("Worked for {{duration}}", { duration })
          : t("Worked"),
        running: false,
      }
    : executionSummary(grouped, t, {
        hasFollowingSegment,
        trailingThinking,
      });
  return (
    <ExecutionDetails
      complete={complete}
      preview={preview}
      running={running}
      livePreview={
        liveThinking && (
          <div
            className={styles.liveThinkingPreview}
            onWheel={(event) => event.stopPropagation()}
            onTouchStart={(event) => event.stopPropagation()}
            onPointerDown={(event) => event.stopPropagation()}
            onKeyDown={(event) => {
              if (event.key !== "Escape") event.stopPropagation();
            }}
          >
            <ThinkingBody
              key={liveThinking.id}
              segments={liveThinking.segments}
              followTail
              className={`${styles.liveThinkingBody} ${styles.innerReader}`}
            />
          </div>
        )
      }
    >
      {(open) => (
        <ExecutionReader open={open} complete={complete}>
          <Rows
            rows={rows}
            threadId={threadId}
            continuation
            activeSegment={activeSegment}
            hasFollowingSegment={hasFollowingSegment}
          />
        </ExecutionReader>
      )}
    </ExecutionDetails>
  );
}

function executionSummary(
  grouped: Row[],
  t: ReturnType<typeof useTranslation>["t"],
  options: {
    hasFollowingSegment?: boolean;
    trailingThinking?: Extract<Row, { kind: "thinking" }>;
  } = {},
) {
  const { hasFollowingSegment = false, trailingThinking } = options;
  if (trailingThinking) {
    return trailingThinking.segments.some((part) => part.running)
      ? { preview: t("Thinking", { context: "active" }), running: true }
      : { preview: t("Thought"), running: false };
  }
  const counts = new Map<string, Set<string>>();
  let activeStep: string | undefined;
  let thinking = false;
  let notices = 0;
  const otherActivities = new Set<string>();
  for (let index = 0; index < grouped.length; index++) {
    const row = grouped[index];
    if (row.kind === "tools") {
      for (const tool of row.tools) {
        if (tool.outcome === "skipped") {
          otherActivities.add(t("Skipped"));
          continue;
        }
        const info = describeTool(tool);
        if (info.running)
          activeStep = [toolLabel(info, t), toolSummary(info, t)]
            .filter(Boolean)
            .join(" ");
        const activity = activityKind(tool);
        const action =
          info.kind === "file"
            ? "Read {{count}} files"
            : info.kind === "edit"
              ? "Edit {{count}} files"
              : info.kind === "shell"
                ? tool.name === "manage_task"
                  ? "Manage {{count}} processes"
                  : "Run {{count}} commands"
                : info.kind === "search" || info.kind === "web"
                  ? "Run {{count}} searches"
                  : activity === "work"
                    ? "Update tasks & notes"
                    : activity === "subagents"
                      ? "Work with subagents"
                      : "Call {{count}} tools";
        const id =
          (info.kind === "file" || info.kind === "edit") && info.path
            ? info.path
            : tool.id;
        const members = counts.get(action);
        if (members) members.add(id);
        else counts.set(action, new Set([id]));
      }
    } else if (row.kind === "thinking") {
      thinking = true;
      const hasFollowingRow = index < grouped.length - 1 || hasFollowingSegment;
      if (!hasFollowingRow && row.segments.some((part) => part.running))
        activeStep = t("Thinking", { context: "active" });
    } else if (row.kind === "notifications") notices += row.notices.length;
    else if (row.kind === "context")
      otherActivities.add(
        row.context === "handoff" ? t("Summary") : t("Compact Summary"),
      );
    else if (
      row.kind === "origin" ||
      (row.kind === "activity" && row.childName)
    )
      otherActivities.add(t("Subagents"));
    else if (row.kind === "activity")
      otherActivities.add(row.name || t("Activity"));
  }
  if (activeStep) return { preview: activeStep, running: true };
  const labels = Array.from(counts, ([action, members]) =>
    t(action, { count: members.size }),
  );
  labels.push(...otherActivities);
  if (notices) labels.push(t("Background notice count", { count: notices }));
  const preview = labels.length
    ? labels.join(", ")
    : thinking
      ? t("Thought")
      : t("View the available execution steps");
  return { preview, running: false };
}

function ExecutionReader({
  open,
  complete,
  children,
}: {
  open: boolean;
  complete: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const reader = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const follow = useRef(!complete);
  const anchor = useRef<ReadingAnchor | undefined>(undefined);
  const start = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  useReaderScrollbar(reader, open);
  useEffect(() => {
    const root = reader.current;
    if (
      !open ||
      !root ||
      !start.current ||
      !end.current ||
      typeof IntersectionObserver === "undefined"
    )
      return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          root.toggleAttribute(
            entry.target === start.current
              ? "data-more-above"
              : "data-more-below",
            !entry.isIntersecting,
          );
        }
      },
      { root },
    );
    observer.observe(start.current);
    observer.observe(end.current);
    return () => observer.disconnect();
  }, [open]);
  useEffect(() => {
    const root = reader.current;
    const body = content.current;
    if (
      !open ||
      complete ||
      !root ||
      !body ||
      typeof ResizeObserver === "undefined"
    )
      return;
    const observer = new ResizeObserver(() => {
      if (follow.current) root.scrollTop = root.scrollHeight;
    });
    observer.observe(body);
    return () => observer.disconnect();
  }, [open, complete]);
  useLayoutEffect(() => {
    const element = reader.current;
    if (!open || !element) return;
    if (follow.current && !complete) element.scrollTop = element.scrollHeight;
    else restoreReadingAnchor(element, anchor.current);
    anchor.current = captureReadingAnchor(element);
  }, [children, open, complete]);
  return (
    <div
      ref={reader}
      role="region"
      aria-label={t("Work log")}
      tabIndex={0}
      data-execution-reader
      className={`${styles.executionContent} a13n-scrollbar`}
      onWheel={(event) => {
        event.stopPropagation();
        if (event.deltaY < 0) follow.current = false;
      }}
      onTouchStart={(event) => {
        event.stopPropagation();
        follow.current = false;
      }}
      onPointerDown={(event) => {
        event.stopPropagation();
        follow.current = false;
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape") return;
        event.stopPropagation();
        if (["ArrowUp", "PageUp", "Home"].includes(event.key))
          follow.current = false;
      }}
      onScroll={(event) => {
        if (event.target !== event.currentTarget) return;
        const element = event.currentTarget;
        follow.current =
          element.scrollHeight - element.scrollTop - element.clientHeight <= 1;
        anchor.current = captureReadingAnchor(element);
      }}
    >
      <div ref={start} aria-hidden="true" />
      <div ref={content} className={styles.executionSteps}>
        {children}
      </div>
      <div ref={end} aria-hidden="true" />
    </div>
  );
}

export function EarlierHistoryBoundary({
  loading,
  failed,
  retry,
  disabled = false,
}: {
  loading: boolean;
  failed: boolean;
  retry: () => void;
  disabled?: boolean;
}) {
  const { t } = useTranslation();
  const [showLoading, setShowLoading] = useState(false);
  useEffect(() => {
    if (!loading) {
      setShowLoading(false);
      return;
    }
    const timer = setTimeout(() => setShowLoading(true), 150);
    return () => clearTimeout(timer);
  }, [loading]);
  return (
    <div className={styles.earlierHistoryBoundary} data-earlier-history>
      <button
        type="button"
        className={styles.executionToggle}
        onClick={retry}
        disabled={disabled || loading}
        aria-live="polite"
      >
        {loading && showLoading
          ? t("Loading earlier messages…")
          : t(failed ? "Retry loading earlier messages" : "Show more")}
      </button>
    </div>
  );
}

export function RecoveryNotice({
  recovery,
}: {
  recovery: FocusDisplay["recovery"];
}) {
  if (!recovery) return null;
  return (
    <div
      role="status"
      className={styles.recoveryNotice}
      data-state={recovery.state}
    >
      <ArrowClockwise aria-hidden="true" />
      <span>
        <RecoveryText recovery={recovery} />
      </span>
    </div>
  );
}

function GapNotice() {
  const { t } = useTranslation();
  return (
    <p role="status">
      {t(
        "Some live updates are missing. Check saved history and run details for the full result.",
      )}
    </p>
  );
}

export function LiveOutput({
  blocks,
  gap,
  running = false,
  threadId,
  label,
}: {
  label?: string;
  blocks: DisplayBlock[];
  gap: boolean;
  running?: boolean;
  threadId?: string;
}) {
  const { t } = useTranslation();
  const rows = groupAcpRows(liveRows(blocks, running, threadId));
  return (
    <section
      data-acp-display-scope
      className={styles.liveOutput}
      aria-label={t("Current unsaved output")}
    >
      {rows.length > 0 && label && <small>{label}</small>}
      <Rows rows={rows} threadId={threadId} activeSegment={running} />
      {gap && <GapNotice />}
    </section>
  );
}

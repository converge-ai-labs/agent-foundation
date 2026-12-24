import { readAppCard } from "../app-plugins/contract";
import type { Schema } from "../transport/client";
import { asyncQuestionReceipts } from "./async-question-receipts";
import { readCodeAct, type CodeActExecutionView } from "./codeact";

type Item = Schema<"Item">;
type Part = Schema<"TranscriptPart">;
export type DisplayContentTarget = {
  continuation: string;
  threadId: string;
  item: string;
  ordinal: number;
  field: string;
  ref: Schema<"ContentRef">;
};
export type DisplayPart = Part & {
  inputGroup?: string;
  codeact?: CodeActExecutionView;
  contentTargets?: DisplayContentTarget[];
  textTarget?: DisplayContentTarget;
  valueTarget?: DisplayContentTarget;
};

function object(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}
function text(value: unknown): string | undefined {
  return typeof value === "string" ? value : undefined;
}
function array<T>(value: unknown): T[] | undefined {
  return Array.isArray(value) ? value : undefined;
}

function parts(
  item: Item,
  continuation: string,
  threadId: string,
): DisplayPart[] {
  const { content } = item;
  const metadata = { ...object(content.metadata) };
  if (content.redacted) return [];
  if (
    content.type === "QUESTION_RECEIPT" &&
    asyncQuestionReceipts(metadata).length
  )
    return [{ kind: "other", display_id: item.id, metadata }];
  if (metadata.display === false) return [];
  const scope = text(content.acpSessionId);
  if (content.subagentRunId && !scope) return [];
  if (scope) metadata["a13n.acp.scope"] = scope;
  const duration = item.ended_at
    ? Math.max(0, Date.parse(item.ended_at) - Date.parse(item.started_at))
    : undefined;
  const base = { display_id: item.id, metadata, duration_ms: duration };
  const targets = (...fields: string[]) =>
    fields.flatMap((field): DisplayContentTarget[] => {
      const ref = item.content_refs?.[field];
      return ref
        ? [
            {
              continuation,
              threadId,
              item: item.id,
              ordinal: item.ordinal,
              field,
              ref,
            },
          ]
        : [];
    });
  if (item.kind === "text_message" || item.kind === "reasoning_message") {
    const role =
      item.kind === "reasoning_message"
        ? "thinking"
        : content.role === "user"
          ? "user"
          : "assistant";
    if (scope) metadata["a13n.acp.role"] = role;
    return [
      {
        ...base,
        inputGroup: text(content.input_group),
        kind: scope ? "other" : content.input_media != null ? "media" : role,
        text:
          content.input_media != null
            ? JSON.stringify(content.input_media)
            : (text(content.text) ?? ""),
        citations: array(content.citations),
        text_truncated: !!item.content_refs?.text,
        textTarget: targets("text")[0],
      },
    ];
  }
  if (item.kind === "tool_call") {
    if (object(content.acp)) metadata.acp = content.acp;
    if (content.acpPeerTool) metadata["a13n.acp.peer_tool"] = true;
    const call = {
      ...base,
      tool_call_id: text(content.toolCallId),
      codeact: readCodeAct(content.codeact),
      tool_name: text(content.toolCallName),
      provider: text(content.provider),
    };
    const values: DisplayPart[] = [];
    const has = (field: string) =>
      field in content || item.content_refs?.[field] !== undefined;
    const retry = content.retry === true || content.outcome === "retried";
    const hasResult =
      retry ||
      ["value", "result", "failure", "result_parts", "applied_edit"].some(has);
    const hasCall = has("arguments") || !hasResult;
    if (hasCall) {
      values.push({
        ...call,
        kind: "tool_call",
        value: content.arguments,
        contentTargets: targets("arguments", "acp"),
        value_omitted:
          content.truncated === true ||
          !!item.content_refs?.arguments ||
          !!item.content_refs?.acp,
      });
    }
    if (hasResult) {
      const resultField = has("value") ? "value" : "result";
      const contentTargets = targets(
        resultField,
        "result_parts",
        "applied_edit",
        ...(hasCall ? [] : ["acp"]),
      );
      values.push({
        ...call,
        kind: retry ? "retry" : "tool_result",
        outcome:
          (text(content.outcome) as Part["outcome"]) ??
          (item.state === "failed"
            ? "failed"
            : item.state === "completed"
              ? "success"
              : undefined),
        value: content[resultField] ?? content.failure,
        text: retry ? text(content.text) : undefined,
        content_parts: array(content.result_parts),
        tool_images: array(content.tool_images),
        tool_image_unavailable: content.tool_image_unavailable === true,
        mcp_apps: array(content.mcp_apps),
        host_locations: array(content.host_locations),
        applied_edit: object(content.applied_edit) as Part["applied_edit"],
        contentTargets,
        value_omitted: content.truncated === true || !!contentTargets.length,
      });
    }
    return values;
  }
  const name = text(content.name);
  const value = object(content.value);
  if (name === "a13n.app.card" || content.app_card) {
    const card = readAppCard(object(value?.event)?.card ?? content.app_card);
    return card ? [{ ...base, kind: "app_card", app_card: card }] : [];
  }
  if (content.type === "LEGACY_PART") {
    return [
      {
        ...base,
        kind: "other",
        text: text(content.text),
        value: content.value,
        textTarget: targets("text")[0],
        valueTarget: targets("value")[0],
      },
    ];
  }
  if (name?.startsWith("a13n.input.")) {
    return [
      {
        ...base,
        kind: "user",
        text: text(object(value?.event)?.content) ?? "",
      },
    ];
  }
  if (name === "a13n.acp.compaction" && value) {
    return [
      {
        ...base,
        kind: "assistant",
        text: text(value.summary) ?? "",
        valueTarget: targets("value")[0],
        metadata: {
          ...metadata,
          "a13n.acp.observation": name,
          "a13n.context": "compaction",
          operation_id: text(value.compactionId) ?? item.id,
          "a13n.context.state": text(value.status)?.replaceAll("_", "-"),
          "a13n.context.diagnostics":
            typeof value.error === "string" ? [value.error] : [],
        },
      },
    ];
  }
  if (
    name &&
    [
      "a13n.acp.plan",
      "a13n.acp.notice",
      "a13n.acp.subagent",
      "a13n.acp.session_message",
    ].includes(name) &&
    value &&
    value.type !== "removed" &&
    value.omitted !== true
  ) {
    return [
      {
        ...base,
        kind: "other",
        value,
        valueTarget: targets("value")[0],
        metadata: { ...metadata, "a13n.acp.observation": name },
      },
    ];
  }
  const event = object(value?.event);
  const payload = object(event?.payload);
  if (
    name === "a13n.harness.recovery" &&
    payload?.type === "context_recovery"
  ) {
    return [
      {
        ...base,
        kind: "other",
        text: `${text(payload.warning) ?? ""} Outcome: ${text(payload.outcome) ?? "unknown"}.`,
        metadata: { ...metadata, "a13n.recovery": "context_recovery" },
      },
    ];
  }
  if (content.type === "CHILD_APPS" && Array.isArray(content.mcp_apps)) {
    return [
      { ...base, kind: "tool_result", mcp_apps: array(content.mcp_apps) },
    ];
  }
  if (
    name === "a13n.harness.context" &&
    payload?.type === "environment_changed" &&
    payload.kind === "availability_changed"
  ) {
    return [
      {
        ...base,
        kind: "other",
        value: payload,
        metadata: { ...metadata, "a13n.environment.status": true },
      },
    ];
  }
  if (
    name === "a13n.context.handoff_summary" ||
    name === "a13n.context.compaction_summary"
  ) {
    if (event)
      return [
        {
          ...base,
          kind: "assistant",
          text: text(event.summary) ?? "",
          valueTarget: targets("value")[0],
          metadata: {
            ...metadata,
            "a13n.context":
              name === "a13n.context.handoff_summary"
                ? "handoff"
                : "compaction",
            operation_id: event.operation_id,
          },
        },
      ];
  }
  return [];
}

// Hidden input descriptions can be covered by a window without a rendered entry.
type ProjectedPage = Schema<"TranscriptPage"> & { coveredFirst?: number };

export function coversTurnInput(page: ProjectedPage, id: string) {
  const first = page.coveredFirst;
  return (
    first != null &&
    page.turns?.some(
      (turn) =>
        turn.turn_id === id &&
        first <= turn.input_position &&
        turn.input_position < page.total,
    )
  );
}

// Keep the renderer's presentation rows separate from the wire's item order.
// Ordinals locate rows within this display, while item IDs identify their content.
export function projectDisplay(
  window: Schema<"DisplayWindow">,
  threadId: string,
): ProjectedPage {
  return {
    coveredFirst: window.covered_first ?? window.items[0]?.ordinal,
    continuation_id: window.continuation_id,
    completion_version: window.completion_version,
    earlier_turns_cursor: window.earlier_cursor,
    later_turns_cursor: window.later_cursor,
    // Presentation positions retain the wire ordinals; turn ends are exclusive.
    total:
      window.covered_last != null
        ? window.covered_last + 1
        : window.items.length
          ? window.items.at(-1)!.ordinal + 1
          : 0,
    entries: window.items.flatMap((item): Schema<"TranscriptEntry">[] => {
      const projected = parts(item, window.continuation_id, threadId);
      const failure =
        item.content.type === "RUN_ERROR" && !item.content.redacted;
      if (!projected.length && !failure) return [];
      return [
        {
          position: item.ordinal,
          timestamp: object(item.content.metadata)?.["a13n.timestamp_unknown"]
            ? null
            : item.started_at,
          message_kind: projected.some(
            (part) => part.kind === "user" || part.kind === "media",
          )
            ? "request"
            : "response",
          parts: projected,
          failures: failure
            ? [
                {
                  id: item.id,
                  run_id: text(item.content.runId),
                  message: text(item.content.message) || "The Run failed.",
                  code: text(item.content.code),
                },
              ]
            : undefined,
        },
      ];
    }),
    turns: window.turns.map((turn) => ({
      ...turn,
      thread_message: turn.thread_message ?? undefined,
      input_position: turn.input_ordinal,
      end_position: turn.end_ordinal,
      output_position: turn.output_ordinal,
      final_position: turn.final_ordinal,
    })),
  };
}

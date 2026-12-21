import { z } from "zod";

const callLimit = 64;
const outcome = z.enum([
  "running",
  "completed",
  "failed",
  "cancelled",
  "deferred",
  "paused",
]);
const status = z.enum([
  "running",
  "completed",
  "failed",
  "timed_out",
  "cancelled",
  "busy",
]);
const timing = {
  duration_ms: z.number().optional(),
  error_type: z.string().optional(),
};
const nestedCall = z.object({
  ordinal: z.number(),
  tool: z.string(),
  outcome,
  ...timing,
});
const execution = z.object({
  execution_id: z.string(),
  kind: z.enum(["inline", "program"]),
  status,
  ...timing,
  call_count: z.number(),
  side_effect_uncertain: z.boolean().optional(),
  calls: z.array(nestedCall).max(callLimit),
  omitted_calls: z.number().optional(),
});
export type CodeActNestedCall = z.infer<typeof nestedCall>;
export type CodeActExecutionView = z.infer<typeof execution>;

export function readCodeAct(value: unknown) {
  return value == null ? undefined : execution.safeParse(value).data;
}

type LiveExecution = {
  key: string;
  view: CodeActExecutionView;
  calls: Map<string, CodeActNestedCall>;
};

// Raw streams use nested IDs for correlation. Only the display fields reach the transcript.
export class CodeActObservations {
  private executions = new Map<string, LiveExecution>();

  // Execution diagnostics can precede the outer TOOL_CALL_START.
  forTool(key: string) {
    for (const [id, entry] of this.executions) {
      if (entry.key !== key) continue;
      if (entry.view.status !== "running") this.executions.delete(id);
      return entry.view;
    }
  }

  observe(payload: Record<string, unknown>, scopedKey: (id: string) => string) {
    const { execution_id, nested_tool_call_id, type } = payload;
    if (typeof execution_id !== "string") return;
    const id = scopedKey(execution_id);
    const entry = this.executions.get(id);
    if (type === "codeact_execution_started") {
      const { kind, outer_tool_call_id } = payload;
      if (
        entry ||
        typeof outer_tool_call_id !== "string" ||
        (kind !== "inline" && kind !== "program")
      )
        return;
      const key = scopedKey(outer_tool_call_id);
      this.executions.set(id, {
        key,
        view: {
          execution_id,
          kind,
          status: "running",
          calls: [],
          call_count: 0,
        },
        calls: new Map(),
      });
      // Bound unmatched starts on incomplete streams.
      if (this.executions.size > 64)
        this.executions.delete(this.executions.keys().next().value!);
      return key;
    }
    if (!entry) return;
    const { calls, view } = entry;
    const duration_ms =
      typeof payload.duration_ms === "number" ? payload.duration_ms : undefined;
    const error_type =
      typeof payload.error_type === "string" ? payload.error_type : undefined;
    if (type === "codeact_execution_completed") {
      const result = status.safeParse(payload.status).data;
      if (!result || typeof payload.call_count !== "number") return;
      entry.view = {
        ...view,
        status: result,
        duration_ms,
        error_type,
        side_effect_uncertain: payload.side_effect_uncertain === true,
        call_count: payload.call_count,
        omitted_calls:
          Math.max(0, payload.call_count - calls.size) || undefined,
      };
      return entry.key;
    }
    if (typeof nested_tool_call_id !== "string") return;
    const previous = calls.get(nested_tool_call_id);
    if (type === "codeact_tool_call_started") {
      const { ordinal, canonical_tool_name } = payload;
      if (
        previous ||
        typeof ordinal !== "number" ||
        typeof canonical_tool_name !== "string"
      )
        return;
      calls.set(nested_tool_call_id, {
        ordinal,
        tool: canonical_tool_name,
        outcome: "running",
      });
    } else if (type === "codeact_tool_call_completed") {
      const result = outcome.safeParse(payload.outcome).data;
      if (!previous || !result) return;
      calls.set(nested_tool_call_id, {
        ...previous,
        outcome: result,
        duration_ms,
        error_type,
      });
    } else return;
    const ordered = [...calls].sort((a, b) => a[1].ordinal - b[1].ordinal);
    if (ordered.length > callLimit) calls.delete(ordered.pop()![0]);
    const call_count = view.call_count + (previous ? 0 : 1);
    entry.view = {
      ...view,
      calls: ordered.map(([, call]) => call),
      call_count,
      omitted_calls: call_count - calls.size || undefined,
    };
    return entry.key;
  }
}

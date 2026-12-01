export type ToolProgress = {
  progress: number | null;
  total: number | null;
  message: string | null;
};

export function readToolProgress(value: unknown): ToolProgress | undefined {
  const data = record(value) ? value : {};
  const finite = (value: unknown) =>
    typeof value === "number" && Number.isFinite(value) ? value : null;
  const progress = finite(data.progress);
  const total = finite(data.total);
  const message = typeof data.message === "string" ? data.message : null;
  return progress !== null || message
    ? { progress, total, message }
    : undefined;
}

/** Compact display snapshots and producer-authored patches. Hosts own coverage, persistence and rendering. */
export interface DisplayItem {
  id: string;
  ordinal: number;
  kind: "text_message" | "reasoning_message" | "tool_call" | "observation";
  state: "in_progress" | "waiting" | "completed" | "interrupted" | "failed";
  first_stream_id: string;
  last_stream_id: string;
  started_at: string;
  ended_at?: string | null;
  content: Record<string, unknown>;
  content_refs?: Record<string, ContentRef>;
}

export interface ContentRef {
  id: string;
  size_bytes: number;
  media_type: "text/plain" | "application/json";
  preview: string;
  truncated?: boolean;
}

const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
/** Foreground return receipt, not the retained operation's final result. */
export function toolExecutionReceipt(
  value: unknown,
): { execution_id: string; tool_name: string; status: string } | undefined {
  if (typeof value === "string") {
    try {
      value = JSON.parse(value);
    } catch {
      return;
    }
  }
  if (
    record(value) &&
    value.type === "tool_execution_receipt" &&
    typeof value.execution_id === "string" &&
    typeof value.tool_name === "string" &&
    typeof value.status === "string"
  )
    return {
      execution_id: value.execution_id,
      tool_name: value.tool_name,
      status: value.status,
    };
}

const states = new Set([
  "in_progress",
  "waiting",
  "completed",
  "interrupted",
  "failed",
]);
const kinds = new Set([
  "text_message",
  "reasoning_message",
  "tool_call",
  "observation",
]);
const position = (value: unknown) =>
  typeof value === "string" && /^\d+-\d+$/.test(value);
const time = (value: unknown) =>
  typeof value === "string" && Number.isFinite(Date.parse(value));

export function isDisplayItem(item: unknown): item is DisplayItem {
  return (
    record(item) &&
    typeof item.id === "string" &&
    Number.isSafeInteger(item.ordinal) &&
    Number(item.ordinal) > 0 &&
    kinds.has(String(item.kind)) &&
    states.has(String(item.state)) &&
    position(item.first_stream_id) &&
    position(item.last_stream_id) &&
    time(item.started_at) &&
    (item.ended_at == null || time(item.ended_at)) &&
    record(item.content)
  );
}

type ItemFields = Partial<
  Pick<DisplayItem, "kind" | "state" | "last_stream_id" | "ended_at">
>;
type ItemAppend = { path: string[]; text: string };
type ItemChange =
  | { op: "create"; item: DisplayItem }
  | {
      op: "update";
      id: string;
      fields?: ItemFields;
      set?: Record<string, unknown>;
      append?: ItemAppend[];
      unset?: string[];
    };
export interface ItemPatch {
  changes: ItemChange[];
}
export interface DisplayEvent {
  run_id: string;
  attempt: number;
  sequence: number;
  event: Record<string, unknown>;
  item: ItemPatch | null;
}

const stringList = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((part) => typeof part === "string");
const fieldValidators: Record<string, (value: unknown) => boolean> = {
  kind: (value) => typeof value === "string" && kinds.has(value),
  state: (value) => typeof value === "string" && states.has(value),
  last_stream_id: position,
  ended_at: (value) => value === null || time(value),
};

export function isItemPatch(value: unknown): value is ItemPatch {
  return (
    record(value) &&
    Array.isArray(value.changes) &&
    value.changes.length > 0 &&
    value.changes.every((change: unknown) => {
      if (!record(change)) return false;
      if (change.op === "create") return isDisplayItem(change.item);
      return (
        change.op === "update" &&
        typeof change.id === "string" &&
        (change.fields === undefined ||
          (record(change.fields) &&
            Object.entries(change.fields).every(
              ([key, value]) =>
                Object.hasOwn(fieldValidators, key) &&
                fieldValidators[key](value),
            ))) &&
        (change.set === undefined || record(change.set)) &&
        (change.unset === undefined || stringList(change.unset)) &&
        (change.append === undefined ||
          (Array.isArray(change.append) &&
            change.append.every(
              (part: unknown) =>
                record(part) &&
                stringList(part.path) &&
                part.path.length > 0 &&
                typeof part.text === "string",
            )))
      );
    })
  );
}

function appendText(
  current: unknown,
  path: readonly string[],
  text: string,
): unknown {
  if (path.length === 0 && typeof current === "string") return current + text;
  if (!path.length || !record(current) || !Object.hasOwn(current, path[0]))
    throw new Error("Item patch has no text base.");
  const [key, ...rest] = path;
  return { ...current, [key]: appendText(current[key], rest, text) };
}

/** Apply one event atomically against the held baseline; return changed items only. */
export function applyItemPatch(
  items: ReadonlyMap<string, DisplayItem>,
  patch: ItemPatch | null | undefined,
): DisplayItem[] {
  const changes = new Map<string, DisplayItem>();
  for (const change of patch?.changes ?? []) {
    if (change.op === "create") {
      changes.set(change.item.id, change.item);
      continue;
    }
    const previous = changes.get(change.id) ?? items.get(change.id);
    if (!previous) throw new Error("Item patch has no item base.");
    let content = { ...previous.content, ...change.set };
    const refs = previous.content_refs && { ...previous.content_refs };
    for (const key of change.unset ?? []) delete content[key];
    if (refs)
      for (const key of [
        ...Object.keys(change.set ?? {}),
        ...(change.unset ?? []),
      ])
        delete refs[key];
    for (const { path, text } of change.append ?? []) {
      // A retained preview is not the committed prefix. Keep its reference until a set or snapshot.
      if (!refs || !Object.hasOwn(refs, path[0]))
        content = appendText(content, path, text) as Record<string, unknown>;
    }
    const updated = { ...previous, ...change.fields, content };
    if (refs && Object.keys(refs).length) updated.content_refs = refs;
    else delete updated.content_refs;
    changes.set(change.id, updated);
  }
  return [...changes.values()];
}

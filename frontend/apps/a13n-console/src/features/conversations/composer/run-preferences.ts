import { isRecord } from "../../../service-client";
import { keyPattern } from "../../models/model-options";
import type { buildRunOptions } from "./option-values";

const modelKey = new RegExp(`^${keyPattern}$`);
// Only the known ThinkingLevel values may cross the browser storage boundary.
const efforts = new Set(["minimal", "low", "medium", "high", "xhigh", "max"]);

function preferences(model: unknown, thinking: unknown) {
  return {
    model:
      typeof model === "string" && modelKey.test(model) ? model : undefined,
    thinking:
      typeof thinking === "boolean" ||
      (typeof thinking === "string" && efforts.has(thinking))
        ? thinking
        : undefined,
  };
}

export type RunPreferences = ReturnType<typeof preferences>;

export function thinkingOverrides(thinking?: RunPreferences["thinking"]) {
  return thinking === undefined
    ? "{}"
    : JSON.stringify({ model_settings: { thinking } }, null, 2);
}

export function saveRunPreferences(
  key: string,
  { options }: ReturnType<typeof buildRunOptions>,
): RunPreferences {
  const overrides = options?.overrides;
  const next = preferences(
    overrides?.model,
    overrides?.model_settings?.thinking,
  );
  try {
    if (!next.model && next.thinking === undefined)
      localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(next));
  } catch {
    // Storage may be blocked or full. Keep the selection for this panel.
  }
  return next;
}

export function readRunPreferences(key: string) {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return;
    const saved: unknown = JSON.parse(raw);
    if (isRecord(saved)) return preferences(saved.model, saved.thinking);
  } catch {
    // Unavailable storage and malformed entries must not block Composer.
  }
}

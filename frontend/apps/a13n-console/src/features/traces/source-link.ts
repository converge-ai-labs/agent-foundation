import type { Schema } from "../../shared/api";

export type TraceBackendType = NonNullable<Schema["TraceBackend"]["type"]>;

export function backendName(type: TraceBackendType) {
  return type === "langfuse" ? "Langfuse" : "Logfire";
}

export function safeTraceSource(url?: string | null) {
  try {
    const parsed = new URL(url ?? "");
    return ["http:", "https:"].includes(parsed.protocol) &&
      !parsed.username &&
      !parsed.password
      ? parsed.href
      : undefined;
  } catch {
    return undefined;
  }
}

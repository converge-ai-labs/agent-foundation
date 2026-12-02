import { expect, it } from "vitest";
import { backendName, safeTraceSource } from "./source-link";

it.each([
  ["langfuse", "Langfuse"],
  ["logfire", "Logfire"],
] as const)("names the %s external provider", (backend, name) => {
  expect(backendName(backend)).toBe(name);
});

it.each([
  null,
  undefined,
  "javascript:alert(1)",
  "https://user:password@trace.example",
  "/relative",
  "mailto:test@example.test",
])("rejects an unavailable or unsafe trace source %s", (source) => {
  expect(safeTraceSource(source)).toBeUndefined();
});

it.each(["http://localhost:3000/trace/1", "https://trace.example/trace/1"])(
  "preserves the external trace source %s",
  (source) => {
    expect(safeTraceSource(source)).toBe(source);
  },
);

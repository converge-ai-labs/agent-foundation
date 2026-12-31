import { expect, onTestFinished, vi } from "vitest";

/** Capture only the warning an error-path test intentionally provokes. */
export function expectWarning(message: string | RegExp) {
  const original = console.warn;
  let seen = false;
  const warn = vi.spyOn(console, "warn").mockImplementation((...args) => {
    const [text] = args;
    if (
      typeof text === "string" &&
      (typeof message === "string" ? text === message : message.test(text))
    ) {
      seen = true;
    } else {
      original(...args);
    }
  });
  onTestFinished(() => {
    warn.mockRestore();
    expect(seen, `Expected console warning: ${message}`).toBe(true);
  });
  return warn;
}

import { expect, it, vi } from "vitest";
import { codeTokenRoles } from "a13n-ui/code-theme";
import type { HighlightMessage, HighlightReply } from "./highlight-service";

it("resolves real Shiki colors into shared syntax roles and answers unsupported input", async () => {
  const replies: HighlightReply[] = [];
  const scope = {
    onmessage: undefined as
      ((event: { data: HighlightMessage }) => void) | undefined,
    postMessage: (reply: HighlightReply) => replies.push(reply),
  };
  vi.stubGlobal("self", scope);
  try {
    await import("./file-highlight.worker");
    const code = 'const status = "ready";\n// waiting';
    // Cold TextMate regex compilation uses part of the per-line time budget.
    scope.onmessage?.({ data: { id: 0, code, language: "ts" } });
    await vi.waitFor(() => expect(replies).toHaveLength(1));
    scope.onmessage?.({ data: { id: 1, code, language: "ts" } });
    await vi.waitFor(() => expect(replies).toHaveLength(2));
    const roles = replies[1]?.tokens.map(([from, to, role]) => [
      code.slice(from, to),
      codeTokenRoles[role],
    ]);
    expect(roles).toContainEqual(["const", "keyword"]);
    expect(
      roles?.some(
        ([text, role]) => text?.includes("ready") && role === "string",
      ),
    ).toBe(true);
    expect(
      roles?.some(
        ([text, role]) => text?.includes("waiting") && role === "comment",
      ),
    ).toBe(true);
    scope.onmessage?.({
      data: { id: 2, code: "echo hello", language: "bash" },
    });
    scope.onmessage?.({ data: { id: 3, code, language: "unknown-language" } });
    await vi.waitFor(() => expect(replies).toHaveLength(4));
    expect(replies).toContainEqual({ id: 3, tokens: [] });
    expect(
      replies.find((reply) => reply.id === 2)?.tokens.length,
    ).toBeGreaterThan(0);
  } finally {
    vi.unstubAllGlobals();
  }
});

it("retries a failed core initialization and a failed grammar load", async () => {
  const replies: HighlightReply[] = [];
  const scope = {
    onmessage: undefined as
      ((event: { data: HighlightMessage }) => void) | undefined,
    postMessage: (reply: HighlightReply) => replies.push(reply),
  };
  const loadLanguage = vi
    .fn()
    .mockRejectedValueOnce(new Error("grammar"))
    .mockResolvedValue(undefined);
  const createHighlighterCore = vi
    .fn()
    .mockRejectedValueOnce(new Error("core"))
    .mockResolvedValue({
      loadLanguage,
      codeToTokensBase: () => [
        [{ offset: 0, content: "const", color: "#d6246e" }],
      ],
    });
  vi.resetModules();
  vi.doMock("shiki/core", () => ({ createHighlighterCore }));
  vi.stubGlobal("self", scope);
  try {
    await import("./file-highlight.worker");
    for (const id of [1, 2, 3, 4]) {
      scope.onmessage?.({
        data: { id, code: "const value = 1", language: "ts" },
      });
      await vi.waitFor(() => expect(replies).toHaveLength(id));
    }
    expect(replies).toEqual([
      { id: 1, tokens: [], failed: true },
      { id: 2, tokens: [], failed: true },
      { id: 3, tokens: [[0, 5, 3]] },
      { id: 4, tokens: [[0, 5, 3]] },
    ]);
    expect(createHighlighterCore).toHaveBeenCalledTimes(2);
    expect(loadLanguage).toHaveBeenCalledTimes(2);
  } finally {
    vi.doUnmock("shiki/core");
    vi.unstubAllGlobals();
    vi.resetModules();
  }
});

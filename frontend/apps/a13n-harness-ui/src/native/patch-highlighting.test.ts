// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import {
  highlightService,
  type TokenRange,
} from "../configuration/highlight-service";
import { parsePatch } from "./patch";
import { usePatchHighlighting } from "./patch-highlighting";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("displays delivered tokens even when the global cache rejects or evicts them", () => {
  vi.stubGlobal("Worker", function Worker() {});
  const requests = new Map<string, (tokens: readonly TokenRange[]) => void>();
  const request = vi
    .spyOn(highlightService, "request")
    .mockImplementation((job, receive) => {
      requests.set(job.key!, receive);
      return () => void requests.delete(job.key!);
    });
  vi.spyOn(highlightService, "peek").mockReturnValue(undefined);
  const text =
    "@@ -0,0 +1 @@\n+const single = 1;\n@@ -0,0 +3 @@\n+const next = 2;\n";
  const patch = parsePatch(text);
  const { result, rerender } = renderHook(
    ({ first, last }) =>
      usePatchHighlighting(
        patch,
        text,
        "revision",
        "file.ts",
        null,
        first,
        last,
      ),
    {
      initialProps: { first: 0, last: 0 },
    },
  );
  expect(request).toHaveBeenCalledTimes(1);
  act(() => requests.values().next().value!([[0, 5, 3]]));
  expect(result.current.new.get(2)).toEqual([[0, 5, 3]]);
  rerender({ first: 0, last: 1 });
  expect(request).toHaveBeenCalledTimes(2);
  expect(result.current.new.get(2)).toEqual([[0, 5, 3]]);
  rerender({ first: 1, last: 1 });
  expect(result.current.new.has(2)).toBe(false);
  expect(requests.size).toBe(1);
});

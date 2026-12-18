import { QueryClient } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import type { Schema } from "../transport/client";
import { deferredThreadLinksInterval } from "./thread-links";

it("backs off deferred link reads once per response, caps the delay, and resets on success", () => {
  const jitter = vi.spyOn(Math, "random").mockReturnValue(0.5);
  const client = new QueryClient();
  const key = ["thread-links", "one"];
  const set = (refresh_deferred: boolean) =>
    client.setQueryData<Schema<"ThreadLinksView">>(key, {
      refresh_deferred,
      worktrees: [],
      urls: [],
      worktree_mode_available: false,
    });
  try {
    set(true);
    const query = client
      .getQueryCache()
      .find<Schema<"ThreadLinksView">>({ queryKey: key })!;
    expect(deferredThreadLinksInterval(query)).toBe(4500);
    expect(deferredThreadLinksInterval(query)).toBe(4500);
    for (const delay of [9000, 18000, 36000, 54000, 54000]) {
      set(true);
      expect(deferredThreadLinksInterval(query)).toBe(delay);
    }
    set(false);
    expect(deferredThreadLinksInterval(query)).toBe(false);
    set(true);
    expect(deferredThreadLinksInterval(query)).toBe(4500);
  } finally {
    client.clear();
    jitter.mockRestore();
  }
});

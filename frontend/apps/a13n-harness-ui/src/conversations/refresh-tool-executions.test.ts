// @vitest-environment jsdom
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { scheduleRefreshes, toolExecutionRefresh } from "./refresh";

it("refreshes questions and exact output for the remote tool owner, not its sibling or detail", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const keys = [
    ["thread", "owner", "tool-executions", "open-questions"],
    ["thread", "owner", "tool-executions", "output", "execution"],
    ["thread", "root", "tool-executions", "owner", 0],
    ["thread", "sibling", "tool-executions", "open-questions"],
    ["thread", "sibling", "tool-executions", "output", "unrelated"],
    ["thread", "owner", "detail"],
  ];
  const readers = keys.map(() => vi.fn(async () => "current"));
  const cleanup = keys.map((key, index) => {
    client.setQueryData(key, "previous");
    return new QueryObserver(client, {
      queryKey: key,
      queryFn: readers[index],
      staleTime: Infinity,
    }).subscribe(() => {});
  });
  try {
    scheduleRefreshes(
      client,
      [toolExecutionRefresh("owner"), toolExecutionRefresh("owner")],
      "observation",
    );
    await vi.advanceTimersByTimeAsync(200);
    expect(readers.map((queryFn) => queryFn.mock.calls.length)).toEqual([
      1, 1, 1, 0, 0, 0,
    ]);
  } finally {
    cleanup.forEach((stop) => stop());
    client.clear();
    vi.useRealTimers();
  }
});

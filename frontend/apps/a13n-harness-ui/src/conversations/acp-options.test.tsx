// @vitest-environment jsdom
import type { ReactNode } from "react";
import { act, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { createTransport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { useAcpCommands } from "./acp-options";

it("refreshes ACP commands on invalidation and session changes without a polling timer", async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async () => Response.json([]));
  vi.stubGlobal("fetch", fetcher);
  const transport = createTransport("", vi.fn());
  const client = new QueryClient();
  const { rerender, unmount } = renderHook(
    ({ cwd }) => useAcpCommands("thread-one", true, "agent-one", cwd),
    {
      initialProps: { cwd: "/first" },
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>
          <TransportContext value={transport}>{children}</TransportContext>
        </QueryClientProvider>
      ),
    },
  );
  try {
    await act(async () => vi.advanceTimersByTimeAsync(90_000));
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () =>
      client.invalidateQueries({
        queryKey: ["thread", "thread-one", "acp-commands"],
      }),
    );
    expect(fetcher).toHaveBeenCalledTimes(2);
    rerender({ cwd: "/second" });
    await act(async () => vi.advanceTimersByTimeAsync(30_000));
    expect(fetcher).toHaveBeenCalledTimes(3);
  } finally {
    unmount();
    transport.close();
    client.clear();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  }
});

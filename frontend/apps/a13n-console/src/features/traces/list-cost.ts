import { ApiError } from "../../service-client";
import { useQuery } from "@tanstack/react-query";
import { useClient } from "../../auth/context";
import type { Schema } from "../../shared/api";
import { readTraceCost } from "./cost";
import { overviewData } from "./overview";

/** Bound background reads; an incomplete trace is never presented as a total. */
export function useListCosts(
  workspace: string,
  traces: readonly Schema["Span"][],
) {
  const client = useClient();
  return useQuery({
    queryKey: [
      "trace-list-costs",
      workspace,
      traces.map((root) => [root.trace_id, root.cost_usd, root.ended_at]),
    ],
    enabled: traces.length > 0,
    retry: false,
    queryFn: async ({ signal }) => {
      const results: Record<string, string | null> = {};
      let next = 0;
      let accessError: ApiError | undefined;
      async function worker() {
        while (next < traces.length && !signal.aborted && !accessError) {
          const root = traces[next++];
          results[root.trace_id] = null;
          try {
            results[root.trace_id] = await readTraceCost(
              root,
              async (cursor) => {
                signal.throwIfAborted();
                if (accessError) return null;
                return overviewData(
                  await client
                    .workspace(workspace)
                    .GET("/api/v1/traces/{trace_id}/spans", {
                      params: {
                        path: { trace_id: root.trace_id },
                        query: { view: "overview", limit: 100, cursor },
                      },
                      signal,
                    }),
                );
              },
            );
          } catch (error) {
            signal.throwIfAborted();
            if (
              error instanceof ApiError &&
              [401, 403, 404].includes(error.status)
            ) {
              accessError = error;
              throw error;
            }
            // Failed reads leave a missing value, never a root-only subtotal.
          }
        }
      }
      await Promise.all(
        Array.from({ length: Math.min(4, traces.length) }, () => worker()),
      );
      signal.throwIfAborted();
      return results;
    },
  });
}

import { QueryClient, type Query } from "@tanstack/react-query";
import { isConnectionError } from "./client";
import type { ConnectivityStore } from "./connectivity";
import { canConnect } from "../page-lifecycle";

export function createQueries() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        networkMode: "always",
        staleTime: 15_000,
        refetchOnReconnect: false,
        // An ordinary refetch would discard the failed page direction.
        refetchOnWindowFocus: (query) => !isConnectionError(query.state.error),
      },
      mutations: { retry: false, networkMode: "always" },
    },
  });
}

/** Preserve fetchMore metadata: the same registered query behavior loads the
 * requested direction again, including infinite queries outside the transcript. */
export function recoverQueries(
  client: QueryClient,
  connection: ConnectivityStore,
) {
  const cache = client.getQueryCache();
  const attempts = new WeakMap<Query, number>();
  let closed = false;
  let verification = connection.getSnapshot().verification;
  function recover(query: Query) {
    const { phase, recoveryEpoch } = connection.getSnapshot();
    if (
      closed ||
      !canConnect() ||
      phase !== "reachable" ||
      query.state.status !== "error" ||
      query.state.fetchStatus !== "idle" ||
      !isConnectionError(query.state.error)
    )
      return;
    if (!query.isActive() || query.isStatic()) {
      connection.release(query.state.error);
      return;
    }
    if (attempts.get(query) === recoveryEpoch) {
      connection.release(query.state.error);
      return;
    }
    attempts.set(query, recoveryEpoch);
    const { fetchMeta, error } = query.state;
    void query
      .fetch(undefined, { cancelRefetch: false, meta: fetchMeta ?? undefined })
      .catch(() => {})
      .finally(() => connection.release(error));
  }
  const offConnection = connection.subscribe(() => {
    const next = connection.getSnapshot().verification;
    if (next === verification) return;
    verification = next;
    for (const query of cache.getAll()) recover(query);
  });
  const offCache = cache.subscribe((event) => {
    if (event.type !== "updated") return;
    const { query, action } = event;
    if (action.type === "success") attempts.delete(query);
    if (
      action.type === "error" &&
      isConnectionError(action.error) &&
      (attempts.get(query) === connection.getSnapshot().recoveryEpoch ||
        connection.verified(action.error))
    )
      queueMicrotask(() => recover(query));
  });
  return () => {
    closed = true;
    offConnection();
    offCache();
  };
}

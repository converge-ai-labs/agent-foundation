import { useCallback, useEffect, useMemo, useRef } from "react";
import {
  useInfiniteQuery,
  useQuery,
  useQueryClient,
  type InfiniteData,
  type Query,
  type QueryClient,
} from "@tanstack/react-query";
import { useTransport } from "../transport/context";
import {
  ApiError,
  isConnectionError,
  result,
  type Schema,
} from "../transport/client";
import { retainThreadSelections } from "./thread-updates";
import {
  isSidebarPaginationFailure,
  sidebarListFocusRefresh,
  sidebarListMeta,
  sidebarLookupMeta,
} from "./sidebar-read-feedback";
import { matchingThreadSnapshot } from "./stream";

const pendingRefreshes = new WeakSet<Query>();

export async function refreshThreadLists(client: QueryClient) {
  const cache = client.getQueryCache();
  await Promise.all(
    cache.findAll({ queryKey: ["threads"] }).map(async (query) => {
      // A hint during Show more must neither cancel pagination nor be consumed by it.
      // Coalesce hints per list, without making other Projects wait for this fetch.
      if (query.state.fetchStatus === "fetching" && query.promise) {
        query.invalidate();
        if (pendingRefreshes.has(query)) return;
        pendingRefreshes.add(query);
        try {
          await query.promise;
        } catch {
          /* Refresh after a failed observation as well. */
        } finally {
          pendingRefreshes.delete(query);
        }
      }
      // Authentication replacement may have discarded this entire query cache.
      if (
        cache.get(query.queryHash) === query &&
        !(
          query.meta?.sidebarRead === "list" &&
          isSidebarPaginationFailure(query)
        )
      ) {
        await client.invalidateQueries(
          { queryKey: query.queryKey, exact: true },
          { cancelRefetch: false },
        );
      }
    }),
  );
}

export function useThreads(
  query = "",
  projectId?: string,
  archived = false,
  {
    scope = "all",
    enabled = true,
    limit = 30,
    archivedOnly = false,
    includeActive = false,
    includeStarred = false,
    includePending = false,
    pinned,
    coordinatorThreadId,
    independentOnly = false,
    sidebar = false,
  }: {
    scope?: "all" | "projectless" | "unavailable";
    enabled?: boolean;
    limit?: number;
    archivedOnly?: boolean;
    includeActive?: boolean;
    includeStarred?: boolean;
    includePending?: boolean;
    pinned?: boolean;
    coordinatorThreadId?: string;
    independentOnly?: boolean;
    sidebar?: boolean;
  } = {},
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  const list = useInfiniteQuery({
    queryKey: [
      "threads",
      query,
      projectId,
      archived,
      scope,
      limit,
      archivedOnly,
      includeActive,
      includeStarred,
      coordinatorThreadId,
      independentOnly,
      pinned,
      sidebar,
      includePending,
    ],
    enabled,
    ...(sidebar && {
      meta: sidebarListMeta,
      refetchOnWindowFocus: sidebarListFocusRefresh,
    }),
    initialPageParam: undefined as string | undefined,
    queryFn: async ({ pageParam, signal }) => {
      const page = await result(
        client.GET("/api/threads/activity", {
          params: {
            query: {
              query: query || undefined,
              project_id: projectId,
              project_scope: scope,
              include_archived: archived,
              archived_only: archivedOnly,
              include_active: includeActive,
              include_starred: includeStarred,
              include_pending: includePending || undefined,
              pinned,
              coordinator_thread_id: coordinatorThreadId,
              independent_only: independentOnly,
              cursor: pageParam,
              limit,
            },
          },
          signal,
        }),
      );
      const retain = (row: Schema<"ThreadActivityView">) => ({
        ...row,
        thread: retainThreadSelections(queries, row.thread),
      });
      return {
        ...page,
        rows: page.rows.map(retain),
        active_rows: page.active_rows?.map(retain),
        starred_rows: page.starred_rows?.map(retain),
        pending_rows: page.pending_rows?.map(retain),
        // Pagination observes only its new page, not the rows already loaded.
        observedAt: Date.now(),
      };
    },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  // Archive toggles replace a query, not the visible list. Retain only the same
  // search/project scope, including on failure; never reuse its pagination cursor.
  const previous = useRef<{
    client: typeof client;
    identity: string;
    data: typeof list.data;
  }>(undefined);
  const identity = JSON.stringify([
    query,
    projectId,
    scope,
    limit,
    archivedOnly,
    includeActive,
    includeStarred,
    includePending,
    pinned,
    coordinatorThreadId,
    independentOnly,
  ]);
  useEffect(() => {
    if (list.isSuccess)
      previous.current = { client, identity, data: list.data };
  }, [client, identity, list.data, list.isSuccess]);
  const retained =
    previous.current?.client === client &&
    previous.current.identity === identity
      ? previous.current.data
      : undefined;
  const data = list.data ?? retained;
  const filtered = useMemo(() => {
    const keepArchived = (row: Schema<"ThreadActivityView">) =>
      archivedOnly ? row.thread.archived : archived || !row.thread.archived;
    const keep = (row: Schema<"ThreadActivityView">) =>
      keepArchived(row) &&
      (pinned === undefined ? true : Boolean(row.thread.pinned) === pinned);
    // Global pinned queries carry active workers of pinned Coordinators in active_rows.
    const keepActive = (row: Schema<"ThreadActivityView">) =>
      (keepArchived(row) ||
        (!archivedOnly &&
          independentOnly &&
          !includePending &&
          pinned === false &&
          (row.active_worker_count ?? 0) > 0)) &&
      (pinned === true
        ? Boolean(row.thread.pinned) || row.thread.role === "worker"
        : pinned === false
          ? !row.thread.pinned
          : true);
    return (
      data && {
        ...data,
        pages: data.pages.map((page) => ({
          ...page,
          rows: page.rows.filter(keep),
          ...(page.pending_rows && {
            pending_rows: page.pending_rows.filter(keep),
          }),
          ...(page.active_rows && {
            active_rows: page.active_rows.filter(keepActive),
          }),
          ...(page.starred_rows && {
            starred_rows: page.starred_rows.filter(keep),
          }),
        })),
      }
    );
  }, [data, archived, archivedOnly, independentOnly, includePending, pinned]);
  return {
    data: filtered,
    error: list.error,
    fetchNextPage: list.fetchNextPage,
    refetch: list.refetch,
    get isPending() {
      return list.isPending;
    },
    get isSuccess() {
      return list.isSuccess;
    },
    get isFetching() {
      return list.isFetching;
    },
    get isFetchNextPageError() {
      return list.isFetchNextPageError;
    },
    get isFetchingNextPage() {
      return list.isFetchingNextPage;
    },
    isPreviousData: !list.data && !!retained,
    hasNextPage: !!list.data && list.hasNextPage,
  };
}
// Missing owner anchors can be archived or outside the loaded recent pages.
export function useThreadOwners(ids: string[], enabled: boolean) {
  const { client } = useTransport();
  const owners = [...new Set(ids)].sort();
  const lookup = useQuery<Schema<"ThreadSummary">[]>({
    queryKey: ["threads", "owners", owners],
    meta: sidebarLookupMeta,
    enabled: enabled && owners.length > 0,
    queryFn: async ({ signal }) => {
      const threads: Schema<"ThreadSummary">[] = [];
      for (let offset = 0; offset < owners.length; offset += 100) {
        const page = await result(
          client.POST("/api/threads/lookup", {
            body: { thread_ids: owners.slice(offset, offset + 100) },
            signal,
          }),
        );
        threads.push(...page.threads);
      }
      return threads;
    },
  });
  // Each new owner set is a different query. Keep intersecting anchors when it
  // is pending or fails, without granting them the time of a newer observation.
  const previous = useRef<{
    client: typeof client;
    data: Schema<"ThreadSummary">[];
    updatedAt: number;
  }>(undefined);
  const { data, dataUpdatedAt } = lookup;
  useEffect(() => {
    if (data !== undefined)
      previous.current = { client, data, updatedAt: dataUpdatedAt };
  }, [client, data, dataUpdatedAt]);
  if (data !== undefined || previous.current?.client !== client) return lookup;
  return {
    ...lookup,
    data: previous.current.data.filter((thread) =>
      owners.includes(thread.thread_id),
    ),
    dataUpdatedAt: previous.current.updatedAt,
  };
}

export function useOperation(threadId: string, receipt?: string | null) {
  const { client } = useTransport();
  return useQuery({
    queryKey: ["thread", threadId, "operation", receipt],
    enabled: !!receipt,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/operations/{receipt_id}", {
          params: { path: { receipt_id: receipt! } },
          signal,
        }),
      ),
  });
}
// Merge the focused cutover without displacing observations made after the
// subscription started. Read-state and configuration versions also guard
// optimistic or already-committed edits from a lagging snapshot.
export function seedThreadSnapshot(
  client: QueryClient,
  threadId: string,
  snapshot: Schema<"ThreadFocusSnapshot">,
  requestedAt = Date.now(),
) {
  const detail = snapshot.thread;
  if (detail.thread.thread_id !== threadId) return;
  const key = ["thread", threadId, "detail"];
  const cached = client.getQueryData<Schema<"ThreadDetail">>(key);
  const current = cached?.thread;
  const next = detail.thread;
  const older =
    current &&
    (current.metadata_version > next.metadata_version ||
      current.configuration.version > next.configuration.version ||
      (current.read_state_version ?? 0) > (next.read_state_version ?? 0) ||
      (current.completion?.version ?? 0) > (next.completion?.version ?? 0));
  const write = <T>(
    queryKey: readonly unknown[],
    value: T,
    bootstrapDetail = false,
  ) => {
    const state = client.getQueryState(queryKey);
    if (
      (state?.dataUpdatedAt ?? 0) > requestedAt ||
      (state?.fetchStatus === "fetching" && state.data !== undefined)
    )
      return;
    // Fence the slower initial detail read, but leave live auxiliary reads in
    // flight: a permission request can arrive while the snapshot is replaying.
    if (bootstrapDetail) void client.cancelQueries({ queryKey, exact: true });
    client.setQueryData(queryKey, value);
  };
  if (!older) {
    write(key, detail, cached === undefined);
    write(["thread", threadId, "mcp-inputs"], snapshot.mcp_inputs ?? []);
    const operation = snapshot.root_operation;
    if (operation)
      write(
        ["thread", threadId, "operation", operation.receipt.receipt_id],
        operation,
      );
  }
  return !!cached && !matchingThreadSnapshot(cached, detail);
}

export function historySignal(signal: AbortSignal) {
  return AbortSignal.any([signal, AbortSignal.timeout(45_000)]);
}

export function retryHistoryRead(failures: number, error: Error) {
  return (
    failures < 1 &&
    !isConnectionError(error) &&
    ((error instanceof ApiError && error.status >= 500) ||
      error.name === "TimeoutError")
  );
}

function historyConflict(error: unknown) {
  return (
    error instanceof ApiError &&
    (error.code === "thread_history_continuation_changed" ||
      error.code === "thread_history_cursor_mismatch")
  );
}

export function useHistoryRecovery(
  threadId: string,
  source: string | null | undefined,
  error: unknown,
  refetch: () => Promise<unknown>,
  success: boolean,
) {
  const queries = useQueryClient();
  const attempts = useRef(0);
  const refreshSource = useCallback(
    () =>
      queries.invalidateQueries(
        { queryKey: ["thread", threadId, "detail"] },
        { cancelRefetch: false },
      ),
    [queries, threadId],
  );
  useEffect(() => {
    if (success) attempts.current = 0;
  }, [success, threadId]);
  useEffect(() => {
    if (!historyConflict(error) || attempts.current >= 2) return;
    attempts.current++;
    void refreshSource();
  }, [refreshSource, error]);
  return async () => {
    attempts.current = 0;
    if (historyConflict(error)) {
      await refreshSource();
      const current = queries
        .getQueriesData<Schema<"ThreadDetail">>({
          queryKey: ["thread", threadId, "detail"],
          type: "active",
        })
        .some(([, detail]) => detail?.continuation_id === source);
      if (current) {
        await refetch();
        return;
      }
      // Retry the active window, even when the visible turn belongs to the
      // last successful source and its replacement failed independently.
      await queries.refetchQueries(
        {
          queryKey: ["thread", threadId, "history"],
          type: "active",
          predicate: (query) => query.state.status === "error",
        },
        { cancelRefetch: false },
      );
      return;
    }
    await refetch();
  };
}

export function useThread(
  threadId: string,
  revision?: string,
  pollIdleGuest = false,
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  return useQuery<Schema<"ThreadDetail">>({
    queryKey: ["thread", threadId, "detail", ...(revision ? [revision] : [])],
    enabled: !!threadId,
    retry: retryHistoryRead,
    refetchInterval: ({ state }) =>
      pollIdleGuest && state.data?.thread.root_activity?.state === "inactive"
        ? 5000
        : false,
    queryFn: async ({ signal }) => {
      const detail = await result(
        client.GET("/api/threads/{thread_id}", {
          params: { path: { thread_id: threadId } },
          signal: historySignal(signal),
        }),
      );
      return {
        ...detail,
        thread: retainThreadSelections(queries, detail.thread),
      };
    },
  });
}
export function transcriptHistory(pages: Schema<"TranscriptPage">[] = []) {
  const entries = new Map<number, Schema<"TranscriptEntry">>();
  const turns = new Map<string, Schema<"TranscriptTurn">>();
  for (const page of pages) {
    for (const entry of [...(page.boundary_entries ?? []), ...page.entries])
      entries.set(entry.position, entry);
    for (const turn of page.turns ?? []) turns.set(turn.turn_id, turn);
  }
  return {
    entries: [...entries.values()].sort((a, b) => a.position - b.position),
    turns: [...turns.values()].sort(
      (a, b) => a.input_position - b.input_position,
    ),
  };
}

type HistorySeed = {
  continuation: string;
  data: InfiniteData<Schema<"TranscriptPage">>;
};

export function rewindHistory(
  continuation: string,
  inputPosition: number,
  history: ReturnType<typeof transcriptHistory>,
): HistorySeed {
  const entries = history.entries.filter(
    (entry) => entry.position < inputPosition,
  );
  const turns = history.turns.filter(
    (turn) => turn.end_position <= inputPosition,
  );
  return {
    continuation,
    data: {
      pages: [
        {
          continuation_id: continuation,
          entries,
          turns,
          total: (entries.at(-1)?.position ?? -1) + 1,
        },
      ],
      pageParams: [undefined],
    },
  };
}

export function useRecentHistory(
  threadId: string,
  continuation: string | null | undefined,
  enabled: boolean,
) {
  const { client } = useTransport();
  return useQuery({
    queryKey: ["thread", threadId, "app-recent", continuation],
    enabled,
    staleTime: Infinity,
    retry: retryHistoryRead,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads/{thread_id}/transcript", {
          params: {
            path: { thread_id: threadId },
            query: {
              expected_continuation_id: continuation ?? undefined,
              limit: 30,
            },
          },
          signal: historySignal(signal),
        }),
      ),
  });
}

export function useHistory(
  threadId: string,
  continuation: string | null | undefined,
  enabled: boolean,
  turnId?: string,
  rewind?: HistorySeed,
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  const resetKey = rewind?.continuation;
  const query = useInfiniteQuery({
    queryKey: [
      "thread",
      threadId,
      "history",
      continuation,
      ...(turnId ? [turnId] : []),
    ],
    enabled,
    // A selected continuation is immutable. New checkpoints use a new key;
    // returning to a cached page must not refetch every loaded history page.
    staleTime: Infinity,
    initialPageParam: undefined as string | number | undefined,
    retry: retryHistoryRead,
    queryFn: async ({
      pageParam,
      signal: querySignal,
    }): Promise<Schema<"TranscriptPage"> & { retainedBefore?: number }> => {
      const signal = historySignal(querySignal);
      if (pageParam === undefined && !turnId) {
        const page = await result(
          client.GET("/api/threads/{thread_id}/conversation", {
            params: {
              path: { thread_id: threadId },
              query: { expected_continuation_id: continuation ?? undefined },
            },
            signal,
          }),
        );
        // Keep already-read rows only where both exact checkpoints prove the
        // same sealed prefix. A branch or rewind without that proof starts fresh.
        const previous = queries
          .getQueryCache()
          .findAll({
            queryKey: ["thread", threadId, "history"],
            predicate: (item) =>
              item.queryKey.length === 4 && item.queryKey[3] !== continuation,
          })
          .sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt)[0]
          ?.state.data as HistorySeed["data"] | undefined;
        const oldPrefixes = previous?.pages[0]?.sealed_prefixes ?? {};
        const stable = Math.max(
          0,
          ...Object.entries(page.sealed_prefixes ?? {}).flatMap(
            ([digest, end]) => (oldPrefixes[digest] === end ? [end] : []),
          ),
        );
        if (!stable || resetKey || !previous) return page;
        const first = page.turns?.[0]?.input_position ?? page.total;
        const existing = transcriptHistory(previous.pages);
        let before = first;
        const turns: typeof existing.turns = [];
        for (const turn of [...existing.turns].reverse()) {
          if (turn.end_position > before || turn.end_position > stable)
            continue;
          if (turn.end_position !== before) break;
          turns.unshift(turn);
          before = turn.input_position;
        }
        if (!turns.length) return page;
        const entries = existing.entries.filter(
          (entry) => entry.position >= before && entry.position < first,
        );
        return {
          ...page,
          retainedBefore: before,
          entries: [...entries, ...page.entries],
          turns: [...turns, ...(page.turns ?? [])],
        };
      }
      return result(
        client.GET("/api/threads/{thread_id}/transcript", {
          params: {
            path: { thread_id: threadId },
            query: {
              expected_continuation_id: continuation ?? undefined,
              cursor: typeof pageParam === "string" ? pageParam : undefined,
              before_position:
                typeof pageParam === "number" ? pageParam : undefined,
              turn_id: turnId,
              limit: 30,
            },
          },
          signal,
        }),
      );
    },
    getNextPageParam: (last) =>
      last.retainedBefore !== undefined
        ? last.retainedBefore || undefined
        : (earlierHistoryCursor(last) ?? undefined),
    getPreviousPageParam: (first) => laterHistoryCursor(first) ?? undefined,
  });
  // Keep the last successful history, with its real continuation identity, while
  // a replacement loads or fails. Query placeholder data disappears on errors.
  const previous = useRef<{
    threadId: string;
    resetKey?: string;
    data: typeof query.data;
  }>(undefined);
  useEffect(() => {
    if (query.isSuccess)
      previous.current = { threadId, resetKey, data: query.data };
  }, [threadId, resetKey, query.data, query.isSuccess]);
  // A newly opened page can reuse history warmed by the workbench even while a
  // newer continuation is loading. Keep its original identity, never relabel it.
  const cached =
    !query.data && !resetKey && previous.current?.threadId !== threadId
      ? queries
          .getQueryCache()
          .findAll({ queryKey: ["thread", threadId, "history"] })
          .filter((candidate) => candidate.state.data !== undefined)
          .sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt)[0]
      : undefined;
  const retained =
    previous.current?.threadId === threadId &&
    previous.current.resetKey === resetKey
      ? previous.current.data
      : cached
        ? queries.getQueryData<NonNullable<typeof query.data>>(cached.queryKey)
        : !turnId
          ? rewind?.data
          : undefined;
  const retryRead = useHistoryRecovery(
    threadId,
    continuation,
    query.error,
    query.refetch,
    query.isSuccess,
  );
  return {
    ...query,
    retryRead,
    data: query.data ?? retained,
    hasNextPage: !!query.data && query.hasNextPage,
    isPreviousHistory: !query.data && !!retained,
  };
}

function earlierHistoryCursor(page: Schema<"TranscriptPage">) {
  return page.earlier_turns_cursor === undefined
    ? page.next_cursor
    : page.earlier_turns_cursor;
}

function laterHistoryCursor(page: Schema<"TranscriptPage">) {
  return page.later_turns_cursor === undefined
    ? page.newer_cursor
    : page.later_turns_cursor;
}

export function useTurnHistory(
  threadId: string,
  continuation: string | null | undefined,
  turn: Schema<"TranscriptTurn"> | undefined,
  enabled: boolean,
  seal?: string,
) {
  const { client } = useTransport();
  const query = useInfiniteQuery({
    queryKey: [
      "thread",
      threadId,
      "turn-history",
      seal ?? continuation,
      turn?.turn_id,
    ],
    enabled: enabled && !!turn,
    initialPageParam: undefined as number | undefined,
    staleTime: Infinity,
    retry: retryHistoryRead,
    queryFn: ({ signal, pageParam }) =>
      result(
        client.GET("/api/threads/{thread_id}/transcript", {
          params: {
            path: { thread_id: threadId },
            query: {
              expected_continuation_id: continuation ?? undefined,
              turn_id: turn!.turn_id,
              before_position: pageParam,
              limit: 40,
            },
          },
          signal: historySignal(signal),
        }),
      ),
    getNextPageParam: (page) =>
      (page.entries[0]?.position ?? 0) > (turn?.input_position ?? 0)
        ? page.entries[0]?.position
        : undefined,
  });
  const data = useMemo(
    () =>
      transcriptHistory(query.data?.pages).entries.filter(
        (entry) =>
          turn &&
          entry.position >= turn.input_position &&
          entry.position < turn.end_position,
      ),
    [query.data, turn],
  );
  const retryRead = useHistoryRecovery(
    threadId,
    continuation,
    query.error,
    query.refetch,
    query.isSuccess,
  );
  return { ...query, data: query.data ? data : undefined, retryRead };
}

// Scope identity is shared by Memory navigation and the existing live observer.
// No Thread is created by this read; empty scopes remain file-only views.
export function useMemoryThread(
  projectId: string | undefined,
  enabled: boolean,
) {
  const { client } = useTransport();
  return useQuery({
    queryKey: ["memory", "threads", projectId ?? null],
    enabled,
    refetchInterval: enabled ? 5000 : false,
    queryFn: ({ signal }) =>
      result(
        client.GET("/api/threads", {
          params: {
            query: {
              memory: true,
              project_id: projectId,
              projectless: !projectId,
              limit: 1,
            },
          },
          signal,
        }),
      ),
  });
}

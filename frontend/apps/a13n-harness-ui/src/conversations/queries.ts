import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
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
import {
  mergeThreadSelections,
  retainThreadSelections,
} from "./thread-updates";
import {
  isSidebarPaginationFailure,
  sidebarListFocusRefresh,
  sidebarListMeta,
  sidebarLookupMeta,
} from "./sidebar-read-feedback";
import { matchingThreadSnapshot } from "./stream";
import { projectDisplay } from "./display-projection";
import type { ReadingAnchor } from "./reading-anchor";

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
// subscription started. Preserve newer confirmed versioned fields instead of
// rejecting a newer continuation or activity from the snapshot.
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
  const mergedDetail = {
    ...detail,
    thread: mergeThreadSelections(detail.thread, cached?.thread),
  };
  const state = client.getQueryState(key);
  const changedSource =
    !cached || cached.continuation_id !== detail.continuation_id;
  // A detail observation made after this subscription started can already have
  // selected a newer source. On an admitted cutover, fence any older request.
  if (
    (state?.dataUpdatedAt ?? 0) <= requestedAt &&
    (changedSource || state?.fetchStatus !== "fetching")
  ) {
    if (changedSource && state?.fetchStatus === "fetching")
      void client.cancelQueries({ queryKey: key, exact: true });
    client.setQueryData(key, mergedDetail);
  }
  const write = <T>(queryKey: readonly unknown[], value: T) => {
    const previous = client.getQueryState(queryKey);
    // An auxiliary request (for example, a pending approval) can arrive while
    // the focus snapshot is replaying. Preserve later and in-flight reads.
    if (
      (previous?.dataUpdatedAt ?? 0) > requestedAt ||
      (previous?.fetchStatus === "fetching" && previous.data !== undefined)
    )
      return;
    client.setQueryData(queryKey, value);
  };
  write(["thread", threadId, "mcp-inputs"], snapshot.mcp_inputs ?? []);
  const operation = snapshot.root_operation;
  if (operation)
    write(
      ["thread", threadId, "operation", operation.receipt.receipt_id],
      operation,
    );
  return !!cached && !matchingThreadSnapshot(cached, mergedDetail);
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
    queryFn: async ({ signal }) =>
      projectDisplay(
        await result(
          client.GET("/api/threads/{thread_id}/display", {
            params: {
              path: { thread_id: threadId },
              query: { continuation_id: continuation ?? undefined, limit: 30 },
            },
            signal: historySignal(signal),
          }),
        ),
        threadId,
      ),
  });
}

type HistoryTarget = { turn_id: string } | { item_id: string; ordinal: number };

function anchorTarget(
  anchor: ReadingAnchor | undefined,
  pages: Schema<"TranscriptPage">[],
): HistoryTarget | undefined {
  if (anchor?.item) {
    const { id, ordinal } = anchor.item;
    if (
      !pages.some((page) =>
        page.entries.some(
          (entry) =>
            entry.position === ordinal &&
            (entry.parts.some((part) => part.display_id === id) ||
              entry.failures?.some((failure) => failure.id === id)),
        ),
      )
    )
      return { item_id: id, ordinal };
  } else if (
    anchor?.turn &&
    !pages.some((page) =>
      page.turns?.some(
        (turn) =>
          turn.turn_id === anchor.turn &&
          page.entries.some((entry) => entry.position === turn.input_position),
      ),
    )
  ) {
    return { turn_id: anchor.turn };
  }
}

export function useHistory(
  threadId: string,
  continuation: string | null | undefined,
  enabled: boolean,
  turnId?: string,
  rewind?: HistorySeed,
  readingAnchor?: RefObject<ReadingAnchor | undefined>,
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  const resetKey = rewind?.continuation;
  const fetchWindow = async (
    target: HistoryTarget | undefined,
    cursor: string | undefined,
    signal: AbortSignal,
  ) =>
    projectDisplay(
      await result(
        client.GET("/api/threads/{thread_id}/display", {
          params: {
            path: { thread_id: threadId },
            query: {
              continuation_id: continuation ?? undefined,
              window: "conversation",
              ...(cursor !== undefined ? { cursor } : target),
            },
          },
          signal: historySignal(signal),
        }),
      ),
      threadId,
    );
  const options = (target?: HistoryTarget) => ({
    queryKey: [
      "thread",
      threadId,
      "history",
      continuation,
      ...(target ? ["turn_id" in target ? target.turn_id : target] : []),
    ],
    enabled,
    // A selected continuation is immutable. New checkpoints use a new key;
    // returning to a cached page must not refetch every loaded history page.
    staleTime: Infinity,
    initialPageParam: undefined as string | undefined,
    retry: false,
    queryFn: ({
      pageParam,
      signal,
    }: {
      pageParam: string | undefined;
      signal: AbortSignal;
    }) => fetchWindow(target, pageParam, signal),
    getNextPageParam: (last: Schema<"TranscriptPage">) =>
      last.earlier_turns_cursor ?? undefined,
    getPreviousPageParam: (first: Schema<"TranscriptPage">) =>
      first.later_turns_cursor ?? undefined,
  });
  const latestOptions = options(turnId ? { turn_id: turnId } : undefined);
  const latest = useInfiniteQuery(latestOptions);
  type AnchorPin = {
    threadId: string;
    continuation: string;
    target: HistoryTarget;
  };
  const previous = useRef<{
    threadId: string;
    resetKey?: string;
    data: typeof latest.data;
    pin?: AnchorPin;
  }>(undefined);
  const [pin, setPin] = useState<AnchorPin>();
  const latestSource = latest.data?.pages[0]?.continuation_id;
  const matchingPin =
    !turnId && pin?.threadId === threadId && pin.continuation === continuation
      ? pin
      : undefined;
  // A pending pin still depends on the reader being away. A response can be
  // cached before this render, so distinguish a committed window from data alone.
  const droppedPin =
    matchingPin &&
    matchingPin !== previous.current?.pin &&
    readingAnchor?.current === undefined;
  if (droppedPin) setPin(undefined);
  const selectedPin = droppedPin ? undefined : matchingPin;
  const pinnedTarget = selectedPin?.target;
  // Select the re-anchor before committing a tail that would displace the reader.
  if (
    !turnId &&
    !pinnedTarget &&
    latestSource &&
    latestSource === continuation &&
    previous.current?.threadId === threadId &&
    previous.current.resetKey === resetKey &&
    previous.current.data?.pages[0]?.continuation_id !== latestSource &&
    latest.data
  ) {
    const target = anchorTarget(readingAnchor?.current, latest.data.pages);
    if (target) setPin({ threadId, continuation: latestSource, target });
  }
  const anchorOptions = options(pinnedTarget);
  const anchored = useInfiniteQuery({
    ...anchorOptions,
    enabled: enabled && !!pinnedTarget,
  });
  const anchorUnavailable =
    !!pinnedTarget &&
    !anchored.data &&
    anchored.error instanceof ApiError &&
    anchored.error.code === "display_content_missing";
  const useAnchor = !!pinnedTarget && !anchorUnavailable;
  const query = useAnchor ? anchored : latest;
  const queryKey = useAnchor ? anchorOptions.queryKey : latestOptions.queryKey;
  useEffect(() => {
    if (query.isSuccess)
      previous.current = {
        threadId,
        resetKey,
        data: query.data,
        pin: useAnchor ? selectedPin : undefined,
      };
  }, [threadId, resetKey, query.data, query.isSuccess, useAnchor, selectedPin]);
  // Warm observers share the exact latest query; jump windows are never a tail fallback.
  const cached =
    !query.data &&
    !resetKey &&
    !turnId &&
    previous.current?.threadId !== threadId
      ? queries
          .getQueryCache()
          .findAll({ queryKey: ["thread", threadId, "history"] })
          .filter(
            (candidate) =>
              candidate.queryKey.length === 4 &&
              candidate.state.data !== undefined,
          )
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
  const clearAnchor = useCallback(() => setPin(undefined), []);
  const openingSource = JSON.stringify(queryKey);
  const earlierCursor = query.data?.pages.at(-1)?.earlier_turns_cursor;
  const [openingFailure, setOpeningFailure] = useState<{
    source: string;
    cursor: string;
  }>();
  const openingEarlierFailed =
    openingFailure?.source === openingSource &&
    openingFailure.cursor === earlierCursor;
  const loadOpeningEarlier = () => {
    // Own only this speculative fetch. The shared query may also be observed by
    // LiveThreadsProvider; aborting it by key would cancel unrelated reads.
    const controller = new AbortController();
    const cursor = earlierCursor;
    const done = async () => {
      if (!cursor || queries.getQueryState(queryKey)?.fetchStatus !== "idle")
        return false;
      const page = await fetchWindow(
        undefined,
        cursor,
        controller.signal,
      ).catch((error: unknown) => {
        if (!controller.signal.aborted)
          setOpeningFailure({ source: openingSource, cursor });
        throw error;
      });
      if (controller.signal.aborted || page.earlier_turns_cursor === cursor)
        return false;
      if (queries.getQueryState(queryKey)?.fetchStatus !== "idle") return false;
      let inserted = false;
      queries.setQueryData<typeof query.data>(queryKey, (data) => {
        if (!data || data.pages.at(-1)?.earlier_turns_cursor !== cursor)
          return data;
        inserted = true;
        return {
          pages: [...data.pages, page],
          pageParams: [...data.pageParams, cursor],
        };
      });
      return inserted;
    };
    return { done: done(), cancel: () => controller.abort() };
  };
  const { fetchNextPage } = query;
  const fetchEarlier = useCallback(
    (opts?: Parameters<typeof fetchNextPage>[0]) => {
      if (openingEarlierFailed) setOpeningFailure(undefined);
      return fetchNextPage(opts);
    },
    [openingEarlierFailed, fetchNextPage],
  );
  return {
    ...query,
    retryRead,
    data: query.data ?? retained,
    hasNextPage: query.data
      ? query.hasNextPage
      : !!retained?.pages.at(-1)?.earlier_turns_cursor,
    isPreviousHistory: !query.data && !!retained,
    anchorUnavailable,
    clearAnchor,
    openingSource,
    openingEarlierFailed,
    loadOpeningEarlier,
    fetchNextPage: fetchEarlier,
  };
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

import { useCallback, useMemo } from "react";
import type { Schema } from "../transport/client";
import { useThreadOwners, type useThreads } from "./queries";
import {
  useResultObservations,
  useResultTracker,
  type ObservationChange,
} from "./results";

import {
  reconcileNavigationRows,
  projectNavigationOwners,
  type NavigationRow,
} from "./navigation-projection";
export type { NavigationRow } from "./navigation-projection";

export function navigationPagination(
  list: Pick<
    ReturnType<typeof useThreads>,
    "data" | "hasNextPage" | "fetchNextPage"
  >,
  rows: NavigationRow[],
) {
  const known = new Set(
    rows
      .filter(({ thread }) => !thread.archived)
      .map(({ thread }) => thread.thread_id),
  );
  const last = list.data?.pages.at(-1);
  return {
    hasMore: list.hasNextPage && last !== undefined && known.size < last.total,
    async loadMore() {
      // Selected and unread observations can already show rows beyond the
      // cursor. Walk past pages containing only those same rows in one click.
      let pages = list.data?.pages.length ?? 0;
      for (;;) {
        const result = await list.fetchNextPage({ cancelRefetch: false });
        const fetched = result.data?.pages;
        if (
          !result.hasNextPage ||
          result.isError ||
          !fetched ||
          fetched.length <= pages
        )
          return;
        if (
          fetched
            .slice(pages)
            .some((page) =>
              page.rows.some(({ thread }) => !known.has(thread.thread_id)),
            )
        )
          return;
        pages = fetched.length;
      }
    },
  };
}

// Project and chronological navigation share observation freshness and ownership.
export function useNavigationObservations({
  list,
  enabled,
  belongs,
  selected,
  selectedUpdatedAt,
}: {
  list: Pick<ReturnType<typeof useThreads>, "data">;
  enabled: boolean;
  belongs: (thread: Schema<"ThreadSummary">) => boolean;
  selected?: Schema<"ThreadSummary">;
  selectedUpdatedAt: number;
}) {
  const tracker = useResultTracker();
  const loaded = useMemo(
    () =>
      new Set(
        list.data?.pages
          .flatMap((page) => [
            ...page.rows,
            ...(page.active_rows ?? []),
            ...(page.starred_rows ?? []),
            ...(page.pending_rows ?? []),
          ])
          .map(({ thread }) => thread.thread_id),
      ),
    [list.data],
  );
  const matches = useCallback(
    ({ id, before, after }: ObservationChange) =>
      id === selected?.thread_id ||
      loaded.has(id) ||
      [before, after].some(
        (item) =>
          item &&
          item.thread.thread_id !== "thread_bot" &&
          !item.thread.hidden &&
          !item.thread.archived &&
          item.thread.unread &&
          item.thread.role !== "worker" &&
          belongs(item.thread),
      ),
    [belongs, loaded, selected?.thread_id],
  );
  const results = useResultObservations(matches);
  const included = (thread: Schema<"ThreadSummary">) =>
    thread.thread_id !== "thread_bot" && !thread.hidden && belongs(thread);
  const { observed, ownerIds, anchoredOwnerIds } = reconcileNavigationRows(
    list.data?.pages ?? [],
    results,
    included,
    selected,
    selectedUpdatedAt,
    (id) => tracker?.isUnread(id) ?? false,
  );
  const owners = useThreadOwners(
    [...ownerIds].filter((id) => {
      if (observed.has(id)) return false;
      if (anchoredOwnerIds.has(id)) return true;
      return !results.get(id)?.thread.archived;
    }),
    enabled,
  );
  const { activeWorkerCounts, ownersWithObservedWorkers } =
    projectNavigationOwners(
      observed,
      ownerIds,
      owners.data ?? [],
      owners.dataUpdatedAt,
      included,
    );
  return {
    observed,
    ownerIds,
    anchoredOwnerIds,
    activeWorkerCounts,
    ownersWithObservedWorkers,
    tracker,
  };
}

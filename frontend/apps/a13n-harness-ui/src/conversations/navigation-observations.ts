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
} from "./navigation-projection";
export type { NavigationRow } from "./navigation-projection";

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
          !item.thread.archived &&
          item.thread.unread &&
          item.thread.role !== "worker" &&
          belongs(item.thread),
      ),
    [belongs, loaded, selected?.thread_id],
  );
  const results = useResultObservations(matches);
  const included = (thread: Schema<"ThreadSummary">) =>
    thread.thread_id !== "thread_bot" && belongs(thread);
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

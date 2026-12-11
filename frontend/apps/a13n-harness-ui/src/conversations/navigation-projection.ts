import type { Schema } from "../transport/client";
import type { ResultObservation } from "./results";

type Thread = Schema<"ThreadSummary">;
export type NavigationRow = Pick<Schema<"ThreadActivityView">, "thread"> &
  Partial<Schema<"ThreadActivityView">> & { observedAt?: number };

type NavigationPage = {
  rows: NavigationRow[];
  active_rows?: NavigationRow[];
  starred_rows?: NavigationRow[];
  pending_rows?: NavigationRow[];
  observedAt: number;
};

export function reconcileNavigationRows(
  pages: NavigationPage[],
  results: ReadonlyMap<string, ResultObservation>,
  included: (thread: Thread) => boolean,
  selected: Thread | undefined,
  selectedUpdatedAt: number,
  isUnread: (id: string) => boolean,
) {
  // The selected detail can arrive before a slower sidebar refresh. Use that
  // observation for this row, without replacing other Projects or page cursors.
  const observed = new Map<string, NavigationRow>();
  const observeRows = (rows: NavigationRow[], pageObservedAt: number) => {
    for (const row of rows)
      if (included(row.thread))
        observed.set(row.thread.thread_id, {
          ...row,
          observedAt: row.observedAt ?? pageObservedAt,
        });
  };
  for (const page of pages) observeRows(page.rows, page.observedAt);
  const firstPage = pages[0];
  if (firstPage) {
    observeRows(firstPage.active_rows ?? [], firstPage.observedAt);
    observeRows(firstPage.starred_rows ?? [], firstPage.observedAt);
    observeRows(firstPage.pending_rows ?? [], firstPage.observedAt);
  }
  for (const { thread, observedAt } of results.values()) {
    const row = observed.get(thread.thread_id);
    if (row && observedAt <= (row.observedAt ?? 0)) continue;
    if (!included(thread)) {
      observed.delete(thread.thread_id);
      continue;
    }
    if (
      observed.has(thread.thread_id) ||
      (!thread.archived &&
        thread.role !== "worker" &&
        isUnread(thread.thread_id))
    )
      observed.set(thread.thread_id, { ...row, thread, observedAt });
  }
  if (selected && included(selected)) {
    const existing = observed.get(selected.thread_id);
    const resultObservedAt = results.get(selected.thread_id)?.observedAt ?? -1;
    if (
      existing
        ? selectedUpdatedAt >
          Math.max(existing.observedAt ?? -1, resultObservedAt)
        : selectedUpdatedAt >= resultObservedAt
    ) {
      observed.set(selected.thread_id, {
        ...existing,
        thread: selected,
        observedAt: selectedUpdatedAt,
      });
    }
  }
  // Metadata/activity responses can arrive after a read-state mutation. Their
  // request timestamp does not supersede that independent durable revision.
  for (const [id, row] of observed) {
    const reading = results.get(id)?.thread;
    if (
      reading &&
      (reading.read_state_version ?? 0) > (row.thread.read_state_version ?? 0)
    )
      observed.set(id, {
        ...row,
        thread: {
          ...row.thread,
          unread: reading.unread,
          read_state_version: reading.read_state_version,
          completion: reading.completion,
        },
      });
  }
  const ownerIds = new Set(
    [...observed.values()]
      .filter((row) => !row.thread.archived && row.thread.coordinator_thread_id)
      .map((row) => row.thread.coordinator_thread_id!),
  );
  // Idle unselected workers still surface unarchived off-page owners, but must
  // never keep an archived Coordinator visible in default navigation lists.
  const anchoredOwnerIds = new Set(
    [...observed.values()]
      .filter(
        (row) =>
          !row.thread.archived &&
          row.thread.coordinator_thread_id &&
          (row.thread.root_activity.state !== "inactive" ||
            row.thread.thread_id === selected?.thread_id),
      )
      .map((row) => row.thread.coordinator_thread_id!),
  );
  return { observed, ownerIds, anchoredOwnerIds };
}

export function projectNavigationOwners(
  observed: Map<string, NavigationRow>,
  ownerIds: ReadonlySet<string>,
  owners: Thread[],
  ownersUpdatedAt: number,
  included: (thread: Thread) => boolean,
) {
  for (const thread of owners) {
    if (
      included(thread) &&
      ownerIds.has(thread.thread_id) &&
      !observed.has(thread.thread_id)
    )
      observed.set(thread.thread_id, {
        thread,
        observedAt: ownersUpdatedAt,
      });
  }
  // Root pages project the complete count; observed workers can supply a
  // lower bound when an owner's activity row is missing or older.
  const activeWorkerCounts = new Map<string, number>();
  const observedActiveCounts = new Map<string, number>();
  const ownersWithObservedWorkers = new Set<string>();
  for (const { thread, observedAt, active_worker_count } of observed.values()) {
    if (active_worker_count)
      activeWorkerCounts.set(thread.thread_id, active_worker_count);
    const owner = thread.coordinator_thread_id;
    if (thread.archived || thread.role !== "worker" || !owner) continue;
    const ownerRow = observed.get(owner);
    const newer = (observedAt ?? 0) > (ownerRow?.observedAt ?? 0);
    if (
      thread.root_activity.state !== "inactive" &&
      (ownerRow?.active_worker_count == null || newer)
    )
      observedActiveCounts.set(
        owner,
        (observedActiveCounts.get(owner) ?? 0) + 1,
      );
    // A fresh zero remains authoritative over earlier worker evidence.
    if (ownerRow?.thread.unarchived_worker_count == null || newer)
      ownersWithObservedWorkers.add(owner);
  }
  for (const [owner, count] of observedActiveCounts)
    activeWorkerCounts.set(
      owner,
      Math.max(count, activeWorkerCounts.get(owner) ?? 0),
    );
  return { activeWorkerCounts, ownersWithObservedWorkers };
}

export function groupProjectNavigationRows(
  observed: Iterable<NavigationRow>,
  anchoredOwnerIds: ReadonlySet<string>,
  activeWorkerCounts: ReadonlyMap<string, number>,
  isUnread: (id: string) => boolean,
) {
  const activeRows: NavigationRow[] = [];
  const unreadRows: NavigationRow[] = [];
  const recentRows: NavigationRow[] = [];
  let unreadCount = 0;
  for (const row of observed) {
    if (row.thread.role === "worker") continue;
    const hasActiveWorkers = activeWorkerCounts.has(row.thread.thread_id);
    if (
      row.thread.archived &&
      !hasActiveWorkers &&
      !anchoredOwnerIds.has(row.thread.thread_id)
    )
      continue;
    const unread = !row.thread.archived && isUnread(row.thread.thread_id);
    if (unread) unreadCount++;
    (row.thread.root_activity.state !== "inactive" || hasActiveWorkers
      ? activeRows
      : unread
        ? unreadRows
        : recentRows
    ).push(row);
  }
  const byTouch = (a: NavigationRow, b: NavigationRow) => {
    const left = a.thread.touched_at ?? a.thread.created_at;
    const right = b.thread.touched_at ?? b.thread.created_at;
    return left && right
      ? right.localeCompare(left) ||
          b.thread.thread_id.localeCompare(a.thread.thread_id)
      : 0;
  };
  activeRows.sort(byTouch);
  unreadRows.sort(byTouch);
  recentRows.sort(
    (a, b) =>
      Number(!!b.thread.starred) - Number(!!a.thread.starred) || byTouch(a, b),
  );
  return { activeRows, unreadRows, recentRows, unreadCount };
}

export function projectRowVisibility(
  recentStart: number,
  selected: Thread | undefined,
  showAll: boolean,
) {
  const selectedRootId = selected?.coordinator_thread_id ?? selected?.thread_id;
  return (row: NavigationRow, index: number) =>
    row.thread.thread_id === selectedRootId ||
    showAll ||
    index < recentStart + 5;
}

export type StatusGroup = "attention" | "active" | "completed";

export function navigationStatus(row: NavigationRow): {
  group: StatusGroup;
  priority: number;
} {
  if (row.thread.root_activity.state !== "inactive")
    return { group: "active", priority: 0 };
  if (row.pending_decision || row.waiting_worker)
    return { group: "attention", priority: 0 };
  if ((row.active_worker_count ?? 0) > 0)
    return { group: "active", priority: 0 };
  const outcome = row.thread.last_execution?.status;
  if (outcome === "failed" || outcome === "unknown")
    return { group: "attention", priority: 1 };
  if (row.thread.unread) return { group: "attention", priority: 2 };
  return { group: "completed", priority: 0 };
}

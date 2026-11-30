import type { InfiniteData, Query, QueryClient } from "@tanstack/react-query";
import { result, type Schema, type Transport } from "../transport/client";
import { scheduleRefresh } from "./refresh";
import { retainThreadSelections } from "./thread-updates";
import type { ResultTracker } from "./results";

type ObservedRow = Row & { observedAt?: number };
type Page = Schema<"ThreadActivityPage"> & {
  observedAt: number;
  rows: ObservedRow[];
  active_rows?: ObservedRow[];
  starred_rows?: ObservedRow[];
};
type Row = Schema<"ThreadActivityView">;
type Pending = {
  ids: Map<string, ResultTracker | undefined>;
  timer?: ReturnType<typeof setTimeout>;
  running: boolean;
};
const pending = new WeakMap<QueryClient, Pending>();

function belongs(query: Query, row: Row, client: QueryClient) {
  const [, , projectId, archived, scope, , archivedOnly] = query.queryKey;
  const [, , , , , , , , , coordinatorId, independentOnly] = query.queryKey;
  const thread = row.thread;
  if (coordinatorId && thread.coordinator_thread_id !== coordinatorId)
    return false;
  if (independentOnly && thread.role === "worker") return false;
  if (archivedOnly ? !thread.archived : !archived && thread.archived)
    return false;
  const project = thread.configuration.project_id;
  if (projectId && project !== projectId) return false;
  if (scope === "projectless" && project != null) return false;
  if (scope === "unavailable") {
    const projects = client.getQueryData<Schema<"ProjectSummary">[]>([
      "projects",
    ]);
    if (
      project == null ||
      projects?.some((item) => item.project_id === project)
    )
      return false;
  }
  // Search membership is server-owned (Unicode folding and excerpt matching).
  return true;
}

export function applyActivityUpdates(
  client: QueryClient,
  rows: Row[],
  ids: string[],
  observed?: ReadonlyMap<Query, unknown>,
) {
  const observedAt = Date.now();
  const updates = new Map(
    rows.map((row) => [
      row.thread.thread_id,
      {
        ...row,
        observedAt,
        thread: retainThreadSelections(client, row.thread),
      },
    ]),
  );
  for (const query of client
    .getQueryCache()
    .findAll({ queryKey: ["threads"] })) {
    if (query.queryKey.length === 3 && query.queryKey[1] === "owners") {
      const owners = query.queryKey[2] as string[];
      if (ids.some((id) => owners.includes(id)))
        scheduleRefresh(client, (candidate) => candidate === query);
      continue;
    }
    const data = query.state.data as InfiniteData<Page> | undefined;
    if (!data?.pages) {
      // An initial read can also predate the hint. It has no rows with which to
      // establish old membership, so reconcile it after its own request settles.
      if (query.state.fetchStatus === "fetching")
        scheduleRefresh(client, (candidate) => candidate === query);
      continue;
    }
    const existing = new Map(
      data.pages
        .flatMap((page) => [
          ...page.rows,
          ...(page.active_rows ?? []),
          ...(page.starred_rows ?? []),
        ])
        .map((row) => [row.thread.thread_id, row]),
    );
    let reconcile = false;
    let affected = false;
    for (const id of ids) {
      const old = existing.get(id);
      const next = updates.get(id);
      if (!old && (!next || !belongs(query, next, client))) continue;
      affected = true;
      // Content-only checkpoints replace one normalized row. Membership, order,
      // search and active/inactive transitions reconcile only affected lists.
      if (
        !old ||
        !next ||
        !belongs(query, next, client) ||
        (query.queryKey[1] &&
          (old.thread.title !== next.thread.title ||
            old.thread.excerpt?.first_input !==
              next.thread.excerpt?.first_input ||
            old.thread.excerpt?.latest_input !==
              next.thread.excerpt?.latest_input ||
            old.thread.excerpt?.latest_reply !==
              next.thread.excerpt?.latest_reply)) ||
        old.thread.touched_at !== next.thread.touched_at ||
        old.thread.archived !== next.thread.archived ||
        old.thread.starred !== next.thread.starred ||
        old.thread.configuration.project_id !==
          next.thread.configuration.project_id ||
        (old.thread.root_activity.state === "inactive") !==
          (next.thread.root_activity.state === "inactive")
      ) {
        reconcile = true;
      }
    }
    if (!affected) continue;
    if (
      query.state.fetchStatus === "fetching" ||
      (observed && observed.get(query) !== data)
    ) {
      scheduleRefresh(client, (candidate) => candidate === query);
      continue;
    }
    client.setQueryData<InfiniteData<Page>>(query.queryKey, {
      ...data,
      pages: data.pages.map((page) => ({
        ...page,
        rows: page.rows.flatMap((row) => {
          const id = row.thread.thread_id;
          if (!ids.includes(id)) return [row];
          const next = updates.get(id);
          return next && belongs(query, next, client) ? [next] : [];
        }),
        active_rows: (page.active_rows ?? []).flatMap((row) => {
          const id = row.thread.thread_id;
          if (!ids.includes(id)) return [row];
          const next = updates.get(id);
          return next && belongs(query, next, client) ? [next] : [];
        }),
        starred_rows: (page.starred_rows ?? []).flatMap((row) => {
          const id = row.thread.thread_id;
          if (!ids.includes(id)) return [row];
          const next = updates.get(id);
          return next && belongs(query, next, client) ? [next] : [];
        }),
      })),
    });
    if (reconcile) scheduleRefresh(client, (candidate) => candidate === query);
  }
}

export function refreshActivity(
  client: QueryClient,
  transport: Transport,
  threadId: string,
  results?: ResultTracker | null,
) {
  if (transport.shareId) {
    void client.invalidateQueries({ queryKey: ["shared-threads"] });
    return;
  }
  let work = pending.get(client);
  if (!work) {
    work = { ids: new Map(), running: false };
    pending.set(client, work);
  }
  work.ids.set(threadId, results ?? work.ids.get(threadId));
  if (work.timer || work.running) return;
  const batch = work;
  batch.timer = setTimeout(() => {
    batch.timer = undefined;
    batch.running = true;
    void (async () => {
      while (batch.ids.size) {
        const entries = [...batch.ids].slice(0, 100);
        const ids = entries.map(([id]) => id);
        ids.forEach((id) => batch.ids.delete(id));
        const fallback = () => {
          for (const [id, tracker] of entries) tracker?.invalidate(id);
        };
        const queries = client
          .getQueryCache()
          .findAll({ queryKey: ["threads"] });
        if (!queries.length) {
          fallback();
          continue;
        }
        // Do not wait for unrelated pagination before looking up this Thread.
        // applyActivityUpdates reconciles affected lists whose reads overlap.
        const observed = new Map(
          queries.map((query) => [query, query.state.data]),
        );
        const observedAt = Date.now();
        try {
          const rows = await result(
            transport.client.POST("/api/threads/activity/lookup", {
              body: { thread_ids: ids },
            }),
          );
          if (
            queries.some(
              (query) => client.getQueryCache().get(query.queryHash) === query,
            )
          )
            applyActivityUpdates(client, rows, ids, observed);
          const trackers = new Map<ResultTracker, string[]>();
          for (const [id, tracker] of entries) {
            if (tracker) {
              const requested = trackers.get(tracker) ?? [];
              requested.push(id);
              trackers.set(tracker, requested);
            }
          }
          for (const [tracker, requested] of trackers) {
            const matching = new Set(requested);
            tracker.observeLookup(
              requested,
              rows.flatMap(({ thread }) =>
                matching.has(thread.thread_id) ? [thread] : [],
              ),
              observedAt,
            );
          }
        } catch {
          // A failed lookup cannot establish membership: the hint may introduce
          // a new row. Reconcile captured collections once, without spinning or
          // relying on valid resume (which deliberately skips full refreshes).
          fallback();
          scheduleRefresh(client, (query) => queries.includes(query));
        }
      }
    })().finally(() => {
      batch.running = false;
    });
  }, 100);
}

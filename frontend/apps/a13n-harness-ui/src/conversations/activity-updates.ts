import { navigationStatus } from "./navigation-projection";
import { canConnect, pageLifecycle } from "../page-lifecycle";
import {
  replaceEqualDeep,
  type InfiniteData,
  type Query,
  type QueryClient,
} from "@tanstack/react-query";
import { result, type Schema, type Transport } from "../transport/client";
import { scheduleRefresh, type RefreshSource } from "./refresh";
import { retainThreadSelections } from "./thread-updates";
import type { ResultTracker } from "./results";

type ObservedRow = Row & { observedAt?: number };
type Page = Schema<"ThreadActivityPage"> & {
  observedAt: number;
  rows: ObservedRow[];
  active_rows?: ObservedRow[];
  pending_rows?: ObservedRow[];
  starred_rows?: ObservedRow[];
};
type Row = Schema<"ThreadActivityView">;
type Pending = {
  transport: Transport;
  dispose: () => void;
  ids: Map<string, { tracker?: ResultTracker; source: RefreshSource }>;
  unobserve?: () => void;
  timer?: ReturnType<typeof setTimeout>;
  running: boolean;
  nextAt: number;
  failures: number;
};
const pending = new WeakMap<QueryClient, Pending>();
const cadenceMs = 500;
const maxBackoffMs = 15_000;

function belongs(query: Query, row: Row, client: QueryClient) {
  const [, , projectId, archived, scope, , archivedOnly, includeActive] =
    query.queryKey;
  const [
    ,
    ,
    ,
    ,
    ,
    ,
    ,
    ,
    ,
    coordinatorId,
    independentOnly,
    pinned,
    ,
    includePending,
  ] = query.queryKey;
  const thread = row.thread;
  if (coordinatorId && thread.coordinator_thread_id !== coordinatorId)
    return false;
  if (independentOnly && thread.role === "worker") return false;
  if (
    thread.hidden ||
    (thread.thread_id === "thread_bot" && (independentOnly || pinned === true))
  )
    return false;
  const archivedAnchor =
    includeActive &&
    independentOnly &&
    pinned === false &&
    !includePending &&
    (row.active_worker_count ?? 0) > 0;
  if (
    archivedOnly
      ? !thread.archived
      : !archived && thread.archived && !archivedAnchor
  )
    return false;
  if (pinned === true) {
    if (!thread.pinned) {
      if (thread.role !== "worker" || !thread.coordinator_thread_id)
        return false;
      const data = query.state.data as InfiniteData<Page> | undefined;
      const ownsPinnedCoordinator = data?.pages.some((page) =>
        page.rows.some(
          (item) =>
            item.thread.thread_id === thread.coordinator_thread_id &&
            item.thread.pinned &&
            !item.thread.archived,
        ),
      );
      if (!ownsPinnedCoordinator) return false;
    }
  }
  if (pinned === false && thread.pinned) return false;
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
  actionIds?: ReadonlySet<string>,
  overlap?: (query: Query, ids: string[]) => void,
  before?: ReadonlyMap<Query, number>,
) {
  const refresh = (query: Query, affected: string[]) =>
    scheduleRefresh(
      client,
      (candidate) => candidate === query,
      200,
      !actionIds || affected.some((id) => actionIds.has(id))
        ? "action"
        : "observation",
    );
  const observedAt = Date.now();
  const idsSet = new Set(ids);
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
      const affected = owners.filter((id) => idsSet.has(id));
      if (affected.length) refresh(query, affected);
      continue;
    }
    const data = query.state.data as InfiniteData<Page> | undefined;
    if (!data?.pages) {
      // An initial read can also predate the hint. It has no rows with which to
      // establish old membership, so reconcile it after its own request settles.
      if (query.state.fetchStatus === "fetching") refresh(query, ids);
      continue;
    }
    const existing = new Map<string, ObservedRow>();
    for (const page of data.pages) {
      for (const rows of [
        page.rows,
        page.active_rows,
        page.starred_rows,
        page.pending_rows,
      ]) {
        for (const row of rows ?? [])
          if (idsSet.has(row.thread.thread_id))
            existing.set(row.thread.thread_id, row);
      }
    }
    const reconcile: string[] = [];
    const affected: string[] = [];
    const statusMode = query.queryKey[13] === true;
    const partitionActiveOwners =
      query.queryKey[7] === true &&
      query.queryKey[10] === true &&
      query.queryKey[11] !== true;
    for (const id of ids) {
      const old = existing.get(id);
      const next = updates.get(id);
      if (!old && (!next || !belongs(query, next, client))) continue;
      affected.push(id);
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
        (statusMode &&
          navigationStatus(old).group !== navigationStatus(next).group) ||
        (partitionActiveOwners &&
          (old.active_worker_count ?? 0) > 0 !==
            (next.active_worker_count ?? 0) > 0) ||
        old.thread.touched_at !== next.thread.touched_at ||
        old.thread.archived !== next.thread.archived ||
        old.thread.starred !== next.thread.starred ||
        Boolean(old.thread.pinned) !== Boolean(next.thread.pinned) ||
        old.thread.pinned_at !== next.thread.pinned_at ||
        old.thread.configuration.project_id !==
          next.thread.configuration.project_id ||
        (old.thread.root_activity.state === "inactive") !==
          (next.thread.root_activity.state === "inactive")
      ) {
        reconcile.push(id);
      }
    }
    if (!affected.length) continue;
    // A list fetch can publish newer rows and finish while the lookup is in flight.
    // A benign overlap needs a fresh row, not a fresh collection.
    if (
      overlap &&
      ((before && before.get(query) !== query.state.dataUpdateCount) ||
        (query.state.fetchStatus === "fetching" && !reconcile.length))
    ) {
      overlap(query, affected);
      continue;
    }
    const updateRows = (rows?: ObservedRow[]) => {
      let updated: ObservedRow[] | undefined;
      rows?.forEach((row, index) => {
        const id = row.thread.thread_id;
        let next: ObservedRow | undefined = row;
        if (idsSet.has(id)) {
          const incoming = updates.get(id);
          next =
            incoming && belongs(query, incoming, client)
              ? replaceEqualDeep(row, incoming)
              : undefined;
        }
        if (next !== row) updated ??= rows.slice(0, index);
        if (next && updated) updated.push(next);
      });
      return updated ?? rows;
    };
    let anyChanged = false;
    const pages = data.pages.map((page) => {
      const rows = updateRows(page.rows)!;
      const active_rows = updateRows(page.active_rows);
      const starred_rows = updateRows(page.starred_rows);
      const pending_rows = updateRows(page.pending_rows);
      if (
        rows === page.rows &&
        active_rows === page.active_rows &&
        starred_rows === page.starred_rows &&
        pending_rows === page.pending_rows
      )
        return page;
      anyChanged = true;
      return {
        ...page,
        rows,
        ...(active_rows && { active_rows }),
        ...(starred_rows && { starred_rows }),
        ...(pending_rows && { pending_rows }),
      };
    });
    if (anyChanged)
      client.setQueryData<InfiniteData<Page>>(query.queryKey, {
        ...data,
        pages,
      });
    if (reconcile.length) refresh(query, reconcile);
  }
}

export function refreshActivity(
  client: QueryClient,
  transport: Transport,
  threadId: string,
  results?: ResultTracker | null,
  source: RefreshSource = "action",
) {
  if (transport.shareId) {
    void client.invalidateQueries({ queryKey: ["shared-threads"] });
    return;
  }
  if (transport.signal.aborted) return;
  let work = pending.get(client);
  if (work?.transport !== transport) {
    work?.dispose();
    const next: Pending = {
      transport,
      ids: new Map(),
      running: false,
      nextAt: 0,
      failures: 0,
      dispose: () => {
        clearTimeout(next.timer);
        next.unobserve?.();
        next.ids.clear();
        transport.signal.removeEventListener("abort", next.dispose);
        if (pending.get(client) === next) pending.delete(client);
      },
    };
    transport.signal.addEventListener("abort", next.dispose, { once: true });
    pending.set(client, next);
    work = next;
  }
  const batch = work;
  const current = () => pending.get(client) === batch;
  const dirty = (
    id: string,
    tracker: ResultTracker | null | undefined,
    origin: RefreshSource,
  ) => {
    const existing = batch.ids.get(id);
    batch.ids.set(id, {
      tracker: tracker ?? existing?.tracker,
      source: existing?.source === "action" ? "action" : origin,
    });
  };
  dirty(threadId, results, source);
  const schedule = (expedite = false) => {
    if (!batch.ids.size || batch.running || !current()) return;
    if (expedite) {
      clearTimeout(batch.timer);
      batch.timer = undefined;
    }
    if (batch.timer !== undefined) return;
    const hasAction = [...batch.ids.values()].some(
      ({ source }) => source === "action",
    );
    if (!canConnect() && !hasAction) {
      batch.unobserve ??= pageLifecycle.subscribe(() => {
        if (!canConnect()) return;
        batch.unobserve?.();
        batch.unobserve = undefined;
        schedule();
      });
      return;
    }
    // A single bounded request per tick, even when hints keep arriving during reads.
    const delay = hasAction ? 0 : Math.max(0, batch.nextAt - Date.now(), 16);
    batch.timer = setTimeout(() => {
      batch.timer = undefined;
      batch.running = true;
      void collect().finally(() => {
        batch.running = false;
        schedule();
      });
    }, delay);
  };
  const collect = async () => {
    const foreground = canConnect();
    const actionReady = [...batch.ids.values()].some(
      ({ source }) => source === "action",
    );
    const observationReady =
      foreground && (actionReady || Date.now() >= batch.nextAt);
    const entries = [...batch.ids]
      .filter(([, value]) => observationReady || value.source === "action")
      .sort(
        ([, left], [, right]) =>
          Number(right.source === "action") - Number(left.source === "action"),
      )
      .slice(0, 100);
    if (!entries.length) return;
    const ids = entries.map(([id]) => id);
    const idSet = new Set(ids);
    const actionIds = new Set(
      entries
        .filter(([, value]) => value.source === "action")
        .map(([id]) => id),
    );
    ids.forEach((id) => batch.ids.delete(id));
    const queries = client.getQueryCache().findAll({ queryKey: ["threads"] });
    const observedAt = Date.now();
    batch.nextAt = observedAt + cadenceMs;
    if (!queries.length && !entries.some(([, value]) => value.tracker)) return;
    const before = new Map(
      queries.map((query) => [query, query.state.dataUpdateCount]),
    );
    try {
      const rows = await result(
        transport.client.POST("/api/threads/activity/lookup", {
          body: { thread_ids: ids },
        }),
      );
      if (!current()) return;
      batch.failures = 0;
      applyActivityUpdates(
        client,
        rows,
        ids,
        actionIds,
        (query, affected) => {
          const requeue = () => {
            if (
              !current() ||
              client.getQueryCache().get(query.queryHash) !== query
            )
              return;
            for (const id of affected) dirty(id, undefined, "observation");
            schedule();
          };
          const pending = query.promise;
          if (query.state.fetchStatus === "fetching" && pending)
            void pending.then(requeue, requeue);
          else requeue();
        },
        before,
      );
      if (queries.some((query) => query.queryKey[13] === true)) {
        for (const { thread } of rows) {
          // Worker membership belongs to its owner's projection. Looking up the
          // owner avoids a full reload in unrelated Project and Coordinator lists.
          const owner = thread.coordinator_thread_id;
          if (owner && !idSet.has(owner))
            dirty(owner, undefined, "observation");
        }
      }
      const trackers = new Map<ResultTracker, string[]>();
      for (const [id, { tracker }] of entries) {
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
      if (!current()) return;
      for (const [id, { tracker }] of entries)
        dirty(id, tracker, "observation");
      const delay = Math.min(
        maxBackoffMs,
        cadenceMs * 2 ** Math.min(++batch.failures, 5),
      );
      batch.nextAt = Date.now() + delay * (0.8 + 0.2 * Math.random());
      if (batch.failures === 1) {
        // Keep the existing one-shot fallback for membership the lookup could
        // not establish; periodic retries stay on the compact lookup path.
        scheduleRefresh(
          client,
          (query) => queries.includes(query),
          200,
          actionIds.size ? "action" : "observation",
        );
      }
    }
  };
  schedule(source === "action");
}

import type { InfiniteData, QueryClient } from "@tanstack/react-query";
import type { Schema } from "../transport/client";
import { scheduleRefresh } from "./refresh";

type Thread = Schema<"ThreadSummary">;

// Mutable selections have independent server versions. A late response must
// not roll them back, nor replace unversioned run state.
export function mergeThreadSelections(thread: Thread, known?: Thread): Thread {
  if (!known || thread.thread_id !== known.thread_id) return thread;
  const metadata = known.metadata_version > thread.metadata_version;
  const configuration =
    known.configuration.version > thread.configuration.version;
  const reading =
    (known.read_state_version ?? 0) > (thread.read_state_version ?? 0);
  const completion =
    (known.completion?.version ?? 0) > (thread.completion?.version ?? 0);
  if (!metadata && !configuration && !reading && !completion) return thread;
  return {
    ...thread,
    ...(metadata
      ? {
          title: known.title,
          archived: known.archived,
          starred: known.starred,
          pinned: known.pinned,
          pinned_at: known.pinned_at,
          metadata_version: known.metadata_version,
        }
      : {}),
    ...(configuration ? { configuration: known.configuration } : {}),
    ...(reading
      ? {
          unread: known.unread,
          read_state_version: known.read_state_version,
        }
      : {}),
    ...(completion ? { completion: known.completion } : {}),
    updated_at:
      known.updated_at > thread.updated_at
        ? known.updated_at
        : thread.updated_at,
  };
}

export function retainThreadSelections(client: QueryClient, thread: Thread) {
  return mergeThreadSelections(
    thread,
    client.getQueryData<Schema<"ThreadDetail">>([
      "thread",
      thread.thread_id,
      "detail",
    ])?.thread,
  );
}

// Publish only confirmed, versioned fields. Activity, continuations, pagination,
// membership and configuration provenance remain owned by their ordinary reads.
export function applyThreadMutation(client: QueryClient, updated: Thread) {
  const existingDetail = client.getQueryData<Schema<"ThreadDetail">>([
    "thread",
    updated.thread_id,
    "detail",
  ])?.thread;
  let effective = existingDetail
    ? mergeThreadSelections(updated, existingDetail)
    : updated;
  let previousPinned: boolean | undefined = existingDetail
    ? Boolean(existingDetail.pinned)
    : undefined;
  let existingRow:
    (Schema<"ThreadActivityView"> & { observedAt?: number }) | undefined;
  client.setQueryData<Schema<"ThreadDetail">>(
    ["thread", updated.thread_id, "detail"],
    (current) =>
      current
        ? { ...current, thread: mergeThreadSelections(current.thread, updated) }
        : current,
  );
  const queries = client.getQueryCache().findAll({ queryKey: ["threads"] });
  for (const query of queries) {
    const current = query.state.data as
      InfiniteData<Schema<"ThreadActivityPage">> | Thread[] | undefined;
    if (Array.isArray(current)) {
      const match = current.find(
        (thread) => thread.thread_id === updated.thread_id,
      );
      if (match) {
        previousPinned ??= Boolean(match.pinned);
        effective = mergeThreadSelections(effective, match);
      }
    } else if (current?.pages) {
      for (const page of current.pages) {
        for (const rows of [
          page.rows,
          page.active_rows,
          page.starred_rows,
          page.pending_rows,
        ]) {
          const match = rows?.find(
            (row) => row.thread.thread_id === updated.thread_id,
          );
          if (match) {
            previousPinned ??= Boolean(match.thread.pinned);
            effective = mergeThreadSelections(effective, match.thread);
            existingRow ??= match as Schema<"ThreadActivityView"> & {
              observedAt?: number;
            };
          }
        }
      }
    }
  }
  const pinChanged =
    previousPinned !== undefined &&
    Boolean(effective.pinned) !== previousPinned;
  const projects = client.getQueryData<Schema<"ProjectSummary">[]>([
    "projects",
  ]);
  for (const query of queries) {
    const current = query.state.data as
      InfiniteData<Schema<"ThreadActivityPage">> | Thread[] | undefined;
    if (Array.isArray(current)) {
      client.setQueryData(
        query.queryKey,
        current.map((thread) => mergeThreadSelections(thread, effective)),
      );
    } else if (current?.pages) {
      let membershipChanged = false;
      let found = false;
      const update = (row: Schema<"ThreadActivityView">) => {
        if (row.thread.thread_id === effective.thread_id) found = true;
        const thread = mergeThreadSelections(row.thread, effective);
        if (
          thread.starred !== row.thread.starred ||
          thread.archived !== row.thread.archived ||
          Boolean(thread.pinned) !== Boolean(row.thread.pinned) ||
          thread.pinned_at !== row.thread.pinned_at
        )
          membershipChanged = true;
        return thread === row.thread ? row : { ...row, thread };
      };
      const pinnedFilter = query.queryKey[11] as boolean | undefined;
      let pages = current.pages.map((page) => ({
        ...page,
        rows: page.rows.map(update),
        active_rows: page.active_rows?.map(update),
        starred_rows: page.starred_rows?.map(update),
        pending_rows: page.pending_rows?.map(update),
      }));
      // Immediately surface a newly pinned chat in the global Pinned section so
      // removing it from its Project/Recent list never flashes an empty gap.
      if (
        pinnedFilter === true &&
        effective.pinned &&
        !effective.archived &&
        !found &&
        pages[0]
      ) {
        membershipChanged = true;
        const promoted: Schema<"ThreadActivityView"> & { observedAt?: number } =
          {
            project_name: existingRow?.project_name ?? "",
            agent_name: existingRow?.agent_name ?? "",
            environment_name: existingRow?.environment_name ?? "",
            ...existingRow,
            thread: effective,
          };
        pages = [
          {
            ...pages[0],
            rows: [promoted, ...pages[0].rows],
          },
          ...pages.slice(1),
        ];
      } else if (
        pinChanged &&
        pinnedFilter === false &&
        !effective.pinned &&
        !effective.archived &&
        !found
      ) {
        const [, , projectId, , scope] = query.queryKey;
        const project = effective.configuration.project_id;
        const scopeMatches =
          (projectId ? project === projectId : true) &&
          (scope === "projectless"
            ? project == null
            : scope === "unavailable"
              ? project != null &&
                (!projects ||
                  !projects.some((item) => item.project_id === project))
              : true);
        if (scopeMatches) membershipChanged = true;
      }
      client.setQueryData(query.queryKey, {
        ...current,
        pages,
      });
      // A configuration response can carry a concurrent star/pin change. Once it
      // is patched, a later lookup cannot detect the old recent/starred quota.
      if (membershipChanged)
        scheduleRefresh(client, (candidate) => candidate === query);
    }
  }
}

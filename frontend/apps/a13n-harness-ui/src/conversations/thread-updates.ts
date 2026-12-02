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
  if (!metadata && !configuration && !reading) return thread;
  return {
    ...thread,
    ...(metadata
      ? {
          title: known.title,
          archived: known.archived,
          starred: known.starred,
          metadata_version: known.metadata_version,
        }
      : {}),
    ...(configuration ? { configuration: known.configuration } : {}),
    ...(reading
      ? {
          unread: known.unread,
          read_state_version: known.read_state_version,
          completion: known.completion,
        }
      : {}),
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
  client.setQueryData<Schema<"ThreadDetail">>(
    ["thread", updated.thread_id, "detail"],
    (current) =>
      current
        ? { ...current, thread: mergeThreadSelections(current.thread, updated) }
        : current,
  );
  for (const query of client
    .getQueryCache()
    .findAll({ queryKey: ["threads"] })) {
    const current = query.state.data as
      InfiniteData<Schema<"ThreadActivityPage">> | Thread[] | undefined;
    if (Array.isArray(current)) {
      client.setQueryData(
        query.queryKey,
        current.map((thread) => mergeThreadSelections(thread, updated)),
      );
    } else if (current?.pages) {
      let membershipChanged = false;
      const update = (row: Schema<"ThreadActivityView">) => {
        const thread = mergeThreadSelections(row.thread, updated);
        if (
          thread.starred !== row.thread.starred ||
          thread.archived !== row.thread.archived
        )
          membershipChanged = true;
        return thread === row.thread ? row : { ...row, thread };
      };
      client.setQueryData(query.queryKey, {
        ...current,
        pages: current.pages.map((page) => ({
          ...page,
          rows: page.rows.map(update),
          active_rows: page.active_rows?.map(update),
          starred_rows: page.starred_rows?.map(update),
        })),
      });
      // A configuration response can carry a concurrent star change. Once it
      // is patched, a later lookup cannot detect the old recent/starred quota.
      if (membershipChanged)
        scheduleRefresh(client, (candidate) => candidate === query);
    }
  }
}

import { canConnect, pageLifecycle } from "../page-lifecycle";
import type { Query, QueryClient } from "@tanstack/react-query";
import type { SubmissionSettlement } from "./submit-draft";
import { invalidateWorkRead } from "./work";

export type RefreshSource = "action" | "observation";
const scheduled = new WeakMap<
  Query,
  { cancel: () => void; delayMs: number; source: RefreshSource }
>();

// Summary and focused channels can describe the same transition. Batch observations,
// and never cancel pagination or an in-flight read to start a duplicate request.
export function scheduleRefresh(
  client: QueryClient,
  matches: (query: Query) => boolean,
  delayMs = 200,
  source: RefreshSource = "action",
) {
  scheduleRefreshes(client, [{ matches, delayMs }], source);
}

export type RefreshRequest = {
  matches: (query: Query) => boolean;
  delayMs: number;
};

export function scheduleRefreshes(
  client: QueryClient,
  requests: readonly RefreshRequest[],
  source: RefreshSource,
) {
  if (!requests.length) return;
  const cache = client.getQueryCache();
  for (const query of cache.getAll()) {
    let delayMs = Infinity;
    for (const request of requests)
      if (request.delayMs < delayMs && request.matches(query))
        delayMs = request.delayMs;
    if (delayMs === Infinity) continue;
    const [kind, , section, continuation] = query.queryKey;
    // Exact saved sources do not change on reconnect, lifecycle or configuration
    // hints. Detail owns cutover to a new source; failed reads remain retryable.
    if (
      kind === "thread" &&
      (typeof continuation === "string" || continuation === null) &&
      [
        "history",
        "display-content",
        "app-recent",
        "turn-history",
        "inputs",
        "tasks",
        "notes",
      ].includes(String(section)) &&
      (query.state.data !== undefined || query.state.fetchStatus === "fetching")
    )
      continue;
    invalidateWorkRead(query);
    const existing = scheduled.get(query);
    if (
      existing &&
      delayMs >= existing.delayMs &&
      (source === "observation" || existing.source === "action")
    )
      continue;
    existing?.cancel();
    const refreshSource = existing?.source === "action" ? "action" : source;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let offPage: (() => void) | undefined;
    let offCache: (() => void) | undefined;
    const job = {
      source: refreshSource,
      delayMs: Math.min(delayMs, existing?.delayMs ?? delayMs),
      cancel() {
        clearTimeout(timer);
        offPage?.();
        offCache?.();
      },
    };
    const refresh = async () => {
      try {
        await query.promise;
      } catch {
        /* Reconcile after failed reads too. */
      }
      if (scheduled.get(query) !== job) return;
      if (cache.get(query.queryHash) !== query) {
        scheduled.delete(query);
        return;
      }
      if (job.source === "observation" && !canConnect()) {
        offPage = pageLifecycle.subscribe(() => {
          if (!canConnect()) return;
          job.cancel();
          void refresh();
        });
        offCache = cache.subscribe((event) => {
          if (event.type !== "removed" || event.query !== query) return;
          job.cancel();
          scheduled.delete(query);
        });
        return;
      }
      scheduled.delete(query);
      await client.invalidateQueries(
        { queryKey: query.queryKey, exact: true },
        { cancelRefetch: false },
      );
    };
    scheduled.set(query, job);
    timer = setTimeout(() => void refresh(), job.delayMs);
  }
}

export type ThreadRefresh =
  | "reconcile"
  | "lifecycle"
  | "checkpoint"
  | "usage"
  | "children"
  | "work"
  | "configuration"
  | "metadata";
export function refreshThread(
  client: QueryClient,
  threadId: string,
  reason: ThreadRefresh,
  executionId?: string | null,
  source: RefreshSource = "action",
) {
  scheduleRefreshes(
    client,
    [threadRefresh(threadId, reason, executionId)],
    source,
  );
}

export function threadRefresh(
  threadId: string,
  reason: ThreadRefresh,
  executionId?: string | null,
): RefreshRequest {
  const sections: Record<ThreadRefresh, readonly string[]> = {
    reconcile: [],
    configuration: ["detail", "configuration", "skills", "acp-options"],
    metadata: ["detail"],
    lifecycle: [
      "work",
      "detail",
      "configuration",
      "skills",
      "operation",
      "status",
      "usage",
      "context-usage",
      "mcp-inputs",
      "tool-executions",
    ],
    checkpoint: [
      "work",
      "detail",
      "decisions",
      "configuration",
      "skills",
      "usage",
      "context-usage",
      "mcp-inputs",
      "tool-executions",
    ],
    usage: ["usage", "context-usage"],
    children: ["work", "children", "child-review", "tool-executions"],
    work: ["work"],
  };
  return {
    matches: (query) => {
      const [kind, id, section, root] = query.queryKey;
      // Collection changes are coalesced into scoped activity lookups by summary.
      if (kind === "threads") return false;
      if (reason === "reconcile" && section === "acp-options") return false;
      if (kind === "child-saved-output")
        return (
          root === threadId &&
          (reason === "reconcile" ||
            (reason === "children" &&
              (!executionId || section === executionId)))
        );
      return (
        kind === "thread" &&
        id === threadId &&
        (reason === "reconcile" || sections[reason].includes(String(section)))
      );
    },
    delayMs: reason === "lifecycle" ? 100 : 200,
  };
}

// Root tool lists can also inspect a child owner. Background work, unanswered
// questions and exact output use tagged keys for the owning thread instead.
export function toolExecutionRefresh(owner: string): RefreshRequest {
  return {
    delayMs: 200,
    matches(query) {
      const [kind, root, section, target] = query.queryKey;
      if (kind !== "thread" || section !== "tool-executions") return false;
      switch (target) {
        case "background":
        case "open-questions":
        case "output":
          return root === owner;
        default:
          return (target ?? root) === owner;
      }
    },
  };
}

export function refreshSubmission(
  client: QueryClient,
  outcome: SubmissionSettlement,
) {
  scheduleRefresh(
    client,
    (query) => {
      const [kind, id, section, receipt] = query.queryKey;
      if (kind !== "thread" || id !== outcome.threadId) return false;
      if (section === "detail") return outcome.kind !== "success";
      // A new receipt starts its own observer. Refresh only an already loaded
      // operation (for example, the existing receipt after a steer).
      return (
        section === "operation" &&
        outcome.receipt !== undefined &&
        receipt === outcome.receipt &&
        (outcome.kind !== "success" || query.state.data !== undefined)
      );
    },
    0,
  );
}

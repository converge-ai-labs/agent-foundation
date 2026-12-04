import { useQuery } from "@tanstack/react-query";
import { useLiveThread } from "../conversations/live-threads";
import { useThread } from "../conversations/queries";
import type { DisplayBlock } from "../conversations/stream";
import { useInboxUnread } from "../inbox";
import { usePageState } from "../page-lifecycle";
import { useConnectivity } from "../shell/connection";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { useHostContext } from "./context";

export type HostActivity = Schema<"HostActivitySnapshot">;
export type ActivePhase =
  | "idle"
  | "preparing"
  | "thinking"
  | "streaming"
  | "running_tool"
  | "waiting_input"
  | "error";

export function focusedPhase(
  activity: HostActivity | undefined,
  threadId: string | undefined,
  thread: Schema<"ThreadSummary"> | undefined,
  blocks: readonly DisplayBlock[],
): { activePhase?: ActivePhase; activeToolName?: string } {
  if (!threadId) return { activePhase: "idle" };
  if (activity?.waiting_threads.includes(threadId))
    return { activePhase: "waiting_input" };
  if (!thread && !activity) return {};
  const state = thread?.root_activity.state;
  if (state === "preparing") return { activePhase: "preparing" };
  if (state === "running" || activity?.running_threads.includes(threadId)) {
    const tool = blocks.findLast(({ kind, done }) => kind === "tool" && !done);
    if (tool) return { activePhase: "running_tool", activeToolName: tool.name };
    return {
      activePhase:
        blocks.at(-1)?.kind === "assistant" ? "streaming" : "thinking",
    };
  }
  return {
    activePhase: thread?.last_execution?.status === "failed" ? "error" : "idle",
  };
}

export function useHostActivity() {
  const { client, shareId } = useTransport();
  const { canSubmit } = useConnectivity();
  const page = usePageState();
  const online = canSubmit && page.online && page.phase !== "quiesced";
  const { activeThreadId } = useHostContext();
  const activity = useQuery({
    queryKey: ["host-activity"],
    enabled: !shareId,
    queryFn: ({ signal }) =>
      result(client.GET("/api/host-activity", { signal })),
  });
  const inbox = useInboxUnread();
  const detail = useThread(activeThreadId ?? "");
  const { display } = useLiveThread(activeThreadId ?? "");
  const thread = detail.data?.thread;
  const blocks =
    display.runId && display.runId === thread?.root_activity.run_id
      ? display.blocksAfter(detail.data?.continuation_id)
      : [];
  const freshness = activity.data
    ? !online || activity.isFetching || activity.isError
      ? "stale"
      : "fresh"
    : !online || activity.isError
      ? "unavailable"
      : "loading";
  return {
    ...activity.data,
    ...focusedPhase(activity.data, activeThreadId, thread, blocks),
    unreadInboxCount: inbox.data,
    freshness: freshness as "loading" | "unavailable" | "stale" | "fresh",
    isLoading: activity.isPending,
    error: activity.error ?? inbox.error,
  };
}

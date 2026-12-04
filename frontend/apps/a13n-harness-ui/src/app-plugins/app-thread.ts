import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useLiveThread } from "../conversations/live-threads";
import {
  transcriptHistory,
  useRecentHistory,
  useThread,
} from "../conversations/queries";
import { refreshThread } from "../conversations/refresh";
import { showFocusedOutput } from "../conversations/stream";
import { browserSubmissionHeaders } from "../shell/notification-browser";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { useApp } from "./context";

export type AppThreadMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  streaming: boolean;
};

export function useAppThread(
  threadId: string | null | undefined,
  { live = true }: { live?: boolean } = {},
) {
  const { appId } = useApp();
  const { client, shareId, connectivity } = useTransport();
  const queries = useQueryClient();
  const id = shareId ? "" : (threadId ?? "");
  const detail = useThread(id);
  const owned = detail.data?.thread.app_id === appId;
  const thread = owned ? detail.data?.thread : undefined;
  const continuation = owned ? detail.data?.continuation_id : undefined;
  const history = useRecentHistory(id, continuation, !!thread);
  const { display } = useLiveThread(thread ? id : "", !!thread && live);
  const receipt = thread?.root_activity.receipt_id;
  const requireThread = () => {
    if (!thread) throw new Error("This App Thread is unavailable.");
    connectivity?.assertCanSubmit();
    return thread.thread_id;
  };
  const refresh = (
    _result: unknown,
    _error: unknown,
    target: { threadId: string },
  ) => refreshThread(queries, target.threadId, "reconcile");
  const submission = useMutation({
    mutationKey: ["app-thread", id, "send"],
    mutationFn: async ({
      threadId,
      prompt,
    }: {
      threadId: string;
      prompt: string;
    }) => {
      const headers = await browserSubmissionHeaders();
      return result(
        client.POST("/api/threads/{thread_id}/submit", {
          headers,
          params: { path: { thread_id: threadId } },
          body: {
            parts: [prompt],
            source_id: `input_${crypto.randomUUID().replaceAll("-", "")}`,
          },
        }),
      );
    },
    onSuccess: (accepted, { threadId }) => {
      queries.setQueryData<Schema<"ThreadDetail">>(
        ["thread", threadId, "detail"],
        (current) => {
          if (
            !current ||
            current.thread.root_activity.state !== "inactive" ||
            current.thread.last_execution?.execution_id === accepted.receipt_id
          )
            return current;
          return {
            ...current,
            thread: {
              ...current.thread,
              root_activity: {
                state: "preparing",
                receipt_id: accepted.receipt_id,
              },
            },
          };
        },
      );
    },
    onSettled: refresh,
  });
  const cancellation = useMutation({
    mutationKey: ["app-thread", id, "cancel"],
    mutationFn: async ({
      receiptId,
    }: {
      threadId: string;
      receiptId: string;
    }) =>
      result(
        client.POST("/api/operations/{receipt_id}/cancel", {
          params: { path: { receipt_id: receiptId } },
        }),
      ),
    onSettled: refresh,
  });
  const clear = useMutation({
    mutationKey: ["app-thread", id, "clear"],
    mutationFn: async ({
      threadId,
      continuationId,
    }: {
      threadId: string;
      continuationId: string;
    }) =>
      result(
        client.POST("/api/threads/{thread_id}/clear-context", {
          params: { path: { thread_id: threadId } },
          body: { expected_continuation_id: continuationId },
        }),
      ),
    onSuccess: (updated, { threadId }) => {
      if (updated)
        queries.setQueryData(["thread", threadId, "detail"], updated);
    },
    onSettled: refresh,
  });
  const messages: AppThreadMessage[] = [];
  const savedIds = new Set<string>();
  const page = owned ? history.data : undefined;
  for (const entry of transcriptHistory(page ? [page] : undefined).entries) {
    entry.parts.forEach((part, index) => {
      if (
        (part.kind !== "user" && part.kind !== "assistant") ||
        !part.text ||
        part.metadata?.display === false ||
        part.metadata?.["a13n.steering-source"]
      )
        return;
      const id = part.display_id ?? `saved:${entry.position}:${index}`;
      savedIds.add(id);
      messages.push({ id, role: part.kind, text: part.text, streaming: false });
    });
  }
  const selected = page?.continuation_id ?? continuation;
  if (
    thread &&
    live &&
    showFocusedOutput(display, selected, thread.root_activity.run_id)
  ) {
    for (const block of display.blocksAfter(selected)) {
      if (
        (block.kind !== "user" && block.kind !== "assistant") ||
        !block.text ||
        block.diagnostic ||
        block.metadata?.display === false ||
        block.metadata?.["a13n.steering-source"] ||
        block.subagentRunId ||
        savedIds.has(block.id)
      )
        continue;
      messages.push({
        id: block.id,
        role: block.kind,
        text: block.text,
        streaming: block.kind === "assistant" && !block.done,
      });
    }
  }
  const ownershipError =
    detail.data && !owned ? new Error("This App Thread is unavailable.") : null;
  return {
    thread,
    messages,
    isRunning:
      submission.isPending ||
      (!!thread && thread.root_activity.state !== "inactive"),
    isLoading: !!id && (detail.isPending || (!!thread && history.isPending)),
    error:
      ownershipError ??
      detail.error ??
      history.error ??
      submission.error ??
      cancellation.error ??
      clear.error,
    send: async (prompt: string) => {
      const threadId = requireThread();
      if (!prompt.trim()) throw new Error("Enter a message before sending.");
      return submission.mutateAsync({ threadId, prompt });
    },
    cancel: async () => {
      const threadId = requireThread();
      if (receipt)
        return cancellation.mutateAsync({ threadId, receiptId: receipt });
    },
    clearContext: async () => {
      const threadId = requireThread();
      if (continuation)
        return clear.mutateAsync({ threadId, continuationId: continuation });
    },
  };
}

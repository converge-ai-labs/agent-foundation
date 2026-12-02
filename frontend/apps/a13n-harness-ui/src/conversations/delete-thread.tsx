import { useTranslation } from "../i18n";
import { useContext } from "react";
import { useLocation, useNavigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, ModalFrame } from "a13n-ui";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import { ComposerDrafts } from "./composer";
import { NewConversationDrafts, newConversationPath } from "./new-conversation";
import { conversationTitle } from "./local-input";
import { refreshThreadLists } from "./queries";
import { useResultTracker } from "./results";
import { useUnsentStore } from "./unsent";
import styles from "./conversation.module.css";

export function canDeleteThread(thread: Schema<"ThreadSummary">) {
  return (
    thread.thread_id !== "thread_bot" &&
    !thread.parent_thread_id &&
    !thread.memory_scope &&
    thread.configuration.agent_source.kind !== "live"
  );
}

export function DeleteThread({
  thread,
  close,
}: {
  thread: Schema<"ThreadSummary">;
  close: () => void;
}) {
  const { t } = useTranslation();
  const transport = useTransport();
  const queries = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const composers = useContext(ComposerDrafts);
  const results = useResultTracker();
  const unsent = useUnsentStore();
  const newDrafts = useContext(NewConversationDrafts);
  const isCoordinator = thread.role === "coordinator";
  const preview = useQuery({
    queryKey: ["thread", thread.thread_id, "deletion"],
    enabled: isCoordinator,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    queryFn: ({ signal }) =>
      result(
        transport.client.GET("/api/threads/{thread_id}/deletion", {
          params: { path: { thread_id: thread.thread_id } },
          signal,
        }),
      ),
  });
  const workerCount = preview.data?.worker_count ?? 0;
  const activeWorkerCount = preview.data?.active_worker_count ?? 0;
  const title = conversationTitle(thread, [], t("Untitled chat"));
  const deletion = useMutation({
    mutationFn: () => {
      const deleteWorkers = isCoordinator && workerCount > 0;
      return result(
        transport.client.DELETE("/api/threads/{thread_id}", {
          params: {
            path: { thread_id: thread.thread_id },
            query: {
              expected_version:
                preview.data?.expected_version ?? thread.metadata_version,
              ...(deleteWorkers && preview.data
                ? {
                    delete_workers: true,
                    workers_digest: preview.data.workers_digest,
                  }
                : {}),
            },
          },
        }),
      );
    },
    onSuccess: async (deleted) => {
      results?.observeLookup(deleted, [], Date.now());
      for (const id of deleted) {
        newDrafts.discardDeleted(id);
        composers.get(id)?.setAnnotations([]);
        composers.delete(id);
        unsent?.forget(id);
        await queries.cancelQueries({ queryKey: ["thread", id] });
        queries.removeQueries({ queryKey: ["thread", id] });
      }
      close();
      if (
        deleted.some(
          (id) => location.pathname === `/threads/${encodeURIComponent(id)}`,
        )
      )
        navigate(newConversationPath(thread.configuration.project_id), {
          replace: true,
        });
      void refreshThreadLists(queries);
      void queries.invalidateQueries({ queryKey: ["unsent-drafts"] });
      void queries.invalidateQueries({ queryKey: ["projects"] });
      void queries.invalidateQueries({ queryKey: ["inbox"] });
    },
    onError: () => {
      if (isCoordinator) void preview.refetch();
    },
    retry: false,
  });
  const description =
    isCoordinator && workerCount > 0
      ? t("Delete Coordinator description", { title, count: workerCount })
      : t(
          "“{{title}}” and its subagent history will be deleted for everyone. This cannot be undone. Project files and other chats are kept.",
          { title },
        );
  return (
    <ModalFrame
      open
      onOpenChange={(open) => {
        if (!open && !deletion.isPending) close();
      }}
      title={t("Delete chat?")}
      closeLabel={t("Cancel deletion")}
      description={description}
      footer={
        <>
          <Button
            variant="outline"
            disabled={deletion.isPending}
            onClick={close}
          >
            {t("Cancel")}
          </Button>
          <Button
            variant="destructive"
            loading={deletion.isPending}
            disabled={
              thread.root_activity.state !== "inactive" ||
              (isCoordinator &&
                (!preview.data || preview.isFetching || activeWorkerCount > 0))
            }
            onClick={() => deletion.mutate()}
          >
            {isCoordinator && workerCount > 0
              ? t("Delete Coordinator and workers", { count: workerCount })
              : t("Delete chat")}
          </Button>
        </>
      }
    >
      {isCoordinator && preview.isPending && (
        <p role="status">{t("Checking worker chats…")}</p>
      )}
      <ErrorNotice error={preview.error} retry={() => void preview.refetch()} />
      {isCoordinator && activeWorkerCount > 0 && (
        <div role="status" className={styles.deleteNotice}>
          <p>
            {t("Active workers block deletion", { count: activeWorkerCount })}
          </p>
          <Button
            variant="outline"
            size="xs"
            loading={preview.isFetching}
            onClick={() => void preview.refetch()}
          >
            {t("Refresh")}
          </Button>
        </div>
      )}
      <ErrorNotice error={deletion.error} />
    </ModalFrame>
  );
}

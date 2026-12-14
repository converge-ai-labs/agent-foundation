import type { TFunction } from "i18next";
import { useTranslation } from "../i18n";
import { useContext, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleNotch } from "@phosphor-icons/react";
import { Button, ModalFrame } from "a13n-ui";
import { ApiError, result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import { ComposerDrafts } from "./composer";
import { newConversationPath } from "./new-conversation";
import { conversationTitle } from "./local-input";
import { refreshThreadLists } from "./queries";
import { useResultTracker } from "./results";
import { useScheduleSummary } from "../schedules/queries";
import { useUnsentStore } from "./unsent";
import styles from "./conversation.module.css";

export function canDeleteThread(thread: Schema<"ThreadSummary">) {
  return (
    thread.thread_id !== "thread_bot" &&
    !thread.parent_thread_id &&
    !thread.schedule_id &&
    !thread.memory_scope &&
    thread.configuration.agent_source.kind !== "live"
  );
}

function activeItemSummary(
  item: Schema<"ThreadDeletionActiveItem">,
  t: TFunction,
) {
  const parts: string[] = [];
  if (item.active_root) parts.push(t("Running"));
  if (item.active_subagents > 0) parts.push(t("Subagents"));
  if (item.active_tools > 0) parts.push(t("Tools"));
  if (item.archived) parts.push(t("Archived"));
  return parts.join(" · ");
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
  const attached =
    useScheduleSummary(false).data?.by_thread_counts[thread.thread_id];
  const [previewRequested, setPreviewRequested] = useState(
    () =>
      thread.role === "coordinator" ||
      thread.root_activity.state !== "inactive",
  );
  const preview = useQuery({
    queryKey: ["thread", thread.thread_id, "deletion"],
    enabled: previewRequested,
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
  const isCoordinator = preview.data
    ? preview.data.role === "coordinator"
    : thread.role === "coordinator";
  const ready = !previewRequested || (!!preview.data && !preview.isError);
  const workerCount = preview.data?.worker_count ?? 0;
  const archivedWorkerCount = preview.data?.archived_worker_count ?? 0;
  const activeCount = preview.data?.active_count ?? 0;
  const activeItems = preview.data?.active_items ?? [];
  const hasActive = ready && activeCount > 0;
  const overflowActiveCount = Math.max(0, activeCount - activeItems.length);
  const title = conversationTitle(thread, [], t("Untitled chat"));
  const deletion = useMutation({
    mutationFn: () => {
      const includeWorkers = isCoordinator && !!preview.data;
      return result(
        transport.client.DELETE("/api/threads/{thread_id}", {
          params: {
            path: { thread_id: thread.thread_id },
            query: {
              expected_version:
                preview.data?.expected_version ?? thread.metadata_version,
              ...(includeWorkers && preview.data
                ? {
                    delete_workers: true,
                    workers_digest: preview.data.workers_digest,
                  }
                : {}),
              ...(hasActive ? { stop_active: true } : {}),
            },
          },
        }),
      );
    },
    onSuccess: async (deleted) => {
      results?.observeLookup(deleted, [], Date.now());
      for (const id of deleted) {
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
      ) {
        navigate(newConversationPath(thread.configuration.project_id), {
          replace: true,
        });
      } else {
        const params = new URLSearchParams(location.search);
        const owner = params.get("coordinator");
        if (owner && deleted.includes(owner)) {
          params.delete("coordinator");
          const search = params.toString();
          navigate(`${location.pathname}${search ? `?${search}` : ""}`, {
            replace: true,
          });
        }
      }
      void refreshThreadLists(queries);
      void queries.invalidateQueries({ queryKey: ["unsent-drafts"] });
      void queries.invalidateQueries({ queryKey: ["projects"] });
      void queries.invalidateQueries({ queryKey: ["inbox"] });
    },
    onError: (error) => {
      if (previewRequested) {
        void preview.refetch();
      } else if (
        error instanceof ApiError &&
        (error.code === "thread_run_active" ||
          error.code === "thread_workers_conflict")
      ) {
        setPreviewRequested(true);
      }
    },
    retry: false,
  });

  let description: string | undefined;
  if (!ready) {
    description = preview.error
      ? undefined
      : isCoordinator
        ? t("Checking chat and worker status…")
        : t("Checking active work…");
  } else if (hasActive) {
    if (workerCount > 0 && archivedWorkerCount > 0) {
      description = t("Delete active Coordinator archived description", {
        title,
        count: workerCount,
        archivedCount: archivedWorkerCount,
      });
    } else if (workerCount > 0) {
      description = t("Delete active Coordinator description", {
        title,
        count: workerCount,
      });
    } else {
      description = t("Delete active chat description", { title });
    }
  } else if (workerCount > 0 && archivedWorkerCount > 0) {
    description = t("Delete Coordinator archived description", {
      title,
      count: workerCount,
      archivedCount: archivedWorkerCount,
    });
  } else if (workerCount > 0) {
    description = t("Delete Coordinator description", {
      title,
      count: workerCount,
    });
  } else {
    description = t(
      "“{{title}}” and its subagent history will be deleted for everyone. This cannot be undone. Project files and other chats are kept.",
      { title },
    );
  }

  const confirmLabel = !ready
    ? t("Delete chat")
    : hasActive
      ? workerCount > 0
        ? t("Stop and delete all")
        : t("Stop and delete")
      : workerCount > 0
        ? t("Delete Coordinator and workers", { count: workerCount })
        : t("Delete chat");

  const refreshPreview = () => {
    deletion.reset();
    void preview.refetch();
  };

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
            disabled={previewRequested && (!ready || preview.isFetching)}
            onClick={() => deletion.mutate()}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <ErrorNotice error={preview.error} retry={refreshPreview} />
      {!!(preview.data?.schedule_count ?? attached?.total_count) && (
        <p>
          {t("Attached schedules to delete: {{total, number}}", {
            total: preview.data?.schedule_count ?? attached?.total_count,
          })}
        </p>
      )}
      {hasActive && (
        <div className={styles.deleteActiveSection}>
          <div className={styles.deleteActiveHeader}>
            <span>
              {t("Running now ({{count, number}})", { count: activeCount })}
            </span>
            <Button
              variant="ghost"
              size="xs"
              disabled={deletion.isPending}
              loading={preview.isFetching}
              onClick={refreshPreview}
            >
              {t("Refresh")}
            </Button>
          </div>
          {activeItems.length > 0 && (
            <ul className={styles.deleteActiveList}>
              {activeItems.map((item) => {
                const itemTitle = item.title || t("Untitled chat");
                const content = (
                  <>
                    <span className={styles.deleteActiveTitle}>
                      <CircleNotch
                        className={styles.threadRunning}
                        aria-hidden="true"
                      />
                      <span title={itemTitle}>{itemTitle}</span>
                    </span>
                    <span className={styles.deleteActiveMeta}>
                      {activeItemSummary(item, t)}
                    </span>
                  </>
                );
                return (
                  <li key={item.thread_id}>
                    {deletion.isPending ? (
                      <div
                        className={`${styles.deleteActiveRow} ${styles.deleteActiveRowDisabled}`}
                        aria-disabled="true"
                      >
                        {content}
                      </div>
                    ) : (
                      <Link
                        to={`/threads/${encodeURIComponent(item.thread_id)}`}
                        className={styles.deleteActiveRow}
                        onClick={close}
                      >
                        {content}
                      </Link>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {overflowActiveCount > 0 && (
            <p className={styles.deleteActiveMore}>
              {t("More active items", { count: overflowActiveCount })}
            </p>
          )}
        </div>
      )}
      {!preview.error && <ErrorNotice error={deletion.error} />}
    </ModalFrame>
  );
}

import { useCallback } from "react";
import { useTranslation } from "../i18n";
import { Button } from "a13n-ui";
import type { Schema } from "../transport/client";
import { SidebarListNotice } from "./sidebar-read-feedback";
import { useThreads } from "./queries";
import { CoordinatorEntry } from "./coordinator-entry";
import { ThreadRow } from "./thread-row";
import styles from "./conversation.module.css";

import {
  useNavigationObservations,
  type NavigationRow,
} from "./navigation-observations";

const EMPTY_PINNED_IDS: ReadonlySet<string> = new Set();

export function RecentNavigation({
  enabled,
  selected,
  selectedUpdatedAt,
  pinnedIds = EMPTY_PINNED_IDS,
}: {
  enabled: boolean;
  selected?: Schema<"ThreadSummary">;
  selectedUpdatedAt: number;
  pinnedIds?: ReadonlySet<string>;
}) {
  const { t } = useTranslation();
  const belongs = useCallback(
    (thread: Schema<"ThreadSummary">) =>
      !thread.pinned &&
      !(
        thread.role === "worker" &&
        !!thread.coordinator_thread_id &&
        pinnedIds.has(thread.coordinator_thread_id)
      ),
    [pinnedIds],
  );
  const list = useThreads("", undefined, false, {
    enabled,
    sidebar: true,
    includeActive: true,
    pinned: false,
  });
  const {
    observed,
    anchoredOwnerIds,
    activeWorkerCounts,
    ownersWithObservedWorkers,
  } = useNavigationObservations({
    list,
    enabled,
    belongs,
    selected,
    selectedUpdatedAt,
  });
  const rows = [...observed.values()]
    .filter(
      ({ thread }) =>
        thread.role !== "worker" &&
        !thread.pinned &&
        (!thread.archived || anchoredOwnerIds.has(thread.thread_id)),
    )
    .sort((left, right) => {
      const a = left.thread.touched_at ?? left.thread.created_at ?? "";
      const b = right.thread.touched_at ?? right.thread.created_at ?? "";
      return (
        b.localeCompare(a) ||
        right.thread.thread_id.localeCompare(left.thread.thread_id)
      );
    });
  const renderRow = (row: NavigationRow) =>
    row.thread.role === "coordinator" ? (
      <CoordinatorEntry
        key={row.thread.thread_id}
        row={row}
        activeWorkerCount={activeWorkerCounts.get(row.thread.thread_id) ?? 0}
        hasObservedWorker={ownersWithObservedWorkers.has(row.thread.thread_id)}
        enabled={enabled}
        selected={selected}
        selectedUpdatedAt={selectedUpdatedAt}
      />
    ) : (
      <ThreadRow key={row.thread.thread_id} row={row} />
    );
  return (
    <section aria-label={t("Recent chats")}>
      {rows.map(renderRow)}
      {list.isPending && !list.data && enabled && (
        <div role="status" className={styles.initialLoading}>
          <span>{t("Loading chats…")}</span>
        </div>
      )}
      {list.data?.pages[0]?.total === 0 && !rows.length && (
        <small className={styles.emptyGroup}>
          {pinnedIds.size > 0 ? t("All chats are pinned") : t("No chats yet")}
        </small>
      )}
      <SidebarListNotice
        active={enabled}
        list={list}
        initialMessage={t("Couldn't load chats.")}
      />
      {list.hasNextPage && (
        <Button
          variant="ghost"
          size="xs"
          className={styles.showMore}
          loading={list.isFetchingNextPage}
          disabled={list.isFetching}
          onClick={() => void list.fetchNextPage({ cancelRefetch: false })}
          aria-label={t("Show more recent chats")}
        >
          {t("Show more")}
        </Button>
      )}
    </section>
  );
}

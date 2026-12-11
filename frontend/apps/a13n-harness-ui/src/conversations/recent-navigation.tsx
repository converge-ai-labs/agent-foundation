import { useCallback, useState } from "react";
import { CaretRight, EnvelopeSimpleOpen } from "@phosphor-icons/react";
import { ErrorNotice } from "../shell/ui";
import { navigationStatus, type StatusGroup } from "./navigation-projection";
import { useTranslation } from "../i18n";
import { Button } from "a13n-ui";
import type { Schema } from "../transport/client";
import { SidebarListNotice } from "./sidebar-read-feedback";
import { useThreads } from "./queries";
import { CoordinatorEntry } from "./coordinator-entry";
import { ThreadRow } from "./thread-row";
import { DraftNavigationRows } from "./draft-navigation-rows";
import styles from "./conversation.module.css";

import {
  navigationPagination,
  useNavigationObservations,
  type NavigationRow,
} from "./navigation-observations";

const EMPTY_PINNED_IDS: ReadonlySet<string> = new Set();

export function RecentNavigation({
  enabled,
  status = false,
  selected,
  selectedUpdatedAt,
  pinnedIds = EMPTY_PINNED_IDS,
  newDrafts = [],
}: {
  enabled: boolean;
  status?: boolean;
  selected?: Schema<"ThreadSummary">;
  selectedUpdatedAt: number;
  pinnedIds?: ReadonlySet<string>;
  newDrafts?: readonly Schema<"NewDraftSummary">[];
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
    includePending: status,
    independentOnly: true,
    pinned: false,
  });
  const {
    observed,
    anchoredOwnerIds,
    activeWorkerCounts,
    ownersWithObservedWorkers,
    tracker,
  } = useNavigationObservations({
    list,
    enabled,
    belongs,
    selected,
    selectedUpdatedAt,
  });
  const [closed, setClosed] = useState<ReadonlySet<StatusGroup>>(
    () => new Set(),
  );
  const [disclosed, setDisclosed] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [markingRead, setMarkingRead] = useState(false);
  const [markReadFailed, setMarkReadFailed] = useState(false);
  const changeDisclosure = useCallback((id: string, open: boolean) => {
    setDisclosed((previous) => {
      const next = new Set(previous);
      if (open) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const rows = [...observed.values()]
    .filter(
      ({ thread }) =>
        thread.role !== "worker" &&
        !thread.pinned &&
        (!thread.archived ||
          (!status &&
            (activeWorkerCounts.has(thread.thread_id) ||
              anchoredOwnerIds.has(thread.thread_id)))),
    )
    .sort((left, right) => {
      const a = left.thread.touched_at ?? left.thread.created_at ?? "";
      const b = right.thread.touched_at ?? right.thread.created_at ?? "";
      return (
        b.localeCompare(a) ||
        right.thread.thread_id.localeCompare(left.thread.thread_id)
      );
    });
  const pagination = navigationPagination(list, rows);
  const coordinatorIds = new Set(
    rows
      .filter(({ thread }) => thread.role === "coordinator" && !thread.archived)
      .map(({ thread }) => thread.thread_id),
  );
  const topDrafts = status
    ? []
    : newDrafts.filter(
        ({ coordinator_thread_id: owner }) =>
          !owner || (!coordinatorIds.has(owner) && !pinnedIds.has(owner)),
      );
  const renderRow = (row: NavigationRow) =>
    row.thread.role === "coordinator" ? (
      <CoordinatorEntry
        key={row.thread.thread_id}
        row={row}
        newDrafts={
          !status && !row.thread.archived
            ? newDrafts.filter(
                (draft) => draft.coordinator_thread_id === row.thread.thread_id,
              )
            : undefined
        }
        activeWorkerCount={activeWorkerCounts.get(row.thread.thread_id) ?? 0}
        hasObservedWorker={ownersWithObservedWorkers.has(row.thread.thread_id)}
        enabled={enabled}
        selected={selected}
        selectedUpdatedAt={selectedUpdatedAt}
        disclosed={status ? disclosed.has(row.thread.thread_id) : undefined}
        onDisclosureChange={status ? changeDisclosure : undefined}
      />
    ) : (
      <ThreadRow key={row.thread.thread_id} row={row} />
    );
  const loading = list.isPending && !list.data && enabled && (
    <div role="status" className={styles.initialLoading}>
      <span>{t("Loading chats…")}</span>
    </div>
  );
  const empty = list.data?.pages[0]?.total === 0 && !rows.length && (
    <small className={styles.emptyGroup}>
      {pinnedIds.size > 0 ? t("All chats are pinned") : t("No chats yet")}
    </small>
  );
  const listNotice = (
    <SidebarListNotice
      active={enabled}
      list={list}
      initialMessage={t("Couldn't load chats.")}
    />
  );
  const showMore = pagination.hasMore && (
    <Button
      variant="ghost"
      size="xs"
      className={styles.showMore}
      loading={list.isFetchingNextPage}
      disabled={list.isFetching}
      onClick={() => void pagination.loadMore()}
      aria-label={
        status ? t("Show more completed chats") : t("Show more recent chats")
      }
    >
      {t("Show more")}
    </Button>
  );
  if (!status)
    return (
      <section aria-label={t("Recent chats")}>
        <DraftNavigationRows drafts={topDrafts} />
        {rows.map(renderRow)}
        {loading}
        {!topDrafts.length && empty}
        {listNotice}
        {showMore}
      </section>
    );

  const groups: Record<
    StatusGroup,
    { row: NavigationRow; priority: number }[]
  > = {
    attention: [],
    active: [],
    completed: [],
  };
  for (const row of rows) {
    const { group, priority } = navigationStatus(row);
    groups[group].push({ row, priority });
  }
  groups.attention.sort((a, b) => a.priority - b.priority);
  const unread = groups.attention
    .map(({ row }) => row.thread)
    .filter((thread) => thread.unread);
  const markAllRead = async () => {
    if (!tracker || markingRead) return;
    setMarkingRead(true);
    setMarkReadFailed(false);
    try {
      const saved = await tracker.acknowledgeAll(unread);
      setMarkReadFailed(!saved);
    } finally {
      setMarkingRead(false);
    }
  };
  const sections = [
    ["attention", t("Needs attention")],
    ["active", t("In progress")],
    ["completed", t("Completed")],
  ] as const;
  const visibleSections = sections.filter(
    ([group]) =>
      groups[group].length > 0 || (group === "completed" && pagination.hasMore),
  );
  return (
    <>
      {loading}
      {empty}
      {listNotice}
      {!loading &&
        !empty &&
        visibleSections.map(([group, label]) => {
          const open = !closed.has(group);
          const count = group !== "completed" ? groups[group].length : 0;
          return (
            <section
              key={group}
              aria-label={label}
              className={styles.statusGroup}
            >
              <div className={styles.groupHeading}>
                <button
                  type="button"
                  className={styles.statusToggle}
                  aria-label={label}
                  aria-expanded={open}
                  onClick={() =>
                    setClosed((previous) => {
                      const next = new Set(previous);
                      if (open) next.add(group);
                      else next.delete(group);
                      return next;
                    })
                  }
                >
                  <span className={styles.statusIndicator} aria-hidden="true">
                    <CaretRight
                      className={open ? styles.expandedChevron : undefined}
                    />
                  </span>
                  <span>{label}</span>
                  {count > 0 && (
                    <small className={styles.statusCount} aria-hidden="true">
                      {t("{{count, number}}", { count })}
                    </small>
                  )}
                </button>
                {group === "attention" && unread.length > 0 && (
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    disabled={!tracker || markingRead}
                    className={styles.statusRead}
                    aria-label={t("Mark all read")}
                    title={t("Mark all read")}
                    onClick={() => void markAllRead()}
                  >
                    <EnvelopeSimpleOpen aria-hidden="true" />
                  </Button>
                )}
              </div>
              <div hidden={!open} className={styles.groupThreads}>
                {group === "attention" && markReadFailed && (
                  <ErrorNotice
                    inline
                    error={t("Some chats couldn't be marked as read.")}
                  />
                )}
                {groups[group].map(({ row }) => renderRow(row))}
                {group === "completed" && showMore}
              </div>
            </section>
          );
        })}
    </>
  );
}

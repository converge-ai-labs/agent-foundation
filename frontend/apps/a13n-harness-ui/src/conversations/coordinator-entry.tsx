import { useTranslation } from "../i18n";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button } from "a13n-ui";
import type { Schema } from "../transport/client";
import { SidebarListNotice } from "./sidebar-read-feedback";
import { useThreads } from "./queries";
import { ThreadRow } from "./thread-row";
import { DraftNavigationRows } from "./draft-navigation-rows";
import { useResultObservations, type ObservationChange } from "./results";
import type { NavigationRow } from "./navigation-observations";
import styles from "./coordinator.module.css";

export function CoordinatorEntry({
  row,
  activeWorkerCount,
  hasObservedWorker,
  enabled,
  selected,
  selectedUpdatedAt,
  disclosed,
  onDisclosureChange,
  pinnedSection = false,
  projectName,
  newDrafts = [],
}: {
  row: NavigationRow;
  activeWorkerCount: number;
  hasObservedWorker: boolean;
  enabled: boolean;
  selected?: Schema<"ThreadSummary">;
  selectedUpdatedAt: number;
  disclosed?: boolean;
  onDisclosureChange?: (id: string, open: boolean) => void;
  pinnedSection?: boolean;
  projectName?: string;
  newDrafts?: readonly Schema<"NewDraftSummary">[];
}) {
  const { t } = useTranslation();
  const [localExpanded, setLocalExpanded] = useState(false);
  const owner = row.thread.thread_id;
  const expanded = disclosed ?? localExpanded;
  const setExpanded = useCallback(
    (open: boolean) => {
      if (onDisclosureChange) onDisclosureChange(owner, open);
      else setLocalExpanded(open);
    },
    [onDisclosureChange, owner],
  );
  const hasWorkers =
    (row.thread.unarchived_worker_count ?? 0) > 0 ||
    hasObservedWorker ||
    newDrafts.length > 0;
  const open = hasWorkers && expanded;
  useEffect(() => {
    if (!hasWorkers && expanded) setExpanded(false);
  }, [hasWorkers, expanded, setExpanded]);
  const workers = useThreads(
    "",
    row.thread.configuration.project_id ?? undefined,
    false,
    {
      enabled:
        enabled &&
        open &&
        ((row.thread.unarchived_worker_count ?? 0) > 0 || hasObservedWorker),
      sidebar: true,
      coordinatorThreadId: owner,
      limit: 5,
      includeActive: true,
    },
  );
  const rows = new Map<string, NavigationRow>(
    [
      ...(workers.data?.pages.flatMap((page) => page.rows) ?? []),
      ...(workers.data?.pages[0]?.active_rows ?? []),
    ]
      .filter((item) => item.thread.coordinator_thread_id === owner)
      .map((item) => [item.thread.thread_id, item]),
  );
  const matches = useCallback(
    ({ id, before, after }: ObservationChange) =>
      open &&
      (id === selected?.thread_id ||
        before?.thread.coordinator_thread_id === owner ||
        after?.thread.coordinator_thread_id === owner),
    [open, selected?.thread_id, owner],
  );
  const results = useResultObservations(matches);
  const pageTimes = useMemo(() => {
    const times = new Map<string, number>();
    workers.data?.pages.forEach((page, index) => {
      for (const { thread } of [
        ...page.rows,
        ...(index === 0 ? (page.active_rows ?? []) : []),
      ]) {
        if (!times.has(thread.thread_id))
          times.set(thread.thread_id, page.observedAt);
      }
    });
    return times;
  }, [workers.data]);
  const pageObservedAt = (id: string) =>
    rows.get(id)?.observedAt ?? pageTimes.get(id) ?? 0;
  for (const [id, item] of rows) {
    const observation = results.get(id);
    if (
      observation?.thread.coordinator_thread_id === owner &&
      observation.observedAt > pageObservedAt(id)
    )
      rows.set(id, { ...item, thread: observation.thread });
  }
  if (
    selected?.coordinator_thread_id === owner &&
    (!rows.has(selected.thread_id) ||
      selectedUpdatedAt >
        Math.max(
          pageObservedAt(selected.thread_id),
          results.get(selected.thread_id)?.observedAt ?? 0,
        ))
  )
    rows.set(selected.thread_id, {
      ...rows.get(selected.thread_id),
      thread: selected,
    });
  const visibleRows = [...rows.values()]
    .filter((item) => !item.thread.archived)
    .sort((left, right) => {
      const active =
        Number(right.thread.root_activity.state !== "inactive") -
        Number(left.thread.root_activity.state !== "inactive");
      return (
        active ||
        (
          right.thread.touched_at ??
          right.thread.created_at ??
          ""
        ).localeCompare(left.thread.touched_at ?? left.thread.created_at ?? "")
      );
    });
  const toggle = useCallback(() => setExpanded(!open), [open, setExpanded]);
  return (
    <>
      <ThreadRow
        row={row}
        activeWorkerCount={activeWorkerCount}
        disclosure={
          hasWorkers ? { expanded: open, onToggle: toggle } : undefined
        }
        pinnedSection={pinnedSection}
        projectName={projectName}
      />
      {open && (
        <div
          className={styles.workers}
          aria-label={t("Workers for {{title}}", {
            title: row.thread.title || t("Coordinator"),
          })}
        >
          <DraftNavigationRows drafts={newDrafts} />
          {visibleRows.map((item) => (
            <ThreadRow key={item.thread.thread_id} row={item} />
          ))}
          {workers.isFetching && !workers.data && (
            <small role="status">{t("Loading workers…")}</small>
          )}
          <SidebarListNotice
            active={enabled}
            list={workers}
            initialMessage={t("Couldn't load workers.")}
          />
          {workers.hasNextPage && (
            <Button
              variant="ghost"
              size="xs"
              loading={workers.isFetchingNextPage}
              disabled={workers.isFetching}
              onClick={() =>
                void workers.fetchNextPage({ cancelRefetch: false })
              }
            >
              {t("More workers")}
            </Button>
          )}
        </div>
      )}
    </>
  );
}

import { canShareThread } from "../sharing";
import type { TFunction } from "i18next";
import { useTranslation } from "../i18n";
import {
  NavigationDisplay,
  metadataIcons,
  type MetadataField,
} from "./navigation-display";
import { memo, useContext, useEffect, useId, useRef, useState } from "react";
import { NavLink, useNavigate, useLocation } from "react-router";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Button,
  Menu,
  MenuCreateHandle,
  MenuTrigger,
  MenuPopup,
  MenuItem,
} from "a13n-ui";
import {
  ChatCircle,
  EnvelopeSimple,
  CaretRight,
  Question,
  CircleNotch,
  WarningCircleIcon,
  Archive,
  ArrowUp,
  ArrowDown,
  DotsThree,
  GitFork,
  PencilSimple,
  PushPin,
  ShareNetwork,
  SlidersHorizontal,
  Star,
  Trash,
} from "@phosphor-icons/react";
import { result, type Schema } from "../transport/client";
import { useTransport } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import { useThreadArchive } from "./use-thread-archive";
import { refreshThreadLists } from "./queries";
import { refreshThread } from "./refresh";
import { refreshActivity } from "./activity-updates";
import { applyThreadMutation } from "./thread-updates";
import { ComposerDrafts } from "./composer";
import { conversationTitle } from "./local-input";
import { NewConversationDrafts, newConversationPath } from "./new-conversation";
import styles from "./conversation.module.css";
import { useResultTracker, useThreadReadState } from "./results";
import { useHasUnsent, useUnsentStore } from "./unsent";
import { CoordinatorIcon } from "./coordinator-icon";
import { canDeleteThread, DeleteThread } from "./delete-thread";
import {
  canPromoteCoordinator,
  CoordinatorPromotion,
  useCoordinatorMutation,
} from "./coordinator-settings";

import { NavigationDragContext } from "./navigation-drag";
import { ThreadLinkChip } from "./thread-link-chip";

function threadState(row: ActivityRow, t: TFunction) {
  if (row.pending_decision) return t("Needs your answer");
  if (row.thread.root_activity.state === "preparing") return t("Preparing");
  if (row.thread.root_activity.state === "running") return t("Running");
  if (row.thread.last_execution?.status === "failed") return t("Failed");
  if (row.thread.last_execution?.status === "unknown")
    return t("Outcome unknown");
  if (row.thread.archived) return t("Archived");
  return "";
}

function ThreadStateIcon({ row }: { row: ActivityRow }) {
  if (row.pending_decision)
    return <Question className={styles.threadWaiting} aria-hidden="true" />;
  if (row.thread.root_activity.state !== "inactive")
    return <CircleNotch className={styles.threadRunning} aria-hidden="true" />;
  if (["failed", "unknown"].includes(row.thread.last_execution?.status ?? ""))
    return (
      <WarningCircleIcon className={styles.threadFailed} aria-hidden="true" />
    );
  return row.thread.archived ? (
    <Archive aria-hidden="true" />
  ) : (
    <ChatCircle aria-hidden="true" />
  );
}

type ActivityRow = Pick<Schema<"ThreadActivityView">, "thread"> &
  Partial<Schema<"ThreadActivityView">>;

function compactUpdated(t: TFunction, timestamp: number, now: number) {
  const minutes = Math.max(0, Math.floor((now - timestamp) / 60_000));
  if (minutes < 60) return t("{{count, number}}m", { count: minutes });
  if (minutes < 1440)
    return t("{{count, number}}h", { count: Math.floor(minutes / 60) });
  return t("{{count, number}}d", { count: Math.floor(minutes / 1440) });
}

function ThreadRowView({
  row,
  activeWorkerCount = 0,
  disclosure,
  pinnedSection = false,
  projectName,
}: {
  row: ActivityRow;
  activeWorkerCount?: number;
  disclosure?: { expanded: boolean; onToggle: () => void };
  pinnedSection?: boolean;
  projectName?: string;
}) {
  const { t, i18n } = useTranslation();
  const display = useContext(NavigationDisplay);
  const drag = useContext(NavigationDragContext);
  const rowElement = useRef<HTMLDivElement>(null);
  const sortable =
    !!drag &&
    !row.thread.archived &&
    row.thread.role !== "worker" &&
    !row.thread.parent_thread_id;
  const coordinator = useCoordinatorMutation(row.thread);
  const [promoting, setPromoting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const results = useResultTracker();
  const unsent = useHasUnsent(row.thread.thread_id);
  const canMarkUnread =
    !row.thread.archived &&
    row.thread.role !== "worker" &&
    !row.thread.parent_thread_id &&
    !row.thread.memory_scope;
  const reading = useThreadReadState(row.thread.thread_id);
  const unread = canMarkUnread
    ? reading &&
      (reading.read_state_version ?? 0) >= (row.thread.read_state_version ?? 0)
      ? reading.unread
      : row.thread.unread
    : false;
  const navigate = useNavigate();
  const location = useLocation();
  const transport = useTransport();
  const queries = useQueryClient();
  const newDrafts = useContext(NewConversationDrafts);
  const composers = useContext(ComposerDrafts);
  const unsentStore = useUnsentStore();
  const titleId = useId();
  const title = conversationTitle(
    row.thread,
    composers.get(row.thread.thread_id)?.localInputs,
    t("Untitled chat"),
  );
  const projectId = row.thread.configuration.project_id;
  const project =
    projectName ??
    (projectId
      ? (display?.projects.get(projectId) ??
        (display?.projectsLoaded
          ? t("Unavailable projects")
          : (row.project_name ?? t("Unavailable projects"))))
      : t("No project"));
  const showProjectTooltip =
    !display?.metadata.includes("project") &&
    (pinnedSection || (display != null && display.groupBy !== "projects"));
  const metadata: (
    | { field: Exclude<MetadataField, "link">; text: string }
    | {
        field: "link";
        primary: Schema<"UrlLinkView">;
        others: Schema<"UrlLinkView">[];
      }
  )[] = [];
  let updatedTooltip: string | undefined;
  if (
    display?.metadata.includes("branch") &&
    (row.git_branch || row.git_detached)
  ) {
    metadata.push({
      field: "branch",
      text: row.git_branch || t("Detached HEAD"),
    });
  }
  if (display?.metadata.includes("link") && !transport.shareId) {
    const [primary, ...others] = row.url_links ?? [];
    if (primary) metadata.push({ field: "link", primary, others });
  }
  if (display?.metadata.includes("project"))
    metadata.push({ field: "project", text: project });
  if (display?.metadata.includes("host")) {
    const device = row.default_device_remote
      ? (row.default_device_name ?? t("Unavailable device"))
      : t("Local");
    const count = row.additional_device_count ?? 0;
    metadata.push({
      field: "host",
      text: count
        ? t("{{device}} +{{count, number}}", { device, count })
        : device,
    });
  }
  if (display?.metadata.includes("updated")) {
    const timestamp = Date.parse(
      row.thread.touched_at ?? row.thread.created_at,
    );
    if (Number.isFinite(timestamp)) {
      metadata.push({
        field: "updated",
        text: compactUpdated(t, timestamp, display.now),
      });
      updatedTooltip = new Intl.DateTimeFormat(i18n.resolvedLanguage, {
        dateStyle: "full",
        timeStyle: "long",
      }).format(timestamp);
    }
  }
  const isCoordinator = row.thread.role === "coordinator";
  const state = threadState(row, t);
  const workerActivity =
    activeWorkerCount > 0
      ? t("Active worker count", { count: activeWorkerCount })
      : "";
  const [actionsMenu] = useState(() => MenuCreateHandle());
  const actionsId = useId();
  const actionsButton = useRef<HTMLButtonElement>(null);
  const quickArchiveButton = useRef<HTMLButtonElement>(null);
  const restoreQuickArchiveFocus = useRef(false);
  const canStar = row.thread.role !== "worker" && !row.thread.parent_thread_id;
  const canPin =
    canStar &&
    !row.thread.memory_scope &&
    row.thread.thread_id !== "thread_bot" &&
    row.thread.configuration.agent_source.kind !== "live";
  const pinLabel = row.thread.pinned ? t("Unpin chat") : t("Pin chat");
  const pin = useMutation({
    mutationFn: () =>
      result(
        transport.client.PATCH("/api/threads/{thread_id}/metadata", {
          params: { path: { thread_id: row.thread.thread_id } },
          body: {
            expected_version: row.thread.metadata_version,
            patch: { pinned: !row.thread.pinned },
          },
        }),
      ),
    onSuccess: (updated) => applyThreadMutation(queries, updated),
    onSettled: () => {
      refreshThread(queries, row.thread.thread_id, "metadata");
      refreshActivity(queries, transport, row.thread.thread_id);
      if (document.activeElement === document.body)
        actionsButton.current?.focus();
    },
  });
  const togglePin = () => {
    if (pin.isPending) return;
    pin.mutate();
  };
  const starLabel = row.thread.starred ? t("Unstar chat") : t("Star chat");
  const star = useMutation({
    mutationFn: () =>
      result(
        transport.client.PATCH("/api/threads/{thread_id}/metadata", {
          params: { path: { thread_id: row.thread.thread_id } },
          body: {
            expected_version: row.thread.metadata_version,
            patch: { starred: !row.thread.starred },
          },
        }),
      ),
    onSuccess: (updated) => applyThreadMutation(queries, updated),
    onSettled: () => {
      refreshThread(queries, row.thread.thread_id, "metadata");
      refreshActivity(queries, transport, row.thread.thread_id);
      if (document.activeElement === document.body)
        actionsButton.current?.focus();
    },
  });
  const toggleStar = () => {
    if (star.isPending) return;
    star.mutate();
  };
  const markUnread = useMutation({
    mutationFn: (_clearFence: (() => void) | undefined) =>
      result(
        transport.client.POST("/api/threads/{thread_id}/unread", {
          params: { path: { thread_id: row.thread.thread_id } },
        }),
      ),
    onSuccess: (updated) => {
      results?.observe(updated);
      applyThreadMutation(queries, updated);
      refreshThread(queries, updated.thread_id, "metadata");
    },
    onError: (_error, clearFence) => clearFence?.(),
    onSettled: () => {
      if (document.activeElement === document.body)
        actionsButton.current?.focus();
    },
  });
  const fork = useMutation({
    mutationFn: () =>
      result(
        transport.client.POST("/api/threads/{thread_id}/fork", {
          params: { path: { thread_id: row.thread.thread_id } },
        }),
      ),
    onSuccess: (copied) => {
      void refreshThreadLists(queries);
      navigate(`/threads/${encodeURIComponent(copied.thread_id)}`);
    },
  });
  const archive = useThreadArchive(row.thread, (archived) => {
    if (!archived) return;
    if (newDrafts.detachArchived(row.thread.thread_id, composers))
      unsentStore?.forget(row.thread.thread_id);
    if (
      location.pathname ===
      `/threads/${encodeURIComponent(row.thread.thread_id)}`
    )
      navigate(newConversationPath(row.thread.configuration.project_id));
  });
  const canArchive =
    row.thread.configuration.agent_source.kind !== "live" &&
    row.thread.thread_id !== "thread_bot" &&
    !row.thread.memory_scope &&
    !row.thread.parent_thread_id;
  const archiveDisabled =
    archive.isPending ||
    row.thread.root_activity.state !== "inactive" ||
    (!row.thread.archived && activeWorkerCount > 0);
  useEffect(() => {
    if (!restoreQuickArchiveFocus.current) return;
    restoreQuickArchiveFocus.current = false;
    if (row.thread.archived || document.activeElement !== document.body) return;
    const button = quickArchiveButton.current;
    if (button && !button.disabled) button.focus();
    if (document.activeElement === document.body)
      actionsButton.current?.focus();
  }, [archive.status, archive.submittedAt, row.thread.archived]);
  return (
    <div>
      <div
        ref={rowElement}
        key={row.thread.thread_id}
        className={styles.threadRow}
        data-metadata={metadata.length > 0 || undefined}
        onContextMenu={(event) => {
          if (
            !event.currentTarget.contains(event.target as Node) ||
            (event.target instanceof Element &&
              event.target.closest('a[target="_blank"]'))
          )
            return;
          event.preventDefault();
          actionsMenu.open(actionsId);
        }}
        data-nav-thread={sortable ? row.thread.thread_id : undefined}
        data-nav-source={drag?.moving === row.thread.thread_id || undefined}
      >
        {disclosure ? (
          <button
            type="button"
            className={styles.threadDisclosure}
            aria-label={
              disclosure.expanded
                ? t("Collapse workers for {{title}}", { title })
                : t("Expand workers for {{title}}", { title })
            }
            aria-expanded={disclosure.expanded}
            onClick={disclosure.onToggle}
          >
            <CaretRight
              aria-hidden="true"
              className={
                disclosure.expanded ? styles.expandedChevron : undefined
              }
            />
          </button>
        ) : (
          pinnedSection && (
            <span className={styles.threadPinIcon} aria-hidden="true">
              <PushPin size={14} />
            </span>
          )
        )}
        <div className={styles.threadContent}>
          <NavLink
            draggable={false}
            onPointerDown={
              sortable
                ? (event) =>
                    drag.begin(event, {
                      kind: "thread",
                      id: row.thread.thread_id,
                      label: title,
                      thread: row.thread,
                    })
                : undefined
            }
            onKeyDown={
              sortable
                ? (event) => {
                    if (
                      event.altKey &&
                      ["ArrowUp", "ArrowDown"].includes(event.key)
                    ) {
                      event.preventDefault();
                      drag.moveThread(
                        row.thread,
                        rowElement.current!,
                        event.key === "ArrowUp" ? -1 : 1,
                      );
                      requestAnimationFrame(() =>
                        rowElement.current
                          ?.querySelector<HTMLElement>("a")
                          ?.focus(),
                      );
                    }
                  }
                : undefined
            }
            aria-keyshortcuts={
              sortable ? "Alt+ArrowUp Alt+ArrowDown" : undefined
            }
            to={`/threads/${encodeURIComponent(row.thread.thread_id)}`}
            aria-labelledby={[
              titleId,
              isCoordinator &&
                title !== t("Coordinator") &&
                `${titleId}-coordinator`,
              workerActivity && `${titleId}-workers`,
              unsent && `${titleId}-draft`,
              state && `${titleId}-status`,
              unread && `${titleId}-unread`,
            ]
              .filter(Boolean)
              .join(" ")}
            title={[
              showProjectTooltip ? `${title} · ${project}` : title,
              ...metadata.flatMap((item) => {
                if (item.field === "link") return [];
                return item.field === "updated"
                  ? (updatedTooltip ?? item.text)
                  : item.text;
              }),
              state || workerActivity,
            ]
              .filter(Boolean)
              .join("\n")}
            className={({ isActive }) =>
              `${styles.threadLink} ${isActive ? styles.selected : ""}`
            }
          >
            <strong
              id={titleId}
              title={showProjectTooltip ? `${title} · ${project}` : title}
            >
              {title}
            </strong>
            {isCoordinator && title !== t("Coordinator") && (
              <span className={styles.srOnly} id={`${titleId}-coordinator`}>
                {t("Coordinator")}
              </span>
            )}
          </NavLink>
          <div className={styles.threadMarkers}>
            {isCoordinator && workerActivity && (
              <small
                id={`${titleId}-workers`}
                className={styles.coordinatorActivity}
                title={workerActivity}
                aria-label={workerActivity}
              >
                {t("{{count, number}}", { count: activeWorkerCount })}
              </small>
            )}
            {unsent && (
              <span
                id={`${titleId}-draft`}
                className={styles.draftMarker}
                role="img"
                aria-label={t("Draft - Unsent input")}
                title={t("Unsent input")}
              >
                <PencilSimple size={12} aria-hidden="true" />
              </span>
            )}
            {state && (
              <span
                id={`${titleId}-status`}
                className={styles.threadStatus}
                title={state}
              >
                <ThreadStateIcon row={row} />
                <span className={styles.srOnly}>{state}</span>
              </span>
            )}
            {unread && (
              <span
                id={`${titleId}-unread`}
                className={styles.resultDot}
                role="img"
                aria-label={t("New result")}
                title={t("New result")}
              />
            )}
            {canStar && row.thread.starred && (
              <span
                className={styles.threadStar}
                role="img"
                aria-label={t("Starred chat: {{title}}", { title })}
                title={t("Starred - Shared with everyone in this project")}
              >
                <Star size={12} weight="fill" aria-hidden="true" />
              </span>
            )}
          </div>
          {metadata.length > 0 && (
            <div className={styles.threadMetadata}>
              {metadata.map((item) => {
                if (item.field === "link") {
                  return (
                    <ThreadLinkChip
                      key="link"
                      primary={item.primary}
                      others={item.others}
                    />
                  );
                }
                const Icon = metadataIcons[item.field];
                return (
                  <span
                    key={item.field}
                    className={styles.metadataItem}
                    data-field={item.field}
                  >
                    <Icon aria-hidden="true" />
                    <span className={styles.metadataValue}>{item.text}</span>
                  </span>
                );
              })}
            </div>
          )}
        </div>
        <Menu handle={actionsMenu}>
          <div className={styles.threadActions}>
            {canArchive && !row.thread.archived && (
              <Button
                ref={quickArchiveButton}
                variant="ghost"
                size="icon-xs"
                className={styles.quickArchive}
                disabled={archiveDisabled}
                aria-busy={archive.isPending}
                aria-label={t("Archive chat: {{name}}", { name: title })}
                title={t("Archive chat")}
                onClick={() => {
                  if (archiveDisabled) return;
                  archive.mutate(true, {
                    onSettled: () => {
                      // Restore lost focus after the updated button commits.
                      restoreQuickArchiveFocus.current = true;
                    },
                  });
                }}
              >
                <Archive className="size-3.5" aria-hidden="true" />
              </Button>
            )}
            <MenuTrigger
              id={actionsId}
              handle={actionsMenu}
              render={
                <Button ref={actionsButton} variant="ghost" size="icon-xs" />
              }
              aria-busy={
                pin.isPending ||
                star.isPending ||
                fork.isPending ||
                markUnread.isPending
              }
              aria-label={t("Actions for {{name}}", { name: title })}
            >
              <DotsThree className="size-3.5" />
            </MenuTrigger>
          </div>
          <MenuPopup align="start" side="right">
            {row.thread.role === "coordinator" && (
              <MenuItem
                disabled={row.thread.archived}
                onClick={() =>
                  navigate(
                    newConversationPath(
                      row.thread.configuration.project_id,
                      row.thread.thread_id,
                    ),
                  )
                }
              >
                <ChatCircle />
                {t("New worker")}
              </MenuItem>
            )}
            {sortable && (
              <>
                <MenuItem
                  onClick={() =>
                    drag.moveThread(row.thread, rowElement.current!, -1)
                  }
                >
                  <ArrowUp />
                  {t("Move up")}
                </MenuItem>
                <MenuItem
                  onClick={() =>
                    drag.moveThread(row.thread, rowElement.current!, 1)
                  }
                >
                  <ArrowDown />
                  {t("Move down")}
                </MenuItem>
              </>
            )}
            {canMarkUnread && (
              <MenuItem
                disabled={markUnread.isPending}
                onClick={() => {
                  if (markUnread.isPending) return;
                  markUnread.mutate(
                    results?.fenceManualUnread(
                      row.thread.thread_id,
                      (reading?.completion ?? row.thread.completion)?.version ??
                        0,
                    ),
                  );
                }}
              >
                <EnvelopeSimple />
                {t("Mark unread")}
              </MenuItem>
            )}
            {canPin && (
              <MenuItem disabled={pin.isPending} onClick={togglePin}>
                <PushPin weight={row.thread.pinned ? "fill" : "regular"} />
                {pinLabel}
              </MenuItem>
            )}
            {canStar && (
              <MenuItem disabled={star.isPending} onClick={toggleStar}>
                <Star weight={row.thread.starred ? "fill" : "regular"} />
                {starLabel}
              </MenuItem>
            )}
            {(
              [
                ["rename", t("Rename chat"), t("Rename"), PencilSimple],
                ["share", t("Share chat"), t("Share"), ShareNetwork],
                ["details", t("Chat details"), t("Details"), SlidersHorizontal],
              ] as const
            )
              .filter(
                ([action]) => action !== "share" || canShareThread(row.thread),
              )
              .map(([action, label, caption, Icon]) => (
                <MenuItem
                  key={action}
                  aria-label={label}
                  onClick={() =>
                    navigate(
                      `/threads/${encodeURIComponent(row.thread.thread_id)}?dialog=${action}`,
                    )
                  }
                >
                  <Icon />
                  {caption}
                </MenuItem>
              ))}
            {row.thread.role === "ordinary" &&
              !row.thread.parent_thread_id &&
              !row.thread.memory_scope &&
              (row.thread.configuration.agent_source.kind === "agent" ||
                row.thread.configuration.agent_source.kind === "acp_agent") && (
                <MenuItem
                  disabled={fork.isPending}
                  onClick={() => fork.mutate()}
                >
                  <GitFork />
                  {t("Fork chat")}
                </MenuItem>
              )}
            {row.thread.role === "ordinary" &&
              row.thread.configuration.project_id && (
                <MenuItem
                  disabled={
                    !canPromoteCoordinator(row.thread, !!row.pending_decision)
                  }
                  onClick={() => setPromoting(true)}
                >
                  <CoordinatorIcon size={16} />
                  {t("Make Coordinator")}
                </MenuItem>
              )}
            {row.thread.role === "coordinator" && (
              <MenuItem
                disabled={coordinator.isPending}
                onClick={() => coordinator.mutate(!row.thread.auto_followup)}
              >
                <CoordinatorIcon size={16} />
                {row.thread.auto_followup
                  ? t("Pause follow-ups")
                  : t("Enable follow-ups")}
              </MenuItem>
            )}
            {canArchive && (
              <MenuItem
                disabled={archiveDisabled}
                onClick={() => archive.mutate(!row.thread.archived)}
              >
                <Archive />
                {row.thread.archived ? t("Restore chat") : t("Archive chat")}
              </MenuItem>
            )}
            {canDeleteThread(row.thread) && (
              <MenuItem variant="destructive" onClick={() => setDeleting(true)}>
                <Trash />
                {t("Delete chat")}
              </MenuItem>
            )}
          </MenuPopup>
        </Menu>
      </div>
      <ErrorNotice
        error={
          markUnread.error ||
          pin.error ||
          star.error ||
          archive.error ||
          fork.error ||
          coordinator.error
        }
      />
      {deleting && (
        <DeleteThread thread={row.thread} close={() => setDeleting(false)} />
      )}
      <CoordinatorPromotion
        open={promoting}
        close={() => setPromoting(false)}
        mutation={coordinator}
      />
    </div>
  );
}
export const ThreadRow = memo(
  ThreadRowView,
  (before, after) =>
    before.row.thread === after.row.thread &&
    before.row.pending_decision === after.row.pending_decision &&
    before.row.project_name === after.row.project_name &&
    before.row.git_branch === after.row.git_branch &&
    before.row.git_detached === after.row.git_detached &&
    before.row.url_links === after.row.url_links &&
    before.row.default_device_remote === after.row.default_device_remote &&
    before.row.default_device_name === after.row.default_device_name &&
    before.row.additional_device_count === after.row.additional_device_count &&
    before.activeWorkerCount === after.activeWorkerCount &&
    before.disclosure?.expanded === after.disclosure?.expanded &&
    before.disclosure?.onToggle === after.disclosure?.onToggle &&
    before.pinnedSection === after.pinnedSection &&
    before.projectName === after.projectName,
);

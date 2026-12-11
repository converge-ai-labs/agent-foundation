import { AppSidebarItems } from "../app-plugins/slots";
import {
  groupProjectNavigationRows,
  projectRowVisibility,
} from "./navigation-projection";
import { useTranslation } from "../i18n";
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { SharePanel } from "../sharing";
import { NavLink, useMatch, useNavigate } from "react-router";
import {
  Button,
  Menu,
  MenuTrigger,
  MenuPopup,
  MenuItem,
  MenuGroup,
  MenuGroupLabel,
  MenuSeparator,
  MenuCheckboxItem,
  MenuRadioGroup,
  MenuRadioItem,
  Tooltip,
  TooltipTrigger,
  TooltipPopup,
} from "a13n-ui";
import {
  Plus,
  ChartBar,
  ShareNetwork,
  ArrowCounterClockwise,
  Folder,
  CaretRight,
  DotsThree,
  Gear,
  ArrowUp,
  ArrowDown,
  PencilSimpleIcon,
  Check,
  ChatCircle,
} from "@phosphor-icons/react";
import { useProjects, useTransport } from "../transport/context";
import { result, type Schema } from "../transport/client";
import { ErrorNotice } from "../shell/ui";
import {
  SidebarListNotice,
  SidebarReadNotice,
  useSidebarReadFailures,
} from "./sidebar-read-feedback";
import { useConnectivity } from "../shell/connection";
import { useLookupError, useResultTracker } from "./results";
import {
  refreshThreadLists,
  useThread,
  useThreadOwners,
  useThreads,
} from "./queries";
import {
  useProjectExpansion,
  useProjectOrder,
  useChatOrder,
} from "./project-order";
import { CoordinatorEntry } from "./coordinator-entry";
import { NewProject } from "./new-project";
import { RenameProject } from "../configuration/rename-project";
import { newConversationPath } from "./new-conversation";
import { ThreadRow } from "./thread-row";
import styles from "./conversation.module.css";
import { writePreference } from "../shell/preferences";
import {
  NavigationDisplay,
  metadataFields,
  guestMetadataFields,
  metadataIcons,
  readGrouping,
  readMetadata,
  type MetadataField,
} from "./navigation-display";
import {
  shortcutAttributes,
  useWorkbenchShortcut,
} from "../shell/workbench-shortcuts";
import { RecentNavigation } from "./recent-navigation";
import {
  navigationPagination,
  useNavigationObservations,
  type NavigationRow,
} from "./navigation-observations";
import { InboxNavigation } from "../inbox";
import { DraftsNavigation } from "./drafts-page";
import { DraftNavigationRows } from "./draft-navigation-rows";
import { useNewDrafts } from "./unsent";
import { BotNavigation } from "../bot";
import { ChatSearch } from "./chat-search";

import { NavigationDragContext, useNavigationDrag } from "./navigation-drag";
import { applyThreadMutation } from "./thread-updates";
import { refreshThread } from "./refresh";
import { refreshActivity } from "./activity-updates";

type Group = {
  id: string;
  name: string;
  projectId?: string;
  roots?: string[];
  scope?: "projectless" | "unavailable";
};

function normalizeIsoUtc(value?: string | null): string {
  if (!value) return "";
  const match =
    /^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$/.exec(
      value,
    );
  if (!match) {
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? value : new Date(parsed).toISOString();
  }
  const [, base, frac = "", zone = "Z"] = match;
  if (zone !== "Z") {
    const parsed = Date.parse(value);
    if (!Number.isNaN(parsed)) {
      const msIso = new Date(parsed).toISOString();
      const subMs = frac.slice(3, 6).padEnd(3, "0");
      return msIso.replace(/Z$/, `${subMs}Z`);
    }
  }
  return `${base.replace(" ", "T")}.${frac.slice(0, 6).padEnd(6, "0")}Z`;
}

function compareIsoDesc(left?: string | null, right?: string | null): number {
  const a = normalizeIsoUtc(left);
  const b = normalizeIsoUtc(right);
  return a === b ? 0 : b < a ? -1 : 1;
}

export function ConversationNavigation({
  active = true,
}: {
  active?: boolean;
}) {
  const { t } = useTranslation();
  const newChatShortcut = useWorkbenchShortcut("new_chat");
  const { canSubmit } = useConnectivity();
  const tracker = useResultTracker();
  const lookupError = useLookupError();
  const projects = useProjects();
  const newDrafts = useNewDrafts(active).data ?? [];
  const navigate = useNavigate();
  const match = useMatch("/threads/:threadId");
  const selectedId = match?.params.threadId ?? "";
  const selectedDetail = useThread(selectedId);
  const selected = selectedDetail.data?.thread;
  const selectedOwnerId = selected?.coordinator_thread_id ?? "";
  const selectedOwnerLookup = useThreadOwners(
    selectedOwnerId ? [selectedOwnerId] : [],
    active && !!selectedOwnerId,
  );
  const selectedOwner = selectedOwnerLookup.data?.find(
    (item) => item.thread_id === selectedOwnerId,
  );
  const selectedOwnerPending =
    !!selectedOwnerId &&
    !selectedOwner &&
    (selectedOwnerLookup.isPending || selectedOwnerLookup.isFetching) &&
    !selectedOwnerLookup.isError;
  const selectedOwnerIsPinned = Boolean(
    selectedOwner?.pinned && !selectedOwner.archived,
  );
  const [view, setView] = useState(readGrouping);
  const [metadata, setMetadata] = useState(readMetadata);
  const [now, setNow] = useState(Date.now);
  const updated = metadata.includes("updated");
  useEffect(() => {
    if (!updated || !active) return;
    const timer = window.setInterval(() => setNow(Date.now()), 15_000);
    return () => window.clearInterval(timer);
  }, [active, updated]);
  const changeMetadata = (field: MetadataField, checked: boolean) => {
    const next = checked
      ? [...metadata, field]
      : metadata.filter((item) => item !== field);
    if (field === "updated" && checked) setNow(Date.now());
    setMetadata(next);
    writePreference("navigation-metadata", next.join(","));
  };
  const changeView = (value: unknown) => {
    if (value !== "projects" && value !== "status" && value !== "recent")
      return;
    const next = value;
    order.cancel();
    drag.cancel();
    setView(next);
    writePreference("navigation-view", next);
  };
  const [adding, setAdding] = useState(false);
  const [renaming, setRenaming] = useState<Group | null>(null);
  const [expanded, setExpanded] = useProjectExpansion();
  const [pinnedDisclosed, setPinnedDisclosed] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const setPinnedDisclosedGroup = useCallback((id: string, open: boolean) => {
    setPinnedDisclosed((previous) => {
      if (previous.has(id) === open) return previous;
      const next = new Set(previous);
      if (open) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const pinnedList = useThreads("", undefined, false, {
    enabled: active,
    sidebar: true,
    limit: 100,
    pinned: true,
    includeActive: true,
  });
  const rawPinnedIds = useMemo(() => {
    const ids = new Set<string>();
    for (const page of pinnedList.data?.pages ?? []) {
      for (const { thread } of page.rows) {
        if (thread.pinned && !thread.archived) ids.add(thread.thread_id);
      }
    }
    if (selected?.pinned && !selected.archived) ids.add(selected.thread_id);
    if (selectedOwnerIsPinned && selectedOwner)
      ids.add(selectedOwner.thread_id);
    return ids;
  }, [pinnedList.data, selected, selectedOwner, selectedOwnerIsPinned]);
  const pinnedBelongs = useCallback(
    (thread: Schema<"ThreadSummary">) =>
      !thread.archived &&
      ((Boolean(thread.pinned) && thread.role !== "worker") ||
        (thread.role === "worker" &&
          !!thread.coordinator_thread_id &&
          rawPinnedIds.has(thread.coordinator_thread_id))),
    [rawPinnedIds],
  );
  const pinnedObservations = useNavigationObservations({
    list: pinnedList,
    enabled: active,
    belongs: pinnedBelongs,
    selected,
    selectedUpdatedAt: selectedDetail.dataUpdatedAt,
  });
  const pinnedRows = useMemo(
    () =>
      [...pinnedObservations.observed.values()]
        .filter(
          ({ thread }) =>
            thread.role !== "worker" &&
            Boolean(thread.pinned) &&
            !thread.archived,
        )
        .sort((left, right) => {
          const byTime = compareIsoDesc(
            left.thread.pinned_at ??
              left.thread.touched_at ??
              left.thread.created_at,
            right.thread.pinned_at ??
              right.thread.touched_at ??
              right.thread.created_at,
          );
          if (byTime !== 0) return byTime;
          return left.thread.thread_id === right.thread.thread_id
            ? 0
            : right.thread.thread_id < left.thread.thread_id
              ? -1
              : 1;
        }),
    [pinnedObservations.observed],
  );
  const pinnedPagination = navigationPagination(pinnedList, pinnedRows);
  const pinnedIds = useMemo(() => {
    const ids = new Set(pinnedRows.map((row) => row.thread.thread_id));
    if (selectedOwnerIsPinned && selectedOwner)
      ids.add(selectedOwner.thread_id);
    return ids;
  }, [pinnedRows, selectedOwner, selectedOwnerIsPinned]);
  const projectNames = useMemo(
    () =>
      new Map(
        (projects.data ?? []).map((project) => [
          project.project_id,
          project.name,
        ]),
      ),
    [projects.data],
  );
  const pinnedByGroup = useMemo(() => {
    const counts = new Map<string, number>();
    for (const { thread } of pinnedRows) {
      const project = thread.configuration.project_id;
      const groupId =
        project == null
          ? "@projectless"
          : projectNames.has(project)
            ? project
            : "@unavailable";
      counts.set(groupId, (counts.get(groupId) ?? 0) + 1);
    }
    return counts;
  }, [pinnedRows, projectNames]);
  const showPinnedSection = pinnedRows.length > 0;
  const refreshFailures = useSidebarReadFailures(active, [
    {
      error:
        view === "projects" &&
        projects.data !== undefined &&
        !projects.isFetching &&
        projects.error,
      retry: () => projects.refetch({ cancelRefetch: false }),
    },
    {
      error: lookupError,
      retry: () => tracker?.retryLookup() ?? Promise.resolve(),
    },
  ]);
  const order = useProjectOrder(
    (projects.data ?? []).map((project) => project.project_id),
  );
  const chatOrder = useChatOrder();
  const transport = useTransport();
  const guest = Boolean(transport.shareId);
  const visibleFields = guest ? guestMetadataFields : metadataFields;
  const display = useMemo(
    () => ({
      groupBy: view,
      metadata: guest
        ? metadata.filter((field) => visibleFields.includes(field))
        : metadata,
      projects: projectNames,
      projectsLoaded: projects.data !== undefined,
      now,
    }),
    [view, metadata, visibleFields, projectNames, projects.data, now],
  );
  const metadataLabels = {
    branch: t("Branch"),
    link: t("Link"),
    project: t("Project"),
    host: t("Host"),
    updated: t("Updated time"),
  };
  const queries = useQueryClient();
  const transfer = useMutation({
    mutationFn: ({
      thread,
      projectId,
    }: {
      thread: Schema<"ThreadSummary">;
      projectId: string | null;
    }) =>
      result(
        transport.client.PATCH("/api/threads/{thread_id}/configuration", {
          params: { path: { thread_id: thread.thread_id } },
          body: {
            expected_version: thread.configuration.version,
            patch: projectId
              ? { project_id: projectId, working_directory_mode: "project" }
              : { project_id: null },
          },
        }),
      ),
    onSuccess: (updated) => {
      applyThreadMutation(queries, updated);
      setExpanded(updated.configuration.project_id ?? "@projectless", true);
    },
    onSettled: (_data, _error, { thread }) => {
      refreshThread(queries, thread.thread_id, "configuration");
      refreshActivity(queries, transport, thread.thread_id);
      void refreshThreadLists(queries);
    },
  });
  const drag = useNavigationDrag({
    expand: (id) => setExpanded(id, true),
    drop: (source, target) => {
      if (source.kind === "project") {
        order.place(source.id, target.id, target.edge === "after");
      } else if (target.edge === "inside") {
        if (!transfer.isPending)
          transfer.mutate({
            thread: source.thread,
            projectId: target.group === "@projectless" ? null : target.group,
          });
      } else
        chatOrder.place(
          target.group,
          target.peers,
          source.id,
          target.id,
          target.edge === "after",
        );
    },
  });
  const moveThread = (
    thread: Schema<"ThreadSummary">,
    element: HTMLElement,
    delta: number,
  ) => {
    const group = element.closest<HTMLElement>("[data-nav-group]");
    const bucket =
      element.closest<HTMLElement>("[data-nav-bucket]")?.dataset.navBucket;
    if (!group) return;
    const ids = Array.from(
      group.querySelectorAll<HTMLElement>("[data-nav-thread]"),
    )
      .filter(
        (node) =>
          !node.closest("[hidden]") &&
          node.closest<HTMLElement>("[data-nav-bucket]")?.dataset.navBucket ===
            bucket,
      )
      .map((node) => node.dataset.navThread!);
    const target = ids[ids.indexOf(thread.thread_id) + delta];
    if (target)
      chatOrder.place(
        group.dataset.navGroup!,
        ids,
        thread.thread_id,
        target,
        delta > 0,
      );
  };
  const groups: Group[] = order.ids.map((id) => {
    const project = projects.data!.find((item) => item.project_id === id)!;
    return { id, projectId: id, name: project.name, roots: project.roots };
  });
  groups.push({
    id: "@projectless",
    scope: "projectless",
    name: t("Without a project"),
  });
  groups.push({
    id: "@unavailable",
    scope: "unavailable",
    name: t("Unavailable projects"),
  });
  const selectedInPinned =
    !!selected &&
    (pinnedIds.has(selected.thread_id) ||
      Boolean(selected.pinned && !selected.archived) ||
      selectedOwnerIsPinned ||
      (!!selected.coordinator_thread_id &&
        pinnedIds.has(selected.coordinator_thread_id)));
  const activeGroup =
    selected && projects.data && !selectedOwnerPending && !selectedInPinned
      ? selected.configuration.project_id == null
        ? "@projectless"
        : projects.data?.some(
              (project) =>
                project.project_id === selected.configuration.project_id,
            )
          ? selected.configuration.project_id
          : "@unavailable"
      : undefined;
  useEffect(() => {
    if (activeGroup) setExpanded(activeGroup, true);
    // Opening a different Thread reveals its group, but refreshes do not undo a manual collapse.
  }, [selectedId, activeGroup, setExpanded]);
  return (
    <NavigationDisplay.Provider value={display}>
      <NavigationDragContext.Provider
        value={{
          begin: (event, source) => {
            if (!transfer.isPending) drag.begin(event, source);
          },
          moving:
            drag.source?.id ??
            (transfer.isPending
              ? transfer.variables?.thread.thread_id
              : undefined),
          moveThread,
        }}
      >
        <div
          className={styles.navigation}
          data-sidebar-read-scope
          tabIndex={-1}
        >
          <nav aria-label={t("Chat shortcuts")} className={styles.shortcuts}>
            <NavLink
              to="/new"
              end
              className={styles.newConversationLink}
              {...shortcutAttributes(t("New"), newChatShortcut)}
            >
              <Plus size={18} aria-hidden="true" />
              <span>{t("New")}</span>
            </NavLink>
            <ChatSearch
              onOpen={() => {
                order.cancel();
                drag.cancel();
              }}
            />
            <InboxNavigation />
            <DraftsNavigation />
            <BotNavigation />
            <AppSidebarItems />
          </nav>
          <SidebarReadNotice
            active={active}
            message={t(
              "Some sidebar items couldn't be refreshed. Existing items are kept.",
            )}
            {...refreshFailures}
          />
          {!showPinnedSection && (
            <SidebarListNotice
              active={active}
              list={pinnedList}
              initialMessage={t("Couldn't load pinned chats.")}
            />
          )}
          {showPinnedSection && (
            <NavigationDragContext.Provider value={null}>
              <section
                aria-label={t("Pinned")}
                className={styles.pinnedSection}
              >
                <div className={styles.navigationHeading}>
                  <span>{t("Pinned")}</span>
                </div>
                <div className={`${styles.pinnedList} a13n-scrollbar`}>
                  {pinnedRows.map((row) => {
                    const projectId = row.thread.configuration.project_id;
                    const projectName =
                      projectId == null
                        ? t("Without a project")
                        : (projectNames.get(projectId) ??
                          t("Unavailable projects"));
                    return row.thread.role === "coordinator" ? (
                      <CoordinatorEntry
                        key={row.thread.thread_id}
                        row={row}
                        activeWorkerCount={
                          pinnedObservations.activeWorkerCounts.get(
                            row.thread.thread_id,
                          ) ?? 0
                        }
                        hasObservedWorker={pinnedObservations.ownersWithObservedWorkers.has(
                          row.thread.thread_id,
                        )}
                        enabled={active}
                        disclosed={pinnedDisclosed.has(row.thread.thread_id)}
                        onDisclosureChange={setPinnedDisclosedGroup}
                        selected={selected}
                        selectedUpdatedAt={selectedDetail.dataUpdatedAt}
                        newDrafts={newDrafts.filter(
                          (draft) =>
                            draft.coordinator_thread_id ===
                            row.thread.thread_id,
                        )}
                        pinnedSection
                        projectName={projectName}
                      />
                    ) : (
                      <ThreadRow
                        key={row.thread.thread_id}
                        row={row}
                        pinnedSection
                        projectName={projectName}
                      />
                    );
                  })}
                  <SidebarListNotice
                    active={active}
                    list={pinnedList}
                    initialMessage={t("Couldn't load pinned chats.")}
                  />
                  {pinnedPagination.hasMore && (
                    <Button
                      variant="ghost"
                      size="xs"
                      className={styles.showMore}
                      loading={pinnedList.isFetchingNextPage}
                      disabled={pinnedList.isFetching}
                      onClick={() => void pinnedPagination.loadMore()}
                      aria-label={t("Show more pinned chats")}
                    >
                      {t("Show more")}
                    </Button>
                  )}
                </div>
              </section>
            </NavigationDragContext.Provider>
          )}
          <div className={styles.navigationHeading}>
            <span>
              {view === "projects"
                ? t("Projects")
                : view === "status"
                  ? t("Status")
                  : t("Recent")}
            </span>
            <div className={styles.navigationHeadingActions}>
              <Menu>
                <MenuTrigger
                  render={<Button variant="ghost" size="icon-sm" />}
                  aria-label={t("Conversation display")}
                  title={t("Conversation display")}
                >
                  <DotsThree />
                </MenuTrigger>
                <MenuPopup align="end" className={styles.navigationViewMenu}>
                  <MenuGroup>
                    <MenuGroupLabel>{t("Group by")}</MenuGroupLabel>
                    <MenuRadioGroup
                      value={view}
                      onValueChange={changeView}
                      aria-label={t("Group by")}
                    >
                      <MenuRadioItem value="projects" closeOnClick>
                        {t("Project")}
                      </MenuRadioItem>
                      <MenuRadioItem value="status" closeOnClick>
                        {t("Status")}
                      </MenuRadioItem>
                      <MenuRadioItem value="recent" closeOnClick>
                        {t("None")}
                      </MenuRadioItem>
                    </MenuRadioGroup>
                  </MenuGroup>
                  <MenuSeparator />
                  <MenuGroup>
                    <MenuGroupLabel>{t("Show")}</MenuGroupLabel>
                    {visibleFields.map((field) => {
                      const Icon = metadataIcons[field];
                      return (
                        <MenuCheckboxItem
                          key={field}
                          checked={metadata.includes(field)}
                          closeOnClick={false}
                          onCheckedChange={(checked) =>
                            changeMetadata(field, checked)
                          }
                        >
                          <span className={styles.metadataMenuItem}>
                            <Icon aria-hidden="true" />
                            <span>{metadataLabels[field]}</span>
                          </span>
                        </MenuCheckboxItem>
                      );
                    })}
                  </MenuGroup>
                </MenuPopup>
              </Menu>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={
                  view !== "projects" ? t("New chat") : t("Add project")
                }
                title={view !== "projects" ? t("New chat") : t("Add project")}
                onClick={() =>
                  view !== "projects"
                    ? navigate(newConversationPath())
                    : setAdding(true)
                }
              >
                <Plus />
              </Button>
            </div>
          </div>
          <SidebarReadNotice
            active={active && view === "projects"}
            message={t("Couldn't load projects.")}
            errors={
              projects.data === undefined && !projects.isFetching
                ? [projects.error]
                : []
            }
            retry={() => projects.refetch({ cancelRefetch: false })}
          />
          <div
            className={`${styles.threadGroups} a13n-scrollbar`}
            data-project-scroll
          >
            {view === "projects" && projects.isPending && (
              <p role="status">{t("Loading projects…")}</p>
            )}
            <div hidden={view !== "projects"}>
              {groups.map((group) => (
                <ProjectGroup
                  key={group.id}
                  group={group}
                  expanded={
                    expanded[group.id] ??
                    (activeGroup === group.id ||
                      (projects.data?.length === 0 &&
                        group.id === "@projectless"))
                  }
                  toggle={(open) => setExpanded(group.id, open)}
                  enabled={active && view === "projects"}
                  selected={activeGroup === group.id ? selected : undefined}
                  selectedUpdatedAt={selectedDetail.dataUpdatedAt}
                  create={() =>
                    navigate(newConversationPath(group.projectId ?? null))
                  }
                  order={order}
                  chatOrder={chatOrder}
                  drag={drag}
                  rename={() => setRenaming(group)}
                  pinnedIds={pinnedIds}
                  pinnedCount={pinnedByGroup.get(group.id) ?? 0}
                  newDrafts={newDrafts.filter((draft) =>
                    group.scope === "projectless"
                      ? draft.project_id == null
                      : group.scope === "unavailable"
                        ? draft.project_id != null &&
                          projects.data &&
                          !projectNames.has(draft.project_id)
                        : draft.project_id === group.projectId,
                  )}
                />
              ))}
            </div>
            {view !== "projects" && (
              <NavigationDragContext.Provider value={null}>
                <RecentNavigation
                  key={view}
                  status={view === "status"}
                  enabled={active}
                  selected={selected}
                  selectedUpdatedAt={selectedDetail.dataUpdatedAt}
                  pinnedIds={pinnedIds}
                  newDrafts={newDrafts}
                />
              </NavigationDragContext.Provider>
            )}
          </div>
          <ErrorNotice error={transfer.error} inline />
          <span className={styles.srOnly} role="status">
            {order.announcement}
          </span>
          {adding && (
            <NewProject
              close={() => setAdding(false)}
              created={(id) => setExpanded(id, true)}
            />
          )}
          {drag.overlay}
          {renaming?.projectId && (
            <RenameProject
              projectId={renaming.projectId}
              name={renaming.name}
              close={() => setRenaming(null)}
            />
          )}
        </div>
      </NavigationDragContext.Provider>
    </NavigationDisplay.Provider>
  );
}

function ProjectGroup({
  group,
  expanded,
  toggle,
  enabled,
  selected,
  selectedUpdatedAt,
  create,
  rename,
  order,
  chatOrder,
  drag,
  pinnedIds,
  pinnedCount,
  newDrafts,
}: {
  group: Group;
  expanded: boolean;
  toggle: (open: boolean) => void;
  enabled: boolean;
  selected?: Schema<"ThreadSummary">;
  selectedUpdatedAt: number;
  create: () => void;
  rename: () => void;
  order: ReturnType<typeof useProjectOrder>;
  chatOrder: ReturnType<typeof useChatOrder>;
  drag: ReturnType<typeof useNavigationDrag>;
  pinnedIds: ReadonlySet<string>;
  pinnedCount: number;
  newDrafts: readonly Schema<"NewDraftSummary">[];
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [markingRead, setMarkingRead] = useState(false);
  const [markReadFailed, setMarkReadFailed] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [disclosed, setDisclosed] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const setDisclosedWorkerGroup = useCallback((id: string, open: boolean) => {
    setDisclosed((previous) => {
      if (previous.has(id) === open) return previous;
      const next = new Set(previous);
      if (open) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const summaryId = useId();
  const headingRef = useRef<HTMLDivElement>(null);
  const showMoreRef = useRef<HTMLButtonElement>(null);
  const projects = useProjects();
  const belongs = useCallback(
    (thread: Schema<"ThreadSummary">) => {
      if (thread.pinned) return false;
      if (
        thread.role === "worker" &&
        thread.coordinator_thread_id &&
        pinnedIds.has(thread.coordinator_thread_id)
      )
        return false;
      const project = thread.configuration.project_id;
      return group.scope === "projectless"
        ? project == null
        : group.scope === "unavailable"
          ? project != null &&
            !!projects.data &&
            !projects.data.some((item) => item.project_id === project)
          : project === group.projectId;
    },
    [group.scope, group.projectId, projects.data, pinnedIds],
  );
  const list = useThreads("", group.projectId, false, {
    scope: group.scope,
    enabled: enabled && expanded,
    limit: 5,
    sidebar: true,
    includeActive: true,
    includeStarred: true,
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
    enabled: enabled && expanded,
    belongs,
    selected,
    selectedUpdatedAt,
  });
  const { activeRows, unreadRows, recentRows, unreadCount } =
    groupProjectNavigationRows(
      observed.values(),
      anchoredOwnerIds,
      activeWorkerCounts,
      (id) => tracker?.isUnread(id) ?? false,
    );
  const arranged = (items: NavigationRow[]) => {
    const ranks = new Map(
      chatOrder
        .ids(
          group.id,
          items.map((item) => item.thread.thread_id),
        )
        .map((id, index) => [id, index]),
    );
    return [...items].sort(
      (a, b) => ranks.get(a.thread.thread_id)! - ranks.get(b.thread.thread_id)!,
    );
  };
  const rows = [
    ...arranged(activeRows),
    ...arranged(unreadRows),
    ...arranged(recentRows.filter((row) => row.thread.starred)),
    ...arranged(recentRows.filter((row) => !row.thread.starred)),
  ];
  const isVisible = projectRowVisibility(
    activeRows.length + unreadRows.length,
    selected,
    showAll,
  );
  const draftOwners = useThreadOwners(
    newDrafts.flatMap((draft) =>
      draft.coordinator_thread_id ? [draft.coordinator_thread_id] : [],
    ),
    enabled && expanded,
  );
  const coordinatorIds = new Set(
    [...rows.map((row) => row.thread), ...(draftOwners.data ?? [])].flatMap(
      (thread) =>
        thread.role === "coordinator" && !thread.archived && belongs(thread)
          ? [thread.thread_id]
          : [],
    ),
  );
  const topDrafts = newDrafts.filter(
    ({ coordinator_thread_id: owner }) =>
      !owner ||
      (!!draftOwners.data &&
        !coordinatorIds.has(owner) &&
        !pinnedIds.has(owner)),
  );
  const activeSet = new Set(activeRows);
  const unreadSet = new Set(unreadRows);
  const hasHiddenRows = rows.some((row, index) => !isVisible(row, index));
  const pagination = navigationPagination(list, rows);
  const showMore = () => {
    setShowAll(true);
    if (!hasHiddenRows) void pagination.loadMore();
  };
  const markAllRead = async () => {
    if (!tracker || markingRead) return;
    // Capture the displayed group's versions before storage writes can yield.
    const unread = [...observed.values()]
      .filter(({ thread }) => !thread.archived && thread.role !== "worker")
      .map(({ thread }) => thread);
    setMarkingRead(true);
    setMarkReadFailed(false);
    try {
      setMarkReadFailed(!(await tracker.acknowledgeAll(unread)));
    } finally {
      setMarkingRead(false);
    }
  };
  return (
    <section
      data-project-key={group.projectId}
      data-nav-group={group.id}
      data-nav-source={drag.source?.id === group.id || undefined}
      aria-label={group.name}
      className={`${styles.projectGroup} ${order.moving === group.id ? styles.movingProject : ""}`}
    >
      <div ref={headingRef} className={styles.groupHeading} data-nav-heading>
        <Tooltip disabled={!!drag.source}>
          <TooltipTrigger
            disabled={!group.projectId}
            aria-describedby={group.projectId ? summaryId : undefined}
            className={styles.groupToggle}
            aria-expanded={expanded}
            onClick={() => toggle(!expanded)}
            {...(group.projectId ? order.handle(group.id) : {})}
            onPointerDown={
              group.projectId
                ? (event) =>
                    drag.begin(event, {
                      kind: "project",
                      id: group.id,
                      label: group.name,
                    })
                : undefined
            }
            aria-keyshortcuts={group.projectId ? "Alt+Space" : undefined}
            aria-description={
              group.projectId
                ? t("Drag to reorder, or press Alt+Space and use arrow keys.")
                : undefined
            }
            data-reordering={order.moving === group.id || undefined}
          >
            <span className={styles.projectIndicator} aria-hidden="true">
              <Folder className={styles.projectIcon} />
              <CaretRight
                className={`${styles.groupChevron} ${expanded ? styles.expandedChevron : ""}`}
              />
            </span>
            <span>{group.name}</span>
            {unreadCount > 0 && (
              <small
                className={styles.resultCount}
                aria-label={t("Chats with new results count", {
                  count: unreadCount,
                })}
                title={t("Chats with new results")}
              >
                {t("{{count, number}}", { count: unreadCount })}
              </small>
            )}
          </TooltipTrigger>
          {group.projectId && (
            <TooltipPopup
              id={summaryId}
              role="tooltip"
              className={styles.projectPreview}
              anchor={headingRef}
              side="right"
              align="start"
              sideOffset={12}
            >
              <div className={styles.projectSummary}>
                <strong>
                  <Folder size={18} />
                  {group.name}
                </strong>
                {list.data && (
                  <p>
                    <ChatCircle size={16} />
                    {t("Chat count", {
                      count: list.data.pages[0].total + pinnedCount,
                    })}
                  </p>
                )}
                {(activeRows.length > 0 || unreadCount > 0) && (
                  <p className={styles.projectSummaryActivity}>
                    {[
                      activeRows.length > 0 &&
                        t("{{count, number}} active", {
                          count: activeRows.length,
                        }),
                      unreadCount > 0 &&
                        t("{{count, number}} with new results", {
                          count: unreadCount,
                        }),
                    ]
                      .filter(Boolean)
                      .join(" - ")}
                  </p>
                )}
                {!!group.roots?.length && (
                  <div className={styles.projectPaths}>
                    {group.roots.map((root) => (
                      <p key={root}>
                        <Folder size={16} />
                        <span>{root}</span>
                      </p>
                    ))}
                  </div>
                )}
              </div>
            </TooltipPopup>
          )}
        </Tooltip>
        <div className={styles.groupActions}>
          {expanded && list.isFetching && !!list.data && (
            <span
              role="status"
              className={styles.srOnly}
              aria-label={t("Updating chats in {{name}}", { name: group.name })}
            >
              {t("Updating…")}
            </span>
          )}
          {(group.scope !== "unavailable" || unreadCount > 0) && (
            <Menu>
              <MenuTrigger
                render={<Button variant="ghost" size="icon-sm" />}
                aria-label={t("Actions for {{name}}", { name: group.name })}
              >
                <DotsThree />
              </MenuTrigger>
              <MenuPopup align="start" side="right">
                <MenuItem
                  onClick={() =>
                    navigate(
                      group.projectId
                        ? `/usage?project_id=${encodeURIComponent(group.projectId)}`
                        : "/usage?projectless=true",
                    )
                  }
                >
                  <ChartBar />
                  {t("Usage")}
                </MenuItem>
                {unreadCount > 0 && (
                  <MenuItem
                    aria-label={t("Mark all results read in {{name}}", {
                      name: group.name,
                    })}
                    disabled={markingRead}
                    onClick={() => void markAllRead()}
                  >
                    <Check />
                    {t("Mark all read")}
                  </MenuItem>
                )}
                {group.projectId && (
                  <>
                    <MenuItem onClick={() => setSharing(true)}>
                      <ShareNetwork />
                      {t("Share")}
                    </MenuItem>
                    <MenuItem onClick={rename}>
                      <PencilSimpleIcon />
                      {t("Rename")}
                    </MenuItem>
                    <MenuItem
                      onClick={() =>
                        navigate(
                          `/projects/${encodeURIComponent(group.projectId!)}`,
                        )
                      }
                    >
                      <Gear />
                      {t("Settings")}
                    </MenuItem>
                    <MenuItem
                      disabled={order.ids.indexOf(group.id) === 0}
                      onClick={() => order.moveBy(group.id, -1)}
                    >
                      <ArrowUp />
                      {t("Move up")}
                    </MenuItem>
                    <MenuItem
                      disabled={
                        order.ids.indexOf(group.id) === order.ids.length - 1
                      }
                      onClick={() => order.moveBy(group.id, 1)}
                    >
                      <ArrowDown />
                      {t("Move down")}
                    </MenuItem>
                    <MenuItem onClick={order.reset}>
                      <ArrowCounterClockwise />
                      {t("Reset order")}
                    </MenuItem>
                  </>
                )}
                {group.scope !== "unavailable" && (
                  <MenuItem onClick={() => chatOrder.reset(group.id)}>
                    <ArrowCounterClockwise />
                    {t("Reset chat order")}
                  </MenuItem>
                )}
              </MenuPopup>
            </Menu>
          )}
          {group.scope !== "unavailable" && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={t("New chat in {{name}}", { name: group.name })}
              onClick={create}
            >
              <Plus />
            </Button>
          )}
        </div>
      </div>
      {markReadFailed && unreadCount > 0 && (
        <ErrorNotice
          inline
          error={t("Some chats couldn't be marked as read.")}
          retry={() => void markAllRead()}
        />
      )}
      {group.projectId && (
        <SharePanel
          open={sharing}
          onClose={() => setSharing(false)}
          projectId={group.projectId}
        />
      )}
      <div hidden={!expanded} className={styles.groupThreads}>
        {enabled && expanded && <DraftNavigationRows drafts={topDrafts} />}
        <div>
          {enabled &&
            expanded &&
            rows.map(
              (row, index) =>
                isVisible(row, index) && (
                  <div
                    key={row.thread.thread_id}
                    data-nav-bucket={
                      activeSet.has(row)
                        ? "active"
                        : unreadSet.has(row)
                          ? "unread"
                          : row.thread.starred
                            ? "starred"
                            : "recent"
                    }
                  >
                    {row.thread.role === "coordinator" ? (
                      <CoordinatorEntry
                        row={row}
                        newDrafts={newDrafts.filter(
                          (draft) =>
                            !row.thread.archived &&
                            draft.coordinator_thread_id ===
                              row.thread.thread_id,
                        )}
                        activeWorkerCount={
                          activeWorkerCounts.get(row.thread.thread_id) ?? 0
                        }
                        hasObservedWorker={ownersWithObservedWorkers.has(
                          row.thread.thread_id,
                        )}
                        enabled
                        disclosed={disclosed.has(row.thread.thread_id)}
                        onDisclosureChange={setDisclosedWorkerGroup}
                        selected={selected}
                        selectedUpdatedAt={selectedUpdatedAt}
                      />
                    ) : (
                      <ThreadRow row={row} />
                    )}
                  </div>
                ),
            )}
          {expanded && !rows.length && !list.data && list.isPending && (
            <div
              role="status"
              aria-label={t("Loading chats")}
              aria-busy="true"
              className={styles.initialLoading}
            >
              <span>{t("Loading chats…")}</span>
            </div>
          )}
          {list.data &&
            !list.isPreviousData &&
            !rows.length &&
            !topDrafts.length && (
              <small className={styles.emptyGroup}>
                {pinnedCount > 0
                  ? t("All chats are pinned")
                  : t("No chats yet")}
              </small>
            )}
          <SidebarListNotice
            active={enabled && expanded}
            list={list}
            initialMessage={t("Couldn't load chats.")}
          />
          {(hasHiddenRows || pagination.hasMore) && (
            <Button
              variant="ghost"
              size="xs"
              className={styles.showMore}
              loading={list.isFetchingNextPage}
              disabled={!hasHiddenRows && list.isFetching}
              ref={showMoreRef}
              onClick={showMore}
              aria-label={t("Show more chats in {{name}}", {
                name: group.name,
              })}
              title={t("Show more chats in {{name}}", { name: group.name })}
            >
              {t("Show more")}
            </Button>
          )}
          {showAll && recentRows.length > 5 && (
            <Button
              variant="ghost"
              size="xs"
              className={styles.showMore}
              onClick={() => {
                setShowAll(false);
                requestAnimationFrame(() => showMoreRef.current?.focus());
              }}
              aria-label={t("Show fewer chats in {{name}}", {
                name: group.name,
              })}
            >
              {t("Show less")}
            </Button>
          )}
        </div>
      </div>
    </section>
  );
}

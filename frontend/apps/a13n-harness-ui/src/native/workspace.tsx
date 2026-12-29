import { settingsRouteTitles } from "../configuration/routes";
import {
  OpenSideQuestion,
  SidePane,
  sideParentStatus,
  useSideWorkspace,
} from "../conversations/side";
import { useMcpInputRequests } from "../conversations/mcp-inputs";
import { ChatCircleDots } from "@phosphor-icons/react";
import { appText, type AppTabTarget } from "../app-plugins/contract";
import {
  RegisterNativeAppActions,
  ReportNativeAppTab,
  type NativeAppActions,
} from "../app-plugins/host-scope";
import { HostIcon } from "../app-plugins/icons";
import { useAppRegistry } from "../app-plugins/registry";
import { AppSlotIcon } from "../app-plugins/slot-icon";
import { AppWorkbenchPanel } from "../app-plugins/workbench-tab";
import { canShareThread, ShareButton } from "../sharing";
import { BackgroundScope } from "../conversations/background-context";
import {
  BackgroundCard,
  BackgroundToggle,
  SubagentGlyph,
} from "../conversations/background-card";
import { BackgroundPanel } from "../conversations/background-panel";
import {
  SECTION_LABELS,
  sectionTarget,
  targetSection,
} from "../conversations/background-work";
import { useTranslation } from "../i18n";
import { BotActions, BOT_THREAD_ID, useBot } from "../bot";
import { BotWorkNotes } from "../bot-notes";
import { ViewLink } from "./view-link";
import {
  useContext,
  useId,
  useCallback,
  useEffect,
  useRef,
  useState,
  useReducer,
  type ReactNode,
} from "react";
import { flushSync } from "react-dom";
import { Link, matchPath, useLocation, useNavigate } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import {
  Button,
  ContextMenu,
  ContextMenuTrigger,
  Menu,
  MenuItem,
  MenuPopup,
  MenuSeparator,
  MenuTrigger,
  useMediaQuery,
} from "a13n-ui";
import {
  Copy,
  DotsThree,
  Folder,
  FolderOpen,
  FileText,
  Plus,
  Globe,
  GitBranch,
  GitDiff,
  ListBullets,
  LinkSimple,
  X,
  ArrowClockwise,
  TerminalWindow,
  ArrowLeft,
  CaretRight,
  CaretDown,
  Check,
  SidebarSimple,
  PencilSimple,
  SlidersHorizontal,
  ShareNetwork,
  ChatCircle,
  ListChecks,
  Notebook,
  CirclesThree,
  Wrench,
} from "@phosphor-icons/react";
import { ApiError, result, type Schema } from "../transport/client";
import { copyText } from "../platform";
import { useProjects, useStatus, useTransport } from "../transport/context";
import { ErrorNotice } from "../shell/ui";
import { isUnavailableChat } from "../conversations/conversation-unavailable";
import {
  FileBuffers,
  basename,
  breadcrumbs,
  parentPath,
  withinRoot,
} from "./buffer";
import { Files } from "./files";
import { EnvironmentMonitor } from "./environment-monitor";
import { FileView } from "./file-view";
import { Changes, type DiffSelection } from "./changes";
import { DiffView } from "./diff-stream";
import styles from "./native.module.css";
import { TerminalPanel, type TerminalRequest } from "./terminal";
import { terminalShortcut } from "./terminal-shortcuts";
import { BrowserPanel } from "../browser/panel";
import { BrowserActivity } from "../browser/activity";
import { DeviceBrowserChip } from "../browser/device-browser-chip";
import {
  HOST_BROWSER,
  selectedBrowsers,
} from "../configuration/environment-selection";
import { usePanelSize } from "./panel-size";
import { panelResize } from "./panel-resize";
import { workspaceDocumentTitle } from "./workspace-title";
import { useAppSkin } from "../app-plugins/skins";
import {
  emptyTabs,
  defaultLocalWorkspace,
  terminalDirectory,
  reanchorWorkspaceTabs,
  workspaceTabs,
  appTabSearch,
  readAppTab,
  type WorkspaceTabs,
  type WorkspaceTab,
  type FileListPosition,
  type TabContent,
} from "./workspace-tabs";
import { ReturnToChat } from "./capture";
import { useThread } from "../conversations/queries";
import { newConversationPath } from "../conversations/new-conversation";
import { useNewDraftDetail } from "../conversations/new-draft-session";
import { ComposerDrafts } from "../conversations/composer";
import { conversationTitle } from "../conversations/local-input";
import { AttachedSchedules } from "../schedules/actions";
import { ScheduleEditor } from "../schedules/editor";
import { fireTime } from "../schedules/format";
import { scheduleHref, useOccurrence } from "../schedules/queries";
import scheduleStyles from "../schedules/schedules.module.css";
import {
  nativeLink,
  pageLink,
  type HostChangesLink,
  type WorkbenchPanelLink,
} from "../shell/page-links";
import { OpenHostFile } from "../conversations/tool-call";
import { OpenHostChanges, OpenWorkbenchPanel } from "./workspace-links";
import { useDebug } from "../shell/debug";
import { CoordinatorMark } from "../conversations/coordinator-icon";
import { readPreference, writePreference } from "../shell/preferences";
import {
  ignoreShortcut,
  isNativeInputTarget,
  matchesShortcut,
  shortcutAttributes,
  useWorkbenchKeydown,
  useWorkbenchShortcut,
} from "../shell/workbench-shortcuts";

const PAGE_TITLES: Record<string, string> = {
  "/": "New chat",
  "/new": "New chat",
  "/memory": "Memory",
  "/inbox": "Inbox",
  "/schedules": "Schedules",
  "/computer": "Computer",
  "/drafts": "Drafts",
  "/usage": "Usage",
  "/archived": "Archived chats",
  "/setup": "Set up Harness",
  "/projects": "Projects",
  ...settingsRouteTitles,
};

export function NativeWorkspace({
  children,
  onFocus,
  unauthorized,
  navigation,
  titlebarDrag = false,
  profile,
}: {
  children: ReactNode;
  navigation?: ReactNode;
  titlebarDrag?: boolean;
  profile?: ReactNode;
  onFocus: (target: Schema<"PageTarget"> | null) => void;
  unauthorized: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { apps } = useAppRegistry();
  const registerAppActions = useContext(RegisterNativeAppActions);
  const reportAppTab = useContext(ReportNativeAppTab);
  const { client } = useTransport();
  const projects = useProjects();
  const status = useStatus();
  const newChatShortcut = useWorkbenchShortcut("new_chat");
  const terminalBinding = useWorkbenchShortcut("terminal");
  const supportingPanelShortcut = useWorkbenchShortcut(
    "toggle_supporting_panel",
  );
  const filesShortcut = useWorkbenchShortcut("open_files");
  const changesShortcut = useWorkbenchShortcut("open_changes");
  const queries = useQueryClient();
  const buffers = useContext(FileBuffers);
  const location = useLocation();
  const navigate = useNavigate();
  const debug = useDebug();
  const botMode = location.pathname === "/bot";
  const bot = useBot(botMode);
  const conversationId = matchPath("/threads/:threadId", location.pathname)
    ?.params.threadId;
  const scheduled = matchPath(
    "/schedules/:scheduleId/runs/:occurrenceId",
    location.pathname,
  )?.params;
  const scheduledRun = useOccurrence(
    scheduled?.scheduleId ?? "",
    scheduled?.occurrenceId ?? "",
  ).data;
  const threadId = botMode
    ? BOT_THREAD_ID
    : (conversationId ?? scheduledRun?.thread_id ?? undefined);
  const [attachTo, setAttachTo] = useState<string>();
  const thread = useThread(
    botMode && !bot.data?.thread ? "" : (threadId ?? ""),
  );
  const browsers = selectedBrowsers(thread.data?.thread.configuration ?? {});
  const [browserNoticeHost, setBrowserNoticeHost] =
    useState<HTMLDivElement | null>(null);
  const hostBrowserBound = browsers.includes(HOST_BROWSER);
  const hostBrowserAvailable =
    hostBrowserBound && status.data?.features?.browser;
  const scheduleTarget =
    !!thread.data?.thread &&
    !scheduled &&
    !thread.data.thread.archived &&
    !thread.data.thread.schedule_id &&
    !thread.data.thread.memory_scope &&
    !thread.data.thread.app_id &&
    !thread.data.thread.parent_thread_id &&
    thread.data.thread.role !== "worker" &&
    !["live", "memory", "app"].includes(
      thread.data.thread.configuration.agent_source.kind,
    );
  const sideChat = useSideWorkspace(conversationId);
  const sideParent = thread.data?.thread;
  const sideAllowed =
    !!conversationId &&
    conversationId !== BOT_THREAD_ID &&
    !!sideParent &&
    !sideParent.app_id &&
    !sideParent.archived &&
    !sideParent.memory_scope &&
    !sideParent.parent_thread_id &&
    !sideParent.schedule_id &&
    (sideParent.configuration.agent_source.kind === "agent" ||
      sideParent.configuration.agent_source.kind === "acp_agent");
  const sideVisible = !!sideChat.side;
  const sideInputs = useMcpInputRequests(conversationId ?? "", sideVisible);
  const composers = useContext(ComposerDrafts);
  const newDraftId = matchPath("/drafts/:draftId", location.pathname)?.params
    .draftId;
  const newDraft = useNewDraftDetail(newDraftId);
  const isNew =
    location.pathname === "/" || !!matchPath("/new", location.pathname);
  const memoryMode =
    location.pathname === "/memory" || !!thread.data?.thread.memory_scope;
  const appPage = matchPath("/apps/:appId/:pageId/*", location.pathname);
  const appLink = readAppTab(location.search);
  const appTabs = apps.flatMap((app) =>
    (app.contribution.workbenchTabs ?? []).map((view) => ({ app, view })),
  );
  const workspaceRoute =
    !memoryMode && (!!threadId || isNew || !!newDraftId || !!appPage);
  const hasWorkspaceContext = workspaceRoute || (!memoryMode && !!appLink);
  const [appNativePage, setAppNativePage] = useState<string>();
  const isWorkspace =
    hasWorkspaceContext || appNativePage === location.pathname;
  const projectLoading =
    projects.isPending ||
    (botMode ? bot.isPending : !!threadId && thread.isPending);
  const resolvedProject = projects.data?.find(
    (item) =>
      item.project_id ===
      (newDraftId
        ? newDraft.data?.defaults?.project_id
        : isNew
          ? new URLSearchParams(location.search).get("project")
          : thread.data?.thread.configuration?.project_id),
  );
  // Settings hides native views without replacing their current Project context.
  const retainedProject = useRef<Schema<"ProjectSummary"> | undefined>(
    undefined,
  );
  if (hasWorkspaceContext && !projectLoading)
    retainedProject.current = resolvedProject;
  const project = hasWorkspaceContext
    ? resolvedProject
    : retainedProject.current;
  const projectId = project?.project_id;
  const retainedRoots = useRef<string[]>([]);
  const selectedRoots = threadId
    ? (thread.data?.thread.configuration.local_roots ?? [])
    : (resolvedProject?.roots ?? []);
  if (hasWorkspaceContext && !projectLoading)
    retainedRoots.current = selectedRoots;
  const localRoots = hasWorkspaceContext
    ? selectedRoots
    : retainedRoots.current;
  const selectedDefault = threadId
    ? thread.data?.thread.configuration.default_environment
    : resolvedProject?.defaults?.default_environment;
  const selectedBindings = threadId
    ? thread.data?.thread.configuration.environment_bindings
    : resolvedProject?.defaults?.environment_bindings;
  const preferredRoot = defaultLocalWorkspace(
    localRoots,
    selectedDefault,
    selectedBindings?.map((item) => item.alias),
  );
  const retainedDefaultRoot = useRef(preferredRoot);
  if (hasWorkspaceContext && !projectLoading)
    retainedDefaultRoot.current = preferredRoot;
  const projectRoot = hasWorkspaceContext
    ? preferredRoot
    : retainedDefaultRoot.current;
  const [backgroundAvailable, setBackgroundAvailable] = useState(false);
  const hasSupportingViews =
    appTabs.length > 0 ||
    !!appLink ||
    backgroundAvailable ||
    botMode ||
    !!(
      status.data?.features?.host_files ||
      status.data?.features?.host_git ||
      hostBrowserAvailable ||
      status.data?.features?.host_terminal
    );
  const [tabLayout, setTabLayout] = useState(
    () => readPreference("native-layout", "sidebar") === "tabs",
  );
  const [nativeActive, setNativeActive] = useState(false);
  const panelKey = `native-panel.${threadId ?? "new"}`;
  const [panelStates, setPanelStates] = useState<Record<string, boolean>>({});
  const sidebarCollapsed =
    panelStates[panelKey] ?? readPreference(panelKey, "closed") === "closed";
  const setSidebarCollapsed = (collapsed: boolean) => {
    setPanelStates((previous) => ({ ...previous, [panelKey]: collapsed }));
    writePreference(panelKey, collapsed ? "closed" : "open");
  };
  const narrow = useMediaQuery("(max-width: 999px)");
  // Phones cannot fit Chat beside a supporting view, so they always show one.
  const compact = useMediaQuery("(max-width: 700px)");
  const [narrowSidebar, setNarrowSidebar] = useState(false);
  const showOneView = tabLayout || compact || (narrow && !narrowSidebar);
  const singleView =
    !sideVisible && hasSupportingViews && !sidebarCollapsed && showOneView;
  const supportingExpanded =
    !sideVisible &&
    hasSupportingViews &&
    !sidebarCollapsed &&
    (!singleView || nativeActive);
  const layoutTransition = useRef<ViewTransition | null>(null);
  const layoutRevision = useRef(0);
  const animateLayout = (
    change: () => void,
    motion?: "panel-close" | "panel-open",
  ) => {
    const revision = ++layoutRevision.current;
    layoutTransition.current?.skipTransition();
    if (
      !document.startViewTransition ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      change();
      return;
    }
    const transition = document.startViewTransition(() => {
      if (layoutRevision.current === revision) flushSync(change);
    });
    if (motion) transition.types?.add(motion);
    layoutTransition.current = transition;
    // Skipping snapshots does not cancel an older transition's update callback.
    void transition.ready.catch(() => {});
  };
  const toggleSupportingPanel = () => {
    animateLayout(
      () => {
        setTabLayout(false);
        setNarrowSidebar(narrow);
        setSidebarCollapsed(supportingExpanded);
        if (supportingExpanded) focusCenter();
        else {
          applyTab(activeTab);
          setNativeActive(true);
          requestAnimationFrame(() => paneElement.current?.focus());
        }
      },
      supportingExpanded ? "panel-close" : "panel-open",
    );
  };
  const workspaceId = useId();
  useEffect(() => {
    writePreference("native-layout", tabLayout ? "tabs" : "sidebar");
  }, [tabLayout]);
  const [width, setWidth] = usePanelSize("a13n.native.width", 44, 0, 100);
  const resizeStart = useRef<{
    pointerId: number;
    x: number;
    width: number;
    available: number;
    kind: ReturnType<typeof panelResize>["kind"];
  } | null>(null);
  const [resizing, setResizing] = useState(false);
  const [fileJump, setFileJump] = useState<{ line: number }>();
  const [fileAnchorJump, setFileAnchorJump] = useState<{ anchor: string }>();
  const [terminalRequest, setTerminalRequest] = useState<TerminalRequest>();
  const [view, setView] = useState<"page" | "file" | "diff">("page");
  const [focusedArea, setFocusedArea] = useState<
    "page" | "native" | "explorer" | "terminal"
  >("page");
  const [terminalId, setTerminalId] = useState("");
  const [activeTerminalId, setActiveTerminalId] = useState("");
  const [terminalOpened, setTerminalOpened] = useState(false);
  const pageElement = useRef<HTMLDivElement>(null);
  const paneElement = useRef<HTMLElement>(null);
  const [fileActionsHost, setFileActionsHost] = useState<HTMLDivElement | null>(
    null,
  );
  const [fileDetailsHost, setFileDetailsHost] = useState<HTMLDivElement | null>(
    null,
  );
  const [diffActionsHost, setDiffActionsHost] = useState<HTMLDivElement | null>(
    null,
  );
  const editorElement = useRef<HTMLDivElement>(null);
  const folderTrail = useRef<HTMLElement>(null);
  const [pane, setPane] = useState<
    | "files"
    | "changes"
    | "browser"
    | "terminal"
    | "work-notes"
    | "background"
    | "app"
    | null
  >(null);
  const tabSequence = useRef(0);
  const nextTabId = () => `view-${++tabSequence.current}`;
  const [tabs, dispatchTabs] = useReducer(workspaceTabs, emptyTabs("new-0"));
  const activeTab = tabs.items.find((tab) => tab.id === tabs.active)!;
  const activeTabId = activeTab.id;
  const reportKind =
    isWorkspace && supportingExpanded && !projectLoading
      ? activeTab.kind
      : undefined;
  const reportPath =
    activeTab.kind === "file"
      ? activeTab.path
      : activeTab.kind === "changes"
        ? activeTab.selection?.path
        : undefined;
  const reportApp = activeTab.kind === "app" ? activeTab.appId : undefined;
  const reportTab = activeTab.kind === "app" ? activeTab.tabId : undefined;
  const reportInstance =
    activeTab.kind === "app" ? activeTab.instanceKey : undefined;
  useEffect(() => {
    switch (reportKind) {
      case "file":
        reportAppTab?.({ kind: reportKind, path: reportPath! });
        break;
      case "changes":
        reportAppTab?.({ kind: reportKind, path: reportPath });
        break;
      case "files":
      case "terminal":
      case "browser":
        reportAppTab?.({ kind: reportKind });
        break;
      case "app":
        reportAppTab?.({
          kind: reportKind,
          appId: reportApp!,
          tabId: reportTab!,
          instanceKey: reportInstance,
        });
        break;
      default:
        reportAppTab?.(undefined);
    }
  }, [
    reportAppTab,
    reportKind,
    reportPath,
    reportApp,
    reportTab,
    reportInstance,
  ]);
  useEffect(() => () => reportAppTab?.(undefined), [reportAppTab]);
  const setAppTabTitle = useCallback(
    (title: string) =>
      dispatchTabs({ type: "set-title", id: activeTabId, title }),
    [activeTabId],
  );
  const terminalVisible =
    isWorkspace &&
    pane === "terminal" &&
    !sidebarCollapsed &&
    (!singleView || nativeActive) &&
    !projectLoading;
  const viewTabsElement = useRef<HTMLDivElement>(null);
  const [tabsOverflow, setTabsOverflow] = useState({
    left: false,
    right: false,
  });
  useEffect(() => {
    const element = viewTabsElement.current;
    if (!element) return;
    const measure = () => {
      const left = element.scrollLeft > 1;
      const right =
        element.scrollWidth - element.clientWidth - element.scrollLeft > 1;
      setTabsOverflow((previous) =>
        previous.left === left && previous.right === right
          ? previous
          : { left, right },
      );
    };
    const observer =
      typeof ResizeObserver === "undefined"
        ? undefined
        : new ResizeObserver(measure);
    observer?.observe(element);
    for (const child of element.children) observer?.observe(child);
    element.addEventListener("scroll", measure, { passive: true });
    measure();
    return () => {
      observer?.disconnect();
      element.removeEventListener("scroll", measure);
    };
  }, [
    isWorkspace,
    singleView,
    sidebarCollapsed,
    status.data?.features?.host_files,
    status.data?.features?.host_git,
    hostBrowserAvailable,
    status.data?.features?.host_terminal,
    tabs.items,
  ]);
  useEffect(() => {
    viewTabsElement.current
      ?.querySelector<HTMLElement>(
        '[aria-selected="true"], [aria-pressed="true"]',
      )
      ?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [nativeActive, tabs.active, singleView, narrow]);
  const [directory, setDirectory] = useState("");
  const [root, setRoot] = useState("");
  const [path, setPath] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [opening, setOpening] = useState(false);
  const [selected, setSelected] = useState<DiffSelection | null>(null);
  const [lastSelected, setLastSelected] = useState<DiffSelection | null>(null);
  const [changesReturnRequest, setChangesReturnRequest] = useState(0);
  const [diffNavigation, requestDiffNavigation] = useState(0);
  const [diffChoices, setDiffChoices] = useState<DiffSelection[]>([]);
  const [explorerPane, setExplorerPane] = useState<HTMLElement | null>(null);
  const rememberExplorerPane = useCallback((node: HTMLElement | null) => {
    paneElement.current = node;
    setExplorerPane(node);
  }, []);
  const [wideChanges, setWideChanges] = useState(false);
  const layoutElement = useRef<HTMLDivElement>(null);
  const separatorElement = useRef<HTMLDivElement>(null);
  const dragWidth = useRef<number | null>(null);
  const [changesTreeOpen, setChangesTreeOpen] = useState(
    () => readPreference("changes-tree-open", "true") !== "false",
  );
  const updateChangesTreeOpen = (open: boolean) => {
    setChangesTreeOpen(open);
    writePreference("changes-tree-open", open ? "true" : "false");
  };
  useEffect(() => {
    if (!explorerPane || pane !== "changes" || !supportingExpanded) return;
    const measure = (width: number) => {
      if (width > 0) setWideChanges(width >= 720);
    };
    measure(
      explorerPane.getBoundingClientRect().width || explorerPane.clientWidth,
    );
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) measure(entry.contentRect.width);
    });
    observer.observe(explorerPane);
    return () => observer.disconnect();
  }, [explorerPane, pane, singleView, supportingExpanded]);
  const changesSplit = pane === "changes" && wideChanges;
  const changesHasSplitContent =
    changesSplit && (selected !== null || diffChoices.length > 0);
  const projectViews = useRef(
    new Map<
      string,
      {
        root: string;
        directory: string;
        path: string;
        tabs: WorkspaceTabs;
        roots: string[];
        terminalId: string;
      }
    >(),
  );
  const openingRequest = useRef<AbortController | null>(null);
  const [appliedProject, setAppliedProject] = useState<string | null>(null);
  const workspaceContext = botMode ? "bot" : `project:${projectId ?? ""}`;
  const rootsKey = JSON.stringify(localRoots);
  const appliedRoots = useRef(localRoots);
  const fileRoot =
    localRoots.includes(root) && withinRoot(directory, root)
      ? root
      : localRoots.find((folder) => withinRoot(directory, folder));
  const directoryTrail = breadcrumbs(directory).filter(
    (part) => !fileRoot || withinRoot(part, fileRoot),
  );
  const refresh = () => {
    void queries.invalidateQueries({ queryKey: ["native"] });
  };
  useEffect(() => {
    const trail = folderTrail.current;
    if (!trail) return;
    const revealCurrentFolder = () => {
      trail.scrollLeft = trail.scrollWidth;
      trail.dataset.clipped = String(trail.scrollLeft > 0);
    };
    revealCurrentFolder();
    const observer = new ResizeObserver(revealCurrentFolder);
    observer.observe(trail);
    return () => observer.disconnect();
  }, [directory, pane, view]);
  useEffect(() => {
    if (projectLoading) return;
    if (appliedProject === workspaceContext) {
      const previous = appliedRoots.current;
      if (JSON.stringify(previous) === rootsKey) return;
      appliedRoots.current = localRoots;
      if (botMode) return;
      const reconciled = reanchorWorkspaceTabs(
        tabs,
        previous,
        localRoots,
        projectRoot,
      );
      if (previous.includes(root) && !localRoots.includes(root)) {
        setRoot(projectRoot);
        setDirectory(projectRoot);
        setPath("");
      }
      if (reconciled !== tabs) {
        const selected = reconciled.items.find(
          (tab) => tab.id === reconciled.active,
        )!;
        dispatchTabs({ type: "restore", state: reconciled });
        if (selected !== activeTab) applyTab(selected);
      }
      return;
    }
    if (appliedProject) {
      projectViews.current.set(appliedProject, {
        root,
        directory,
        path,
        tabs,
        roots: appliedRoots.current,
        terminalId,
      });
      if (projectViews.current.size > 16)
        projectViews.current.delete(projectViews.current.keys().next().value!);
    }
    const saved = projectViews.current.get(workspaceContext);
    const sameRoots = saved && JSON.stringify(saved.roots) === rootsKey;
    appliedRoots.current = localRoots;
    setAppliedProject(workspaceContext);
    openingRequest.current?.abort();
    setOpening(false);
    setError(null);
    setRoot(sameRoots ? saved.root : projectRoot);
    setDirectory(sameRoots ? saved.directory : projectRoot);
    setPath(sameRoots ? saved.path : "");
    const restored = saved
      ? sameRoots || botMode
        ? saved.tabs
        : reanchorWorkspaceTabs(
            saved.tabs,
            saved.roots,
            localRoots,
            projectRoot,
          )
      : emptyTabs(nextTabId());
    dispatchTabs({ type: "restore", state: restored });
    applyTab(restored.items.find((tab) => tab.id === restored.active)!);
    setTerminalRequest(undefined);
    setTerminalId(saved?.terminalId ?? "");
  }, [workspaceContext, rootsKey, projectLoading, botMode]);
  const urlTarget = nativeLink(location.search, location.hash);
  useEffect(() => {
    setOpening(false);
    return () => openingRequest.current?.abort();
  }, [location.pathname, location.search, urlTarget.line, urlTarget.anchor]);
  const applyTab = (tab: TabContent) => {
    cancelOpening();
    setError(null);
    setFileJump(undefined);
    setFileAnchorJump(undefined);
    if (tab.kind === "new") {
      setPane(null);
      setSelected(null);
      setLastSelected(null);
      setDiffChoices([]);
      setView("page");
      setFocusedArea("explorer");
    } else if (tab.kind === "app") {
      setPane("app");
      setView("page");
      setFocusedArea("native");
    } else if (tab.kind === "background") {
      setPane("background");
      setView("page");
      setFocusedArea("native");
    } else if (tab.kind === "terminal") {
      setPane("terminal");
      setTerminalOpened(true);
      setView("page");
      setFocusedArea("terminal");
    } else if (tab.kind === "work-notes") {
      setPane("work-notes");
      setView("page");
      setFocusedArea("native");
    } else if (tab.kind === "browser") {
      setPane("browser");
      setView("page");
      setFocusedArea("native");
    } else if (tab.kind === "changes") {
      setPane("changes");
      setRoot(tab.root);
      setDirectory(tab.root);
      setSelected(tab.selection);
      if (tab.selection) requestDiffNavigation((request) => request + 1);
      setLastSelected(tab.lastSelection ?? tab.selection);
      setDiffChoices(tab.choices);
      setView(tab.selection ? "diff" : "page");
      setFocusedArea(tab.selection ? "native" : "explorer");
    } else {
      setPane("files");
      setRoot(tab.root);
      if (tab.kind === "file") {
        setPath(tab.path);
        setDirectory(parentPath(tab.path));
        setView("file");
        setFocusedArea("native");
      } else {
        setDirectory(tab.directory);
        setView("page");
        setFocusedArea("explorer");
      }
    }
  };
  const appTabRemoval = useRef<{ pathname: string; search: string } | null>(
    null,
  );
  function updateAppTabUrl(target?: AppTabTarget) {
    const search = appTabSearch(location.search, target);
    if (search === location.search) return;
    const next = { pathname: location.pathname, search, hash: location.hash };
    if (!target) appTabRemoval.current = next;
    // Replacing a supporting deep link creates a new Router key, not a new draft.
    const state = isNew
      ? {
          ...location.state,
          draftEntryKey: location.state?.draftEntryKey ?? location.key,
        }
      : location.state;
    void navigate(next, { replace: true, state });
  }
  const navigateTab = (content: TabContent) => {
    if (appLink && content.kind !== "app") updateAppTabUrl();
    dispatchTabs({ type: "navigate", content });
    applyTab(content);
  };
  const revealTab = (
    content: TabContent,
    replace = activeTab.kind === "new",
    syncUrl = true,
  ) => {
    if (syncUrl && (content.kind === "app" || appLink))
      updateAppTabUrl(content.kind === "app" ? content : undefined);
    dispatchTabs({
      type: "open",
      tab: { ...content, id: nextTabId() },
      replace,
    });
    applyTab(content);
    setNativeActive(true);
    setSidebarCollapsed(false);
  };
  const activateTab = (tab: WorkspaceTab) => {
    if (tab.kind === "app" || appLink)
      updateAppTabUrl(tab.kind === "app" ? tab : undefined);
    dispatchTabs({ type: "select", id: tab.id });
    applyTab(tab);
    setNativeActive(true);
    setSidebarCollapsed(false);
  };
  const addTab = () => {
    revealTab({ kind: "new" }, false);
  };
  const closeTab = (id: string) => {
    const action = { type: "close" as const, id, emptyId: nextTabId() };
    const next = workspaceTabs(tabs, action);
    const selected = next.items.find((item) => item.id === next.active)!;
    if (tabs.active === id)
      updateAppTabUrl(selected.kind === "app" ? selected : undefined);
    if (tabs.items.length === 1) {
      animateLayout(() => {
        dispatchTabs(action);
        applyTab(next.items[0]!);
        setSidebarCollapsed(true);
        focusCenter();
      }, "panel-close");
      return;
    }
    dispatchTabs(action);
    if (tabs.active === id) {
      applyTab(selected);
      requestAnimationFrame(() => {
        viewTabsElement.current
          ?.querySelector<HTMLElement>('[aria-selected="true"]')
          ?.focus();
      });
    }
  };
  const select = (selection: DiffSelection | null, choices = diffChoices) => {
    setSelected(selection);
    const nextLast = selection ?? lastSelected;
    if (selection) setLastSelected(selection);
    setDiffChoices(choices);
    if (activeTab.kind === "changes")
      dispatchTabs({
        type: "update",
        id: activeTab.id,
        content: {
          ...activeTab,
          selection,
          lastSelection: nextLast,
          choices,
        },
      });
  };
  useEffect(() => {
    if (pane !== "changes" || !changesSplit || selected || !diffChoices.length)
      return;
    const target =
      (lastSelected &&
        diffChoices.find(
          (item) =>
            item.repository_path === lastSelected.repository_path &&
            item.path === lastSelected.path &&
            item.comparison === lastSelected.comparison,
        )) ??
      diffChoices[0];
    if (target) {
      select(target, diffChoices);
      requestDiffNavigation((request) => request + 1);
      setView("diff");
    }
  }, [pane, changesSplit, selected, diffChoices, lastSelected]);
  const open = async (
    target: string,
    line?: number,
    listedFile = false,
    position?: FileListPosition,
    anchor?: string,
  ) => {
    setSidebarCollapsed(false);
    openingRequest.current?.abort();
    if (!pane) setPane("files");
    setNativeActive(true);
    const controller = new AbortController();
    openingRequest.current = controller;
    setOpening(!listedFile);
    setError(null);
    try {
      let isDirectory = false;
      // A deleted/moved dirty file still has recoverable private text.
      if (!listedFile && !buffers.get(target)?.dirty) {
        const entry = await result(
          client.GET("/api/host/files/metadata", {
            params: { query: { path: target } },
            signal: controller.signal,
          }),
        );
        isDirectory = entry.kind === "directory";
        if (entry.kind === "symlink") {
          try {
            await result(
              client.GET("/api/host/files", {
                params: { query: { path: target, limit: 1 } },
                signal: controller.signal,
              }),
            );
            isDirectory = true;
          } catch (failure) {
            if (!(
              failure instanceof ApiError &&
              failure.code === "host_files_type_invalid"
            ))
              throw failure;
          }
        }
        if (entry.kind === "other")
          throw new Error(
            "This isn't a regular file. Use its menu in the file list to inspect, move or delete it.",
          );
      }
      if (controller.signal.aborted) return;
      const nextRoot = root || (isDirectory ? target : parentPath(target));
      const replace = activeTab.kind === "new" || activeTab.kind === "files";
      if (isDirectory)
        revealTab(
          { kind: "files", directory: target, root: nextRoot },
          replace,
        );
      else {
        revealTab(
          { kind: "file", path: target, root: nextRoot, position },
          replace,
        );
        // A fresh request repeats the jump even when the target is unchanged.
        if (anchor !== undefined) setFileAnchorJump({ anchor });
        else if (line !== undefined) setFileJump({ line });
      }
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure);
    } finally {
      if (!controller.signal.aborted) setOpening(false);
    }
  };
  const revealChanges = ({ path, diffPath, comparison }: HostChangesLink) => {
    revealTab({
      kind: "changes",
      root: path,
      selection:
        diffPath && comparison
          ? { repository_path: path, path: diffPath, comparison }
          : null,
      choices: [],
    });
  };
  const linkedActivity = (background: WorkbenchPanelLink["background"]) =>
    background &&
    threadId &&
    !(botMode && (background === "worktrees" || background === "links"))
      ? sectionTarget(background, threadId, t)
      : null;
  const revealLinkedPanel = ({ background, terminal }: WorkbenchPanelLink) => {
    let opened = false;
    const activity = linkedActivity(background);
    if (activity) {
      setBackgroundAvailable(true);
      revealTab({ kind: "background", target: activity });
      opened = true;
    }
    if (terminal && status.data?.features?.host_terminal) {
      setTerminalId(terminal);
      revealTab({ kind: "terminal" });
      opened = true;
    }
    return opened;
  };
  useEffect(() => {
    // Project restoration must commit before a link captures its root and active tab.
    if (
      appLink ||
      !isWorkspace ||
      projectLoading ||
      appliedProject !== workspaceContext
    )
      return;
    const link = urlTarget;
    if (link.path && status.data?.features?.host_files) {
      if (link.pane === "changes") {
        revealChanges({ ...link, comparison: link.comparison ?? undefined });
      } else if (link.pane === "files") {
        setPane("files");
        void open(link.path, link.line, false, undefined, link.anchor);
      }
    }
    if (revealLinkedPanel(link)) showSupportingAfterSide();
    // Navigation never creates a session, claims control or adds model input.
    // Explicit file/Changes links override defaults; terminals remain Project-scoped.
  }, [
    isWorkspace,
    projectLoading,
    appliedProject,
    workspaceContext,
    projectRoot,
    location.pathname,
    location.search,
    // Work-only links can navigate again to the same URL without Host sharing.
    urlTarget.background ? location.key : undefined,
    urlTarget.line,
    urlTarget.anchor,
    status.data?.features?.host_files,
    status.data?.features?.host_terminal,
  ]);
  useEffect(() => {
    const removal = appTabRemoval.current;
    appTabRemoval.current = null;
    setAppNativePage((page) => (page === location.pathname ? page : undefined));
    // Clearing the App deep link while selecting another tab is not a request to focus Chat.
    if (
      removal?.pathname === location.pathname &&
      removal.search === location.search
    )
      return;
    if (
      !appLink &&
      !(urlTarget.pane && urlTarget.path) &&
      !urlTarget.terminal &&
      !(isWorkspace && linkedActivity(urlTarget.background))
    ) {
      setNativeActive(false);
      setFocusedArea("page");
    }
  }, [location.pathname, location.search]);
  const canOpenHostFile = status.data?.features?.host_files && !projectLoading;
  const canOpenInPlace = isWorkspace && canOpenHostFile;
  // Side conversations and the supporting panel occupy the same space.
  const showSupportingAfterSide = () => {
    if (sideChat.side) sideChat.hide(sideChat.side.side_id);
  };
  const openHostFile = canOpenInPlace
    ? (target: string, line?: number, anchor?: string) => {
        showSupportingAfterSide();
        void open(target, line, false, undefined, anchor);
      }
    : undefined;
  const openHostChanges = canOpenInPlace
    ? (target: HostChangesLink) => {
        showSupportingAfterSide();
        revealChanges(target);
      }
    : undefined;
  const openWorkbenchPanel = canOpenInPlace
    ? (target: WorkbenchPanelLink) => {
        const opened = revealLinkedPanel(target);
        if (opened) showSupportingAfterSide();
        return opened;
      }
    : undefined;
  const nativeTarget = (): Schema<"PageTarget"> | null =>
    pane === "files" && directory
      ? { kind: "file", path: directory }
      : pane === "changes" && root
        ? {
            kind: "changes",
            repository_root: root,
          }
        : null;
  useEffect(() => {
    onFocus(
      !isWorkspace
        ? null
        : focusedArea === "native"
          ? view === "file" && path
            ? { kind: "file", path }
            : view === "diff" && selected
              ? {
                  kind: "changes",
                  repository_root: selected.repository_path,
                  path: selected.path,
                  comparison: selected.comparison,
                }
              : nativeTarget()
          : focusedArea === "explorer"
            ? nativeTarget()
            : focusedArea === "terminal" &&
                terminalVisible &&
                activeTerminalId &&
                activeTerminalId === terminalId
              ? { kind: "terminal", terminal_id: activeTerminalId }
              : null,
    );
  }, [
    isWorkspace,
    view,
    focusedArea,
    pane,
    path,
    directory,
    root,
    selected,
    terminalVisible,
    terminalId,
    activeTerminalId,
    onFocus,
  ]);
  const focusCenter = () => {
    openingRequest.current?.abort();
    setOpening(false);
    setNativeActive(false);
    setFocusedArea("page");
    requestAnimationFrame(() => pageElement.current?.focus());
  };
  const returnToChat = () => {
    setNativeActive(false);
    setFocusedArea("page");
    requestAnimationFrame(() =>
      pageElement.current
        ?.querySelector<HTMLElement>(
          "[data-composer-host], [data-composer-editor]",
        )
        ?.focus(),
    );
  };
  const openTerminal = (cwd: string) => {
    if (!projectId) return;
    setTerminalRequest({ cwd, projectId });
    revealTab({ kind: "terminal" });
  };
  const toggleTerminal = () => {
    cancelOpening();
    if (terminalVisible) {
      setSidebarCollapsed(true);
      focusCenter();
    } else revealTab({ kind: "terminal" });
    refresh();
  };
  // Capture only the dedicated Terminal binding before xterm or Browser input.
  useWorkbenchKeydown((event) => {
    if (
      terminalBinding !== "ctrl-backtick" ||
      !isWorkspace ||
      projectLoading ||
      !status.data?.features?.host_terminal ||
      ignoreShortcut(event) ||
      document.querySelector('[role="dialog"]')
    )
      return;
    const action = terminalShortcut(event);
    if (action !== "toggle" && action !== "create") return;
    const cwd = terminalDirectory(localRoots, root, projectRoot);
    if (action === "create" && (!projectId || !cwd)) return;
    event.preventDefault();
    event.stopPropagation();
    if (action === "create") openTerminal(cwd);
    else toggleTerminal();
  }, true);
  const appSettings = matchPath(
    "/settings/apps/:appId/:sectionId",
    location.pathname,
  );
  const appRoute = appPage ?? appSettings;
  const app =
    appRoute &&
    apps.find(({ entry }) => entry.app_id === appRoute.params.appId);
  const appView = appPage
    ? app &&
      app.contribution.pages?.find(({ id }) => id === appPage.params.pageId)
    : appSettings &&
      app &&
      app.contribution.settings?.find(
        ({ id }) => id === appSettings.params.sectionId,
      );
  const appTitle =
    appRoute &&
    (appView
      ? appText(appView.label, i18n.resolvedLanguage ?? "en")
      : t("App view unavailable"));
  const unavailableThread = isUnavailableChat(thread.error);
  const configuration = thread.data?.thread.configuration;
  const remoteBindings =
    threadId &&
    !memoryMode &&
    !unavailableThread &&
    configuration &&
    configuration.working_directories_available !== false &&
    configuration.agent_source?.kind !== "acp_agent"
      ? configuration.environment_bindings
      : undefined;
  const monitorTargetId = (
    remoteBindings?.find(
      ({ alias }) => alias === configuration?.default_environment,
    ) ?? remoteBindings?.[0]
  )?.device_id;
  const title =
    appTitle ||
    (botMode
      ? t("Bot")
      : threadId
        ? unavailableThread
          ? t("Chat unavailable")
          : conversationTitle(
              thread.data?.thread,
              composers.get(threadId)?.localInputs,
              t("Untitled chat"),
            )
        : newDraftId
          ? t("Draft")
          : PAGE_TITLES[location.pathname]
            ? t(PAGE_TITLES[location.pathname])
            : location.pathname.startsWith("/schedules/")
              ? t("Schedules")
              : matchPath("/projects/:projectId", location.pathname)
                ? t("Project settings")
                : t("Page not found"));
  const dragRegion = titlebarDrag ? "" : undefined;
  const ToolbarTitle = isWorkspace || threadId ? "h1" : "span";
  const { activeSkin } = useAppSkin();
  useEffect(() => {
    const brand = activeSkin?.title ?? "Harness UI";
    document.title = workspaceDocumentTitle(title, brand);
    return () => {
      document.title = "Harness UI";
    };
  }, [title, activeSkin?.title]);
  const runState = thread.data?.thread.root_activity?.state;
  const previousRun = useRef({ threadId, state: runState });
  useEffect(() => {
    const previous = previousRun.current;
    if (
      previous.threadId === threadId &&
      previous.state &&
      previous.state !== "inactive" &&
      runState === "inactive" &&
      (pane || terminalVisible)
    )
      refresh();
    previousRun.current = { threadId, state: runState };
  }, [threadId, runState, pane, terminalVisible]);
  const previousArea = useRef(focusedArea);
  useEffect(() => {
    if (
      previousArea.current === "terminal" &&
      focusedArea !== "terminal" &&
      pane
    )
      refresh();
    previousArea.current = focusedArea;
  }, [focusedArea, pane]);
  const cancelOpening = () => {
    openingRequest.current?.abort();
    setOpening(false);
  };
  const show = (
    next: "files" | "changes" | "browser" | "terminal" | "work-notes",
  ) => {
    revealTab(
      next === "files"
        ? {
            kind: "files",
            directory: projectRoot,
            root: projectRoot,
          }
        : next === "changes"
          ? {
              kind: "changes",
              root: projectRoot,
              selection: null,
              choices: [],
            }
          : { kind: next },
    );
    refresh();
  };
  useWorkbenchKeydown((event) => {
    if (
      isNativeInputTarget(event.target) ||
      document.querySelector('[role="dialog"]')
    )
      return;
    if (matchesShortcut(event, newChatShortcut)) {
      event.preventDefault();
      if (isNew) returnToChat();
      else {
        const conversationProjectId = newDraftId
          ? newDraft.data?.defaults?.project_id
          : conversationId && thread.data?.thread.configuration.project_id;
        void navigate(
          conversationProjectId
            ? newConversationPath(conversationProjectId)
            : "/new",
        );
      }
      return;
    }
    if (!isWorkspace) return;
    const features = status.data?.features;
    if (hasSupportingViews && matchesShortcut(event, supportingPanelShortcut)) {
      event.preventDefault();
      toggleSupportingPanel();
    } else if (!projectLoading && features?.host_files) {
      if (matchesShortcut(event, filesShortcut)) {
        event.preventDefault();
        show("files");
      } else if (features.host_git && matchesShortcut(event, changesShortcut)) {
        event.preventDefault();
        show("changes");
      }
    }
  });
  const resizePanel = (
    nextWidth: number,
    available: number,
    restoreWidth: number,
  ) => {
    const next = panelResize(nextWidth, available);
    const start = resizeStart.current;
    if (next.kind === "resize") {
      if (start && start.kind === "resize") {
        // Update only the grid during the gesture; commit the preference on release.
        dragWidth.current = next.width;
        if (layoutElement.current)
          layoutElement.current.style.gridTemplateColumns = `minmax(0, 1fr) 5px ${next.width}%`;
        separatorElement.current?.setAttribute(
          "aria-valuenow",
          String(Math.round(next.width)),
        );
        return;
      }
      dragWidth.current = null;
      setWidth(next.width);
      if (!start) return;
    }
    if (start) {
      if (start.kind === next.kind) return;
      start.kind = next.kind;
    }
    dragWidth.current = null;
    animateLayout(
      () => {
        if (next.kind !== "resize") setWidth(restoreWidth);
        if (next.kind === "tabs") {
          setSidebarCollapsed(false);
          setTabLayout(true);
          setNarrowSidebar(false);

          setNativeActive(true);
          setFocusedArea(
            pane === "terminal"
              ? "terminal"
              : view === "page"
                ? "explorer"
                : "native",
          );
          requestAnimationFrame(() => paneElement.current?.focus());
        } else {
          setSidebarCollapsed(next.kind === "close");
          setTabLayout(false);
          setNarrowSidebar(narrow);
          if (next.kind === "close") focusCenter();
        }
      },
      next.kind === "close"
        ? "panel-close"
        : sidebarCollapsed
          ? "panel-open"
          : undefined,
    );
  };
  // Conversation and navigation own their query failures; this slot only owns pane actions.
  const fileManager = status.data?.features?.file_manager;
  const revealLabel =
    fileManager === "finder" ? t("Show in Finder") : t("Show in File Explorer");
  const revealInFileManager = async (targetPath: string) => {
    setError(null);
    const { error: failure } = await client.POST("/api/host/files/reveal", {
      params: { query: { path: targetPath } },
    });
    if (failure) {
      setError(new Error(t("Could not show this item in the file manager.")));
    }
  };
  const showWorkingFolders =
    pane === "changes" && localRoots.length > 1 && localRoots.includes(root);
  const folderBreadcrumbs =
    !projectLoading &&
    directory &&
    pane === "files" &&
    (view === "page" || directoryTrail.length > 1 || localRoots.length > 1) ? (
      <ContextMenu>
        <ContextMenuTrigger
          render={
            <nav
              ref={folderTrail}
              className={styles.breadcrumbs}
              aria-label={t("Current folder")}
              onScroll={(event) => {
                const trail = event.currentTarget;
                trail.dataset.clipped = String(trail.scrollLeft > 0);
              }}
            />
          }
        >
          <ol>
            {directoryTrail.map((part, index) => (
              <li key={part}>
                {index > 0 && <CaretRight aria-hidden="true" />}
                {index === 0 &&
                (localRoots.length > 1 ||
                  (!fileRoot && localRoots.length > 0)) ? (
                  <Menu>
                    <MenuTrigger
                      render={<Button size="sm" variant="ghost" />}
                      aria-label={t("Working folders")}
                      title={part}
                    >
                      <span>{basename(part)}</span>
                      <CaretDown
                        className={styles.folderCaret}
                        aria-hidden="true"
                      />
                    </MenuTrigger>
                    <MenuPopup align="start">
                      {(!fileRoot && part !== directory
                        ? [part, ...localRoots]
                        : localRoots
                      ).map((folder) => (
                        <MenuItem
                          key={folder}
                          title={folder}
                          onClick={() =>
                            navigateTab({
                              kind: "files",
                              directory: folder,
                              root: folder,
                            })
                          }
                        >
                          <span>
                            {localRoots.some(
                              (other) =>
                                other !== folder &&
                                basename(other) === basename(folder),
                            )
                              ? folder
                              : basename(folder)}
                          </span>
                          {folder === fileRoot && <Check aria-hidden="true" />}
                        </MenuItem>
                      ))}
                    </MenuPopup>
                  </Menu>
                ) : part === directory ? (
                  <span title={part} aria-current="location">
                    {basename(part)}
                  </span>
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    title={part}
                    onClick={() => void open(part)}
                  >
                    <span>{basename(part)}</span>
                  </Button>
                )}
              </li>
            ))}
          </ol>
        </ContextMenuTrigger>
        <MenuPopup align="start" sideOffset={2}>
          {fileManager && (
            <MenuItem onClick={() => void revealInFileManager(directory)}>
              <FolderOpen />
              {revealLabel}
            </MenuItem>
          )}
          <MenuItem onClick={() => void copyText(directory)}>
            <Copy />
            {t("Copy path")}
          </MenuItem>
        </MenuPopup>
      </ContextMenu>
    ) : null;
  const nativeFeedback = !!error && (
    <div className={styles.paneFeedback}>
      <ErrorNotice error={error} inline />
    </div>
  );
  const viewChoices = [
    {
      key: "work-notes" as const,
      label: t("Work notes"),
      description: t("Follow ongoing work across chats"),
      icon: Notebook,
      available: botMode,
    },
    {
      key: "files" as const,
      label: t("Files"),
      description: t("Browse and open a file"),
      icon: Folder,
      available: status.data?.features?.host_files,
    },
    {
      key: "changes" as const,
      label: t("Changes"),
      description: t("Review working tree changes"),
      icon: GitDiff,
      available: status.data?.features?.host_git,
    },
    {
      key: "terminal" as const,
      label: t("Terminal"),
      description: t("Open shared terminal sessions"),
      icon: TerminalWindow,
      available: status.data?.features?.host_terminal,
    },
    {
      key: "browser" as const,
      label: t("Browser"),
      description: t("View the host browser"),
      icon: Globe,
      available: hostBrowserAvailable,
    },
  ].filter((choice) => choice.available);
  const workspaceViews = [
    ...(singleView
      ? [
          {
            key: "conversation",
            label: t("Chat"),
            icon: <ChatCircle />,
            tab: null,
          },
        ]
      : []),
    ...tabs.items.map((tab) => {
      if (tab.kind === "app") {
        const definition = appTabs.find(
          ({ app, view }) =>
            app.entry.app_id === tab.appId && view.id === tab.tabId,
        );
        return {
          key: tab.id,
          label:
            tab.title ??
            (definition
              ? appText(definition.view.label, i18n.resolvedLanguage ?? "en")
              : t("App tab")),
          icon: definition ? (
            <AppSlotIcon
              app={definition.app}
              slot={`tab:${tab.tabId}`}
              icon={definition.view.icon}
            />
          ) : (
            <HostIcon name="puzzle" />
          ),
          tab,
        };
      }
      const label =
        tab.kind === "background"
          ? targetSection(tab.target)
            ? t(SECTION_LABELS[targetSection(tab.target)!])
            : tab.target.title
          : tab.kind === "new"
            ? t("New tab")
            : tab.kind === "file"
              ? buffers.get(tab.path)?.dirty
                ? t("{{path}} - Unsaved", {
                    path: tabs.items.some(
                      (other) =>
                        other.kind === "file" &&
                        other.path !== tab.path &&
                        basename(other.path) === basename(tab.path),
                    )
                      ? tab.path
                      : basename(tab.path),
                  })
                : tabs.items.some(
                      (other) =>
                        other.kind === "file" &&
                        other.path !== tab.path &&
                        basename(other.path) === basename(tab.path),
                    )
                  ? tab.path
                  : basename(tab.path)
              : tab.kind === "changes" && tab.selection
                ? t("{{path}} - Changes", {
                    path: basename(tab.selection.path),
                  })
                : tab.kind === "files"
                  ? t("Files")
                  : tab.kind === "changes"
                    ? t("Changes")
                    : tab.kind === "terminal"
                      ? t("Terminal")
                      : tab.kind === "work-notes"
                        ? t("Work notes")
                        : t("Browser");
      const Icon =
        tab.kind === "background"
          ? tab.target.kind === "tasks"
            ? ListChecks
            : tab.target.kind === "notes"
              ? Notebook
              : tab.target.kind === "worktrees"
                ? GitBranch
                : tab.target.kind === "links"
                  ? LinkSimple
                  : tab.target.kind === "process" ||
                      tab.target.icon === "terminal"
                    ? TerminalWindow
                    : tab.target.kind === "tool" || tab.target.kind === "tools"
                      ? Wrench
                      : CirclesThree
          : tab.kind === "new"
            ? Plus
            : tab.kind === "file"
              ? FileText
              : tab.kind === "files"
                ? Folder
                : tab.kind === "changes"
                  ? GitDiff
                  : tab.kind === "terminal"
                    ? TerminalWindow
                    : tab.kind === "work-notes"
                      ? Notebook
                      : Globe;
      return { key: tab.id, label, icon: <Icon />, tab };
    }),
  ];
  const activeView = nativeActive || !singleView ? tabs.active : "conversation";
  const splitLayout =
    !sideVisible &&
    isWorkspace &&
    !singleView &&
    !sidebarCollapsed &&
    hasSupportingViews;
  const panelToggle = isWorkspace && hasSupportingViews && (
    <Button
      variant="ghost"
      size="icon"
      aria-label={
        supportingExpanded
          ? t("Close supporting panel")
          : t("Open supporting panel")
      }
      {...shortcutAttributes(
        supportingExpanded
          ? t("Close supporting panel")
          : t("Open supporting panel"),
        supportingPanelShortcut,
      )}
      aria-expanded={supportingExpanded}
      onClick={toggleSupportingPanel}
    >
      <SidebarSimple mirrored />
    </Button>
  );
  const linkActions = {
    openChanges:
      status.data?.features?.host_git && status.data?.features?.host_files
        ? (targetPath: string) => {
            cancelOpening();
            revealTab({
              kind: "changes",
              root: targetPath,
              selection: null,
              choices: [],
            });
          }
        : undefined,
    openFiles: status.data?.features?.host_files
      ? (targetPath: string) => {
          setPane("files");
          void open(targetPath);
        }
      : undefined,
    openTerminal:
      status.data?.features?.host_terminal && projectId
        ? openTerminal
        : undefined,
  };
  const finishResize = (pointerId: number) => {
    if (resizeStart.current?.pointerId !== pointerId) return;
    resizeStart.current = null;
    if (dragWidth.current !== null) {
      setWidth(dragWidth.current);
      dragWidth.current = null;
    }
    setResizing(false);
  };
  const selectChange = (
    next: DiffSelection | null,
    choices?: DiffSelection[],
  ) => {
    cancelOpening();
    select(next, choices ?? diffChoices);
    if (next) {
      requestDiffNavigation((request) => request + 1);
      setView("diff");
      setFocusedArea("native");
    }
  };
  const selectChangeRef = useRef(selectChange);
  selectChangeRef.current = selectChange;
  function openAppTab(target: AppTabTarget) {
    const definition = appTabs.find(
      ({ app, view }) =>
        app.entry.app_id === target.appId && view.id === target.tabId,
    );
    if (!definition) return;
    revealTab({
      kind: "app",
      ...target,
      instanceKey:
        definition.view.singleton === false
          ? target.instanceKey || crypto.randomUUID()
          : undefined,
    });
  }
  const nativeAppActions = useRef<NativeAppActions>(null!);
  nativeAppActions.current = {
    openWorkbenchTab: openAppTab,
    openHostFile: (path, options) => {
      if (!canOpenHostFile) return;
      if (!workspaceRoute) setAppNativePage(location.pathname);
      void open(path, options?.line);
    },
    openNativeTab: (kind) => {
      if (projectLoading || !viewChoices.some(({ key }) => key === kind))
        return;
      if (!workspaceRoute) setAppNativePage(location.pathname);
      show(kind);
    },
  };
  useEffect(
    () =>
      registerAppActions?.({
        openWorkbenchTab: (tab) =>
          nativeAppActions.current.openWorkbenchTab(tab),
        openHostFile: (...args) =>
          nativeAppActions.current.openHostFile(...args),
        openNativeTab: (kind) => nativeAppActions.current.openNativeTab(kind),
      }),
    [registerAppActions],
  );
  // Native project restoration and a deep link arrive independently; apply the
  // URL after the project-specific tabs are initialized.
  const restoration = useRef("");
  useEffect(() => {
    if (!appLink || projectLoading || !appliedProject) {
      restoration.current = "";
      return;
    }
    const key = `${appliedProject}:${location.key}`;
    if (restoration.current === key) return;
    restoration.current = key;
    const same =
      activeTab.kind === "app" &&
      appTabSearch("", activeTab) === appTabSearch("", appLink);
    if (!same) revealTab({ kind: "app", ...appLink }, undefined, false);
    else {
      setNativeActive(true);
      setSidebarCollapsed(false);
    }
  });
  const openFileRef = useRef((target: string) => void open(target));
  openFileRef.current = (target: string) => void open(target);
  const stableSelectChange = useRef(
    (next: DiffSelection | null, choices?: DiffSelection[]) =>
      selectChangeRef.current(next, choices),
  ).current;
  const stableOpenFile = useRef((target: string) =>
    openFileRef.current(target),
  ).current;
  const workspace = (
    <BackgroundScope
      closeOnOpen
      threadId={botMode && !bot.data?.thread ? "" : (threadId ?? "")}
      linkActions={linkActions}
      onOpen={(target) => {
        setBackgroundAvailable(true);
        revealTab({ kind: "background", target });
      }}
    >
      <ReturnToChat value={returnToChat}>
        <div
          className={`${styles.workarea} ${singleView ? styles.tabLayout : ""}`}
        >
          <div
            ref={layoutElement}
            className={`${styles.layout} ${splitLayout ? styles.splitLayout : ""} ${sideVisible && !narrow ? styles.sideLayout : ""}`}
            style={
              splitLayout
                ? { gridTemplateColumns: `minmax(0, 1fr) 5px ${width}%` }
                : undefined
            }
            data-resizing={resizing || undefined}
            onPointerMove={(event) => {
              const start = resizeStart.current;
              if (
                start &&
                start.pointerId === event.pointerId &&
                start.available
              )
                resizePanel(
                  start.width +
                    ((start.x - event.clientX) / start.available) * 100,
                  start.available,
                  start.width,
                );
            }}
            onPointerUp={(event) => finishResize(event.pointerId)}
            onPointerCancel={(event) => finishResize(event.pointerId)}
            onLostPointerCapture={(event) => finishResize(event.pointerId)}
          >
            <header
              data-harness-region="header"
              data-window-drag={dragRegion}
              className={`${styles.workToolbar} ${!isWorkspace && !threadId ? styles.documentToolbar : ""}`}
            >
              {navigation}
              {thread.data?.thread.role === "coordinator" && (
                <CoordinatorMark />
              )}
              <div
                className={styles.workspaceHeading}
                data-window-drag={dragRegion}
              >
                {scheduled && scheduledRun ? (
                  <nav
                    className={scheduleStyles.breadcrumb}
                    aria-label={t("Run breadcrumbs")}
                  >
                    <Link to="/schedules">{t("Schedules")}</Link>
                    <span aria-hidden="true">/</span>
                    <Link to={scheduleHref(scheduledRun.schedule_id)}>
                      {scheduledRun.name_snapshot}
                    </Link>
                    <span aria-hidden="true">/</span>
                    <span>{fireTime(scheduledRun.due_at, i18n.language)}</span>
                  </nav>
                ) : (
                  resolvedProject && (
                    <span
                      className={styles.projectBreadcrumb}
                      data-window-drag={dragRegion}
                      title={resolvedProject.name}
                    >
                      <span data-window-drag={dragRegion}>
                        {resolvedProject.name}
                      </span>
                    </span>
                  )
                )}
                {!(scheduled && scheduledRun) && (
                  <ToolbarTitle
                    data-window-drag={dragRegion}
                    className={styles.workspaceTitle}
                    title={title}
                  >
                    {title}
                  </ToolbarTitle>
                )}
              </div>
              {isWorkspace && threadId && (
                <DeviceBrowserChip
                  threadId={threadId}
                  bindings={browsers}
                  active={
                    thread.data?.thread.root_activity?.state !== "inactive"
                  }
                  noticeHost={browserNoticeHost}
                />
              )}
              {isWorkspace &&
                threadId &&
                hostBrowserAvailable &&
                status.data?.features &&
                status.data.features.browser_viewer !== "none" && (
                  <BrowserActivity
                    key={threadId}
                    threadId={threadId}
                    hostIsDefault={browsers[0] === HOST_BROWSER}
                    occupied={
                      tabLayout ||
                      (!sidebarCollapsed && (pane !== null || view !== "page"))
                    }
                    visible={
                      !sidebarCollapsed &&
                      pane === "browser" &&
                      (!singleView || nativeActive)
                    }
                    reveal={() => revealTab({ kind: "browser" })}
                    open={() => show("browser")}
                  />
                )}
              {isWorkspace && threadId && (
                <>
                  {!scheduled && <ShareButton />}
                  <BackgroundToggle />
                  {monitorTargetId && (
                    <EnvironmentMonitor
                      key={threadId}
                      iconOnly
                      initialTargetId={monitorTargetId}
                    />
                  )}
                </>
              )}
              {scheduleTarget && threadId && (
                <AttachedSchedules
                  key={`schedules:${threadId}`}
                  threadId={threadId}
                />
              )}
              {profile}
              {botMode && (
                <>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={t("Work notes")}
                    title={t("Work notes")}
                    onClick={() => show("work-notes")}
                  >
                    <Notebook />
                  </Button>
                  <BotActions
                    onAddSchedule={
                      scheduleTarget
                        ? () => setAttachTo(BOT_THREAD_ID)
                        : undefined
                    }
                  />
                </>
              )}
              {sideAllowed && conversationId && (
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={t("Ask a side question")}
                  title={t("Ask a side question")}
                  data-side-trigger=""
                  aria-pressed={sideChat.hasActiveSide}
                  onClick={() => {
                    sideChat.setError("");
                    void sideChat
                      .open(conversationId, "")
                      .catch((error: Error) =>
                        sideChat.setError(error.message),
                      );
                  }}
                >
                  <ChatCircleDots />
                </Button>
              )}
              {threadId && !botMode && !scheduled && !unavailableThread && (
                <Menu>
                  <MenuTrigger
                    render={<Button variant="ghost" size="icon-sm" tooltip />}
                    aria-label={t("Chat actions")}
                  >
                    <DotsThree />
                  </MenuTrigger>
                  <MenuPopup align="end">
                    {(
                      [
                        ["rename", "Rename", PencilSimple],
                        ["details", "Chat details", SlidersHorizontal],
                        ["share", "Share", ShareNetwork],
                      ] as const
                    )
                      .filter(
                        ([action]) =>
                          (threadId !== BOT_THREAD_ID ||
                            action === "details") &&
                          (action !== "share" ||
                            canShareThread(thread.data?.thread)),
                      )
                      .map(([action, label, Icon]) => (
                        <MenuItem
                          key={action}
                          onClick={() => {
                            const search = new URLSearchParams(location.search);
                            search.set("dialog", action);
                            navigate({
                              pathname: location.pathname,
                              search: search.toString(),
                            });
                          }}
                        >
                          <Icon />
                          {t(label)}
                        </MenuItem>
                      ))}
                    {scheduleTarget && (
                      <MenuItem onClick={() => setAttachTo(threadId)}>
                        <Plus />
                        {t("Add schedule")}
                      </MenuItem>
                    )}
                  </MenuPopup>
                </Menu>
              )}
              {!splitLayout && panelToggle}
              {attachTo && (
                <ScheduleEditor
                  threadId={attachTo}
                  onClose={() => setAttachTo(undefined)}
                />
              )}
            </header>
            {isWorkspace && threadId && (
              <div
                className={styles.backgroundOverlay}
                style={{ right: splitLayout ? `${width}%` : 0 }}
              >
                <BackgroundCard
                  key={threadId}
                  showWork={!botMode || debug.enabled}
                />
              </div>
            )}
            {isWorkspace && hasSupportingViews && (
              <nav
                className={styles.workspaceTabs}
                data-window-drag={splitLayout ? dragRegion : undefined}
                aria-label={t("Workbench views")}
                hidden={sidebarCollapsed}
              >
                <div
                  ref={viewTabsElement}
                  className={styles.panelTools}
                  role="tablist"
                  aria-label={t("Workspace views")}
                  aria-busy={projectLoading}
                  data-overflow-left={tabsOverflow.left || undefined}
                  data-overflow-right={tabsOverflow.right || undefined}
                  onKeyDown={(event) => {
                    const tabs = Array.from(
                      event.currentTarget.querySelectorAll<HTMLButtonElement>(
                        '[role="tab"]',
                      ),
                    );
                    const index = tabs.indexOf(
                      event.target as HTMLButtonElement,
                    );
                    if (index < 0) return;
                    const next =
                      event.key === "ArrowRight"
                        ? (index + 1) % tabs.length
                        : event.key === "ArrowLeft"
                          ? (index + tabs.length - 1) % tabs.length
                          : event.key === "Home"
                            ? 0
                            : event.key === "End"
                              ? tabs.length - 1
                              : -1;
                    if (next < 0) return;
                    event.preventDefault();
                    tabs[next].click();
                    tabs[next].focus();
                  }}
                >
                  {workspaceViews.map(({ key, label, icon, tab }) => {
                    const tabPath =
                      tab?.kind === "file"
                        ? tab.path
                        : tab?.kind === "files"
                          ? tab.directory
                          : undefined;
                    const tabButton = (
                      <Button
                        variant="ghost"
                        size="sm"
                        role="tab"
                        id={`${workspaceId}-${key}-tab`}
                        aria-controls={`${workspaceId}-${key === "conversation" ? "conversation" : "native"}`}
                        aria-selected={activeView === key}
                        disabled={!!tab && projectLoading}
                        tabIndex={activeView === key ? 0 : -1}
                        title={tab?.kind === "file" ? tab.path : label}
                        onClick={() => {
                          if (tab) activateTab(tab);
                          else {
                            if (appLink) updateAppTabUrl();
                            cancelOpening();
                            setNativeActive(false);
                            setFocusedArea("page");
                          }
                        }}
                      >
                        {tab?.kind === "background" &&
                        tab.target.kind === "child" ? (
                          <SubagentGlyph id={tab.target.id} />
                        ) : (
                          icon
                        )}{" "}
                        <span>{label}</span>
                      </Button>
                    );
                    return (
                      <span
                        className={styles.workspaceTab}
                        key={key}
                        data-active={activeView === key || undefined}
                        onMouseDown={(event) => {
                          if (event.button === 1) event.preventDefault();
                        }}
                        onAuxClick={(event) => {
                          if (
                            event.button === 1 &&
                            tab &&
                            !projectLoading &&
                            event.currentTarget.contains(event.target as Node)
                          )
                            closeTab(tab.id);
                        }}
                      >
                        {tab && tabPath ? (
                          <ContextMenu>
                            <ContextMenuTrigger render={tabButton} />
                            <MenuPopup align="start" sideOffset={2}>
                              {fileManager && (
                                <MenuItem
                                  onClick={() =>
                                    void revealInFileManager(tabPath)
                                  }
                                >
                                  <FolderOpen />
                                  {revealLabel}
                                </MenuItem>
                              )}
                              <MenuItem onClick={() => void copyText(tabPath)}>
                                <Copy />
                                {t("Copy path")}
                              </MenuItem>
                              <MenuSeparator />
                              <MenuItem onClick={() => closeTab(tab.id)}>
                                <X />
                                {t("Close")}
                              </MenuItem>
                            </MenuPopup>
                          </ContextMenu>
                        ) : (
                          tabButton
                        )}
                        {tab && (
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={t("Close tab: {{label}}", { label })}
                            title={t("Close {{label}}", { label })}
                            disabled={projectLoading}
                            onClick={() => closeTab(tab.id)}
                          >
                            <X />
                          </Button>
                        )}
                      </span>
                    );
                  })}
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={t("New tab")}
                  title={t("New tab")}
                  disabled={projectLoading}
                  onClick={addTab}
                >
                  <Plus />
                </Button>
                {splitLayout && (
                  <div className={styles.workspaceTools}>{panelToggle}</div>
                )}
              </nav>
            )}
            <div
              className={styles.center}
              id={`${workspaceId}-conversation`}
              role={isWorkspace && singleView ? "tabpanel" : undefined}
              aria-labelledby={
                isWorkspace && singleView
                  ? `${workspaceId}-conversation-tab`
                  : undefined
              }
              hidden={isWorkspace && singleView && nativeActive}
              inert={sideVisible && narrow}
            >
              {isWorkspace && threadId && <div ref={setBrowserNoticeHost} />}
              {sideChat.error && (
                <div className={styles.sideError}>
                  <p role="alert">{sideChat.error}</p>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={t("Dismiss")}
                    title={t("Dismiss")}
                    onClick={() => {
                      sideChat.setError("");
                      layoutElement.current
                        ?.querySelector<HTMLElement>("[data-side-trigger]")
                        ?.focus();
                    }}
                  >
                    <X />
                  </Button>
                </div>
              )}
              <div
                ref={pageElement}
                tabIndex={-1}
                onFocusCapture={() => setFocusedArea("page")}
                onPointerDown={() => {
                  cancelOpening();
                  setFocusedArea("page");
                }}
                className={`${styles.page} a13n-scrollbar ${isWorkspace ? styles.chatPage : location.pathname === "/memory" || /^\/(settings|setup|projects)(\/|$)/.test(location.pathname) ? styles.flushPage : !threadId && !memoryMode ? styles.documentPage : ""}`}
              >
                <OpenSideQuestion
                  value={sideAllowed ? sideChat.open : undefined}
                >
                  {children}
                </OpenSideQuestion>
              </div>
            </div>
            {sideChat.side && conversationId && (
              <SidePane
                key={sideChat.side.side_id}
                side={sideChat.side}
                threadId={conversationId}
                parent={sideParentStatus(thread.data, sideInputs.data)}
                mainUpdated={
                  !!thread.data &&
                  sideParentStatus(thread.data, sideInputs.data) ===
                    "finished" &&
                  (thread.data.continuation_id ?? null) !==
                    (sideChat.side.forked_continuation_id ?? null)
                }
                startFresh={() => sideChat.open(conversationId, "", true)}
                conflict={sideChat.conflict}
                narrow={narrow}
                titlebarDrag={titlebarDrag}
                focus={sideChat.focus === sideChat.side.side_id}
                clearFocus={() => sideChat.setFocus(undefined)}
                remember={sideChat.remember}
                back={() => {
                  sideChat.hide(sideChat.side?.side_id);
                  requestAnimationFrame(() => {
                    const active = document.activeElement;
                    if (
                      active &&
                      active !== document.body &&
                      !active.closest("[data-side-trigger]")
                    )
                      return;
                    const editor =
                      pageElement.current?.querySelector<HTMLElement>(
                        "[data-main-composer] [data-composer-host], [data-main-composer] .cm-content",
                      );
                    (editor ?? pageElement.current)?.focus();
                  });
                }}
              />
            )}
            {isWorkspace && !pane && supportingExpanded && (
              <section
                className={`${styles.pane} ${styles.newTabPage}`}
                id={`${workspaceId}-native`}
                role="tabpanel"
                aria-labelledby={`${workspaceId}-${tabs.active}-tab`}
              >
                <div className={styles.newTabChoices}>
                  <h2>{t("Open a new tab")}</h2>
                  <p>{t("Choose what you want to work with.")}</p>
                  {viewChoices.map(
                    ({ key, label, description, icon: Icon }) => (
                      <Button
                        key={key}
                        variant="ghost"
                        aria-label={label}
                        disabled={projectLoading}
                        onClick={() => show(key)}
                      >
                        <Icon />
                        <span>
                          <strong>{label}</strong>
                          <small>{description}</small>
                        </span>
                        <CaretRight />
                      </Button>
                    ),
                  )}
                  {appTabs.map(({ app, view }) => {
                    const language = i18n.resolvedLanguage ?? "en";
                    const label = appText(view.label, language);
                    return (
                      <Button
                        key={`${app.entry.app_id}/${view.id}`}
                        variant="ghost"
                        aria-label={label}
                        disabled={projectLoading}
                        onClick={() =>
                          openAppTab({
                            appId: app.entry.app_id,
                            tabId: view.id,
                          })
                        }
                      >
                        <AppSlotIcon
                          app={app}
                          slot={`launcher:${view.id}`}
                          icon={view.icon}
                        />
                        <span>
                          <strong>{label}</strong>
                          <small>
                            {view.description
                              ? appText(view.description, language)
                              : app.entry.name}
                          </small>
                        </span>
                        <CaretRight />
                      </Button>
                    );
                  })}
                </div>
              </section>
            )}
            {splitLayout && (
              <div
                ref={separatorElement}
                className={styles.resizeHandle}
                role="separator"
                aria-label={t("Resize supporting panel")}
                aria-orientation="vertical"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(width)}
                tabIndex={0}
                onKeyDown={(event) => {
                  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                    event.preventDefault();
                    resizePanel(
                      width + (event.key === "ArrowLeft" ? 4 : -4),
                      event.currentTarget.parentElement!.clientWidth,
                      width,
                    );
                  }
                }}
                onPointerDown={(event) => {
                  if (event.button !== 0 || resizeStart.current) return;
                  event.preventDefault();
                  // The separator unmounts when snapping; the layout owns the
                  // capture until release so the same gesture can reverse it.
                  event.currentTarget.parentElement!.setPointerCapture(
                    event.pointerId,
                  );
                  resizeStart.current = {
                    pointerId: event.pointerId,
                    x: event.clientX,
                    width,
                    available: event.currentTarget.parentElement!.clientWidth,
                    kind: "resize",
                  };
                  setResizing(true);
                }}
              />
            )}
            {isWorkspace && pane === "work-notes" && (
              <aside
                id={`${workspaceId}-native`}
                data-harness-region="workbench-panel"
                role="tabpanel"
                aria-labelledby={`${workspaceId}-${tabs.active}-tab`}
                hidden={!supportingExpanded}
                ref={paneElement}
                tabIndex={-1}
                className={styles.pane}
                aria-label={t("Work notes")}
              >
                {supportingExpanded && <BotWorkNotes />}
              </aside>
            )}
            {isWorkspace && pane === "browser" && (
              <aside
                id={`${workspaceId}-native`}
                data-harness-region="workbench-panel"
                role="tabpanel"
                aria-labelledby={`${workspaceId}-${tabs.active}-tab`}
                hidden={!supportingExpanded}
                ref={paneElement}
                tabIndex={-1}
                className={styles.pane}
                aria-label={t("Browser panel")}
                data-native-find=""
              >
                {nativeFeedback}
                {opening && (
                  <span role="status" className={styles.directoryLoading}>
                    {t("Opening…")}
                  </span>
                )}
                {supportingExpanded && !hostBrowserBound && (
                  <p className="p-4 text-sm text-muted-foreground">
                    {t("Host Browser is not selected for this chat")}
                  </p>
                )}
                {supportingExpanded && hostBrowserBound && (
                  <BrowserPanel
                    key={threadId ?? "new"}
                    threadId={threadId}
                    fullControl={
                      thread.data?.thread.configuration
                        ?.environment_profile_id === "environment-native"
                    }
                  />
                )}
              </aside>
            )}
            {isWorkspace && pane === "app" && activeTab.kind === "app" && (
              <aside
                id={`${workspaceId}-native`}
                data-harness-region="workbench-panel"
                role="tabpanel"
                aria-labelledby={`${workspaceId}-${tabs.active}-tab`}
                hidden={!supportingExpanded}
                className={`${styles.pane} a13n-scrollbar`}
              >
                {supportingExpanded && (
                  <AppWorkbenchPanel
                    key={activeTab.id}
                    tab={activeTab}
                    close={() => closeTab(activeTab.id)}
                    setTitle={setAppTabTitle}
                  />
                )}
              </aside>
            )}
            {isWorkspace &&
              pane === "background" &&
              activeTab.kind === "background" && (
                <aside
                  id={`${workspaceId}-native`}
                  data-harness-region="workbench-panel"
                  role="tabpanel"
                  aria-labelledby={`${workspaceId}-${tabs.active}-tab`}
                  hidden={!supportingExpanded}
                  className={styles.pane}
                >
                  {supportingExpanded && (
                    <BackgroundScope
                      observe
                      threadId={activeTab.target.threadId}
                      linkActions={linkActions}
                      onOpen={(target) =>
                        revealTab({ kind: "background", target })
                      }
                    >
                      <BackgroundPanel
                        key={activeTab.id}
                        target={activeTab.target}
                      />
                    </BackgroundScope>
                  )}
                </aside>
              )}
            {isWorkspace &&
              pane &&
              pane !== "background" &&
              pane !== "browser" &&
              pane !== "terminal" &&
              pane !== "work-notes" &&
              pane !== "app" && (
                <aside
                  id={`${workspaceId}-native`}
                  data-harness-region="workbench-panel"
                  role="tabpanel"
                  aria-labelledby={`${workspaceId}-${tabs.active}-tab`}
                  hidden={!supportingExpanded}
                  ref={rememberExplorerPane}
                  tabIndex={-1}
                  onFocusCapture={() =>
                    setFocusedArea(view === "page" ? "explorer" : "native")
                  }
                  onPointerDown={() =>
                    setFocusedArea(view === "page" ? "explorer" : "native")
                  }
                  className={`${styles.pane} a13n-scrollbar`}
                  aria-label={t("File explorer")}
                  data-native-find=""
                >
                  <header className={styles.paneHeader}>
                    {view === "page" && folderBreadcrumbs ? (
                      folderBreadcrumbs
                    ) : (
                      <div className={styles.panelTools}>
                        {changesHasSplitContent ? (
                          <strong>{t("Changes")}</strong>
                        ) : view !== "page" ? (
                          <Button
                            variant="ghost"
                            size="sm"
                            title={pane === "files" ? directory : root}
                            onClick={() => {
                              if (pane === "files") {
                                const position = (activeTab.kind === "file" &&
                                  activeTab.position) || { directory, path };
                                navigateTab({
                                  kind: "files",
                                  directory: position.directory,
                                  root,
                                  position,
                                });
                              } else {
                                cancelOpening();
                                select(null);
                                setView("page");
                                setFocusedArea("explorer");
                                setChangesReturnRequest(
                                  (request) => request + 1,
                                );
                              }
                            }}
                          >
                            <ArrowLeft />
                            {pane === "files"
                              ? t("Back to files")
                              : t("Back to changes")}
                          </Button>
                        ) : (
                          <strong>
                            {pane === "files" ? t("Files") : t("Changes")}
                          </strong>
                        )}
                      </div>
                    )}
                    <div
                      className={
                        view === "file"
                          ? styles.fileHeaderActions
                          : styles.actions
                      }
                    >
                      {view === "file" && (
                        <div
                          ref={setFileActionsHost}
                          className={styles.fileActionsHost}
                        />
                      )}
                      {pane === "changes" && view === "diff" && (
                        <div
                          ref={setDiffActionsHost}
                          className={styles.paneActionHost}
                        />
                      )}
                      {view !== "file" && (
                        <ViewLink
                          getLink={() => {
                            const target = nativeTarget();
                            return target
                              ? new URL(
                                  pageLink({
                                    target,
                                    root_thread_id: threadId,
                                  })!,
                                  window.location.origin,
                                ).href
                              : undefined;
                          }}
                        />
                      )}
                      {view === "file" && (
                        <div
                          ref={setFileDetailsHost}
                          className={styles.paneActionHost}
                        />
                      )}
                      {view !== "file" && (
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={t("Refresh files and changes")}
                          onClick={refresh}
                        >
                          <ArrowClockwise />
                        </Button>
                      )}
                      {changesHasSplitContent && (
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={
                            changesTreeOpen
                              ? t("Hide changed files")
                              : t("Show changed files")
                          }
                          title={
                            changesTreeOpen
                              ? t("Hide changed files")
                              : t("Show changed files")
                          }
                          aria-expanded={changesTreeOpen}
                          onClick={() =>
                            updateChangesTreeOpen(!changesTreeOpen)
                          }
                        >
                          <ListBullets />
                        </Button>
                      )}
                    </div>
                  </header>
                  {nativeFeedback}
                  {opening && (
                    <span role="status" className={styles.directoryLoading}>
                      {t("Opening…")}
                    </span>
                  )}
                  {!projectLoading &&
                    directory &&
                    ((view !== "page" && folderBreadcrumbs) ||
                      ((view === "page" || changesHasSplitContent) &&
                        showWorkingFolders)) && (
                      <div className={styles.location}>
                        {showWorkingFolders && (
                          <nav
                            className={styles.projectFolders}
                            aria-label={t("Working folders")}
                          >
                            {localRoots.map((folder) => (
                              <Button
                                key={folder}
                                size="sm"
                                variant="ghost"
                                title={folder}
                                aria-pressed={root === folder}
                                onClick={() =>
                                  navigateTab({
                                    kind: "changes",
                                    root: folder,
                                    selection: null,
                                    lastSelection: null,
                                    choices: [],
                                  })
                                }
                              >
                                <Folder />
                                {basename(folder)}
                              </Button>
                            ))}
                          </nav>
                        )}
                        {view !== "page" && folderBreadcrumbs}
                      </div>
                    )}
                  {pane === "files" && view === "file" && path && (
                    <div
                      ref={editorElement}
                      tabIndex={-1}
                      className={`${styles.filePane} a13n-scrollbar`}
                      onFocusCapture={() => setFocusedArea("native")}
                      onPointerDown={() => setFocusedArea("native")}
                    >
                      <FileView
                        toolbarHost={fileActionsHost}
                        detailsHost={fileDetailsHost}
                        key={path}
                        path={path}
                        fileManager={fileManager}
                        getLink={() => {
                          const target = nativeTarget();
                          return target
                            ? new URL(
                                pageLink({ target, root_thread_id: threadId })!,
                                window.location.origin,
                              ).href
                            : undefined;
                        }}
                        lineJump={fileJump}
                        anchorJump={fileAnchorJump}
                        threadId={threadId}
                        open={(target) => void open(target)}
                      />
                    </div>
                  )}

                  {projectLoading ? (
                    <p className={styles.empty} role="status">
                      {t("Loading project…")}
                    </p>
                  ) : !(pane === "files" ? directory : root) ? (
                    <p className={styles.empty}>
                      {project
                        ? t("This project has no folders configured.")
                        : t(
                            "Open a chat in a project to see its files and changes.",
                          )}
                    </p>
                  ) : !status.data?.features?.host_files ? (
                    <div className={styles.empty}>
                      <h3>{t("Computer sharing is off")}</h3>
                      <p>
                        {t(
                          "Computer sharing is off on the server. Chats still work. Turn it on in server settings to access files and terminals.",
                        )}
                      </p>
                    </div>
                  ) : pane === "files" ? (
                    <div
                      hidden={view !== "page"}
                      data-pane={pane}
                      className={`${styles.paneBody} a13n-scrollbar`}
                    >
                      <Files
                        key={JSON.stringify([tabs.active, directory, view])}
                        position={
                          activeTab.kind === "files"
                            ? activeTab.position
                            : undefined
                        }
                        fileManager={status.data?.features?.file_manager}
                        directory={directory}
                        roots={localRoots}
                        path={path}
                        open={(target, kind, position) =>
                          void open(
                            target,
                            undefined,
                            kind === "file",
                            position,
                          )
                        }
                        refresh={refresh}
                        openTerminal={
                          status.data?.features?.host_terminal && projectId
                            ? openTerminal
                            : undefined
                        }
                      />
                    </div>
                  ) : (
                    <div
                      className={`${styles.changesHost} ${changesHasSplitContent ? styles.changesSplit : ""}`}
                    >
                      <div
                        hidden={
                          changesHasSplitContent
                            ? !changesTreeOpen
                            : view !== "page"
                        }
                        data-pane="changes"
                        className={`${changesHasSplitContent ? styles.changesSidebar : styles.paneBody} a13n-scrollbar`}
                      >
                        <Changes
                          path={root}
                          threadId={threadId}
                          selected={selected}
                          highlighted={lastSelected}
                          returnRequest={changesReturnRequest}
                          scrollSelectionIntoView={
                            supportingExpanded &&
                            changesHasSplitContent &&
                            changesTreeOpen
                          }
                          onChoices={setDiffChoices}
                          select={stableSelectChange}
                          openFile={stableOpenFile}
                        />
                      </div>
                      {view === "diff" && selected && (
                        <div
                          ref={editorElement}
                          tabIndex={-1}
                          className={styles.changesDiffPane}
                          onFocusCapture={() => setFocusedArea("native")}
                          onPointerDown={() => setFocusedArea("native")}
                        >
                          <DiffView
                            key={JSON.stringify([tabs.active, root])}
                            selection={selected}
                            choices={diffChoices}
                            navigate={selectChange}
                            onVisibleChange={select}
                            navigationRequest={diffNavigation}
                            visible={supportingExpanded}
                            toolbarHost={diffActionsHost}
                            showFilePicker={
                              !changesHasSplitContent || !changesTreeOpen
                            }
                            onCollapseSidebarForSplit={
                              changesHasSplitContent && changesTreeOpen
                                ? () => updateChangesTreeOpen(false)
                                : undefined
                            }
                            threadId={threadId}
                            openFile={(target, line) => void open(target, line)}
                          />
                        </div>
                      )}
                    </div>
                  )}
                </aside>
              )}
            {terminalOpened && status.data?.features?.host_terminal && (
              <aside
                data-harness-region="workbench-panel"
                className={`${styles.pane} ${styles.terminalPane}`}
                ref={pane === "terminal" ? paneElement : undefined}
                tabIndex={-1}
                id={pane === "terminal" ? `${workspaceId}-native` : undefined}
                role="tabpanel"
                aria-labelledby={
                  pane === "terminal"
                    ? `${workspaceId}-${tabs.active}-tab`
                    : undefined
                }
                aria-label={t("Terminal")}
                data-native-find=""
                data-terminal-input=""
                hidden={!terminalVisible}
                onFocusCapture={() => setFocusedArea("terminal")}
                onPointerDown={() => setFocusedArea("terminal")}
              >
                {pane === "terminal" && (
                  <>
                    {nativeFeedback}
                    {opening && (
                      <span role="status" className={styles.directoryLoading}>
                        {t("Opening…")}
                      </span>
                    )}
                  </>
                )}
                <TerminalPanel
                  visible={terminalVisible}
                  directory={terminalDirectory(localRoots, root, projectRoot)}
                  projectId={project?.project_id ?? ""}
                  projectName={project?.name}
                  request={terminalRequest}
                  threadId={threadId}
                  openFile={(target, line) => void open(target, line)}
                  selected={terminalId}
                  onActive={setActiveTerminalId}
                  select={(id) => {
                    setTerminalId(id);
                    setFocusedArea(id ? "terminal" : "page");
                  }}
                  unauthorized={unauthorized}
                />
              </aside>
            )}
          </div>
        </div>
      </ReturnToChat>
    </BackgroundScope>
  );
  return (
    <OpenHostFile value={openHostFile}>
      <OpenHostChanges value={openHostChanges}>
        <OpenWorkbenchPanel value={openWorkbenchPanel}>
          {workspace}
        </OpenWorkbenchPanel>
      </OpenHostChanges>
    </OpenHostFile>
  );
}

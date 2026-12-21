import { createQueries, recoverQueries } from "./transport/query-recovery";
import { SubmissionOfflineError } from "./transport/connectivity";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "./i18n";
import { SendShortcutContext } from "./conversations/send-shortcut";
import {
  BrowserRouter,
  Link,
  Navigate,
  NavLink,
  useMatch,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router";
import {
  QueryClientProvider,
  type QueryClient,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  Button,
  Input,
  ModalFrame,
  Popover,
  PopoverPopup,
  PopoverTitle,
  PopoverTrigger,
  useMediaQuery,
} from "a13n-ui";
import {
  CaretDown,
  CaretRight,
  ChatCircle,
  Clock,
  CornersIn,
  Folder,
  LinkBreak,
  List,
  Plus,
  UserCircle,
} from "@phosphor-icons/react";
import {
  ApiError,
  createTransport,
  result,
  type Schema,
} from "./transport/client";
import {
  GuestAccessContext,
  GuestThreadIdsContext,
  TransportContext,
  useTransport,
} from "./transport/context";
import { ComposerDrafts } from "./conversations/composer";
import type { ThreadDraft } from "./conversations/draft";
import { ConversationPage } from "./conversations/conversation";
import {
  LiveThreadsProvider,
  useLiveThread,
} from "./conversations/live-threads";
import {
  SidebarListNotice,
  isSidebarPaginationFailure,
  sidebarListFocusRefresh,
  SidebarReadNotice,
  sidebarListMeta,
  useSidebarReadFailures,
} from "./conversations/sidebar-read-feedback";
import { CoordinatorIcon } from "./conversations/coordinator-icon";
import { useThread } from "./conversations/queries";
import { conversationTitle } from "./conversations/local-input";
import { workspaceDocumentTitle } from "./native/workspace-title";
import { isUnavailableChat } from "./conversations/conversation-unavailable";
import { ChildControlsProvider } from "./conversations/child-controls";
import {
  useLiveWorkbench,
  usePresence,
  type PresenceStore,
  type Profile,
} from "./shell/presence";
import { ParticipantAvatars } from "./shell/participant-avatars";
import {
  ConnectionNotice,
  ConnectivityContext,
  useConnectivity,
} from "./shell/connection";
import { ErrorNotice, TextField } from "./shell/ui";
import { readPreference, writePreference } from "./shell/preferences";
import styles from "./sharing.module.css";
import layout from "./shell/workbench.module.css";

function GuestParticipants({ store }: { store: PresenceStore }) {
  const { t } = useTranslation();
  const { presence } = usePresence(store);
  return (
    <ParticipantAvatars
      participants={(presence?.participants ?? []).filter(
        (p) => p.participant_id !== presence?.participant_id,
      )}
      ownId={presence?.participant_id}
      threadTitle={t("this thread")}
    />
  );
}

export function guestKey(shareId: string) {
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  const incoming = fragment.get("key");
  const storage = `a13n-harness-ui.share.${shareId}`;
  if (incoming !== null) {
    window.history.replaceState(
      null,
      "",
      window.location.pathname + window.location.search,
    );
    try {
      sessionStorage.setItem(storage, incoming);
    } catch {
      /* This tab can work without storage. */
    }
    return incoming;
  }
  try {
    return sessionStorage.getItem(storage) ?? "";
  } catch {
    return "";
  }
}

function isAccessDenied(error: unknown) {
  return (
    error instanceof ApiError && [401, 403, 404, 410].includes(error.status)
  );
}

const shareAccessKey = ["share-access"] as const;

async function readShareAccess(
  client: ReturnType<typeof createTransport>["client"],
  shareId: string,
  signal: AbortSignal,
) {
  const access = await result(
    client.GET("/api/shared/{share_id}/access", {
      params: { path: { share_id: shareId } },
      signal,
    }),
  );
  if (access.grant?.share_id !== shareId)
    throw new Error("The access response did not match this shared link.");
  return access;
}

async function invalidateSharedThreads(
  queries: QueryClient,
  {
    coordinatorId,
    afterCreate,
  }: { coordinatorId?: string; afterCreate?: boolean } = {},
) {
  const filter = {
    queryKey: coordinatorId
      ? ["shared-threads", coordinatorId]
      : ["shared-threads"],
    predicate: (query: Parameters<typeof isSidebarPaginationFailure>[0]) =>
      !isSidebarPaginationFailure(query),
  };
  const previousReads = afterCreate
    ? new Set(
        queries
          .getQueryCache()
          .findAll({ ...filter, type: "active", fetchStatus: "fetching" }),
      )
    : undefined;
  await queries.invalidateQueries(filter, { cancelRefetch: false });
  // An in-flight read may predate creation. Let it finish without disrupting
  // directional pagination, then refresh again if it did not fail paginating.
  if (previousReads?.size)
    await queries.invalidateQueries(
      {
        ...filter,
        predicate: (query) =>
          previousReads.has(query) && filter.predicate(query),
      },
      { cancelRefetch: false },
    );
}

export function GuestApp({ shareId }: { shareId: string }) {
  const [key] = useState(() => guestKey(shareId));
  const [unavailable, setUnavailable] = useState(!key);
  const [queries] = useState(createQueries);
  const [drafts] = useState(() => new Map<string, ThreadDraft>());
  useEffect(() => {
    if (unavailable) return;
    const warn = (event: BeforeUnloadEvent) => {
      if (
        [...drafts.values()].some((draft) => draft.hasUnrecoverableInput(false))
      )
        event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [drafts, unavailable]);
  const unauthorized = useCallback(() => {
    setUnavailable(true);
    void queries.cancelQueries();
    queries.clear();
  }, [queries]);
  const accessProbe = useRef<AbortSignal | undefined>(undefined);
  const recheckAfterProbe = useRef(false);
  const recheckScope = useCallback(
    (realtime = false) => {
      // A scoped refusal must not join a read that started before the refusal.
      // Let a bounded connectivity probe settle before asking for a fresh read.
      if (accessProbe.current && !accessProbe.current.aborted)
        recheckAfterProbe.current = true;
      else void queries.invalidateQueries({ queryKey: shareAccessKey });
      // A missing focus can close the socket even when the grant is valid.
      if (realtime) void queries.invalidateQueries({ queryKey: ["thread"] });
    },
    [queries],
  );
  const transport = useMemo(
    () => createTransport(key, unauthorized, shareId, recheckScope),
    [key, shareId, unauthorized, recheckScope],
  );
  const [bootstrapError, setBootstrapError] = useState<unknown>();
  useEffect(() => {
    if (unavailable) {
      transport.close();
      return;
    }
    const stopRecovery = recoverQueries(queries, transport.connectivity);
    const stop = transport.connectivity.start(
      async (signal) => {
        // Replace any older poll before the probe starts. Subsequent polls join
        // this fetch, so only the current query attempt can publish permissions.
        accessProbe.current = signal;
        recheckAfterProbe.current = false;
        try {
          await queries.cancelQueries({ queryKey: shareAccessKey });
          signal.throwIfAborted();
          await queries.fetchQuery({
            queryKey: shareAccessKey,
            staleTime: 0,
            queryFn: ({ signal: querySignal }) =>
              readShareAccess(
                transport.probeClient,
                shareId,
                AbortSignal.any([signal, querySignal]),
              ),
          });
          return () => {
            setBootstrapError(undefined);
            if (recheckAfterProbe.current)
              void queries.invalidateQueries({ queryKey: shareAccessKey });
          };
        } finally {
          if (accessProbe.current === signal) accessProbe.current = undefined;
        }
      },
      (failure) => {
        if (isAccessDenied(failure)) unauthorized();
        else setBootstrapError(failure);
      },
    );
    return () => {
      stopRecovery();
      stop();
      transport.close();
    };
  }, [transport, queries, shareId, unavailable, unauthorized]);
  return (
    <QueryClientProvider client={queries}>
      <ConnectivityContext value={transport.connectivity}>
        <TransportContext value={transport}>
          {unavailable ? (
            <AccessUnavailable missingKey={!key} />
          ) : (
            <ComposerDrafts value={drafts}>
              <ChildControlsProvider>
                <GuestSession
                  shareId={shareId}
                  bootstrapError={bootstrapError}
                  unauthorized={unauthorized}
                  refreshAccess={recheckScope}
                />
              </ChildControlsProvider>
            </ComposerDrafts>
          )}
        </TransportContext>
      </ConnectivityContext>
    </QueryClientProvider>
  );
}
function AccessUnavailable({ missingKey }: { missingKey: boolean }) {
  const { t } = useTranslation();
  return (
    <main className={styles.unavailable}>
      <div
        aria-hidden="true"
        data-window-drag=""
        className={`${layout.titlebarStrip} ${styles.unavailableStrip}`}
      />
      <div>
        <LinkBreak size={32} />
        <h1>
          {missingKey
            ? t("This link is missing its access key")
            : t("This link is unavailable")}
        </h1>
        <p>
          {missingKey
            ? t(
                "The address bar removes the key after opening a shared link. Reopen the original full link from the sender.",
              )
            : t(
                "This link expired, was revoked, or its target is no longer available. Ask the sender for a new one.",
              )}
        </p>
      </div>
    </main>
  );
}
function GuestSession({
  shareId,
  bootstrapError,
  unauthorized,
  refreshAccess,
}: {
  shareId: string;
  bootstrapError: unknown;
  unauthorized: () => void;
  refreshAccess: () => void;
}) {
  const { retryNow } = useConnectivity();
  const { t } = useTranslation();
  const { client } = useTransport();
  const queries = useQueryClient();
  const access = useQuery({
    queryKey: shareAccessKey,
    queryFn: async ({ signal }) => {
      try {
        return await readShareAccess(client, shareId, signal);
      } catch (error) {
        if (!signal.aborted && isAccessDenied(error)) unauthorized();
        throw error;
      }
    },
    enabled: (query) => query.state.data !== undefined,
    refetchInterval: 5000,
  });
  const permission = access.data?.grant.permission;
  useEffect(() => {
    void queries.invalidateQueries({ queryKey: ["thread"] });
  }, [permission, queries]);
  if (!access.data || bootstrapError != null)
    return (
      <main className={styles.unavailable}>
        <div
          aria-hidden="true"
          data-window-drag=""
          className={`${layout.titlebarStrip} ${styles.unavailableStrip}`}
        />
        <div>
          <ChatCircle size={32} />
          <ConnectionNotice />
          <h1>
            {bootstrapError ? t("Couldn’t connect") : t("Opening shared link…")}
          </h1>
          <ErrorNotice error={bootstrapError} retry={retryNow} />
        </div>
      </main>
    );
  return (
    <GuestAccessContext value={access.data}>
      <BrowserRouter basename={`/share/${shareId}`}>
        <LiveThreadsProvider>
          <SendShortcutContext value={access.data.send_shortcut}>
            <GuestShell access={access.data} refreshAccess={refreshAccess} />
          </SendShortcutContext>
        </LiveThreadsProvider>
      </BrowserRouter>
    </GuestAccessContext>
  );
}
function GuestShell({
  access,
  refreshAccess,
}: {
  access: Schema<"ShareAccess">;
  refreshAccess: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { client } = useTransport();
  const { canSubmit, canSubmitNow, recoveryEpoch } = useConnectivity();
  const queries = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const [search, setSearch] = useState("");
  const [sidebar, setSidebar] = useState(false);
  const mobileSidebar = useMediaQuery("(max-width: 700px)");
  const sidebarActive = !mobileSidebar || sidebar;
  const [profileOpen, setProfileOpen] = useState(false);
  const [guestId] = useState(() => crypto.randomUUID().slice(0, 4));
  const [guestName, setGuestName] = useState(
    () => readPreference("guest-name", "") || null,
  );
  const displayName = guestName ?? t("Guest {{id}}", { id: guestId });
  const profile = useMemo<Profile>(
    () => ({
      display_name: displayName || t("Guest"),
      color: "#64748b",
    }),
    [displayName, t],
  );
  const [name, setName] = useState("");
  const selectedId = useMatch("/threads/:threadId")?.params.threadId;
  const selection = useThread(selectedId ?? "");
  const unavailable = isUnavailableChat(selection.error);
  const live = useLiveWorkbench(profile, !unavailable, refreshAccess);
  const selected =
    !unavailable && selection.data?.thread.thread_id === selectedId
      ? selection.data?.thread
      : undefined;
  const project = access.grant.scope === "project";
  const targetId = access.grant.target_id;
  const coordinatorId =
    !project && access.target_role === "coordinator" ? targetId : "";
  const coordinatorQuery = useThread(coordinatorId);
  const coordinatorLive = useLiveThread(coordinatorId, true);
  const coordinatorDetail = coordinatorQuery.data?.thread;
  const coordinatorSnapshot = coordinatorLive.display.snapshot?.thread.thread;
  const coordinator =
    coordinatorSnapshot &&
    coordinatorSnapshot.metadata_version >=
      (coordinatorDetail?.metadata_version ?? 0)
      ? coordinatorSnapshot
      : coordinatorDetail;
  const selectedWorker =
    coordinatorId && selected?.coordinator_thread_id === coordinatorId;
  const workers = useSharedThreads(access.grant.share_id, {
    coordinatorId,
    enabled: !!coordinatorId,
    count: coordinator?.unarchived_worker_count,
  });
  const workerRows = useMemo(
    () => sharedThreadRows(workers.data?.pages),
    [workers.data],
  );
  // Keep a known selected worker in navigation even if it is archived or off-page.
  const showSidebar =
    project ||
    !!(
      coordinatorId &&
      (selectedWorker ||
        workerRows.length ||
        coordinator?.unarchived_worker_count)
    );
  const sidebarFailures = useSidebarReadFailures(showSidebar && sidebarActive);
  const sidebarRefresh = (
    <SidebarReadNotice
      active={showSidebar && sidebarActive}
      message={t(
        "Some sidebar items couldn't be refreshed. Existing items are kept.",
      )}
      {...sidebarFailures}
    />
  );
  const [expandedWorkers, setExpandedWorkers] = useState<
    ReadonlyMap<string, ThreadSummary[]>
  >(new Map());
  const registerWorkers = useCallback((id: string, rows: ThreadSummary[]) => {
    setExpandedWorkers((previous) => new Map(previous).set(id, rows));
  }, []);
  const canPrompt = access.grant.permission === "prompt";
  useEffect(() => setSidebar(false), [location.pathname]);
  const list = useSharedThreads(access.grant.share_id, {
    enabled: project,
    search: search.trim(),
  });
  const [createdRows, setCreatedRows] = useState<ThreadSummary[]>([]);
  const listedThreads = useMemo(
    () => sharedThreadRows(list.data?.pages),
    [list.data],
  );
  const unfilteredList = !search.trim();
  useEffect(() => {
    if (!unfilteredList || !createdRows.length) return;
    const known = new Set(listedThreads.map((item) => item.thread_id));
    const unlisted = createdRows.filter((item) => !known.has(item.thread_id));
    if (unlisted.length !== createdRows.length) setCreatedRows(unlisted);
  }, [unfilteredList, createdRows, listedThreads]);
  const threads = useMemo(() => {
    if (!unfilteredList || !createdRows.length) return listedThreads;
    const known = new Set(listedThreads.map((item) => item.thread_id));
    return [
      ...createdRows.filter((item) => !known.has(item.thread_id)),
      ...listedThreads,
    ];
  }, [unfilteredList, createdRows, listedThreads]);
  const sidebarRows = useMemo(
    () => [
      ...threads,
      ...workerRows,
      ...[...expandedWorkers.values()].flat(),
      ...(coordinator ? [coordinator] : []),
    ],
    [threads, workerRows, expandedWorkers, coordinator],
  );
  const focusedRow = sidebarRows.reduce<ThreadSummary | undefined>(
    (latest, row) =>
      row.thread_id === selectedId &&
      row.metadata_version > (latest?.metadata_version ?? 0)
        ? row
        : latest,
    undefined,
  );
  const previousTargetTitle = useRef(access.title);
  useEffect(() => {
    const changed = previousTargetTitle.current !== access.title;
    previousTargetTitle.current = access.title;
    if (
      changed &&
      !project &&
      (selectedId === targetId || coordinatorId === targetId)
    )
      void queries.invalidateQueries({ queryKey: ["thread", targetId] });
  }, [access.title, project, selectedId, coordinatorId, targetId, queries]);
  const selectedVersion = selected?.metadata_version;
  const rowVersion = focusedRow?.metadata_version;
  useEffect(() => {
    if (
      selectedId &&
      selectedVersion !== undefined &&
      rowVersion !== undefined &&
      rowVersion > selectedVersion
    )
      void queries.invalidateQueries({ queryKey: ["thread", selectedId] });
  }, [queries, selectedId, selectedVersion, rowVersion]);

  const untitled = t("Untitled thread");
  const scopeLabel = project
    ? t("Shared project")
    : coordinatorId
      ? t("Shared coordinator")
      : t("Shared thread");
  const targetDetail =
    selected?.thread_id === targetId ? selected : coordinator;
  const scopeName = project
    ? access.title || scopeLabel
    : targetDetail
      ? conversationTitle(targetDetail, [], untitled)
      : access.title || untitled;
  const focus = selected ?? focusedRow;
  let title = scopeName;
  if (selectedId) {
    if (unavailable) title = t("Thread unavailable");
    else if (focus) title = conversationTitle(focus, [], untitled);
    else
      title =
        !project && selectedId === targetId
          ? access.title || untitled
          : untitled;
  }
  const showScopeName =
    !!selectedId && (project || (!!coordinatorId && selectedId !== targetId));
  const permissionLabel = canPrompt ? t("Can send messages") : t("View only");
  useEffect(() => {
    const priorTitle = document.title;
    document.title = workspaceDocumentTitle(title);
    return () => {
      document.title = priorTitle;
    };
  }, [title]);

  const knownThreads = useMemo(() => {
    const ids = new Set(!project ? [targetId] : []);
    if (selected) {
      ids.add(selected.thread_id);
      if (selected.coordinator_thread_id && project)
        ids.add(selected.coordinator_thread_id);
    }
    for (const { thread_id } of sidebarRows) {
      ids.add(thread_id);
    }
    return ids;
  }, [project, targetId, selected, sidebarRows]);
  const [newThreadId, setNewThreadId] = useState(
    () => `thread_${crypto.randomUUID().replaceAll("-", "")}`,
  );
  const [uncertain, setUncertain] = useState<string>();
  const [createOrigin, setCreateOrigin] = useState<"sidebar" | "welcome">();
  const [checking, setChecking] = useState(false);
  const createLatch = useRef(false);
  const createPath = useRef<string>(undefined);
  const openCreated = useCallback(
    (thread: ThreadSummary) => {
      setUncertain(undefined);
      setNewThreadId(`thread_${crypto.randomUUID().replaceAll("-", "")}`);
      // Add the confirmed row independently of the list, so a failed page keeps its cursor.
      setCreatedRows((rows) => [thread, ...rows]);
      void invalidateSharedThreads(queries, { afterCreate: true });
      navigate(`/threads/${thread.thread_id}?compose=1`);
    },
    [navigate, queries],
  );
  const create = useMutation({
    mutationFn: async (id: string) => {
      if (!canSubmitNow()) throw new SubmissionOfflineError();
      return result(
        client.POST("/api/shared/{share_id}/threads", {
          params: { path: { share_id: access.grant.share_id } },
          body: { thread_id: id },
        }),
      );
    },
    onSuccess: openCreated,
    onError: (error, id) => {
      if (error instanceof SubmissionOfflineError) {
        create.reset();
      } else if (
        !(error instanceof ApiError) ||
        error.status >= 500 ||
        error.status === 409
      ) {
        setUncertain(id);
      }
    },
    onSettled: () => {
      createLatch.current = false;
    },
  });
  const { reset: resetCreate } = create;
  const keepCreationError =
    !!uncertain || (canPrompt && createPath.current === location.pathname);
  useEffect(() => {
    if (create.isError && !keepCreationError) resetCreate();
  }, [create.isError, keepCreationError, resetCreate]);
  useEffect(() => {
    if (!uncertain || !canSubmit) {
      setChecking(false);
      return;
    }
    const signal = new AbortController();
    setChecking(true);
    void result(
      client.GET("/api/threads/{thread_id}", {
        params: { path: { thread_id: uncertain } },
        signal: signal.signal,
      }),
    )
      .then(({ thread }) => {
        if (signal.signal.aborted || thread.thread_id !== uncertain) return;
        resetCreate();
        openCreated(thread);
      })
      .catch(() => {
        // Explicit retry uses the same reserved ID; recovery never creates.
      })
      .finally(() => {
        if (!signal.signal.aborted) setChecking(false);
      });
    return () => signal.abort();
  }, [uncertain, canSubmit, recoveryEpoch, client, openCreated, resetCreate]);
  const createThread = (origin: "sidebar" | "welcome") => {
    if (createLatch.current || checking || !canSubmitNow()) return;
    createLatch.current = true;
    createPath.current = location.pathname;
    setCreateOrigin(origin);
    setUncertain(undefined);
    create.mutate(newThreadId);
  };
  const mobileListOpen = mobileSidebar && sidebar;
  const creationErrorInSidebar =
    sidebarActive && (createOrigin === "sidebar" || mobileListOpen);
  const creationErrorInWelcome =
    !creationErrorInSidebar &&
    createOrigin === "welcome" &&
    location.pathname === "/";
  const creationError = create.isError && keepCreationError && (
    <div className={styles.creationError}>
      <ErrorNotice error={create.error} inline />
      {uncertain && (
        <p className={styles.hint}>
          {t(
            "The thread may already exist. Check the list before trying again.",
          )}
        </p>
      )}
    </div>
  );
  const targetPath = `/threads/${encodeURIComponent(targetId)}`;
  return (
    <main className={styles.guest}>
      <div
        aria-hidden="true"
        data-window-drag=""
        className={layout.titlebarStrip}
      />
      <header className={styles.header}>
        <div className={styles.identity}>
          {showSidebar && (
            <Button
              className={styles.mobileToggle}
              variant="ghost"
              size="icon-sm"
              aria-label={t("Show threads")}
              aria-expanded={sidebar}
              onClick={() => setSidebar(!sidebar)}
            >
              <List />
            </Button>
          )}
          <span className={styles.mark}>
            {project ? (
              <Folder size={18} />
            ) : coordinatorId ? (
              <CoordinatorIcon size={18} />
            ) : (
              <ChatCircle size={18} />
            )}
          </span>
          <div>
            <h1 title={title}>{title}</h1>
            <p className={styles.scopeContext}>
              {showScopeName && (
                <>
                  <span className={styles.scopeName} title={scopeName}>
                    {scopeName}
                  </span>
                  <span className={styles.scopeSeparator} aria-hidden>
                    ·
                  </span>
                </>
              )}
              <span className={styles.scopeLabel}>{scopeLabel}</span>
              <span aria-hidden>-</span>
              <span className={styles.scopePermission}>{permissionLabel}</span>
            </p>
          </div>
        </div>
        <div className={styles.access}>
          <GuestAccessDetails
            expiresAt={access.grant.expires_at}
            scopeLabel={scopeLabel}
            scopeName={scopeName}
            permission={permissionLabel}
          />
          <GuestParticipants store={live.presenceStore} />
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={t("Your display name")}
            title={profile.display_name}
            onClick={() => {
              setName(profile.display_name);
              setProfileOpen(true);
            }}
          >
            <UserCircle size={20} />
          </Button>
        </div>
      </header>
      <ConnectionNotice />
      <div className={styles.body}>
        {project && (
          <aside
            className={`${styles.sidebar} ${sidebar ? styles.sidebarOpen : ""}`}
            aria-label={t("Threads in {{name}}", { name: scopeName })}
            data-sidebar-read-scope
            tabIndex={-1}
          >
            <div className={styles.sidebarTop}>
              <h2>{t("Shared threads")}</h2>
              {canPrompt && (
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("New thread")}
                  loading={create.isPending || checking}
                  disabled={!canSubmit}
                  title={
                    !canSubmit ? t("Waiting for the connection…") : undefined
                  }
                  onClick={() => createThread("sidebar")}
                >
                  <Plus />
                </Button>
              )}
            </div>
            <Input
              type="search"
              aria-label={t("Search shared threads")}
              placeholder={t("Search threads…")}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {sidebarRefresh}
            {creationErrorInSidebar && creationError}
            <SidebarListNotice
              active={sidebarActive}
              list={list}
              initialMessage={t("Couldn't load threads.")}
            />
            <nav className={`${styles.threadList} a13n-scrollbar`}>
              {threads.map((thread) =>
                !search.trim() && thread.role === "coordinator" ? (
                  <GuestCoordinatorEntry
                    key={thread.thread_id}
                    thread={thread}
                    shareId={access.grant.share_id}
                    selected={selected}
                    sidebarActive={sidebarActive}
                    register={registerWorkers}
                  />
                ) : (
                  <GuestThreadRow key={thread.thread_id} thread={thread} />
                ),
              )}
              {list.isPending && (
                <p className={styles.hint}>{t("Loading threads…")}</p>
              )}
              {list.data?.pages[0]?.total === 0 && threads.length === 0 && (
                <p className={styles.hint}>
                  {search ? t("No matching threads.") : t("No threads yet.")}
                </p>
              )}
              {list.hasNextPage && (
                <Button
                  variant="ghost"
                  loading={list.isFetchingNextPage}
                  disabled={list.isFetching}
                  onClick={() =>
                    void list.fetchNextPage({ cancelRefetch: false })
                  }
                >
                  {t("Show more")}
                </Button>
              )}
            </nav>
          </aside>
        )}
        {!project && showSidebar && (
          <aside
            className={`${styles.sidebar} ${sidebar ? styles.sidebarOpen : ""}`}
            aria-label={t("Shared coordinator")}
            data-sidebar-read-scope
            tabIndex={-1}
          >
            {sidebarRefresh}
            <nav className={`${styles.threadList} a13n-scrollbar`}>
              <GuestThreadRow
                thread={
                  coordinator ?? {
                    thread_id: targetId,
                    title: access.title,
                    role: "coordinator",
                  }
                }
              />
              <GuestWorkerRows
                ownerId={targetId}
                workers={workers}
                rows={workerRows}
                selected={selected}
                active={sidebarActive}
              />
            </nav>
          </aside>
        )}
        <section className={styles.conversation}>
          {!creationErrorInSidebar && !creationErrorInWelcome && creationError}
          <Routes>
            <Route
              path="/threads/:threadId"
              element={
                <GuestThreadIdsContext value={knownThreads}>
                  <ConversationPage
                    profile={profile}
                    unauthorized={refreshAccess}
                  />
                </GuestThreadIdsContext>
              }
            />
            <Route
              path="/"
              element={
                project ? (
                  <div className={styles.welcome}>
                    <Folder size={32} style={{ margin: "auto" }} />
                    <h2>{t("Shared project")}</h2>
                    <p>
                      {canPrompt
                        ? t(
                            "Choose a thread to catch up, or start a new one with the project’s agent.",
                          )
                        : t(
                            "Choose a thread to catch up and follow along as the work unfolds.",
                          )}
                    </p>
                    {canPrompt && (
                      <Button
                        loading={create.isPending || checking}
                        disabled={!canSubmit}
                        title={
                          !canSubmit
                            ? t("Waiting for the connection…")
                            : undefined
                        }
                        onClick={() => createThread("welcome")}
                      >
                        <Plus size={16} />
                        {t("New thread")}
                      </Button>
                    )}
                    {creationErrorInWelcome && creationError}
                  </div>
                ) : (
                  <Navigate replace to={targetPath} />
                )
              }
            />
            <Route
              path="*"
              element={
                <div className={styles.welcome}>
                  <LinkBreak size={32} aria-hidden style={{ margin: "auto" }} />
                  <h2>{t("This page isn't available in this shared view")}</h2>
                  <Link to={project ? "/" : targetPath}>
                    {project
                      ? t("Back to shared project")
                      : t("Back to shared thread")}
                  </Link>
                </div>
              }
            />
          </Routes>
        </section>
      </div>
      <ModalFrame
        open={profileOpen}
        onOpenChange={setProfileOpen}
        title={t("Your display name")}
        description={t(
          "Shown to people in this thread. Names are not verified.",
        )}
        closeLabel={t("Close")}
      >
        <form
          className={layout.stack}
          onSubmit={(e) => {
            e.preventDefault();
            const value = name.trim().slice(0, 80);
            setGuestName(value);
            writePreference("guest-name", value);
            setProfileOpen(false);
          }}
        >
          <TextField label={t("Name")} value={name} onChange={setName} />
          <div className={layout.dialogActions} data-a13n-form-actions>
            <Button
              type="button"
              variant="outline"
              onClick={() => setProfileOpen(false)}
            >
              {t("Cancel")}
            </Button>
            <Button type="submit">{t("Save name")}</Button>
          </div>
        </form>
      </ModalFrame>
    </main>
  );
}

function GuestAccessDetails({
  expiresAt,
  scopeLabel,
  scopeName,
  permission,
}: {
  expiresAt: string | null;
  scopeLabel: string;
  scopeName: string;
  permission: string;
}) {
  const { t, i18n } = useTranslation();
  const expiry = expiresAt === null ? null : new Date(expiresAt);
  return (
    <Popover>
      <PopoverTrigger
        render={
          <Button variant="ghost" className={styles.expiry} tooltip={false} />
        }
        aria-label={t("Access details")}
      >
        <Clock className={styles.expiryIcon} size={18} aria-hidden />
        <span className={styles.expiryDate}>
          {expiry
            ? t("Until {{date}}", {
                date: expiry.toLocaleDateString(i18n.resolvedLanguage, {
                  month: "short",
                  day: "numeric",
                }),
              })
            : t("Never expires")}
        </span>
      </PopoverTrigger>
      <PopoverPopup align="end" sideOffset={12}>
        <PopoverTitle>{t("Access details")}</PopoverTitle>
        <dl className={styles.accessDetails}>
          <dt>{scopeLabel}</dt>
          <dd>{scopeName}</dd>
          <dt>{t("Permission")}</dt>
          <dd>{permission}</dd>
          <dt>{t("Expires")}</dt>
          <dd>
            {expiry ? (
              <time dateTime={expiresAt ?? undefined}>
                {expiry.toLocaleString(i18n.resolvedLanguage, {
                  year: "numeric",
                  month: "long",
                  day: "numeric",
                  hour: "numeric",
                  minute: "2-digit",
                  timeZoneName: "long",
                })}
              </time>
            ) : (
              t("Never expires")
            )}
          </dd>
        </dl>
      </PopoverPopup>
    </Popover>
  );
}

type ThreadSummary = Schema<"ThreadSummary">;
const WORKER_REFRESH_MS = 8000;

function useSharedThreads(
  shareId: string,
  {
    enabled,
    search = "",
    coordinatorId,
    count,
  }: {
    enabled: boolean;
    search?: string;
    coordinatorId?: string;
    count?: number | null;
  },
) {
  const { client } = useTransport();
  const queries = useQueryClient();
  const previousCount = useRef(count);
  useEffect(() => {
    const previous = previousCount.current;
    previousCount.current = count;
    if (
      coordinatorId &&
      previous != null &&
      count != null &&
      previous !== count
    )
      void invalidateSharedThreads(queries, { coordinatorId });
  }, [coordinatorId, count, queries]);
  return useInfiniteQuery({
    queryKey: ["shared-threads", coordinatorId || null, search],
    meta: sidebarListMeta,
    enabled,
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam, signal }) =>
      result(
        client.GET("/api/shared/{share_id}/threads", {
          params: {
            path: { share_id: shareId },
            query: {
              coordinator_thread_id: coordinatorId || undefined,
              independent_only: !coordinatorId && !search ? true : undefined,
              query: search || undefined,
              cursor: pageParam,
              limit: coordinatorId ? 10 : 30,
            },
          },
          signal,
        }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchOnWindowFocus: sidebarListFocusRefresh,
    refetchInterval: (query) =>
      isSidebarPaginationFailure(query)
        ? false
        : coordinatorId
          ? WORKER_REFRESH_MS
          : 15000,
  });
}

function sharedThreadRows(pages: Schema<"ThreadPage">[] = []) {
  return [
    ...new Map(
      pages
        .flatMap((page) => page.threads)
        .map((thread) => [thread.thread_id, thread]),
    ).values(),
  ];
}

type GuestRow = Pick<ThreadSummary, "thread_id" | "title" | "role"> &
  Partial<ThreadSummary>;

function GuestThreadRow({
  thread,
  nested,
  disclosure,
}: {
  thread: GuestRow;
  nested?: boolean;
  disclosure?: { expanded: boolean; toggle: () => void };
}) {
  const { t, i18n } = useTranslation();
  const date = thread.touched_at ?? thread.created_at;
  const working =
    thread.root_activity && thread.root_activity.state !== "inactive";
  const title = conversationTitle(thread, [], t("Untitled thread"));
  const worker = thread.role === "worker" && !nested;
  return (
    <div className={styles.threadEntry}>
      <NavLink
        to={`/threads/${encodeURIComponent(thread.thread_id)}`}
        className={({ isActive }) =>
          isActive ? styles.activeThread : styles.thread
        }
        title={title}
      >
        {!nested && (
          <span className={styles.threadIcon}>
            {thread.role === "coordinator" && !disclosure ? (
              <CoordinatorIcon size={16} />
            ) : worker ? (
              <CornersIn
                size={14}
                aria-label={t("Coordinator worker thread")}
              />
            ) : null}
          </span>
        )}
        <span className={styles.threadTitle}>{title}</span>
        {working ? (
          <small>{t("Working…")}</small>
        ) : (
          date && (
            <small>
              <time
                dateTime={date}
                title={new Date(date).toLocaleString(i18n.resolvedLanguage, {
                  dateStyle: "full",
                  timeStyle: "long",
                })}
              >
                {new Date(date).toLocaleDateString(i18n.resolvedLanguage, {
                  month: "short",
                  day: "numeric",
                })}
              </time>
            </small>
          )
        )}
      </NavLink>
      {disclosure && (
        <button
          type="button"
          className={styles.workerDisclosure}
          aria-expanded={disclosure.expanded}
          aria-label={t("Workers for {{title}}", { title })}
          onClick={disclosure.toggle}
        >
          {disclosure.expanded ? (
            <CaretDown size={12} />
          ) : (
            <CaretRight size={12} />
          )}
        </button>
      )}
    </div>
  );
}

function GuestCoordinatorEntry({
  thread,
  shareId,
  selected,
  sidebarActive,
  register,
}: {
  thread: ThreadSummary;
  shareId: string;
  selected?: ThreadSummary;
  sidebarActive: boolean;
  register: (id: string, rows: ThreadSummary[]) => void;
}) {
  const ownerId = thread.thread_id;
  const selectedWorkerId =
    selected?.coordinator_thread_id === ownerId
      ? selected.thread_id
      : undefined;
  const hasWorkers =
    (thread.unarchived_worker_count ?? 0) > 0 || !!selectedWorkerId;
  const autoExpandId = hasWorkers
    ? selected?.thread_id === ownerId
      ? ownerId
      : selectedWorkerId
    : undefined;
  const [expanded, setExpanded] = useState(!!autoExpandId);
  const lastAutoExpanded = useRef(autoExpandId);
  useEffect(() => {
    if (autoExpandId && autoExpandId !== lastAutoExpanded.current)
      setExpanded(true);
    lastAutoExpanded.current = autoExpandId;
  }, [autoExpandId]);
  if (!hasWorkers && expanded) setExpanded(false);
  const open = expanded && hasWorkers;
  const workers = useSharedThreads(shareId, {
    coordinatorId: ownerId,
    enabled: open && sidebarActive,
    count: thread.unarchived_worker_count,
  });
  const rows = useMemo(
    () => sharedThreadRows(workers.data?.pages),
    [workers.data],
  );
  useEffect(() => {
    if (workers.data) register(ownerId, rows);
  }, [register, ownerId, rows, workers.data]);
  return (
    <>
      <GuestThreadRow
        thread={thread}
        disclosure={
          hasWorkers
            ? { expanded: open, toggle: () => setExpanded(!open) }
            : undefined
        }
      />
      {open && (
        <GuestWorkerRows
          ownerId={ownerId}
          workers={workers}
          rows={rows}
          selected={selected}
          active={sidebarActive}
        />
      )}
    </>
  );
}

function GuestWorkerRows({
  ownerId,
  workers,
  rows,
  selected,
  active,
}: {
  ownerId: string;
  workers: ReturnType<typeof useSharedThreads>;
  rows: ThreadSummary[];
  selected?: ThreadSummary;
  active: boolean;
}) {
  const { t } = useTranslation();
  const visible = [...rows].sort((a, b) => {
    const active =
      Number(b.root_activity.state !== "inactive") -
      Number(a.root_activity.state !== "inactive");
    return (
      active ||
      (b.touched_at ?? b.created_at).localeCompare(a.touched_at ?? a.created_at)
    );
  });
  const pinned =
    selected?.coordinator_thread_id === ownerId &&
    !rows.some((row) => row.thread_id === selected.thread_id)
      ? selected
      : undefined;
  return (
    <div className={styles.workers}>
      {pinned && <GuestThreadRow thread={pinned} nested />}
      {visible.map((thread) => (
        <GuestThreadRow key={thread.thread_id} thread={thread} nested />
      ))}
      {workers.isPending && (
        <small role="status">{t("Loading workers…")}</small>
      )}
      <SidebarListNotice
        active={active}
        list={workers}
        initialMessage={t("Couldn't load workers.")}
      />
      {workers.hasNextPage && (
        <Button
          variant="ghost"
          size="xs"
          loading={workers.isFetchingNextPage}
          disabled={workers.isFetching}
          onClick={() => void workers.fetchNextPage({ cancelRefetch: false })}
        >
          {t("More workers")}
        </Button>
      )}
    </div>
  );
}

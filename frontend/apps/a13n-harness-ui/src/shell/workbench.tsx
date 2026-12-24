import { settingsTabSections } from "../configuration/settings-tabs";
import { useAppearance } from "../appearance/react";
import {
  isDesktop,
  subscribeTitlebarGeometry,
  titlebarLayout,
} from "../platform";
import { overlayDisplay } from "../page-lifecycle";
import { DesktopNavigation } from "./desktop-navigation";
import { useNotifications } from "./notifications";
import {
  AppAttentionLink,
  AppHeaderActions,
  AppHome,
  AppOverlays,
  AppRoute,
} from "../app-plugins/slots";
import { AppPluginsSettings } from "../app-plugins/settings-page";
import { WorkbenchAppScope } from "../app-plugins/host-scope";
import { useAppRegistry } from "../app-plugins/registry";
import { useAppSkin } from "../app-plugins/skins";
import { BotComposerProvider, BotNavigation, BotPage, useBot } from "../bot";
import { BOT_THREAD_ID } from "../bot-identity";
import { ComputerPage } from "../computer";
import { COMPUTER_THREAD_ID } from "../computer-status";
import { useTranslation } from "../i18n";
import { UsagePage } from "../usage/page";
import { InboxPage } from "../inbox";
import {
  SchedulePage,
  ScheduledRunPage,
  SchedulesPage,
} from "../schedules/pages";
import { ModelsPage } from "../configuration/models";
import { VoicePage, VoiceIndicator } from "../voice";
import {
  useEffect,
  useLayoutEffect,
  type ComponentProps,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import {
  Link,
  Navigate,
  Route,
  Routes,
  useLocation,
  useMatch,
  useNavigate,
} from "react-router";
import {
  Button,
  Logo,
  Sheet,
  SheetPopup,
  SheetTitle,
  Menu,
  MenuTrigger,
  MenuPopup,
  MenuItem,
  MenuSeparator,
  useMediaQuery,
} from "a13n-ui";
import {
  ChartBar,
  SidebarSimple,
  SignOut,
  List,
  Gear,
  Compass,
  CaretUpDown,
  Bug,
} from "@phosphor-icons/react";
import { SendShortcutContext } from "../conversations/send-shortcut";
import { useSetup, useSources, useStatus } from "../transport/context";
import type { Schema } from "../transport/client";
import { AccountsPage } from "../setup/accounts";
import { SetupPage } from "../setup/setup";
import { wizardDismissed } from "../setup/wizard-state";
import { SourcesPage, SourcePage } from "../configuration/sources";
import {
  SettingsLayout,
  PreferencesPage,
  DefaultsPage,
  ChatsPage,
  WorkspaceSettingsPage,
  MemorySettings,
  DiagnosticsPage,
  ConnectionsPage,
  AgentsPage,
  EnvironmentsPage,
  profileColors,
} from "../configuration/settings";
import { SettingsNavigation } from "../configuration/settings-navigation";
import {
  UpdateNoticeIndicator,
  UpdateNoticeStrip,
  useUpdateNoticeState,
} from "../configuration/update-notices";
import noticeStyles from "../configuration/update-notices.module.css";
import { ProjectsPage, ProjectPage } from "../configuration/projects";
import { ErrorNotice } from "./ui";
import {
  useLiveWorkbench,
  usePresence,
  type PresenceStore,
  type Profile,
} from "./presence";
import { SharedPointers } from "./shared-pointers";
import { WorkspacePeopleMenu } from "./participant-avatars";
import styles from "./workbench.module.css";
import { ArchivedPage } from "../conversations/archived";
import { ConversationNavigation } from "../conversations/navigation";
import { ChatSearchProvider } from "../conversations/chat-search";
import {
  matchesShortcut,
  isNativeInputTarget,
  shortcutAttributes,
  useWorkbenchKeydown,
  useWorkbenchShortcut,
  WorkbenchShortcutsContext,
} from "./workbench-shortcuts";
import { ConversationPage } from "../conversations/conversation";
import { useThread } from "../conversations/queries";
import { MemoryNavigation, MemoryPage } from "../memory";
import { NewConversationPage } from "../conversations/new-conversation";
import { NativeWorkspace } from "../native/workspace";
import { ResultsProvider } from "../conversations/results";
import { LiveThreadsProvider } from "../conversations/live-threads";
import { UnsentProvider } from "../conversations/unsent";
import { DraftsPage } from "../conversations/drafts-page";
import {
  LegacyDraftRecovery,
  useImportLegacyDraft,
  useRecoverOfflineDrafts,
} from "../conversations/new-draft-session";

import { useDebug } from "./debug";
import { readPreference, writePreference } from "./preferences";
import { WorkbenchSidebar } from "./sidebar";
import { useSwipeDismiss } from "./swipe-dismiss";
import { ConnectionNotice, useConnectivity } from "./connection";

function LivePeopleMenu({
  store,
  ...props
}: { store: PresenceStore } & Pick<
  ComponentProps<typeof WorkspacePeopleMenu>,
  "sources"
>) {
  return <WorkspacePeopleMenu {...props} {...usePresence(store)} />;
}

function LivePreferences({
  store,
  ...props
}: { store: PresenceStore } & Omit<
  ComponentProps<typeof PreferencesPage>,
  "presenceState"
>) {
  return (
    <PreferencesPage
      {...props}
      presenceState={usePresence(store).presenceState}
    />
  );
}

function LivePointers({
  store,
  ...props
}: { store: PresenceStore } & Omit<
  ComponentProps<typeof SharedPointers>,
  "presence"
>) {
  return <SharedPointers {...props} presence={usePresence(store).presence} />;
}

export function Workbench(props: {
  status: Schema<"ListenerStatus">;
  forget: () => void;
  unauthorized: () => void;
}) {
  const statusQuery = useStatus();
  const status = statusQuery.data ?? props.status;
  const legacyRecovery = useImportLegacyDraft();
  useRecoverOfflineDrafts();
  return (
    <WorkbenchShortcutsContext value={status.app.shortcuts}>
      <ResultsProvider>
        <LiveThreadsProvider>
          <UnsentProvider>
            <BotComposerProvider>
              <ChatSearchProvider>
                <LegacyDraftRecovery value={legacyRecovery}>
                  <WorkbenchContent {...props} status={status} />
                </LegacyDraftRecovery>
              </ChatSearchProvider>
            </BotComposerProvider>
          </UnsentProvider>
        </LiveThreadsProvider>
      </ResultsProvider>
    </WorkbenchShortcutsContext>
  );
}

function WorkbenchContent({
  status,
  forget,
  unauthorized,
}: {
  status: Schema<"ListenerStatus">;
  forget: () => void;
  unauthorized: () => void;
}) {
  const { t } = useTranslation();
  const debug = useDebug();
  const setup = useSetup();
  const statusQuery = useStatus();
  const notices = useUpdateNoticeState();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => readPreference("sidebar", "expanded") === "collapsed",
  );
  const collapseButton = useRef<HTMLButtonElement>(null);
  const expandButton = useRef<HTMLButtonElement>(null);
  const [profile, setProfile] = useState<Profile>(() => ({
    display_name:
      readPreference("display-name", "").trim() ||
      `Guest ${crypto.randomUUID().slice(0, 6)}`,
    color:
      readPreference("color", "") ||
      profileColors[Math.floor(Math.random() * profileColors.length)]!.value,
  }));
  const [nativeFocus, setNativeFocus] = useState<Schema<"PageTarget"> | null>(
    null,
  );
  const sources = useSources();
  const [menu, setMenu] = useState(false);
  const swipeMenuClosed = useSwipeDismiss(() => setMenu(false));
  const mobileMenuButton = useRef<HTMLButtonElement>(null);
  const menuLocation = useRef("");
  const mobileNavigation = useMediaQuery("(max-width: 760px)");
  const sidebarShortcut = useWorkbenchShortcut("toggle_sidebar");
  const settingsShortcut = useWorkbenchShortcut("open_settings");
  const live = useLiveWorkbench(
    profile,
    !!status.features?.page_presence,
    unauthorized,
    nativeFocus,
  );
  const disconnected = !useConnectivity().canSubmit;
  const location = useLocation();
  const navigate = useNavigate();
  const settingsMode = /^\/(settings|setup)(\/|$)/.test(location.pathname);
  const lastChat = useRef("/");
  const matchedThreadId = useMatch("/threads/:threadId")?.params.threadId;
  const matchedDraft = useMatch("/drafts/:draftId");
  const botMode = location.pathname === "/bot";
  const bot = useBot(botMode);
  const selectedThreadId = botMode ? BOT_THREAD_ID : matchedThreadId;
  const selectedThread = useThread(
    botMode && !bot.data?.thread ? "" : (selectedThreadId ?? ""),
  );
  const memoryMode =
    location.pathname === "/memory" ||
    !!selectedThread.data?.thread.memory_scope;
  if (
    !settingsMode &&
    !memoryMode &&
    (location.pathname === "/" ||
      location.pathname === "/new" ||
      location.pathname === "/bot" ||
      location.pathname === "/computer" ||
      matchedDraft ||
      (selectedThread.data && location.pathname.startsWith("/threads/")))
  ) {
    lastChat.current = `${location.pathname}${location.search}`;
  }
  const memoryEnabled = !!status.app?.memory_organization?.memory_enabled;
  // Supporting workbench tabs do not change the route in the center pane.
  const centerQuery = new URLSearchParams(location.search);
  const homeEntry =
    location.pathname === "/" &&
    !["project", "coordinator", "coordinatorMode", "compose"].some((key) =>
      centerQuery.has(key),
    );
  // A retry can be pending after the core composer observed the first failure.
  // Keep that composer mounted while recovering the setup query.
  const checkingSetup = homeEntry && setup.isPending && !setup.isFetched;
  const enterSetup =
    homeEntry &&
    setup.data?.fresh &&
    setup.data.draft_scope &&
    !wizardDismissed(setup.data.draft_scope);
  const { inventory } = useAppRegistry();
  // A failed background refresh does not invalidate a successful setup read.
  const eligibleAppHome = homeEntry && !!setup.data;
  const appHomeConfigured =
    !!inventory?.surfaces.home && inventory.surfaces.home !== "core";
  // Keep the draft visible while resolving Home, without committing it to a Project URL yet.
  const preserveHomeUrl = homeEntry && (appHomeConfigured || !inventory);
  const homeDraft = (
    <NewConversationPage
      preserveHomeUrl={preserveHomeUrl}
      coordinatorByDefault={status.app?.coordinator_by_default}
      profile={profile}
      unauthorized={unauthorized}
    />
  );
  const newEntry = checkingSetup ? (
    <p role="status">{t("Checking setup\u2026")}</p>
  ) : enterSetup ? (
    <Navigate to="/setup" replace />
  ) : (
    <AppHome enabled={eligibleAppHome}>{homeDraft}</AppHome>
  );
  useEffect(() => {
    setMenu(false);
  }, [location.key]);
  useEffect(() => {
    writePreference("display-name", profile.display_name);
    writePreference("color", profile.color);
  }, [profile]);
  useEffect(() => {
    writePreference("sidebar", sidebarCollapsed ? "collapsed" : "expanded");
  }, [sidebarCollapsed]);
  const changeSidebar = (collapsed: boolean) => {
    setSidebarCollapsed(collapsed);
    requestAnimationFrame(() =>
      (collapsed ? expandButton : collapseButton).current?.focus(),
    );
  };
  const openNavigation = () => {
    menuLocation.current = location.key;
    setMenu(true);
  };
  useWorkbenchKeydown((event) => {
    if (isNativeInputTarget(event.target)) return;
    const dialog = document.querySelector(
      '[role="dialog"]:not(#workbench-navigation)',
    );
    if (dialog) return;
    if (matchesShortcut(event, sidebarShortcut)) {
      event.preventDefault();
      if (!mobileNavigation) changeSidebar(!sidebarCollapsed);
      else if (menu) setMenu(false);
      else openNavigation();
      return;
    }
    // The navigation sheet accepts its own toggle, but no other shortcuts.
    if (menu) return;
    if (matchesShortcut(event, settingsShortcut)) {
      event.preventDefault();
      void navigate(
        /^\/settings(\/|$)/.test(location.pathname)
          ? lastChat.current
          : "/settings",
      );
    }
  });
  const updateProfile = (next: Profile) => setProfile(next);
  const navigation = (active: boolean) => (
    <>
      <div hidden={settingsMode} className={styles.navigationBody}>
        {memoryMode && memoryEnabled ? (
          <>
            <BotNavigation />
            <MemoryNavigation
              backTo={lastChat.current}
              projectId={
                selectedThread.data?.thread.memory_scope
                  ? selectedThread.data.thread.configuration.project_id
                  : undefined
              }
            />
          </>
        ) : (
          <ConversationNavigation active={active && !settingsMode} />
        )}
      </div>
      {settingsMode && (
        <SettingsNavigation
          backTo={lastChat.current}
          updateIndicator={notices.indicator}
        />
      )}
      <div className={styles.sidebarFooter}>
        <UpdateNoticeStrip
          notices={notices}
          installedVersion={status.version}
        />
        <Menu>
          <MenuTrigger
            className={styles.workspaceMenu}
            aria-label={t("Workspace menu")}
          >
            <span
              className={styles.profileAvatar}
              style={{ backgroundColor: profile.color }}
              aria-hidden="true"
            >
              {Array.from(profile.display_name)[0]?.toUpperCase()}
            </span>
            <span className={styles.workspacePerson}>
              <strong>{profile.display_name}</strong>
              <small>{t("Your workspace")}</small>
            </span>
            <CaretUpDown size={16} aria-hidden="true" />
          </MenuTrigger>
          <MenuPopup side="top" align="start" className={styles.workspacePopup}>
            <MenuItem
              render={<Link to="/settings" />}
              className={noticeStyles.indicatorRow}
              aria-description={notices.indicator?.description}
            >
              <Gear />
              {t("Settings")}
              <UpdateNoticeIndicator indicator={notices.indicator} />
            </MenuItem>
            <MenuItem render={<Link to="/usage" />}>
              <ChartBar />
              {t("Usage")}
            </MenuItem>
            <MenuSeparator />
            <MenuItem onClick={forget}>
              <SignOut />
              {t("Log out")}
            </MenuItem>
          </MenuPopup>
        </Menu>
      </div>
    </>
  );
  const notifications = useNotifications();
  const { activeSkin } = useAppSkin();
  const [failedLogoUrl, setFailedLogoUrl] = useState<string | null>(null);
  const customLogo =
    activeSkin?.logoUrl && activeSkin.logoUrl !== failedLogoUrl
      ? activeSkin.logoUrl
      : undefined;
  const brandName = activeSkin?.title ?? "Harness";
  const overlay = useMediaQuery(overlayDisplay);
  const titlebar = useSyncExternalStore(subscribeTitlebarGeometry, () =>
    titlebarLayout(overlay),
  );
  const topBar = titlebar === "standalone";
  const { store } = useAppearance();
  const chromeToken =
    !isDesktop() && overlay && location.pathname !== "/live"
      ? topBar
        ? "--sidebar"
        : "--background"
      : null;
  useLayoutEffect(() => {
    if (!chromeToken) return;
    store.setWindowChromeToken(chromeToken);
    return () => store.setWindowChromeToken(null);
  }, [store, chromeToken]);
  const inlineNavigation =
    titlebar === "integrated" && (sidebarCollapsed || mobileNavigation);
  const collapseControl = (
    <Button
      ref={collapseButton}
      variant="ghost"
      size="icon-sm"
      aria-label={t("Collapse navigation")}
      {...shortcutAttributes(t("Collapse navigation"), sidebarShortcut)}
      onClick={() => changeSidebar(true)}
    >
      <SidebarSimple />
    </Button>
  );
  const expandControl = (
    <Button
      ref={expandButton}
      variant="ghost"
      size={topBar ? "icon-sm" : "icon"}
      className={
        topBar
          ? noticeStyles.indicatorButton
          : `${styles.expandNavigation} ${noticeStyles.indicatorButton}`
      }
      aria-label={t("Expand navigation")}
      aria-description={notices.indicator?.description}
      {...shortcutAttributes(t("Expand navigation"), sidebarShortcut)}
      onClick={() => changeSidebar(false)}
    >
      <SidebarSimple />
      <UpdateNoticeIndicator indicator={notices.indicator} />
    </Button>
  );
  const mobileControl = (
    <Button
      ref={mobileMenuButton}
      variant="ghost"
      size={topBar ? "icon-sm" : "icon"}
      className={
        topBar
          ? noticeStyles.indicatorButton
          : `${styles.mobileMenu} ${noticeStyles.indicatorButton}`
      }
      aria-label={t("Open navigation")}
      aria-description={notices.indicator?.description}
      {...shortcutAttributes(t("Open navigation"), sidebarShortcut)}
      aria-haspopup="dialog"
      aria-expanded={menu}
      aria-controls={menu ? "workbench-navigation" : undefined}
      onClick={openNavigation}
    >
      {topBar ? <SidebarSimple /> : <List />}
      <UpdateNoticeIndicator indicator={notices.indicator} />
    </Button>
  );
  const content = (
    <WorkbenchAppScope
      activeThread={selectedThread.data?.thread}
      profile={profile}
      features={status.features ?? {}}
      isMobile={mobileNavigation}
    >
      <AppOverlays
        companionAnchor={
          inventory ? notifications?.setCompanionAnchor : undefined
        }
      >
        {notifications?.presentation}
      </AppOverlays>
      {location.pathname === "/live" ? (
        <VoicePage />
      ) : (
        <div
          className={styles.shell}
          data-harness-region="shell"
          data-inline-navigation={inlineNavigation || undefined}
          data-titlebar-layout={titlebar}
        >
          <LivePointers
            store={live.presenceStore}
            socket={live.socket}
            focus={live.focus}
          />
          <a className={styles.skipLink} href="#main-content">
            {t("Skip to content")}
          </a>
          {topBar && (
            <div className={styles.windowTitlebar} data-window-drag="">
              {mobileNavigation
                ? mobileControl
                : sidebarCollapsed
                  ? expandControl
                  : collapseControl}
              <DesktopNavigation />
            </div>
          )}
          <div className={styles.shellBody}>
            <WorkbenchSidebar collapsed={sidebarCollapsed}>
              {titlebar === "integrated" && !inlineNavigation && (
                <div className={styles.desktopTitlebar} data-window-drag="">
                  {collapseControl}
                  <DesktopNavigation />
                </div>
              )}
              <header className={styles.sidebarHeader}>
                <Link
                  to="/"
                  className={styles.brand}
                  aria-label={t("Harness UI home")}
                >
                  {customLogo ? (
                    <img
                      src={customLogo}
                      alt=""
                      width={20}
                      height={20}
                      onError={() => setFailedLogoUrl(customLogo)}
                    />
                  ) : (
                    <Logo alt="" width={20} height={20} />
                  )}
                  <span>{brandName}</span>
                </Link>
                {!titlebar && (
                  <div className={styles.headerActions}>{collapseControl}</div>
                )}
              </header>
              {navigation(!mobileNavigation && !sidebarCollapsed)}
            </WorkbenchSidebar>
            <Sheet open={menu} onOpenChange={setMenu}>
              <SheetPopup
                id="workbench-navigation"
                ref={swipeMenuClosed}
                finalFocus={() => {
                  if (
                    location.key !== menuLocation.current &&
                    new URLSearchParams(location.search).get("compose") === "1"
                  )
                    return (
                      document.querySelector<HTMLElement>(
                        "[data-composer-host], [data-composer-editor]",
                      ) ?? mobileMenuButton.current
                    );
                  return mobileMenuButton.current;
                }}
                side="left"
                className={styles.mobileNavigation}
                closeProps={{
                  "aria-label": t("Close navigation"),
                  ...shortcutAttributes(t("Close navigation"), sidebarShortcut),
                  className: styles.mobileNavigationClose,
                }}
              >
                <header className={styles.mobileNavigationHeader}>
                  <SheetTitle>{activeSkin?.title ?? "Harness UI"}</SheetTitle>
                </header>
                {navigation(mobileNavigation && menu)}
              </SheetPopup>
            </Sheet>
            <div className={styles.workspace}>
              <main id="main-content" tabIndex={-1} className={styles.main}>
                <div
                  aria-hidden="true"
                  className={styles.feedbackTitlebar}
                  data-window-drag=""
                />
                <div className={styles.workbenchFeedback}>
                  <ConnectionNotice />
                  {status.access === "dangerous_bypass" && (
                    <div className={styles.notice}>
                      {t(
                        "Server login is disabled. Anyone who can reach this server can use it.",
                      )}
                    </div>
                  )}
                  {status.app?.candidate_error_message && (
                    <div role="alert" className={styles.notice}>
                      <details>
                        <summary>
                          {t(
                            "Settings couldn't be updated. Previous settings are still active.",
                          )}
                        </summary>
                        <p>{status.app.candidate_error_message}</p>
                      </details>
                      <Button
                        variant="ghost"
                        size="sm"
                        render={<Link to="/settings/diagnostics" />}
                      >
                        {t("Settings")}
                      </Button>
                    </div>
                  )}
                  <ErrorNotice
                    inline
                    error={statusQuery.error}
                    retry={() => void statusQuery.refetch()}
                  />
                </div>
                <NativeWorkspace
                  titlebarDrag={titlebar === "integrated"}
                  profile={
                    <>
                      <VoiceIndicator />
                      <AppHeaderActions />
                      <AppAttentionLink />
                      {status.features?.page_presence && (
                        <LivePeopleMenu
                          store={live.presenceStore}
                          sources={sources.data?.sources}
                        />
                      )}
                      {debug.enabled && (
                        <button
                          type="button"
                          className={styles.debugIndicator}
                          onClick={() => debug.setEnabled(false)}
                          title={t("Turn off Debug mode")}
                        >
                          <Bug size={14} />
                          {t("Debug")}
                        </button>
                      )}
                    </>
                  }
                  navigation={
                    topBar ? undefined : (
                      <>
                        {sidebarCollapsed && expandControl}
                        {mobileControl}
                        {inlineNavigation && <DesktopNavigation />}
                      </>
                    )
                  }
                  onFocus={setNativeFocus}
                  unauthorized={unauthorized}
                >
                  <Routes>
                    <Route
                      path="/bot"
                      element={
                        <BotPage
                          profile={profile}
                          unauthorized={unauthorized}
                        />
                      }
                    />
                    <Route
                      path="/memory"
                      element={
                        <MemoryPage
                          profile={profile}
                          unauthorized={unauthorized}
                        />
                      }
                    />
                    <Route
                      path="/computer"
                      element={
                        <ComputerPage
                          profile={profile}
                          unauthorized={unauthorized}
                        />
                      }
                    />
                    <Route
                      path={`/threads/${COMPUTER_THREAD_ID}`}
                      element={<Navigate to="/computer" replace />}
                    />
                    <Route path="/" element={newEntry} />
                    <Route path="/new" element={newEntry} />
                    <Route path="/drafts/:draftId" element={newEntry} />
                    <Route path="/drafts" element={<DraftsPage />} />
                    <Route
                      path="/threads/:threadId"
                      element={
                        <ConversationPage
                          profile={profile}
                          unauthorized={unauthorized}
                        />
                      }
                    />
                    <Route
                      path="/apps/:appId/:pageId/*"
                      element={<AppRoute />}
                    />
                    <Route path="/inbox" element={<InboxPage />} />
                    <Route path="/schedules" element={<SchedulesPage />} />
                    <Route
                      path="/schedules/:scheduleId"
                      element={<SchedulePage />}
                    />
                    <Route
                      path="/schedules/:scheduleId/runs/:occurrenceId"
                      element={
                        <ScheduledRunPage
                          profile={profile}
                          unauthorized={unauthorized}
                        />
                      }
                    />
                    <Route path="/usage" element={<UsagePage />} />
                    <Route path="/archived" element={<ArchivedPage />} />
                    <Route element={<SettingsLayout />}>
                      <Route path="/setup" element={<SetupPage />} />
                      <Route path="/projects" element={<ProjectsPage />} />
                      <Route
                        path="/projects/:projectId"
                        element={<ProjectPage />}
                      />
                      <Route
                        path="/settings"
                        element={
                          location.hash === "#browser" ? (
                            <Navigate
                              to="/settings/environments?tab=browser"
                              replace
                            />
                          ) : location.hash === "#bot" ? (
                            <Navigate to="/settings/bot" replace />
                          ) : location.hash === "#live" ? (
                            <Navigate to="/settings/voice" replace />
                          ) : location.hash === "#notifications" ? (
                            <Navigate to="/settings/notifications" replace />
                          ) : (
                            <LivePreferences
                              store={live.presenceStore}
                              profile={profile}
                              onUpdateProfile={updateProfile}
                            />
                          )
                        }
                      />
                      <Route
                        path="/settings/appearance"
                        element={
                          <LivePreferences
                            store={live.presenceStore}
                            profile={profile}
                            onUpdateProfile={updateProfile}
                          />
                        }
                      />
                      <Route
                        path="/settings/notifications"
                        element={
                          <LivePreferences
                            store={live.presenceStore}
                            profile={profile}
                            onUpdateProfile={updateProfile}
                          />
                        }
                      />
                      <Route
                        path="/settings/people"
                        element={<Navigate to="/settings#profile" replace />}
                      />
                      <Route
                        path="/settings/defaults"
                        element={<DefaultsPage />}
                      />
                      <Route
                        path="/settings/chats"
                        element={
                          location.hash === "#live" ? (
                            <Navigate to="/settings/voice" replace />
                          ) : (
                            <ChatsPage />
                          )
                        }
                      />
                      <Route path="/settings/voice" element={<ChatsPage />} />
                      <Route
                        path="/settings/bot"
                        element={<WorkspaceSettingsPage group="bot" />}
                      />
                      <Route
                        path="/settings/computer"
                        element={<WorkspaceSettingsPage group="computer" />}
                      />
                      <Route
                        path="/settings/apps"
                        element={<AppPluginsSettings />}
                      />
                      <Route
                        path="/settings/apps/:appId/:sectionId"
                        element={<AppRoute section />}
                      />
                      <Route
                        path="/settings/memory"
                        element={<MemorySettings />}
                      />
                      <Route
                        path="/settings/diagnostics"
                        element={
                          <DiagnosticsPage
                            notices={notices}
                            installedVersion={status.version}
                            disconnected={disconnected}
                            instance={
                              <>
                                <p>
                                  {t(
                                    status.features?.host_files
                                      ? "Computer sharing is on for this server."
                                      : "Computer sharing is off. Restart the server without --no-share-computer to turn it on.",
                                  )}
                                </p>
                                {status.features?.host_files &&
                                  !status.features?.host_git && (
                                    <p>
                                      {t(
                                        "Git is unavailable on this server. Files remains available.",
                                      )}
                                    </p>
                                  )}
                                {status.features?.host_files &&
                                  !status.features?.host_terminal && (
                                    <p>
                                      {t(
                                        "Terminals aren't supported on this server. POSIX support is required.",
                                      )}
                                    </p>
                                  )}
                              </>
                            }
                          />
                        }
                      />
                      <Route path="/settings/models" element={<ModelsPage />} />
                      <Route path="/settings/agents" element={<AgentsPage />} />
                      <Route
                        path="/settings/capabilities"
                        element={<Navigate to="/settings/agents" replace />}
                      />
                      <Route
                        path="/settings/environments"
                        element={<EnvironmentsPage />}
                      />
                      <Route
                        path="/settings/runtime"
                        element={
                          <Navigate
                            to="/settings/environments?tab=runtime"
                            replace
                          />
                        }
                      />
                      <Route
                        path="/settings/envd"
                        element={
                          <Navigate
                            to="/settings/environments?tab=runtime"
                            replace
                          />
                        }
                      />
                      <Route
                        path="/settings/connections"
                        element={<ConnectionsPage />}
                      />
                      <Route
                        path="/settings/resources"
                        element={
                          location.hash === "#browser" ? (
                            <Navigate
                              to="/settings/environments?tab=browser"
                              replace
                            />
                          ) : (
                            <SourcesPage />
                          )
                        }
                      />
                      <Route path="/settings/source" element={<SourcePage />} />
                      <Route
                        path="/settings/subscriptions"
                        element={
                          <Navigate
                            replace
                            to={{
                              pathname: settingsTabSections.accounts.path,
                              search: location.search,
                              hash: location.hash,
                            }}
                          />
                        }
                      />
                      <Route
                        path={settingsTabSections.accounts.path}
                        element={<AccountsPage />}
                      />
                      <Route
                        path="/settings/catalog"
                        element={<Navigate to="/settings/agents" replace />}
                      />
                    </Route>
                    <Route
                      path="*"
                      element={
                        <div className={styles.notFound}>
                          <Compass size={32} aria-hidden="true" />
                          <h2>{t("Page not found")}</h2>
                          <p>
                            {t(
                              "This address doesn't match a page in Harness UI.",
                            )}
                          </p>
                          <Button variant="outline" render={<Link to="/" />}>
                            {t("Go to home")}
                          </Button>
                        </div>
                      }
                    />
                  </Routes>
                </NativeWorkspace>
              </main>
            </div>
          </div>
        </div>
      )}
    </WorkbenchAppScope>
  );
  return (
    <SendShortcutContext value={status.app.send_shortcut}>
      {content}
    </SendShortcutContext>
  );
}

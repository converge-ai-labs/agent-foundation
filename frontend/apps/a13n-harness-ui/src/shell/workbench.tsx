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
import { BotComposerProvider, BotNavigation, BotPage, useBot } from "../bot";
import { BOT_THREAD_ID } from "../bot-identity";
import { useTranslation } from "../i18n";
import { UsagePage } from "../usage/page";
import { InboxPage } from "../inbox";
import { ModelsPage } from "../configuration/models";
import { VoicePage, VoiceIndicator } from "../voice";
import { useEffect, useRef, useState } from "react";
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
  Input,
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
  WorkspaceSettingsPage,
  MemorySettings,
  DiagnosticsPage,
  ConnectionsPage,
  AgentsPage,
  EnvironmentsPage,
} from "../configuration/settings";
import { SettingsNavigation } from "../configuration/settings-navigation";
import {
  UpdateNoticeIndicator,
  UpdateNoticeStrip,
  useUpdateNoticeState,
} from "../configuration/update-notices";
import noticeStyles from "../configuration/update-notices.module.css";
import { ProjectsPage, ProjectPage } from "../configuration/projects";
import { ErrorNotice, PageHeader } from "./ui";
import {
  SettingsChoice as ChoiceField,
  SettingsRow,
  SettingsSection,
} from "./settings";
import { useLiveWorkbench, type Profile } from "./presence";
import { SharedPointers } from "./shared-pointers";
import { ParticipantAvatars, ParticipantAvatar } from "./participant-avatars";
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

import { useDebug } from "./debug";
import { pageLink } from "./page-links";
import { readPreference, writePreference } from "./preferences";
import { WorkbenchSidebar } from "./sidebar";
import { useSwipeDismiss } from "./swipe-dismiss";
import { ConnectionNotice, useConnectivity } from "./connection";

const profileColors = [
  { value: "#64748b", label: "Slate" },
  { value: "#2563eb", label: "Blue" },
  { value: "#7c3aed", label: "Purple" },
  { value: "#059669", label: "Green" },
  { value: "#d97706", label: "Amber" },
].map((color) => ({
  ...color,
  icon: (
    <span
      aria-hidden="true"
      className={styles.colorSwatch}
      style={{ backgroundColor: color.value }}
    />
  ),
}));

export function Workbench(props: {
  status: Schema<"ListenerStatus">;
  forget: () => void;
  unauthorized: () => void;
}) {
  const statusQuery = useStatus();
  const status = statusQuery.data ?? props.status;
  return (
    <WorkbenchShortcutsContext value={status.app.shortcuts}>
      <ResultsProvider>
        <LiveThreadsProvider>
          <UnsentProvider>
            <BotComposerProvider>
              <ChatSearchProvider>
                <WorkbenchContent {...props} status={status} />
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
  const [displayName, setDisplayName] = useState(profile.display_name);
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
  const appPresentation = useNotifications()?.presentation;
  const content = (
    <WorkbenchAppScope
      activeThread={selectedThread.data?.thread}
      profile={profile}
      features={status.features ?? {}}
      isMobile={mobileNavigation}
    >
      <AppOverlays>{appPresentation}</AppOverlays>
      {location.pathname === "/live" ? (
        <VoicePage />
      ) : (
        <div className={styles.shell}>
          <SharedPointers
            socket={live.socket}
            presence={live.presence}
            focus={live.focus}
          />
          <a className={styles.skipLink} href="#main-content">
            {t("Skip to content")}
          </a>
          <WorkbenchSidebar collapsed={sidebarCollapsed}>
            <header className={styles.sidebarHeader}>
              <Link
                to="/"
                className={styles.brand}
                aria-label={t("Harness UI home")}
              >
                <Logo alt="" width={20} height={20} />
                <span>Harness</span>
              </Link>
              <div className={styles.headerActions}>
                <Button
                  ref={collapseButton}
                  variant="ghost"
                  size="icon-sm"
                  aria-label={t("Collapse navigation")}
                  {...shortcutAttributes(
                    t("Collapse navigation"),
                    sidebarShortcut,
                  )}
                  onClick={() => changeSidebar(true)}
                >
                  <SidebarSimple />
                </Button>
              </div>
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
                      "[data-composer-editor]",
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
                <SheetTitle>Harness UI</SheetTitle>
              </header>
              {navigation(mobileNavigation && menu)}
            </SheetPopup>
          </Sheet>
          <div className={styles.workspace}>
            <main id="main-content" tabIndex={-1} className={styles.main}>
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
                      render={<Link to="/settings" />}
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
                profile={
                  <>
                    <VoiceIndicator />
                    <AppHeaderActions />
                    <AppAttentionLink />
                    <ParticipantAvatars
                      participants={(live.presence?.participants ?? []).filter(
                        (participant) =>
                          !live.presence?.closed &&
                          participant.participant_id !==
                            live.presence?.participant_id &&
                          live.presence?.same_page_participant_ids?.includes(
                            participant.participant_id,
                          ),
                      )}
                      ownId={live.presence?.participant_id}
                      threadTitle={t("this page")}
                    />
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
                  <>
                    {sidebarCollapsed && (
                      <Button
                        ref={expandButton}
                        variant="ghost"
                        size="icon"
                        className={`${styles.expandNavigation} ${noticeStyles.indicatorButton}`}
                        aria-label={t("Expand navigation")}
                        aria-description={notices.indicator?.description}
                        {...shortcutAttributes(
                          t("Expand navigation"),
                          sidebarShortcut,
                        )}
                        onClick={() => changeSidebar(false)}
                      >
                        <SidebarSimple />
                        <UpdateNoticeIndicator indicator={notices.indicator} />
                      </Button>
                    )}
                    <Button
                      ref={mobileMenuButton}
                      variant="ghost"
                      size="icon"
                      className={`${styles.mobileMenu} ${noticeStyles.indicatorButton}`}
                      aria-label={t("Open navigation")}
                      aria-description={notices.indicator?.description}
                      {...shortcutAttributes(
                        t("Open navigation"),
                        sidebarShortcut,
                      )}
                      aria-haspopup="dialog"
                      aria-expanded={menu}
                      aria-controls={menu ? "workbench-navigation" : undefined}
                      onClick={openNavigation}
                    >
                      <List />
                      <UpdateNoticeIndicator indicator={notices.indicator} />
                    </Button>
                  </>
                }
                onFocus={setNativeFocus}
                unauthorized={unauthorized}
              >
                <Routes>
                  <Route
                    path="/bot"
                    element={
                      <BotPage profile={profile} unauthorized={unauthorized} />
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
                    path="/"
                    element={
                      checkingSetup ? (
                        <p role="status">{t("Checking setup\u2026")}</p>
                      ) : enterSetup ? (
                        <Navigate to="/setup" replace />
                      ) : eligibleAppHome ? (
                        <AppHome>{homeDraft}</AppHome>
                      ) : (
                        homeDraft
                      )
                    }
                  />
                  <Route
                    path="/new"
                    element={
                      <NewConversationPage
                        coordinatorByDefault={
                          status.app?.coordinator_by_default
                        }
                        profile={profile}
                        unauthorized={unauthorized}
                      />
                    }
                  />
                  <Route
                    path="/threads/:threadId"
                    element={
                      <ConversationPage
                        profile={profile}
                        unauthorized={unauthorized}
                      />
                    }
                  />
                  <Route path="/apps/:appId/:pageId/*" element={<AppRoute />} />
                  <Route path="/inbox" element={<InboxPage />} />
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
                          <Navigate to="/settings/chats#live" replace />
                        ) : (
                          <PreferencesPage />
                        )
                      }
                    />
                    <Route
                      path="/settings/appearance"
                      element={<Navigate to="/settings#appearance" replace />}
                    />
                    <Route
                      path="/settings/notifications"
                      element={
                        <Navigate to="/settings#notifications" replace />
                      }
                    />
                    <Route
                      path="/settings/people"
                      element={
                        <>
                          <PageHeader title={t("People & profile")} />{" "}
                          <div className={styles.stack}>
                            <SettingsSection title={t("Your profile")}>
                              <form
                                className={styles.profileForm}
                                onSubmit={(event) => {
                                  event.preventDefault();
                                  if (
                                    !displayName.trim() ||
                                    Array.from(displayName.trim()).length > 80
                                  )
                                    return;
                                  updateProfile({
                                    ...profile,
                                    display_name: displayName.trim(),
                                  });
                                }}
                              >
                                <SettingsRow
                                  label={t("Name")}
                                  controlId="workspace-display-name"
                                >
                                  <div className={styles.profileNameControl}>
                                    <Input
                                      aria-label={t("Your display name")}
                                      id="workspace-display-name"
                                      value={displayName}
                                      onChange={(event) =>
                                        setDisplayName(event.target.value)
                                      }
                                    />
                                    <Button
                                      aria-label={t("Save name")}
                                      type="submit"
                                      variant="outline"
                                      disabled={
                                        !displayName.trim() ||
                                        Array.from(displayName.trim()).length >
                                          80
                                      }
                                    >
                                      {t("Save")}
                                    </Button>
                                  </div>
                                </SettingsRow>
                              </form>
                              <ChoiceField
                                label={t("Color")}
                                value={profile.color}
                                onValueChange={(color) =>
                                  updateProfile({ ...profile, color })
                                }
                                options={profileColors.map((color) => ({
                                  ...color,
                                  label: t(color.label),
                                }))}
                              />
                              <SettingsRow label={t("Presence")}>
                                <span>{t(live.presenceState)}</span>
                              </SettingsRow>
                            </SettingsSection>
                            <SettingsSection title={t("People")}>
                              {live.presence?.participants.map(
                                (participant) => {
                                  const own =
                                    participant.participant_id ===
                                    live.presence?.participant_id;
                                  const samePage =
                                    live.presence?.same_page_participant_ids?.includes(
                                      participant.participant_id,
                                    );
                                  const href =
                                    participant.focus &&
                                    participant.availability === "available"
                                      ? pageLink(
                                          participant.focus,
                                          sources.data?.sources,
                                        )
                                      : undefined;
                                  return (
                                    <div
                                      className={styles.personRow}
                                      key={participant.participant_id}
                                    >
                                      <ParticipantAvatar
                                        participant={participant}
                                      />
                                      <div className={styles.personInfo}>
                                        <strong>
                                          {participant.display_name ||
                                            t("Anonymous")}
                                          {own && (
                                            <span className={styles.personYou}>
                                              {" "}
                                              - {t("You")}
                                            </span>
                                          )}
                                        </strong>
                                        <span>
                                          {t(
                                            participant.foreground
                                              ? "Active"
                                              : "Away",
                                          )}
                                          {samePage
                                            ? ` - ${t("This page")}`
                                            : ""}
                                        </span>
                                        {participant.unavailable_reason && (
                                          <span>
                                            {participant.unavailable_reason}
                                          </span>
                                        )}
                                      </div>
                                      {href && !own && !samePage && (
                                        <Button
                                          variant="ghost"
                                          size="sm"
                                          aria-label={t("Open page")}
                                          render={<Link to={href} />}
                                        >
                                          {t("Open")}
                                        </Button>
                                      )}
                                    </div>
                                  );
                                },
                              )}
                            </SettingsSection>
                          </div>
                        </>
                      }
                    />
                    <Route
                      path="/settings/chats"
                      element={<WorkspaceSettingsPage group="chats" />}
                    />
                    <Route
                      path="/settings/bot"
                      element={<WorkspaceSettingsPage group="bot" />}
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
                    <Route
                      path="/settings/models"
                      element={
                        <>
                          <ModelsPage />
                          <section id="accounts">
                            <AccountsPage />
                          </section>
                        </>
                      }
                    />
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
                      path="/settings/accounts"
                      element={
                        <Navigate
                          to={
                            "/settings/models" + location.search + "#accounts"
                          }
                          replace
                        />
                      }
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
      )}
    </WorkbenchAppScope>
  );
  return (
    <SendShortcutContext value={status.app.send_shortcut}>
      {content}
    </SendShortcutContext>
  );
}

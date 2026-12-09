import { AppAttentionLink } from "../app-plugins/slots";
import { AppearanceSettings } from "./appearance";
import type { RootSettingsGroup } from "./fields";
import { ConnectorsSection } from "../connectors/connections";
import { LanguageChoice } from "../i18n/language";
import { WebProvidersSection } from "./web-provider-list";
import { useTranslation } from "../i18n";
import { Trans } from "react-i18next";
import {
  SettingsChoice as ChoiceField,
  SettingsRow,
  SettingsSection,
} from "../shell/settings";
import { capabilityLabel } from "./capability-label";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Link,
  Navigate,
  Outlet,
  useLocation,
  useSearchParams,
} from "react-router";
import { useQuery } from "@tanstack/react-query";
import { Button, Input, Skeleton, Switch } from "a13n-ui";
import { debugShortcutLabel, useDebug } from "../shell/debug";
import {
  useSelectors,
  useSources,
  useStatus,
  useTransport,
} from "../transport/context";
import { result, type Schema } from "../transport/client";
import { ErrorNotice, PageHeader, Panel, SearchField } from "../shell/ui";
import {
  SourceDocument,
  SourcesPage,
  NewResourceButton,
  DraftLinks,
} from "./sources";
import type { ResourceKind } from "./documents";
import { InstallSettings } from "../shell/install";
import {
  setConfirmCloseInAppWindow,
  useConfirmCloseInAppWindow,
  useStandalone,
} from "../shell/exit-confirmation";
import { UpdateNotices, type UpdateNoticeState } from "./update-notices";
import { DevicesSection } from "./devices";
import { RuntimePage } from "./envd";
import { NotificationSettings } from "../shell/notifications";
import type { Profile } from "../shell/presence";
import layout from "./settings.module.css";
import { ForgetEnvironment } from "./forget-environment";
import styles from "../shell/workbench.module.css";
import environmentStyles from "./environments-page.module.css";

import { SettingsSaveDockContext } from "./settings-save-dock";
import editorStyles from "./resource-editor.module.css";

export const profileColors = [
  { value: "#64748b", label: "Slate" },
  { value: "#2563eb", label: "Blue" },
  { value: "#7c3aed", label: "Purple" },
  { value: "#059669", label: "Green" },
  { value: "#d97706", label: "Amber" },
].map((color) => ({
  ...color,
  icon: (
    <span
      className={styles.colorSwatch}
      style={{ background: color.value }}
      aria-hidden="true"
    />
  ),
}));

export function SettingsLayout() {
  const [bottomSlot, setBottomSlot] = useState<HTMLDivElement | null>(null);
  const [headerSlot, setHeaderSlotState] = useState<HTMLElement | null>(null);
  const setHeaderSlot = useCallback((slot: HTMLElement) => {
    setHeaderSlotState(slot);
  }, []);
  const clearHeaderSlot = useCallback((slot: HTMLElement) => {
    setHeaderSlotState((current) => (current === slot ? null : current));
  }, []);
  const slots = useMemo(
    () => ({ bottomSlot, headerSlot, setHeaderSlot, clearHeaderSlot }),
    [bottomSlot, headerSlot, setHeaderSlot, clearHeaderSlot],
  );
  return (
    <SettingsSaveDockContext value={slots}>
      <div className={styles.settingsLayout} data-harness-region="settings">
        <div className={`${styles.settingsContent} a13n-scrollbar`}>
          <Outlet />
        </div>
        <div ref={setBottomSlot} className={editorStyles.saveDockSlot} />
      </div>
    </SettingsSaveDockContext>
  );
}

function DebugModeSetting() {
  const { t } = useTranslation();
  const debug = useDebug();
  return (
    <details className={layout.disclosure}>
      <summary>{t("Developer")}</summary>
      <div className={styles.stack}>
        <SettingsSection variant="grouped">
          <SettingsRow
            label={t("Debug mode")}
            stackOnNarrow={false}
            controlId="debug-mode"
            description={
              <>
                {t(
                  "Show identifiers, raw payloads, events and token details across the app. Applies in this browser. Toggle anywhere with",
                )}{" "}
                <kbd className={styles.kbd}>{debugShortcutLabel()}</kbd>.
              </>
            }
          >
            <Switch
              id="debug-mode"
              checked={debug.enabled}
              onCheckedChange={(checked) => debug.setEnabled(checked)}
            />
          </SettingsRow>
        </SettingsSection>
      </div>
    </details>
  );
}

function AppWindowSettings() {
  const { t } = useTranslation();
  const confirmClose = useConfirmCloseInAppWindow();
  return (
    <SettingsSection title={t("App window")}>
      <SettingsRow
        label={t("Confirm before closing or reloading")}
        controlId="confirm-close-app-window"
        stackOnNarrow={false}
        description={t(
          "Ask for browser confirmation before closing or reloading this app window. The browser controls the dialog and may require prior interaction.",
        )}
      >
        <Switch
          id="confirm-close-app-window"
          checked={confirmClose}
          onCheckedChange={setConfirmCloseInAppWindow}
        />
      </SettingsRow>
    </SettingsSection>
  );
}

export function PreferencesPage({
  initialTab = "appearance",
  profile,
  onUpdateProfile,
  presenceState,
}: {
  initialTab?: "appearance" | "notifications";
  profile?: Profile;
  onUpdateProfile?: (next: Profile) => void;
  presenceState?: string;
}) {
  const { t } = useTranslation();
  const location = useLocation();
  const [params] = useSearchParams();
  const standalone = useStandalone();
  const profileSection = useRef<HTMLElement>(null);
  const tabParam = params.get("tab");
  const selectedTab =
    tabParam === "notifications" || tabParam === "appearance"
      ? tabParam
      : initialTab;
  const hasProfile = !!(profile && onUpdateProfile);
  useEffect(() => {
    if (
      selectedTab !== "appearance" ||
      location.hash !== "#profile" ||
      !hasProfile
    )
      return;
    profileSection.current?.scrollIntoView?.({ block: "start" });
    profileSection.current
      ?.querySelector<HTMLInputElement>("#workspace-display-name")
      ?.focus({ preventScroll: true });
  }, [selectedTab, location.hash, location.key, hasProfile]);
  const [displayName, setDisplayName] = useState(profile?.display_name ?? "");
  useEffect(() => {
    if (profile?.display_name !== undefined)
      setDisplayName(profile.display_name);
  }, [profile?.display_name]);

  const commitDisplayName = () => {
    if (!profile || !onUpdateProfile) return;
    const trimmed = displayName.trim();
    if (!trimmed || Array.from(trimmed).length > 80) {
      setDisplayName(profile.display_name);
      return;
    }
    if (trimmed !== profile.display_name) {
      onUpdateProfile({ ...profile, display_name: trimmed });
    }
  };

  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Preferences")}
        description={t("Applies in this browser.")}
      />
      <nav
        className={`${layout.tabs} a13n-scrollbar`}
        aria-label={t("Preference sections")}
      >
        {[
          ["appearance", t("Appearance & profile"), "/settings"],
          ["notifications", t("Notifications"), "/settings/notifications"],
        ].map(([value, label, to]) => (
          <Link
            key={value}
            to={to}
            aria-current={selectedTab === value ? "page" : undefined}
          >
            {label}
          </Link>
        ))}
      </nav>
      {selectedTab === "appearance" && (
        <>
          <SettingsSection title={t("Language")}>
            <LanguageChoice settingsRow />
          </SettingsSection>
          <section id="appearance">
            <AppearanceSettings />
          </section>
          {standalone && <AppWindowSettings />}
          {profile && onUpdateProfile && (
            <section id="profile" ref={profileSection}>
              <SettingsSection
                title={t("Your display identity")}
                description={t(
                  "Shown to other people connected to this workspace from this browser.",
                )}
              >
                <form
                  className={styles.profileForm}
                  onSubmit={(event) => {
                    event.preventDefault();
                    commitDisplayName();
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
                        onChange={(event) => setDisplayName(event.target.value)}
                        onBlur={commitDisplayName}
                      />
                    </div>
                  </SettingsRow>
                </form>
                <ChoiceField
                  label={t("Color")}
                  value={profile.color}
                  onValueChange={(color) =>
                    onUpdateProfile({ ...profile, color })
                  }
                  options={profileColors.map((color) => ({
                    ...color,
                    label: t(color.label),
                  }))}
                />
                {presenceState && (
                  <SettingsRow label={t("Presence")}>
                    <span>{t(presenceState)}</span>
                  </SettingsRow>
                )}
              </SettingsSection>
            </section>
          )}
        </>
      )}
      {selectedTab === "notifications" && (
        <>
          <section id="notifications">
            <NotificationSettings embedded />
          </section>
          <section id="device-app">
            <InstallSettings />
          </section>
        </>
      )}
    </div>
  );
}

function WorkspaceOptions({ group }: { group: RootSettingsGroup }) {
  const { t } = useTranslation();
  const sources = useSources();
  const root = sources.data?.sources.find(
    (item) => item.resource_kind === "root",
  );
  return (
    <>
      <ErrorNotice error={sources.error} />
      {sources.isPending ? (
        <Skeleton className="h-80 w-full" />
      ) : root ? (
        <div className={layout.formWidth}>
          <SourceDocument
            key={root.relative_path}
            path={root.relative_path}
            group={group}
            title={null}
            embedded
          />
        </div>
      ) : (
        <Panel title={t("Set up your workspace")}>
          <p>{t("Add an agent to get started.")}</p>
          <Link to="/setup">{t("Start setup")}</Link>
        </Panel>
      )}
    </>
  );
}

export function DefaultsPage() {
  const { t } = useTranslation();
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Defaults")}
        description={t(
          "Starting settings for new chats unless a project overrides them.",
        )}
      />
      <WorkspaceOptions group="defaults" />
    </div>
  );
}

export function ChatsPage({
  initialTab = "behavior",
}: {
  initialTab?: "behavior" | "voice" | "shortcuts";
}) {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const tabParam = params.get("tab");
  const selectedTab =
    tabParam === "behavior" || tabParam === "voice" || tabParam === "shortcuts"
      ? tabParam
      : initialTab;
  const group: RootSettingsGroup =
    selectedTab === "voice"
      ? "voice"
      : selectedTab === "shortcuts"
        ? "shortcuts"
        : "chats";
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Chats")}
        description={t("Shared chat behavior, voice, and workbench shortcuts.")}
      />
      <nav
        className={`${layout.tabs} a13n-scrollbar`}
        aria-label={t("Chat sections")}
      >
        {[
          ["behavior", t("Behavior"), "/settings/chats"],
          ["voice", t("Voice"), "/settings/voice"],
          [
            "shortcuts",
            t("Workbench shortcuts"),
            "/settings/chats?tab=shortcuts",
          ],
        ].map(([value, label, to]) => (
          <Link
            key={value}
            to={to}
            aria-current={selectedTab === value ? "page" : undefined}
          >
            {label}
          </Link>
        ))}
      </nav>
      <WorkspaceOptions group={group} />
    </div>
  );
}

export function WorkspaceSettingsPage({ group }: { group: "chats" | "bot" }) {
  const { t } = useTranslation();
  return (
    <div className={layout.collectionPage}>
      <PageHeader title={group === "chats" ? t("Chats") : t("Bot")} />
      <WorkspaceOptions group={group} />
    </div>
  );
}

export function MemorySettings() {
  const { t } = useTranslation();
  const status = useStatus(5000);
  const memory = status.data?.app.memory_organization;
  const memoryAvailability = {
    ready: "Ready when changed files are eligible",
    disabled: "Disabled",
    model_not_configured:
      "Choose an organization model to enable background requests",
    webui_only: "Available in WebUI only",
    configuration_unavailable: "Configuration unavailable",
  };
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Memory")}
        actions={
          memory?.memory_enabled && <Link to="/memory">{t("Open memory")}</Link>
        }
      />
      <WorkspaceOptions group="memory" />
      {memory && (
        <SettingsSection
          variant="grouped"
          title={t("Memory organization status")}
        >
          <p role="status" className={styles.fieldGroup}>
            {(memory.active_scopes?.length ?? 0) > 0
              ? t("Organizing: {{scopes}}", {
                  scopes: memory.active_scopes?.join(", "),
                })
              : t(memoryAvailability[memory.availability])}
            {memory.last_outcome &&
              ` - ${t("Last outcome: {{outcome}}", { outcome: memory.last_outcome.replaceAll("_", " ") })}`}
            {` - ${t("{{attempts}} attempts - {{requests}} model requests", { attempts: memory.attempts ?? 0, requests: memory.requests ?? 0 })}`}
            {` - ${t("{{input}} input / {{output}} output tokens", { input: memory.input_tokens ?? 0, output: memory.output_tokens ?? 0 })}`}
          </p>
        </SettingsSection>
      )}
    </div>
  );
}

export function DiagnosticsPage({
  instance,
  notices,
  installedVersion,
  disconnected,
}: {
  instance: React.ReactNode;
  notices: UpdateNoticeState;
  installedVersion: string;
  disconnected: boolean;
}) {
  const { t } = useTranslation();
  const status = useStatus();
  const candidateError = status.data?.app.candidate_error_message;
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Health & updates")}
        description={t("Setup readiness, server diagnostics, and updates.")}
      />
      <SettingsSection title={t("Setup and configuration health")}>
        <SettingsRow
          label={t("Guided setup")}
          description={t("Run setup and environment readiness checks.")}
        >
          <Link to="/setup">{t("Guided setup and environment checks")}</Link>
        </SettingsRow>
        {candidateError && (
          <SettingsRow
            label={t("Configuration update error")}
            description={candidateError}
          >
            <Link to="/settings/resources">
              {t("Open configuration files")}
            </Link>
          </SettingsRow>
        )}
        {[
          ...(status.data?.app.capability_warnings ?? []),
          ...(status.data?.app.content_plugin_diagnostics ?? []),
        ].map((message) => (
          <p key={message} className={styles.fieldGroup}>
            {message}
          </p>
        ))}
        <AppAttentionLink always />
      </SettingsSection>
      <SettingsSection title={t("Server capabilities")}>
        <div className={styles.fieldGroup}>{instance}</div>
      </SettingsSection>
      <UpdateNotices
        notices={notices}
        installedVersion={installedVersion}
        disconnected={disconnected}
      />
      <DebugModeSetting />
    </div>
  );
}

export function AgentsPage() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const selectedTab = params.get("tab") === "policies" ? "policies" : "agents";
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Agents")}
        description={t(
          "Configure Harness agents, external ACP agents, and creation policies.",
        )}
        actions={
          selectedTab === "agents" ? (
            <Button
              variant="outline"
              render={<Link to="/setup?wizard=1&from=agents" />}
            >
              {t("Guided setup")}
            </Button>
          ) : undefined
        }
      />
      <nav
        className={`${layout.tabs} a13n-scrollbar`}
        aria-label={t("Agent sections")}
      >
        {[
          ["agents", t("Agents"), "/settings/agents"],
          [
            "policies",
            t("Policies & execution"),
            "/settings/agents?tab=policies",
          ],
        ].map(([value, label, to]) => (
          <Link
            key={value}
            to={to}
            aria-current={selectedTab === value ? "page" : undefined}
          >
            {label}
          </Link>
        ))}
      </nav>
      {selectedTab === "agents" ? (
        <>
          <SourcesPage
            kinds={["agent", "acp_agent"]}
            headingLevel={2}
            title={t("Configured agents")}
          />
          <details className={layout.disclosure}>
            <summary>
              <span>{t("Installed capabilities")}</span>
              <small>{t("Read-only catalog available to native agents")}</small>
            </summary>
            <InstalledCatalog kind="capability" />
          </details>
        </>
      ) : (
        <WorkspaceOptions group="agents" />
      )}
    </div>
  );
}

export function ConnectionsPage() {
  const { t } = useTranslation();
  const [params] = useSearchParams();
  const rawTab = params.get("tab") ?? "connectors";
  const selectedTab = [
    "connectors",
    "mcp",
    "web-providers",
    "plugins",
  ].includes(rawTab)
    ? rawTab
    : "connectors";
  return (
    <div className={layout.collectionPage}>
      <PageHeader
        title={t("Connections")}
        description={t("Tools and services your agents can use.")}
      />
      <nav
        className={`${layout.tabs} a13n-scrollbar`}
        aria-label={t("Connection sections")}
      >
        {[
          ["connectors", t("Connectors")],
          ["mcp", t("MCP servers")],
          ["web-providers", t("Web providers")],
          ["plugins", t("Plugins")],
        ].map(([value, label]) => (
          <Link
            key={value}
            to={
              value === "connectors"
                ? "/settings/connections"
                : `/settings/connections?tab=${value}`
            }
            aria-current={selectedTab === value ? "page" : undefined}
          >
            {label}
          </Link>
        ))}
      </nav>
      {selectedTab === "connectors" && <ConnectorsSection />}
      {selectedTab === "mcp" && (
        <SourcesPage
          kinds={["mcp_server"]}
          headingLevel={2}
          title={t("MCP servers")}
          description={t("Defined in configuration files, selected per Agent.")}
        />
      )}
      {selectedTab === "web-providers" && <WebProvidersSection />}
      {selectedTab === "plugins" && (
        <>
          <SourcesPage
            kinds={["harness_plugin"]}
            headingLevel={2}
            title={t("Plugins")}
            description={t(
              "Configured plugin instances. Select them in Defaults or per Agent.",
            )}
          />
          <details className={layout.disclosure}>
            <summary>
              <span>{t("Installed plugins")}</span>
              <small>
                {t("Create a configuration from an installed plugin")}
              </small>
            </summary>
            <InstalledCatalog kind="harness_plugin" />
          </details>
        </>
      )}
      <p className={layout.hint}>
        <Trans
          i18nKey="Manage default connections for new chats in <defaults>Defaults</defaults>."
          components={{
            defaults: (
              <Link
                className="underline underline-offset-2"
                to="/settings/defaults"
              />
            ),
          }}
        />
      </p>
    </div>
  );
}

export function EnvironmentsPage() {
  const { t } = useTranslation();
  const selectors = useSelectors();
  const sources = useSources();
  const [params] = useSearchParams();
  const tab = params.get("tab") ?? "runtime";
  if (tab === "local") return <Navigate to="/settings/defaults" replace />;
  const selectedTab = ["runtime", "devices", "profiles", "browser"].includes(
    tab,
  )
    ? tab
    : "runtime";
  return (
    <div className={environmentStyles.page}>
      <PageHeader
        title={t("Environments")}
        description={t(
          "Manage local runtime, remote devices, profiles, and Host browser.",
        )}
      />
      <nav
        className={`${layout.tabs} a13n-scrollbar`}
        aria-label={t("Environment sections")}
      >
        {[
          ["runtime", t("Local runtime")],
          ["devices", t("Devices")],
          ["profiles", t("Profiles & extensions")],
          ["browser", t("Host browser")],
        ].map(([value, label]) => (
          <Link
            key={value}
            to={`/settings/environments?tab=${value}`}
            aria-current={selectedTab === value ? "page" : undefined}
          >
            {label}
          </Link>
        ))}
      </nav>
      <ErrorNotice errors={[selectors.error, sources.error]} />
      {selectedTab === "runtime" && <RuntimePage embedded />}
      {selectedTab === "devices" && <DevicesSection />}
      {selectedTab === "profiles" && (
        <>
          <section
            className={styles.stack}
            aria-labelledby="local-execution-profiles"
          >
            <div className={environmentStyles.sectionHeader}>
              <h2 id="local-execution-profiles">{t("Local profiles")}</h2>
              <NewResourceButton
                kind="environment_profile"
                label={t("Add local profile")}
                variant="outline"
              />
            </div>
            <p className={layout.hint}>
              {t("Choose full access or a sandbox for local work.")}
            </p>
            <DraftLinks kinds={["environment_profile"]} />
            {selectors.isPending && <Skeleton className="h-32 w-full" />}
            <div className={styles.resourceList}>
              {selectors.data?.environments.map((item) => {
                const source = sources.data?.sources.find(
                  (source) =>
                    source.resource_kind === "environment_profile" &&
                    source.resource_ids.includes(item.profile_id),
                );
                const content = (
                  <>
                    <div>
                      <strong>{item.name}</strong>
                      <small>{item.description}</small>
                    </div>
                    <span>
                      {item.mode === "full-control"
                        ? t("Full control")
                        : item.mode === "sandbox"
                          ? t("Sandbox")
                          : item.provider_key}
                    </span>
                    <small>
                      {item.release_owned ? t("Built in") : t("Configured")}
                    </small>
                  </>
                );
                return source ? (
                  <div key={item.profile_id} className={styles.resourceRow}>
                    <Link
                      className={environmentStyles.profileLink}
                      to={`/settings/source?path=${encodeURIComponent(source.relative_path)}`}
                    >
                      {content}
                    </Link>
                    {!item.release_owned &&
                      source.resource_ids.length === 1 && (
                        <ForgetEnvironment
                          path={source.relative_path}
                          name={item.name}
                          resourceId={item.profile_id}
                        />
                      )}
                  </div>
                ) : (
                  <div key={item.profile_id} className={styles.resourceRow}>
                    {content}
                  </div>
                );
              })}
            </div>
          </section>
          <details className={layout.disclosure}>
            <summary>
              <span>{t("Environment providers")}</span>
              <small>{t("Create a profile from an installed provider")}</small>
            </summary>
            <InstalledCatalog kind="environment_provider" />
          </details>
          <SourcesPage
            kinds={["environment_run_extension"]}
            headingLevel={2}
            title={t("Run extensions")}
            description={t(
              "Extra features for runs. Choose them in project or global defaults.",
            )}
          />
        </>
      )}
      {selectedTab === "browser" &&
        sources.data?.sources
          .filter((item) => item.resource_kind === "root")
          .map((root) => (
            <SourceDocument
              key={root.relative_path}
              path={root.relative_path}
              title={null}
              embedded
              section="browser"
            />
          ))}
    </div>
  );
}

export function InstalledCatalog({
  kind,
}: {
  kind: Schema<"CatalogReference">["kind"];
}) {
  const { t } = useTranslation();
  const { client } = useTransport();
  const [search, setSearch] = useState("");
  const catalog = useQuery({
    queryKey: ["catalog"],
    queryFn: ({ signal }) => result(client.GET("/api/catalog", { signal })),
  });
  const available = catalog.data?.filter((item) => item.kind === kind);
  const catalogCopy =
    kind === "capability"
      ? {
          search: t("Search installed capabilities"),
          noMatch: t("No matching installed capabilities."),
          empty: t("No installed capabilities."),
        }
      : kind === "environment_provider"
        ? {
            search: t("Search installed environment providers"),
            noMatch: t("No matching installed environment providers."),
            empty: t("No installed environment providers."),
          }
        : {
            search: t("Search installed plugins"),
            noMatch: t("No matching installed plugins."),
            empty: t("No installed plugins."),
          };
  const items = available?.filter((item) =>
    `${item.key} ${item.kind === "capability" ? capabilityLabel(item.key, t) : ""} ${item.distribution_name ?? ""}`
      .toLowerCase()
      .includes(search.toLowerCase()),
  );
  const resource: ResourceKind | undefined =
    kind === "environment_provider"
      ? "environment_profile"
      : kind === "harness_plugin"
        ? "harness_plugin"
        : undefined;
  return (
    <div className={styles.stack}>
      <ErrorNotice error={catalog.error} retry={() => void catalog.refetch()} />
      {!!available?.length && (
        <SearchField
          label={catalogCopy.search}
          value={search}
          onChange={setSearch}
        />
      )}
      {catalog.isPending && <Skeleton className="h-32 w-full" />}
      <div className={styles.resourceList}>
        {items?.map((item) => (
          <div className={styles.resourceRow} key={`${item.kind}:${item.key}`}>
            <div>
              <strong>
                {item.kind === "capability"
                  ? capabilityLabel(item.key, t)
                  : item.key}
              </strong>
              <small>
                {item.distribution_name ??
                  (item.source === "pydantic" ? t("Built-in") : item.source)}
                {item.distribution_version
                  ? ` - ${item.distribution_version}`
                  : ""}
              </small>
            </div>
            {!item.configurable ? (
              <span className={layout.hint}>{t("No setup form")}</span>
            ) : resource ? (
              <NewResourceButton
                kind={resource}
                label={t("Configure")}
                variant="outline"
                initial={{
                  [kind === "environment_provider"
                    ? "provider_key"
                    : "plugin_key"]: item.key,
                }}
              />
            ) : (
              <span className={layout.hint}>{t("Available to agents")}</span>
            )}
          </div>
        ))}
      </div>
      {items?.length === 0 && (
        <p className={layout.hint}>
          {available?.length ? catalogCopy.noMatch : catalogCopy.empty}
        </p>
      )}
    </div>
  );
}

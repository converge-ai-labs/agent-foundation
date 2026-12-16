import { AppSettingsLinks } from "../app-plugins/slots";
import { Fragment, useContext } from "react";
import { useTranslation } from "../i18n";
import { Link, useLocation } from "react-router";
import {
  ArrowLeft,
  ChatCircle,
  Brain,
  Robot,
  SlidersHorizontal,
  Faders,
  HeadCircuit,
  Cube,
  Key,
  Monitor,
  Plug,
  PuzzlePiece,
  FileCode,
  Heartbeat,
} from "@phosphor-icons/react";
import { useSources } from "../transport/context";
import { DraftContext, isDraftDirty, useDraftStoreVersion } from "./drafts";
import { readDocument } from "./documents";
import { resourceOwnership, summarizeRootDraftChanges } from "./routes";
import {
  findSettingsTabSection,
  resolveSettingsTab,
  settingsTabSections,
} from "./settings-tabs";
import styles from "../shell/workbench.module.css";
import layout from "./settings.module.css";
import {
  UpdateNoticeIndicator,
  type UpdateNoticeState,
} from "./update-notices";
import noticeStyles from "./update-notices.module.css";

export function SettingsNavigation({
  backTo,
  updateIndicator,
}: {
  backTo: string;
  updateIndicator: UpdateNoticeState["indicator"];
}) {
  const { t } = useTranslation();
  const groups = [
    {
      label: t("Personal"),
      items: [
        {
          path: settingsTabSections.preferences.path,
          label: t("Preferences"),
          icon: SlidersHorizontal,
        },
      ],
    },
    {
      label: t("Workspace"),
      items: [
        { path: "/settings/defaults", label: t("Defaults"), icon: Faders },
        {
          path: settingsTabSections.chats.path,
          label: t("Chats"),
          icon: ChatCircle,
        },
        { path: "/settings/bot", label: t("Bot"), icon: Robot },
        { path: "/settings/computer", label: t("Computer"), icon: Monitor },
        { path: "/settings/memory", label: t("Memory"), icon: Brain },
      ],
    },
    {
      label: t("Resources"),
      items: [
        {
          path: settingsTabSections.agents.path,
          label: t("Agents"),
          icon: HeadCircuit,
        },
        {
          path: settingsTabSections.models.path,
          label: t("Models"),
          icon: Cube,
        },
        {
          path: settingsTabSections.accounts.path,
          label: t("Accounts & keys"),
          icon: Key,
        },
        {
          path: settingsTabSections.connections.path,
          label: t("Connections"),
          icon: Plug,
        },
        {
          path: settingsTabSections.environments.path,
          label: t("Environments"),
          icon: Monitor,
        },
      ],
    },
    {
      label: t("Apps"),
      items: [
        { path: "/settings/apps", label: t("App Plugins"), icon: PuzzlePiece },
      ],
      appGroup: true,
    },
    {
      label: t("System"),
      items: [
        {
          path: "/settings/diagnostics",
          label: t("Health & updates"),
          icon: Heartbeat,
        },
        {
          path: "/settings/resources",
          label: t("Configuration files"),
          icon: FileCode,
        },
      ],
    },
  ];
  const location = useLocation();
  const sources = useSources();
  const drafts = useContext(DraftContext);
  useDraftStoreVersion();
  const path = new URLSearchParams(location.search).get("path") ?? "";
  const source = sources.data?.sources.find(
    (item) => item.relative_path === path,
  );
  const sourceKind =
    source?.resource_kind ??
    String(readDocument(drafts.get(path)?.content ?? "")?.get("kind") ?? "");
  const sourceSection = resourceOwnership(sourceKind).navPath;
  const root = sources.data?.sources.find(
    (item) => item.resource_kind === "root",
  );
  const rootDraft = root ? drafts.get(root.relative_path) : undefined;
  const dirtyNavPaths = new Set(
    isDraftDirty(rootDraft)
      ? summarizeRootDraftChanges(rootDraft.base, rootDraft.content).navPaths
      : [],
  );
  const activeSection = findSettingsTabSection(location.pathname);
  const activeTab =
    activeSection && resolveSettingsTab(activeSection, location);
  const activeRoutePath = activeSection?.path ?? location.pathname;

  return (
    <div className={styles.settingsNavigation}>
      <Link className={styles.backToChats} to={backTo}>
        <ArrowLeft size={16} />
        {t("Back to chats")}
      </Link>
      <nav
        className={`${styles.settingsNav} a13n-scrollbar`}
        aria-label={t("Settings sections")}
      >
        {groups.map((group) => (
          <div key={group.label} className={layout.navGroup}>
            <p>{group.label}</p>
            {group.items.map(({ path, label, icon: Icon }) => {
              const active =
                activeRoutePath === "/settings/source"
                  ? sourceSection === path
                  : activeRoutePath === path ||
                    (path !== "/settings" &&
                      path !== "/settings/apps" &&
                      activeRoutePath.startsWith(`${path}/`));
              const expanded = activeSection?.path === path;
              const rowClass = expanded
                ? layout.activeSection
                : active
                  ? styles.activeNav
                  : styles.navLink;
              const diagnostics = path === "/settings/diagnostics";
              const hasUnsaved = dirtyNavPaths.has(path);
              const descriptionParts = [
                diagnostics ? updateIndicator?.description : undefined,
                hasUnsaved ? t("Unsaved changes") : undefined,
              ].filter(Boolean);
              return (
                <Fragment key={path}>
                  <Link
                    to={path}
                    aria-current={active && !expanded ? "page" : undefined}
                    aria-description={
                      descriptionParts.length
                        ? descriptionParts.join(". ")
                        : undefined
                    }
                    className={`${rowClass}${diagnostics || hasUnsaved ? ` ${noticeStyles.indicatorRow}` : ""}`}
                  >
                    <Icon
                      aria-hidden="true"
                      size={18}
                      weight={active ? "duotone" : "regular"}
                    />
                    {label}
                    {hasUnsaved && (
                      <span className={layout.unsavedDot} aria-hidden="true" />
                    )}
                    {diagnostics && (
                      <UpdateNoticeIndicator indicator={updateIndicator} />
                    )}
                  </Link>
                  {expanded && (
                    <ul
                      className={layout.navTabs}
                      aria-label={t(activeSection.label)}
                    >
                      {activeSection.tabs.map(({ key, label, to }) => (
                        <li key={key}>
                          <Link
                            to={to}
                            className={
                              key === activeTab
                                ? styles.activeNav
                                : styles.navLink
                            }
                            aria-current={
                              key === activeTab ? "page" : undefined
                            }
                          >
                            {t(label)}
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </Fragment>
              );
            })}
            {group.appGroup && <AppSettingsLinks />}
          </div>
        ))}
      </nav>
    </div>
  );
}

import { AppSettingsLinks } from "../app-plugins/slots";
import { useContext } from "react";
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
        { path: "/settings", label: t("Preferences"), icon: SlidersHorizontal },
      ],
    },
    {
      label: t("Workspace"),
      items: [
        { path: "/settings/defaults", label: t("Defaults"), icon: Faders },
        { path: "/settings/chats", label: t("Chats"), icon: ChatCircle },
        { path: "/settings/bot", label: t("Bot"), icon: Robot },
        { path: "/settings/memory", label: t("Memory"), icon: Brain },
      ],
    },
    {
      label: t("Resources"),
      items: [
        { path: "/settings/agents", label: t("Agents"), icon: HeadCircuit },
        { path: "/settings/models", label: t("Models"), icon: Cube },
        {
          path: "/settings/accounts",
          label: t("Accounts & keys"),
          icon: Key,
        },
        { path: "/settings/connections", label: t("Connections"), icon: Plug },
        {
          path: "/settings/environments",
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
  const activeRoutePath =
    location.pathname === "/settings/notifications" ||
    location.pathname === "/settings/appearance"
      ? "/settings"
      : location.pathname === "/settings/voice"
        ? "/settings/chats"
        : location.pathname;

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
              const diagnostics = path === "/settings/diagnostics";
              const hasUnsaved = dirtyNavPaths.has(path);
              const descriptionParts = [
                diagnostics ? updateIndicator?.description : undefined,
                hasUnsaved ? t("Unsaved changes") : undefined,
              ].filter(Boolean);
              return (
                <Link
                  key={path}
                  to={path}
                  aria-current={active ? "page" : undefined}
                  aria-description={
                    descriptionParts.length
                      ? descriptionParts.join(". ")
                      : undefined
                  }
                  className={`${active ? styles.activeNav : styles.navLink}${diagnostics || hasUnsaved ? ` ${noticeStyles.indicatorRow}` : ""}`}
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
              );
            })}
            {group.appGroup && <AppSettingsLinks />}
          </div>
        ))}
      </nav>
    </div>
  );
}

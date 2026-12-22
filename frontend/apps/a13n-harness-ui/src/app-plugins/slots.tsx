import { createPortal } from "react-dom";
import { type ReactNode } from "react";
import { Link, NavLink, useParams } from "react-router";
import { Button } from "a13n-ui";
import { PuzzlePiece, WarningCircle } from "@phosphor-icons/react";
import { useTranslation } from "../i18n";
import { PageHeader } from "../shell/ui";
import row from "../shell/navigation-row.module.css";
import shell from "../shell/workbench.module.css";
import { appText, type AppCard } from "./contract";
import { AppSlot, useAppRegistry } from "./registry";
import { useAppearance } from "../appearance/react";
import { DefaultCompanion } from "../shell/companion";
import { AppSlotIcon } from "./slot-icon";
import styles from "./slots.module.css";

export function AppSidebarItems() {
  const { apps } = useAppRegistry();
  const { i18n } = useTranslation();
  const language = i18n.resolvedLanguage ?? "en";
  return apps.map((app) => {
    const links = (app.contribution.sidebarItems ?? []).map(
      ({ pageId, label, icon, badge: Badge }) => {
        const page = app.contribution.pages!.find(({ id }) => id === pageId)!;
        return (
          <AppSlot key={pageId} app={app} slot={`sidebar:${pageId}`}>
            <NavLink
              to={`/apps/${app.entry.app_id}/${pageId}`}
              className={`${row.row} ${styles.sidebarLink}`}
            >
              <AppSlotIcon
                app={app}
                slot={`sidebar:${pageId}`}
                icon={icon ?? page.icon}
              />
              <span className={styles.navLabel}>
                {appText(label ?? page.label, language)}
              </span>
              {Badge && (
                <span className={styles.badge}>
                  <Badge />
                </span>
              )}
            </NavLink>
          </AppSlot>
        );
      },
    );
    if (links.length <= 1)
      return (
        <div key={app.entry.app_id} className={styles.sidebarGroup}>
          {links}
        </div>
      );
    return (
      <details key={app.entry.app_id} className={styles.sidebarGroup} open>
        <summary className={row.row}>{app.entry.name}</summary>
        <div className={styles.sidebarChildren}>{links}</div>
      </details>
    );
  });
}
export function AppUnavailable({ children }: { children?: ReactNode }) {
  const { t } = useTranslation();
  return (
    <div className={styles.unavailable}>
      <PageHeader
        title={t("App view unavailable")}
        description={t(
          "The App did not provide this view or could not display it.",
        )}
      />
      <Button variant="outline" size="sm" render={<Link to="/settings/apps" />}>
        {t("Open App Plugins")}
      </Button>
      {children}
    </div>
  );
}
export function AppRoute({ section = false }: { section?: boolean }) {
  const { appId, pageId, sectionId } = useParams();
  const { apps, records } = useAppRegistry();
  const { t } = useTranslation();
  const app = apps.find(({ entry }) => entry.app_id === appId);
  const view = (
    section ? app?.contribution.settings : app?.contribution.pages
  )?.find(({ id }) => id === (section ? sectionId : pageId));
  if (!app || !view)
    return appId && records.get(appId)?.state === "loading" ? (
      <p className={styles.unavailable} role="status">
        {t("Loading App…")}
      </p>
    ) : (
      <AppUnavailable />
    );
  const View = view.component;
  return (
    <AppSlot
      app={app}
      slot={`${section ? "settings" : "page"}:${view.id}`}
      fallback={<AppUnavailable />}
    >
      <View />
    </AppSlot>
  );
}
export function AppSettingsLinks() {
  const { apps } = useAppRegistry();
  const { i18n } = useTranslation();
  return apps.flatMap((app) =>
    (app.contribution.settings ?? []).map((section) => (
      <AppSlot
        key={`${app.entry.app_id}/${section.id}`}
        app={app}
        slot={`settings-link:${section.id}`}
      >
        <NavLink
          end
          className={({ isActive }) =>
            isActive ? shell.activeNav : shell.navLink
          }
          to={`/settings/apps/${app.entry.app_id}/${section.id}`}
        >
          <AppSlotIcon
            app={app}
            slot={`settings:${section.id}`}
            icon={section.icon}
          />
          {appText(section.label, i18n.resolvedLanguage ?? "en")}
        </NavLink>
      </AppSlot>
    )),
  );
}
export function AppHeaderActions() {
  const { apps } = useAppRegistry();
  const { i18n } = useTranslation();
  const actions = apps.flatMap((app) =>
    (app.contribution.headerActions ?? []).map((action) => (
      <AppSlot
        key={`${app.entry.app_id}/${action.id}`}
        app={app}
        slot={`header:${action.id}`}
      >
        <div
          role="group"
          aria-label={appText(action.label, i18n.resolvedLanguage ?? "en")}
        >
          <action.component />
        </div>
      </AppSlot>
    )),
  );
  return (
    actions.length > 0 && <div className={styles.headerActions}>{actions}</div>
  );
}
export function AppOverlays({
  children,
  companionAnchor,
}: {
  children?: ReactNode;
  companionAnchor?: (element: HTMLElement | null) => void;
}) {
  const { apps, issues } = useAppRegistry();
  const { appearance } = useAppearance();
  const overlays = apps.flatMap((app) =>
    (app.contribution.overlays ?? [])
      .filter(
        (overlay) =>
          overlay.managedCompanion !== true ||
          (`${app.entry.app_id}:${overlay.id}` === appearance.companion &&
            !issues.some(
              (issue) =>
                issue.appId === app.entry.app_id &&
                issue.slot === `overlay:${overlay.id}`,
            )),
      )
      .map((overlay) => (
        <AppSlot
          key={`${app.entry.app_id}/${overlay.id}`}
          app={app}
          slot={`overlay:${overlay.id}`}
        >
          <div className={styles.overlayRegion}>
            <overlay.component />
          </div>
        </AppSlot>
      )),
  );
  const showDefault = companionAnchor && appearance.companion === "default";
  if (!children && !overlays.length && !showDefault) return null;
  return createPortal(
    <div className={styles.overlays}>
      {overlays}
      {showDefault && <DefaultCompanion anchor={companionAnchor} />}
      {children}
    </div>,
    document.body,
  );
}
export function AppHome({
  children,
  enabled = true,
}: {
  children: ReactNode;
  enabled?: boolean;
}) {
  const { apps, inventory } = useAppRegistry();
  const app = apps.find(
    ({ entry }) =>
      entry.app_id === inventory?.surfaces.home &&
      entry.surfaces?.includes("home"),
  );
  const Home = app?.contribution.home;
  if (!enabled || !app || !Home) return children;
  return (
    <AppSlot app={app} slot="home" fallback={children}>
      <Home />
    </AppSlot>
  );
}
export function AppCardSlot({ card }: { card: AppCard }) {
  const { apps } = useAppRegistry();
  const { t } = useTranslation();
  const app = apps.find(({ entry }) => entry.app_id === card.app_id);
  const Renderer = app?.contribution.appCards?.find(
    ({ kind, schemaVersion }) =>
      kind === card.kind && schemaVersion === card.schema_version,
  )?.component;
  const fallback = (
    <div className={styles.cardFallback}>
      <PuzzlePiece aria-hidden="true" />
      <span>{t("App card unavailable")}</span>
    </div>
  );
  return app && Renderer ? (
    <AppSlot app={app} slot={`card:${card.id}`} fallback={fallback}>
      <Renderer card={card} />
    </AppSlot>
  ) : (
    fallback
  );
}
export function useAppAttention() {
  const { inventory, issues, inventoryError } = useAppRegistry();
  return {
    count: new Set([
      ...(inventory?.diagnostics ?? []).map(
        ({ app_id, origin }) => app_id ?? origin,
      ),
      ...issues.map(({ appId }) => appId),
    ]).size,
    inventoryError,
  };
}
export function AppAttentionLink({ always = false }: { always?: boolean }) {
  const { t } = useTranslation();
  const { count, inventoryError } = useAppAttention();
  if (!always && !count && !inventoryError) return null;
  const label = inventoryError
    ? t("App inventory unavailable")
    : count
      ? t("{{count}} Apps need attention", { count })
      : t("Open App Plugins");
  return (
    <Link
      className={`${styles.attention} ${always ? "" : styles.attentionIcon}`}
      to="/settings/apps"
      aria-label={label}
      title={always ? undefined : label}
    >
      {(count > 0 || inventoryError) && (
        <WarningCircle size={16} aria-hidden="true" />
      )}
      {always && label}
    </Link>
  );
}

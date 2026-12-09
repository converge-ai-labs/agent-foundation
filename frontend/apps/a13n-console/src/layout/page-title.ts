import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router";
import {
  resolveSection,
  settingsSectionLabels,
  type SettingsScope,
} from "../features/settings/navigation";

import { useAppPlugins } from "../app-plugins/registry";
import { appText, settingsKey } from "../app-plugins/types";

import { useOptionalAppearance } from "./appearance";
import { pageName } from "./page-name";

const PRODUCT = "a13n";

/**
 * Settings sections are addressable pages, so the title names the section the
 * reader is on rather than repeating "Settings" for all of them.
 */
export function sectionName(pathname: string): string | undefined {
  const segments = pathname.split("/").filter(Boolean);
  let scope: SettingsScope | undefined;
  let rest: string[] = [];
  if (segments[0] === "settings") {
    scope = "personal";
    rest = segments.slice(1);
  } else if (segments[0] === "organization" && segments[1] === "settings") {
    scope = "organization";
    rest = segments.slice(2);
  } else if (segments[0] === "workspace" && segments[2] === "settings") {
    scope = "workspace";
    rest = segments.slice(3);
  }
  if (!scope) return undefined;
  const value = resolveSection(scope, rest[0]);
  return value ? settingsSectionLabels[scope][value] : undefined;
}

/**
 * Use only the most specific page name in the browser tab.
 */
export function usePageTitle(workspaceName?: string) {
  const { pathname } = useLocation();
  const { t, i18n } = useTranslation();
  const { apps } = useAppPlugins();
  const appearance = useOptionalAppearance();
  const productTitle = appearance?.activeTheme?.title ?? PRODUCT;
  const appRoute = pathname.match(/\/apps\/([^/]+)\/([^/]+)/);
  const settingsSegment = pathname.split("/").at(-1);
  const appPage = appRoute
    ? apps
        .find(({ app }) => app.app_id === appRoute[1])
        ?.contribution?.pages?.find((page) => page.id === appRoute[2])
    : apps
        .flatMap(({ app, contribution }) =>
          (contribution?.settings ?? []).map((section) => ({
            ...section,
            key: settingsKey(app.app_id, section.id),
          })),
        )
        .find((section) => section.key === settingsSegment);
  const language = i18n.resolvedLanguage ?? i18n.language;
  const appTitle = appPage ? appText(appPage.label, language) : undefined;
  useEffect(() => {
    const section = sectionName(pathname);
    const name = pageName(pathname);
    document.title =
      appTitle ??
      (section ? t(section) : name ? t(name) : (workspaceName ?? productTitle));
  }, [pathname, workspaceName, appTitle, productTitle, t, language]);
}

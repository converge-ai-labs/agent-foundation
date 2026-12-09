import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useLocation } from "react-router";
import { a13nLogoUrl } from "a13n-ui";
import {
  BUILTIN_THEMES,
  clearThemeStylesheets,
  hasThemeBypass,
  setDocumentFavicon,
  type ThemeEntry,
} from "a13n-ui/themes";
import { useAppearance } from "../appearance/react";
import type { Schema } from "../transport/client";
import { checkedAsset, useAppRegistry } from "./registry";

export type AvailableAppSkin = ThemeEntry & {
  version: string;
};

export type ActiveSkin = {
  ref: `${string}:${string}`;
  appId: string;
  themeId: string;
  appearance: "light" | "dark" | "both";
  title?: string;
  logoUrl?: string;
  faviconUrl?: string;
};

type SkinContextValue = {
  activeSkin: ActiveSkin | null;
  skins: readonly AvailableAppSkin[];
  defaultRef: string;
  bypassActive: boolean;
  clearBypass: () => void;
};

const builtinAvailable: readonly AvailableAppSkin[] = BUILTIN_THEMES.map(
  (theme) => ({
    ...theme,
    version: "1",
  }),
);

const emptySkinContext: SkinContextValue = {
  activeSkin: null,
  skins: builtinAvailable,
  defaultRef: "core",
  bypassActive: false,
  clearBypass: () => {},
};

const SkinContext = createContext<SkinContextValue>(emptySkinContext);
export const useAppSkin = () => useContext(SkinContext);

export function availableSkins(
  inventory?: Schema<"AppInventory">,
): AvailableAppSkin[] {
  const list: AvailableAppSkin[] = [...builtinAvailable];
  for (const app of inventory?.apps ?? []) {
    if (!app.enabled || !app.themes?.length) continue;
    for (const theme of app.themes) {
      try {
        const stylesheetUrl = checkedAsset(app, theme.stylesheet_url);
        const logoUrl = theme.logo_url
          ? checkedAsset(app, theme.logo_url)
          : undefined;
        const faviconUrl = theme.favicon_url
          ? checkedAsset(app, theme.favicon_url)
          : undefined;
        list.push({
          ref: `${app.app_id}:${theme.id}`,
          appId: app.app_id,
          appName: app.name,
          version: app.version,
          id: theme.id,
          label: theme.label,
          description: theme.description ?? undefined,
          appearance: theme.appearance ?? "both",
          preview: theme.preview ?? [],
          stylesheetUrl,
          title: theme.title ?? undefined,
          logoUrl,
          faviconUrl,
        });
      } catch {
        /* Skip themes whose asset URLs fail scope validation. */
      }
    }
  }
  return list;
}

export function AppSkinProvider({ children }: { children: ReactNode }) {
  const { inventory, report } = useAppRegistry();
  const { resolved, store } = useAppearance();
  const location = useLocation();
  const skins = useMemo(() => availableSkins(inventory), [inventory]);
  const defaultRef = inventory?.surfaces.theme ?? "core";
  const urlBypass = hasThemeBypass(location.search);
  const [bypassLatched, setBypassLatched] = useState(urlBypass);
  const [dismissedSearch, setDismissedSearch] = useState<string | null>(null);
  useEffect(() => {
    if (urlBypass && location.search !== dismissedSearch) {
      setBypassLatched(true);
    }
  }, [urlBypass, location.search, dismissedSearch]);
  const clearBypass = useMemo(
    () => () => {
      setBypassLatched(false);
      setDismissedSearch(location.search);
    },
    [location.search],
  );
  const bypassActive =
    bypassLatched || (urlBypass && location.search !== dismissedSearch);

  useEffect(() => {
    store.setExternalContext({
      themes: skins,
      defaultRef: defaultRef === "core" ? null : defaultRef,
      bypassActive,
    });
  }, [skins, defaultRef, bypassActive, store]);

  const [activeSkin, setActiveSkin] = useState<ActiveSkin | null>(null);
  const loadedHref = useRef<string | null>(null);
  const desired = resolved.entry;

  useEffect(() => {
    const syncActive = (entry: ThemeEntry | null) => {
      if (!entry || entry.ref === "core:light" || entry.ref === "core:dark") {
        setDocumentFavicon(document, a13nLogoUrl, a13nLogoUrl);
        setActiveSkin(null);
        return;
      }
      setDocumentFavicon(
        document,
        entry.faviconUrl ?? a13nLogoUrl,
        a13nLogoUrl,
      );
      const next: ActiveSkin = {
        ref: entry.ref,
        appId: entry.appId,
        themeId: entry.id,
        appearance: entry.appearance,
        title: entry.title,
        logoUrl: entry.logoUrl,
        faviconUrl: entry.faviconUrl,
      };
      setActiveSkin((previous) =>
        previous &&
        previous.ref === next.ref &&
        previous.appearance === next.appearance &&
        previous.title === next.title &&
        previous.logoUrl === next.logoUrl &&
        previous.faviconUrl === next.faviconUrl
          ? previous
          : next,
      );
    };

    const stylesheetUrl = desired.stylesheetUrl;
    if (!stylesheetUrl) {
      clearThemeStylesheets(document);
      if (loadedHref.current !== null) {
        loadedHref.current = null;
        store.setLoadedStylesheet(null);
      }
      syncActive(desired);
      return;
    }

    if (loadedHref.current === stylesheetUrl) {
      syncActive(desired);
      return;
    }

    let cancelled = false;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.dataset.a13nSkin = desired.ref;
    link.href = stylesheetUrl;

    const cleanup = () => {
      link.onload = null;
      link.onerror = null;
    };
    link.onload = () => {
      cleanup();
      if (cancelled) {
        link.remove();
        return;
      }
      clearThemeStylesheets(document, link);
      loadedHref.current = stylesheetUrl;
      store.setLoadedStylesheet(stylesheetUrl);
      syncActive(desired);
    };
    link.onerror = () => {
      cleanup();
      link.remove();
      if (cancelled) return;
      report(desired.appId, "theme");
      clearThemeStylesheets(document);
      loadedHref.current = null;
      store.setLoadedStylesheet(null);
      store.setExternalContext({
        themes: skins.filter((item) => item.ref !== desired.ref),
        defaultRef: defaultRef === "core" ? null : defaultRef,
        bypassActive,
      });
      syncActive(null);
    };
    document.head.append(link);

    return () => {
      cancelled = true;
      cleanup();
      if (loadedHref.current !== stylesheetUrl) link.remove();
    };
  }, [desired, report, store, skins, defaultRef, bypassActive]);

  useEffect(
    () => () => {
      clearThemeStylesheets(document);
      loadedHref.current = null;
      store.setLoadedStylesheet(null);
      store.setExternalContext({
        themes: BUILTIN_THEMES,
        defaultRef: null,
        bypassActive: false,
      });
      setDocumentFavicon(document, a13nLogoUrl, a13nLogoUrl);
      document.title = "Harness UI";
    },
    [store],
  );

  const value = useMemo<SkinContextValue>(
    () => ({ activeSkin, skins, defaultRef, bypassActive, clearBypass }),
    [activeSkin, skins, defaultRef, bypassActive, clearBypass],
  );
  return <SkinContext.Provider value={value}>{children}</SkinContext.Provider>;
}

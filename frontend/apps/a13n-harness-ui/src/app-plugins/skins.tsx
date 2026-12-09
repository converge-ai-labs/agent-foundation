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
import { useAppearance } from "../appearance/react";
import type { SkinSelection } from "../appearance/model";
import type { Schema } from "../transport/client";
import { checkedAsset, useAppRegistry } from "./registry";

export type AvailableAppSkin = {
  ref: `${string}:${string}`;
  appId: string;
  appName: string;
  version: string;
  theme: Schema<"AppThemeInventoryEntry">;
  stylesheetUrl: string;
  logoUrl?: string;
  faviconUrl?: string;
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

const emptySkinContext: SkinContextValue = {
  activeSkin: null,
  skins: [],
  defaultRef: "core",
  bypassActive: false,
  clearBypass: () => {},
};

const SkinContext = createContext<SkinContextValue>(emptySkinContext);
export const useAppSkin = () => useContext(SkinContext);

export function availableSkins(
  inventory?: Schema<"AppInventory">,
): AvailableAppSkin[] {
  const list: AvailableAppSkin[] = [];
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
          theme,
          stylesheetUrl,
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

export function resolveSelectedSkin(
  selection: SkinSelection,
  defaultRef: string | undefined,
  skins: readonly AvailableAppSkin[],
  search: string,
  bypassLatched = false,
): { skin: AvailableAppSkin | null; bypassActive: boolean } {
  const bypassActive =
    bypassLatched || new URLSearchParams(search).get("skin") === "core";
  if (bypassActive || selection === "core") return { skin: null, bypassActive };
  const target = selection === "default" ? defaultRef : selection;
  if (!target || target === "core") return { skin: null, bypassActive: false };
  return {
    skin: skins.find((item) => item.ref === target) ?? null,
    bypassActive: false,
  };
}

function setFavicon(href: string) {
  const link = document.querySelector<HTMLLinkElement>("#a13n-favicon");
  if (!link) return;
  link.href = href;
  const path = href.toLowerCase().split(/[?#]/, 1)[0] ?? "";
  if (href === a13nLogoUrl || path.endsWith(".svg")) {
    link.type = "image/svg+xml";
  } else {
    link.removeAttribute("type");
  }
}

function clearSkinLinks(keep?: HTMLLinkElement) {
  for (const link of document.head.querySelectorAll<HTMLLinkElement>(
    "link[data-a13n-skin]",
  )) {
    if (link !== keep) link.remove();
  }
}

export function AppSkinProvider({ children }: { children: ReactNode }) {
  const { inventory, report } = useAppRegistry();
  const { appearance, store } = useAppearance();
  const location = useLocation();
  const skins = useMemo(() => availableSkins(inventory), [inventory]);
  const defaultRef = inventory?.surfaces.theme ?? "core";
  const urlBypass = new URLSearchParams(location.search).get("skin") === "core";
  const [bypassLatched, setBypassLatched] = useState(urlBypass);
  useEffect(() => {
    if (urlBypass) setBypassLatched(true);
  }, [urlBypass]);
  const clearBypass = useMemo(() => () => setBypassLatched(false), []);
  const { skin: desired, bypassActive } = useMemo(
    () =>
      resolveSelectedSkin(
        appearance.skin,
        defaultRef,
        skins,
        location.search,
        bypassLatched,
      ),
    [appearance.skin, defaultRef, skins, location.search, bypassLatched],
  );
  const [activeSkin, setActiveSkin] = useState<ActiveSkin | null>(null);
  const loadedHref = useRef<string | null>(null);

  useEffect(() => {
    const resetToCore = () => {
      clearSkinLinks();
      loadedHref.current = null;
      delete document.documentElement.dataset.skin;
      store.setDarkOverride(null);
      store.syncThemeColor();
      setFavicon(a13nLogoUrl);
      setActiveSkin(null);
    };

    if (!desired) {
      resetToCore();
      return;
    }

    const applySkin = () => {
      const appearanceMode = desired.theme.appearance ?? "both";
      document.documentElement.dataset.skin = desired.ref;
      store.setDarkOverride(
        appearanceMode === "dark"
          ? true
          : appearanceMode === "light"
            ? false
            : null,
      );
      store.syncThemeColor();
      setFavicon(desired.faviconUrl ?? a13nLogoUrl);
      const next: ActiveSkin = {
        ref: desired.ref,
        appId: desired.appId,
        themeId: desired.theme.id,
        appearance: appearanceMode,
        title: desired.theme.title ?? undefined,
        logoUrl: desired.logoUrl,
        faviconUrl: desired.faviconUrl,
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

    if (loadedHref.current === desired.stylesheetUrl) {
      applySkin();
      return;
    }

    let cancelled = false;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.dataset.a13nSkin = desired.ref;
    link.href = desired.stylesheetUrl;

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
      clearSkinLinks(link);
      loadedHref.current = desired.stylesheetUrl;
      applySkin();
    };
    link.onerror = () => {
      cleanup();
      link.remove();
      if (cancelled) return;
      report(desired.appId, "theme");
      resetToCore();
    };
    document.head.append(link);

    return () => {
      cancelled = true;
      cleanup();
      if (loadedHref.current !== desired.stylesheetUrl) link.remove();
    };
  }, [desired, report, store]);

  useEffect(
    () => () => {
      clearSkinLinks();
      loadedHref.current = null;
      delete document.documentElement.dataset.skin;
      store.setDarkOverride(null);
      store.syncThemeColor();
      setFavicon(a13nLogoUrl);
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

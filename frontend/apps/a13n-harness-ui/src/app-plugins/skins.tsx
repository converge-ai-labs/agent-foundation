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
  stylesheetUrl?: string;
  logoUrl?: string;
  faviconUrl?: string;
};

export const BUILTIN_SKINS: readonly AvailableAppSkin[] = [
  {
    ref: "core:dracula",
    appId: "core",
    appName: "Built-in",
    version: "1",
    theme: {
      id: "dracula",
      label: {
        en: "Dracula",
        "zh-CN": "德古拉 (Dracula)",
        hi: "ड्रेकुला (Dracula)",
      },
      description: {
        en: "Classic VS Code Dracula dark palette with purple and pink accents",
        "zh-CN": "经典 VS Code 德古拉深色主题，搭配紫粉高亮与完整终端色板",
        hi: "बैंगनी और गुलाबी एक्सेंट के साथ क्लासिक VS Code Dracula डार्क थीम",
      },
      appearance: "dark",
      stylesheet_url: "",
      preview: ["#282a36", "#21222c", "#bd93f9", "#ff79c6"],
      title: null,
      logo_url: null,
      favicon_url: null,
    },
  },
  {
    ref: "core:tokyo-night",
    appId: "core",
    appName: "Built-in",
    version: "1",
    theme: {
      id: "tokyo-night",
      label: "Tokyo Night",
      description: {
        en: "Crisp midnight indigo palette with luminous blue syntax",
        "zh-CN": "清透午夜靛蓝深色主题",
        hi: "चमकदार नीले एक्सेंट के साथ मिडनाइट इंडिगो डार्क थीम",
      },
      appearance: "dark",
      stylesheet_url: "",
      preview: ["#1a1b26", "#16161e", "#7aa2f7", "#bb9af7"],
      title: null,
      logo_url: null,
      favicon_url: null,
    },
  },
  {
    ref: "core:catppuccin-mocha",
    appId: "core",
    appName: "Built-in",
    version: "1",
    theme: {
      id: "catppuccin-mocha",
      label: "Catppuccin Mocha",
      description: {
        en: "Soothing warm pastel dark palette",
        "zh-CN": "柔和低对比暖调粉彩深色主题",
        hi: "सौम्य वार्म पेस्टल डार्क थीम",
      },
      appearance: "dark",
      stylesheet_url: "",
      preview: ["#1e1e2e", "#181825", "#cba6f7", "#a6e3a1"],
      title: null,
      logo_url: null,
      favicon_url: null,
    },
  },
  {
    ref: "core:paper",
    appId: "core",
    appName: "Built-in",
    version: "1",
    theme: {
      id: "paper",
      label: {
        en: "Warm Paper",
        "zh-CN": "暖纸 (Warm Paper)",
        hi: "वार्म पेपर (Warm Paper)",
      },
      description: {
        en: "Archival warm light palette for daylight reading",
        "zh-CN": "柔和暖纸浅色主题，适合日间长时阅读",
        hi: "दिन की रोशनी में पढ़ने के लिए वार्म लाइट थीम",
      },
      appearance: "light",
      stylesheet_url: "",
      preview: ["#f7f4ec", "#efeae0", "#9a4c2a", "#3d6b4e"],
      title: null,
      logo_url: null,
      favicon_url: null,
    },
  },
];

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
  const list: AvailableAppSkin[] = [...BUILTIN_SKINS];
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

    const stylesheetUrl = desired.stylesheetUrl;
    if (!stylesheetUrl) {
      clearSkinLinks();
      loadedHref.current = null;
      applySkin();
      return;
    }

    if (loadedHref.current === stylesheetUrl) {
      applySkin();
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
      clearSkinLinks(link);
      loadedHref.current = stylesheetUrl;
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
      if (loadedHref.current !== stylesheetUrl) link.remove();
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

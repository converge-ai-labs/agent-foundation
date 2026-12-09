import { a13nLogoUrl } from "a13n-ui";
import {
  BUILTIN_THEMES,
  clearThemeStylesheets,
  hasThemeBypass,
  isThemeRef,
  normalizeThemeSelection,
  resolveTheme,
  setDocumentFavicon,
  syncMetaThemeColor,
  type ResolvedTheme,
  type ThemeEntry,
  type ThemeRef,
  type ThemeSelection,
} from "a13n-ui/themes";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

export type LegacyThemeMode = "system" | "light" | "dark";
export const APPEARANCE_KEY = "a13n-console-theme";

type StoredPreference = {
  theme: ThemeSelection;
  light: ThemeRef;
  dark: ThemeRef;
};

const defaultPreference = (): StoredPreference => ({
  theme: "default",
  light: "core:light",
  dark: "core:dark",
});

export function parseConsolePreference(raw: string | null): StoredPreference {
  const result = defaultPreference();
  if (!raw) return result;
  const legacy = normalizeThemeSelection(raw);
  if (legacy) {
    result.theme = legacy;
    return result;
  }
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") return result;
    const theme = normalizeThemeSelection(parsed.theme);
    if (theme) result.theme = theme;
    if (isThemeRef(parsed.light)) result.light = parsed.light;
    if (isThemeRef(parsed.dark)) result.dark = parsed.dark;
  } catch {
    /* Ignore malformed stored preferences. */
  }
  return result;
}

function readStoredPreference(): StoredPreference {
  try {
    return parseConsolePreference(localStorage.getItem(APPEARANCE_KEY));
  } catch {
    return defaultPreference();
  }
}

function writeStoredPreference(pref: StoredPreference): void {
  try {
    if (
      pref.theme === "default" &&
      pref.light === "core:light" &&
      pref.dark === "core:dark"
    ) {
      localStorage.removeItem(APPEARANCE_KEY);
      return;
    }
    if (pref.light === "core:light" && pref.dark === "core:dark") {
      const compact =
        pref.theme === "core:light"
          ? "light"
          : pref.theme === "core:dark"
            ? "dark"
            : pref.theme;
      localStorage.setItem(APPEARANCE_KEY, compact);
      return;
    }
    localStorage.setItem(
      APPEARANCE_KEY,
      JSON.stringify({
        version: 1,
        theme: pref.theme,
        light: pref.light,
        dark: pref.dark,
      }),
    );
  } catch {
    /* Keep the preference for this visit when storage is unavailable. */
  }
}

export type AppearanceContextValue = {
  /** Stored theme selection ("default" | "system" | "<app>:<theme>"). */
  theme: ThemeSelection;
  /** Set theme selection; accepts legacy "light" | "dark" | "system" or any ThemeSelection. */
  setTheme: (theme: ThemeSelection | LegacyThemeMode) => void;
  systemLight: ThemeRef;
  setSystemLight: (theme: ThemeRef) => void;
  systemDark: ThemeRef;
  setSystemDark: (theme: ThemeRef) => void;
  resolved: ResolvedTheme;
  dark: boolean;
  themes: readonly ThemeEntry[];
  defaultRef: string | null;
  activeTheme: ThemeEntry | null;
  bypassActive: boolean;
  clearBypass: () => void;
};

type PluginThemeRegistrar = (
  pluginThemes: readonly ThemeEntry[],
  defaultRef: string | null,
) => void;

const AppearanceContext = createContext<AppearanceContextValue | null>(null);
const PluginThemeRegistrarContext = createContext<PluginThemeRegistrar | null>(
  null,
);

export function AppearanceProvider({ children }: { children: ReactNode }) {
  const [pref, setPref] = useState<StoredPreference>(readStoredPreference);
  const [pluginState, setPluginState] = useState<{
    themes: readonly ThemeEntry[];
    defaultRef: string | null;
  }>({ themes: [], defaultRef: null });
  const [failedRefs, setFailedRefs] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [systemPrefersDark, setSystemPrefersDark] = useState(() =>
    typeof window !== "undefined"
      ? !!window.matchMedia?.("(prefers-color-scheme: dark)").matches
      : false,
  );
  const [bypassActive, setBypassActive] = useState(() =>
    typeof window !== "undefined"
      ? hasThemeBypass(window.location.search)
      : false,
  );
  const [loadedHref, setLoadedHref] = useState<string | null>(null);
  const loadedHrefRef = useRef<string | null>(null);

  useEffect(() => {
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!media) return;
    const update = () => setSystemPrefersDark(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);

  const themes = useMemo<readonly ThemeEntry[]>(
    () => [
      ...BUILTIN_THEMES,
      ...pluginState.themes.filter((item) => !failedRefs.has(item.ref)),
    ],
    [pluginState.themes, failedRefs],
  );

  const resolved = useMemo(
    () =>
      resolveTheme({
        selection: pref.theme,
        systemLight: pref.light,
        systemDark: pref.dark,
        defaultRef: pluginState.defaultRef,
        fallbackSelection: "system",
        systemPrefersDark,
        themes,
        bypassActive,
      }),
    [pref, pluginState.defaultRef, systemPrefersDark, themes, bypassActive],
  );

  const desired = resolved.entry;
  const stylesheetReady =
    !desired.stylesheetUrl || loadedHref === desired.stylesheetUrl;

  useLayoutEffect(() => {
    if (!stylesheetReady) return;
    const root = document.documentElement;
    if (resolved.skinAttr) {
      root.dataset.skin = resolved.skinAttr;
    } else {
      delete root.dataset.skin;
    }
    root.classList.toggle("dark", resolved.dark);
    syncMetaThemeColor(document, resolved.dark, "#ffffff", "#111214");
    setDocumentFavicon(
      document,
      desired.faviconUrl ?? a13nLogoUrl,
      a13nLogoUrl,
    );
  }, [resolved.dark, resolved.skinAttr, desired.faviconUrl, stylesheetReady]);

  useEffect(() => {
    const stylesheetUrl = desired.stylesheetUrl;
    if (!stylesheetUrl) {
      clearThemeStylesheets(document);
      loadedHrefRef.current = null;
      setLoadedHref(null);
      return;
    }
    if (loadedHrefRef.current === stylesheetUrl) return;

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
      loadedHrefRef.current = stylesheetUrl;
      setLoadedHref(stylesheetUrl);
    };
    link.onerror = () => {
      cleanup();
      link.remove();
      if (cancelled) return;
      clearThemeStylesheets(document);
      loadedHrefRef.current = null;
      setLoadedHref(null);
      setFailedRefs((prev) => new Set(prev).add(desired.ref));
    };
    document.head.append(link);

    return () => {
      cancelled = true;
      cleanup();
      if (loadedHrefRef.current !== stylesheetUrl) link.remove();
    };
  }, [desired.ref, desired.stylesheetUrl]);

  useEffect(
    () => () => {
      clearThemeStylesheets(document);
      loadedHrefRef.current = null;
      delete document.documentElement.dataset.skin;
      setDocumentFavicon(document, a13nLogoUrl, a13nLogoUrl);
    },
    [],
  );

  const updatePref = useCallback(
    (updater: (prev: StoredPreference) => StoredPreference) => {
      setBypassActive(false);
      setPref((prev) => {
        const next = updater(prev);
        writeStoredPreference(next);
        return next;
      });
    },
    [],
  );

  const setTheme = useCallback(
    (value: ThemeSelection | LegacyThemeMode) => {
      const normalized = normalizeThemeSelection(value);
      if (!normalized) return;
      updatePref((prev) => ({ ...prev, theme: normalized }));
    },
    [updatePref],
  );

  const setSystemLight = useCallback(
    (light: ThemeRef) => updatePref((prev) => ({ ...prev, light })),
    [updatePref],
  );

  const setSystemDark = useCallback(
    (dark: ThemeRef) => updatePref((prev) => ({ ...prev, dark })),
    [updatePref],
  );

  const clearBypass = useCallback(() => setBypassActive(false), []);

  const setPluginThemes = useCallback(
    (pluginThemes: readonly ThemeEntry[], defaultRef: string | null) => {
      setFailedRefs(new Set());
      setPluginState({ themes: pluginThemes, defaultRef });
    },
    [],
  );

  const activeTheme = resolved.skinAttr && stylesheetReady ? desired : null;

  const value = useMemo<AppearanceContextValue>(
    () => ({
      theme: pref.theme,
      setTheme,
      systemLight: pref.light,
      setSystemLight,
      systemDark: pref.dark,
      setSystemDark,
      resolved,
      dark: resolved.dark,
      themes,
      defaultRef: pluginState.defaultRef,
      activeTheme,
      bypassActive,
      clearBypass,
    }),
    [
      pref.theme,
      pref.light,
      pref.dark,
      setTheme,
      setSystemLight,
      setSystemDark,
      resolved,
      themes,
      pluginState.defaultRef,
      activeTheme,
      bypassActive,
      clearBypass,
    ],
  );

  return (
    <PluginThemeRegistrarContext.Provider value={setPluginThemes}>
      <AppearanceContext.Provider value={value}>
        {children}
      </AppearanceContext.Provider>
    </PluginThemeRegistrarContext.Provider>
  );
}

export function useAppearance(): AppearanceContextValue {
  const value = useContext(AppearanceContext);
  if (!value) throw new Error("AppearanceProvider is required.");
  return value;
}

export function useOptionalAppearance(): AppearanceContextValue | null {
  return useContext(AppearanceContext);
}

/** Host-only hook for AppPluginsProvider; intentionally excluded from @a13n/console bridge. */
export function useRegisterPluginThemes(): PluginThemeRegistrar | null {
  return useContext(PluginThemeRegistrarContext);
}

import {
  BUILTIN_THEMES,
  hasThemeBypass,
  resolveTheme,
  syncMetaThemeColor,
  type ResolvedTheme,
  type ThemeEntry,
  type ThemeRef,
  type ThemeSelection,
} from "a13n-ui/themes";
import {
  defaultAppearance,
  parseAppearance,
  validSize,
  type Appearance,
  type CompanionPosition,
  type CompanionSelection,
  type SizeRegion,
  type Theme,
} from "./model";

export const APPEARANCE_KEY = "a13n-harness-ui.appearance";
export const LEGACY_THEME_KEY = "a13n-harness-ui.theme";

type Snapshot = {
  appearance: Appearance;
  resolved: ResolvedTheme;
  dark: boolean;
  terminalDark: boolean;
  saveFailed: boolean;
};

const variables: Record<SizeRegion, string> = {
  navigation: "--harness-nav-font",
  interface: "--a13n-text-body",
  conversation: "--harness-prose-size",
  composer: "--composer-font-size",
  code: "--harness-code-size",
  terminal: "--harness-terminal-size",
};

/** One browser-local appearance owner driving .dark, [data-skin], meta[theme-color] and text sizes. */
export class AppearanceStore {
  private snapshot: Snapshot;
  private listeners = new Set<() => void>();
  private media: MediaQueryList | undefined;
  private started = false;
  private themes: readonly ThemeEntry[] = BUILTIN_THEMES;
  private serverDefaultRef: string | null = null;
  private bypassActive = false;
  private loadedStylesheetHref: string | null = null;

  constructor(private host: Window) {
    let appearance = defaultAppearance();
    let migrate = false;
    try {
      const raw = host.localStorage.getItem(APPEARANCE_KEY);
      appearance = parseAppearance(raw);
      if (raw === null) {
        const legacy = host.localStorage.getItem(LEGACY_THEME_KEY);
        if (legacy === "dark" || legacy === "light" || legacy === "system") {
          appearance.theme =
            legacy === "dark"
              ? "core:dark"
              : legacy === "light"
                ? "core:light"
                : "system";
          migrate = true;
        }
      }
    } catch {
      /* Defaults remain usable when storage is unavailable. */
    }
    this.bypassActive = hasThemeBypass(host.location?.search ?? "");
    const resolved = this.computeResolved(appearance);
    this.snapshot = {
      appearance,
      resolved,
      dark: resolved.dark,
      terminalDark: this.resolveTerminalDark(appearance, resolved.dark),
      saveFailed: false,
    };
    if (migrate) this.persist();
  }

  getSnapshot = () => this.snapshot;

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private systemDark() {
    return !!this.host.matchMedia?.("(prefers-color-scheme: dark)")?.matches;
  }

  private computeResolved(appearance: Appearance): ResolvedTheme {
    return resolveTheme({
      selection: appearance.theme,
      systemLight: appearance.systemLightTheme,
      systemDark: appearance.systemDarkTheme,
      defaultRef: this.serverDefaultRef,
      fallbackSelection: "core:light",
      systemPrefersDark: this.systemDark(),
      themes: this.themes,
      bypassActive: this.bypassActive,
    });
  }

  private resolveTerminalDark(appearance: Appearance, appDark: boolean) {
    return appearance.terminalTheme === "dark"
      ? true
      : appearance.terminalTheme === "light"
        ? false
        : appDark;
  }

  private stylesheetReady(resolved: ResolvedTheme): boolean {
    const href = resolved.entry.stylesheetUrl;
    return !href || this.loadedStylesheetHref === href;
  }

  syncThemeColor = () => {
    syncMetaThemeColor(
      this.host.document,
      this.snapshot.dark,
      "#fbfbfd",
      "#1c1c1c",
    );
  };

  private paint() {
    const root = this.host.document.documentElement;
    if (this.stylesheetReady(this.snapshot.resolved)) {
      if (this.snapshot.resolved.skinAttr) {
        root.dataset.skin = this.snapshot.resolved.skinAttr;
      } else {
        delete root.dataset.skin;
      }
      root.classList.toggle("dark", this.snapshot.dark);
    }
    this.syncThemeColor();
    for (const region of Object.keys(variables) as SizeRegion[]) {
      root.style.setProperty(
        variables[region],
        `${this.snapshot.appearance.sizes[region]}px`,
      );
    }
  }

  private notify() {
    this.paint();
    this.listeners.forEach((listener) => listener());
  }

  private recompute(appearance = this.snapshot.appearance) {
    const resolved = this.computeResolved(appearance);
    const ready = this.stylesheetReady(resolved);
    const dark = ready ? resolved.dark : this.snapshot.dark;
    this.snapshot = {
      ...this.snapshot,
      appearance,
      resolved,
      dark,
      terminalDark: this.resolveTerminalDark(appearance, dark),
    };
    this.listenToSystem();
    this.notify();
  }

  private systemChanged = () => {
    this.recompute();
  };

  private needsSystemListener(resolved: ResolvedTheme): boolean {
    return (
      resolved.followingSystem ||
      resolved.entry.appearance === "both" ||
      resolved.bypassActive
    );
  }

  private listenToSystem() {
    const shouldListen =
      this.started && this.needsSystemListener(this.snapshot.resolved);
    if (shouldListen && !this.media) {
      this.media = this.host.matchMedia?.("(prefers-color-scheme: dark)");
      this.media?.addEventListener("change", this.systemChanged);
    } else if (!shouldListen && this.media) {
      this.media.removeEventListener("change", this.systemChanged);
      this.media = undefined;
    }
  }

  private storageChanged = (event: StorageEvent) => {
    if (event.key !== APPEARANCE_KEY && event.key !== null) return;
    if (event.storageArea && event.storageArea !== this.host.localStorage)
      return;
    const appearance = parseAppearance(event.newValue);
    this.snapshot = { ...this.snapshot, saveFailed: false };
    this.recompute(appearance);
  };

  start = () => {
    if (!this.started) {
      this.started = true;
      this.host.addEventListener("storage", this.storageChanged);
    }
    this.bypassActive =
      this.bypassActive || hasThemeBypass(this.host.location?.search ?? "");
    const resolved = this.computeResolved(this.snapshot.appearance);
    const ready = this.stylesheetReady(resolved);
    const dark = ready ? resolved.dark : this.snapshot.dark;
    this.snapshot = {
      ...this.snapshot,
      resolved,
      dark,
      terminalDark: this.resolveTerminalDark(this.snapshot.appearance, dark),
    };
    this.listenToSystem();
    this.paint();
    return this.stop;
  };

  private stop = () => {
    this.started = false;
    this.host.removeEventListener("storage", this.storageChanged);
    this.media?.removeEventListener("change", this.systemChanged);
    this.media = undefined;
  };

  private persist() {
    let saveFailed = false;
    try {
      this.host.localStorage.setItem(
        APPEARANCE_KEY,
        JSON.stringify(this.snapshot.appearance),
      );
      this.host.localStorage.removeItem(LEGACY_THEME_KEY);
    } catch {
      saveFailed = true;
    }
    this.snapshot = { ...this.snapshot, saveFailed };
  }

  private update(appearance: Appearance) {
    const resolved = this.computeResolved(appearance);
    const ready = this.stylesheetReady(resolved);
    const dark = ready ? resolved.dark : this.snapshot.dark;
    this.snapshot = {
      appearance,
      resolved,
      dark,
      terminalDark: this.resolveTerminalDark(appearance, dark),
      saveFailed: false,
    };
    this.listenToSystem();
    this.persist();
    this.notify();
  }

  setExternalContext = ({
    themes,
    defaultRef,
    bypassActive,
  }: {
    themes: readonly ThemeEntry[];
    defaultRef: string | null;
    bypassActive: boolean;
  }) => {
    this.themes = themes;
    this.serverDefaultRef = defaultRef;
    this.bypassActive = bypassActive;
    this.recompute();
  };

  setLoadedStylesheet = (href: string | null) => {
    this.loadedStylesheetHref = href;
    this.recompute();
  };

  setCompanion = (companion: CompanionSelection) => {
    this.update({ ...this.snapshot.appearance, companion });
  };

  setCompanionPosition = (companionPosition: CompanionPosition | null) => {
    this.update({ ...this.snapshot.appearance, companionPosition });
  };

  setTheme = (theme: ThemeSelection | Theme) => {
    const selection: ThemeSelection =
      theme === "light" ? "core:light" : theme === "dark" ? "core:dark" : theme;
    this.bypassActive = false;
    this.update({ ...this.snapshot.appearance, theme: selection });
  };

  setSystemLightTheme = (theme: ThemeRef) => {
    this.bypassActive = false;
    this.update({ ...this.snapshot.appearance, systemLightTheme: theme });
  };

  setSystemDarkTheme = (theme: ThemeRef) => {
    this.bypassActive = false;
    this.update({ ...this.snapshot.appearance, systemDarkTheme: theme });
  };

  setTerminalTheme = (terminalTheme: Theme) => {
    this.update({ ...this.snapshot.appearance, terminalTheme });
  };

  setSize = (region: SizeRegion, size: number) => {
    if (!validSize(region, size)) return;
    this.update({
      ...this.snapshot.appearance,
      sizes: { ...this.snapshot.appearance.sizes, [region]: size },
    });
  };

  reset = () => {
    this.bypassActive = false;
    this.update(defaultAppearance());
  };
}

let browserStore: AppearanceStore | undefined;
export function appearanceStore() {
  return (browserStore ??= new AppearanceStore(window));
}

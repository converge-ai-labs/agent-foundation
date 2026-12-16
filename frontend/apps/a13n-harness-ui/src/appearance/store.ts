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
  type TerminalThemeSelection,
  type Theme,
} from "./model";

export const APPEARANCE_KEY = "a13n-harness-ui.appearance";
export const LEGACY_THEME_KEY = "a13n-harness-ui.theme";

type Snapshot = {
  appearance: Appearance;
  resolved: ResolvedTheme;
  dark: boolean;
  terminalDark: boolean;
  terminalSkin: ThemeRef | null;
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
  private windowChromeToken: "--sidebar" | "--background" | null = null;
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
    const terminal = this.resolveTerminal(appearance, resolved, resolved.dark);
    this.snapshot = {
      appearance,
      resolved,
      dark: resolved.dark,
      terminalDark: terminal.dark,
      terminalSkin: terminal.skin,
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

  private resolveTerminal(
    appearance: Appearance,
    appResolved: ResolvedTheme,
    appDark: boolean,
    appReady = true,
  ): { dark: boolean; skin: ThemeRef | null } {
    if (appearance.terminalTheme === "system") {
      if (!appReady) {
        return {
          dark: appDark,
          skin: this.snapshot?.terminalSkin ?? null,
        };
      }
      return {
        dark: appDark,
        skin: appResolved.entry.appId === "core" ? appResolved.entry.ref : null,
      };
    }
    const entry = BUILTIN_THEMES.find(
      (item) => item.ref === appearance.terminalTheme,
    );
    if (!entry) {
      return {
        dark: appDark,
        skin: appResolved.entry.appId === "core" ? appResolved.entry.ref : null,
      };
    }
    return {
      dark:
        entry.appearance === "dark"
          ? true
          : entry.appearance === "light"
            ? false
            : appDark,
      skin: entry.ref,
    };
  }

  private stylesheetReady(resolved: ResolvedTheme): boolean {
    const href = resolved.entry.stylesheetUrl;
    return !href || this.loadedStylesheetHref === href;
  }

  setWindowChromeToken(token: "--sidebar" | "--background" | null) {
    this.windowChromeToken = token;
    this.syncThemeColor();
  }

  syncThemeColor = () => {
    // The browser paints its overlay controls next to the active titlebar surface.
    if (this.windowChromeToken) {
      const doc = this.host.document;
      const color = this.host
        .getComputedStyle(doc.documentElement)
        .getPropertyValue(this.windowChromeToken)
        .trim();
      if (color) {
        doc
          .querySelector<HTMLMetaElement>('meta[name="theme-color"]')
          ?.setAttribute("content", color);
        return;
      }
    }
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
    const terminal = this.resolveTerminal(appearance, resolved, dark, ready);
    this.snapshot = {
      ...this.snapshot,
      appearance,
      resolved,
      dark,
      terminalDark: terminal.dark,
      terminalSkin: terminal.skin,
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
    const terminal = this.resolveTerminal(
      this.snapshot.appearance,
      resolved,
      dark,
      ready,
    );
    this.snapshot = {
      ...this.snapshot,
      resolved,
      dark,
      terminalDark: terminal.dark,
      terminalSkin: terminal.skin,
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
    const terminal = this.resolveTerminal(appearance, resolved, dark, ready);
    this.snapshot = {
      appearance,
      resolved,
      dark,
      terminalDark: terminal.dark,
      terminalSkin: terminal.skin,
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

  setTerminalTheme = (terminalTheme: TerminalThemeSelection | Theme) => {
    const selection: TerminalThemeSelection =
      terminalTheme === "light"
        ? "core:light"
        : terminalTheme === "dark"
          ? "core:dark"
          : terminalTheme;
    this.update({ ...this.snapshot.appearance, terminalTheme: selection });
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

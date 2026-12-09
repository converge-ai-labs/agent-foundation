import type { MermaidThemeVariables } from "./mermaid-protocol";

export type ThemeAppearance = "light" | "dark" | "both";
export type ThemeLocalizedText = string | Record<string, string>;
export type ThemeRef = `${string}:${string}`;
export type ThemeSelection = "default" | "system" | ThemeRef;

export type ThemeEntry = {
  ref: ThemeRef;
  appId: string;
  appName: string;
  id: string;
  label: ThemeLocalizedText;
  description?: ThemeLocalizedText;
  appearance: ThemeAppearance;
  preview: readonly string[];
  stylesheetUrl?: string;
  title?: string;
  logoUrl?: string;
  faviconUrl?: string;
};

export type ResolvedTheme = {
  entry: ThemeEntry;
  /** Resolved dark-mode flag projected onto html.dark. */
  dark: boolean;
  /** Value for html[data-skin], or null for base core:light / core:dark. */
  skinAttr: string | null;
  /** True when the effective selection follows OS prefers-color-scheme. */
  followingSystem: boolean;
  bypassActive: boolean;
};

const themeRefPattern =
  /^[a-z][a-z0-9]*(?:[-_.][a-z0-9]+)*:[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*$/;

export const BUILTIN_THEME_REFS = [
  "core:light",
  "core:dark",
  "core:dracula",
  "core:tokyo-night",
  "core:catppuccin-mocha",
  "core:nord",
  "core:gruvbox-dark",
  "core:paper",
  "core:catppuccin-latte",
  "core:github-light",
  "core:solarized-light",
] as const satisfies readonly ThemeRef[];

export const BUILTIN_THEMES: readonly ThemeEntry[] = [
  {
    ref: "core:light",
    appId: "core",
    appName: "Built-in",
    id: "light",
    label: {
      en: "Default Light",
      "zh-CN": "默认浅色",
      hi: "डिफ़ॉल्ट लाइट",
    },
    description: {
      en: "Default light palette",
      "zh-CN": "默认浅色界面",
      hi: "डिफ़ॉल्ट लाइट थीम",
    },
    appearance: "light",
    preview: ["#ffffff", "#f7f7f8", "#16171a", "#4f46e5"],
  },
  {
    ref: "core:dark",
    appId: "core",
    appName: "Built-in",
    id: "dark",
    label: {
      en: "Default Dark",
      "zh-CN": "默认深色",
      hi: "डिफ़ॉल्ट डार्क",
    },
    description: {
      en: "Default dark palette",
      "zh-CN": "默认深色界面",
      hi: "डिफ़ॉल्ट डार्क थीम",
    },
    appearance: "dark",
    preview: ["#111214", "#17181b", "#ececee", "#8b93ff"],
  },
  {
    ref: "core:dracula",
    appId: "core",
    appName: "Built-in",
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
    preview: ["#282a36", "#21222c", "#bd93f9", "#ff79c6"],
  },
  {
    ref: "core:tokyo-night",
    appId: "core",
    appName: "Built-in",
    id: "tokyo-night",
    label: "Tokyo Night",
    description: {
      en: "Crisp midnight indigo palette with luminous blue syntax",
      "zh-CN": "清透午夜靛蓝深色主题",
      hi: "चमकदार नीले एक्सेंट के साथ मिडनाइट इंडिगो डार्क थीम",
    },
    appearance: "dark",
    preview: ["#1a1b26", "#16161e", "#7aa2f7", "#bb9af7"],
  },
  {
    ref: "core:catppuccin-mocha",
    appId: "core",
    appName: "Built-in",
    id: "catppuccin-mocha",
    label: "Catppuccin Mocha",
    description: {
      en: "Soothing warm pastel dark palette",
      "zh-CN": "柔和低对比暖调粉彩深色主题",
      hi: "सौम्य वार्म पेस्टल डार्क थीम",
    },
    appearance: "dark",
    preview: ["#1e1e2e", "#181825", "#cba6f7", "#a6e3a1"],
  },
  {
    ref: "core:nord",
    appId: "core",
    appName: "Built-in",
    id: "nord",
    label: "Nord",
    description: {
      en: "Calm Arctic blue-slate dark palette",
      "zh-CN": "冷静低眩光北欧蓝灰深色主题",
      hi: "शांत आर्कटिक ब्लू-स्लेट डार्क थीम",
    },
    appearance: "dark",
    preview: ["#2e3440", "#272c36", "#88c0d0", "#a3be8c"],
  },
  {
    ref: "core:gruvbox-dark",
    appId: "core",
    appName: "Built-in",
    id: "gruvbox-dark",
    label: "Gruvbox Dark",
    description: {
      en: "Retro warm earthy dark palette",
      "zh-CN": "复古暖大地色调深色主题",
      hi: "रेट्रो वार्म अर्थी डार्क थीम",
    },
    appearance: "dark",
    preview: ["#282828", "#1d2021", "#fabd2f", "#b8bb26"],
  },
  {
    ref: "core:paper",
    appId: "core",
    appName: "Built-in",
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
    preview: ["#f7f4ec", "#efeae0", "#9a4c2a", "#3d6b4e"],
  },
  {
    ref: "core:catppuccin-latte",
    appId: "core",
    appName: "Built-in",
    id: "catppuccin-latte",
    label: "Catppuccin Latte",
    description: {
      en: "Soft pastel light counterpart to Catppuccin Mocha",
      "zh-CN": "柔和粉彩浅色主题",
      hi: "सौम्य पेस्टल लाइट थीम",
    },
    appearance: "light",
    preview: ["#eff1f5", "#e6e9ef", "#8839ef", "#40a02b"],
  },
  {
    ref: "core:github-light",
    appId: "core",
    appName: "Built-in",
    id: "github-light",
    label: "GitHub Light",
    description: {
      en: "Crisp high-contrast light palette for tables and code",
      "zh-CN": "高对比清爽浅色主题，适合表格与代码阅读",
      hi: "टेबल और कोड के लिए स्पष्ट हाई-कंट्रास्ट लाइट थीम",
    },
    appearance: "light",
    preview: ["#ffffff", "#f6f8fa", "#0969da", "#1a7f37"],
  },
  {
    ref: "core:solarized-light",
    appId: "core",
    appName: "Built-in",
    id: "solarized-light",
    label: "Solarized Light",
    description: {
      en: "Classic low-glare parchment light palette",
      "zh-CN": "经典低眩光羊皮纸浅色主题",
      hi: "क्लासिक लो-ग्लेयर पार्चमेंट लाइट थीम",
    },
    appearance: "light",
    preview: ["#fdf6e3", "#eee8d5", "#268bd2", "#859900"],
  },
];

export const CORE_LIGHT_ENTRY = BUILTIN_THEMES[0]!;
export const CORE_DARK_ENTRY = BUILTIN_THEMES[1]!;

export function themeText(text: ThemeLocalizedText, language = "en"): string {
  if (typeof text === "string") return text;
  const lower = language.toLowerCase();
  const fallback = text.en ?? Object.values(text)[0] ?? "";
  if (lower.startsWith("zh")) return text["zh-CN"] ?? fallback;
  if (lower.startsWith("hi")) return text.hi ?? fallback;
  return text[language] ?? fallback;
}

export function isThemeRef(value: unknown): value is ThemeRef {
  if (typeof value !== "string" || value.length > 193) return false;
  if (!themeRefPattern.test(value)) return false;
  const separator = value.indexOf(":");
  return separator <= 128 && value.length - separator - 1 <= 64;
}

export function isThemeSelection(value: unknown): value is ThemeSelection {
  return value === "default" || value === "system" || isThemeRef(value);
}

/** Normalize current and legacy theme strings ("light", "dark", "core", "system", "default", "<app>:<id>"). */
export function normalizeThemeSelection(value: unknown): ThemeSelection | null {
  if (value === "light") return "core:light";
  if (value === "dark") return "core:dark";
  if (value === "core") return "default";
  if (isThemeSelection(value)) return value;
  return null;
}

export function isBaseCoreRef(ref: string): boolean {
  return ref === "core:light" || ref === "core:dark";
}

export function resolveTheme({
  selection,
  systemLight = "core:light",
  systemDark = "core:dark",
  defaultRef,
  fallbackSelection = "system",
  systemPrefersDark,
  themes = BUILTIN_THEMES,
  bypassActive = false,
}: {
  selection: ThemeSelection;
  systemLight?: ThemeRef;
  systemDark?: ThemeRef;
  defaultRef?: string | null;
  fallbackSelection?: "system" | ThemeRef;
  systemPrefersDark: boolean;
  themes?: readonly ThemeEntry[];
  bypassActive?: boolean;
}): ResolvedTheme {
  const find = (ref: string) => themes.find((item) => item.ref === ref);
  const baseFallback = systemPrefersDark ? CORE_DARK_ENTRY : CORE_LIGHT_ENTRY;

  if (bypassActive) {
    return {
      entry: baseFallback,
      dark: systemPrefersDark,
      skinAttr: null,
      followingSystem: true,
      bypassActive: true,
    };
  }

  let effective: "system" | ThemeRef;
  if (selection === "default") {
    const normalizedDefault =
      defaultRef && defaultRef !== "core" && defaultRef !== "default"
        ? normalizeThemeSelection(defaultRef)
        : null;
    effective =
      normalizedDefault && normalizedDefault !== "default"
        ? normalizedDefault
        : fallbackSelection;
  } else {
    effective = selection;
  }

  const followingSystem = effective === "system";
  const targetRef: ThemeRef =
    effective === "system"
      ? systemPrefersDark
        ? systemDark
        : systemLight
      : effective;

  const entry =
    find(targetRef) ??
    (followingSystem
      ? systemPrefersDark
        ? CORE_DARK_ENTRY
        : CORE_LIGHT_ENTRY
      : baseFallback);

  const dark =
    entry.appearance === "dark"
      ? true
      : entry.appearance === "light"
        ? false
        : systemPrefersDark;

  return {
    entry,
    dark,
    skinAttr: isBaseCoreRef(entry.ref) ? null : entry.ref,
    followingSystem,
    bypassActive: false,
  };
}

export function hasThemeBypass(search: string): boolean {
  const params = new URLSearchParams(search);
  return params.get("theme") === "core" || params.get("skin") === "core";
}

export function syncMetaThemeColor(
  doc: Document,
  dark: boolean,
  fallbackLight = "#fbfbfd",
  fallbackDark = "#1c1c1c",
): void {
  const root = doc.documentElement;
  const computed = doc.defaultView?.getComputedStyle?.(root);
  const explicit = computed?.getPropertyValue("--harness-theme-color").trim();
  const skinBg = root.dataset.skin
    ? computed?.getPropertyValue("--background").trim()
    : "";
  doc
    .querySelector<HTMLMetaElement>('meta[name="theme-color"]')
    ?.setAttribute(
      "content",
      explicit || skinBg || (dark ? fallbackDark : fallbackLight),
    );
}

export function setDocumentFavicon(
  doc: Document,
  href: string,
  defaultSvgHref?: string,
): void {
  const link = doc.querySelector<HTMLLinkElement>("#a13n-favicon");
  if (!link) return;
  link.href = href;
  const path = href.toLowerCase().split(/[?#]/, 1)[0] ?? "";
  if (
    (defaultSvgHref && href === defaultSvgHref) ||
    path.endsWith(".svg") ||
    href.startsWith("data:image/svg+xml")
  ) {
    link.type = "image/svg+xml";
  } else {
    link.removeAttribute("type");
  }
}

export function clearThemeStylesheets(
  doc: Document,
  keep?: HTMLLinkElement,
): void {
  for (const link of doc.head.querySelectorAll<HTMLLinkElement>(
    "link[data-a13n-skin]",
  )) {
    if (link !== keep) link.remove();
  }
}

const mermaidColorFormat =
  /^(?:#(?:[0-9a-f]{3}|[0-9a-f]{4}|[0-9a-f]{6}|[0-9a-f]{8})|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+(?:\s*,\s*[\d.]+)?\s*\))$/i;

function resolveMermaidColor(
  probe: HTMLElement,
  value: string,
): string | undefined {
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  if (mermaidColorFormat.test(trimmed)) return trimmed;
  probe.style.color = "";
  probe.style.color = trimmed;
  if (!probe.style.color) return undefined;
  const resolved = getComputedStyle(probe).color.trim();
  return mermaidColorFormat.test(resolved) ? resolved : undefined;
}

/** Resolve active skin CSS variables to Mermaid/khroma-safe hex or rgb/rgba strings. */
export function readSkinDiagramTheme(
  doc: Document = document,
): MermaidThemeVariables | undefined {
  const root = doc.documentElement;
  if (!root.dataset.skin) return undefined;
  const computed = getComputedStyle(root);
  const probe = doc.createElement("span");
  probe.style.cssText = "position:fixed;visibility:hidden;pointer-events:none";
  root.append(probe);
  try {
    const color = (...names: string[]) => {
      for (const name of names) {
        const resolved = resolveMermaidColor(
          probe,
          computed.getPropertyValue(name),
        );
        if (resolved) return resolved;
      }
      return undefined;
    };
    const theme: MermaidThemeVariables = {};
    const fontFamily = computed.getPropertyValue("--a13n-font").trim();
    if (fontFamily) theme.fontFamily = fontFamily;
    const background = color("--background");
    if (background) theme.background = background;
    const primaryColor = color("--card", "--muted");
    if (primaryColor) theme.primaryColor = primaryColor;
    const primaryTextColor = color("--foreground");
    if (primaryTextColor) theme.primaryTextColor = primaryTextColor;
    const primaryBorderColor = color("--border", "--muted-foreground");
    if (primaryBorderColor) theme.primaryBorderColor = primaryBorderColor;
    const lineColor = color("--muted-foreground", "--foreground");
    if (lineColor) theme.lineColor = lineColor;
    const secondaryColor = color("--accent", "--muted");
    if (secondaryColor) theme.secondaryColor = secondaryColor;
    const tertiaryColor = color("--muted", "--sidebar");
    if (tertiaryColor) theme.tertiaryColor = tertiaryColor;
    return Object.keys(theme).length > 0 ? theme : undefined;
  } finally {
    probe.remove();
  }
}

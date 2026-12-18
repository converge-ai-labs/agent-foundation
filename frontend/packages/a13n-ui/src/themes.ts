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
      ja: "標準ライト",
      ko: "기본 라이트",
      es: "Claro predeterminado",
      "pt-BR": "Claro padrão",
      de: "Standard hell",
      fr: "Clair par défaut",
    },
    description: {
      en: "Default light palette",
      "zh-CN": "默认浅色配色",
      hi: "डिफ़ॉल्ट लाइट थीम",
      ja: "標準の明るい配色",
      ko: "기본 밝은 색상 팔레트",
      es: "Paleta clara predeterminada",
      "pt-BR": "Paleta clara padrão",
      de: "Helle Standardpalette",
      fr: "Palette claire par défaut",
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
      ja: "標準ダーク",
      ko: "기본 다크",
      es: "Oscuro predeterminado",
      "pt-BR": "Escuro padrão",
      de: "Standard dunkel",
      fr: "Sombre par défaut",
    },
    description: {
      en: "Default dark palette",
      "zh-CN": "默认深色配色",
      hi: "डिफ़ॉल्ट डार्क थीम",
      ja: "標準の暗い配色",
      ko: "기본 어두운 색상 팔레트",
      es: "Paleta oscura predeterminada",
      "pt-BR": "Paleta escura padrão",
      de: "Dunkle Standardpalette",
      fr: "Palette sombre par défaut",
    },
    appearance: "dark",
    preview: ["#111214", "#17181b", "#ececee", "#8b93ff"],
  },
  {
    ref: "core:dracula",
    appId: "core",
    appName: "Built-in",
    id: "dracula",
    label: "Dracula",
    description: {
      en: "Dark palette with purple and pink accents",
      "zh-CN": "经典深色配色，搭配紫粉高亮",
      hi: "बैंगनी और गुलाबी एक्सेंट के साथ डार्क थीम",
      ja: "紫とピンクが映えるダーク配色",
      ko: "보라색과 분홍색이 돋보이는 어두운 팔레트",
      es: "Paleta oscura con toques morados y rosas",
      "pt-BR": "Paleta escura com toques de roxo e rosa",
      de: "Dunkle Palette mit Lila und Rosa",
      fr: "Palette sombre aux touches violettes et roses",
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
      en: "Crisp midnight indigo palette with luminous blue accents",
      "zh-CN": "清透午夜靛蓝深色配色",
      hi: "चमकदार नीले एक्सेंट के साथ मिडनाइट इंडिगो डार्क थीम",
      ja: "深い藍色に鮮やかな青を添えた配色",
      ko: "깊은 남색에 밝은 파란색을 더한 팔레트",
      es: "Paleta índigo oscuro con toques de azul brillante",
      "pt-BR": "Paleta índigo-escura com toques de azul vivo",
      de: "Dunkles Indigo mit leuchtendem Blau",
      fr: "Palette indigo nuit aux accents bleu vif",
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
      "zh-CN": "柔和暖调粉彩深色配色",
      hi: "सौम्य वार्म पेस्टल डार्क थीम",
      ja: "暖かみのあるパステル調のダーク配色",
      ko: "따뜻한 파스텔 톤의 부드러운 어두운 팔레트",
      es: "Paleta oscura con tonos pastel cálidos",
      "pt-BR": "Paleta escura em tons pastel quentes",
      de: "Dunkle Palette mit warmen Pastelltönen",
      fr: "Palette sombre aux tons pastel chauds",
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
      "zh-CN": "冷静低眩光蓝灰深色配色",
      hi: "शांत आर्कटिक ब्लू-स्लेट डार्क थीम",
      ja: "落ち着いた青灰色のダーク配色",
      ko: "차분한 청회색의 어두운 팔레트",
      es: "Paleta oscura en tonos azul pizarra",
      "pt-BR": "Paleta escura em tons de azul-acinzentado",
      de: "Dunkle Palette in kühlem Blaugrau",
      fr: "Palette sombre aux tons bleu ardoise",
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
      "zh-CN": "复古暖大地色调深色配色",
      hi: "रेट्रो वार्म अर्थी डार्क थीम",
      ja: "レトロで暖かみのあるアースカラーのダーク配色",
      ko: "따뜻한 흙빛이 감도는 복고풍 어두운 팔레트",
      es: "Paleta oscura retro en tonos tierra cálidos",
      "pt-BR": "Paleta escura retrô em tons terrosos quentes",
      de: "Dunkle Retropalette in warmen Erdtönen",
      fr: "Palette sombre rétro aux tons terre chauds",
    },
    appearance: "dark",
    preview: ["#282828", "#1d2021", "#fabd2f", "#b8bb26"],
  },
  {
    ref: "core:paper",
    appId: "core",
    appName: "Built-in",
    id: "paper",
    label: "Warm Paper",
    description: {
      en: "Warm paper light palette for daylight reading",
      "zh-CN": "柔和暖纸浅色配色，适合日间阅读",
      hi: "दिन की रोशनी में पढ़ने के लिए वार्म लाइट थीम",
      ja: "日中の読書に適した、紙のような暖色系のライト配色",
      ko: "낮에 읽기 좋은 종이빛의 따뜻하고 밝은 팔레트",
      es: "Paleta clara en tonos papel para leer de día",
      "pt-BR": "Paleta clara em tons de papel para leitura diurna",
      de: "Warme Papierfarben zum Lesen bei Tageslicht",
      fr: "Palette papier aux tons chauds pour lire de jour",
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
      en: "Soft pastel light palette",
      "zh-CN": "柔和粉彩浅色配色",
      hi: "सौम्य पेस्टल लाइट थीम",
      ja: "やわらかなパステル調のライト配色",
      ko: "부드러운 파스텔 톤의 밝은 팔레트",
      es: "Paleta clara en tonos pastel suaves",
      "pt-BR": "Paleta clara em tons pastel suaves",
      de: "Helle Palette in sanften Pastelltönen",
      fr: "Palette claire aux tons pastel doux",
    },
    appearance: "light",
    preview: ["#eff1f5", "#e6e9ef", "#8839ef", "#40a02b"],
  },
  {
    ref: "core:github-light",
    appId: "core",
    appName: "Built-in",
    id: "github-light",
    label: "Crisp Light",
    description: {
      en: "Crisp high-contrast light palette for tables and code",
      "zh-CN": "高对比清爽浅色配色，适合表格与代码阅读",
      hi: "टेबल और कोड के लिए स्पष्ट हाई-कंट्रास्ट लाइट थीम",
      ja: "表とコードが読みやすい高コントラストのライト配色",
      ko: "표와 코드를 읽기 좋은 고대비 밝은 팔레트",
      es: "Paleta clara de alto contraste para tablas y código",
      "pt-BR": "Paleta clara de alto contraste para tabelas e código",
      de: "Kontrastreiche helle Palette für Tabellen und Code",
      fr: "Palette claire et contrastée pour les tableaux et le code",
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
      "zh-CN": "经典低眩光羊皮纸浅色配色",
      hi: "क्लासिक लो-ग्लेयर पार्चमेंट लाइट थीम",
      ja: "まぶしさを抑えたクラシックな羊皮紙風のライト配色",
      ko: "눈부심을 줄인 고전적인 양피지 색상의 밝은 팔레트",
      es: "Paleta clara clásica en tonos pergamino, sin reflejos intensos",
      "pt-BR": "Paleta clara clássica em tons de pergaminho, com pouco brilho",
      de: "Klassische, blendfreie Palette in hellen Pergamenttönen",
      fr: "Palette parchemin classique à la luminosité douce",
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

import { localeInfo, type Locale } from "../src/locales.ts";
export { locales, type Locale } from "../src/locales.ts";

export const ORIGIN = "https://a13n.dev";
export const USE_CASES_PATH = "/use-cases/";
export const INTEGRATIONS_PATH = "/integrations/";
export const BLOG_PATH = "/blog/";
export const OG_WIDTH = 1200;
export const OG_HEIGHT = 630;
export const SOCIAL_IMAGE = `${ORIGIN}/social-preview.png`;

export const blogPath = (locale: Locale) =>
  locale === "en" ? BLOG_PATH : `${BLOG_PATH}${locale}/`;
export const postPath = (post: { slug: string; locale: Locale }) =>
  `${blogPath(post.locale)}${post.slug}/`;
export const rssPath = (locale: Locale) => `${blogPath(locale)}rss.xml`;
export const ogPath = (pagePath: string) => `${pagePath}og.png`;

export const messages = {
  en: {
    title: "Blog",
    name: "a13n blog",
    tagline: "Notes from the team building a13n",
    description:
      "Engineering notes and benchmarks from Agent Foundation (a13n), the open-source project behind Harness, Harness UI, and Service.",
    home: "Home",
    brand: "a13n home",
    primary: "Primary",
    footer: "Footer",
    integrations: "Integrations",
    useCases: "Use cases",
    docs: "Docs",
    back: "Blog",
    contents: "On this page",
    keep: "Keep reading",
    reportAuthor: "Original report by",
    reportLink: "Read original report",
    notes: "Notes",
    noteBack: "Back to reference",
    anchor: "Section link",
    copy: "Copy",
    copied: "Copied",
    ogFooter: "Engineering notes · Benchmarks",
    reading: ["{n} min read", "{n} min"],
  },
  "zh-CN": {
    title: "博客",
    name: "a13n 博客",
    tagline: "来自 a13n 团队的工程笔记",
    description:
      "a13n 团队的工程笔记与基准评测，记录我们如何构建开源托管 AI agent 服务。",
    home: "首页",
    brand: "a13n 首页",
    primary: "主导航",
    footer: "页脚导航",
    integrations: "集成",
    useCases: "使用场景",
    docs: "文档",
    back: "返回博客",
    contents: "本页内容",
    keep: "继续阅读",
    reportAuthor: "原报告作者",
    reportLink: "阅读原报告",
    notes: "注释",
    noteBack: "返回正文",
    anchor: "章节链接",
    copy: "复制",
    copied: "已复制",
    ogFooter: "工程笔记 · 基准评测",
    reading: ["{n} 分钟阅读", "{n} 分钟"],
  },
  ja: {
    title: "ブログ",
    name: "a13n ブログ",
    tagline: "a13n 開発チームの技術ノート",
    description:
      "オープンソースのマネージド AIエージェントを開発する a13n チームの技術ノートとベンチマークです。",
    home: "ホーム",
    brand: "a13n ホーム",
    primary: "メインナビゲーション",
    footer: "フッター",
    integrations: "連携",
    useCases: "ユースケース",
    docs: "ドキュメント",
    back: "ブログに戻る",
    contents: "目次",
    keep: "関連記事",
    reportAuthor: "原著者",
    reportLink: "元のレポートを読む",
    notes: "注記",
    noteBack: "本文に戻る",
    anchor: "この節へのリンク",
    copy: "コピー",
    copied: "コピーしました",
    ogFooter: "技術ノート · ベンチマーク",
    reading: ["読了まで {n} 分", "{n} 分"],
  },
  ko: {
    title: "블로그",
    name: "a13n 블로그",
    tagline: "a13n 팀의 개발 노트",
    description:
      "오픈소스 매니지드 AI 에이전트를 만드는 a13n 팀의 개발 노트와 벤치마크를 소개합니다.",
    home: "홈",
    brand: "a13n 홈",
    primary: "주 메뉴",
    footer: "하단 메뉴",
    integrations: "연동",
    useCases: "활용 사례",
    docs: "문서",
    back: "블로그로 돌아가기",
    contents: "목차",
    keep: "함께 읽기",
    reportAuthor: "원문 작성자",
    reportLink: "원문 보고서 읽기",
    notes: "주석",
    noteBack: "본문으로 돌아가기",
    anchor: "이 섹션 링크",
    copy: "복사",
    copied: "복사했습니다",
    ogFooter: "개발 노트 · 벤치마크",
    reading: ["읽는 데 {n}분", "{n}분"],
  },
  es: {
    title: "Blog",
    name: "Blog de a13n",
    tagline: "Notas del equipo de a13n",
    description:
      "Notas técnicas y benchmarks del equipo que desarrolla a13n, un servicio de código abierto para agentes de IA gestionados.",
    home: "Inicio",
    brand: "Inicio de a13n",
    primary: "Navegación principal",
    footer: "Pie de página",
    integrations: "Integraciones",
    useCases: "Casos de uso",
    docs: "Documentación",
    back: "Volver al blog",
    contents: "En esta página",
    keep: "Sigue leyendo",
    reportAuthor: "Autoría del informe original",
    reportLink: "Leer el informe original",
    notes: "Notas",
    noteBack: "Volver a la referencia",
    anchor: "Enlace a esta sección",
    copy: "Copiar",
    copied: "Copiado",
    ogFooter: "Notas técnicas · Benchmarks",
    reading: ["{n} min de lectura", "{n} min"],
  },
  "pt-BR": {
    title: "Blog",
    name: "Blog do a13n",
    tagline: "Notas da equipe do a13n",
    description:
      "Notas técnicas e benchmarks da equipe que desenvolve o a13n, um serviço de código aberto para agentes de IA gerenciados.",
    home: "Início",
    brand: "Página inicial do a13n",
    primary: "Navegação principal",
    footer: "Rodapé",
    integrations: "Integrações",
    useCases: "Casos de uso",
    docs: "Documentação",
    back: "Voltar ao blog",
    contents: "Nesta página",
    keep: "Continue lendo",
    reportAuthor: "Autoria do relatório original",
    reportLink: "Ler o relatório original",
    notes: "Notas",
    noteBack: "Voltar à referência",
    anchor: "Link para esta seção",
    copy: "Copiar",
    copied: "Copiado",
    ogFooter: "Notas técnicas · Benchmarks",
    reading: ["{n} min de leitura", "{n} min"],
  },
  de: {
    title: "Blog",
    name: "a13n-Blog",
    tagline: "Aus der Entwicklung von a13n",
    description:
      "Technische Notizen und Benchmarks vom a13n-Team, das einen Open-Source-Dienst für verwaltete KI-Agenten entwickelt.",
    home: "Startseite",
    brand: "a13n-Startseite",
    primary: "Hauptnavigation",
    footer: "Fußzeile",
    integrations: "Integrationen",
    useCases: "Anwendungsfälle",
    docs: "Doku",
    back: "Zum Blog",
    contents: "Auf dieser Seite",
    keep: "Weiterlesen",
    reportAuthor: "Verfasst von",
    reportLink: "Originalbericht lesen",
    notes: "Anmerkungen",
    noteBack: "Zurück zum Verweis",
    anchor: "Link zu diesem Abschnitt",
    copy: "Kopieren",
    copied: "Kopiert",
    ogFooter: "Technische Notizen · Benchmarks",
    reading: ["{n} Min. Lesezeit", "{n} Min."],
  },
  fr: {
    title: "Blog",
    name: "Blog a13n",
    tagline: "Le carnet technique de l’équipe a13n",
    description:
      "Notes techniques et benchmarks de l’équipe qui développe a13n, un service open source pour les agents IA managés.",
    home: "Accueil",
    brand: "Accueil a13n",
    primary: "Navigation principale",
    footer: "Pied de page",
    integrations: "Intégrations",
    useCases: "Cas d’usage",
    docs: "Docs",
    back: "Retour au blog",
    contents: "Sur cette page",
    keep: "À lire aussi",
    reportAuthor: "Auteur du rapport original",
    reportLink: "Lire le rapport original",
    notes: "Notes",
    noteBack: "Revenir à la référence",
    anchor: "Lien vers cette section",
    copy: "Copier",
    copied: "Copié",
    ogFooter: "Notes techniques · Benchmarks",
    reading: ["{n} min de lecture", "{n} min"],
  },
};

export const esc = (value: string) =>
  value.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

export const day = (
  date: string,
  locale: Locale,
  month: "short" | "long" = "short",
) =>
  locale === "zh-CN"
    ? date
    : new Intl.DateTimeFormat(locale, {
        year: "numeric",
        month,
        day: "numeric",
        timeZone: "UTC",
      }).format(new Date(`${date}T00:00:00Z`));

export const readingTime = (minutes: number, locale: Locale, full = true) =>
  messages[locale].reading[full ? 0 : 1].replace("{n}", String(minutes));

export function alternates(
  available: readonly Locale[],
  path: (locale: Locale) => string,
) {
  if (available.length < 2) return "";
  return [
    ...available.map(
      (locale) => [localeInfo[locale].hreflang, locale] as const,
    ),
    ["x-default", available[0]] as const,
  ]
    .map(
      ([lang, locale]) =>
        `<link rel="alternate" hreflang="${lang}" href="${ORIGIN}${path(locale)}" />`,
    )
    .join("\n    ");
}

export function ogAlternates(locale: Locale, available: readonly Locale[]) {
  return available
    .filter((other) => other !== locale)
    .map(
      (other) =>
        `<meta property="og:locale:alternate" content="${localeInfo[other].og}" />`,
    )
    .join("\n    ");
}

export function navDocsLink(locale: Locale, path: string) {
  const label = messages[locale].docs;
  const content =
    locale === "es" || locale === "pt-BR"
      ? `<span class="nav-docs-full">${label}</span><span class="nav-docs-short" aria-hidden="true">Docs</span>`
      : label;
  return `<a href="${path}" aria-label="${label}">${content}</a>`;
}

export function languageSwitch(
  locale: Locale,
  available: readonly Locale[],
  path: (locale: Locale) => string,
  blog = false,
) {
  if (available.length < 2) return "";
  const current = localeInfo[locale];
  const choices = available.map((choice) => {
    const { name, hreflang } = localeInfo[choice];
    return choice === locale
      ? `<li><span lang="${choice}" aria-current="page">${name}</span></li>`
      : `<li><a href="${path(choice)}" lang="${choice}" hreflang="${hreflang}"${blog ? ` data-blog-locale="${choice}"` : ""}>${name}</a></li>`;
  });
  return `<details class="locale-switch"><summary><span class="vh">${current.label}: </span><span lang="${locale}">${current.short}</span><svg class="locale-globe" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" aria-hidden="true"><circle cx="8" cy="8" r="6.5"/><ellipse cx="8" cy="8" rx="3" ry="6.5"/><path d="M1.5 8h13"/></svg></summary><ul>${choices.join("")}</ul></details>`;
}

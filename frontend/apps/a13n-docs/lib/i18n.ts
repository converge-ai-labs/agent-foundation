import { defineI18n } from "fumadocs-core/i18n";

export const ALL_SUPPORTED_LOCALES = [
  "en",
  "zh-CN",
  "ja",
  "ko",
  "es",
  "pt-BR",
  "de",
  "fr",
] as const;
export type Locale = (typeof ALL_SUPPORTED_LOCALES)[number];

// Recognize staged translations without publishing them until the locale is enabled.
export const activeLocales: readonly Locale[] = ["en", "zh-CN"];
export const defaultLocale = "en";
export const i18n = defineI18n({
  languages: [...ALL_SUPPORTED_LOCALES],
  defaultLanguage: defaultLocale,
  hideLocale: "default-locale",
  fallbackLanguage: null,
});

export const languages = {
  en: { label: "English", compact: "EN", hreflang: "en", openGraph: "en_US" },
  "zh-CN": {
    label: "简体中文",
    compact: "中文",
    hreflang: "zh-Hans",
    openGraph: "zh_CN",
  },
  ja: {
    label: "日本語",
    compact: "日本語",
    hreflang: "ja",
    openGraph: "ja_JP",
  },
  ko: {
    label: "한국어",
    compact: "한국어",
    hreflang: "ko",
    openGraph: "ko_KR",
  },
  es: { label: "Español", compact: "ES", hreflang: "es", openGraph: "es_ES" },
  "pt-BR": {
    label: "Português (Brasil)",
    compact: "PT-BR",
    hreflang: "pt-BR",
    openGraph: "pt_BR",
  },
  de: { label: "Deutsch", compact: "DE", hreflang: "de", openGraph: "de_DE" },
  fr: { label: "Français", compact: "FR", hreflang: "fr", openGraph: "fr_FR" },
} satisfies Record<
  Locale,
  { label: string; compact: string; hreflang: string; openGraph: string }
>;

export function isLocale(value: string): value is Locale {
  return Object.hasOwn(languages, value);
}

export function fileLocale(path: string): Locale {
  const suffix = /\.([^.\/]+)\.(?:mdx?|json)$/.exec(path)?.[1];
  return suffix && isLocale(suffix) ? suffix : defaultLocale;
}

/** Only human pages have locale prefixes; reference downloads keep their URLs. */
export function localeUrl(url: string, locale: Locale) {
  if (!url.startsWith("/") || url.startsWith("//")) return url;
  const prefix = /^\/([^/?#]+)/.exec(url);
  const stripped =
    prefix && isLocale(prefix[1]) ? url.slice(prefix[0].length) : url;
  const path = stripped.startsWith("/") ? stripped : `/${stripped}`;
  if (
    /^\/(?:api|md|reference|_next)(?:[/?#]|$)/.test(path) ||
    /^\/(?:llms(?:-full)?\.txt|LICENSE\.coss)(?:[?#]|$)/.test(path)
  )
    return path;
  return locale === defaultLocale ? path : `/${locale}${path}`;
}

export const messages = {
  en: {
    description:
      "The open-source, self-hosted foundation for AI agents: the Harness library, the managed Service, and the Harness UI workbench.",
    home: "a13n docs home",
    website: "a13n website",
    language: "Choose a language",
    theme: "Toggle dark theme",
    github: "GitHub repository",
    navigation: "Open navigation",
    pages: "Pages",
    next: "Next",
    previous: "Previous",
    open: "Open",
    openGitHub: "Open in GitHub",
    markdown: "View as Markdown",
    openChatGPT: "Open in ChatGPT",
    openClaude: "Open in Claude",
    openCursor: "Open in Cursor",
    prompt: "Read {url}, I want to ask questions about it.",
    getStarted: "Get started",
    overview: "Overview",
    notFound: "Page not found",
    notFoundDescription:
      "This page does not exist or has moved. Start again from a section below, or search the docs.",
  },
  "zh-CN": {
    description:
      "开源、可自托管的 AI agent 基础：用 Harness 在应用中运行 agent，用 Service 管理执行，或通过 Harness UI 交互式工作。",
    home: "a13n 文档首页",
    website: "a13n 官网",
    language: "选择语言",
    theme: "切换深色模式",
    github: "GitHub 仓库",
    navigation: "打开导航",
    pages: "文档导航",
    next: "下一篇",
    previous: "上一篇",
    open: "打开",
    openGitHub: "在 GitHub 中打开",
    markdown: "查看英文 Markdown",
    openChatGPT: "在 ChatGPT 中打开",
    openClaude: "在 Claude 中打开",
    openCursor: "在 Cursor 中打开",
    prompt: "请阅读 {url}，我想就其中的内容提问。",
    getStarted: "开始使用",
    overview: "概览",
    notFound: "找不到这个页面",
    notFoundDescription:
      "这个页面可能已被移除或更换了地址。可以从下方入口继续浏览，也可以搜索文档。",
  },
  ja: {
    description:
      "AIエージェントのための、セルフホスト可能なオープンソース基盤。Harness ライブラリ、実行を管理する Service、対話型の Harness UI を提供します。",
    home: "a13n ドキュメントのホーム",
    website: "a13n ウェブサイト",
    language: "言語を選択",
    theme: "ダークモードを切り替え",
    github: "GitHub リポジトリ",
    navigation: "ナビゲーションを開く",
    pages: "ページ",
    next: "次へ",
    previous: "前へ",
    open: "開く",
    openGitHub: "GitHub で開く",
    markdown: "英語の Markdown を表示",
    openChatGPT: "ChatGPT で開く",
    openClaude: "Claude で開く",
    openCursor: "Cursor で開く",
    prompt: "{url} を読んでください。内容について質問があります。",
    getStarted: "はじめに",
    overview: "概要",
    notFound: "ページが見つかりません",
    notFoundDescription:
      "ページが見つからないか、移動されています。下のセクションを開くか、ドキュメントを検索してください。",
  },
  ko: {
    description:
      "셀프 호스팅할 수 있는 오픈소스 AI 에이전트 기반입니다. Harness 라이브러리, 실행을 관리하는 Service, 대화형 작업 공간인 Harness UI를 제공합니다.",
    home: "a13n 문서 홈",
    website: "a13n 웹사이트",
    language: "언어 선택",
    theme: "다크 모드 전환",
    github: "GitHub 저장소",
    navigation: "탐색 메뉴 열기",
    pages: "페이지",
    next: "다음",
    previous: "이전",
    open: "열기",
    openGitHub: "GitHub에서 열기",
    markdown: "영어 Markdown 보기",
    openChatGPT: "ChatGPT에서 열기",
    openClaude: "Claude에서 열기",
    openCursor: "Cursor에서 열기",
    prompt: "{url}을 읽어 주세요. 내용에 대해 질문하고 싶습니다.",
    getStarted: "시작하기",
    overview: "개요",
    notFound: "페이지를 찾을 수 없습니다",
    notFoundDescription:
      "페이지가 삭제되었거나 이동했습니다. 아래 섹션으로 이동하거나 문서를 검색해 보세요.",
  },
  es: {
    description:
      "La base de código abierto y autohospedada para agentes de IA: la biblioteca Harness, el entorno gestionado Service y el espacio de trabajo interactivo Harness UI.",
    home: "Inicio de la documentación de a13n",
    website: "Sitio web de a13n",
    language: "Elegir idioma",
    theme: "Alternar el tema oscuro",
    github: "Repositorio de GitHub",
    navigation: "Abrir navegación",
    pages: "Páginas",
    next: "Siguiente",
    previous: "Anterior",
    open: "Abrir",
    openGitHub: "Abrir en GitHub",
    markdown: "Ver Markdown en inglés",
    openChatGPT: "Abrir en ChatGPT",
    openClaude: "Abrir en Claude",
    openCursor: "Abrir en Cursor",
    prompt: "Lee {url}. Quiero hacer preguntas sobre su contenido.",
    getStarted: "Empezar",
    overview: "Descripción general",
    notFound: "Página no encontrada",
    notFoundDescription:
      "Esta página no existe o se ha movido. Elige una sección de abajo o busca en la documentación.",
  },
  "pt-BR": {
    description:
      "A base de código aberto e auto-hospedada para agentes de IA: a biblioteca Harness, a execução gerenciada do Service e o ambiente interativo Harness UI.",
    home: "Início da documentação do a13n",
    website: "Site do a13n",
    language: "Escolher idioma",
    theme: "Alternar tema escuro",
    github: "Repositório no GitHub",
    navigation: "Abrir navegação",
    pages: "Páginas",
    next: "Próxima",
    previous: "Anterior",
    open: "Abrir",
    openGitHub: "Abrir no GitHub",
    markdown: "Ver Markdown em inglês",
    openChatGPT: "Abrir no ChatGPT",
    openClaude: "Abrir no Claude",
    openCursor: "Abrir no Cursor",
    prompt: "Leia {url}. Quero fazer perguntas sobre o conteúdo.",
    getStarted: "Primeiros passos",
    overview: "Visão geral",
    notFound: "Página não encontrada",
    notFoundDescription:
      "Esta página não existe ou mudou de endereço. Acesse uma seção abaixo ou pesquise na documentação.",
  },
  de: {
    description:
      "Die selbst gehostete Open-Source-Basis für KI-Agenten: die Harness-Bibliothek, verwaltete Ausführung mit Service und die interaktive Arbeitsoberfläche Harness UI.",
    home: "Startseite der a13n-Dokumentation",
    website: "a13n-Website",
    language: "Sprache auswählen",
    theme: "Dunkelmodus umschalten",
    github: "GitHub-Repository",
    navigation: "Navigation öffnen",
    pages: "Seiten",
    next: "Weiter",
    previous: "Zurück",
    open: "Öffnen",
    openGitHub: "Auf GitHub öffnen",
    markdown: "Englisches Markdown anzeigen",
    openChatGPT: "In ChatGPT öffnen",
    openClaude: "In Claude öffnen",
    openCursor: "In Cursor öffnen",
    prompt: "Lies {url}. Ich habe Fragen zum Inhalt.",
    getStarted: "Erste Schritte",
    overview: "Übersicht",
    notFound: "Seite nicht gefunden",
    notFoundDescription:
      "Diese Seite existiert nicht oder wurde verschoben. Wähle unten einen Bereich oder suche in der Dokumentation.",
  },
  fr: {
    description:
      "Le socle open source et auto-hébergé pour les agents IA : la bibliothèque Harness, l’exécution managée avec Service et l’espace de travail interactif Harness UI.",
    home: "Accueil de la documentation a13n",
    website: "Site web a13n",
    language: "Choisir une langue",
    theme: "Basculer le thème sombre",
    github: "Dépôt GitHub",
    navigation: "Ouvrir la navigation",
    pages: "Pages",
    next: "Suivant",
    previous: "Précédent",
    open: "Ouvrir",
    openGitHub: "Ouvrir sur GitHub",
    markdown: "Voir le Markdown en anglais",
    openChatGPT: "Ouvrir dans ChatGPT",
    openClaude: "Ouvrir dans Claude",
    openCursor: "Ouvrir dans Cursor",
    prompt: "Lisez {url}. Je souhaite poser des questions sur son contenu.",
    getStarted: "Premiers pas",
    overview: "Vue d’ensemble",
    notFound: "Page introuvable",
    notFoundDescription:
      "Cette page n’existe pas ou a été déplacée. Ouvrez une section ci-dessous ou lancez une recherche dans la documentation.",
  },
} satisfies Record<Locale, Record<string, string>>;

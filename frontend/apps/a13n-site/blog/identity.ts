export const ORIGIN = "https://a13n.dev";
export const BLOG_PATH = "/blog/";
export const OG_WIDTH = 1200;
export const OG_HEIGHT = 630;
export const SOCIAL_IMAGE = `${ORIGIN}/social-preview.png`;

export const locales = ["en", "zh-CN"] as const;
export type Locale = (typeof locales)[number];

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
      "Notes from the team building a13n, the open-source managed agent service.",
    home: "Home",
    brand: "a13n home",
    primary: "Primary",
    footer: "Footer",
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
    ogLocale: "en_US",
    ogFooter: "Engineering notes · Benchmarks",
    rssLanguage: "en-US",
  },
  "zh-CN": {
    title: "博客",
    name: "a13n 博客",
    tagline: "来自 a13n 团队的工程笔记",
    description:
      "a13n 团队的工程笔记与基准评测，记录我们如何构建开源托管 agent 服务。",
    home: "首页",
    brand: "a13n 首页",
    primary: "主导航",
    footer: "页脚导航",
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
    ogLocale: "zh_CN",
    ogFooter: "工程笔记 · 基准评测",
    rssLanguage: "zh-CN",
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
    : new Date(`${date}T00:00:00Z`).toLocaleDateString("en-US", {
        year: "numeric",
        month,
        day: "numeric",
        timeZone: "UTC",
      });

export const readingTime = (minutes: number, locale: Locale, full = true) =>
  locale === "zh-CN"
    ? `${minutes} 分钟阅读`
    : `${minutes} min${full ? " read" : ""}`;

import { docsPath, homePath, localeInfo } from "../src/locales.ts";
import {
  project,
  projectRef,
  publisher,
  publisherRef,
} from "../src/structured-data.ts";
import type { AuthorProfile, Post } from "./posts.ts";
import type { Heading } from "./markdown.ts";

import {
  alternates,
  blogPath,
  INTEGRATIONS_PATH,
  USE_CASES_PATH,
  languageSwitch,
  navDocsLink,
  ogAlternates,
  messages,
  type Locale,
  day,
  esc,
  OG_HEIGHT,
  OG_WIDTH,
  ogPath,
  ORIGIN,
  postPath,
  readingTime,
  rssPath,
} from "./identity.ts";

const GITHUB = "https://github.com/converge-ai-labs/agent-foundation";

const image = (path: string) => ({
  "@type": "ImageObject",
  url: `${ORIGIN}${ogPath(path)}`,
  width: OG_WIDTH,
  height: OG_HEIGHT,
});

export type SiteSection = "blog" | "integrations" | "use-cases";

function sectionIndex(section: SiteSection, locale: Locale) {
  const m = messages[locale];
  if (section === "integrations")
    return { name: m.integrations, path: INTEGRATIONS_PATH };
  if (section === "use-cases")
    return { name: m.useCases, path: USE_CASES_PATH };
  return { name: m.title, path: blogPath(locale) };
}

function breadcrumbs(
  locale: Locale,
  section: SiteSection,
  path: string,
  title: string,
) {
  const index = sectionIndex(section, locale);
  const crumbs = [
    { name: messages[locale].home, item: `${ORIGIN}${homePath(locale)}` },
    { name: index.name, item: `${ORIGIN}${index.path}` },
  ];
  if (path !== index.path)
    crumbs.push({ name: title, item: `${ORIGIN}${path}` });
  return {
    "@type": "BreadcrumbList",
    inLanguage: locale,
    itemListElement: crumbs.map((crumb, index) => ({
      "@type": "ListItem",
      position: index + 1,
      ...crumb,
    })),
  };
}

interface Head {
  section: SiteSection;
  path: string;
  client: `/src/${string}.ts`;
  locale: Locale;
  title: string;
  description: string;
  data: object;
  post?: Post;
  availableLocales: readonly Locale[];
}

export function htmlPage(
  {
    section,
    path,
    client,
    locale,
    title,
    description,
    data,
    post,
    availableLocales,
  }: Head,
  body: string,
) {
  const m = messages[locale];
  const blog = blogPath(locale);
  const docs = docsPath(locale);
  const localizedPath = (edition: Locale) =>
    section !== "blog"
      ? path
      : post
        ? postPath({ slug: post.slug, locale: edition })
        : blogPath(edition);
  const current = (item: SiteSection, href: string) =>
    section === item
      ? ` aria-current="${path === href ? "page" : "true"}"`
      : "";
  const url = `${ORIGIN}${path}`;
  const social = image(path);
  const alt =
    section !== "blog"
      ? title
      : `${m.name}${locale === "zh-CN" || locale === "ja" ? "：" : ": "}${post?.title ?? m.tagline}`;
  const articleMeta = post
    ? [
        `    <meta property="article:published_time" content="${esc(post.date)}" />`,
        ...post.authors.map(
          (author) =>
            `    <meta property="article:author" content="${esc(typeof author === "string" ? author : author.url)}" />`,
        ),
      ].join("\n") + "\n"
    : "";
  // "<" is escaped so a title can never close the script element.
  const structured = JSON.stringify({
    "@context": "https://schema.org",
    "@graph": [
      section === "blog"
        ? { ...data, about: projectRef, publisher: publisherRef }
        : data,
      breadcrumbs(locale, section, path, title),
      ...(section === "blog" ? [project, publisher] : []),
    ],
  }).replace(/</g, "\\u003c");
  return `<!doctype html>
<html lang="${locale}">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>${esc(title)} — a13n</title>
    <meta name="description" content="${esc(description)}" />
    <meta name="theme-color" content="#fbfbfd" />
    <link rel="canonical" href="${url}" />
    ${alternates(availableLocales, localizedPath)}
    ${section === "blog" ? `<link rel="alternate" type="application/rss+xml" title="${m.name}" href="${ORIGIN}${rssPath(locale)}" />` : ""}
    <script type="application/ld+json">${structured}</script>
    <meta property="og:site_name" content="a13n" />
    <meta property="og:locale" content="${localeInfo[locale].og}" />
    ${ogAlternates(locale, availableLocales)}
    <meta property="og:type" content="${post ? "article" : "website"}" />
    <meta property="og:url" content="${url}" />
    <meta property="og:title" content="${esc(title)} — a13n" />
    <meta property="og:description" content="${esc(description)}" />
    <meta property="og:image" content="${social.url}" />
    <meta property="og:image:type" content="image/png" />
    <meta property="og:image:width" content="${social.width}" />
    <meta property="og:image:height" content="${social.height}" />
    <meta property="og:image:alt" content="${esc(alt)}" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="twitter:title" content="${esc(title)} — a13n" />
    <meta name="twitter:description" content="${esc(description)}" />
    <meta name="twitter:image" content="${social.url}" />
    <meta name="twitter:image:alt" content="${esc(alt)}" />
${articleMeta}    <link rel="icon" type="image/svg+xml" href="/node_modules/a13n-ui/src/brand/a13n-logo.svg" />
    <link rel="preload" as="font" type="font/woff2" crossorigin href="/node_modules/@fontsource-variable/space-grotesk/files/space-grotesk-latin-wght-normal.woff2" />
    <script type="module" src="${client}"></script>
  </head>
  <body>
    <header class="nav solid blog-nav">
      <a class="brand" href="${homePath(locale)}" aria-label="${m.brand}">
        <span data-mark="20"></span>
        <span class="brand-word">a13n</span>
      </a>
      <nav class="nav-links" aria-label="${m.primary}">
        ${navDocsLink(locale, docs)}
        <a href="${USE_CASES_PATH}"${current("use-cases", USE_CASES_PATH)}>${m.useCases}</a>
        <a href="${INTEGRATIONS_PATH}"${current("integrations", INTEGRATIONS_PATH)}>${m.integrations}</a>
        <a href="${blog}"${current("blog", blog)}>${m.title}</a>
        <a href="${GITHUB}" data-stars>GitHub</a>
        ${languageSwitch(locale, availableLocales, localizedPath, true)}
      </nav>
    </header>
${body}
    <footer class="foot">
      <div class="wrap foot-row">
        <img src="/src/assets/converge-ai-lockup.svg" alt="Converge AI" />
        <nav aria-label="${m.footer}">
          <a href="${docs}">${m.docs}</a>
          <a href="${USE_CASES_PATH}">${m.useCases}</a>
          <a href="${INTEGRATIONS_PATH}">${m.integrations}</a>
          <a href="${blog}">${m.title}</a>
          <a href="${GITHUB}">GitHub</a>
          <span>Apache 2.0</span>
        </nav>
      </div>
    </footer>
  </body>
</html>
`;
}

const plate = (post: Post) =>
  post.cover ? `<div class="plate">${post.cover}</div>` : "";

const meta = (post: Post) =>
  `<span class="meta"><time datetime="${post.date}">${day(post.date, post.locale)}</time><i></i>${readingTime(post.minutes, post.locale, false)}</span>`;

function authorLink(author: AuthorProfile, label = "") {
  return `<a class="author-link" href="${esc(author.url)}"><img src="${esc(author.avatar)}" alt="" width="28" height="28" referrerpolicy="no-referrer" /><span>${label ? `<span class="report-label">${esc(label)}</span> ` : ""}${esc(author.name)}</span></a>`;
}

function credit(post: Post) {
  if (!post.report)
    return `<span class="author-credit">${post.authors.map((author) => (typeof author === "string" ? `<span>${esc(author)}</span>` : authorLink(author))).join(", ")}</span>`;
  const { author, url } = post.report;
  const m = messages[post.locale];
  return `<span class="author-credit">${authorLink(author, m.reportAuthor)}<a class="report-source" href="${esc(url)}">${m.reportLink} <span aria-hidden="true">↗</span></a></span>`;
}

const card = (post: Post, level: 2 | 3) => `<li class="item">
          <a href="${postPath(post)}">
            ${plate(post)}
            <h${level} class="i-title">${esc(post.title)}</h${level}>
            <p class="i-dek">${esc(post.description)}</p>
            ${meta(post)}
          </a>
        </li>`;

export function indexPage(
  posts: Post[],
  locale: Locale = "en",
  availableLocales: readonly Locale[] = [locale],
) {
  const [lead, ...rest] = posts;
  if (!lead) throw new Error(`No published blog posts for ${locale}`);
  const m = messages[locale];
  const path = blogPath(locale);
  const url = `${ORIGIN}${path}`;
  const cjk = locale === "ja" || locale === "zh-CN";
  const body = `    <main>
      <header class="wrap head">
        <h1 class="statement">${m.title}${cjk ? "。" : ". "}<span class="dim">${m.tagline}${cjk ? "" : "."}</span></h1>
      </header>
      <div class="wrap">
        <a class="lead" href="${postPath(lead)}">
          ${plate(lead)}
          <span class="l-text">
            <h2 class="l-title">${esc(lead.title)}</h2>
            <p class="l-dek">${esc(lead.description)}</p>
            ${meta(lead)}
          </span>
        </a>
      </div>${
        rest.length
          ? `
      <ol class="wrap grid">
        ${rest.map((post) => card(post, 2)).join("\n        ")}
      </ol>`
          : ""
      }
    </main>`;
  return htmlPage(
    {
      section: "blog",
      path,
      client: "/src/blog.ts",
      locale,
      availableLocales,
      title: m.title,
      description: m.description,
      data: {
        "@type": "Blog",
        "@id": `${url}#blog`,
        inLanguage: locale,
        name: m.name,
        description: m.description,
        url,
        image: image(path),
        blogPost: posts.map((post) => ({
          "@type": "BlogPosting",
          inLanguage: locale,
          headline: post.title,
          url: `${ORIGIN}${postPath(post)}`,
          datePublished: post.date,
          image: image(postPath(post)),
        })),
      },
    },
    body,
  );
}

function contents(headings: Heading[], label: string) {
  if (!headings.length) return "";
  const groups: { heading: Heading; children: Heading[] }[] = [];
  for (const heading of headings) {
    const parent = groups.at(-1);
    if (heading.depth === 3 && parent?.heading.depth === 2)
      parent.children.push(heading);
    else groups.push({ heading, children: [] });
  }
  const link = (heading: Heading) =>
    `<a href="#${esc(encodeURIComponent(heading.id))}">${esc(heading.title)}</a>`;
  const list = `<ol class="toc-list">${groups.map(({ heading, children }) => `<li>${link(heading)}${children.length ? `<ol>${children.map((child) => `<li>${link(child)}</li>`).join("")}</ol>` : ""}</li>`).join("")}</ol>`;
  return `<aside class="toc-desktop">
            <nav class="toc-nav" aria-label="${label}" data-toc>
              <p class="toc-label">${label}</p>${list}
            </nav>
          </aside>
          <details class="toc-mobile">
            <summary>${label}</summary>
            <nav aria-label="${label}" data-toc>${list}</nav>
          </details>`;
}

export function postPage(post: Post, posts: Post[]) {
  // The posts that follow this one, continuing from the newest after the oldest,
  // so every post is linked from other posts and not only from the index.
  const { locale } = post;
  const m = messages[locale];
  const at = posts.indexOf(post);
  const others = [...posts.slice(at + 1), ...posts.slice(0, at)].slice(0, 3);
  const body = `    <span class="progress" aria-hidden="true"></span>
    <main>
      <article>
        <header class="wrap ph">
          <a class="back link" href="${blogPath(locale)}"><span class="arr-l" aria-hidden="true">←</span>${m.back}</a>
          <h1 class="p-title">${esc(post.title)}</h1>
          <p class="p-dek">${esc(post.description)}</p>
          <div class="strip">
            <time datetime="${post.date}">${day(post.date, locale, "long")}</time>
            <span>${readingTime(post.minutes, locale)}</span>
            ${credit(post)}
          </div>
        </header>${
          post.cover
            ? `
        <div class="wrap cover"><div class="plate bare">${post.cover}</div></div>`
            : ""
        }
        <div class="article-layout">
          ${contents(post.headings, m.contents)}
          <div class="prose col">
${post.html}
          </div>
        </div>
      </article>${
        others.length
          ? `
      <section class="wrap keep">
        <h2 class="keep-head">${m.keep}</h2>
        <ol class="grid">
          ${others.map((other) => card(other, 3)).join("\n          ")}
        </ol>
      </section>`
          : ""
      }
    </main>`;
  const path = postPath(post);
  const url = `${ORIGIN}${path}`;
  return htmlPage(
    {
      section: "blog",
      path,
      client: "/src/blog.ts",
      locale,
      title: post.title,
      description: post.description,
      post,
      availableLocales: post.availableLocales,
      data: {
        "@type": "BlogPosting",
        inLanguage: locale,
        headline: post.title,
        description: post.description,
        datePublished: post.date,
        author: post.authors.map((author) =>
          typeof author === "string"
            ? {
                "@type": author === "a13n team" ? "Organization" : "Person",
                name: author,
              }
            : {
                "@type": "Person",
                name: author.name,
                url: author.url,
                image: author.avatar,
              },
        ),
        ...(post.report
          ? {
              citation: {
                "@type": "DiscussionForumPosting",
                headline: post.report.title,
                url: post.report.url,
                author: {
                  "@type": "Person",
                  name: post.report.author.name,
                  url: post.report.author.url,
                },
              },
            }
          : {}),
        image: image(path),
        url,
        wordCount: post.wordCount,
        mainEntityOfPage: { "@type": "WebPage", "@id": url },
        isPartOf: {
          "@type": "Blog",
          "@id": `${ORIGIN}${blogPath(locale)}#blog`,
          name: m.name,
          url: `${ORIGIN}${blogPath(locale)}`,
          inLanguage: locale,
        },
      },
    },
    body,
  );
}

export interface GuidePageMeta {
  section: Exclude<SiteSection, "blog">;
  path: string;
  title: string;
  description: string;
}

export function guidePage(
  meta: GuidePageMeta,
  body: string,
  client: Head["client"] = "/src/guide.ts",
) {
  return htmlPage(
    {
      ...meta,
      client,
      locale: "en",
      availableLocales: ["en"],
      data: {
        "@type":
          meta.path === sectionIndex(meta.section, "en").path
            ? "CollectionPage"
            : "WebPage",
        name: meta.title,
        description: meta.description,
        inLanguage: "en",
        url: `${ORIGIN}${meta.path}`,
      },
    },
    body,
  );
}

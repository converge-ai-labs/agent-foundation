import type { AuthorProfile, Post } from "./posts.ts";
import type { Heading } from "./markdown.ts";

import {
  blogPath,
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
  SOCIAL_IMAGE,
} from "./identity.ts";

const GITHUB = "https://github.com/converge-ai-labs/agent-foundation";

const image = (path: string) => ({
  "@type": "ImageObject",
  url: `${ORIGIN}${ogPath(path)}`,
  width: OG_WIDTH,
  height: OG_HEIGHT,
});

function breadcrumbs(locale: Locale, post?: Post) {
  const m = messages[locale];
  const crumbs = [
    { name: m.home, item: `${ORIGIN}/` },
    { name: m.title, item: `${ORIGIN}${blogPath(locale)}` },
  ];
  if (post)
    crumbs.push({ name: post.title, item: `${ORIGIN}${postPath(post)}` });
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
  locale: Locale;
  title: string;
  description: string;
  data: object;
  post?: Post;
}

const language = { en: "EN", "zh-CN": "中文" };

function languageSwitch(locale: Locale, other: Locale, alternate: string) {
  const choices = (["en", "zh-CN"] as const).map((choice) =>
    choice === locale
      ? `<span lang="${choice}" aria-current="true">${language[choice]}</span>`
      : `<a href="${alternate}" lang="${choice}" hreflang="${choice === "en" ? "en" : "zh-Hans"}" data-blog-locale="${other}">${language[choice]}</a>`,
  );
  return `<div class="blog-languages" role="group" aria-label="${locale === "en" ? "Language" : "语言"}">${choices.join("")}</div>`;
}

function htmlPage(
  { locale, title, description, data, post }: Head,
  body: string,
) {
  const m = messages[locale];
  const blog = blogPath(locale);
  const docs = locale === "en" ? "/docs/" : "/docs/zh-CN/";
  const localizedPath = (edition: Locale) =>
    post ? postPath({ slug: post.slug, locale: edition }) : blogPath(edition);
  const path = localizedPath(locale);
  const other = locale === "en" ? "zh-CN" : "en";
  const alternate = !post || post.hasTranslation ? localizedPath(other) : null;
  const url = `${ORIGIN}${path}`;
  const social = image(path);
  const alt = `${m.name}${locale === "en" ? ": " : "："}${post?.title ?? m.tagline}`;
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
    "@graph": [data, breadcrumbs(locale, post)],
  }).replace(/</g, "\\u003c");
  return `<!doctype html>
<html lang="${locale}">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>${esc(title)}</title>
    <meta name="description" content="${esc(description)}" />
    <meta name="theme-color" content="#fbfbfd" />
    <link rel="canonical" href="${url}" />
${
  alternate
    ? `    <link rel="alternate" hreflang="en" href="${ORIGIN}${localizedPath("en")}" />
    <link rel="alternate" hreflang="zh-Hans" href="${ORIGIN}${localizedPath("zh-CN")}" />
    <link rel="alternate" hreflang="x-default" href="${ORIGIN}${localizedPath("en")}" />
`
    : ""
}    <link rel="alternate" type="application/rss+xml" title="${m.name}" href="${ORIGIN}${rssPath(locale)}" />
    <script type="application/ld+json">${structured}</script>
    <meta property="og:site_name" content="a13n" />
    <meta property="og:locale" content="${m.ogLocale}" />
${
  alternate
    ? `    <meta property="og:locale:alternate" content="${messages[other].ogLocale}" />
`
    : ""
}    <meta property="og:type" content="${post ? "article" : "website"}" />
    <meta property="og:url" content="${url}" />
    <meta property="og:title" content="${esc(title)}" />
    <meta property="og:description" content="${esc(description)}" />
    <meta property="og:image" content="${social.url}" />
    <meta property="og:image:type" content="image/png" />
    <meta property="og:image:width" content="${social.width}" />
    <meta property="og:image:height" content="${social.height}" />
    <meta property="og:image:alt" content="${esc(alt)}" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="twitter:title" content="${esc(title)}" />
    <meta name="twitter:description" content="${esc(description)}" />
    <meta name="twitter:image" content="${social.url}" />
    <meta name="twitter:image:alt" content="${esc(alt)}" />
${articleMeta}    <link rel="icon" type="image/svg+xml" href="/node_modules/a13n-ui/src/brand/a13n-logo.svg" />
    <link rel="preload" as="font" type="font/woff2" crossorigin href="/node_modules/@fontsource-variable/space-grotesk/files/space-grotesk-latin-wght-normal.woff2" />
    <script type="module" src="/src/blog.ts"></script>
  </head>
  <body>
    <header class="nav solid blog-nav">
      <a class="brand" href="/" aria-label="${m.brand}">
        <span data-mark="20"></span>
        <span class="brand-word">a13n</span>
      </a>
      <nav class="nav-links" aria-label="${m.primary}">
        <a href="${docs}">${m.docs}</a>
        <a href="${blog}" aria-current="${post ? "true" : "page"}">${m.title}</a>
        <a href="${GITHUB}" data-stars>GitHub</a>
        ${alternate ? languageSwitch(locale, other, alternate) : ""}
      </nav>
    </header>
${body}
    <footer class="foot">
      <div class="wrap foot-row">
        <img src="/src/assets/converge-ai-lockup.svg" alt="Converge AI" />
        <nav aria-label="${m.footer}">
          <a href="${docs}">${m.docs}</a>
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

export function indexPage(posts: Post[], locale: Locale = "en") {
  const [lead, ...rest] = posts;
  if (!lead && locale === "en") throw new Error("posts/ has no posts");
  const m = messages[locale];
  const path = blogPath(locale);
  const url = `${ORIGIN}${path}`;
  const body = `    <main>
      <header class="wrap head">
        <h1 class="statement">${m.title}${locale === "en" ? ". " : "。"}<span class="dim">${m.tagline}${locale === "en" ? "." : ""}</span></h1>
      </header>${
        lead
          ? `
      <div class="wrap">
        <a class="lead" href="${postPath(lead)}">
          ${plate(lead)}
          <span class="l-text">
            <h2 class="l-title">${esc(lead.title)}</h2>
            <p class="l-dek">${esc(lead.description)}</p>
            ${meta(lead)}
          </span>
        </a>
      </div>`
          : ""
      }${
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
      locale,
      title: `${m.title} — a13n`,
      description: m.description,
      data: {
        "@type": "Blog",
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
      locale,
      title: `${post.title} — a13n`,
      description: post.description,
      post,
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
        publisher: {
          "@type": "Organization",
          name: "a13n",
          url: ORIGIN,
          logo: { "@type": "ImageObject", url: SOCIAL_IMAGE },
        },
        isPartOf: {
          "@type": "Blog",
          name: m.name,
          url: `${ORIGIN}${blogPath(locale)}`,
          inLanguage: locale,
        },
      },
    },
    body,
  );
}

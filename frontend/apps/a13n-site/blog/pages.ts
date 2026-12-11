import type { AuthorProfile, Post } from "./posts.ts";
import type { Heading } from "./markdown.ts";

import {
  BLOG,
  BLOG_DESCRIPTION,
  BLOG_PATH,
  day,
  esc,
  OG_HEIGHT,
  OG_WIDTH,
  ogPath,
  ORIGIN,
  postPath,
  RSS_PATH,
  SOCIAL_IMAGE,
} from "./identity.ts";

const GITHUB = "https://github.com/converge-ai-labs/agent-foundation";
const blogUrl = `${ORIGIN}${BLOG_PATH}`;

const image = (path: string) => ({
  "@type": "ImageObject",
  url: `${ORIGIN}${ogPath(path)}`,
  width: OG_WIDTH,
  height: OG_HEIGHT,
});

function breadcrumbs(post?: Post) {
  const crumbs = [
    { name: "Home", item: `${ORIGIN}/` },
    { name: "Blog", item: blogUrl },
  ];
  if (post)
    crumbs.push({ name: post.title, item: `${ORIGIN}${postPath(post)}` });
  return {
    "@type": "BreadcrumbList",
    itemListElement: crumbs.map((crumb, index) => ({
      "@type": "ListItem",
      position: index + 1,
      ...crumb,
    })),
  };
}

interface Head {
  title: string;
  description: string;
  data: object;
  post?: Post;
}

function htmlPage({ title, description, data, post }: Head, body: string) {
  const path = post ? postPath(post) : BLOG_PATH;
  const url = `${ORIGIN}${path}`;
  const social = image(path);
  const alt = post
    ? `a13n blog: ${post.title}`
    : "a13n blog: Notes from the team building a13n";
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
    "@graph": [data, breadcrumbs(post)],
  }).replace(/</g, "\\u003c");
  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>${esc(title)}</title>
    <meta name="description" content="${esc(description)}" />
    <meta name="theme-color" content="#fbfbfd" />
    <link rel="canonical" href="${url}" />
    <link rel="alternate" type="application/rss+xml" title="${BLOG}" href="${ORIGIN}${RSS_PATH}" />
    <script type="application/ld+json">${structured}</script>
    <meta property="og:site_name" content="a13n" />
    <meta property="og:locale" content="en_US" />
    <meta property="og:type" content="${post ? "article" : "website"}" />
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
    <header class="nav solid">
      <a class="brand" href="/" aria-label="a13n home">
        <span data-mark="20"></span>
        <span class="brand-word">a13n</span>
      </a>
      <nav class="nav-links" aria-label="Primary">
        <a href="/docs/">Docs</a>
        <a href="/blog/" aria-current="${post ? "true" : "page"}">Blog</a>
        <a href="${GITHUB}" data-stars>GitHub</a>
      </nav>
    </header>
${body}
    <footer class="foot">
      <div class="wrap foot-row">
        <img src="/src/assets/converge-ai-lockup.svg" alt="Converge AI" />
        <nav aria-label="Footer">
          <a href="/docs/">Docs</a>
          <a href="/blog/">Blog</a>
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
  `<span class="meta"><time datetime="${post.date}">${day(post.date)}</time><i></i>${post.minutes} min</span>`;

function authorLink(author: AuthorProfile, label = "") {
  return `<a class="author-link" href="${esc(author.url)}"><img src="${esc(author.avatar)}" alt="" width="28" height="28" referrerpolicy="no-referrer" /><span>${label ? `<span class="report-label">${esc(label)}</span> ` : ""}${esc(author.name)}</span></a>`;
}

function credit(post: Post) {
  if (!post.report)
    return `<span class="author-credit">${post.authors.map((author) => (typeof author === "string" ? `<span>${esc(author)}</span>` : authorLink(author))).join(", ")}</span>`;
  const { author, url } = post.report;
  return `<span class="author-credit">${authorLink(author, "Original report by")}<a class="report-source" href="${esc(url)}">Read original report <span aria-hidden="true">↗</span></a></span>`;
}

const card = (post: Post, level: 2 | 3) => `<li class="item">
          <a href="${postPath(post)}">
            ${plate(post)}
            <h${level} class="i-title">${esc(post.title)}</h${level}>
            <p class="i-dek">${esc(post.description)}</p>
            ${meta(post)}
          </a>
        </li>`;

export function indexPage(posts: Post[]) {
  const [lead, ...rest] = posts;
  // the nav links every page to /blog/, so the index needs a post to lead
  if (!lead) throw new Error("posts/ has no posts");
  const body = `    <main>
      <header class="wrap head">
        <h1 class="statement">Blog. <span class="dim">Notes from the team building a13n.</span></h1>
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
      title: "Blog — a13n",
      description: BLOG_DESCRIPTION,
      data: {
        "@type": "Blog",
        name: BLOG,
        description: BLOG_DESCRIPTION,
        url: blogUrl,
        image: image(BLOG_PATH),
        blogPost: posts.map((post) => ({
          "@type": "BlogPosting",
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

function contents(headings: Heading[]) {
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
            <nav class="toc-nav" aria-label="On this page" data-toc>
              <p class="toc-label">On this page</p>${list}
            </nav>
          </aside>
          <details class="toc-mobile">
            <summary>On this page</summary>
            <nav aria-label="On this page" data-toc>${list}</nav>
          </details>`;
}

export function postPage(post: Post, posts: Post[]) {
  // The posts that follow this one, continuing from the newest after the oldest,
  // so every post is linked from other posts and not only from the index.
  const at = posts.indexOf(post);
  const others = [...posts.slice(at + 1), ...posts.slice(0, at)].slice(0, 3);
  const body = `    <span class="progress" aria-hidden="true"></span>
    <main>
      <article>
        <header class="wrap ph">
          <a class="back link" href="/blog/"><span class="arr-l" aria-hidden="true">←</span>Blog</a>
          <h1 class="p-title">${esc(post.title)}</h1>
          <p class="p-dek">${esc(post.description)}</p>
          <div class="strip">
            <time datetime="${post.date}">${day(post.date, "long")}</time>
            <span>${post.minutes} min read</span>
            ${credit(post)}
          </div>
        </header>${
          post.cover
            ? `
        <div class="wrap cover"><div class="plate bare">${post.cover}</div></div>`
            : ""
        }
        <div class="article-layout">
          ${contents(post.headings)}
          <div class="prose col">
${post.html}
          </div>
        </div>
      </article>${
        others.length
          ? `
      <section class="wrap keep">
        <h2 class="keep-head">Keep reading</h2>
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
      title: `${post.title} — a13n`,
      description: post.description,
      post,
      data: {
        "@type": "BlogPosting",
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
        isPartOf: { "@type": "Blog", name: BLOG, url: blogUrl },
      },
    },
    body,
  );
}

import {
  alternates,
  blogPath,
  esc,
  INTEGRATIONS_PATH,
  languageSwitch,
  navDocsLink,
  messages,
  OG_HEIGHT,
  OG_WIDTH,
  ogAlternates,
  ORIGIN,
  postPath,
  rssPath,
  SOCIAL_IMAGE,
  USE_CASES_PATH,
} from "../blog/identity.ts";
import type { Posts } from "../blog/posts.ts";
import {
  docsPath,
  homePath,
  localeInfo,
  locales,
  type Locale,
} from "../src/locales.ts";
import {
  project,
  projectRef,
  publisher,
  publisherRef,
} from "../src/structured-data.ts";
import { codingPath, managedPath, sandboxPath } from "../use-cases/content.ts";
import { landingCopy } from "./copy.ts";

const docSections = [
  "a13n-harness/",
  "a13n-service/",
  "environments/",
  "a13n-harness-ui/",
  "overview/choose-your-path/",
] as const;
const featured = [
  "just-in-time-skill-injection",
  "terminal-bench-4-benchmark",
  "how-agent-sandboxes-control-outbound-network-access",
] as const;

export const landingOgPath = (locale: Locale) =>
  `${homePath(locale)}social-preview.png`;

export function landingPage(template: string, locale: Locale, posts: Posts) {
  const copy = landingCopy[locale];
  const m = messages[locale];
  const docs = docsPath(locale);
  const blogLocale = posts[locale].length ? locale : "en";
  const blog = blogPath(blogLocale);
  const title = `a13n — ${copy.headline}`;
  const url = `${ORIGIN}${homePath(locale)}`;
  const description = copy.description;
  const social =
    locale === "en" ? SOCIAL_IMAGE : `${ORIGIN}${landingOgPath(locale)}`;
  const website = { "@id": `${ORIGIN}/#website` };
  const structured = JSON.stringify({
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "WebSite",
        ...website,
        name: project.name,
        alternateName: project.alternateName,
        url: project.url,
        publisher: publisherRef,
        about: projectRef,
      },
      {
        "@type": "WebPage",
        "@id": `${url}#webpage`,
        name: title,
        url,
        inLanguage: locale,
        description,
        isPartOf: website,
        about: projectRef,
      },
      project,
      publisher,
    ],
  }).replace(/</g, "\\u003c");
  const head = `<title>${esc(title)}</title>
    <meta name="description" content="${esc(description)}" />
    <meta name="theme-color" content="#fbfbfd" />
    <link rel="canonical" href="${url}" />
    ${alternates(locales, homePath)}
    ${posts[blogLocale].length ? `<link rel="alternate" type="application/rss+xml" title="${esc(messages[blogLocale].name)}" href="${ORIGIN}${rssPath(blogLocale)}" />` : ""}
    <script type="application/ld+json">${structured}</script>
    <meta name="application-name" content="a13n" />
    <meta property="og:site_name" content="a13n" />
    <meta property="og:locale" content="${localeInfo[locale].og}" />
    ${ogAlternates(locale, locales)}
    <meta property="og:type" content="website" />
    <meta property="og:url" content="${url}" />
    <meta property="og:title" content="${esc(title)}" />
    <meta property="og:description" content="${esc(description)}" />
    <meta property="og:image" content="${social}" />
    <meta property="og:image:type" content="image/png" />
    <meta property="og:image:width" content="${OG_WIDTH}" />
    <meta property="og:image:height" content="${OG_HEIGHT}" />
    <meta property="og:image:alt" content="${esc(title)}" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="twitter:title" content="${esc(title)}" />
    <meta name="twitter:description" content="${esc(description)}" />
    <meta name="twitter:image" content="${social}" />
    <meta name="twitter:image:alt" content="${esc(title)}" />`;
  const [resourceTitle, docsTitle, blogTitle] = copy.resourceGroups;
  const links = featured.flatMap((slug, i) => {
    const post =
      posts[locale].find((post) => post.slug === slug) ??
      posts.en.find((post) => post.slug === slug);
    return post
      ? [
          `<li><a href="${postPath(post)}" hreflang="${localeInfo[post.locale].hreflang}">${esc(copy.articles[i])}${post.locale !== locale ? ' <span class="resource-language" lang="en" aria-label="English">EN</span>' : ""}</a></li>`,
        ]
      : [];
  });
  const [useCasesTitle, ...outcomes] = copy.useCases;
  const english =
    locale === "en"
      ? ""
      : ' <span class="resource-language" lang="en" aria-label="English">EN</span>';
  const useCaseLinks = [managedPath, sandboxPath, codingPath].map(
    (path, index) =>
      `<li><a href="${path}">${esc(outcomes[index])}${english}</a></li>`,
  );
  const resources = `<section class="wrap resources" aria-labelledby="resources-title">
    <h2 id="resources-title">${esc(resourceTitle)}</h2>
    <div class="resource-grid">
      <div><h3>${esc(docsTitle)}</h3><ul>${docSections.map((path, i) => `<li><a href="${docs}${path}">${esc(copy.resources[i])}</a></li>`).join("")}</ul></div>
      <div><h3><a class="resource-hub" href="${USE_CASES_PATH}">${esc(useCasesTitle)} <span aria-hidden="true">→</span>${english}</a></h3><ul>${useCaseLinks.join("")}</ul></div>
      <div><h3>${esc(blogTitle)}</h3><ul>${links.join("")}
        ${posts[blogLocale].length ? `<li><a href="${blog}" hreflang="${localeInfo[blogLocale].hreflang}">${esc(m.title)} <span aria-hidden="true">→</span>${blogLocale !== locale ? english : ""}</a></li>` : ""}
      </ul></div>
    </div>
  </section>`;
  const [
    fieldAgent,
    fieldInstructions,
    fieldModel,
    fieldSkills,
    fieldConnections,
    fieldSandbox,
  ] = copy.fields;
  const [running, online, completed, lost] = copy.stats;
  const [fleetRunning, fleetWaiting, fleetMoved] = copy.fleetKey;
  const [deploy, deployCopy, deployLink] = copy.deploy;
  const text = {
    locale,
    brand: m.brand,
    primary: m.primary,
    footer: m.footer,
    useCases: useCasesTitle,
    useCasesPath: USE_CASES_PATH,
    integrations: m.integrations,
    integrationsPath: INTEGRATIONS_PATH,
    docs: m.docs,
    blog: m.title,
    docsPath: docs,
    blogPath: blog,
    servicePath: `${docs}a13n-service/`,
    headline: title,
    disclosure: copy.disclosure,
    slogan: copy.slogan,
    readDocs: copy.readDocs,
    close: copy.close,
    buildTitle: copy.build[0],
    buildCopy: copy.build[1],
    fieldAgent,
    fieldInstructions,
    fieldModel,
    fieldSkills,
    fieldConnections,
    fieldSandbox,
    callTitle: copy.call[0],
    callCopy: copy.call[1],
    threads: copy.threads,
    sdk: "SDK · HTTP",
    deploy,
    deployCopy,
    deployLink,
    runTitle: copy.run[0],
    runCopy: copy.run[1],
    running,
    online,
    completed,
    lost,
    fleetAlt: copy.fleetAlt,
    fleetRunning,
    fleetWaiting,
    fleetMoved,
    stackTitle: copy.stack[0],
    stackCopy: copy.stack[1],
  };
  const html = {
    head,
    resources,
    navDocs: navDocsLink(locale, docs),
    languageSwitch: languageSwitch(locale, locales, homePath),
  };
  return template.replace(/\{\{(\w+)\}\}/g, (_match, key: string) => {
    if (Object.hasOwn(html, key)) return html[key as keyof typeof html];
    if (Object.hasOwn(text, key)) return esc(text[key as keyof typeof text]);
    throw new Error(`Unknown landing template field: ${key}`);
  });
}

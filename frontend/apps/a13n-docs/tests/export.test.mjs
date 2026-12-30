import assert from "node:assert/strict";
import { access, readFile, readdir } from "node:fs/promises";
import { test } from "node:test";
import { createSearchAPI } from "fumadocs-core/search/server";
import { staticClient } from "fumadocs-core/search/client/orama-static";
import { fromMarkdown } from "mdast-util-from-markdown";
import { visit } from "unist-util-visit";
import {
  activeLocales,
  ALL_SUPPORTED_LOCALES,
  defaultLocale,
  fileLocale,
  languages,
  localeUrl,
} from "../lib/i18n.ts";

const output = new URL("../out/", import.meta.url);
const docs = new URL("../../../../docs/", import.meta.url);
async function files(folder, prefix = "") {
  const entries = await readdir(folder, { withFileTypes: true });
  const result = [];
  for (const entry of entries) {
    const path = `${prefix}${entry.name}`;
    if (entry.isDirectory())
      result.push(
        ...(await files(new URL(`${entry.name}/`, folder), `${path}/`)),
      );
    else result.push(path);
  }
  return result;
}
const site = "https://a13n.dev/docs/";
const sourcePages = (await files(docs)).filter((path) => /\.mdx?$/.test(path));
const canonicalPages = sourcePages.filter(
  (path) => fileLocale(path) === defaultLocale,
);
const publishedSources = sourcePages.filter((path) =>
  activeLocales.includes(fileLocale(path)),
);
const bySlug = new Map();

/** Output directory of a document: `a13n-harness/sandbox/`, or `` for the home page. */
function pageDirectory(path) {
  const locale = fileLocale(path);
  const suffix =
    locale === defaultLocale ? /\.mdx?$/ : new RegExp(`\\.${locale}\\.mdx?$`);
  const url = path.replace(suffix, "").replace(/(?:^|\/)index$/, "");
  return url ? `${url}/` : "";
}

function exportPath(path) {
  const locale = fileLocale(path);
  const prefix = locale === defaultLocale ? "" : `${locale}/`;
  return `${prefix}${pageDirectory(path)}index.html`;
}

for (const path of publishedSources) {
  const slug = pageDirectory(path);
  if (!bySlug.has(slug)) bySlug.set(slug, []);
  bySlug.get(slug).push(path);
}

test("published translations share reciprocal hreflang sets and canonical section anchors", async () => {
  for (const paths of bySlug.values()) {
    const alternates = {};
    const canonical = paths.find((path) => fileLocale(path) === defaultLocale);
    for (const path of paths) {
      alternates[languages[fileLocale(path)].hreflang] =
        site + exportPath(path).replace(/index\.html$/, "");
    }
    if (canonical) alternates["x-default"] = alternates.en;
    const headings = (html) =>
      [...html.matchAll(/<h[2-6]\s[^>]*id="([^"]+)"/g)].map(
        (match) => match[1],
      );
    const english =
      canonical &&
      headings(await readFile(new URL(exportPath(canonical), output), "utf8"));
    for (const path of paths) {
      const locale = fileLocale(path);
      const html = await readFile(new URL(exportPath(path), output), "utf8");
      assert.ok(html.includes(`<html lang="${locale}"`), path);
      assert.match(html, /<title>[^<]+<\/title>/, path);
      assert.deepEqual(
        Object.fromEntries(
          [
            ...html.matchAll(
              /rel="alternate" hrefLang="([^"]+)" href="([^"]+)"/g,
            ),
          ].map(([, lang, href]) => [lang, href]),
        ),
        alternates,
        path,
      );
      if (english) assert.deepEqual(headings(html), english, path);
      const markdown = html.match(/<link\b[^>]*\btype="text\/markdown"[^>]*>/g);
      if (locale === defaultLocale) {
        const slug = pageDirectory(path).replace(/\/$/, "") || "index";
        assert.equal(markdown?.length, 1, path);
        assert.ok(markdown[0].includes('rel="alternate"'), path);
        assert.ok(markdown[0].includes(`href="${site}md/${slug}.md"`), path);
        await access(new URL(`md/${slug}.md`, output));
      } else {
        assert.equal(markdown, null, path);
      }
    }
  }
});

test("explicit empty span anchors remain in every exported document", async () => {
  let checked = 0;
  for (const path of publishedSources) {
    const markdown = await readFile(new URL(path, docs), "utf8");
    const ids = [];
    visit(fromMarkdown(markdown), "html", (node, index, parent) => {
      const match = /^<span id="([A-Za-z][A-Za-z0-9_.:-]*)">$/.exec(node.value);
      const close = parent?.children[index + 1];
      if (match && close?.type === "html" && close.value === "</span>")
        ids.push(match[1]);
    });
    if (ids.length === 0) continue;
    const html = await readFile(new URL(exportPath(path), output), "utf8");
    for (const id of ids) {
      assert.ok(html.includes(`<span id="${id}"></span>`), `${path}#${id}`);
      checked++;
    }
  }
  assert.ok(
    checked > 0,
    "The regression must exercise actual explicit anchors",
  );
});

test("the sitemap lists every published page at its canonical URL, with breadcrumbs", async () => {
  const sitemap = await readFile(new URL("sitemap.xml", output), "utf8");
  const urls = [...sitemap.matchAll(/<loc>(.+?)<\/loc>/g)].map(
    (match) => match[1],
  );
  for (const path of publishedSources) {
    assert.ok(
      urls.includes(site + exportPath(path).replace(/index\.html$/, "")),
      path,
    );
  }
  for (const url of urls) {
    assert.ok(url.startsWith(site), url);
    const html = await readFile(
      new URL(`${url.slice(site.length)}index.html`, output),
      "utf8",
    );
    assert.ok(html.includes(`<link rel="canonical" href="${url}"/>`), url);
    const breadcrumbs = [
      ...html.matchAll(/<script type="application\/ld\+json">(.+?)<\/script>/g),
    ]
      .map((match) => JSON.parse(match[1]))
      .find((entry) => entry["@type"] === "BreadcrumbList");
    assert.equal(breadcrumbs?.["@context"], "https://schema.org", url);
    const trail = breadcrumbs.itemListElement;
    assert.ok(trail.length >= 2, url);
    assert.equal(trail.at(-1).item, url);
    trail.forEach((entry, index) => {
      assert.equal(entry["@type"], "ListItem", url);
      assert.equal(entry.position, index + 1, url);
      assert.ok(entry.name, url);
      if (entry.item === "https://a13n.dev/") return;
      assert.ok(entry.item.startsWith(site), entry.item);
      const canonicalPath = (href) =>
        localeUrl(`/${href.slice(site.length)}`, defaultLocale);
      assert.ok(canonicalPath(url).startsWith(canonicalPath(entry.item)), url);
    });
  }
});

test("each partial edition exports exactly its translated pages", async () => {
  for (const locale of ALL_SUPPORTED_LOCALES) {
    if (locale === defaultLocale || locale === "zh-CN") continue;
    const expected = sourcePages
      .filter((path) => fileLocale(path) === locale)
      .map((path) => `${pageDirectory(path)}index.html`);
    assert.ok(expected.includes("index.html"), `${locale} needs a home page`);
    const actual = (await files(new URL(`${locale}/`, output))).filter((path) =>
      path.endsWith(".html"),
    );
    assert.deepEqual(actual.sort(), expected.sort(), locale);
    const homeHtml = await readFile(
      new URL(`${locale}/index.html`, output),
      "utf8",
    );
    assert.ok(
      !homeHtml.includes("自行部署") && !homeHtml.includes("对象存储"),
      `${locale} home page leaked Simplified Chinese diagram labels`,
    );
  }
});

test("a translated API reference page stays out of search results in favor of the English one", async () => {
  const sitemap = await readFile(new URL("sitemap.xml", output), "utf8");
  const operation = "a13n-service/api-reference/agents/create-agent/";
  const page = (path) => readFile(new URL(`${path}index.html`, output), "utf8");
  assert.match(
    await page(`zh-CN/${operation}`),
    /<meta name="robots" content="noindex, follow"\/>/,
  );
  const english = await page(operation);
  assert.doesNotMatch(english, /<meta name="robots"/);
  assert.doesNotMatch(english, /<link\b[^>]*\btype="text\/markdown"/);
  assert.doesNotMatch(await page("zh-CN/a13n-service/"), /<meta name="robots"/);
  assert.ok(sitemap.includes(`<loc>https://a13n.dev/docs/${operation}</loc>`));
  assert.ok(!sitemap.includes(`/docs/zh-CN/${operation}`));
  assert.ok(
    sitemap.includes("<loc>https://a13n.dev/docs/zh-CN/a13n-service/</loc>"),
  );
});

test("English and Chinese documentation pages share the large project preview", async () => {
  for (const path of ["", "zh-CN/", "a13n-harness/", "zh-CN/a13n-harness/"]) {
    const html = await readFile(new URL(`${path}index.html`, output), "utf8");
    assert.match(
      html,
      /<meta name="twitter:card" content="summary_large_image"\/>/,
      path,
    );
    assert.ok(
      html.includes(
        '<meta name="twitter:image" content="https://a13n.dev/social-preview.png"/>',
      ),
      path,
    );
    assert.ok(
      html.includes(
        '<meta name="twitter:image:alt" content="a13n: Open-source managed AI agents"/>',
      ),
      path,
    );
  }
});

test("every page describes itself to search results under a title of its own", async () => {
  const sitemap = await readFile(new URL("sitemap.xml", output), "utf8");
  const titles = new Map();
  for (const [, url] of sitemap.matchAll(/<loc>(.+?)<\/loc>/g)) {
    const path = url.slice("https://a13n.dev/docs/".length);
    const html = await readFile(new URL(`${path}index.html`, output), "utf8");
    assert.match(html, /<meta name="description" content="[^"]+"\/>/, url);
    // A translation may keep its English title; the pair is one page in two languages.
    const title = `${html.match(/<html lang="([^"]+)"/)[1]} ${html.match(/<title>([^<]+)<\/title>/)[1]}`;
    assert.ok(!titles.has(title), `${url} repeats ${titles.get(title)}`);
    titles.set(title, url);
  }
  const title = async (path) =>
    (await readFile(new URL(`${path}index.html`, output), "utf8")).match(
      /<title>([^<]+)<\/title>/,
    )[1];
  assert.equal(
    await title("a13n-harness/"),
    "Harness: Embeddable Python agent SDK | a13n",
  );
  assert.equal(
    await title("a13n-harness/environments/"),
    "Environments | Harness | a13n",
  );
  assert.equal(
    await title("a13n-service/api-reference/agents/create-agent/"),
    "Create Agent | Service API reference | a13n",
  );
});

test("machine-readable resources keep canonical English paths and untouched schemas", async () => {
  assert.equal(
    (await files(new URL("md/", output))).filter((path) => path.endsWith(".md"))
      .length,
    canonicalPages.length,
  );
  assert.ok(
    !(await files(new URL("md/", output))).some((path) =>
      ALL_SUPPORTED_LOCALES.some(
        (locale) => locale !== defaultLocale && path.startsWith(`${locale}/`),
      ),
    ),
  );
  for (const path of ["llms.txt", "llms-full.txt"])
    for (const locale of ALL_SUPPORTED_LOCALES.filter(
      (locale) => locale !== defaultLocale,
    )) {
      assert.ok(
        !(await readFile(new URL(path, output), "utf8")).includes(
          `/docs/${locale}/`,
        ),
        path,
      );
    }
  const contract = new URL(
    "../../../../proto/a13n-service/openapi.json",
    import.meta.url,
  );
  assert.deepEqual(
    await readFile(new URL("reference/service-openapi.json", output)),
    await readFile(contract),
  );
});

test("the LLM index puts the English API subtree last without dropping canonical docs links", async () => {
  const text = await readFile(new URL("llms.txt", output), "utf8");
  const [intro] = text.split("\n## ", 1);
  assert.match(intro, /`\/docs\/<path>\/` maps to `\/docs\/md\/<path>\.md`/);
  assert.match(intro, /`\/docs\/` maps to `\/docs\/md\/index\.md`/);
  assert.match(
    intro,
    /`\/docs\/llms-full\.txt` collects the English authored guides/,
  );
  assert.match(
    intro,
    /Service HTTP API schema is at `\/docs\/reference\/service-openapi\.json`/,
  );
  const links = (tree) => {
    const urls = new Set();
    visit(tree, "link", ({ url }) => {
      assert.ok(!urls.has(url), `Duplicate index entry: ${url}`);
      urls.add(url);
    });
    return urls;
  };
  const api = `${site}a13n-service/api-reference/`;
  const sitemap = await readFile(new URL("sitemap.xml", output), "utf8");
  const expected = new Set(
    [...sitemap.matchAll(/<loc>(.+?)<\/loc>/g)]
      .map(([, url]) => url)
      .filter(
        (url) =>
          url !== site &&
          !activeLocales.some(
            (locale) =>
              locale !== defaultLocale && url.startsWith(`${site}${locale}/`),
          ),
      ),
  );
  const tree = fromMarkdown(text);
  const section = tree.children.findIndex(
    (node) =>
      node.type === "heading" &&
      node.depth === 2 &&
      node.children[0]?.value === "Optional",
  );
  assert.ok(section > 1, "The reference has its own optional section");
  assert.deepEqual(links(tree), expected);
  assert.deepEqual(
    links({ type: "root", children: tree.children.slice(section + 1) }),
    new Set([...expected].filter((url) => url.startsWith(api))),
  );
  assert.deepEqual(
    links({ type: "root", children: tree.children.slice(0, section) }),
    new Set([...expected].filter((url) => !url.startsWith(api))),
  );
});

test("each Markdown guide and full corpus section identify their canonical HTML page", async () => {
  const full = await readFile(new URL("llms-full.txt", output), "utf8");
  const sources = [];
  for (const path of canonicalPages) {
    const slug = pageDirectory(path);
    const route = `md/${slug.slice(0, -1) || "index"}.md`;
    const source = `Source: <${site}${slug}>`;
    const markdown = await readFile(new URL(route, output), "utf8");
    const [heading, blank, provenance, after] = markdown.split("\n", 4);
    assert.match(heading, /^# \S/, route);
    assert.deepEqual([blank, provenance, after], ["", source, ""], route);
    sources.push(source);
  }
  assert.deepEqual(
    [...full.matchAll(/^# [^\n]+\n\n(Source: <[^>]+>)\n\n/gm)]
      .map(([, source]) => source)
      .sort(),
    sources.sort(),
  );
});

test("machine-readable links point at canonical published documentation", async () => {
  const built = new Set(await files(output));
  const envd = await readFile(new URL("md/a13n-envd.md", output), "utf8");
  assert.ok(envd.includes(`${site}a13n-envd/isolation/#isolation-behavior`));
  assert.ok(
    envd.includes(
      `${site}environments/remote-envd/#session-egress-and-credential-references`,
    ),
  );
  const markdown = [
    "llms.txt",
    "llms-full.txt",
    ...[...built].filter(
      (path) => path.startsWith("md/") && path.endsWith(".md"),
    ),
  ];
  for (const path of markdown) {
    const text = await readFile(new URL(path, output), "utf8");
    visit(fromMarkdown(text), ["link", "definition"], ({ url }) => {
      const context = `${path} -> ${url}`;
      assert.doesNotMatch(
        url,
        /^(?![a-z][a-z0-9+.-]*:|\/\/|#)[^?#]+\.mdx?(?:[?#]|$)/i,
        context,
      );
      const target = URL.parse(url);
      if (target?.hostname !== "a13n.dev") return;
      assert.doesNotMatch(
        target.pathname,
        /\/\/|^\/docs\/docs(?:\/|$)/,
        context,
      );
      if (!target.pathname.startsWith("/docs/")) return;
      assert.equal(target.protocol, "https:", context);
      const name = decodeURIComponent(target.pathname.slice("/docs/".length));
      assert.ok(
        built.has(target.pathname.endsWith("/") ? `${name}index.html` : name),
        `Missing canonical export: ${context}`,
      );
    });
  }
});

test("static search fetches only the selected published locale", async () => {
  const searchPath = new URL("api/search/", output);
  assert.deepEqual(
    (await readdir(searchPath)).sort(),
    [...activeLocales].sort(),
  );
  const queries = {
    en: ["workspace", "environment", "MCP"],
    "zh-CN": ["工作空间", "环境", "agent", "MCP", "API key"],
    ja: ["実行環境"],
    ko: ["실행 환경"],
    es: ["ejecución"],
    "pt-BR": ["execução"],
    de: ["Ausführungsumgebungen"],
    fr: ["d’exécution"],
  };
  assert.deepEqual(Object.keys(queries).sort(), [...activeLocales].sort());
  const otherLocales = activeLocales.filter(
    (locale) => locale !== defaultLocale,
  );
  const originalFetch = globalThis.fetch;
  const downloads = [];
  globalThis.fetch = async (url) => {
    downloads.push(url);
    return new Response(await readFile(new URL(url)));
  };
  try {
    for (const locale of activeLocales) {
      const from = new URL(locale, searchPath).href;
      const client = staticClient({ from });
      for (const query of queries[locale]) {
        const results = await client.search(query);
        assert.ok(results.length > 0, `${locale}: ${query}`);
        assert.ok(
          results.every(({ url }) => {
            const prefix = url.split(/[/?#]/, 2)[1];
            return locale === defaultLocale
              ? !otherLocales.includes(prefix)
              : prefix === locale;
          }),
          `${locale}: ${query} leaked another language`,
        );
      }
      assert.equal(downloads.filter((url) => url === from).length, 1, locale);
    }
    assert.equal(downloads.length, activeLocales.length);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("the static search engine segments CJK text and matches accented European words", async () => {
  const examples = [
    ["ja", "実行環境を設定する", "実行環境"],
    ["ko", "실행 환경을 구성합니다", "실행 환경"],
    ["es", "Configuración del entorno de ejecución", "ejecución"],
    ["pt-BR", "Configuração do ambiente de execução", "execução"],
    [
      "de",
      "Agenten in einer Ausführungsumgebung ausführen",
      "Ausführungsumgebung",
    ],
    // Word segmentation retains an elision such as `d’exécution` as one token.
    ["fr", "Configurer un environnement d’exécution", "d’exécution"],
    ["fr", "L’exécution durable : exécution et reprise", "exécution"],
  ];
  const originalFetch = globalThis.fetch;
  try {
    for (const [locale, title, query] of examples) {
      const url = `/${locale}/test`;
      const search = createSearchAPI("advanced", {
        indexes: [
          {
            id: url,
            url,
            title,
            structuredData: { headings: [], contents: [] },
          },
        ],
        sort: { enabled: false },
      });
      globalThis.fetch = () => search.staticGET();
      const client = staticClient({ from: `fixture:${locale}:${query}` });
      assert.ok(
        (await client.search(query)).some((result) => result.url === url),
        `${locale}: ${query}`,
      );
    }
  } finally {
    globalThis.fetch = originalFetch;
  }
});

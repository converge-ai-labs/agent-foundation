import assert from "node:assert/strict";
import { readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import { staticClient } from "fumadocs-core/search/client/orama-static";
import { fromMarkdown } from "mdast-util-from-markdown";
import { visit } from "unist-util-visit";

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
const canonicalPages = (await files(docs)).filter(
  (path) => /\.mdx?$/.test(path) && !path.includes(".zh-CN."),
);
/** Output directory of a document: `a13n-harness/sandbox/`, or `` for the home page. */
function pageDirectory(path) {
  const url = path.replace(/\.mdx?$/, "").replace(/(?:^|\/)index$/, "");
  return url ? `${url}/` : "";
}

test("every human document has a Chinese static page with matching section anchors", async () => {
  for (const path of canonicalPages) {
    const pagePath = `${pageDirectory(path)}index.html`;
    const english = await readFile(new URL(pagePath, output), "utf8");
    const chinese = await readFile(
      new URL(`zh-CN/${pagePath}`, output),
      "utf8",
    );
    assert.match(english, /<html lang="en"/);
    assert.match(chinese, /<html lang="zh-CN"/);
    for (const html of [english, chinese])
      assert.match(html, /<title>[^<]+<\/title>/, path);
    const headings = (html) =>
      [...html.matchAll(/<h[2-6]\s[^>]*id="([^"]+)"/g)].map(
        (match) => match[1],
      );
    assert.deepEqual(headings(chinese), headings(english), path);
    assert.match(chinese, /rel="alternate" hrefLang="en"/);
    assert.ok(
      chinese.includes(
        `rel="alternate" hrefLang="zh-Hans" href="https://a13n.dev/docs/zh-CN/${pageDirectory(path)}"`,
      ),
      path,
    );
  }
});

test("explicit empty span anchors remain in exported English and Chinese pages", async () => {
  let checked = 0;
  for (const path of canonicalPages) {
    for (const locale of ["", "zh-CN/"]) {
      const source = path.replace(/\.mdx?$/, (suffix) =>
        locale ? `.zh-CN${suffix}` : suffix,
      );
      const markdown = await readFile(new URL(source, docs), "utf8");
      const ids = [];
      visit(fromMarkdown(markdown), "html", (node, index, parent) => {
        const match = /^<span id="([A-Za-z][A-Za-z0-9_.:-]*)">$/.exec(
          node.value,
        );
        const close = parent?.children[index + 1];
        if (match && close?.type === "html" && close.value === "</span>")
          ids.push(match[1]);
      });
      if (ids.length === 0) continue;
      const html = await readFile(
        new URL(`${locale}${pageDirectory(path)}index.html`, output),
        "utf8",
      );
      for (const id of ids) {
        assert.ok(html.includes(`<span id="${id}"></span>`), `${source}#${id}`);
        checked++;
      }
    }
  }
  assert.ok(
    checked > 0,
    "The regression must exercise actual explicit anchors",
  );
});

test("the sitemap lists every page in both languages at its canonical URL", async () => {
  const site = "https://a13n.dev/docs/";
  const sitemap = await readFile(new URL("sitemap.xml", output), "utf8");
  const urls = [...sitemap.matchAll(/<loc>(.+?)<\/loc>/g)].map(
    (match) => match[1],
  );
  for (const path of canonicalPages)
    for (const locale of ["", "zh-CN/"])
      assert.ok(
        urls.includes(`${site}${locale}${pageDirectory(path)}`),
        `${locale}${path}`,
      );
  for (const url of urls) {
    assert.ok(url.startsWith(site), url);
    const html = await readFile(
      new URL(`${url.slice(site.length)}index.html`, output),
      "utf8",
    );
    assert.ok(html.includes(`<link rel="canonical" href="${url}"/>`), url);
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
  assert.doesNotMatch(await page(operation), /<meta name="robots"/);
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
    const title = `${path.startsWith("zh-CN/") ? "zh-CN" : "en"} ${html.match(/<title>([^<]+)<\/title>/)[1]}`;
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
      path.includes("zh-CN"),
    ),
  );
  for (const path of ["llms.txt", "llms-full.txt"])
    assert.ok(
      !(await readFile(new URL(path, output), "utf8")).includes("/zh-CN/"),
      path,
    );
  const contract = new URL(
    "../../../../proto/a13n-service/openapi.json",
    import.meta.url,
  );
  assert.deepEqual(
    await readFile(new URL("reference/service-openapi.json", output)),
    await readFile(contract),
  );
});

test("static search returns Chinese and technical queries within the selected language", async () => {
  const data = JSON.parse(
    await readFile(new URL("api/search", output), "utf8"),
  );
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => Response.json(data);
  try {
    for (const [locale, queries] of [
      ["zh-CN", ["工作空间", "环境", "agent", "MCP", "API key"]],
      ["en", ["workspace", "environment", "MCP"]],
    ]) {
      const client = staticClient({ from: fileURLToPath(output), locale });
      for (const query of queries) {
        const results = await client.search(query);
        assert.ok(results.length > 0, `${locale}: ${query}`);
        assert.ok(
          results.every(
            (result) =>
              result.url.startsWith("/zh-CN/") === (locale === "zh-CN"),
          ),
          `${locale}: ${query} leaked another language`,
        );
      }
    }
  } finally {
    globalThis.fetch = originalFetch;
  }
});

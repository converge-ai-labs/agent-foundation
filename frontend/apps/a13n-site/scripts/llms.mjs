import assert from "node:assert/strict";
import { readFile, stat, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import remarkParse from "remark-parse";
import { unified } from "unified";
import { visit } from "unist-util-visit";
import {
  BLOG_PATH,
  INTEGRATIONS_PATH,
  ORIGIN,
  USE_CASES_PATH,
  postPath,
} from "../blog/identity.ts";
import { loadPosts } from "../blog/posts.ts";
import { loadSitePages } from "../page-manifest.ts";

function entry(title, path, description) {
  const label = title.replace(/[\\[\]]/g, "\\$&");
  return `- [${label}](${ORIGIN}${path})${description ? `: ${description}` : ""}`;
}

export function renderSiteLlms(docs, pages, posts) {
  const docsTitleEnd = docs.indexOf("\n");
  const docsSectionsStart = docs.indexOf("\n## ");
  const section = (prefix) =>
    pages
      .filter(({ path }) => path.startsWith(prefix))
      .map(({ title, path, description }) => entry(title, path, description));
  return [
    "# a13n",
    "",
    "> Open-source, self-hosted foundation for building and operating AI agents. Embed Harness, run managed agents with Service, or work interactively in Harness UI.",
    "",
    entry("a13n home", "/"),
    entry("Documentation index", "/docs/llms.txt"),
    entry("Full English guides in Markdown", "/docs/llms-full.txt"),
    "",
    docs.slice(docsTitleEnd + 1, docsSectionsStart).trim(),
    "",
    "## Use Cases",
    "",
    ...section(USE_CASES_PATH),
    "",
    "## MCP Integrations",
    "",
    ...section(INTEGRATIONS_PATH),
    "",
    "## Blog",
    "",
    entry("Blog index", BLOG_PATH),
    ...posts.map((post) => entry(post.title, postPath(post), post.description)),
    "",
    // Keep the docs index's guide and optional reference headings as root sections.
    docs.slice(docsSectionsStart).trim(),
    "",
  ].join("\n");
}

async function buildSiteLlms(output) {
  const [docs, pages, { en: posts }] = await Promise.all([
    readFile(new URL("docs/llms.txt", output), "utf8"),
    loadSitePages(),
    loadPosts(),
  ]);
  const markdown = renderSiteLlms(docs, pages, posts);

  // Check the assembled deployment, including the copied documentation tree.
  const targets = new Set();
  visit(unified().use(remarkParse).parse(markdown), "link", ({ url }) => {
    const href = new URL(url);
    const path = href.pathname;
    assert.ok(
      href.origin === ORIGIN &&
        !path.includes("//") &&
        !path.endsWith(".html") &&
        (path.endsWith("/") || /\.[^/]+$/.test(path)),
      `Noncanonical llms.txt URL: ${url}`,
    );
    targets.add(`${path.slice(1)}${path.endsWith("/") ? "index.html" : ""}`);
  });
  for (const path of targets) {
    assert.ok(
      (await stat(new URL(path, output))).isFile(),
      `Missing llms.txt target: /${path}`,
    );
  }
  await writeFile(new URL("llms.txt", output), markdown);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  await buildSiteLlms(new URL("../dist/", import.meta.url));
}

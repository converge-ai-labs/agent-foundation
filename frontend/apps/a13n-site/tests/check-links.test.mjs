import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { expect, test } from "vitest";
import { checkLinks } from "../scripts/check-links.mjs";

async function fixture(files, onTestFinished) {
  const out = await mkdtemp(join(tmpdir(), "a13n-link-check-"));
  onTestFinished(() => rm(out, { recursive: true, force: true }));
  for (const [name, contents] of Object.entries(files)) {
    const target = join(out, name);
    await mkdir(dirname(target), { recursive: true });
    await writeFile(target, contents);
  }
  return out;
}

const sitemap = (...paths) =>
  `<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${paths.map((path) => `<url><loc>https://a13n.dev${path}</loc></url>`).join("")}</urlset>`;

test("checks both site and documentation hrefs, assets, queries and real decoded IDs", async ({
  onTestFinished,
}) => {
  const out = await fixture(
    {
      "index.html": `<link rel="stylesheet" href="/assets/site.css?v=1"><a href='/docs/guide/?q=1&amp;mode=docs#some%20id'>Docs</a><a href="#local">Local</a><i id="local"></i>`,
      "docs/guide/index.html": `<h2 id='some&#32;id'>Target</h2><a href="https://a13n.dev/integrations/github#verify">GitHub</a><a href="https://other.example/missing">External</a>`,
      "integrations/github/index.html": `<h2 id=verify>Verify</h2><a href="../../docs/guide/#some%20id">Docs again</a>`,
      "assets/site.css": "body{}",
      "sitemap.xml": sitemap("/integrations/github/"),
    },
    onTestFinished,
  );
  expect(await checkLinks(out, ["/integrations/github/"])).toEqual({
    count: 3,
    errors: [],
  });
});

test("reports missing assets, missing anchors, malformed escapes and unpublished manifest pages", async ({
  onTestFinished,
}) => {
  const out = await fixture(
    {
      "index.html": `<a href="/missing.svg?download">Missing</a><a href="/docs/guide/#fake">Fake</a><a href="/%xx">Invalid</a>`,
      "docs/guide/index.html": `<script>const html = '<a id="fake">Fail</a>'</script><h2 id=real>Only real target</h2>`,
      "use-cases/index.html": "<h1>Use cases</h1>",
      "sitemap.xml": sitemap("/integrations/github/"),
    },
    onTestFinished,
  );
  expect(
    (await checkLinks(out, ["/use-cases/", "/integrations/github/"])).errors,
  ).toEqual([
    "Page manifest -> /integrations/github/: missing built page",
    "Page manifest -> /use-cases/: missing from sitemap.xml",
    "index.html -> /%xx: invalid URL or percent encoding",
    "index.html -> /docs/guide/#fake: missing id fake",
    "index.html -> /missing.svg?download: missing target",
  ]);
});

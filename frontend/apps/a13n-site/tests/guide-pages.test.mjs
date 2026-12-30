import { readFile } from "node:fs/promises";
import { JSDOM } from "jsdom";
import { beforeAll, expect, onTestFinished, test, vi } from "vitest";
import { parse as yaml } from "yaml";
import { ORIGIN } from "../blog/identity.ts";
import { loadPosts } from "../blog/posts.ts";
import { loadIntegrations } from "../integrations/catalog.ts";
import {
  guidesByKey,
  integrationGuidePath,
  joinGuides,
} from "../integrations/guides.ts";
import { landingPage } from "../landing/page.ts";
import {
  loadSitePages,
  sitePageRedirects,
  sitePageRequest,
} from "../page-manifest.ts";
import { locales } from "../src/locales.ts";
import { codingPath, managedPath, sandboxPath } from "../use-cases/content.ts";

let pages;
beforeAll(async () => {
  pages = await loadSitePages();
});

const githubPath = "/integrations/github/";
const guidePaths = [
  "github",
  "atlassian",
  "gitlab",
  "notion",
  "context7",
  "linear",
  "supabase",
  "stripe",
  "cloudflare",
].map(integrationGuidePath);
const casePaths = ["/use-cases/", managedPath, sandboxPath, codingPath];
const paths = ["/integrations/", ...guidePaths, ...casePaths];
const collections = ["/integrations/", "/use-cases/"];

function text(document, selector) {
  return document.querySelector(selector).textContent;
}

async function render(path) {
  const html = await pages.find((page) => page.path === path).render();
  return new JSDOM(html, { url: `${ORIGIN}${path}` });
}

test("publishes exact paths, finite aliases, and English-only page metadata", async () => {
  expect(pages.map((page) => page.path)).toEqual(paths);
  const redirects = sitePageRedirects(pages).split("\n");
  for (const path of paths) {
    expect(sitePageRequest(pages, path)?.kind).toBe("html");
    expect(sitePageRequest(pages, `${path}og.png`)?.kind).toBe("og");
    for (const alias of [path.slice(0, -1), `${path}index.html`]) {
      expect(sitePageRequest(pages, alias)).toMatchObject({
        page: { path },
        kind: "redirect",
      });
      expect(redirects).toContain(`${alias} ${path} 301`);
    }
    expect(sitePageRequest(pages, `${path}extra/`)).toBeUndefined();
    const { window } = await render(path);
    try {
      const { document: doc } = window;
      const scripts = doc.querySelectorAll(
        'script[type="application/ld+json"]',
      );
      expect(scripts).toHaveLength(1);
      const graph = JSON.parse(scripts[0].textContent)["@graph"];
      expect(graph).toHaveLength(4);
      const [page, breadcrumbs, project, publisher] = graph;
      expect(doc.documentElement.lang).toBe("en");
      expect(doc.querySelector('link[rel="canonical"]').href).toBe(
        `${ORIGIN}${path}`,
      );
      expect(doc.querySelector('meta[property="og:url"]').content).toBe(
        `${ORIGIN}${path}`,
      );
      expect(doc.querySelector('meta[property="og:image"]').content).toBe(
        `${ORIGIN}${path}og.png`,
      );
      expect(
        doc.querySelector('link[hreflang], link[type="application/rss+xml"]'),
      ).toBeNull();
      const index = collections.includes(path);
      expect(page).toMatchObject({
        "@type": index ? "CollectionPage" : "WebPage",
        about: { "@id": `${ORIGIN}/#project` },
        publisher: { "@id": `${ORIGIN}/#organization` },
      });
      expect(project).toMatchObject({
        "@type": "SoftwareSourceCode",
        "@id": page.about["@id"],
        creator: page.publisher,
      });
      expect(publisher).toMatchObject({
        "@type": "Organization",
        "@id": page.publisher["@id"],
      });
      expect(breadcrumbs["@type"]).toBe("BreadcrumbList");
      expect(breadcrumbs.itemListElement.map(({ item }) => item)).toEqual([
        `${ORIGIN}/`,
        `${ORIGIN}/${path.split("/")[1]}/`,
        ...(index ? [] : [`${ORIGIN}${path}`]),
      ]);
    } finally {
      window.close();
    }
  }
  expect(sitePageRequest(pages, "/integrations/sentry/")).toBeUndefined();
  expect(sitePageRequest(pages, "/integrations/martllm/")).toBeUndefined();
}, 30_000);

test("joins guides only to built-in catalog entries with verified vendor sources and valid related cases", async () => {
  const catalog = await loadIntegrations();
  const builtin = catalog.find(({ key }) => key === "github");
  const { github } = guidesByKey;
  expect(joinGuides(catalog)[0].integration).toBe(builtin);
  expect(() => joinGuides([], { github })).toThrow(/matching built-in/);
  expect(() =>
    joinGuides([{ ...builtin, source: "community" }], { github }),
  ).toThrow(/matching built-in/);
  expect(() =>
    joinGuides(catalog, { github: { ...github, sources: [] } }),
  ).toThrow(/verified official/);
  for (const patch of [
    { verifiedOn: undefined },
    { verifiedOn: "2026-02-31" },
    { url: "https://github.com.example.com/github/github-mcp-server" },
    { url: "https://github.com/other/github-mcp-server" },
    { url: "https://github.com/github/github-mcp-server-copy" },
    { url: "https://github.com:8443/github/github-mcp-server" },
    { url: "https://mcpservers.org/" },
  ]) {
    expect(() =>
      joinGuides(catalog, {
        github: { ...github, sources: [{ ...github.sources[0], ...patch }] },
      }),
    ).toThrow(/verified official/);
  }
  expect(() =>
    joinGuides(catalog, {
      github: { ...github, relatedUseCases: ["/use-cases/missing/"] },
    }),
  ).toThrow(/unknown use case/);
});

test("GitHub setup uses the catalog endpoint and copies the selected a13n configuration", async ({
  onTestFinished,
}) => {
  const { window } = await render(githubPath);
  onTestFinished(() => {
    window.close();
    vi.unstubAllGlobals();
  });
  const doc = window.document;
  expect(doc.querySelector(".search")).toBeNull();
  expect(doc.querySelector('script[type="module"]').getAttribute("src")).toBe(
    "/src/guide.ts",
  );
  expect(text(doc, ".endpoint code")).toBe(
    "https://api.githubcopilot.com/mcp/",
  );
  expect(text(doc, ".guide-facts")).toContain("api.githubcopilot.com");
  expect(text(doc, ".guide-body")).toContain(
    "GET /api/v1/connections/{id}/tools",
  );
  expect(text(doc, ".guide-body")).toContain(
    "POST /api/v1/connections/{id}/test",
  );
  expect(text(doc, '[data-format="1"] p')).toContain(
    "overrides the packaged preset",
  );
  expect(doc.querySelectorAll('.configs input[type="radio"]')).toHaveLength(3);
  expect(doc.querySelectorAll(".snippet")).toHaveLength(2);
  expect(doc.querySelector(`main a[href="${managedPath}"]`)).not.toBeNull();
  expect(
    doc.querySelector('main a[href="/integrations/#github"]'),
  ).not.toBeNull();
  const writeText = vi.fn(async () => {});
  for (const name of ["window", "document", "HTMLButtonElement"])
    vi.stubGlobal(name, window[name]);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal("fetch", async () => {
    throw new Error("offline");
  });
  await import("../src/guide.ts");
  doc.querySelector('.configs input[value="1"]').checked = true;
  doc.querySelector(".configs .copy").click();
  expect(writeText).toHaveBeenCalledWith(text(doc, '[data-format="1"] code'));
  expect(doc.querySelector(".brand svg")).not.toBeNull();
});

test("lists every setup guide in the directory and keeps the server listing available", async ({
  onTestFinished,
}) => {
  const { window } = await render("/integrations/");
  onTestFinished(() => window.close());
  const doc = window.document;
  expect(
    [...doc.querySelectorAll(".setup-guides li a")].map((a) =>
      a.getAttribute("href"),
    ),
  ).toEqual(guidePaths);
  expect(
    doc.querySelector('input[aria-label="Search servers"]'),
  ).not.toBeNull();
  expect(doc.querySelector(".listing #sentry")).not.toBeNull();
  expect(
    doc.querySelector('#sentry a[href="/integrations/sentry/"]'),
  ).toBeNull();
  const stripe = doc.querySelector("#stripe");
  expect(text(stripe, ".info p")).toContain("sandbox Agent API key");
  expect(text(stripe, '[data-format="1"] code')).toContain(
    "sandbox Agent API key",
  );
  expect(stripe.querySelectorAll('.configs input[type="radio"]')).toHaveLength(
    3,
  );
  expect(yaml(text(stripe, '[data-format="2"] code')).transport).toEqual({
    url: "https://mcp.stripe.com",
    headers: { Authorization: { env: "STRIPE_AUTHORIZATION" } },
  });
});

test.each([
  ["atlassian", "https://mcp.atlassian.com/v2/mcp", "ATLASSIAN_AUTHORIZATION"],
  ["stripe", "https://mcp.stripe.com", "STRIPE_AUTHORIZATION"],
  ["cloudflare", "https://mcp.cloudflare.com/mcp", "CLOUDFLARE_AUTHORIZATION"],
  ["context7", "https://mcp.context7.com/mcp", "CONTEXT7_AUTHORIZATION"],
])(
  "%s guide copies Bearer YAML without an OAuth registration claim",
  async (key, url, env) => {
    const { window } = await render(integrationGuidePath(key));
    onTestFinished(() => window.close());
    const doc = window.document;
    expect(text(doc, ".endpoint code")).toBe(url);
    expect(yaml(text(doc, '[data-format="2"] code')).transport).toEqual({
      url,
      headers: { Authorization: { env } },
    });
    expect(text(doc, '[data-format="0"] code')).toContain(
      key === "context7" ? "Auth: Bearer" : "Auth: OAuth",
    );
    if (key === "context7")
      expect(text(doc, ".guide-body")).toContain(
        "https://mcp.context7.com/mcp/oauth",
      );
    if (key === "atlassian")
      expect(text(doc, "main h1")).toMatch(/Jira and Confluence/);
  },
);

test.each([
  ["gitlab", "https://gitlab.com/api/v4/mcp", { scope: "mcp" }],
  ["notion", "https://mcp.notion.com/mcp", {}],
  ["linear", "https://mcp.linear.app/mcp/readonly", {}],
  [
    "supabase",
    "https://mcp.supabase.com/mcp?project_ref=YOUR_PROJECT_REF&read_only=true&features=database,docs",
    {},
  ],
])(
  "%s guide copies the documented DCR transport and recommended URL",
  async (key, url, extra) => {
    const { window } = await render(integrationGuidePath(key));
    onTestFinished(() => window.close());
    const doc = window.document;
    expect(text(doc, ".endpoint code")).toBe(url);
    expect(text(doc, '[data-format="0"] code')).toContain(url);
    expect(yaml(text(doc, '[data-format="2"] code')).transport).toEqual({
      url,
      oauth: { registration: "dcr", ...extra },
    });
  },
);

test("maps outcomes to workflows and links guides back to their related cases", async () => {
  const { window } = await render("/use-cases/");
  try {
    expect(
      [...window.document.querySelectorAll("tbody th a")].map((a) =>
        a.getAttribute("href"),
      ),
    ).toEqual([managedPath, sandboxPath, codingPath]);
  } finally {
    window.close();
  }
  for (const [path, guideKeys] of [
    [
      managedPath,
      [
        "github",
        "atlassian",
        "gitlab",
        "notion",
        "linear",
        "stripe",
        "cloudflare",
      ],
    ],
    [codingPath, ["github", "gitlab", "context7", "linear", "supabase"]],
    [sandboxPath, ["notion", "supabase", "cloudflare"]],
  ]) {
    const { window } = await render(path);
    try {
      const doc = window.document;
      const hrefs = [
        ...doc.querySelectorAll('.guide-body a[href^="/integrations/"]'),
      ]
        .map((a) => a.getAttribute("href"))
        .filter((href) => href !== "/integrations/");
      expect(hrefs).toEqual(guideKeys.map(integrationGuidePath));
      if (path === sandboxPath)
        expect(text(doc, ".guide-body")).toContain(
          'sandbox.mode = "disabled" and inherit egress',
        );
    } finally {
      window.close();
    }
  }
});

test("all landing editions keep docs and blog links and expose all English use cases", async () => {
  const [template, posts] = await Promise.all([
    readFile(new URL("../index.html", import.meta.url), "utf8"),
    loadPosts(),
  ]);
  for (const locale of locales) {
    const { window } = new JSDOM(landingPage(template, locale, posts));
    try {
      const doc = window.document;
      const nav = [...doc.querySelectorAll('nav a[href="/use-cases/"]')];
      expect(nav).toHaveLength(2);
      expect(nav[0].textContent === "Use cases").toBe(locale === "en");
      for (const path of casePaths)
        expect(
          doc.querySelector(`.resources a[href="${path}"]`),
        ).not.toBeNull();
      expect(doc.querySelector('.resources a[href^="/docs/"]')).not.toBeNull();
      expect(doc.querySelector('.resources a[href^="/blog/"]')).not.toBeNull();
    } finally {
      window.close();
    }
  }
}, 30_000);

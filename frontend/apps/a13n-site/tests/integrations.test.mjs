import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { JSDOM } from "jsdom";
import { parse as toml } from "smol-toml";
import { expect, test, vi } from "vitest";
import { parse as yaml } from "yaml";
import {
  CATALOG,
  communityEntry,
  loadIntegrations,
} from "../integrations/catalog.ts";
import { guidesByKey, joinGuides } from "../integrations/guides.ts";
import { integrationsPage } from "../integrations/page.ts";
import { snippets } from "../integrations/snippets.ts";

const fixture = {
  key: "my-search",
  name: 'Search "A & B"',
  description: "Read the team’s C:\\docs index.",
  url: "https://search.example.com/mcp?version=2&mode=test",
  auth: "oauth",
  documentation_url: "https://docs.example.com/search",
  a13n_guide_url: "https://docs.example.com/search#a13n",
  requirements: 'Create a "read" account.',
};
const entry = (overrides = {}) =>
  communityEntry(
    { ...fixture, ...overrides },
    "my-search.json",
    new Set(["github"]),
  );

test.each([
  { extra: true },
  { logo_url: "https://example.com/icon.svg" },
  { key: "unrelated" },
  { name: "   " },
  { name: "A".repeat(129) },
  { description: "" },
  { description: "a".repeat(161) },
  { requirements: "a".repeat(301) },
  { name: "<img src=x>" },
  { description: "[click](javascript:foo)" },
  { requirements: "[link][here]" },
  { requirements: "**Read this**" },
  { requirements: "*Read this*" },
  { auth: "unknown" },
  { header_names: [] },
  { header_names: ["x-test"] },
  { auth: "headers" },
  { auth: "headers", header_names: [] },
  { auth: "headers", header_names: ["x-key", "x-key"] },
  {
    auth: "headers",
    header_names: Array.from({ length: 33 }, (_, i) => `x-${i}`),
  },
  { documentation_url: undefined },
  { documentation_url: "https://claude.com/connectors/foo" },
  { documentation_url: "https://support.claude.com./help" },
  { documentation_url: "https://mcpservers.org" },
  { a13n_guide_url: "https://partners.claude.com" },
])("rejects malformed listing %j", (overrides) =>
  expect(() => entry(overrides)).toThrow(),
);

test.each(["0key", "A", "a_b", "a".repeat(65), "github"])(
  "rejects invalid or built-in key %s even if the filename matches",
  (key) => {
    expect(() =>
      communityEntry({ ...fixture, key }, `${key}.json`, new Set(["github"])),
    ).toThrow();
  },
);

test.each([
  "http://example.com",
  "https://",
  "https:example.com",
  "https://user:pass@example.com/",
  "https://example.com/?api_key=value",
  "https://localhost.",
  "https://sub.localhost",
  "https://example.local",
  "https://foo.INTERNAL.",
  "https://127.1",
  "https://0x7f000001",
  "https://10.0.0.1",
  "https://172.16.1.1/",
  "https://192.168.0.1",
  "https://169.254.169.254",
  "https://[::1]",
  "https://[fc00::1]",
  "https://[fe80::2]",
  "https://[::ffff:192.168.1.1]",
  `https://example.org/${"x".repeat(2048)}`,
])("blocks unsafe hosts and invalid URLs on every field (case %#)", (url) => {
  for (const field of ["url", "documentation_url", "a13n_guide_url"])
    expect(() => entry({ [field]: url })).toThrow();
});

test.each([
  "X-Key",
  "x key",
  "x".repeat(129),
  "host",
  "authorization",
  "connection",
  "content-length",
  "content-type",
  "accept",
  "accept-encoding",
  "cookie",
  "set-cookie",
  "keep-alive",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
  "mcp-session-id",
  "proxy-id",
  "sec-key",
])("rejects Service-reserved or malformed credential header %s", (name) => {
  expect(() => entry({ auth: "headers", header_names: [name] })).toThrow();
});

test.each(["none", "oauth", "bearer", "headers"])(
  "round-trips %s configuration, escaping user text and separating credentials",
  (auth) => {
    const item = entry({
      auth,
      ...(auth === "headers" && { header_names: ["x-key", "x_key", "on"] }),
    });
    const [console, service, harness] = snippets(item);
    expect(console.code).toContain("Custom Remote MCP");
    expect(console.code).toContain(item.url);
    const { source, a13n_guide_url, ...preset } = item;
    expect(toml(service.code)).toEqual({
      providers: { mcp_servers: [preset] },
    });
    const config = yaml(harness.code);
    expect(config).toMatchObject({
      schema_version: "2",
      kind: "mcp_server",
      id: "mcp-my-search",
      name: item.name,
    });
    const { url, ...authentication } = config.transport;
    expect(url).toBe(item.url);
    if (auth === "headers") {
      expect(console.code).toContain("Header names: x-key, x_key, on");
      expect(Object.keys(authentication.headers)).toEqual(item.header_names);
      const variables = Object.values(authentication.headers).map(
        ({ env }) => env,
      );
      expect(new Set(variables).size).toBe(3);
      for (const name of variables) expect(name).toMatch(/^[A-Z][A-Z0-9_]+$/);
    } else if (auth === "bearer")
      expect(authentication).toEqual({
        headers: { Authorization: { env: "MY_SEARCH_AUTHORIZATION" } },
      });
    else if (auth === "oauth")
      expect(authentication).toEqual({ oauth: { registration: "dcr" } });
    else expect(authentication).toEqual({});
  },
);

test("publishes every packaged server without third-party directories or remote images, including when community/ is absent", async ({
  onTestFinished,
}) => {
  const dir = await mkdtemp(join(tmpdir(), "a13n-integrations-"));
  onTestFinished(() => rm(dir, { recursive: true }));
  const builtIns = await loadIntegrations(join(dir, "absent"));
  expect(await loadIntegrations(dir)).toEqual(builtIns);
  const raw = JSON.parse(await readFile(CATALOG, "utf8"));
  expect(builtIns.map(({ key }) => key).sort()).toEqual(
    raw.map(({ key }) => key).sort(),
  );
  const html = await integrationsPage(builtIns);
  expect(html.match(/<details class="server"/g)).toHaveLength(raw.length);
  // The Yahoo Finance endpoint itself is hosted by a community gateway. Never link its directory.
  expect(html).not.toMatch(
    /href="https:\/\/[^/]*(?:claude\.com|mcpservers\.org)/i,
  );
  expect(builtIns.map((item) => item.documentation_url)).not.toContainEqual(
    expect.stringMatching(/(?:claude\.com|mcpservers\.org)\//i),
  );
  expect(html.match(/<img[^>]+src="https?:|logo_url/gi)).toBeNull();
  expect(html).toContain("No community servers yet");
  expect(html).toContain("CONTRIBUTING.md#mcp-integrations");
  expect(html).toContain("Search for GitHub");
  expect(html).toContain("/brand/github.svg");
  expect(html).toContain('rel="noopener noreferrer"');
  await writeFile(join(dir, "my-search.json"), JSON.stringify(fixture));
  expect(
    (await loadIntegrations(dir)).filter((item) => item.source === "community"),
  ).toEqual([entry()]);
  await writeFile(join(dir, "wrong.json"), JSON.stringify(fixture));
  await expect(loadIntegrations(dir)).rejects.toThrow(/wrong.json.*filename/);
});

test("renders the English collection, stable anchors and vendor links with source-specific attribution", async () => {
  const catalog = await loadIntegrations();
  const entries = [
    entry(),
    { ...entry(), key: "google", name: "Community Search" },
    catalog.find((item) => item.key === "github"),
  ];
  const html = await integrationsPage(
    entries,
    joinGuides(entries, { github: guidesByKey.github }),
  );
  const doc = new JSDOM(html).window.document;
  expect(doc.querySelector('link[rel="canonical"]').href).toBe(
    "https://a13n.dev/integrations/",
  );
  expect(doc.querySelector('meta[property="og:image"]').content).toBe(
    "https://a13n.dev/integrations/og.png",
  );
  const graph = JSON.parse(
    doc.querySelector('script[type="application/ld+json"]').textContent,
  )["@graph"];
  expect(graph.map((item) => item["@type"])).toEqual([
    "CollectionPage",
    "BreadcrumbList",
    "SoftwareSourceCode",
    "Organization",
  ]);
  expect(doc.querySelectorAll('nav a[href="/integrations/"]')).toHaveLength(2);
  expect(doc.querySelector("#google .tile").innerHTML).toBe("CS");
  const row = doc.getElementById("my-search");
  expect(row.querySelector("strong").textContent).toBe(fixture.name);
  expect(
    [...row.querySelectorAll("pre code")].map((el) => el.textContent),
  ).toEqual(snippets(entry()).map(({ code }) => code));
  expect(row.textContent).toContain(
    "Community-submitted. Not verified or endorsed by a13n.",
  );
  const links = [...row.querySelectorAll("a")];
  expect(links.map((a) => a.href)).toEqual([
    fixture.documentation_url,
    fixture.a13n_guide_url,
  ]);
  for (const link of links)
    expect(link).toMatchObject({
      target: "_blank",
      rel: "noopener noreferrer ugc",
    });
  expect(doc.querySelector("#github a")).toMatchObject({
    target: "_blank",
    rel: "noopener noreferrer",
  });
  doc.defaultView.close();
});

async function mountDirectory(html, url, onTestFinished) {
  const { window } = new JSDOM(html, { url });
  onTestFinished(() => {
    window.close();
    vi.unstubAllGlobals();
  });
  for (const name of [
    "window",
    "document",
    "Element",
    "HTMLDetailsElement",
    "HTMLButtonElement",
    "location",
    "history",
  ])
    vi.stubGlobal(name, window[name]);
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal("fetch", async () => {
    throw new Error("offline");
  });
  window.HTMLElement.prototype.scrollIntoView = vi.fn();
  vi.resetModules();
  await import("../src/integrations.ts");
  return window;
}

test("copies each format from a deep link, syncs filters and offers submissions for an empty directory", async ({
  onTestFinished,
}) => {
  const entries = (await loadIntegrations()).filter((item) =>
    ["github", "cloudflare"].includes(item.key),
  );
  const guides = joinGuides(entries, {
    github: guidesByKey.github,
    cloudflare: guidesByKey.cloudflare,
  });
  const window = await mountDirectory(
    await integrationsPage(entries, guides),
    "https://a13n.dev/integrations/?q=other#github",
    onTestFinished,
  );
  const $ = (selector) => window.document.querySelector(selector);
  expect($("#github").open).toBe(true);
  expect(window.location.search).toBe("");
  expect(window.location.hash).toBe("#github");
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  onTestFinished(() => vi.useRealTimers());
  const writeText = vi.fn();
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  const github = entries.find(({ key }) => key === "github");
  $("#github .endpoint button").click();
  expect(writeText).toHaveBeenLastCalledWith(github.url);
  const copy = $("#github .configs button");
  for (const [index, { code }] of snippets(github).entries()) {
    $(`#github input[value="${index}"]`).click();
    expect(copy.disabled).toBe(false);
    copy.click();
    await Promise.resolve();
    expect(writeText).toHaveBeenLastCalledWith(code);
  }
  await vi.runAllTimersAsync();
  const search = $('input[type="search"]');
  search.value = "githubcopilot.com";
  search.dispatchEvent(new window.Event("input"));
  expect($("#github").hidden).toBe(false);
  expect($("#cloudflare").hidden).toBe(true);
  $('button[data-auth="oauth"]').click();
  expect($(".no-results").hidden).toBe(false);
  $(".no-results button").click();
  expect(window.location.search).toBe("");
  expect($("#cloudflare").hidden).toBe(false);
  search.value = "Workers";
  search.dispatchEvent(new window.Event("input"));
  expect(window.location.search).toBe("?q=Workers");
  expect($('button[data-source="all"] span').textContent).toBe("1");
  $('button[data-source="community"]').click();
  expect($(".empty.community").hidden).toBe(false);
});

test("matches servers with a Bearer setup under both supported authentication filters", async ({
  onTestFinished,
}) => {
  const dual = ["atlassian", "stripe", "cloudflare"];
  const bearerOnly = ["github", "context7"];
  const oauthOnly = ["gitlab"];
  const keys = [...dual, ...bearerOnly, ...oauthOnly];
  const entries = (await loadIntegrations()).filter(({ key }) =>
    keys.includes(key),
  );
  const guides = joinGuides(
    entries,
    Object.fromEntries(keys.map((key) => [key, guidesByKey[key]])),
  );
  const { document: doc } = await mountDirectory(
    await integrationsPage(entries, guides),
    "https://a13n.dev/integrations/",
    onTestFinished,
  );
  const visible = () =>
    Array.from(
      doc.querySelectorAll(".server:not([hidden])"),
      ({ id }) => id,
    ).sort();
  doc.querySelector('button[data-auth="bearer"]').click();
  expect(visible()).toEqual([...dual, ...bearerOnly].sort());
  doc.querySelector('button[data-auth="oauth"]').click();
  expect(visible()).toEqual([...dual, ...oauthOnly].sort());
  for (const key of dual)
    expect(doc.querySelector(`#${key} .auth`).textContent).toBe(
      "OAuth · Bearer",
    );
});

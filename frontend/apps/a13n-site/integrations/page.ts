import { readdirSync } from "node:fs";
import { join } from "node:path";
import { esc, INTEGRATIONS_PATH } from "../blog/identity.ts";
import { guidePage, type GuidePageMeta } from "../blog/pages.ts";
import type { Integration } from "./catalog.ts";
import { configTabs, endpointSnippet } from "./config-blocks.ts";
import {
  integrationGuidePath,
  joinGuides,
  type PublishedGuide,
} from "./guides.ts";

const contribution =
  "https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md#mcp-integrations";
const submit = `<a class="link link-ink" href="${contribution}">Submit a server<span class="arr" aria-hidden="true">→</span></a>`;
const sources = { all: "All", "built-in": "Built-in", community: "Community" };
const auth = {
  all: "All",
  oauth: "OAuth",
  none: "Public",
  bearer: "Bearer",
  headers: "Headers",
};

// The registry also contains CDN URLs. Only pass actual bundled SVGs to Vite's HTML loader.
const brandDir = "/node_modules/a13n-ui/src/brand";
const icons = new Set(readdirSync(join(import.meta.dirname, "..", brandDir)));
function identity({ key, name, source }: Integration) {
  const words = name.split(/\s+|(?<=[a-z])(?=[A-Z])/);
  const initials =
    [...words[0]][0] + (words.length > 1 ? [...words.at(-1)!][0] : "");
  return source === "built-in" && icons.has(`${key}.svg`)
    ? `<img src="${brandDir}/${key}.svg" width="24" height="24" alt="" />`
    : esc(initials.toUpperCase());
}

function filters(group: "source" | "auth", labels: Record<string, string>) {
  return `<div class="filters" role="group" aria-label="${group === "source" ? "Source" : "Authentication"}">${Object.entries(
    labels,
  )
    .map(
      ([key, label]) =>
        `<button type="button" data-${group}="${key}" aria-pressed="${key === "all"}">${label}${group === "source" ? ` <span></span>` : ""}</button>`,
    )
    .join("")}</div>`;
}

async function row(item: Integration, guide?: PublishedGuide) {
  const {
    key,
    name,
    description,
    url,
    source,
    documentation_url,
    a13n_guide_url,
  } = item;
  const requirements = guide?.setup?.requirements ?? item.requirements;
  const authModes = [item.auth];
  const harnessAuth = guide?.setup?.harnessAuth;
  if (harnessAuth && harnessAuth !== item.auth) authModes.push(harnessAuth);
  const community = source === "community";
  const link = (href: string | undefined, label: string) =>
    href
      ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer${community ? " ugc" : ""}">${label} <span aria-hidden="true">↗</span></a>`
      : "";
  return `<details class="server" id="${key}" data-source="${source}" data-auth="${authModes.join(" ")}" data-host="${esc(new URL(url).hostname)}">
    <summary>
      <span class="tile" aria-hidden="true">${identity(item)}</span>
      <span class="about"><strong>${esc(name)}</strong><span>${esc(description)}</span></span>
      <span class="badges"><span class="origin">${sources[source]}</span><span class="auth">${authModes.map((mode) => auth[mode]).join(" · ")}</span></span>
      <span class="toggle" aria-hidden="true"></span>
    </summary>
    <div class="setup">
      <div class="info">
        ${endpointSnippet(guide?.setup?.url ?? url)}
        ${requirements ? `<p>${esc(requirements)}</p>` : ""}
        ${community ? `<p class="disclaimer">Community-submitted. Not verified or endorsed by a13n.</p>` : ""}
        ${documentation_url || a13n_guide_url ? `<div class="vendor">${link(documentation_url, "Vendor docs")}${link(a13n_guide_url, "Vendor guide for a13n")}</div>` : ""}
        ${guide ? `<div class="vendor"><a href="${integrationGuidePath(key)}">${esc(name)} setup guide <span aria-hidden="true">→</span></a></div>` : ""}
      </div>
      ${await configTabs(item, guide?.setup)}
    </div>
  </details>`;
}

export const integrationsMeta = {
  section: "integrations",
  path: INTEGRATIONS_PATH,
  title: "MCP integrations",
  description:
    "Browse remote MCP servers and copy setup instructions for a13n Console, Service, and Harness UI.",
} satisfies GuidePageMeta;

export async function integrationsPage(
  entries: Integration[],
  guides: readonly PublishedGuide[] = joinGuides(entries),
) {
  const guidesByKey = new Map(guides.map((guide) => [guide.key, guide]));
  return guidePage(
    integrationsMeta,
    `<main class="directory wrap">
    <header class="intro">
      <h1>${integrationsMeta.title}</h1>
      <p>Find a remote server. <span>Copy its setup for Console, Service, or Harness UI.</span></p>
      <div class="strip"><span><span>Transport</span> Streamable HTTP</span>${submit}</div>
    </header>
    ${
      guides.length
        ? `<section class="setup-guides" aria-labelledby="setup-guides-title">
      <h2 id="setup-guides-title">Setup guides</h2>
      <ul role="list">${guides.map(({ key, integration }) => `<li><a href="${integrationGuidePath(key)}">${esc(integration.name)} <span aria-hidden="true">→</span></a></li>`).join("")}</ul>
    </section>`
        : ""
    }
    <div class="controls" hidden>
      <label class="search"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="10.5" cy="10.5" r="7.5"/><path d="m16 16 5 5"/></svg><input type="search" aria-label="Search servers" placeholder="Name, description, or host" /></label>
      <div class="facets">${filters("source", sources)}${filters("auth", auth)}</div>
    </div>
    <div class="listing">
      <div class="columns"><span role="status">${entries.length} servers</span><span>Source</span><span>Auth</span></div>
      ${(await Promise.all(entries.map((item) => row(item, item.source === "built-in" ? guidesByKey.get(item.key) : undefined)))).join("\n")}
      <div class="empty community" hidden><h2>No community servers yet</h2><p>Publish setup instructions for your remote MCP server here.</p>${submit}</div>
      <div class="empty no-results" hidden><h2>No matching servers</h2><button type="button">Clear search and filters</button></div>
    </div>
  </main>`,
    "/src/integrations.ts",
  );
}

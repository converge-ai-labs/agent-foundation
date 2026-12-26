import { readdirSync } from "node:fs";
import { join } from "node:path";
import { esc, INTEGRATIONS_PATH, ORIGIN } from "../blog/identity.ts";
import { htmlPage } from "../blog/pages.ts";
import type { Integration } from "./catalog.ts";
import { snippets } from "./snippets.ts";

const contribution =
  "https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md#mcp-integrations";
const submit = `<a class="submit" href="${contribution}">Submit a server <span aria-hidden="true">↗</span></a>`;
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
function identity({ key, name }: Integration) {
  const words = name.split(/\s+|(?<=[a-z])(?=[A-Z])/);
  const initials =
    [...words[0]][0] + (words.length > 1 ? [...words.at(-1)!][0] : "");
  return icons.has(`${key}.svg`)
    ? `<img src="${brandDir}/${key}.svg" width="30" height="30" alt="" />`
    : `<span class="monogram" aria-hidden="true">${esc(initials.toUpperCase())}</span>`;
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

const copy = `<button class="copy" type="button" aria-live="polite">Copy</button>`;
function row(item: Integration) {
  const {
    key,
    name,
    description,
    url,
    source,
    requirements,
    documentation_url,
    a13n_guide_url,
  } = item;
  const community = source === "community";
  const link = (href: string | undefined, label: string) =>
    href
      ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer${community ? " ugc" : ""}">${label} <span aria-hidden="true">↗</span></a>`
      : "";
  const configs = snippets(item);
  return `<details class="server" id="${key}" data-source="${source}" data-auth="${item.auth}" data-host="${esc(new URL(url).hostname)}">
    <summary>
      ${identity(item)}
      <span class="about"><strong>${esc(name)}</strong><span>${esc(description)}</span></span>
      <span class="origin">${sources[source]}</span><span class="auth">${auth[item.auth]}</span>
      <span class="toggle" aria-hidden="true"></span>
    </summary>
    <div class="setup">
      <div class="info">
        ${community ? `<p class="disclaimer">Community-submitted. Not verified or endorsed by a13n.</p>` : ""}
        <div class="endpoint"><code>${esc(url)}</code>${copy}</div>
        ${requirements ? `<p>${esc(requirements)}</p>` : ""}
        ${documentation_url || a13n_guide_url ? `<div class="vendor">${link(documentation_url, "Vendor docs")}${link(a13n_guide_url, "Vendor guide for a13n")}</div>` : ""}
      </div>
      <div class="configs">
        <div class="formats" role="radiogroup" aria-label="Configuration for ${esc(name)}">
          ${configs.map(({ label }, i) => `<label><input type="radio" class="vh" name="format-${key}" value="${i}"${i === 0 ? " checked" : ""} />${label}</label>`).join("")}
        </div>
        ${configs.map(({ label, code, note }, i) => `<section data-format="${i}" aria-label="${label}"><div class="sample"><pre><code>${esc(code)}</code></pre>${copy}</div>${note ? `<p>${esc(note)}</p>` : ""}</section>`).join("")}
      </div>
    </div>
  </details>`;
}

export function integrationsPage(entries: Integration[]) {
  const title = "MCP integrations";
  const description =
    "Browse remote MCP servers and copy setup instructions for a13n Console, Service, and Harness UI.";
  return htmlPage(
    {
      section: "integrations",
      locale: "en",
      availableLocales: ["en"],
      title: `${title} — a13n`,
      description,
      data: {
        "@type": "CollectionPage",
        name: title,
        description,
        inLanguage: "en",
        url: `${ORIGIN}${INTEGRATIONS_PATH}`,
      },
    },
    `<main class="directory wrap">
    <div class="intro">
      <div><h1>${title}</h1><p>Find a remote server and copy its setup for Console, Service, or Harness UI.</p></div>
      ${submit}
    </div>
    <div class="controls" hidden>
      <label class="search"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="10.5" cy="10.5" r="7.5"/><path d="m16 16 5 5"/></svg><input type="search" aria-label="Search servers" placeholder="Search by name, description, or host" /></label>
      <div class="facets">${filters("source", sources)}${filters("auth", auth)}</div>
    </div>
    <div class="listing">
      <div class="columns"><span role="status">${entries.length} servers</span><span>Source</span><span>Auth</span></div>
      ${entries.map(row).join("\n")}
      <div class="empty community" hidden><h2>No community servers yet</h2><p>Publish setup instructions for your remote MCP server here.</p>${submit}</div>
      <div class="empty no-results" hidden><h2>No matching servers</h2><button type="button">Clear search and filters</button></div>
    </div>
  </main>`,
  );
}

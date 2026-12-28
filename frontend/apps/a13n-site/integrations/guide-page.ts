import { esc, INTEGRATIONS_PATH } from "../blog/identity.ts";
import { guidePage, type GuidePageMeta } from "../blog/pages.ts";
import {
  guideIntro,
  guideTrail,
  linkList,
  listItems,
} from "../guide-layout.ts";
import { useCases } from "../use-cases/content.ts";
import { configTabs, endpointSnippet } from "./config-blocks.ts";
import { integrationGuidePath, type PublishedGuide } from "./guides.ts";
import { authLabels } from "./snippets.ts";

export function integrationGuideMeta(guide: PublishedGuide): GuidePageMeta {
  return {
    section: "integrations",
    path: integrationGuidePath(guide.key),
    title: guide.title ?? `${guide.integration.name} MCP setup`,
    description: guide.summary,
  };
}

export async function integrationGuidePage(guide: PublishedGuide) {
  const item = guide.integration;
  const url = guide.setup?.url ?? item.url;
  const authentication = guide.setup?.harnessAuth
    ? "OAuth (Service) · Bearer (Harness UI)"
    : authLabels[item.auth];
  const meta = integrationGuideMeta(guide);
  return guidePage(
    meta,
    `<main class="guide wrap">
    ${guideIntro(meta.title, meta.description, guideTrail(INTEGRATIONS_PATH, "Integrations", "Setup guide"))}
    <div class="guide-layout">
      <aside class="guide-aside" aria-label="Connection details">
        <dl class="guide-facts">
          <div><dt>Transport</dt><dd>Streamable HTTP</dd></div>
          <div><dt>Authentication</dt><dd>${esc(authentication)}</dd></div>
          <div><dt>MCP destination</dt><dd><code>${esc(new URL(url).hostname)}</code></dd></div>
        </dl>
        <p>This is the MCP endpoint’s destination host. Configure OAuth discovery and token hosts (if used) and sandbox shell egress separately.</p>
        ${linkList([[`${INTEGRATIONS_PATH}#${item.key}`, "Open directory entry"]])}
      </aside>
      <div class="guide-body">
        <section><h2>Authentication and scopes</h2><ul>${listItems(guide.authAndScopes)}</ul></section>
        <section><h2>Configure the connection</h2>
          ${endpointSnippet(url)}
          ${await configTabs(item, guide.setup)}
        </section>
        <section><h2>Verify with a read-only request</h2><ol>${listItems(guide.verification)}</ol></section>
        <section><h2>Troubleshooting</h2><ul>${listItems(guide.troubleshooting)}</ul></section>
        <section><h2>Official sources</h2><ul class="source-list">
          ${guide.sources.map(({ label, url, verifiedOn }) => `<li><a href="${esc(url)}">${esc(label)} <span aria-hidden="true">↗</span></a><small>Verified <time datetime="${verifiedOn}">${verifiedOn}</time></small></li>`).join("")}
        </ul></section>
        <section><h2>Related use cases</h2>${linkList(useCases.filter(({ path }) => guide.relatedUseCases.includes(path)).map(({ path, title }) => [path, title]))}</section>
        <section><h2>Keep reading</h2>${linkList([
          [
            "/docs/a13n-service/tools/#connections",
            "Configure Service connections",
          ],
          ["/docs/a13n-harness-ui/mcp/", "Configure MCP in Harness UI"],
          [
            "/blog/mcp-and-acp-for-production-agents/",
            "MCP and ACP for production agents",
          ],
        ])}</section>
      </div>
    </div>
  </main>`,
  );
}

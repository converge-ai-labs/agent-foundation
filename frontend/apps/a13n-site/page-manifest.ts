import { INTEGRATIONS_PATH, USE_CASES_PATH, ogPath } from "./blog/identity.ts";
import { guideOg } from "./blog/og.ts";
import type { GuidePageMeta } from "./blog/pages.ts";
import { loadIntegrations } from "./integrations/catalog.ts";
import {
  integrationGuideMeta,
  integrationGuidePage,
} from "./integrations/guide-page.ts";
import { joinGuides } from "./integrations/guides.ts";
import { integrationsMeta, integrationsPage } from "./integrations/page.ts";
import { useCases } from "./use-cases/content.ts";
import {
  useCaseMeta,
  useCasePage,
  useCasesMeta,
  useCasesPage,
} from "./use-cases/page.ts";

interface SitePage extends GuidePageMeta {
  render: () => string | Promise<string>;
  og: () => Promise<Uint8Array>;
}

function page(
  meta: GuidePageMeta,
  render: SitePage["render"],
  footer: string,
): SitePage {
  return { ...meta, render, og: () => guideOg(meta, footer) };
}

/** The published English-only pages outside the landing and blog locale families. */
export async function loadSitePages(): Promise<SitePage[]> {
  const catalog = await loadIntegrations();
  const guides = joinGuides(catalog);
  return [
    page(
      integrationsMeta,
      () => integrationsPage(catalog, guides),
      "Console · Service · Harness UI",
    ),
    ...guides.map((guide) =>
      page(
        integrationGuideMeta(guide),
        () => integrationGuidePage(guide),
        "Remote MCP setup guide",
      ),
    ),
    page(useCasesMeta, useCasesPage, "Agent Foundation workflows"),
    ...useCases.map((item) =>
      page(useCaseMeta(item), () => useCasePage(item, guides), item.product),
    ),
  ];
}

export function isSitePageSection(path: string) {
  return [INTEGRATIONS_PATH, USE_CASES_PATH].some(
    (section) => path === section.slice(0, -1) || path.startsWith(section),
  );
}

const aliases = (path: string) => [path.slice(0, -1), `${path}index.html`];

export function sitePageRequest(pages: readonly SitePage[], path: string) {
  for (const page of pages) {
    if (path === page.path) return { page, kind: "html" } as const;
    if (path === ogPath(page.path)) return { page, kind: "og" } as const;
    if (aliases(page.path).includes(path))
      return { page, kind: "redirect" } as const;
  }
}

export function sitePageRedirects(pages: readonly SitePage[]) {
  return pages
    .flatMap(({ path }) => aliases(path).map((alias) => `${alias} ${path} 301`))
    .join("\n");
}

import { esc, INTEGRATIONS_PATH, USE_CASES_PATH } from "../blog/identity.ts";
import { guidePage, type GuidePageMeta } from "../blog/pages.ts";
import {
  guideIntro,
  guideTrail,
  linkList,
  listItems,
} from "../guide-layout.ts";
import {
  integrationGuidePath,
  type PublishedGuide,
} from "../integrations/guides.ts";
import { useCases, type UseCase } from "./content.ts";

export const useCasesMeta = {
  section: "use-cases",
  path: USE_CASES_PATH,
  title: "AI agent workflows: managed runs, coding, and desktop QA",
  description:
    "Compare three ways to run agents by what goes in, who owns execution, and what you can verify afterward.",
} satisfies GuidePageMeta;

export function useCasesPage() {
  return guidePage(
    useCasesMeta,
    `<main class="guide wrap">
    ${guideIntro(useCasesMeta.title, useCasesMeta.description)}
    <div class="comparison">
      <table role="table" aria-label="Compare use cases">
        <thead role="rowgroup" class="comparison-head"><tr role="row"><th role="columnheader" scope="col">Workflow</th><th role="columnheader" scope="col">Input</th><th role="columnheader" scope="col">Execution boundary &amp; owner</th><th role="columnheader" scope="col">Observable artifact</th></tr></thead>
        <tbody role="rowgroup">${useCases
          .map(
            (item) => `<tr role="row">
          <th role="rowheader" scope="row"><a href="${item.path}">${esc(item.title)} <span aria-hidden="true">→</span></a><small>${esc(item.product)}</small></th>
          <td role="cell"><small aria-hidden="true">Input</small>${esc(item.input)}</td>
          <td role="cell"><small aria-hidden="true">Execution boundary &amp; owner</small>${esc(item.boundary)}</td>
          <td role="cell"><small aria-hidden="true">Observable artifact</small>${esc(item.artifact)}</td>
        </tr>`,
          )
          .join("")}</tbody>
      </table>
    </div>
    <section class="guide-next"><h2>Choose your tools</h2>${linkList([
      ["/docs/overview/choose-your-path/", "Compare a13n products"],
      [INTEGRATIONS_PATH, "Browse MCP integrations"],
    ])}</section>
  </main>`,
  );
}

export function useCaseMeta(item: UseCase): GuidePageMeta {
  return {
    section: "use-cases",
    path: item.path,
    title: item.title,
    description: item.description,
  };
}

export function useCasePage(item: UseCase, guides: readonly PublishedGuide[]) {
  const related = guides.filter((guide) =>
    guide.relatedUseCases.includes(item.path),
  );
  return guidePage(
    useCaseMeta(item),
    `<main class="guide wrap">
    ${guideIntro(item.title, item.description, guideTrail(USE_CASES_PATH, "Use cases", item.product))}
    <div class="guide-layout">
      <aside class="guide-aside" aria-label="Workflow at a glance">
        <dl class="guide-facts">
          <div><dt>Input</dt><dd>${esc(item.input)}</dd></div>
          <div><dt>Execution boundary &amp; owner</dt><dd>${esc(item.boundary)}</dd></div>
          <div><dt>Observable artifact</dt><dd>${esc(item.artifact)}</dd></div>
        </dl>
      </aside>
      <div class="guide-body">
        <section><h2>Run the workflow</h2><ol>${listItems(item.steps)}</ol></section>
        <section><h2>What to verify</h2><ul>${listItems(item.checks)}</ul></section>
        <section><h2>Recover an interrupted run</h2><p>${item.recovery}</p></section>
        ${related.length ? `<section><h2>Related guides</h2>${linkList(related.map(({ key, integration }) => [integrationGuidePath(key), `${integration.name} MCP setup`]))}</section>` : ""}
        <section><h2>Keep reading</h2>${linkList(item.links)}</section>
      </div>
    </div>
  </main>`,
  );
}

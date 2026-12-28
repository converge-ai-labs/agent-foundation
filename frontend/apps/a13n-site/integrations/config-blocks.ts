import { toHtml } from "hast-util-to-html";
import { esc } from "../blog/identity.ts";
import { highlightedPre } from "../blog/markdown.ts";
import type { Integration } from "./catalog.ts";
import { snippets, type SetupOptions } from "./snippets.ts";

const copy = `<button class="copy" type="button" aria-live="polite">Copy</button>`;

export function endpointSnippet(url: string) {
  return `<div class="snippet endpoint">
    <div class="bar"><span>Endpoint</span>${copy}</div>
    <code>${esc(url).replaceAll("/", "/<wbr>").replaceAll("&amp;", "&amp;<wbr>")}</code>
  </div>`;
}

export async function configTabs(item: Integration, setup?: SetupOptions) {
  const configs = snippets(item, setup);
  const panels = await Promise.all(
    configs.map(async ({ label, code, lang, note }, i) => {
      const sample = lang
        ? toHtml(await highlightedPre(code, lang))
        : `<pre><code>${esc(code)}</code></pre>`;
      return `<section data-format="${i}" aria-label="${label}">${sample}${note ? `<p>${esc(note)}</p>` : ""}</section>`;
    }),
  );
  return `<div class="snippet configs">
    <div class="bar">
      <div class="formats" role="radiogroup" aria-label="Configuration for ${esc(item.name)}">
        ${configs.map(({ label }, i) => `<label><input type="radio" class="vh" name="format-${item.key}" value="${i}"${i === 0 ? " checked" : ""} />${label}</label>`).join("")}
      </div>
      ${copy}
    </div>
    ${panels.join("")}
  </div>`;
}

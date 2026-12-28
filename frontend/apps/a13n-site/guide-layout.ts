import { esc } from "./blog/identity.ts";

export const listItems = (items: readonly string[]) =>
  items.map((item) => `<li>${item}</li>`).join("");

export function linkList(
  links: readonly (readonly [href: string, title: string])[],
) {
  return `<ul class="guide-links">${links.map(([href, title]) => `<li><a href="${esc(href)}">${esc(title)} <span aria-hidden="true">→</span></a></li>`).join("")}</ul>`;
}

export function guideIntro(title: string, description: string, trail = "") {
  return `<header class="guide-intro">
    ${trail}
    <h1>${esc(title)}</h1>
    <p>${esc(description)}</p>
  </header>`;
}

export function guideTrail(path: string, label: string, context: string) {
  return `<div class="guide-trail"><a href="${path}"><span aria-hidden="true">←</span> ${esc(label)}</a><span>${esc(context)}</span></div>`;
}

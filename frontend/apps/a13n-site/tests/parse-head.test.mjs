import { parse } from "parse5";
import { expect, test } from "vitest";
import { parseHead } from "../scripts/parse-head.mjs";

const canonical = '<link rel="canonical" href="https://a13n.dev/example/">';
const noindex = '<meta name="robots" content="noindex">';

function metadata(head) {
  return head.childNodes
    .filter(({ tagName }) => tagName === "link" || tagName === "meta")
    .map(({ tagName, attrs }) => ({ tagName, attrs }));
}

test.each([
  ["explicit body", `<head>${canonical}</head><body>${noindex}</body>`],
  [
    "literal boundary inside script",
    `<head><script>let example = "</head><body>";</script>${canonical}</head><body></body>`,
  ],
  [
    "metadata after the closing head token",
    `<head>${canonical}</head>${noindex}<body></body>`,
  ],
  [
    "quoted greater-than in a body attribute",
    `<head>${canonical}</head><body data-example=">">`,
  ],
  [
    "implicit document sections",
    `<title>Example</title>${canonical}<h1>Body</h1>`,
  ],
])("preserves full HTML parsing for %s", (_name, html) => {
  const complete = parse(html)
    .childNodes.find(({ tagName }) => tagName === "html")
    .childNodes.find(({ tagName }) => tagName === "head");
  expect(metadata(parseHead(html))).toEqual(metadata(complete));
});

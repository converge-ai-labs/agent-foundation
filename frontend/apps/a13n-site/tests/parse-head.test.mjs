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

test("stops at a verified body start tag", () => {
  const html = `<html><head>${canonical}${noindex}</HEAD>\n<BODY class="page"><p>Body</p></BODY></html>`;
  const head = parseHead(html);
  expect(
    head.parentNode.childNodes.find(({ tagName }) => tagName === "body")
      .childNodes,
  ).toEqual([]);
  expect(metadata(head)).toEqual(metadata(fullHead(html)));
});

function fullHead(html) {
  return parse(html)
    .childNodes.find(({ tagName }) => tagName === "html")
    .childNodes.find(({ tagName }) => tagName === "head");
}

test.each([
  [
    "a boundary in script text",
    `<head><script>let example = "</head><body>";</script>${canonical}</head><body></body>`,
  ],
  [
    "a boundary in a comment after the head",
    `<head>${canonical}</head><!-- </head><body> -->${noindex}<body></body>`,
  ],
  [
    "metadata after the closing head token",
    `<head>${canonical}</head>${noindex}<body></body>`,
  ],
  [
    "a quoted greater-than in a body attribute",
    `<head>${canonical}</head><body data-example=">">${noindex}</body>`,
  ],
  [
    "implicit document sections",
    `<title>Example</title>${canonical}<h1>Body</h1>`,
  ],
])("matches full HTML parsing for %s", (_name, html) => {
  expect(metadata(parseHead(html))).toEqual(metadata(fullHead(html)));
});

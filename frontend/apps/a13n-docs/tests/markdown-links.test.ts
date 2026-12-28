import assert from "node:assert/strict";
import { test } from "node:test";
import { absoluteDocLink, rewriteMarkdownLinks } from "../lib/site.ts";

const isPage = (path: string) => path === "/overview";

test("absolute documentation links keep URL suffixes and respect site-root routes", () => {
  for (const href of [
    "/overview",
    "/docs/overview/",
    "https://a13n.dev/docs/overview",
  ]) {
    assert.equal(
      absoluteDocLink(`${href}?q=setup#agent`, isPage),
      "https://a13n.dev/docs/overview/?q=setup#agent",
    );
  }
  for (const href of ["/use-cases/", "/integrations/", "/blog/"]) {
    assert.equal(absoluteDocLink(href, isPage), `https://a13n.dev${href}`);
  }
  assert.equal(
    absoluteDocLink("/reference/service-openapi.json", isPage),
    "https://a13n.dev/docs/reference/service-openapi.json",
  );
  assert.equal(absoluteDocLink("//example.com/", isPage), "//example.com/");
});

test("Markdown link rewriting preserves inline code, fenced code, labels and titles", () => {
  const example = [
    "`[example](/overview)`",
    "",
    "~~~md",
    "[example](/overview)",
    "~~~",
    "",
    "```md",
    "[example](/overview)",
    "```",
  ].join("\n");
  const markdown = `${example}\n\n[See \`label](/overview)\`](</overview> "Title") and [reference].\n\n[reference]: /overview?one=1&two=2#target`;
  const href = "https://a13n.dev/docs/overview/";
  assert.equal(
    rewriteMarkdownLinks(markdown, (link) => absoluteDocLink(link, isPage)),
    `${example}\n\n[See \`label](/overview)\`](<${href}> "Title") and [reference].\n\n[reference]: ${href}?one=1\\&two=2#target`,
  );
});

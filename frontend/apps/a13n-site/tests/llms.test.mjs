import { expect, test } from "vitest";
import { ORIGIN } from "../blog/identity.ts";
import { renderSiteLlms } from "../scripts/llms.mjs";

test("the root LLM index groups canonical site links and appends the documentation index", () => {
  const cases = ["/use-cases/", "/use-cases/managed-agents/"];
  const integrations = ["/integrations/", "/integrations/github/"];
  const docsIntro = "Read English authored guides at `/docs/md/<path>.md`.";
  const docs = `# Doc site\n\n${docsIntro}\n\n## Documentation Guides\n\n- [Documentation page](${ORIGIN}/docs/demo/)\n\n## Optional\n\n- [API reference](${ORIGIN}/docs/a13n-service/api-reference/)\n`;
  const markdown = renderSiteLlms(
    docs,
    [...integrations, ...cases].map((path) => ({ path, title: "Site page" })),
    [{ slug: "one", locale: "en", title: "Blog post" }],
  );
  expect(markdown).toMatch(/^# a13n\n/);
  expect(markdown.split("\n## ", 1)[0]).toContain(docsIntro);
  expect(markdown.split(docsIntro)).toHaveLength(2);
  const sections = markdown
    .split(/^## /m)
    .map((section) => [
      section.split("\n", 1)[0],
      [...section.matchAll(/\]\(https:\/\/a13n\.dev(\/[^)]*)\)/g)].map(
        ([, path]) => path,
      ),
    ]);
  expect(sections).toEqual([
    ["# a13n", ["/", "/docs/llms.txt", "/docs/llms-full.txt"]],
    ["Use Cases", cases],
    ["MCP Integrations", integrations],
    ["Blog", ["/blog/", "/blog/one/"]],
    ["Documentation Guides", ["/docs/demo/"]],
    ["Optional", ["/docs/a13n-service/api-reference/"]],
  ]);
  expect(markdown).not.toContain("# Doc site");
});

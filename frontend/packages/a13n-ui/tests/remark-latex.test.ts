import { expect, it } from "vitest";
import { unified } from "unified";
import remarkParse from "remark-parse";
import { remarkLatex } from "../src/remark-latex";

const parser = unified().use(remarkParse).use(remarkLatex);

it.each([
  [
    String.raw`[app/reference/\[file\]/route.ts](https://example.com)`,
    "link",
    { children: [{ type: "text", value: "app/reference/[file]/route.ts" }] },
  ],
  [
    String.raw`[app/\(group\)/page.tsx](https://example.com)`,
    "link",
    { children: [{ type: "text", value: "app/(group)/page.tsx" }] },
  ],
  [
    "[Read\n  \\[x^2\\]\n][ref]\n\n[ref]: https://example.com",
    "linkReference",
    { children: [{ type: "text", value: "Read\n[x^2]\n" }] },
  ],
  [
    String.raw`![alt \[1\] and \(x\)](https://example.com/image.png)`,
    "image",
    { alt: "alt [1] and (x)" },
  ],
])("preserves CommonMark labels in %s", (source, type, label) => {
  expect(parser.parse(source).children[0]).toMatchObject({
    type: "paragraph",
    children: [{ type, ...label }],
  });
});

it("renders inline LaTeX inside a link", () => {
  const source = String.raw`[Theorem \(x^2\)](https://example.com)`;
  expect(parser.parse(source).children[0]).toMatchObject({
    type: "paragraph",
    children: [
      {
        type: "link",
        url: "https://example.com",
        children: [
          { type: "text", value: "Theorem " },
          { type: "inlineMath", value: "x^2" },
        ],
      },
    ],
  });
});

it.each([
  [String.raw`\[1\]`, "[1]"],
  [String.raw`foo \[bar\]`, "foo [bar]"],
  [String.raw`See \[1\].`, "See [1]."],
  [
    String.raw`app/reference/\[file\]/route.ts`,
    "app/reference/[file]/route.ts",
  ],
  [String.raw`foo\[bar\]baz`, "foo[bar]baz"],
  [String.raw`\[file\]/route.ts`, "[file]/route.ts"],
  [String.raw`app/\(group\)/page.tsx`, "app/(group)/page.tsx"],
  [String.raw`foo\(group\)`, "foo(group)"],
  [String.raw`\(group\)suffix`, "(group)suffix"],
  [String.raw`\(group\).tsx`, "(group).tsx"],
  [String.raw`\(unfinished`, "(unfinished"],
])("leaves %s as literal text", (source, value) => {
  expect(parser.parse(source).children).toMatchObject([
    { type: "paragraph", children: [{ type: "text", value }] },
  ]);
});

it.each([
  [String.raw`代入\(y^2\)。`, "inline", "y^2"],
  [String.raw`Then \(x^2\).`, "inline", "x^2"],
  [String.raw`Interval [0, 1) satisfies \(x^2 < 1\).`, "inline", "x^2 < 1"],
  [
    String.raw`\(\text{**literal**}\)`,
    "inline",
    String.raw`\text{**literal**}`,
  ],
  [String.raw`\[\sum_{i=1}^n i\]`, "display", String.raw`\sum_{i=1}^n i`],
  [String.raw`\[x^2\]` + "  ", "display", "x^2"],
  ["\\[\r\nx_i\r\n\\]", "display", "x_i"],
  ["Result:\n  \\[x^2\\]", "display", "x^2"],
  ["> Result:\n>   \\[x^2\\]", "display", "x^2"],
  ["> \\[\n> x_i\n> \\]", "display", "x_i"],
])("preserves %s as %s LaTeX", (source, mode, value) => {
  const block = parser.parse(source).children[0];
  const paragraph = block.type === "blockquote" ? block.children[0] : block;
  expect(paragraph.type).toBe("paragraph");
  if (paragraph.type !== "paragraph") return;
  const math = paragraph.children.filter((node) => node.type === "inlineMath");
  expect(math).toMatchObject([
    {
      value,
      data: { hProperties: { className: ["language-math", `math-${mode}`] } },
    },
  ]);
  const { start, end } = math[0].position!;
  expect(source.slice(start.offset, end.offset)).toMatch(
    mode === "inline" ? /^\\\([\s\S]*\\\)$/ : /^\\\[[\s\S]*\\\]$/,
  );
});

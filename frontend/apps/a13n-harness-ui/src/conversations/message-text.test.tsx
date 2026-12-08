// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MessageText } from "./message-text";
import { GuestAccessContext } from "../transport/context";
import { renderDiagram } from "a13n-ui/mermaid-render";
import { OpenHostFile } from "./tool-call";
const highlights = vi.hoisted(() => vi.fn());
vi.mock("lowlight", async (importOriginal) => {
  const actual = await importOriginal<typeof import("lowlight")>();
  return {
    ...actual,
    createLowlight: (...args: Parameters<typeof actual.createLowlight>) => {
      const highlighter = actual.createLowlight(...args);
      const highlight = highlighter.highlight;
      highlighter.highlight = (...args) => {
        highlights(...args);
        return highlight(...args);
      };
      return highlighter;
    },
  };
});
vi.mock("a13n-ui/mermaid-render", () => ({ renderDiagram: vi.fn() }));
// Preview HTTP and decoding have their own integration tests; these cases own
// Markdown rendering and workbench navigation independently of native access.
vi.mock("./linked-media-preview", () => ({
  LinkedMediaPreview: ({ path }: { path: string }) => (
    <figure aria-label={`Preview ${path}`} />
  ),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  document.documentElement.classList.remove("dark");
});

it("renders punctuation-ending Chinese bold labels and sentences beside prose", () => {
  const view = render(
    <MessageText
      text={`- **提交状态：**请求处理中时禁用提交按钮；
- **重试策略：**沿用同一订单标识再次提交。

**支付失败后应保留表单内容。**用户可以检查信息后重试。`}
    />,
  );
  expect(
    Array.from(
      view.container.querySelectorAll("strong"),
      (node) => node.textContent,
    ),
  ).toEqual(["提交状态：", "重试策略：", "支付失败后应保留表单内容。"]);
  expect(view.container.textContent).not.toContain("**");
});

it("supports CJK emphasis beside punctuation while retaining English and nested formatting", () => {
  const view = render(
    <MessageText
      text={
        "中文**“重点”**后文，*强调。*继续。\n\n日本語**強調。**続き\n\n한국어**강조(괄호)**뒤\n\n**English.** Text with ***nested emphasis*** and ~~deleted~~."
      }
    />,
  );
  expect(
    Array.from(
      view.container.querySelectorAll("strong"),
      (node) => node.textContent,
    ),
  ).toEqual(["“重点”", "強調。", "강조(괄호)", "English.", "nested emphasis"]);
  expect(view.container.querySelector("em")?.textContent).toBe("强调。");
  expect(
    view.container.querySelector("em strong, strong em")?.textContent,
  ).toBe("nested emphasis");
  expect(view.container.querySelector("del")?.textContent).toBe("deleted");
});

it("leaves escaped CJK emphasis, code, link destinations and formula source intact", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
  const view = render(
    <MessageText
      text={
        String.raw`**重点。**后文。

\*\*转义。\*\*后文` +
        " and `**代码。**后文`\n\n" +
        String.raw`[**链接。**后文](https://example.com/**路径。**后文)

$\text{**公式。**后文}$

~~~text
**代码块。**后文
~~~`
      }
    />,
  );
  expect(
    Array.from(
      view.container.querySelectorAll("strong"),
      (node) => node.textContent,
    ),
  ).toEqual(["重点。", "链接。"]);
  expect(view.container.textContent).toContain("**转义。**后文");
  expect(view.container.querySelector("p code")?.textContent).toBe(
    "**代码。**后文",
  );
  expect(
    screen.getByRole("link", { name: "链接。后文" }).getAttribute("href"),
  ).toBe(encodeURI("https://example.com/**路径。**后文"));
  expect(view.container.querySelector("annotation")?.textContent).toBe(
    String.raw`\text{**公式。**后文}`,
  );
  fireEvent.click(screen.getByRole("button", { name: "Copy code" }));
  await screen.findByText("Copied");
  expect(writeText).toHaveBeenCalledWith("**代码块。**后文\n");
});

it("keeps punctuation and streamed CJK prose outside a bare URL", () => {
  const url = "https://github.com/converge-ai-labs/agent-foundation/pull/1923";
  const prefix = "合并结果：PR #1923（";
  const view = render(<MessageText text={prefix + url} />);
  expect(screen.getByRole("link", { name: url }).getAttribute("href")).toBe(
    url,
  );

  view.rerender(
    <MessageText text={`${prefix}${url}）已于 2026-11-27 合并。`} />,
  );
  const link = screen.getByRole("link", { name: url });
  expect(link.getAttribute("href")).toBe(url);
  expect(link.nextSibling?.textContent).toBe("）已于 2026-11-27 合并。");
});

it("completes streamed CJK bold without swallowing following prose", () => {
  const view = render(<MessageText text="**重点。" />);
  expect(view.container.querySelector("strong")).toBeNull();
  view.rerender(<MessageText text="**重点。**后文。" />);
  expect(view.container.querySelector("strong")?.textContent).toBe("重点。");
  expect(view.container.textContent).toBe("重点。后文。");
});

it("renders inline and display math with accessible source and scrollable display regions", () => {
  const view = render(
    <MessageText
      text={String.raw`Inline $E = mc^2$.

$$
\frac{1}{2} + \sqrt{x}
$$

~~~math
\sum_{i=1}^{n} i
~~~
`}
    />,
  );
  expect(view.container.querySelectorAll(".katex")).toHaveLength(3);
  expect(view.container.querySelectorAll("math")).toHaveLength(3);
  expect(view.container.querySelector("annotation")?.textContent).toBe(
    "E = mc^2",
  );
  expect(screen.getAllByRole("region", { name: "Math formula" })).toHaveLength(
    2,
  );
  for (const region of screen.getAllByRole("region", { name: "Math formula" }))
    expect(region.tabIndex).toBe(0);
});

it("renders backslash-delimited math before Markdown can consume its escapes", () => {
  const view = render(
    <MessageText
      text={String.raw`Inline \(N\), \(a\), and \(b\).

\[
R = N\times a\times b
\]

Same-line display: \[x_1 + x_2\].

> A quote with \(x_i^2\).

- A list with \(\text{a * b} + x_i\).`}
    />,
  );
  expect(view.container.querySelectorAll(".katex")).toHaveLength(7);
  expect(screen.getAllByRole("region", { name: "Math formula" })).toHaveLength(
    2,
  );
  expect(
    Array.from(
      view.container.querySelectorAll("annotation"),
      (node) => node.textContent,
    ),
  ).toEqual([
    "N",
    "a",
    "b",
    "R = N\\times a\\times b",
    "x_1 + x_2",
    "x_i^2",
    "\\text{a * b} + x_i",
  ]);
});

it("leaves backslash examples, escaped delimiters, links and ordinary brackets literal", () => {
  const source =
    "`\\(x\\)`" +
    String.raw` and \\(y\\) and [N] and (a).

[Link](https://example.com/\(x\))

~~~latex
\[
x_i
\]
~~~

    \(indented\)

$\text{literal \(x\)}$`;
  const view = render(<MessageText text={source} />);
  expect(view.container.querySelectorAll(".katex")).toHaveLength(1);
  expect(view.container.textContent).toContain("[N] and (a)");
  expect(screen.getByRole("link", { name: "Link" }).getAttribute("href")).toBe(
    "https://example.com/(x)",
  );
  expect(view.container.querySelector("pre code")?.textContent).toBe(
    "\\[\nx_i\n\\]\n",
  );
});

it("completes streamed backslash math without swallowing later paragraphs", () => {
  const view = render(<MessageText text={String.raw`Before \(\frac{1}`} />);
  expect(view.container.querySelector(".katex")).toBeNull();
  view.rerender(
    <MessageText text={String.raw`Before \(\frac{1}{2}\) after`} />,
  );
  expect(view.container.querySelector("annotation")?.textContent).toBe(
    "\\frac{1}{2}",
  );
  view.rerender(
    <MessageText text={"\\[incomplete\n\nStill readable\n\n\\(x\\)"} />,
  );
  expect(screen.getByText("Still readable")).toBeTruthy();
  expect(view.container.querySelectorAll(".katex")).toHaveLength(1);
});

it("preserves code and diagram source positions after backslash math", async () => {
  vi.mocked(renderDiagram).mockResolvedValue({
    src: "data:image/svg+xml,diagram",
  });
  const source = String.raw`\(x\)

\[
y
\]

~~~mermaid
flowchart LR
A --> B
~~~`;
  render(<MessageText text={source} />);
  await screen.findByAltText("Mermaid diagram");
  expect(renderDiagram).toHaveBeenCalledWith(
    "flowchart LR\nA --> B\n",
    expect.anything(),
  );
});

it("keeps escaped dollars, inline code and ordinary code fences literal", () => {
  const source = "\\$5 and \\$10; `$x$`\n\n```latex\n$E = mc^2$\n```";
  const view = render(<MessageText text={source} />);
  expect(view.container.querySelector(".katex")).toBeNull();
  expect(view.container.textContent).toContain("$5 and $10; $x$");
  expect(view.container.querySelector("pre code")?.textContent).toBe(
    "$E = mc^2$\n",
  );
});

it("recovers from incomplete streamed math and keeps malformed formulas readable", () => {
  const view = render(<MessageText text={"Before $\\frac{1}"} />);
  expect(view.container.textContent).toContain("Before");
  view.rerender(<MessageText text={"Before $\\frac{1}{2}$ after"} />);
  expect(view.container.querySelector(".katex")).not.toBeNull();
  view.rerender(<MessageText text={"$\\frac{$\n\nStill readable"} />);
  expect(view.container.querySelector(".katex-error")?.textContent).toBe(
    "\\frac{",
  );
  expect(screen.getByText("Still readable")).toBeTruthy();
});

it("does not allow math to create links, remote images or trusted HTML", () => {
  const view = render(
    <MessageText
      text={String.raw`$\href{https://example.com}{link}$

$\includegraphics{https://example.com/image.png}$

$\htmlClass{injected}{x}$

<script>alert(1)</script>`}
    />,
  );
  expect(view.container.querySelector("a, img, script, .injected")).toBeNull();
});

it("opens same-instance Host file links in the workbench and leaves external links separate", () => {
  const open = vi.fn();
  render(
    <OpenHostFile value={open}>
      <MessageText
        text={
          "[Open report](/threads/thread-a?native=files&native_path=%2Ftmp%2Freport.md) [Website](https://example.com/?native=files&native_path=%2Ftmp%2Fother.md)"
        }
      />
    </OpenHostFile>,
  );
  const report = screen.getByRole("link", { name: "Open report" });
  expect(report.getAttribute("target")).toBeNull();
  fireEvent.click(report);
  expect(open).toHaveBeenCalledWith("/tmp/report.md", undefined);
  const website = screen.getByRole("link", { name: "Website" });
  expect(website.getAttribute("target")).toBe("_blank");
});

it("routes local file links and images through the existing Host-file controls and previews", () => {
  const open = vi.fn();
  const view = render(
    <OpenHostFile value={open}>
      <MessageText
        text={`[Source](file:///tmp/a%20%E7%95%8C.ts?line=5#l10-L20) [Same-instance line](?native=files&native_path=%2Ftmp%2Fa.ts#L42)

## ![Chart](file://LOCALHOST/C:/reports/chart.png)`}
      />
    </OpenHostFile>,
  );
  const source = screen.getByRole("link", { name: "Source" });
  expect(source.getAttribute("href")).toBe(
    "/?native=files&native_path=%2Ftmp%2Fa%20%E7%95%8C.ts&line=10",
  );
  fireEvent.click(source);
  expect(open).toHaveBeenLastCalledWith("/tmp/a 界.ts", 10);
  const chart = screen.getByRole("link", { name: "Chart" });
  fireEvent.click(chart);
  expect(open).toHaveBeenLastCalledWith("C:\\reports\\chart.png", undefined);
  expect(
    screen.getByRole("figure", { name: "Preview C:\\reports\\chart.png" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("link", { name: "Same-instance line" }));
  expect(open).toHaveBeenLastCalledWith("/tmp/a.ts", 42);
  expect(view.container.querySelector("img")).toBeNull();
});

it("renders stripped and malformed destinations as text without repairing them into Host paths", () => {
  const view = render(
    <MessageText
      text={`[Empty]() [Script](javascript:alert%281%29) [IDE](vscode://editor/tmp/report.md) [Remote](file://other-host/tmp/report.png) [Malformed](file:///tmp/a%ZZ.png) [Bad reference][broken] [Percent](file:///tmp/a%25ZZ.png)

[broken]: file:///tmp/a%.png`}
    />,
  );
  for (const label of [
    "Empty",
    "Script",
    "IDE",
    "Remote",
    "Malformed",
    "Bad reference",
  ])
    expect(screen.getByText(label).tagName).toBe("SPAN");
  expect(screen.getAllByRole("link")).toEqual([
    screen.getByRole("link", { name: "Percent" }),
  ]);
  expect(screen.getAllByRole("figure")).toEqual([
    screen.getByRole("figure", { name: "Preview /tmp/a%ZZ.png" }),
  ]);
  expect(view.container.querySelector('a[href=""]')).toBeNull();
});

it("keeps GFM alignment and wraps wide tables in a keyboard-scrollable region", () => {
  const source = "| Name | Count |\n| :--- | ---: |\n| Ready | 123 |";
  render(<MessageText text={source} />);
  const region = screen.getByRole("region", { name: "Table" });
  expect(region.tabIndex).toBe(0);
  expect(screen.getByRole("cell", { name: "123" }).style.textAlign).toBe(
    "right",
  );
});

it("copies original code including newlines", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText },
  });
  render(<MessageText text={'```ts\nconst value = "test";\n```'} />);
  fireEvent.click(screen.getByRole("button", { name: "Copy code" }));
  await screen.findByText("Copied");
  expect(writeText).toHaveBeenCalledWith('const value = "test";\n');
});

it("waits for a closing fence and does not rerender a complete diagram for later streamed prose", async () => {
  vi.mocked(renderDiagram).mockResolvedValue({
    src: "data:image/svg+xml,diagram",
  });
  const start = "```mermaid\nflowchart LR\nA --> B\n";
  const view = render(<MessageText text={start} />);
  expect(renderDiagram).not.toHaveBeenCalled();
  expect(screen.getByText("Waiting for the complete diagram…")).toBeTruthy();
  view.rerender(<MessageText text={`${start}\`\`\`\n`} />);
  const image = await screen.findByAltText("Mermaid diagram");
  expect(renderDiagram).toHaveBeenCalledTimes(1);
  view.rerender(<MessageText text={`${start}\`\`\`\n\nMore output`} />);
  expect(screen.getByAltText("Mermaid diagram")).toBe(image);
  expect(renderDiagram).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Source" }));
  expect(screen.getByText(/flowchart LR/)).toBeTruthy();
});

it("retains a diagram during theme replacement and ignores stale asynchronous results", async () => {
  let resolve!: (value: { src: string }) => void;
  vi.mocked(renderDiagram)
    .mockResolvedValueOnce({ src: "data:image/svg+xml,light" })
    .mockReturnValueOnce(
      new Promise((done) => {
        resolve = done;
      }),
    );
  render(<MessageText text={"```mermaid\nflowchart LR\nA --> B\n```"} />);
  const image = (await screen.findByAltText(
    "Mermaid diagram",
  )) as HTMLImageElement;
  act(() => document.documentElement.classList.add("dark"));
  await waitFor(() => expect(renderDiagram).toHaveBeenCalledTimes(2));
  expect(image.src).toBe("data:image/svg+xml,light");
  await act(async () => resolve({ src: "data:image/svg+xml,dark" }));
  expect(image.src).toBe("data:image/svg+xml,dark");
});

it("falls back to exact source for invalid diagrams without hiding the rest of the message", async () => {
  vi.mocked(renderDiagram).mockResolvedValue({
    reason: "Mermaid could not render this diagram. Check its syntax.",
  });
  render(
    <MessageText text={"```mermaid\ninvalid syntax\n```\n\nStill readable"} />,
  );
  await screen.findByText(
    "Mermaid could not render this diagram. Check its syntax.",
  );
  expect(screen.getByText("invalid syntax")).toBeTruthy();
  expect(screen.getByText("Still readable")).toBeTruthy();
});

it("highlights declared code without changing its source bytes and leaves unknown languages as text", () => {
  const source = 'const label = "<script>alert(1)</script>";\n';
  const view = render(
    <MessageText text={`\`\`\`typescript\n${source}\`\`\``} />,
  );
  const code = view.container.querySelector("pre code")!;
  expect(code.textContent).toBe(source);
  expect(code.querySelector(".hljs-keyword")).not.toBeNull();
  expect(view.container.querySelector("script")).toBeNull();
  view.rerender(
    <MessageText text={`\`\`\`unknown-language\n${source}\`\`\``} />,
  );
  expect(view.container.querySelector("pre code")?.textContent).toBe(source);
  expect(view.container.querySelector(".hljs-keyword")).toBeNull();
});

it("retains highlighted code and copy state while later prose streams", async () => {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  });
  const prefix = "```typescript\nconst value = 1;\n```\n\n";
  const view = render(<MessageText text={prefix} />);
  const keyword = view.container.querySelector(".hljs-keyword");
  fireEvent.click(screen.getByRole("button", { name: "Copy code" }));
  await screen.findByText("Copied");
  for (let index = 1; index <= 30; index++)
    view.rerender(<MessageText text={prefix + "streaming ".repeat(index)} />);
  expect(highlights).toHaveBeenCalledTimes(1);
  expect(view.container.querySelector(".hljs-keyword")).toBe(keyword);
  expect(screen.getByText("Copied")).toBeTruthy();
  view.rerender(
    <MessageText text={prefix.replace("value = 1", "value = 2")} />,
  );
  expect(highlights).toHaveBeenCalledTimes(2);
  expect(view.container.querySelector("pre code")?.textContent).toBe(
    "const value = 2;\n",
  );
});

it("keeps guest transcript links readable without opening owner pages or Host previews", () => {
  const onLineJump = vi.fn();
  render(
    <GuestAccessContext
      value={{
        title: "Shared",
        grant: {
          share_id: "share-one",
          scope: "thread",
          target_id: "thread-one",
          permission: "view",
          created_at: "2026-10-19",
          expires_at: "2026-10-20",
        },
      }}
    >
      <MessageText
        basePath="/project/index.md"
        onLineJump={onLineJump}
        text="[Relative](docs/) ![Diagram](diagram.png) [Heading](#heading) [Lines](#L10) [Report](/threads/other?native=files&native_path=%2Ftmp%2Freport.png) [Settings](/settings) [Broken](http://[) [Local](file:///tmp/guest.png#L10) ![Image](file:///tmp/guest.png) [IDE](vscode://editor/tmp/guest.png) [External](https://example.com)"
      />
    </GuestAccessContext>,
  );
  expect(screen.getByText("Relative").tagName).toBe("SPAN");
  expect(screen.getByText("Heading").tagName).toBe("SPAN");
  const lines = screen.getByText("Lines");
  expect(lines.tagName).toBe("SPAN");
  fireEvent.click(lines);
  expect(onLineJump).not.toHaveBeenCalled();
  expect(screen.getByText("[Image: Diagram]").tagName).toBe("SPAN");
  expect(screen.getByText("Report").tagName).toBe("SPAN");
  expect(screen.getByText("Settings").tagName).toBe("SPAN");
  expect(screen.getByText("Local").tagName).toBe("SPAN");
  expect(screen.getByText("IDE").tagName).toBe("SPAN");
  expect(screen.getByText("[Image: Image]").tagName).toBe("SPAN");
  expect(document.body.innerHTML).not.toContain("guest.png");
  expect(screen.queryByRole("figure")).toBeNull();
  expect(screen.getAllByRole("link")).toHaveLength(1);
  expect(
    screen.getByRole("link", { name: "External" }).getAttribute("href"),
  ).toBe("https://example.com");
});

it("renders fenced HTML as source until preview is available and selected", async () => {
  const html = "<details><summary>More</summary>Example</details>";
  const text = `\`\`\`html\n${html}\n\`\`\``;
  const view = render(<MessageText text={text} />);
  expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
  view.rerender(<MessageText text={text} previewHtml />);
  expect(
    screen.getByRole("region", { name: "html code" }).textContent,
  ).toContain(html);
  fireEvent.click(screen.getByRole("button", { name: "Preview" }));
  expect(
    (await screen.findByTitle("HTML preview")).getAttribute("srcdoc"),
  ).toContain(html);
});

it("opens relative Markdown and inline media through Host Files, except on modified clicks", () => {
  const open = vi.fn();
  render(
    <OpenHostFile value={open}>
      <MessageText
        basePath="/project/docs/index.md"
        text={
          "[Setup](../development.md#code-quality)\n\n![Diagram](./diagram.png)\n\n[Demo](./demo.mp4)"
        }
      />
    </OpenHostFile>,
  );
  const setup = screen.getByRole("link", { name: "Setup" });
  expect(setup.getAttribute("href")).toBe(
    "/?native=files&native_path=%2Fproject%2Fdevelopment.md#code-quality",
  );
  for (const modifier of ["metaKey", "ctrlKey", "shiftKey", "altKey"]) {
    expect(fireEvent.click(setup, { [modifier]: true })).toBe(true);
  }
  expect(fireEvent.click(setup, { button: 1 })).toBe(true);
  expect(open).not.toHaveBeenCalled();
  expect(fireEvent.click(setup)).toBe(false);
  expect(open).toHaveBeenLastCalledWith(
    "/project/development.md",
    undefined,
    "code-quality",
  );
  expect(
    screen.getByLabelText("Preview /project/docs/diagram.png"),
  ).toBeTruthy();
  expect(screen.getByLabelText("Preview /project/docs/demo.mp4")).toBeTruthy();
  fireEvent.click(screen.getByRole("link", { name: "Diagram" }));
  expect(open).toHaveBeenLastCalledWith("/project/docs/diagram.png", undefined);
});

it("rejects malformed relative inline links and reference definitions before Markdown escapes them", () => {
  render(
    <MessageText
      basePath="/project/index.md"
      text={
        "[bad](bad%.md) [reference][bad-ref] [NUL](a%00.md) [safe](good%25.md)\n\n[bad-ref]: bad%#.md"
      }
    />,
  );
  expect(screen.getAllByRole("link").map((link) => link.textContent)).toEqual([
    "safe",
  ]);
  expect(
    screen.getByRole("link", { name: "safe" }).getAttribute("href"),
  ).toContain("%2Fproject%2Fgood%25.md");
  for (const label of ["bad", "reference", "NUL"])
    expect(screen.getByText(label)).toBeTruthy();
});

it("reserves inline image previews after the relative link limit is reached", () => {
  const links = Array.from({ length: 9 }, (_, i) => `[Doc ${i}](doc-${i}.md)`);
  render(
    <MessageText
      basePath="/project/index.md"
      text={[
        ...links,
        "![Diagram](diagram.png)",
        "[Diagram source](diagram.png)",
      ].join("\n\n")}
    />,
  );
  expect(screen.getByLabelText("Preview /project/doc-7.md")).toBeTruthy();
  expect(screen.queryByLabelText("Preview /project/doc-8.md")).toBeNull();
  expect(screen.getByRole("link", { name: "Doc 8" })).toBeTruthy();
  expect(screen.getAllByLabelText("Preview /project/diagram.png")).toHaveLength(
    1,
  );
  expect(
    screen.getByRole("link", { name: "Diagram" }).getAttribute("href"),
  ).toContain("%2Fproject%2Fdiagram.png");
});

it("trims heading slugs and skips punctuation-only headings", () => {
  const doc = "## ! Hello\n\n## !?\n\n## !?\n\n## ---";
  render(<MessageText text={doc} />);
  expect(
    screen
      .getAllByRole("heading")
      .map((heading) => heading.getAttribute("data-heading-slug")),
  ).toEqual(["hello", null, null, null]);
});

it("matches heading fragments case-insensitively within the current Markdown and opens same-file line ranges", () => {
  const open = vi.fn();
  const doc =
    "## Hello, *世界*!\n\n### Hello, 世界!\n\n[Heading](#HELLO-%E4%B8%96%E7%95%8C-1) [Lines](#l10-L20)";
  const view = render(
    <OpenHostFile value={open}>
      <MessageText text={doc} />
      <MessageText text={doc} basePath="/project/index.md" />
    </OpenHostFile>,
  );
  const headings = screen.getAllByRole("heading");
  expect(
    headings.map((heading) => heading.getAttribute("data-heading-slug")),
  ).toEqual(["hello-世界", "hello-世界-1", "hello-世界", "hello-世界-1"]);
  expect(view.container.querySelector("h2[id], h3[id]")).toBeNull();
  const outside = vi.fn();
  const inside = vi.fn();
  headings[1]!.scrollIntoView = outside;
  headings[3]!.scrollIntoView = inside;
  const link = screen.getAllByRole("link", { name: "Heading" })[1]!;
  expect(link.getAttribute("target")).toBeNull();
  expect(fireEvent.click(link)).toBe(false);
  expect(outside).not.toHaveBeenCalled();
  expect(inside).toHaveBeenCalledWith({ block: "start" });
  expect(open).not.toHaveBeenCalled();
  fireEvent.click(screen.getAllByRole("link", { name: "Lines" })[1]!);
  expect(open).toHaveBeenCalledWith("/project/index.md", 10);
});

it("prefers the viewer's same-document line jump over opening a Host file", () => {
  const open = vi.fn();
  const onLineJump = vi.fn();
  render(
    <OpenHostFile value={open}>
      <MessageText
        text="[Lines](#L10)"
        basePath="/project/index.md"
        onLineJump={onLineJump}
      />
    </OpenHostFile>,
  );
  fireEvent.click(screen.getByRole("link", { name: "Lines" }));
  expect(onLineJump).toHaveBeenCalledExactlyOnceWith(10);
  expect(open).not.toHaveBeenCalled();
});

import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { renderDiagram } from "a13n-ui/mermaid-render";
import { MarkdownContent } from "../../shared/markdown";
import { i18n } from "../../i18n";

vi.mock("a13n-ui/mermaid-render", () => ({ renderDiagram: vi.fn() }));
const source = 'flowchart LR\nA["开始"] --> B["完成"]';
const svg = "data:image/svg+xml,%3Csvg%2F%3E";
afterEach(async () => {
  cleanup();
  vi.resetAllMocks();
  document.documentElement.classList.remove("dark");
  await i18n.changeLanguage("en");
});

it("renders both math syntaxes alongside Chinese Markdown without consuming code or remote images", () => {
  const text = [
    String.raw`**结果：**代入$x^2$得到\(y^2\)。`,
    "$$\n" + String.raw`\frac{1}{2}` + "\n$$",
    String.raw`\[\sum_{i=1}^n i\]`,
    "\\[\nx_i\n\\]",
    String.raw`Use app/reference/\[file\]/route.ts and see \[1\].`,
    "`$literal$` · ![remote image](https://example.com/tracker.png)",
    "<script>window.example = true</script>",
    String.raw`It costs $5 to $10; write \$5 to \$10 for literal prices.`,
  ].join("\n\n");
  const view = render(<MarkdownContent agentReply text={text} />);
  expect(screen.getByText("结果：").tagName).toBe("STRONG");
  const formulas = view.container.querySelectorAll(".katex");
  expect(formulas).toHaveLength(6);
  expect(formulas[4]?.querySelector("annotation")?.textContent).toBe("x_i");
  expect(formulas[5]?.querySelector("annotation")?.textContent).toBe("5 to ");
  expect(view.container.textContent).toContain(
    "Use app/reference/[file]/route.ts and see [1].",
  );
  expect(view.container.textContent).toContain(
    "write $5 to $10 for literal prices.",
  );
  expect(screen.getAllByRole("region", { name: "Math formula" })).toHaveLength(
    3,
  );
  expect(screen.getByText("$literal$").tagName).toBe("CODE");
  expect(screen.getByRole("link", { name: "remote image" })).toBeTruthy();
  expect(view.container.querySelector("img, script")).toBeNull();
  view.rerender(<MarkdownContent text={text} />);
  expect(view.container.querySelector(".katex")).toBeNull();
});

it("translates mounted diagram controls and math regions without re-rendering the diagram", async () => {
  vi.mocked(renderDiagram).mockResolvedValue({ src: svg });
  render(
    <MarkdownContent
      agentReply
      text={`\`\`\`mermaid\n${source}\n\`\`\`\n\n\\[x^2\\]`}
    />,
  );
  const image = await screen.findByRole("img", { name: "Mermaid diagram" });
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(screen.getByRole("img", { name: "Mermaid 图表" })).toBe(image);
  expect(screen.getByRole("button", { name: "源码" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "复制图表源码" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "数学公式" })).toBeTruthy();
  expect(renderDiagram).toHaveBeenCalledTimes(1);
});

it("keeps incomplete streamed fences as code, then shows a copyable diagram once the fence closes", async () => {
  const user = userEvent.setup();
  vi.mocked(renderDiagram).mockResolvedValue({ src: svg });
  const open = `\`\`\`\`mermaid\n${source}`;
  const view = render(<MarkdownContent agentReply text={open + "\n```"} />);
  expect(view.container.querySelector("pre")?.textContent).toBe(
    source + "\n```\n",
  );
  expect(renderDiagram).not.toHaveBeenCalled();
  view.rerender(
    <MarkdownContent agentReply text={open + "\n````\n\nAfter."} />,
  );
  await screen.findByRole("img", { name: "Mermaid diagram" });
  expect(renderDiagram).toHaveBeenCalledWith(source + "\n", false);
  expect(view.container.querySelector("pre")?.hidden).toBe(true);
  await user.click(screen.getByRole("button", { name: "Copy diagram source" }));
  expect(await navigator.clipboard.readText()).toBe(source + "\n");
  await user.click(screen.getByRole("button", { name: "Source" }));
  expect(view.container.querySelector("pre")?.hidden).toBe(false);
  expect(screen.queryByRole("img")).toBeNull();
  expect(screen.getByText("After.")).toBeTruthy();
  document.documentElement.classList.add("dark");
  await waitFor(() =>
    expect(renderDiagram).toHaveBeenLastCalledWith(source + "\n", true),
  );
});

it("renders nested completed fences only in replies and leaves failed diagrams as copyable source", async () => {
  vi.mocked(renderDiagram).mockResolvedValue({
    reason: "This Mermaid diagram type is not recognized.",
  });
  const text = `> ~~~mermaid\n> ${source.replaceAll("\n", "\n> ")}\n> ~~~`;
  const view = render(<MarkdownContent text={text} />);
  expect(renderDiagram).not.toHaveBeenCalled();
  view.rerender(<MarkdownContent agentReply text={text} />);
  await screen.findByText("This Mermaid diagram type is not recognized.");
  expect(view.container.querySelector("blockquote pre")?.textContent).toBe(
    source + "\n",
  );
  expect(
    screen.getByRole("button", { name: "Copy diagram source" }),
  ).toBeTruthy();
  expect(screen.queryByRole("img")).toBeNull();
});

it("offers HTML preview only for settled agent replies and copies the original highlighted source", async () => {
  const user = userEvent.setup();
  const html = '<p class="card">Hello</p>';
  const text = `\`\`\`html\n${html}\n\`\`\``;
  const view = render(<MarkdownContent text={text} />);
  expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
  view.rerender(<MarkdownContent text={text} agentReply previewHtml={false} />);
  expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
  view.rerender(<MarkdownContent text={text} agentReply />);
  expect(view.container.querySelector("pre")?.hidden).toBe(false);
  await user.click(screen.getByRole("button", { name: "Preview" }));
  expect(
    (await screen.findByTitle("HTML preview")).getAttribute("srcdoc"),
  ).toContain(html);
  await user.click(screen.getByRole("button", { name: "Copy code" }));
  expect(await navigator.clipboard.readText()).toBe(html + "\n");
});

it("renders source links, unreadable locators and unresolved markers without exposing tokens", async () => {
  const user = userEvent.setup();
  const marker = "\uE200cite\uE202no-source\uE201";
  const view = render(
    <MarkdownContent
      agentReply
      text={`🙂 Claim[1] ${marker}`}
      citations={[
        {
          anchor: { kind: "marker", start: 7, end: 10 },
          sources: [
            { kind: "web", url: "https://example.com/report", title: "Report" },
          ],
        },
        {
          sources: [
            { kind: "web", url: "javascript:alert(1)", title: "Unsafe" },
          ],
        },
      ]}
    />,
  );
  const mark = screen.getByRole("link", { name: "Source 1: Report" });
  expect(mark.getAttribute("href")).toBe("https://example.com/report");
  expect(mark.getAttribute("rel")).toBe("noopener noreferrer");
  expect(mark.getAttribute("target")).toBe("_blank");
  expect(screen.getByLabelText("Source unavailable")).toBeTruthy();
  expect(view.container.textContent).not.toContain(marker);
  await user.click(screen.getByText("Sources (2)"));
  expect(screen.getByRole("link", { name: "Report" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Unsafe" })).toBeNull();
  expect(screen.getByText("Unsafe")).toBeTruthy();
});

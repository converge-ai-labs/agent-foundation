// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { expectWarning } from "../../tests/expected-warnings";
import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { MessageText } from "./message-text";
import { MemoryRouter, useLocation } from "react-router";
import {
  GuestAccessContext,
  GuestThreadIdsContext,
} from "../transport/context";
import { renderDiagram } from "a13n-ui/mermaid-render";
import { OpenHostFile } from "./tool-call";
import { OpenHostChanges } from "../native/workspace-links";

function leavesNavigationToBrowser(link: HTMLElement, init: MouseEventInit) {
  const click = createEvent.click(link, init);
  let handledByApp: boolean | undefined;
  function observeAfterReact(event: MouseEvent) {
    if (event !== click) return;
    handledByApp = event.defaultPrevented;
    event.preventDefault();
  }
  // Let the React handler run before canceling the part jsdom cannot perform.
  window.addEventListener("click", observeAfterReact);
  try {
    fireEvent(link, click);
    return !(handledByApp ?? click.defaultPrevented);
  } finally {
    window.removeEventListener("click", observeAfterReact);
  }
}

const parses = vi.hoisted(() => vi.fn());
vi.mock("react-markdown", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-markdown")>();
  return {
    ...actual,
    default: (props: Parameters<typeof actual.default>[0]) => {
      parses();
      return actual.default(props);
    },
  };
});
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
  vi.unstubAllGlobals();
  document.documentElement.classList.remove("dark");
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

it("renders escaped path labels as single links without KaTeX", () => {
  const open = vi.fn();
  const view = render(
    <OpenHostFile value={open}>
      <MessageText
        text={String.raw`[app/reference/\[file\]/route.ts](file:///repo/app/reference/%5Bfile%5D/route.ts)

[app/reference/\[file\]/route.ts](https://example.com) and [app/\(group\)/page.tsx](https://example.com)`}
      />
    </OpenHostFile>,
  );
  const links = screen.getAllByRole("link");
  expect(links.map((link) => link.textContent)).toEqual([
    "app/reference/[file]/route.ts",
    "app/reference/[file]/route.ts",
    "app/(group)/page.tsx",
  ]);
  fireEvent.click(links[0]);
  expect(open).toHaveBeenCalledWith(
    "/repo/app/reference/[file]/route.ts",
    undefined,
  );
  expect(view.container.querySelector(".katex")).toBeNull();
});

it("keeps inline LaTeX inside a single clickable link", () => {
  const view = render(
    <MessageText text={String.raw`[Theorem \(x^2\)](https://example.com)`} />,
  );
  const link = screen.getByRole("link", { name: /^Theorem/ });
  expect(link.getAttribute("href")).toBe("https://example.com");
  expect(link.querySelector(".katex annotation")?.textContent).toBe("x^2");
  expect(view.container.querySelector(".katex-display")).toBeNull();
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
  expectWarning(
    /^LaTeX-incompatible input.*HTML extension is disabled on strict mode \[htmlExtension\]$/,
  );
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
          "[Open report](?native=files&native_path=%2Ftmp%2Freport.md) [Website](https://example.com/?native=files&native_path=%2Ftmp%2Fother.md)"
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

it("opens same-workbench Changes and selected diffs only on unmodified clicks", () => {
  const open = vi.fn();
  render(
    <MemoryRouter initialEntries={["/threads/thread-a"]}>
      <OpenHostChanges value={open}>
        <MessageText
          text={
            "[Changes](/threads/thread-a?native=changes&native_path=%2Ftmp%2Frepo) [Diff](?native=changes&native_path=%2Ftmp%2Frepo&diff_path=reviewed.txt&comparison=staged)"
          }
        />
      </OpenHostChanges>
    </MemoryRouter>,
  );
  const changes = screen.getByRole("link", { name: "Changes" });
  for (const modifier of ["metaKey", "ctrlKey", "shiftKey", "altKey"]) {
    expect(leavesNavigationToBrowser(changes, { [modifier]: true })).toBe(true);
  }
  expect(leavesNavigationToBrowser(changes, { button: 1 })).toBe(true);
  expect(open).not.toHaveBeenCalled();
  expect(fireEvent.click(changes)).toBe(false);
  expect(open).toHaveBeenLastCalledWith({ path: "/tmp/repo" });
  expect(fireEvent.click(screen.getByRole("link", { name: "Diff" }))).toBe(
    false,
  );
  expect(open).toHaveBeenLastCalledWith({
    path: "/tmp/repo",
    diffPath: "reviewed.txt",
    comparison: "staged",
  });
});

it("navigates owner Markdown links in the Router and keeps external links separate", () => {
  const open = vi.fn();
  function CurrentRoute() {
    const { pathname, search } = useLocation();
    return <output aria-label="Active route">{pathname + search}</output>;
  }
  render(
    <MemoryRouter initialEntries={["/threads/thread-a"]}>
      <OpenHostChanges value={open}>
        <MessageText
          text={[
            "[Thread](/threads/thread-b) [Settings](/settings/appearance)",
            "[Changes](/threads/thread-c?native=changes&native_path=%2Ftmp%2Frepo)",
            "[API](/api/status) [Outside](https://example.com/settings)",
          ].join("\n\n")}
        />
      </OpenHostChanges>
      <CurrentRoute />
    </MemoryRouter>,
  );
  const route = screen.getByLabelText("Active route");
  const thread = screen.getByRole("link", { name: "Thread" });
  expect(leavesNavigationToBrowser(thread, { ctrlKey: true })).toBe(true);
  expect(route.textContent).toBe("/threads/thread-a");
  fireEvent.click(thread);
  expect(route.textContent).toBe("/threads/thread-b");
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  expect(route.textContent).toBe("/settings/appearance");
  fireEvent.click(screen.getByRole("link", { name: "Changes" }));
  expect(route.textContent).toBe(
    "/threads/thread-c?native=changes&native_path=%2Ftmp%2Frepo",
  );
  expect(open).not.toHaveBeenCalled();
  for (const name of ["API", "Outside"]) {
    const link = screen.getByRole("link", { name });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  }
});

it("preserves a new-chat project's local file URLs and navigates to a different project", () => {
  const open = vi.fn();
  function CurrentProject() {
    return (
      <output aria-label="Active project">
        {new URLSearchParams(useLocation().search).get("project")}
      </output>
    );
  }
  render(
    <MemoryRouter initialEntries={["/new?project=one"]}>
      <OpenHostChanges value={open}>
        <MessageText text="[Local report](file:///repo/report.md) [Other changes](/new?project=two&native=changes&native_path=%2Frepo)" />
      </OpenHostChanges>
      <CurrentProject />
    </MemoryRouter>,
  );
  expect(
    screen.getByRole("link", { name: "Local report" }).getAttribute("href"),
  ).toBe("/new?native=files&native_path=%2Frepo%2Freport.md&project=one");
  fireEvent.click(screen.getByRole("link", { name: "Other changes" }));
  expect(screen.getByLabelText("Active project").textContent).toBe("two");
  expect(open).not.toHaveBeenCalled();
});

it.each(["/apps/test-app/page", "/threads/thread-a/"])(
  "opens relative file links inside the existing %s workspace",
  (pathname) => {
    const open = vi.fn();
    render(
      <MemoryRouter initialEntries={[pathname]}>
        <OpenHostFile value={open}>
          <MessageText
            text="[Sibling](sibling.md)"
            basePath="/repo/report.md"
          />
        </OpenHostFile>
      </MemoryRouter>,
    );
    const sibling = screen.getByRole("link", { name: "Sibling" });
    expect(sibling.getAttribute("href")).toBe(
      `${pathname}?native=files&native_path=%2Frepo%2Fsibling.md`,
    );
    fireEvent.click(sibling);
    expect(open).toHaveBeenCalledExactlyOnceWith("/repo/sibling.md", undefined);
  },
);

it("renders a same-window owner anchor when no Router is present", () => {
  render(
    <MessageText text="[Inbox](/inbox) [File](/threads/thread-a?native=files&native_path=%2Ftmp%2Freport.md)" />,
  );
  for (const name of ["Inbox", "File"])
    expect(
      screen.getByRole("link", { name }).getAttribute("target"),
    ).toBeNull();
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
  parses.mockClear();
  view.rerender(<MessageText text={text} previewHtml onLineJump={() => {}} />);
  expect(parses).not.toHaveBeenCalled();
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
    expect(leavesNavigationToBrowser(setup, { [modifier]: true })).toBe(true);
  }
  expect(leavesNavigationToBrowser(setup, { button: 1 })).toBe(true);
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

it("navigates only to known shared Threads and scrolls to headings within the same message", () => {
  const scroll = vi.fn();
  const locationBefore = window.location.href;
  const ownerFile = vi.fn();
  function CurrentRoute() {
    return <output aria-label="Active route">{useLocation().pathname}</output>;
  }
  render(
    <MemoryRouter
      basename="/share/share-one"
      initialEntries={["/share/share-one/threads/thread-one"]}
    >
      <GuestAccessContext
        value={{
          title: null,
          grant: {
            share_id: "share-one",
            target_id: "thread-one",
            scope: "thread",
            permission: "view",
            created_at: "2026-10-19",
            expires_at: "2026-10-20",
          },
        }}
      >
        <GuestThreadIdsContext value={new Set(["thread-one", "thread-two"])}>
          <OpenHostFile value={ownerFile}>
            <MessageText
              text={[
                "[Other Thread](/threads/thread%2Dtwo) [First Thread](/share/share-one/threads/thread-one)",
                "[Other share](/share/share-other/threads/thread-one) [Unknown Thread](/threads/unknown)",
                "[Changes](/threads/thread-one?native=changes&native_path=%2Ftmp%2Frepo) [Fragment](/threads/thread-one#part)",
                "[Bad segment](/threads/thread%2Fone) [Bad escape](/threads/thread%XXone) [Owner](/settings)",
                "[Local file](file:///tmp/report.md) [Heading](#some-findings) [Line](#L10) [Absent](#missing)",
                "## Some findings\n\n## L10",
                "[Outside](https://example.com/review)",
              ].join("\n\n")}
            />
          </OpenHostFile>
        </GuestThreadIdsContext>
      </GuestAccessContext>
      <CurrentRoute />
    </MemoryRouter>,
  );
  Object.defineProperty(
    screen.getByRole("heading", { name: "Some findings" }),
    "scrollIntoView",
    { value: scroll },
  );
  fireEvent.click(screen.getByRole("link", { name: "Heading" }));
  expect(scroll).toHaveBeenCalledWith({ block: "start" });
  expect(window.location.href).toBe(locationBefore);
  expect(screen.getByLabelText("Active route").textContent).toBe(
    "/threads/thread-one",
  );
  const other = screen.getByRole("link", { name: "Other Thread" });
  expect(other.getAttribute("href")).toBe(
    "/share/share-one/threads/thread-two",
  );
  fireEvent.click(other);
  expect(screen.getByLabelText("Active route").textContent).toBe(
    "/threads/thread-two",
  );
  fireEvent.click(screen.getByRole("link", { name: "First Thread" }));
  expect(screen.getByLabelText("Active route").textContent).toBe(
    "/threads/thread-one",
  );
  for (const blocked of [
    "Other share",
    "Unknown Thread",
    "Changes",
    "Fragment",
    "Bad segment",
    "Bad escape",
    "Owner",
    "Local file",
    "Line",
    "Absent",
  ])
    expect(screen.getByText(blocked).tagName).toBe("SPAN");
  expect(ownerFile).not.toHaveBeenCalled();
  expect(
    screen.getByRole("link", { name: "Outside" }).getAttribute("href"),
  ).toBe("https://example.com/review");
});

it("keeps external citation links and leaves same-origin citations non-navigable for guests", () => {
  render(
    <GuestAccessContext
      value={{
        title: "Shared",
        grant: {
          share_id: "share-one",
          target_id: "thread-one",
          scope: "thread",
          permission: "view",
          created_at: "2026-10-19",
          expires_at: "2026-10-20",
        },
      }}
    >
      <GuestThreadIdsContext value={new Set(["thread-one"])}>
        <MessageText
          text="Details in the notes."
          citations={[
            {
              sources: [
                {
                  kind: "web",
                  title: "External citation",
                  url: "https://example.com/notes",
                },
                {
                  kind: "web",
                  title: "Local citation",
                  url: `${window.location.origin}/threads/thread-one`,
                },
              ],
            },
          ]}
        />
      </GuestThreadIdsContext>
    </GuestAccessContext>,
  );
  fireEvent.click(screen.getByText("Sources (2)"));
  expect(
    screen
      .getByRole("link", { name: "External citation" })
      .getAttribute("href"),
  ).toBe("https://example.com/notes");
  expect(screen.getByText("Local citation").tagName).toBe("SPAN");
});

it("keeps streaming when a new chunk lands in the same batch as a scheduled render", () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  try {
    const prefix = "x".repeat(4096) + "\n\n";
    const reply = (text: string) => (
      <MessageText streaming text={prefix + text} />
    );
    const view = render(reply("one"));
    view.rerender(reply("one two"));
    act(() => {
      vi.advanceTimersByTime(200);
      view.rerender(reply("one two three"));
    });
    expect(screen.getByText("one two")).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(screen.getByText("one two three")).toBeTruthy();
  } finally {
    vi.useRealTimers();
  }
});

it("coalesces large rich replies, flushes on settle and highlights only settled code", async () => {
  vi.useFakeTimers({
    toFake: [
      "setTimeout",
      "clearTimeout",
      "requestAnimationFrame",
      "cancelAnimationFrame",
    ],
  });
  try {
    const prefix = "x".repeat(4096) + "\n\n```js\nconst a = 1;\n```\n\n";
    const view = render(<MessageText streaming text={prefix + "one"} />);
    view.rerender(<MessageText streaming text={prefix + "one two"} />);
    view.rerender(<MessageText streaming text={prefix + "one two three"} />);
    expect(view.container.textContent).toContain("one");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(view.container.textContent).toContain("three");
    expect(highlights).not.toHaveBeenCalled();
    view.rerender(
      <MessageText streaming text={prefix + "one two three pending"} />,
    );
    view.rerender(<MessageText text={prefix + "final"} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(600);
    });
    expect(view.container.textContent).toContain("final");
    expect(highlights).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

it("upgrades nearby blocks one per frame without replacing selected or unmounted text", () => {
  let notify!: (entries: Partial<IntersectionObserverEntry>[]) => void;
  const observe = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: typeof notify) {
        notify = callback;
      }
      observe = observe;
      unobserve = vi.fn();
      disconnect = vi.fn();
    },
  );
  vi.useFakeTimers({
    toFake: ["requestAnimationFrame", "cancelAnimationFrame"],
  });
  try {
    const text = [1, 2, 3]
      .map((n) => "```js\nconst n = " + n + ";\n```")
      .join("\n\n");
    const view = render(<MessageText text={text} />);
    const blocks = [...view.container.querySelectorAll("pre code")];
    expect(observe).toHaveBeenCalledTimes(3);
    const selection = document.getSelection()!;
    selection.selectAllChildren(blocks[0]);
    const intersect = (target: Element) => ({ target, isIntersecting: true });
    notify(blocks.map(intersect));
    act(() => {
      vi.advanceTimersToNextFrame();
    });
    expect(highlights).not.toHaveBeenCalled();
    expect(selection.toString()).toContain("const n = 1;");
    act(() => {
      vi.advanceTimersToNextFrame();
    });
    expect(highlights).toHaveBeenCalledOnce();
    notify([{ target: blocks[2], isIntersecting: false }]);
    selection.removeAllRanges();
    document.dispatchEvent(new Event("selectionchange"));
    act(() => {
      vi.advanceTimersToNextFrame();
    });
    expect(highlights).toHaveBeenCalledTimes(2);
    notify([intersect(blocks[2])]);
    view.unmount();
    act(() => {
      vi.advanceTimersToNextFrame();
    });
    expect(highlights).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

it("shows diagram kind kicker and floating toolbar on rendered Mermaid diagrams", async () => {
  vi.mocked(renderDiagram).mockResolvedValue({
    src: "data:image/svg+xml,diagram",
    width: 1800,
    height: 360,
  });
  const view = render(
    <MessageText text={"```mermaid\nsequenceDiagram\nA->>B: ping\n```"} />,
  );
  const image = (await screen.findByAltText(
    "Mermaid diagram",
  )) as HTMLImageElement;
  expect(view.container.textContent).toContain("Sequence");
  expect(image.style.minWidth).toBe("900px");
  expect(screen.getByRole("button", { name: "Source" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Expand" })).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Copy diagram source" }),
  ).toBeTruthy();
});

it("hides default text labels on plain fenced blocks while preserving explicit language kickers", () => {
  const view = render(
    <MessageText
      text={[
        "```\nplain snippet\n```",
        "```text\nalso plain\n```",
        "```typescript\nconst ok = true;\n```",
      ].join("\n\n")}
    />,
  );
  expect(view.container.textContent).not.toContain("text");
  expect(view.container.textContent).toContain("typescript");
  expect(screen.getAllByRole("button", { name: "Copy code" })).toHaveLength(3);
});

it("balances prose-heavy Markdown tables and adds slash wrap points inside table code", () => {
  const proseTable = [
    "| Layer | Source file | Status | Responsibility |",
    "| :--- | :--- | :--- | :--- |",
    "| Gateway | `packages/a13n-harness/src/webui/routes.py:42-98` | Active | Validates session tokens, routes SSE streams, and normalizes reconnect cursors |",
  ].join("\n");
  const compactTable = [
    "| Scenario | Expected behavior | Result |",
    "| :--- | :--- | :--- |",
    "| Double click | One order created | Passed |",
  ].join("\n");

  const view = render(
    <MessageText text={`${proseTable}\n\n${compactTable}`} />,
  );
  const tables = view.container.querySelectorAll("table");
  expect(tables).toHaveLength(2);
  expect(tables[0].querySelectorAll("colgroup col")).toHaveLength(4);
  expect(tables[1].querySelector("colgroup")).toBeNull();

  const pathCode = tables[0].querySelector("td code")!;
  expect(pathCode.textContent).toBe(
    "packages/a13n-harness/src/webui/routes.py:42-98",
  );
  expect(pathCode.querySelectorAll("wbr").length).toBe(4);
});

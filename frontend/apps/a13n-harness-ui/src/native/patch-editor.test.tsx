// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import { ComposerDrafts } from "../conversations/composer";
import { ThreadDraft } from "../conversations/draft";
import { attachmentSelections } from "../conversations/inline-attachments";
import { createRef } from "react";
import { PatchEditor, type PatchEditorHandle } from "./patch-editor";
import { layoutPatch, parsePatch } from "./patch";

const text =
  "diff --git a/file b/file\n--- a/file\n+++ b/file\n@@ -40 +50 @@\n-old\n+new\n";
const label = "Git patch with old and new file line numbers";
const revision = "reviewed";
const threadId = "thread-one";
const attachment = { attachment_id: "attachment-patch" };

function fixture(comparison: Schema<"GitDiff">["comparison"] = "staged") {
  const value: Schema<"GitDiff"> = {
    repository: {
      root: "/fixture",
      git_dir: "/fixture/.git",
      common_dir: "/fixture/.git",
      head_oid: "head",
      branch: "main",
    },
    path: "file",
    comparison,
    base_ref: comparison === "branch" ? "origin/main" : null,
    revision,
    index_revision: "index",
    presentation: "text",
    text,
  };
  const post = vi.fn(async () => ({ data: { attachment } }));
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const draft = new ThreadDraft();
  draft.draftId = "draft-one";
  const synchronized = vi.spyOn(draft, "synchronized", "get");
  synchronized.mockReturnValue(true);
  const drafts = new Map([[threadId, draft]]);
  const transport = { client: { POST: post } } as unknown as Transport;
  const scrollRoot = createRef<HTMLDivElement>();
  const tree = (
    overrides: Partial<React.ComponentProps<typeof PatchEditor>> = {},
  ) => {
    const shown = overrides.value ?? value;
    const patch = parsePatch(shown.text ?? "");
    return (
      <QueryClientProvider client={queries}>
        <TransportContext value={transport}>
          <ComposerDrafts value={drafts}>
            <div ref={scrollRoot} data-testid="scroll-root">
              <PatchEditor
                value={shown}
                threadId={threadId}
                disabled={false}
                patch={patch}
                layouts={layoutPatch(patch)}
                mode="unified"
                lineHeight={20}
                scrollRoot={scrollRoot}
                {...overrides}
              />
            </div>
          </ComposerDrafts>
        </TransportContext>
      </QueryClientProvider>
    );
  };
  return { value, post, queries, draft, synchronized, tree };
}

function select(
  from: string,
  to: string,
  endOffset: number,
  reverse = false,
  startOffset = 0,
) {
  const a = screen.getByText(from, { exact: true }).firstChild!;
  const b = screen.getByText(to, { exact: true }).firstChild!;
  act(() => {
    const selection = document.getSelection()!;
    if (reverse) selection.setBaseAndExtent(b, endOffset, a, startOffset);
    else selection.setBaseAndExtent(a, startOffset, b, endOffset);
    fireEvent(document, new Event("selectionchange"));
  });
}

afterEach(() => {
  document.getSelection()?.removeAllRanges();
  cleanup();
  vi.restoreAllMocks();
});

it.each(["staged", "branch"] as const)(
  "captures exact raw %s lines after hiding the preamble and resets on revision change",
  async (comparison) => {
    const { value, post, draft, queries, tree } = fixture(comparison);
    const view = render(tree());
    const reader = screen.getByRole("region", { name: label });
    expect(reader.textContent).not.toMatch(
      /diff --git|--- a\/file|\+\+\+ b\/file/,
    );
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
    select("old", "new", 3, true);
    const action = await screen.findByRole("button", { name: "Add to chat" });
    expect(fireEvent.mouseDown(action)).toBe(false);
    fireEvent.click(action);
    expect(await screen.findByText("Added to chat.")).toBeTruthy();
    expect(post).toHaveBeenCalledExactlyOnceWith(
      "/api/threads/{thread_id}/host-git-captures",
      {
        params: { path: { thread_id: threadId } },
        body: {
          repository_path: "/fixture",
          path: "file",
          comparison,
          expected_revision: revision,
          start_line: 5,
          end_line: 6,
        },
      },
    );
    expect(attachmentSelections(draft.doc)).toHaveLength(1);
    expect(
      queries.getQueryData([
        "thread",
        threadId,
        "attachment",
        attachment.attachment_id,
      ]),
    ).toBe(attachment);
    view.rerender(tree({ value: { ...value, revision: "replacement" } }));
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
    expect(screen.queryByText("Added to chat.")).toBeNull();
  },
);

it("excludes the next line when the browser range ends at its start", async () => {
  const { post, tree } = fixture();
  render(tree());
  select("old", "new", 0);
  fireEvent.click(await screen.findByRole("button", { name: "Add to chat" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        body: expect.objectContaining({ start_line: 5, end_line: 5 }),
      }),
    ),
  );
});

it("shows draft errors beside the action and resets feedback for a changed text selection", async () => {
  const { synchronized, post, tree } = fixture();
  synchronized.mockReturnValue(false);
  const openLine = vi.fn();
  render(tree({ openLine }));
  select("new", "new", 3);
  fireEvent.click(
    await screen.findByRole("button", { name: "Open selected line" }),
  );
  expect(openLine).toHaveBeenCalledWith(50);
  fireEvent.click(screen.getByRole("button", { name: "Add to chat" }));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Reconnect the chat's shared input before capturing context.",
  );
  expect(post).not.toHaveBeenCalled();
  select("new", "new", 3, false, 1);
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
});

it("extends keyboard selection in the gutter, tabs into the action and restores focus on Escape", async () => {
  const { post, tree } = fixture();
  const user = userEvent.setup();
  render(
    <>
      {tree()}
      <button>Composer</button>
    </>,
  );
  const old = screen.getByRole("button", { name: "Old line 40" });
  const newer = screen.getByRole("button", { name: "New line 50" });
  await user.tab();
  expect(document.activeElement).toBe(old);
  await user.keyboard("{Enter}{Shift>}{ArrowDown}{/Shift}");
  expect(document.activeElement).toBe(newer);
  expect(old.getAttribute("aria-pressed")).toBe("true");
  await user.tab();
  const action = screen.getByRole("button", { name: "Add to chat" });
  expect(document.activeElement).toBe(action);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
  expect(document.activeElement).toBe(newer);
  expect(post).not.toHaveBeenCalled();
  await user.keyboard("{Enter}");
  await user.tab();
  await user.tab();
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Composer" }),
  );
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
});

it.each(["no chat", "Bot", "nonstandard line separators"])(
  "opens worktree lines but does not offer capture for %s",
  async (scenario) => {
    const { value, post, tree } = fixture();
    const openLine = vi.fn();
    const unsupported = scenario === "nonstandard line separators";
    render(
      tree({
        openLine,
        threadId: unsupported
          ? threadId
          : scenario === "Bot"
            ? "thread_bot"
            : undefined,
        value: unsupported
          ? { ...value, text: text.replace("+new", "+new\rtext") }
          : value,
      }),
    );
    fireEvent.click(screen.getByRole("button", { name: "New line 50" }));
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Open selected line" }));
    expect(openLine).toHaveBeenCalledExactlyOnceWith(50);
    fireEvent.click(screen.getByRole("button", { name: "Old line 40" }));
    expect(
      screen.queryByRole("button", { name: "Open selected line" }),
    ).toBeNull();
    expect(post).not.toHaveBeenCalled();
  },
);

it("keeps Split captures on one side, discloses paired raw lines, and copies source without the gutter", async () => {
  const { value, tree, post } = fixture("unstaged");
  const openLine = vi.fn();
  render(
    tree({
      mode: "split",
      openLine,
      value: {
        ...value,
        text: `@@ -1,3 +1,3 @@ function
 first
-const n = 1;
+const n = 2;
 last
`,
      },
    }),
  );
  const before = within(screen.getByRole("group", { name: "Before" }));
  const after = within(screen.getByRole("group", { name: "After" }));
  fireEvent.click(before.getByRole("button", { name: "Old line 2" }));
  expect(
    screen.queryByRole("button", { name: "Open selected line" }),
  ).toBeNull();
  fireEvent.click(after.getByRole("button", { name: "New line 1" }));
  fireEvent.click(after.getByRole("button", { name: "New line 3" }), {
    shiftKey: true,
  });
  expect(screen.getByText("Includes paired patch lines")).toBeTruthy();
  const copy = vi.fn();
  fireEvent.copy(after.getByRole("button", { name: "New line 3" }), {
    clipboardData: { setData: copy },
  });
  expect(copy).toHaveBeenCalledExactlyOnceWith(
    "text/plain",
    `first
const n = 2;
last`,
  );
  fireEvent.click(screen.getByRole("button", { name: "Open selected line" }));
  expect(openLine).toHaveBeenCalledExactlyOnceWith(1);
  fireEvent.click(screen.getByRole("button", { name: "Add to chat" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        body: expect.objectContaining({ start_line: 2, end_line: 5 }),
      }),
    ),
  );
});

it.each([
  { top: 0, bottom: 400, expected: "36px" },
  { top: 50, bottom: 400, expected: "144px" },
  { top: 50, bottom: 160, expected: "hidden" },
])(
  "positions a gutter range action outside the selected rows with bounds $top–$bottom",
  ({ top, bottom, expected }) => {
    const { value, tree } = fixture("unstaged");
    const rect = vi
      .spyOn(HTMLElement.prototype, "getBoundingClientRect")
      .mockImplementation(function (this: HTMLElement) {
        if (this.dataset.testid === "scroll-root" || this.dataset.patchColumn)
          return new DOMRect(0, 0, 800, 400);
        if (this.dataset.mode) return new DOMRect(0, 60, 800, 100);
        if (this.className.includes("diffSelectionTooltip"))
          return new DOMRect(0, 0, 220, 40);
        return new DOMRect();
      });
    const { container } = render(
      tree({
        value: {
          ...value,
          text: "@@ -4,3 +5,3 @@ context\n line one\n line two\n line three\n",
        },
        mode: "split",
        getTooltipBounds: () => ({ top, bottom, left: 0, right: 800 }),
      }),
    );
    const after = within(screen.getByRole("group", { name: "After" }));
    expect(
      within(screen.getByRole("group", { name: "Before" })).getByText(
        "@@ -4,3 @@",
      ),
    ).toBeTruthy();
    expect(after.getByText("@@ +5,3 @@").textContent).toBe(
      "@@ +5,3 @@ context",
    );
    fireEvent.click(after.getByRole("button", { name: "New line 5" }));
    fireEvent.click(after.getByRole("button", { name: "New line 7" }), {
      shiftKey: true,
    });
    const tooltip = container.querySelector<HTMLElement>(
      "[class*=diffSelectionTooltip]",
    )!;
    expect(
      expected === "hidden" ? tooltip.style.visibility : tooltip.style.top,
    ).toBe(expected);
    rect.mockRestore();
  },
);

it("keeps native selection endpoints and model-based copy beyond the display window", async () => {
  const { tree, value } = fixture();
  const text = `@@ -0,0 +1,300 @@\n${Array.from({ length: 300 }, (_, i) => `+line ${i + 1}\n`).join("")}`;
  render(tree({ value: { ...value, text } }));
  const root = screen.getByTestId("scroll-root");
  const reader = screen.getByRole("region", { name: label });
  const body = reader.querySelector("[data-mode]")!;
  vi.spyOn(root, "clientHeight", "get").mockReturnValue(400);
  vi.spyOn(body, "getBoundingClientRect").mockImplementation(
    () => new DOMRect(0, -root.scrollTop, 800, 6_020),
  );
  const first = screen.getByText("line 1", { exact: true });
  const last = screen.getByText("line 2", { exact: true });
  select("line 1", "line 2", 6);
  await screen.findByRole("button", { name: "Add to chat" });
  root.scrollTop = 2_400;
  fireEvent.scroll(root);
  expect(await screen.findByText("line 130", { exact: true })).toBeTruthy();
  expect(first.isConnected && last.isConnected).toBe(true);
  expect(screen.queryByText("line 3", { exact: true })).toBeNull();
  select("line 1", "line 130", 8);
  const copy = vi.fn();
  fireEvent.copy(reader, { clipboardData: { setData: copy } });
  expect(copy).toHaveBeenCalledWith(
    "text/plain",
    Array.from({ length: 130 }, (_, i) => `line ${i + 1}`).join("\n"),
  );
});

it("finds logical rows outside the viewport and restores focus when closed", async () => {
  const { tree, value } = fixture();
  const multi = `@@ -0,0 +1,300 @@\n${"+filler\n".repeat(299)}+needle\n`;
  render(tree({ value: { ...value, text: multi } }));
  const root = screen.getByTestId("scroll-root");
  const reader = screen.getByRole("region", { name: label });
  vi.spyOn(
    reader.querySelector("[data-mode]")!,
    "getBoundingClientRect",
  ).mockImplementation(() => new DOMRect(0, -root.scrollTop, 800, 6_020));
  reader.focus();
  fireEvent.keyDown(reader, { key: "f", ctrlKey: true });
  const input = screen.getByRole("textbox", { name: "Find in patch" });
  expect(document.activeElement).toBe(input);
  expect(screen.queryByText("needle")).toBeNull();
  fireEvent.change(input, { target: { value: "needle" } });
  expect(root.scrollTop).toBeGreaterThan(5_000);
  // jsdom does not dispatch scroll after a programmatic scrollTop change.
  fireEvent.scroll(root);
  expect(await screen.findByText("needle", { exact: true })).toBeTruthy();
  expect(screen.getByRole("status").textContent).toBe("1 / 1");
  fireEvent.keyDown(input, { key: "Escape" });
  expect(document.activeElement).toBe(reader);
});

it("preserves the reading edge when the patch rows start below metadata", () => {
  const { tree } = fixture();
  const handle = createRef<PatchEditorHandle>();
  const { rerender } = render(tree({ ref: handle }));
  const root = screen.getByTestId("scroll-root");
  const mockBody = () =>
    vi
      .spyOn(
        screen
          .getByRole("region", { name: label })
          .querySelector("[data-mode]")!,
        "getBoundingClientRect",
      )
      .mockImplementation(() => new DOMRect(0, 84 - root.scrollTop, 800, 100));
  mockBody();
  const anchor = handle.current!.readAnchor(40)!;
  expect(anchor.offset).toBe(-44);
  rerender(tree({ ref: handle, mode: "split" }));
  mockBody();
  handle.current!.restoreAnchor(anchor, 40);
  expect(root.scrollTop).toBe(0);
});

it("jumps to an unmounted hunk, preserving toolbar focus and a bounded row window", () => {
  const { tree, value } = fixture();
  const handle = createRef<PatchEditorHandle>();
  const multi = `@@ -0,0 +1,300 @@ first
${"+filler\n".repeat(300)}@@ -40 +500 @@ second
-old2
+new2
`;
  render(
    <>
      <button onClick={() => handle.current?.jumpHunk("next", 40)}>
        Next change
      </button>
      {tree({ ref: handle, value: { ...value, text: multi } })}
    </>,
  );
  const root = screen.getByTestId("scroll-root");
  const next = screen.getByRole("button", { name: "Next change" });
  next.focus();
  const body = screen
    .getByRole("region", { name: label })
    .querySelector("[data-mode]")!;
  vi.spyOn(body, "getBoundingClientRect").mockImplementation(
    () => new DOMRect(0, 40 - root.scrollTop, 800, 6_080),
  );
  expect(screen.queryByText(/second/)).toBeNull();
  fireEvent.click(next);
  fireEvent.click(next);
  expect(root.scrollTop).toBe(6_020);
  expect(document.activeElement).toBe(next);
  expect(
    screen.getAllByRole("button", { name: /^New line/ }).length,
  ).toBeLessThan(100);
});

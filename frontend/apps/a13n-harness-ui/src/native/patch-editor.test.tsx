// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { EditorView, showTooltip } from "@codemirror/view";
import { TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import { ComposerDrafts } from "../conversations/composer";
import { ThreadDraft } from "../conversations/draft";
import { attachmentSelections } from "../conversations/inline-attachments";
import { createRef } from "react";
import { PatchEditor, type PatchEditorHandle } from "./patch-editor";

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
  const tree = (
    overrides: Partial<React.ComponentProps<typeof PatchEditor>> = {},
  ) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={transport}>
        <ComposerDrafts value={drafts}>
          <PatchEditor
            value={value}
            threadId={threadId}
            disabled={false}
            {...overrides}
          />
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>
  );
  return { value, post, queries, draft, synchronized, tree };
}

async function editorView() {
  return EditorView.findFromDOM(await screen.findByLabelText(label))!;
}

function select(editor: EditorView, anchor: number, head: number) {
  act(() => editor.dispatch({ selection: { anchor, head } }));
}

beforeEach(() => {
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getBoundingClientRect", {
    configurable: true,
    value: () => ({
      left: 0,
      top: 0,
      right: 0,
      bottom: 0,
      width: 0,
      height: 0,
    }),
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it.each(["staged", "branch"] as const)(
  "captures the exact %s selection from a CodeMirror tooltip and resets on revision change",
  async (comparison) => {
    const { value, post, draft, queries, tree } = fixture(comparison);
    const view = render(tree());
    const editor = await editorView();
    expect(editor.state.doc.toString()).toBe(text);
    expect(editor.state.readOnly).toBe(true);
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add to message" })).toBeNull();
    expect(screen.queryByText("Choose line range")).toBeNull();
    const anchor = editor.state.doc.line(7).from;
    const head = editor.state.doc.line(5).from;
    // Selection direction doesn't move the anchor, even when the range ends
    // at the start of the next patch line.
    for (const [start, end] of [
      [head, anchor],
      [anchor, head],
    ]) {
      select(editor, start, end);
      expect(editor.state.facet(showTooltip)).toContainEqual(
        expect.objectContaining({ pos: head, end: anchor, above: true }),
      );
    }
    const action = screen.getByRole("button", { name: "Add to chat" });
    const tooltip = action.closest(".cm-tooltip");
    expect(tooltip).not.toBeNull();
    expect(screen.queryByText(/Selected patch lines/)).toBeNull();
    expect(fireEvent.mouseDown(action)).toBe(false);
    fireEvent.click(action);
    expect(
      (await screen.findByText("Added to chat.")).closest(".cm-tooltip"),
    ).toBe(tooltip);
    expect(editor.state.selection.main).toMatchObject({ anchor, head });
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
    // Reset even when the incoming revision has byte-for-byte identical text,
    // without relying on a key at the caller.
    view.rerender(tree({ value: { ...value, revision: "replacement" } }));
    expect((await editorView()).state.selection.main.empty).toBe(true);
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
    expect(screen.queryByText("Added to chat.")).toBeNull();
  },
);

it("shows a localized draft failure beside the action and replaces feedback when the selection changes", async () => {
  const { synchronized, post, tree } = fixture();
  synchronized.mockReturnValue(false);
  const openLine = vi.fn();
  render(tree({ openLine }));
  const editor = await editorView();
  const { from, to } = editor.state.doc.line(6);
  select(editor, from, to);
  const open = screen.getByRole("button", { name: "Open selected line" });
  fireEvent.click(open);
  expect(openLine).toHaveBeenCalledWith(50);
  fireEvent.click(screen.getByRole("button", { name: "Add to chat" }));
  const alert = await screen.findByRole("alert");
  expect(alert.closest(".cm-tooltip")).not.toBeNull();
  expect(alert.textContent).toContain(
    "Reconnect the chat's shared input before capturing context.",
  );
  expect(post).not.toHaveBeenCalled();
  // A different selection in the same patch line should still clear feedback.
  select(editor, from + 1, to);
  expect(screen.queryByRole("alert")).toBeNull();
  select(editor, to, to);
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
});

it("dismisses the selection tooltip on Escape from the editor or its action", async () => {
  const { tree } = fixture();
  const user = userEvent.setup();
  render(tree());
  const editor = await editorView();
  const { from, to } = editor.state.doc.line(6);
  act(() => editor.focus());
  select(editor, from, to);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
  expect(editor.state.selection.main).toMatchObject({ from, to });

  select(editor, from + 1, to);
  const action = screen.getByRole("button", { name: "Add to chat" });
  await user.tab();
  expect(document.activeElement).toBe(action);
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
  expect(document.activeElement).toBe(editor.contentDOM);
});

it("keeps the selection tooltip open while tabbing inside it and hides it on focus out", async () => {
  const { tree } = fixture();
  const user = userEvent.setup();
  render(
    <>
      {tree()}
      <button>Composer</button>
    </>,
  );
  const editor = await editorView();
  const { from, to } = editor.state.doc.line(6);
  act(() => editor.focus());
  select(editor, from, to);
  const action = screen.getByRole("button", { name: "Add to chat" });
  await user.tab();
  expect(document.activeElement).toBe(action);
  await user.tab();
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Composer" }),
  );
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
  expect(editor.state.selection.main).toMatchObject({ from, to });

  act(() => editor.focus());
  expect(screen.getByRole("button", { name: "Add to chat" })).toBeTruthy();
});

it.each(["no chat", "Bot", "nonstandard line separators"])(
  "opens a mapped file line but does not offer capture for %s",
  async (scenario) => {
    const { value, post, tree } = fixture();
    const openLine = vi.fn();
    const unsupportedRange = scenario === "nonstandard line separators";
    const view = render(
      tree({
        openLine,
        threadId: unsupportedRange
          ? threadId
          : scenario === "Bot"
            ? "thread_bot"
            : undefined,
        value: unsupportedRange ? { ...value, text: `${text}\u2028` } : value,
      }),
    );
    const editor = await editorView();
    const added = editor.state.doc.line(6);
    select(editor, added.from, added.to);
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
    const open = screen.getByRole("button", { name: "Open selected line" });
    expect(open.closest(".cm-tooltip")).not.toBeNull();
    fireEvent.click(open);
    expect(openLine).toHaveBeenCalledExactlyOnceWith(50);
    expect(post).not.toHaveBeenCalled();

    // Dragging across a deletion and an addition still resolves the first new file line.
    const deleted = editor.state.doc.line(5);
    select(editor, deleted.from, added.to);
    expect(
      screen.getByRole("button", { name: "Open selected line" }),
    ).toBeTruthy();

    select(editor, deleted.from, deleted.to);
    expect(view.container.querySelector(".cm-tooltip")).toBeNull();
  },
);

it("keeps toolbar focus and jumps between multiple hunks via the editor handle", async () => {
  const multiHunkText = [
    "diff --git a/file b/file",
    "--- a/file",
    "+++ b/file",
    "@@ -10 +10 @@",
    "-old1",
    "+new1",
    "@@ -40 +50 @@",
    "-old2",
    "+new2",
    "",
  ].join("\n");
  const { value, tree } = fixture();
  const handle = createRef<PatchEditorHandle>();
  render(
    <>
      <button onClick={() => handle.current?.jumpHunk("next", 40)}>
        Next change
      </button>
      <button onClick={() => handle.current?.jumpHunk("prev", 40)}>
        Previous change
      </button>
      {tree({ ref: handle, value: { ...value, text: multiHunkText } })}
    </>,
  );
  const editor = await editorView();
  const next = screen.getByRole("button", { name: "Next change" });
  const prev = screen.getByRole("button", { name: "Previous change" });
  next.focus();
  fireEvent.click(next);
  expect(document.activeElement).toBe(next);
  expect(editor.state.selection.main.head).toBe(editor.state.doc.line(4).from);
  fireEvent.click(next);
  expect(editor.state.selection.main.head).toBe(editor.state.doc.line(7).from);
  fireEvent.click(prev);
  expect(editor.state.selection.main.head).toBe(editor.state.doc.line(4).from);
});

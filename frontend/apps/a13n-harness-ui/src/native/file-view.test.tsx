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
import {
  useImperativeHandle,
  useLayoutEffect,
  type ComponentProps,
  type Ref,
} from "react";
import { EditorView, showTooltip } from "@codemirror/view";
import { ComposerDrafts } from "../conversations/composer";
import { ThreadDraft } from "../conversations/draft";
import { DebugProvider } from "../shell/debug";
import { attachmentSelections } from "../conversations/inline-attachments";
import type {
  EditorCursor,
  SourceEditorHandle,
} from "../configuration/editor-view";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import { FileBuffer, FileBuffers } from "./buffer";
import { FileView } from "./file-view";

const find = vi.hoisted(() => vi.fn());
vi.mock("../configuration/editor", async (load) => {
  const actual = await load<typeof import("../configuration/editor")>();
  function StubEditor({
    value,
    label,
    ref,
    onCursor,
    lineJump,
  }: {
    value: string;
    label: string;
    ref?: Ref<SourceEditorHandle>;
    onCursor?: (cursor: EditorCursor) => void;
    lineJump?: { line: number };
  }) {
    useImperativeHandle(ref, () => ({
      find,
      closeFind: () => false,
      focus: vi.fn(),
      goToLine: vi.fn(),
    }));
    useLayoutEffect(
      () => onCursor?.({ line: 1, column: 1, selected: 0 }),
      [onCursor],
    );
    return (
      <textarea
        aria-label={label}
        value={value}
        data-line={lineJump?.line}
        readOnly
      />
    );
  }
  return {
    SourceEditor: (props: ComponentProps<typeof actual.SourceEditor>) =>
      props.filename?.startsWith("/code/capture") ? (
        <actual.SourceEditor {...props} />
      ) : (
        <StubEditor {...props} label={props.label ?? "YAML source"} />
      ),
  };
});
vi.mock("./file-media", () => ({
  FileMedia: () => <div data-testid="media-preview" />,
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
});

function file(
  text: string,
  revision: string,
  path = "/code/file",
): Schema<"FileText"> {
  return {
    resolved_path: path,
    presentation: "text",
    text,
    entry: {
      path,
      revision,
      kind: "file",
      size: text.length,
      modified_ns: 0,
      mode: 0,
    },
  };
}
it.each([
  ["/code/checkout.ts", "video/mp2t", "text"],
  ["/code/checkout.ts", "video/mp2t", "binary"],
  ["/code/latest", "video/vnd.dlna.mpeg-tts", "text"],
] as const)(
  "inspects bytes at %s resolving to .ts with %s before selecting the %s view",
  async (path, mediaType, presentation) => {
    const value = file(
      "export const ready = true;",
      "one",
      "/code/checkout.ts",
    );
    const info = {
      entry: value.entry,
      resolved_path: value.resolved_path,
      media_type: mediaType,
    };
    const GET = vi.fn(async (url: string) => ({
      data:
        url === "/api/host/files/info"
          ? info
          : {
              ...value,
              presentation,
              text: presentation === "text" ? value.text : null,
            },
    }));
    const queries = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={queries}>
        <TransportContext value={{ client: { GET } } as unknown as Transport}>
          <FileBuffers value={new Map()}>
            <FileView path={path} open={vi.fn()} />
          </FileBuffers>
        </TransportContext>
      </QueryClientProvider>,
    );
    if (presentation === "text") {
      expect(
        (
          (await screen.findByLabelText(
            `File text: ${path}`,
          )) as HTMLTextAreaElement
        ).value,
      ).toBe(value.text);
      expect(screen.queryByTestId("media-preview")).toBeNull();
    } else {
      expect(await screen.findByTestId("media-preview")).toBeTruthy();
      expect(screen.queryByLabelText(`File text: ${path}`)).toBeNull();
    }
    expect(GET).toHaveBeenCalledWith(
      "/api/host/files/text",
      expect.objectContaining({
        params: { query: { path, expected_revision: "one" } },
      }),
    );
  },
);

it("honors a line jump on fresh Markdown and when re-opening text after switching to Preview", async () => {
  const path = "/code/readme.md";
  const value = file("# Rendered heading\n\nBody", "one", path);
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const buffers = new Map([[path, new FileBuffer(value)]]);
  const GET = vi.fn(async () => ({ data: value }));
  const open = vi.fn();
  const view = (line: number) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <FileBuffers value={buffers}>
          <FileView path={path} open={open} lineJump={{ line }} />
        </FileBuffers>
      </TransportContext>
    </QueryClientProvider>
  );
  const rendered = render(view(3));
  const editor = await screen.findByLabelText(`File text: ${path}`);
  expect(editor.getAttribute("data-line")).toBe("3");
  fireEvent.click(screen.getByRole("button", { name: "Preview" }));
  expect(
    screen.getByRole("heading", { name: "Rendered heading" }),
  ).toBeTruthy();
  rendered.rerender(view(3));
  expect(
    screen.queryByRole("heading", { name: "Rendered heading" }),
  ).toBeNull();
  expect(screen.getByLabelText(`File text: ${path}`)).toBe(editor);
  rendered.rerender(view(1));
  expect(editor.getAttribute("data-line")).toBe("1");
});

it("translates Git LF line positions for a file containing standalone CR and CRLF", async () => {
  const path = "/code/mixed.txt";
  const value = file("one\rtwo\r\nchanged\n", "one", path);
  const queries = new QueryClient();
  const GET = vi.fn(async () => ({ data: value }));
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client: { GET } } as unknown as Transport}>
        <FileBuffers value={new Map()}>
          <FileView path={path} open={vi.fn()} lineJump={{ line: 2 }} />
        </FileBuffers>
      </TransportContext>
    </QueryClientProvider>,
  );
  const editor = await screen.findByLabelText(`File text: ${path}`);
  expect(editor.getAttribute("data-line")).toBe("3");
});

it("opens Markdown in Preview and switches between rendered and Text buttons", async () => {
  const path = "/code/readme.md";
  const value = file("# Rendered heading\n\nBody", "one", path);
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const buffers = new Map([[path, new FileBuffer(value)]]);
  const GET = vi.fn(async () => ({ data: value }));
  render(
    <QueryClientProvider client={queries}>
      <TransportContext
        value={{ client: { GET, PUT: vi.fn() } } as unknown as Transport}
      >
        <FileBuffers value={buffers}>
          <FileView path={path} open={vi.fn()} />
        </FileBuffers>
      </TransportContext>
    </QueryClientProvider>,
  );
  const preview = screen.getByRole("button", { name: "Preview" });
  const text = screen.getByRole("button", { name: "Text" });
  expect(preview.getAttribute("aria-pressed")).toBe("true");
  expect(text.getAttribute("aria-pressed")).toBe("false");
  expect(
    screen.getByRole("heading", { name: "Rendered heading" }),
  ).toBeTruthy();
  expect(screen.queryByLabelText(`File text: ${path}`)).toBeNull();
  await userEvent.click(text);
  expect(text.getAttribute("aria-pressed")).toBe("true");
  expect(screen.getByLabelText(`File text: ${path}`)).toBeTruthy();
  expect(
    screen.queryByRole("heading", { name: "Rendered heading" }),
  ).toBeNull();
});

it.each([false, true])(
  "keeps Find with the opened file without stealing another editor's focus (%s)",
  async (movedFocus) => {
    const path = "/code/file.txt";
    const value = file("Find this text", "one", path);
    const composer = document.createElement("textarea");
    document.body.append(composer);
    if (movedFocus) composer.focus();
    const queries = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const GET = vi.fn(async () => ({ data: value }));
    try {
      render(
        <QueryClientProvider client={queries}>
          <TransportContext value={{ client: { GET } } as unknown as Transport}>
            <FileBuffers value={new Map([[path, new FileBuffer(value)]])}>
              <FileView path={path} open={vi.fn()} />
            </FileBuffers>
          </TransportContext>
        </QueryClientProvider>,
      );
      await screen.findByLabelText(`File text: ${path}`);
      const preview = screen.getByRole("region", { name: "File content" });
      expect(document.activeElement).toBe(movedFocus ? composer : preview);
      preview.focus();
      expect(fireEvent.keyDown(preview, { key: "f", ctrlKey: true })).toBe(
        false,
      );
      expect(find).toHaveBeenCalledTimes(1);
      const refresh = screen.getByRole("button", { name: "Refresh" });
      refresh.focus();
      expect(fireEvent.keyDown(refresh, { key: "f", ctrlKey: true })).toBe(
        false,
      );
      expect(find).toHaveBeenCalledTimes(2);
    } finally {
      composer.remove();
      queries.clear();
    }
  },
);

const wholeFile = "Add full file to chat";
const threadId = "thread-capture";
const attachment = { attachment_id: "attachment-one" };

function captureFixture(
  path: string,
  value: Schema<"FileText"> & { media_type?: string },
  chat: string | null = threadId,
  buffers = new Map<string, FileBuffer>(),
) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const get = vi.fn(async () => ({ data: value }));
  const post = vi.fn(async () => ({ data: { attachment } }));
  const draft = new ThreadDraft();
  draft.draftId = "draft-one";
  vi.spyOn(draft, "synchronized", "get").mockReturnValue(true);
  const { container } = render(
    <>
      <div data-host="toolbar" />
      <div data-host="details" />
      <textarea aria-label="Chat composer" />
    </>,
  );
  const toolbar = container.querySelector<HTMLDivElement>(
    '[data-host="toolbar"]',
  )!;
  const details = container.querySelector<HTMLDivElement>(
    '[data-host="details"]',
  )!;
  const view = render(
    <QueryClientProvider client={queries}>
      <TransportContext
        value={{ client: { GET: get, POST: post } } as unknown as Transport}
      >
        <ComposerDrafts value={new Map([[threadId, draft]])}>
          <FileBuffers value={buffers}>
            <DebugProvider>
              <FileView
                path={path}
                threadId={chat ?? undefined}
                toolbarHost={toolbar}
                detailsHost={details}
                open={vi.fn()}
              />
            </DebugProvider>
          </FileBuffers>
        </ComposerDrafts>
      </TransportContext>
    </QueryClientProvider>,
  );
  return { get, post, draft, toolbar, details, view };
}

async function captureEditor(path: string) {
  // CodeMirror reads DOM Range geometry even though jsdom does no layout.
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getBoundingClientRect", {
    configurable: true,
    value: () => new DOMRect(),
  });
  return EditorView.findFromDOM(
    await screen.findByLabelText(`File text: ${path}`),
  )!;
}

async function enabledHeader(toolbar: HTMLElement) {
  const header = () =>
    within(toolbar).getByRole<HTMLButtonElement>("button", { name: wholeFile });
  await waitFor(() => expect(header().disabled).toBe(false));
  return header();
}

it("captures either the whole file from the header or the exact text selection without changing it", async () => {
  const path = "/code/capture-link.txt";
  const f = captureFixture(
    path,
    file("first\nsecond\nthird\nfourth", "reviewed", "/code/target.txt"),
  );
  const header = await enabledHeader(f.toolbar);
  const editor = await captureEditor(path);
  const anchor = editor.state.doc.line(4).from;
  const head = editor.state.doc.line(2).from + 1;
  act(() => {
    editor.focus();
    editor.dispatch({ selection: { anchor, head } });
  });
  const action = screen.getByRole("button", { name: "Add to chat" });
  expect(action.closest(".cm-tooltip")).not.toBeNull();
  expect(
    editor.state
      .facet(showTooltip)
      .flatMap((tooltip) => (tooltip ? [tooltip.pos] : [])),
  ).toEqual([head]);
  const request = {
    params: { path: { thread_id: threadId } },
    body: { path, expected_revision: "reviewed" },
  };
  const endpoint = "/api/threads/{thread_id}/host-file-captures";
  expect(f.post).not.toHaveBeenCalled();
  fireEvent.click(header);
  await within(f.toolbar).findByText("Added to chat.");
  expect(within(f.toolbar).getByRole("button", { name: wholeFile })).toBe(
    header,
  );
  expect(f.post).toHaveBeenNthCalledWith(1, endpoint, request);
  expect(attachmentSelections(f.draft.doc)).toHaveLength(1);

  vi.useFakeTimers();
  expect(fireEvent.mouseDown(action)).toBe(false);
  act(() => action.focus());
  await act(async () => fireEvent.click(action));
  expect(document.activeElement).toBe(editor.contentDOM);
  const popup = action.closest<HTMLElement>(".cm-tooltip")!;
  expect(within(popup).getByRole("button", { name: "Added" })).toBe(action);
  expect(f.post).toHaveBeenNthCalledWith(2, endpoint, {
    ...request,
    body: { ...request.body, start_line: 2, end_line: 3 },
  });
  await act(async () => vi.advanceTimersByTime(1200));
  expect(popup.isConnected).toBe(false);
  expect(editor.state.selection.main).toMatchObject({ anchor, head });
});

it("dismisses the selection action on Escape, blur, and switching to Markdown Preview", async () => {
  const path = "/code/capture.md";
  const f = captureFixture(
    path,
    file("# Heading\n\nSome text", "reviewed", path),
  );
  const header = await enabledHeader(f.toolbar);
  fireEvent.click(within(f.toolbar).getByRole("button", { name: "Text" }));
  const editor = await captureEditor(path);
  const select = (head: number) =>
    act(() => editor.dispatch({ selection: { anchor: 0, head } }));
  const action = () => screen.queryByRole("button", { name: "Add to chat" });
  act(() => editor.focus());
  select(6);
  expect(action()).not.toBeNull();
  fireEvent.keyDown(editor.contentDOM, { key: "Escape" });
  expect(action()).toBeNull();
  act(() => header.focus());
  act(() => editor.focus());
  expect(action()).toBeNull();
  select(7);
  expect(action()).not.toBeNull();
  act(() => header.focus());
  expect(action()).toBeNull();
  act(() => editor.focus());
  expect(action()).not.toBeNull();
  fireEvent.click(within(f.toolbar).getByRole("button", { name: "Preview" }));
  expect(screen.getByRole("heading", { name: "Heading" })).toBeTruthy();
  expect(action()).toBeNull();
  expect(f.post).not.toHaveBeenCalled();
});

it("keeps whole-file capture available when editor line numbers cannot represent the separators", async () => {
  const path = "/code/capture.txt";
  const f = captureFixture(
    path,
    file("first\fcontinued\nsecond\n", "reviewed", path),
  );
  const header = await enabledHeader(f.toolbar);
  const editor = await captureEditor(path);
  act(() => editor.dispatch({ selection: { anchor: 0, head: 6 } }));
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
  fireEvent.click(header);
  await within(f.toolbar).findByText("Added to chat.");
  expect(f.post.mock.calls).toEqual([
    [
      "/api/threads/{thread_id}/host-file-captures",
      {
        params: { path: { thread_id: threadId } },
        body: { path, expected_revision: "reviewed" },
      },
    ],
  ]);
});

it("keeps the header action stable through read and capture failures", async () => {
  const path = "/code/raw.bin";
  const value = {
    ...file("data", "reviewed", path),
    presentation: "binary" as const,
    text: null,
  };
  const f = captureFixture(path, value);
  expect(
    within(f.toolbar).getByRole<HTMLButtonElement>("button", {
      name: wholeFile,
    }).disabled,
  ).toBe(true);
  const button = await enabledHeader(f.toolbar);
  f.post.mockRejectedValue(new ApiError("File changed on disk.", 409));
  fireEvent.click(button);
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("File changed on disk.");
  expect(f.toolbar.contains(alert)).toBe(false);
  expect(f.toolbar.contains(button)).toBe(true);
  expect(attachmentSelections(f.draft.doc)).toHaveLength(0);
  let failRead!: (error: Error) => void;
  f.get.mockImplementationOnce(
    () =>
      new Promise((_, reject) => {
        failRead = reject;
      }),
  );
  fireEvent.click(within(f.toolbar).getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(button.disabled).toBe(true));
  failRead(new ApiError("File is unavailable.", 404));
  await screen.findByText("File is unavailable.");
  expect(button.disabled).toBe(true);
});

it.each([
  ["/code/image.png", "image/png", 10 * 1024 * 1024, threadId, "enabled"],
  ["/code/image.png", "image/png", 10 * 1024 * 1024 + 1, threadId, "disabled"],
  ["/code/image.png", "image/png", 10, "thread_bot", "hidden"],
  ["/code/image.png", "image/png", 10, null, "hidden"],
] as const)(
  "shows whole-file capture for %s (%s, %i, %s) as %s",
  async (path, media_type, size, chat, expected) => {
    const value = file("", "reviewed", path);
    const f = captureFixture(
      path,
      {
        ...value,
        entry: { ...value.entry, size },
        media_type,
        presentation: "binary",
        text: null,
      },
      chat,
    );
    await waitFor(() =>
      expect(
        within(f.details).getByRole<HTMLButtonElement>("button", {
          name: "File details",
        }).disabled,
      ).toBe(false),
    );
    const button = within(f.toolbar).queryByRole<HTMLButtonElement>("button", {
      name: wholeFile,
    });
    if (expected === "hidden") expect(button).toBeNull();
    else expect(button?.disabled).toBe(expected === "disabled");
    if (expected === "disabled") {
      const reason = "An attachment exceeds 10 MiB.";
      expect(
        within(f.toolbar).getByRole("button", {
          name: wholeFile,
          description: reason,
        }),
      ).toBe(button);
      expect(within(f.toolbar).getByTitle(reason).contains(button!)).toBe(true);
      fireEvent.click(button!);
      expect(f.post).not.toHaveBeenCalled();
    }
  },
);

it("portals file details separately from the main toolbar and gates revision on Debug mode", async () => {
  const path = "/code/link.txt";
  const target = "/code/notes/example.txt";
  const fileText = file("const answer = 42;\n", "rev-1", target);
  const f = captureFixture(path, {
    ...fileText,
    entry: { ...fileText.entry, size: 1234 },
  });
  await enabledHeader(f.toolbar);
  expect(
    within(f.toolbar).queryByRole("button", { name: "File details" }),
  ).toBeNull();
  expect(document.querySelector("footer")).toBeNull();
  const detailsButton = within(f.details).getByRole("button", {
    name: "File details",
  });
  fireEvent.click(detailsButton);
  const dialog = within(
    await screen.findByRole("dialog", { name: "File details" }),
  );
  expect(dialog.getByText(path)).toBeTruthy();
  expect(dialog.getByText("1,234 bytes - text")).toBeTruthy();
  expect(dialog.getByText(`Resolved path: ${target}`)).toBeTruthy();
  expect(dialog.queryByText("Server file - version rev-1")).toBeNull();
  try {
    fireEvent.keyDown(window, {
      code: "KeyD",
      ctrlKey: true,
      metaKey: true,
      altKey: true,
    });
    expect(dialog.getByText("Server file - version rev-1")).toBeTruthy();
  } finally {
    fireEvent.keyDown(window, {
      code: "KeyD",
      ctrlKey: true,
      metaKey: true,
      altKey: true,
    });
  }
});

it("restores a saved range without offering capture while Chat has focus or when the editor receives focus", async () => {
  const path = "/code/capture-restored.txt";
  const observed = file("first\nsecond\nthird", "reviewed", path);
  const buffer = new FileBuffer(observed);
  buffer.position = { anchor: 0, head: 10, top: 0, left: 0 };
  const f = captureFixture(path, observed, threadId, new Map([[path, buffer]]));
  const composer = screen.getByRole("textbox", { name: "Chat composer" });
  act(() => composer.focus());
  const editor = await captureEditor(path);
  expect(editor.state.selection.main).toMatchObject({ anchor: 0, head: 10 });
  expect(document.activeElement).toBe(composer);
  const action = () => screen.queryByRole("button", { name: "Add to chat" });
  expect(action()).toBeNull();
  act(() => editor.focus());
  expect(action()).toBeNull();
  act(() => editor.dispatch({ selection: { anchor: 0, head: 11 } }));
  expect(action()).not.toBeNull();
  expect(f.post).not.toHaveBeenCalled();
});

it("does not capture Find matches or offer to capture the match after closing Find with Escape", async () => {
  const path = "/code/capture-find.txt";
  const f = captureFixture(
    path,
    file("first\nsecond\nthird", "reviewed", path),
  );
  await enabledHeader(f.toolbar);
  const editor = await captureEditor(path);
  act(() => editor.focus());
  fireEvent.click(within(f.toolbar).getByRole("button", { name: "Find" }));
  const find = await screen.findByRole("textbox", { name: "Find" });
  fireEvent.change(find, { target: { value: "second" } });
  fireEvent.keyDown(find, { key: "Enter" });
  expect(editor.state.selection.main).toMatchObject({ from: 6, to: 12 });
  const action = () => screen.queryByRole("button", { name: "Add to chat" });
  expect(action()).toBeNull();
  fireEvent.keyDown(find, { key: "Escape" });
  expect(screen.queryByRole("textbox", { name: "Find" })).toBeNull();
  expect(document.activeElement).toBe(editor.contentDOM);
  expect(action()).toBeNull();
  act(() => editor.dispatch({ selection: { anchor: 6, head: 13 } }));
  expect(action()).not.toBeNull();
  expect(f.post).not.toHaveBeenCalled();
});

it("anchors at the downward selection end and keeps a second capture and its error visible past the first timer", async () => {
  const path = "/code/capture-down.txt";
  const f = captureFixture(
    path,
    file("a line\n".repeat(400), "reviewed", path),
  );
  await enabledHeader(f.toolbar);
  const editor = await captureEditor(path);
  const head = editor.state.doc.line(300).from;
  act(() => {
    editor.focus();
    editor.dispatch({ selection: { anchor: 0, head } });
  });
  expect(
    editor.state
      .facet(showTooltip)
      .flatMap((tooltip) => (tooltip ? [tooltip.pos] : [])),
  ).toEqual([head - 1]);
  vi.useFakeTimers();
  await act(async () =>
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" })),
  );
  const added = screen.getByRole<HTMLButtonElement>("button", {
    name: "Added",
  });
  let rejectCapture!: (error: Error) => void;
  f.post.mockImplementationOnce(
    () =>
      new Promise((_, reject) => {
        rejectCapture = reject;
      }),
  );
  await act(async () => fireEvent.click(added));
  await act(async () => vi.advanceTimersByTime(1200));
  expect(added.disabled).toBe(true);
  expect(added.closest(".cm-tooltip")?.isConnected).toBe(true);
  await act(async () =>
    rejectCapture(new ApiError("File changed on disk.", 409)),
  );
  const alert = screen.getByRole("alert");
  expect(alert.textContent).toContain("File changed on disk.");
  expect(alert.closest(".cm-tooltip")).toBe(added.closest(".cm-tooltip"));
  expect(added.disabled).toBe(false);
});

// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import { ComposerDrafts } from "../conversations/composer";
import { ThreadDraft, values } from "../conversations/draft";
import { CaptureContext } from "./capture";
import { i18n } from "../i18n";
import { FileBuffers, FileBuffer } from "./buffer";
import { FileView } from "./file-view";
import { NativeWorkspace } from "./workspace";
import { Changes, type DiffSelection } from "./changes";
import { DiffView } from "./diff-stream";
import { FileOperation, Files } from "./files";

vi.mock("../configuration/editor", () => ({
  SourceEditor: ({
    value,
    onChange,
    label,
    readOnly,
  }: {
    value: string;
    onChange?: (value: string) => void;
    label: string;
    readOnly?: boolean;
  }) => (
    <textarea
      aria-label={label}
      value={value}
      readOnly={readOnly}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}));
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const file: Schema<"FileText"> = {
  entry: {
    path: "/code/file.txt",
    revision: "first",
    kind: "file",
    size: 5,
    modified_ns: 0,
    mode: 0,
  },
  resolved_path: "/code/file.txt",
  presentation: "text",
  text: "first",
};
function fixture() {
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  const get = vi.fn(
    async (path: string, _options?: unknown): Promise<{ data: unknown }> => {
      if (path === "/api/status")
        return { data: { features: { host_files: true, host_git: true } } };
      if (path === "/api/projects") return { data: [] };
      return { data: file };
    },
  );
  const post = vi.fn();
  const put = vi.fn();
  const transport = {
    client: { GET: get, POST: post, PUT: put },
    fetch: vi.fn(),
  } as unknown as Transport;
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const buffers = new Map<string, FileBuffer>();
  const a = new ThreadDraft(),
    b = new ThreadDraft();
  vi.spyOn(a, "synchronized", "get").mockReturnValue(true);
  vi.spyOn(b, "synchronized", "get").mockReturnValue(true);
  a.draftId = "draft-a";
  b.draftId = "draft-b";
  const drafts = new Map([
    ["thread-a", a],
    ["thread-b", b],
  ]);
  const Wrapper = ({ children }: { children: React.ReactNode }) => (
    <MemoryRouter>
      <QueryClientProvider client={queries}>
        <TransportContext.Provider value={transport}>
          <ComposerDrafts.Provider value={drafts}>
            <FileBuffers.Provider value={buffers}>
              {children}
            </FileBuffers.Provider>
          </ComposerDrafts.Provider>
        </TransportContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>
  );
  return { get, post, put, transport, queries, buffers, a, b, Wrapper };
}
const attachment: Schema<"ThreadAttachment"> = {
  attachment_id: "attachment-native",
  name: "file.txt",
  size: 5,
  media_type: "text/plain",
  source: {
    path: "/code/file.txt",
    resolved_path: "/code/file.txt",
    revision: "first",
    location: "host",
  },
};
it("opens file actions by keyboard and preserves files when the editor is dismissed", async () => {
  const f = fixture();
  f.get.mockImplementation(async (path) => ({
    data:
      path === "/api/status"
        ? { features: { host_files: true, host_git: false } }
        : {
            entries: [file.entry],
            directory: { revision: "directory-one" },
            resolved_path: "/code",
            next_offset: null,
          },
  }));
  const user = userEvent.setup();
  render(<Files directory="/code" path="" open={vi.fn()} refresh={vi.fn()} />, {
    wrapper: f.Wrapper,
  });
  const actions = await screen.findByRole("button", {
    name: "Actions for file.txt",
  });
  actions.focus();
  await user.keyboard("{Enter}");
  await user.click(
    await screen.findByRole("menuitem", { name: "Rename or move" }),
  );
  await screen.findByRole("dialog", { name: "Rename or move" });
  expect(f.post).not.toHaveBeenCalled();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(
    screen.getByRole("button", { name: /^file\.txt\s*5 B$/ }),
  ).toBeTruthy();
  expect(f.post).not.toHaveBeenCalled();
  expect(f.put).not.toHaveBeenCalled();
});
it("adds only acknowledged attachment metadata to the original destination when navigation changes during capture", async () => {
  const f = fixture();
  let acknowledge!: (value: unknown) => void;
  f.post.mockImplementation(
    () =>
      new Promise((resolve) => {
        acknowledge = resolve;
      }),
  );
  f.a.doc.getText("text").insert(0, "My prompt");
  const view = render(
    <CaptureContext source={{ file }} threadId="thread-a" />,
    { wrapper: f.Wrapper },
  );
  fireEvent.click(screen.getByText("Add to chat"));
  expect(values(f.a.doc).attachment_ids).toEqual([]);
  view.rerender(<CaptureContext source={{ file }} threadId="thread-b" />);
  acknowledge({
    data: { attachment, prompt_text: "must not be inserted twice" },
  });
  await waitFor(() =>
    expect(values(f.a.doc).attachment_ids).toEqual([attachment.attachment_id]),
  );
  expect(values(f.a.doc).prompt).toBe("My prompt");
  expect(values(f.b.doc).attachment_ids).toEqual([]);
  expect(f.post).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/host-file-captures",
    expect.objectContaining({
      params: { path: { thread_id: "thread-a" } },
      body: { path: "/code/file.txt", expected_revision: "first" },
    }),
  );
});
it("a stale capture or replaced draft never silently selects context", async () => {
  const f = fixture();
  f.post.mockRejectedValue(new ApiError("Source changed; refresh.", 409));
  render(<CaptureContext source={{ file }} threadId="thread-a" />, {
    wrapper: f.Wrapper,
  });
  fireEvent.click(screen.getByText("Add to chat"));
  await screen.findByText("Source changed; refresh.");
  expect(values(f.a.doc).attachment_ids).toEqual([]);
  f.post.mockImplementation(async () => {
    f.a.draftId = "replacement";
    return { data: { attachment } };
  });
  fireEvent.click(screen.getByText("Add to chat"));
  await screen.findByText(/shared draft changed/);
  expect(values(f.a.doc).attachment_ids).toEqual([]);
});
it("shows read-only disk text and refreshes without submitting edits", async () => {
  const f = fixture();
  render(<FileView path={file.entry.path} open={vi.fn()} />, {
    wrapper: f.Wrapper,
  });
  const text = (await screen.findByLabelText(
    "File text: /code/file.txt",
  )) as HTMLTextAreaElement;
  expect(text.readOnly).toBe(true);
  f.get.mockResolvedValue({
    data: {
      ...file,
      text: "external changes",
      entry: { ...file.entry, revision: "second" },
    },
  });
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(text.value).toBe("external changes"));
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  expect(f.put).not.toHaveBeenCalled();
});
it("binary and oversize views never fabricate editable text or inline context", async () => {
  const f = fixture();
  f.get.mockResolvedValue({
    data: { ...file, presentation: "binary", text: null },
  });
  render(<FileView path={file.entry.path} open={() => {}} />, {
    wrapper: f.Wrapper,
  });
  await screen.findByText("Preview not supported");
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  expect(screen.queryByLabelText("Choose line range")).toBeNull();
});
it("sharing off keeps the page usable and never attempts native reads", async () => {
  const f = fixture();
  f.get.mockImplementation(async (path) => ({
    data:
      path === "/api/status"
        ? { features: { host_files: false, host_git: false } }
        : [],
  }));
  render(
    <NativeWorkspace onFocus={vi.fn()} unauthorized={vi.fn()}>
      <p>Chat stays mounted</p>
    </NativeWorkspace>,
    { wrapper: f.Wrapper },
  );
  await waitFor(() =>
    expect(f.get.mock.calls.some(([path]) => path === "/api/status")).toBe(
      true,
    ),
  );
  expect(screen.queryByRole("button", { name: "Files" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Changes" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Terminal" })).toBeNull();
  expect(screen.getByText("Chat stays mounted")).toBeTruthy();
  expect(f.get.mock.calls.some(([path]) => path.startsWith("/api/host"))).toBe(
    false,
  );
});
it("missing Git is an explicit unavailable view, not a clean tree", async () => {
  const f = fixture();
  f.get.mockImplementation(async () => ({
    data: { features: { host_files: true, host_git: false } },
  }));
  render(
    <Changes
      path="/code"
      selected={null}
      select={() => {}}
      openFile={() => {}}
    />,
    { wrapper: f.Wrapper },
  );
  await screen.findByText("Git unavailable");
  expect(screen.queryByText(/No staged entries/)).toBeNull();
  expect(f.get.mock.calls.some(([path]) => path.startsWith("/api/host"))).toBe(
    false,
  );
});

it("filters changed files, keeps pagination scoped, and exposes ignored files in the filter menu", async () => {
  const f = fixture();
  const select = vi.fn();
  const openFile = vi.fn();
  const repository = {
    root: "/code",
    git_dir: "/code/.git",
    common_dir: "/code/.git",
    head_oid: "head",
    branch: "main",
  };
  f.get.mockImplementation(async (path, ...args) => {
    const options = args[0] as
      | { params?: { query?: { include_ignored?: boolean; offset?: number } } }
      | undefined;
    const query = options?.params?.query;
    if (path === "/api/status")
      return { data: { features: { host_git: true } } };
    if (path === "/api/host/git/repository")
      return { data: { state: "repository", repository } };
    return {
      data: {
        repository,
        revision: "status-version",
        next_offset: query?.offset ? null : 1,
        entries: query?.offset
          ? []
          : query?.include_ignored
            ? [{ path: "cache.log", kind: "ignored" }]
            : [
                {
                  path: "checkout.ts",
                  kind: "ordinary",
                  index_status: ".",
                  worktree_status: "M",
                },
              ],
      },
    };
  });
  render(
    <Changes
      path="/code"
      selected={null}
      select={select}
      openFile={openFile}
    />,
    { wrapper: f.Wrapper },
  );
  fireEvent.click(
    await screen.findByRole("button", { name: /^checkout\.ts\s*M$/ }),
  );
  expect(select).toHaveBeenCalledWith(
    { repository_path: "/code", path: "checkout.ts", comparison: "unstaged" },
    [{ repository_path: "/code", path: "checkout.ts", comparison: "unstaged" }],
  );
  expect(screen.queryByText("Staged")).toBeNull();
  expect(
    screen.getByText("Counts and filtering cover loaded changes only."),
  ).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Filter loaded changes by path"), {
    target: { value: "missing" },
  });
  expect(screen.getByText("No loaded changes match this filter.")).toBeTruthy();
  expect(screen.queryByText("No changes in this worktree.")).toBeNull();
  fireEvent.change(screen.getByLabelText("Filter loaded changes by path"), {
    target: { value: "" },
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: "Change filters" }));
  await user.click(
    await screen.findByRole("menuitemcheckbox", {
      name: "Show ignored entries",
    }),
  );
  await user.click(
    await screen.findByRole("button", {
      name: /^cache\.log\s*Open in Files$/,
    }),
  );
  expect(openFile).toHaveBeenCalledWith("/code/cache.log");
  await user.click(screen.getByRole("button", { name: "Load more changes" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "Load more changes" }),
    ).toBeNull(),
  );
});

it("filters and navigates committed changes from a clean linked worktree", async () => {
  const f = fixture();
  const repository = {
    root: "/code/.worktrees/feature",
    git_dir: "/code/.git/worktrees/feature",
    common_dir: "/code/.git",
    head_oid: "head",
    branch: "feature",
  };
  const branchEntries = [
    { path: "checkout.ts", status: "M" },
    { path: "current.md", original_path: "legacy.md", status: "R" },
  ];
  f.get.mockImplementation(async (path, options) => {
    if (path === "/api/status")
      return { data: { features: { host_git: true } } };
    if (path === "/api/host/git/repository")
      return { data: { state: "repository", repository } };
    if (path === "/api/host/git/status")
      return {
        data: {
          repository,
          revision: "status-version",
          next_offset: null,
          entries: [],
          base_ref: "origin/main",
          branch_entries: branchEntries,
        },
      };
    const { query } = (options as { params: { query: DiffSelection } }).params;
    return { data: { repository, ...query, presentation: "binary" } };
  });
  function Review() {
    const [selection, setSelection] = useState<DiffSelection | null>(null);
    const [choices, setChoices] = useState<DiffSelection[]>([]);
    return (
      <>
        <Changes
          path={repository.root}
          selected={selection}
          select={setSelection}
          openFile={() => {}}
          onChoices={setChoices}
        />
        {selection && (
          <DiffView
            selection={selection}
            choices={choices}
            openFile={() => {}}
            navigate={setSelection}
          />
        )}
      </>
    );
  }
  render(<Review />, { wrapper: f.Wrapper });
  const user = userEvent.setup();
  const group = await screen.findByTitle("origin/main → HEAD");
  expect(within(group).getByText("Committed · origin/main")).toBeTruthy();
  expect(within(group).getByText("2")).toBeTruthy();
  expect(screen.queryByText("No changes in this worktree.")).toBeNull();
  await user.click(screen.getByLabelText("Repository details"));
  expect(screen.getByText("Base: origin/main")).toBeTruthy();
  const filter = screen.getByLabelText("Filter loaded changes by path");
  await user.type(filter, "LEGACY");
  expect(
    screen.getByRole("button", { name: /legacy\.md → current\.md\s*R/ }),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: /checkout\.ts/ })).toBeNull();
  await user.clear(filter);
  const expectDiff = (path: string) =>
    waitFor(() =>
      expect(f.get).toHaveBeenCalledWith(
        "/api/host/git/diff",
        expect.objectContaining({
          params: {
            query: {
              repository_path: repository.root,
              path,
              comparison: "branch",
            },
          },
        }),
      ),
    );
  await user.click(screen.getByRole("button", { name: /checkout\.ts\s*M/ }));
  await expectDiff("checkout.ts");
  expect(screen.getByText("1 / 2")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Next file" }));
  await expectDiff("current.md");
  expect(screen.getByText("2 / 2")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Previous file" }));
  expect(screen.getByText("1 / 2")).toBeTruthy();
});

it("renders ordered comparison cards and requests only nearby or explicitly navigated diffs", async () => {
  const f = fixture();
  const repository = {
    root: "/code",
    git_dir: "/code/.git",
    common_dir: "/code/.git",
    head_oid: "head",
    branch: "main",
  };
  const choices: DiffSelection[] = [
    { repository_path: "/code", path: "same.txt", comparison: "staged" },
    { repository_path: "/code", path: "same.txt", comparison: "unstaged" },
    { repository_path: "/code", path: "notes.txt", comparison: "untracked" },
    { repository_path: "/code", path: "first.txt", comparison: "branch" },
    { repository_path: "/code", path: "last.txt", comparison: "branch" },
    { repository_path: "/code", path: "final.txt", comparison: "branch" },
  ];
  f.get.mockImplementation(async (_path, options) => {
    const { query } = (options as { params: { query: DiffSelection } }).params;
    return { data: { repository, ...query, presentation: "binary" } };
  });
  const requested = () =>
    f.get.mock.calls
      .filter(([path]) => path === "/api/host/git/diff")
      .map(
        ([, options]) =>
          (options as { params: { query: DiffSelection } }).params.query,
      );
  let enter!: (
    entries: Pick<
      IntersectionObserverEntry,
      "target" | "isIntersecting" | "intersectionRatio"
    >[],
  ) => void;
  const observe = vi.fn();
  const observerOptions = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: typeof enter, options: IntersectionObserverInit) {
        enter = callback;
        observerOptions(options);
      }
      observe = observe;
      disconnect() {}
      unobserve() {}
    },
  );
  function Review() {
    const [selection, setSelection] = useState(choices[0]!);
    const [request, setRequest] = useState(0);
    return (
      <DiffView
        selection={selection}
        choices={choices}
        openFile={() => {}}
        navigate={(next) => {
          setSelection(next);
          setRequest((value) => value + 1);
        }}
        navigationRequest={request}
        onVisibleChange={setSelection}
      />
    );
  }
  render(<Review />, { wrapper: f.Wrapper });
  const cards = screen.getAllByRole("article");
  expect(cards.map((card) => card.getAttribute("aria-label"))).toEqual([
    "same.txt · HEAD → index",
    "same.txt · Index → worktree",
    "notes.txt · New file",
    "first.txt · Branch → HEAD",
    "last.txt · Branch → HEAD",
    "final.txt · Branch → HEAD",
  ]);
  const root = cards[0]!.parentElement!;
  expect(observerOptions).toHaveBeenCalledWith({
    root,
    rootMargin: "320px 0px 600px 0px",
    threshold: 0.001,
  });
  expect(observe).toHaveBeenCalledWith(cards[5]);
  const distant = cards[4]!;
  const body = distant.lastElementChild!;
  vi.spyOn(body, "getBoundingClientRect").mockReturnValue(
    new DOMRect(0, 0, 500, 450),
  );
  expect(requested()).toEqual(choices.slice(0, 2));
  // Merely touching the reading edge from above must not expand a patch.
  act(() =>
    enter([{ target: cards[4]!, isIntersecting: true, intersectionRatio: 0 }]),
  );
  expect(requested()).toHaveLength(2);
  act(() =>
    enter([
      { target: cards[4]!, isIntersecting: true, intersectionRatio: 0.5 },
    ]),
  );
  await waitFor(() => expect(requested()).toContainEqual(choices[4]));
  expect(requested()).toHaveLength(3);
  await within(distant).findByText(/isn't UTF-8 text/);
  act(() =>
    enter([{ target: distant, isIntersecting: false, intersectionRatio: 0 }]),
  );
  expect(within(distant).queryByText(/isn't UTF-8 text/)).toBeNull();
  expect((body.firstElementChild as HTMLElement).style.minHeight).toBe("450px");
  expect(requested()).toHaveLength(3);
  // Scrolling back to a recently read card reuses its cache without refetching.
  act(() =>
    enter([{ target: distant, isIntersecting: true, intersectionRatio: 0.5 }]),
  );
  await within(distant).findByText(/isn't UTF-8 text/);
  expect(requested()).toHaveLength(3);
  act(() =>
    enter([{ target: distant, isIntersecting: false, intersectionRatio: 0 }]),
  );
  const top = 15;
  vi.spyOn(root, "getBoundingClientRect").mockReturnValue(new DOMRect(0, top));
  cards.forEach((card, i) =>
    vi
      .spyOn(card, "getBoundingClientRect")
      .mockImplementation(() => new DOMRect(0, top + 300 * i - root.scrollTop)),
  );

  fireEvent.click(screen.getByRole("button", { name: "Collapse all" }));
  expect(screen.getAllByRole("button", { name: "Expand diff" })).toHaveLength(
    6,
  );
  fireEvent.click(screen.getByRole("button", { name: "Next file" }));
  expect(root.scrollTop).toBe(300);
  expect(
    within(cards[1]!).getByRole("button", { name: "Collapse diff" }),
  ).toBeTruthy();
  expect(screen.getByText("2 / 6")).toBeTruthy();
  fireEvent.scroll(root);
  expect(screen.getByText("2 / 6")).toBeTruthy();
  expect(screen.getAllByRole("article")[0]).toBe(cards[0]);
  expect(f.queries.getQueryData(["native", "diff", choices[1]])).toBeTruthy();
  expect(requested()).not.toContainEqual(choices[2]);
  const requestsBeforeScroll = requested().length;

  // A partial manual scroll updates the picker without snapping to the active header.
  root.scrollTop = 950;
  fireEvent.scroll(root);
  expect(
    screen.getByRole("button", { name: "Switch changed file" }).title,
  ).toBe("first.txt");
  expect(screen.getByText("4 / 6")).toBeTruthy();
  expect(root.scrollTop).toBe(950);
  expect(
    within(cards[3]!).getByRole("button", { name: "Expand diff" }),
  ).toBeTruthy();
  expect(requested()).toHaveLength(requestsBeforeScroll);
});

it("keeps a bounded diff window and preserves the reading position through distant jumps and window shifts", async () => {
  const f = fixture();
  const choices: DiffSelection[] = Array.from({ length: 200 }, (_, i) => ({
    repository_path: "/code",
    path: `file-${i + 1}.txt`,
    comparison: "branch",
  }));
  f.get.mockImplementation(async (_path, options) => {
    const { query } = (options as { params: { query: DiffSelection } }).params;
    return {
      data: { repository: { root: "/code" }, ...query, presentation: "binary" },
    };
  });
  const observedSelection = vi.fn();
  function Review() {
    const [selection, setSelection] = useState(choices[0]!);
    const [request, setRequest] = useState(0);
    const navigate = (next: DiffSelection) => {
      setSelection(next);
      setRequest((value) => value + 1);
    };
    return (
      <>
        <button onClick={() => navigate(choices[149]!)}>
          Jump to file 150
        </button>
        <button onClick={() => navigate(choices[199]!)}>
          Jump to file 200
        </button>
        <DiffView
          selection={selection}
          choices={choices}
          openFile={() => {}}
          navigationRequest={request}
          navigate={navigate}
          onVisibleChange={(next) => {
            observedSelection(next);
            setSelection(next);
          }}
        />
      </>
    );
  }
  render(<Review />, { wrapper: f.Wrapper });
  const card = (number: number) =>
    screen.queryByRole("article", {
      name: new RegExp(`^file-${number}\\.txt`),
    });
  const root = card(1)!.parentElement!;
  const height = 120;
  const top = 15;
  const viewportHeight = 360;
  const childHeight = (el: Element) => {
    if (el.tagName === "ARTICLE") return height;
    const inline = Number.parseFloat((el as HTMLElement).style.height || "");
    if (Number.isFinite(inline) && inline > 0) return inline;
    return viewportHeight - 48;
  };
  const sumHeight = (children: Element[]) =>
    children.reduce((total, el) => total + childHeight(el), 0);
  const bounded = () =>
    expect(screen.getAllByRole("article").length).toBeLessThanOrEqual(32);
  Object.defineProperties(root, {
    clientHeight: { get: () => viewportHeight },
    scrollHeight: { get: () => sumHeight(Array.from(root.children)) },
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      if (this.parentElement === root) {
        const children = Array.from(root.children);
        const idx = children.indexOf(this);
        const h = childHeight(this);
        return new DOMRect(
          0,
          top + sumHeight(children.slice(0, idx)) - root.scrollTop,
          500,
          h,
        );
      }
      return new DOMRect(0, top, 500, viewportHeight);
    },
  );
  bounded();
  expect(card(150)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Jump to file 150" }));
  bounded();
  expect(card(1)).toBeNull();
  expect(card(150)!.getBoundingClientRect().top).toBe(top);
  expect(screen.getByText("150 / 200")).toBeTruthy();
  await waitFor(() =>
    expect(within(card(150)!).getByText(/isn't UTF-8 text/)).toBeTruthy(),
  );
  expect(
    f.get.mock.calls.map(
      ([, options]) =>
        (options as { params: { query: DiffSelection } }).params.query.path,
    ),
  ).toEqual(["file-1.txt", "file-2.txt", "file-150.txt", "file-151.txt"]);

  // A fractional scroll event from navigation is not a user scroll. The next
  // real scroll is processed once, even when the window must prepend cards.
  root.scrollTop -= 0.5;
  fireEvent.scroll(root);
  expect(observedSelection).not.toHaveBeenCalled();
  expect(card(130)).toBeNull();
  const topSpacerBeforePrepend = childHeight(root.firstElementChild!);
  root.scrollTop = topSpacerBeforePrepend + 2 * height + 60;
  fireEvent.scroll(root);
  bounded();
  expect(card(130)).not.toBeNull();
  expect(card(144)!.getBoundingClientRect().top).toBe(top - 60);
  expect(screen.getByText("144 / 200")).toBeTruthy();

  const articlesBeforeAppend = screen.getAllByRole("article");
  const firstArticle = articlesBeforeAppend[0];
  const oldLastArticle = articlesBeforeAppend[articlesBeforeAppend.length - 1];
  const beforeEnd = articlesBeforeAppend[articlesBeforeAppend.length - 3]!;
  const beforeEndOffset =
    sumHeight(
      Array.from(root.children).slice(
        0,
        Array.from(root.children).indexOf(beforeEnd),
      ),
    ) + 30;
  root.scrollTop = beforeEndOffset;
  fireEvent.scroll(root);
  bounded();
  const articlesAfterAppend = screen.getAllByRole("article");
  expect(articlesAfterAppend[0]).not.toBe(firstArticle);
  expect(articlesAfterAppend[articlesAfterAppend.length - 1]).not.toBe(
    oldLastArticle,
  );
  expect(beforeEnd.getBoundingClientRect().top).toBe(top - 30);

  // Direct scrollbar jump to a distant offset repositions the window immediately.
  root.scrollTop = 10 * 180 + 10;
  fireEvent.scroll(root);
  bounded();
  expect(card(11)).not.toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Jump to file 200" }));
  expect(card(200)!.getBoundingClientRect().top).toBe(top);
  expect(screen.getByText("200 / 200")).toBeTruthy();
});

it("shows hunk navigation only for multi-hunk diffs and anchors a sticky card when collapsed", async () => {
  const f = fixture();
  const choices: DiffSelection[] = ["single.txt", "multi.txt", "third.txt"].map(
    (path) => ({
      repository_path: "/code",
      path,
      comparison: "staged",
    }),
  );
  f.get.mockImplementation(async (_path, options) => {
    const { query } = (options as { params: { query: DiffSelection } }).params;
    return {
      data: {
        repository: { root: "/code" },
        ...query,
        revision: "reviewed",
        presentation: "text",
        text:
          query.path === "multi.txt"
            ? "@@ -1 +1 @@\n-a\n+b\n@@ -20 +20 @@\n-c\n+d\n"
            : "@@ -1 +1 @@\n-old\n+new\n",
      },
    };
  });
  render(
    <DiffView selection={choices[0]!} choices={choices} openFile={vi.fn()} />,
    { wrapper: f.Wrapper },
  );
  const single = screen.getByRole("article", { name: /^single\.txt/ });
  const multi = screen.getByRole("article", { name: /^multi\.txt/ });
  await within(single).findByRole("region", { name: /Git patch/ });
  await within(multi).findByRole("region", { name: /Git patch/ });
  expect(
    within(single).queryByRole("button", { name: "Next change" }),
  ).toBeNull();
  expect(
    within(multi).getByRole("button", { name: "Next change" }),
  ).toBeTruthy();
  expect(
    within(multi).getByRole("button", { name: "Previous change" }),
  ).toBeTruthy();

  // Collapsing a card whose header is sticky (scrolled past top) aligns it back to top.
  const root = single.parentElement!;
  vi.spyOn(root, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0));
  vi.spyOn(single, "getBoundingClientRect").mockImplementation(
    () => new DOMRect(0, -root.scrollTop),
  );
  root.scrollTop = 260;
  fireEvent.click(
    within(single).getByRole("button", { name: "Collapse diff" }),
  );
  expect(root.scrollTop).toBe(0);
});

it("realigns the selected card when the pane reopens with the same navigation request", () => {
  const f = fixture();
  f.get.mockResolvedValue({ data: { presentation: "binary" } });
  const choices: DiffSelection[] = ["first", "second"].map((path) => ({
    repository_path: "/code",
    path,
    comparison: "staged",
  }));
  const pane = (visible: boolean) => (
    <aside hidden={!visible}>
      <DiffView
        selection={choices[1]!}
        choices={choices}
        navigationRequest={1}
        openFile={vi.fn()}
        visible={visible}
      />
    </aside>
  );
  const view = render(pane(true), { wrapper: f.Wrapper });
  const target = screen.getByRole("article", { name: /^second/ });
  const root = target.parentElement!;
  vi.spyOn(target, "getBoundingClientRect").mockImplementation(
    () => new DOMRect(0, 350 - root.scrollTop),
  );
  root.scrollTop = 350;
  view.rerender(pane(false));
  root.scrollTop = 0;
  fireEvent.scroll(root);
  view.rerender(pane(true));
  expect(root.scrollTop).toBe(350);
});

it("keeps the active card aligned when collapsing and expanding all diffs", () => {
  const f = fixture();
  f.get.mockResolvedValue({ data: { presentation: "binary" } });
  const choices: DiffSelection[] = Array.from({ length: 40 }, (_, i) => ({
    repository_path: "/code",
    path: `file-${i + 1}.txt`,
    comparison: "staged",
  }));
  function Review() {
    const [selection, setSelection] = useState(choices[0]!);
    return (
      <DiffView
        selection={selection}
        choices={choices}
        navigationRequest={1}
        openFile={vi.fn()}
        navigate={setSelection}
        onVisibleChange={setSelection}
      />
    );
  }
  render(<Review />, { wrapper: f.Wrapper });
  const target = screen.getByRole("article", { name: /^file-27\.txt/ });
  const root = target.parentElement!;
  const viewportHeight = 700;
  const cardHeight = (el: Element) => {
    if (el.tagName !== "ARTICLE") {
      const inline = Number.parseFloat((el as HTMLElement).style.height || "");
      return Number.isFinite(inline) && inline > 0 ? inline : viewportHeight;
    }
    const collapsed = el.querySelector('[aria-expanded="false"]');
    return collapsed ? 40 : 300;
  };
  const height = (cards: Element[]) =>
    cards.reduce((total, card) => total + cardHeight(card), 0);
  // A short window tail cannot align file 27 after collapsing. Model the
  // browser clamp and the room supplied by the true last card.
  let scrollTop = 0;
  Object.defineProperties(root, {
    clientHeight: { value: viewportHeight },
    scrollHeight: { get: () => height(Array.from(root.children)) },
    scrollTop: {
      get: () =>
        Math.max(0, Math.min(scrollTop, root.scrollHeight - viewportHeight)),
      set: (top: number) => {
        scrollTop = top;
      },
    },
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    function (this: HTMLElement) {
      if (this.parentElement !== root) return new DOMRect();
      const cards = Array.from(root.children);
      return new DOMRect(
        0,
        height(cards.slice(0, cards.indexOf(this))) - root.scrollTop,
      );
    },
  );
  root.scrollTop = 26 * 300 + 50;
  fireEvent.scroll(root);
  expect(screen.getByText("27 / 40")).toBeTruthy();
  for (const action of ["Collapse all", "Expand all"]) {
    fireEvent.click(screen.getByRole("button", { name: action }));
    expect(target.getBoundingClientRect().top).toBe(0);
    fireEvent.scroll(root);
    expect(screen.getByText("27 / 40")).toBeTruthy();
  }
});

it("keeps a filtered-out selection and captures its reviewed whole patch from the header", async () => {
  const f = fixture();
  const repository = { root: "/code", git_dir: "/code/.git", head_oid: "head" };
  const selection: DiffSelection = {
    repository_path: repository.root,
    path: "hidden.txt",
    comparison: "staged",
  };
  f.get.mockImplementation(async (_path, options) => ({
    data: {
      repository,
      ...(options as { params: { query: DiffSelection } }).params.query,
      revision: "reviewed-revision",
      presentation: "text",
      text: "@@ -1 +1 @@\n-old\n+new\n",
    },
  }));
  f.post.mockResolvedValue({ data: { attachment } });
  const choices: DiffSelection[] = [{ ...selection, path: "shown.txt" }];
  const navigate = vi.fn();
  const diffView = (threadId: string, choices?: DiffSelection[]) => (
    <DiffView
      selection={selection}
      choices={choices}
      threadId={threadId}
      navigationRequest={1}
      openFile={() => {}}
      showFilePicker={false}
      navigate={navigate}
    />
  );
  const view = render(diffView("thread-a"), { wrapper: f.Wrapper });
  const hidden = screen.getByRole("article", { name: /hidden\.txt/ });
  const capture = await within(hidden).findByRole("button", {
    name: "Add to chat",
  });
  expect(within(hidden).getByText("+1")).toBeTruthy();
  expect(within(hidden).getByText("−1")).toBeTruthy();
  fireEvent.click(capture);
  expect(await within(hidden).findByText("Added to chat.")).toBeTruthy();
  expect(f.post).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/host-git-captures",
    {
      params: { path: { thread_id: "thread-a" } },
      body: { ...selection, expected_revision: "reviewed-revision" },
    },
  );
  const root = hidden.parentElement!;
  vi.spyOn(hidden, "getBoundingClientRect").mockImplementation(
    () => new DOMRect(0, 350 - root.scrollTop),
  );
  view.rerender(diffView("thread_bot", choices));
  expect(root.scrollTop).toBe(350);
  expect(screen.getAllByRole("article")).toEqual([
    screen.getByRole("article", { name: /shown\.txt/ }),
    hidden,
  ]);
  expect(screen.getByText("2 / 2")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Collapse all" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Previous file" }));
  expect(navigate).toHaveBeenCalledExactlyOnceWith(choices[0]);
  expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull();
});

it("portals stream controls into the pane header host when the sidebar is visible and keeps header capture errors outside the sticky bar", async () => {
  const f = fixture();
  const choices: DiffSelection[] = ["a.txt", "b.txt"].map((path) => ({
    repository_path: "/code",
    path,
    comparison: "unstaged",
  }));
  f.get.mockImplementation(async (_path, options) => ({
    data: {
      repository: { root: "/code", git_dir: "/code/.git", head_oid: "head" },
      ...(options as { params: { query: DiffSelection } }).params.query,
      revision: "rev-1",
      presentation: "text",
      text: "@@ -1 +1 @@\n-old\n+new\n",
    },
  }));
  vi.spyOn(f.a, "synchronized", "get").mockReturnValue(false);
  function Review() {
    const [host, setHost] = useState<HTMLElement | null>(null);
    return (
      <>
        <header data-testid="pane-header-host" ref={setHost} />
        <DiffView
          selection={choices[0]!}
          choices={choices}
          threadId="thread-a"
          openFile={() => {}}
          navigate={vi.fn()}
          showFilePicker={false}
          toolbarHost={host}
        />
      </>
    );
  }
  render(<Review />, { wrapper: f.Wrapper });
  const host = screen.getByTestId("pane-header-host");
  expect(
    within(host).getByRole("button", { name: "Collapse all" }),
  ).toBeTruthy();
  expect(within(host).getByText("1 / 2")).toBeTruthy();
  const card = screen.getByRole("article", { name: /^a\.txt/ });
  const add = await within(card).findByRole("button", { name: "Add to chat" });
  fireEvent.click(add);
  const alert = await within(card).findByRole("alert");
  expect(alert.textContent).toContain("Reconnect the chat's shared input");
  // Error renders in its own row below the sticky header, not inside the header flex line.
  expect(add.closest("div")?.contains(alert)).toBe(false);
});

it("keeps a Split preference through a narrow pane without moving the selected card", async () => {
  const f = fixture();
  const selection: DiffSelection = {
    repository_path: "/code",
    path: "example.ts",
    comparison: "unstaged",
  };
  f.get.mockResolvedValue({
    data: {
      ...selection,
      repository: { root: "/code" },
      revision: "split-rev",
      presentation: "text",
      text: "@@ -1 +1 @@\n-const v = 1;\n+const v = 2;\n",
    },
  });
  type Measure = { target: Element; resize: ResizeObserverCallback };
  const measures: Measure[] = [];
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(private callback: ResizeObserverCallback) {}
      observe(target: Element) {
        measures.push({ target, resize: this.callback });
      }
      disconnect() {}
    },
  );
  const { container } = render(
    <DiffView selection={selection} openFile={vi.fn()} />,
    { wrapper: f.Wrapper },
  );
  await screen.findByRole("region", { name: /Git patch/ });
  const card = screen.getByRole("article", { name: /^example/ });
  const root = card.parentElement!;
  const resize = (width: number) => {
    const measure = measures.find((entry) => entry.target === root)!;
    act(() =>
      measure.resize(
        [
          { contentRect: new DOMRect(0, 0, width, 500) },
        ] as ResizeObserverEntry[],
        {} as ResizeObserver,
      ),
    );
  };
  const toggle = screen.getByRole("button", {
    name: "Split",
  }) as HTMLButtonElement;
  expect(toggle.disabled).toBe(true);
  expect(container.querySelector('[data-mode="unified"]')).not.toBeNull();
  resize(700);
  expect(toggle.disabled).toBe(false);
  fireEvent.click(toggle);
  expect(container.querySelector('[data-mode="split"]')).not.toBeNull();
  expect(localStorage.getItem("a13n-harness-ui.changes-diff-mode")).toBe(
    "split",
  );
  resize(699);
  expect(toggle.disabled).toBe(true);
  expect(container.querySelector('[data-mode="unified"]')).not.toBeNull();
  expect(localStorage.getItem("a13n-harness-ui.changes-diff-mode")).toBe(
    "split",
  );
  resize(750);
  expect(container.querySelector('[data-mode="split"]')).not.toBeNull();
  expect(screen.getByRole("article", { name: /^example/ })).toBe(card);
});

it("shows a bounded branch error without losing working-tree changes or claiming the worktree is clean", async () => {
  const f = fixture();
  const repository = {
    root: "/code",
    git_dir: "/code/.git",
    common_dir: "/code/.git",
    head_oid: "head",
    branch: "feature",
  };
  f.get.mockImplementation(async (path) => {
    if (path === "/api/status")
      return { data: { features: { host_git: true } } };
    if (path === "/api/host/git/repository")
      return { data: { state: "repository", repository } };
    return {
      data: {
        repository,
        revision: "status-version",
        next_offset: null,
        entries: [{ path: "local.txt", kind: "untracked" }],
        branch_error: "Git branch changes exceed 10000 entries.",
      },
    };
  });
  render(
    <Changes
      path={repository.root}
      selected={null}
      select={() => {}}
      openFile={() => {}}
    />,
    { wrapper: f.Wrapper },
  );
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Couldn't load committed changes",
  );
  expect(screen.getByRole("button", { name: /local\.txt/ })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Filter loaded changes by path"), {
    target: { value: "missing" },
  });
  expect(screen.queryByText("No loaded changes match this filter.")).toBeNull();
  expect(screen.queryByText("No changes in this worktree.")).toBeNull();
});

it("renders Changes in a compacted tree view by default, switches to list view, and keeps DiffView navigation in display order", async () => {
  const f = fixture();
  const repository = {
    root: "/code",
    git_dir: "/code/.git",
    common_dir: "/code/.git",
    head_oid: "head",
    branch: "feat/tree",
  };
  const statusEntries = [
    {
      path: "README.md",
      kind: "ordinary",
      index_status: ".",
      worktree_status: "M",
    },
    {
      path: "frontend/apps/a13n-harness-ui/src/native/changes.tsx",
      kind: "ordinary",
      index_status: ".",
      worktree_status: "M",
    },
    {
      path: "frontend/apps/a13n-harness-ui/src/native/renamed.tsx",
      original_path: "legacy/old.tsx",
      kind: "ordinary",
      index_status: ".",
      worktree_status: "R",
    },
  ];
  f.get.mockImplementation(async (path, options) => {
    if (path === "/api/status")
      return { data: { features: { host_git: true } } };
    if (path === "/api/host/git/repository")
      return { data: { state: "repository", repository } };
    if (path === "/api/host/git/status")
      return {
        data: {
          repository,
          revision: "status-version",
          next_offset: null,
          entries: statusEntries,
        },
      };
    const { query } = (options as { params: { query: DiffSelection } }).params;
    return { data: { repository, ...query, presentation: "binary" } };
  });
  function Review() {
    const [selection, setSelection] = useState<DiffSelection | null>(null);
    const [choices, setChoices] = useState<DiffSelection[]>([]);
    return (
      <>
        <Changes
          path={repository.root}
          selected={selection}
          select={setSelection}
          openFile={() => {}}
          onChoices={setChoices}
          scrollSelectionIntoView
        />
        {selection && (
          <DiffView
            selection={selection}
            choices={choices}
            openFile={() => {}}
            navigate={setSelection}
            showFilePicker={false}
          />
        )}
      </>
    );
  }
  render(<Review />, { wrapper: f.Wrapper });
  const user = userEvent.setup();

  const group = await screen.findByTitle("Index → worktree");
  expect(within(group).getByText("3")).toBeTruthy();

  // Single-child directory chain is compacted into one folder row.
  const compactedDir = screen.getByRole("button", {
    name: "frontend/apps/a13n-harness-ui/src/native",
  });
  expect(compactedDir.getAttribute("aria-expanded")).toBe("true");
  const movedButton = screen.getByRole("button", {
    name: /renamed\.tsx.*← legacy\/old\.tsx.*R/,
  });
  expect(movedButton.getAttribute("title")).toBe(
    "legacy/old.tsx → frontend/apps/a13n-harness-ui/src/native/renamed.tsx",
  );

  // Collapsing the folder hides its files, while filtering reveals matches.
  await user.click(compactedDir);
  expect(compactedDir.getAttribute("aria-expanded")).toBe("false");
  expect(
    screen.queryByRole("button", { name: /^changes\.tsx\s*M$/ }),
  ).toBeNull();

  const filter = screen.getByLabelText("Filter loaded changes by path");
  await user.type(filter, "changes");
  expect(
    screen.getByRole("button", { name: /^changes\.tsx\s*M$/ }),
  ).toBeTruthy();
  expect(within(group).getByText("1")).toBeTruthy();
  await user.clear(filter);
  // Clearing the filter restores the user's collapsed folder state.
  expect(
    screen.queryByRole("button", { name: /^changes\.tsx\s*M$/ }),
  ).toBeNull();

  // Clicking README.md in tree view is 3 / 3 (directories precede files).
  await user.click(screen.getByRole("button", { name: /^README\.md\s*M$/ }));
  expect(screen.getByText("3 / 3")).toBeTruthy();

  // Previous file navigates to renamed.tsx and expands its collapsed ancestor.
  await user.click(screen.getByRole("button", { name: "Previous file" }));
  await waitFor(() => expect(screen.getByText("2 / 3")).toBeTruthy());
  expect(
    screen
      .getByRole("button", { name: "frontend/apps/a13n-harness-ui/src/native" })
      .getAttribute("aria-expanded"),
  ).toBe("true");

  // Switching to list view renders flat relative paths and updates navigation order.
  await user.click(screen.getByRole("button", { name: "Change filters" }));
  await user.click(
    await screen.findByRole("menuitemradio", { name: "List view" }),
  );
  expect(localStorage.getItem("a13n-harness-ui.changes-view")).toBe("list");
  expect(
    screen.queryByRole("button", {
      name: "frontend/apps/a13n-harness-ui/src/native",
    }),
  ).toBeNull();
  expect(
    screen.getByRole("button", {
      name: /^frontend\/apps\/a13n-harness-ui\/src\/native\/changes\.tsx\s*M$/,
    }),
  ).toBeTruthy();
  // In list view, README.md is first so renamed.tsx becomes 3 / 3.
  expect(screen.getByText("3 / 3")).toBeTruthy();
  const label = within(
    screen.getByRole("region", { name: "Reviewed Git diff" }),
  ).getByTitle("frontend/apps/a13n-harness-ui/src/native/renamed.tsx");
  expect(within(label).getByText("renamed.tsx")).toBeTruthy();
  expect(
    within(label).getByText("frontend/apps/a13n-harness-ui/src/native"),
  ).toBeTruthy();

  const changesRow = screen.getByRole("button", {
    name: /^frontend\/apps\/a13n-harness-ui\/src\/native\/changes\.tsx\s*M$/,
  });
  const scroll = vi.fn();
  changesRow.scrollIntoView = scroll;
  const previous = screen.getByRole("button", { name: "Previous file" });
  await user.click(previous);
  expect(scroll).toHaveBeenCalledWith({ block: "nearest" });
  expect(document.activeElement).toBe(previous);
});

it("restores the default collapse of a large committed group after filtering", async () => {
  const f = fixture();
  const repository = {
    root: "/code",
    git_dir: "/code/.git",
    common_dir: "/code/.git",
    head_oid: "head",
    branch: "feature",
  };
  f.get.mockImplementation(async (path) => {
    if (path === "/api/status")
      return { data: { features: { host_git: true } } };
    if (path === "/api/host/git/repository")
      return { data: { state: "repository", repository } };
    return {
      data: {
        repository,
        revision: "head",
        next_offset: null,
        entries: [
          {
            path: "work.ts",
            kind: "ordinary",
            index_status: ".",
            worktree_status: "M",
          },
        ],
        branch_entries: Array.from({ length: 51 }, (_, i) => ({
          path: `src/change-${i}.ts`,
          status: "M",
        })),
      },
    };
  });
  render(
    <Changes
      path="/code"
      selected={null}
      openFile={() => {}}
      select={() => {}}
    />,
    { wrapper: f.Wrapper },
  );
  const user = userEvent.setup();
  const group = await screen.findByText("Committed");
  const details = group.closest("details")!;
  const filter = screen.getByRole("searchbox", {
    name: "Filter loaded changes by path",
  });
  expect(details.open).toBe(false);
  expect(screen.queryByText("change-50.ts")).toBeNull();

  await user.type(filter, "change-50.ts");
  expect(details.open).toBe(true);
  expect(screen.getByText("change-50.ts")).toBeTruthy();
  await user.click(group);
  expect(details.open).toBe(false);
  expect(screen.queryByText("change-50.ts")).toBeNull();
  await user.click(group);
  expect(details.open).toBe(true);

  await user.clear(filter);
  expect(details.open).toBe(false);
  expect(screen.queryByText("change-50.ts")).toBeNull();
});

it("keeps the review sequence when filtering the picker and restores focus in a collapsed group", async () => {
  const f = fixture();
  const repoFor = (root: string) => ({
    root,
    git_dir: `${root}/.git`,
    common_dir: `${root}/.git`,
    head_oid: "head",
    branch: "main",
  });
  f.get.mockImplementation(async (path, options) => {
    const query = (
      options as {
        params?: { query?: { path?: string; repository_path?: string } };
      }
    )?.params?.query;
    if (path === "/api/status")
      return { data: { features: { host_git: true } } };
    if (path === "/api/host/git/repository") {
      const root = query?.path ?? "/repo-a";
      return { data: { state: "repository", repository: repoFor(root) } };
    }
    if (path === "/api/host/git/status") {
      const root = query?.path ?? "/repo-a";
      return {
        data: {
          repository: repoFor(root),
          revision: `status-${root}`,
          next_offset: null,
          entries: [
            {
              path: "src/alpha.ts",
              kind: "ordinary",
              index_status: ".",
              worktree_status: "M",
            },
            {
              path: "docs/guide.md",
              kind: "ordinary",
              index_status: ".",
              worktree_status: "M",
            },
            {
              path: "notes.md",
              kind: "untracked",
            },
          ],
        },
      };
    }
    const diffQuery = (options as { params: { query: DiffSelection } }).params
      .query;
    return {
      data: {
        repository: repoFor(diffQuery.repository_path),
        ...diffQuery,
        presentation: "binary",
      },
    };
  });

  function Harness() {
    const [repoPath, setRepoPath] = useState("/repo-a");
    const [selected, setSelected] = useState<DiffSelection | null>(null);
    const [lastSelected, setLastSelected] = useState<DiffSelection | null>(
      null,
    );
    const [choices, setChoices] = useState<DiffSelection[]>([]);
    const [showingDiff, setShowingDiff] = useState(false);
    const [returnRequest, setReturnRequest] = useState(0);
    return (
      <>
        <button
          type="button"
          onClick={() =>
            setRepoPath((current) =>
              current === "/repo-a" ? "/repo-b" : "/repo-a",
            )
          }
        >
          Switch repo
        </button>
        {showingDiff && selected && (
          <>
            <button
              type="button"
              onClick={() => {
                setSelected(null);
                setShowingDiff(false);
                setReturnRequest((request) => request + 1);
              }}
            >
              Back to changes
            </button>
            <DiffView
              selection={selected}
              choices={choices}
              openFile={() => {}}
              navigate={(next: DiffSelection, nextChoices = choices) => {
                setSelected(next);
                setLastSelected(next);
                setChoices(nextChoices);
              }}
            />
          </>
        )}
        <div hidden={showingDiff} data-pane="changes">
          <Changes
            path={repoPath}
            selected={selected}
            highlighted={lastSelected}
            returnRequest={returnRequest}
            onChoices={setChoices}
            select={(next, nextChoices) => {
              setSelected(next);
              if (next) {
                setLastSelected(next);
                setShowingDiff(true);
              }
              if (nextChoices) setChoices(nextChoices);
            }}
            openFile={() => {}}
          />
        </div>
      </>
    );
  }

  render(<Harness />, { wrapper: f.Wrapper });
  const user = userEvent.setup();

  // Collapse "src" in /repo-a, then switch to /repo-b: "src" stays expanded in /repo-b.
  const srcDirA = await screen.findByRole("button", { name: "src" });
  await user.click(srcDirA);
  expect(srcDirA.getAttribute("aria-expanded")).toBe("false");

  await user.click(screen.getByRole("button", { name: "Switch repo" }));
  const srcDirB = await screen.findByRole("button", { name: "src" });
  expect(srcDirB.getAttribute("aria-expanded")).toBe("true");
  expect(screen.getByRole("button", { name: /^alpha\.ts\s*M$/ })).toBeTruthy();

  const untracked = screen.getByText("Untracked");
  await user.click(untracked);
  expect(
    screen.queryByRole("button", { name: /^notes\.md\s*New$/ }),
  ).toBeNull();

  const panelFilter = screen.getByRole("searchbox", {
    name: "Filter loaded changes by path",
  });
  await user.type(panelFilter, ".");
  expect(
    screen.getByRole("button", { name: /^notes\.md\s*New$/ }),
  ).toBeTruthy();
  await user.click(untracked);
  expect(
    screen.queryByRole("button", { name: /^notes\.md\s*New$/ }),
  ).toBeNull();

  await user.click(screen.getByRole("button", { name: /^guide\.md\s*M$/ }));
  expect(screen.getByText("1 / 3")).toBeTruthy();

  const picker = screen.getByRole("button", { name: "Switch changed file" });
  expect(picker.getAttribute("title")).toBe("docs/guide.md");
  expect(within(picker).getByText("guide.md")).toBeTruthy();
  expect(within(picker).getByText("docs")).toBeTruthy();
  await user.click(picker);
  const pickerFilter = screen.getByRole("searchbox", {
    name: "Filter loaded changes by path",
  });
  await waitFor(() => expect(document.activeElement).toBe(pickerFilter));
  await user.type(pickerFilter, "alpha");
  expect(screen.queryByRole("button", { name: /^guide\.md\s*M$/ })).toBeNull();
  await user.click(screen.getByRole("button", { name: /^alpha\.ts\s*M$/ }));
  expect(screen.getByText("2 / 3")).toBeTruthy();

  await user.click(screen.getByRole("button", { name: "Next file" }));
  expect(screen.getByText("3 / 3")).toBeTruthy();
  // Returning to the list reveals and focuses the selected file in the collapsed group.
  await user.click(screen.getByRole("button", { name: "Back to changes" }));
  const returnedRow = screen.getByRole("button", { name: /^notes\.md\s*New$/ });
  expect(returnedRow.getAttribute("data-selected-change")).toBe("true");
  expect(document.activeElement).toBe(returnedRow);
  await user.clear(panelFilter);
  expect(screen.getByRole("button", { name: /^notes\.md\s*New$/ })).toBe(
    returnedRow,
  );
});

it("captures the whole file when editor line numbers cannot represent its separators", async () => {
  const f = fixture();
  f.post.mockResolvedValue({ data: { attachment } });
  render(
    <CaptureContext
      source={{ file: { ...file, text: "first\fcontinued\nsecond\n" } }}
      threadId="thread-a"
      selection={{ start_line: 2, end_line: 2 }}
    />,
    { wrapper: f.Wrapper },
  );
  fireEvent.click(screen.getByRole("button", { name: "Add to chat" }));
  await waitFor(() => expect(f.post).toHaveBeenCalled());
  expect(f.post.mock.calls[0][1].body).toEqual({
    path: "/code/file.txt",
    expected_revision: "first",
  });
});

it.each(["/code", "C:\\code"])(
  "renames and moves within %s using the inspected revision",
  async (directory) => {
    const f = fixture();
    const sep = directory.startsWith("C:") ? "\\" : "/";
    const entry = { ...file.entry, path: `${directory}${sep}file.txt` };
    f.post.mockResolvedValue({ data: {} });
    const done = vi.fn();
    render(
      <FileOperation
        operation={{ kind: "move", entry }}
        refresh={vi.fn()}
        done={done}
      />,
      { wrapper: f.Wrapper },
    );
    const nameInput = screen.getByLabelText("Name") as HTMLInputElement;
    fireEvent.focus(nameInput);
    expect(nameInput.selectionStart).toBe(0);
    expect(nameInput.selectionEnd).toBe(4);
    const save = screen.getByRole("button", { name: "Save" });
    expect((save as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Name"), {
      target: { value: "renamed.txt" },
    });
    fireEvent.click(screen.getByText("Folder - code"));
    fireEvent.change(screen.getByLabelText("Destination folder"), {
      target: { value: `${directory}${sep}archive` },
    });
    fireEvent.click(save);
    await waitFor(() =>
      expect(done).toHaveBeenCalledWith(
        `${directory}${sep}archive${sep}renamed.txt`,
      ),
    );
    expect(f.post).toHaveBeenCalledWith("/api/host/files/move", {
      body: {
        path: entry.path,
        destination: `${directory}${sep}archive${sep}renamed.txt`,
        expected_revision: "first",
      },
    });
  },
);

it("raw replacement uses the inspected revision and does not replay an unknown write", async () => {
  const f = fixture();
  const refresh = vi.fn(),
    done = vi.fn();
  vi.mocked(f.transport.fetch).mockRejectedValue(
    new TypeError("Response lost"),
  );
  render(
    <FileOperation
      operation={{ kind: "replace", entry: file.entry }}
      refresh={refresh}
      done={done}
    />,
    { wrapper: f.Wrapper },
  );
  fireEvent.change(screen.getByLabelText("Upload file (up to 10 MiB)"), {
    target: { files: [new File(["new bytes"], "new.bin")] },
  });
  fireEvent.click(screen.getByText("Replace file"));
  await screen.findByText("Response lost");
  expect(f.transport.fetch).toHaveBeenCalledWith(
    "/api/host/files/content?path=%2Fcode%2Ffile.txt&expected_revision=first",
    expect.objectContaining({ method: "PUT" }),
  );
  expect(refresh).toHaveBeenCalledOnce();
  expect(done).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Replace file"));
  expect(f.transport.fetch).toHaveBeenCalledOnce();
});

it("adds the exact editor selection in one deliberate action without sending a message", async () => {
  const f = fixture();
  f.post.mockResolvedValue({ data: { attachment } });
  render(
    <CaptureContext
      source={{ file }}
      threadId="thread-a"
      selection={{ start_line: 2, end_line: 3 }}
    />,
    { wrapper: f.Wrapper },
  );
  expect(f.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Add to chat" }));
  await waitFor(() =>
    expect(values(f.a.doc).attachment_ids).toEqual([attachment.attachment_id]),
  );
  expect(f.post.mock.calls).toEqual([
    [
      "/api/threads/{thread_id}/host-file-captures",
      {
        params: { path: { thread_id: "thread-a" } },
        body: {
          path: "/code/file.txt",
          expected_revision: "first",
          start_line: 2,
          end_line: 3,
        },
      },
    ],
  ]);
});

it("switches file-operation language without losing the destination or changing request paths", async () => {
  const f = fixture();
  const user = userEvent.setup();
  f.post.mockResolvedValue({ data: {} });
  render(
    <FileOperation
      operation={{ kind: "move", entry: file.entry }}
      refresh={vi.fn()}
      done={vi.fn()}
    />,
    { wrapper: f.Wrapper },
  );
  await user.clear(screen.getByLabelText("Name"));
  await user.type(screen.getByLabelText("Name"), "raw-file.txt");
  await act(() => i18n.changeLanguage("zh-CN"));
  expect((screen.getByLabelText("名称") as HTMLInputElement).value).toBe(
    "raw-file.txt",
  );
  await user.click(screen.getByRole("button", { name: "保存" }));
  await waitFor(() =>
    expect(f.post).toHaveBeenCalledWith("/api/host/files/move", {
      body: {
        path: file.entry.path,
        destination: "/code/raw-file.txt",
        expected_revision: file.entry.revision,
      },
    }),
  );
  await act(() => i18n.changeLanguage("en"));
});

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
import { Changes, DiffView, type DiffSelection } from "./changes";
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
  fireEvent.click(screen.getByText("Add to message"));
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
  fireEvent.click(screen.getByText("Add to message"));
  await screen.findByText("Source changed; refresh.");
  expect(values(f.a.doc).attachment_ids).toEqual([]);
  f.post.mockImplementation(async () => {
    f.a.draftId = "replacement";
    return { data: { attachment } };
  });
  fireEvent.click(screen.getByText("Add to message"));
  await screen.findByText(/shared draft changed/);
  expect(values(f.a.doc).attachment_ids).toEqual([]);
});
it("range inputs validate before HTTP and preserve exact one-based endpoints", async () => {
  const f = fixture();
  f.post.mockResolvedValue({ data: { attachment } });
  render(<CaptureContext source={{ file }} threadId="thread-a" />, {
    wrapper: f.Wrapper,
  });
  fireEvent.click(screen.getByLabelText("Choose line range"));
  fireEvent.click(screen.getByText("Attach selection"));
  await screen.findByText(/Enter start and end line numbers/);
  expect(f.post).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("First line"), {
    target: { value: "2" },
  });
  fireEvent.click(screen.getByText("Attach selection"));
  await screen.findByText(/Enter start and end line numbers/);
  expect(f.post).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Last line (inclusive)"), {
    target: { value: "3" },
  });
  fireEvent.click(screen.getByText("Attach selection"));
  await waitFor(() =>
    expect(f.post).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        body: expect.objectContaining({ start_line: 2, end_line: 3 }),
      }),
    ),
  );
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

it("nonstandard source separators offer only explicit whole-source capture, for Files and Changes", async () => {
  const f = fixture();
  f.post.mockResolvedValue({ data: { attachment } });
  const view = render(
    <CaptureContext
      source={{ file: { ...file, text: "first\fcontinued\nsecond\n" } }}
      threadId="thread-a"
      selection={{ start_line: 2, end_line: 2 }}
    />,
    { wrapper: f.Wrapper },
  );
  expect(screen.queryByLabelText("Choose line range")).toBeNull();
  expect(screen.queryByText("Attach selection")).toBeNull();
  expect(screen.getByText(/unusual line breaks/)).toBeTruthy();
  fireEvent.click(screen.getByText("Add to message"));
  await waitFor(() => expect(f.post).toHaveBeenCalled());
  expect(f.post.mock.calls[0][1].body.start_line).toBeUndefined();
  const diff: Schema<"GitDiff"> = {
    repository: {
      root: "/code",
      git_dir: "/code/.git",
      common_dir: "/code/.git",
      head_oid: "head",
      branch: "main",
    },
    path: "file.txt",
    comparison: "unstaged",
    index_revision: "index",
    revision: "diff",
    presentation: "text",
    text: "@@ -1 +1 @@\n+a\u2028b\n",
  };
  view.rerender(
    <CaptureContext
      source={{ diff }}
      threadId="thread-a"
      selection={{ start_line: 2, end_line: 2 }}
    />,
  );
  expect(screen.queryByLabelText("Choose line range")).toBeNull();
  expect(screen.queryByText("Attach selection")).toBeNull();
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
  fireEvent.click(screen.getByRole("button", { name: "Attach selection" }));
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

it("keeps capture range and local error while switching languages", async () => {
  const f = fixture();
  await i18n.changeLanguage("en");
  render(<CaptureContext source={{ file }} threadId="thread-a" />, {
    wrapper: f.Wrapper,
  });
  fireEvent.click(screen.getByLabelText("Choose line range"));
  fireEvent.change(screen.getByLabelText("First line"), {
    target: { value: "2" },
  });
  fireEvent.click(screen.getByText("Attach selection"));
  await screen.findByText(/Enter start and end line numbers/);
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(screen.getByText(/请输入从 1 开始的起止行号/)).toBeTruthy();
  expect((screen.getByLabelText("首行") as HTMLInputElement).value).toBe("2");
  expect(f.post).not.toHaveBeenCalled();
  await act(() => i18n.changeLanguage("en"));
  expect(screen.getByText(/Enter start and end line numbers/)).toBeTruthy();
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

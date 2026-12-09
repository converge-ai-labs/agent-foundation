// @vitest-environment jsdom
import { createPortal } from "react-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  useContext,
  useEffect,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { ReturnToChat } from "./capture";
import { ToolCall } from "../conversations/tool-call";
import { MessageText } from "../conversations/message-text";
import {
  cleanup,
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useNavigate, useLocation } from "react-router";
import { TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import { appTabSearch } from "./workspace-tabs";
import {
  RegisterNativeAppActions,
  ReportNativeAppTab,
  type NativeAppActions,
} from "../app-plugins/host-scope";
import { NativeWorkspace } from "./workspace";
import { DebugProvider } from "../shell/debug";
import { FileBuffers, joinPath } from "./buffer";
import {
  WorkbenchShortcutsContext,
  type WorkbenchShortcuts,
} from "../shell/workbench-shortcuts";

const live = vi.hoisted(() => ({
  display: {
    browserActivityRunId: undefined as string | undefined,
    blocks: new Map(),
    children: new Map(),
    processes: { background: [] },
  },
  listeners: new Set<() => void>(),
}));
vi.mock("../conversations/live-threads", () => ({
  useLiveThread: () => {
    useSyncExternalStore(
      (listener) => {
        live.listeners.add(listener);
        return () => live.listeners.delete(listener);
      },
      () => live.display.browserActivityRunId,
    );
    return live;
  },
}));
function browserActivity(runId: string) {
  act(() => {
    live.display.browserActivityRunId = runId;
    live.listeners.forEach((listener) => listener());
  });
}
vi.mock("./files", () => ({
  Files: ({
    path,
    directory,
    open,
  }: {
    path: string;
    directory: string;
    open: (path: string) => void;
  }) => (
    <div>
      <p>Folder {directory}</p>
      <p>Selected {path}</p>
      <button onClick={() => open("/native/second.txt")}>
        Open second file
      </button>
      <button onClick={() => open(joinPath(directory, "nested"))}>
        Open child folder
      </button>
    </div>
  ),
}));
vi.mock("./file-view", () => ({
  FileView: ({
    path,
    lineJump,
    anchorJump,
    toolbarHost,
    detailsHost,
  }: {
    path: string;
    lineJump?: { line: number };
    anchorJump?: { anchor: string };
    toolbarHost?: HTMLElement | null;
    detailsHost?: HTMLElement | null;
  }) => (
    <>
      <p>Editor {path}</p>
      {toolbarHost &&
        createPortal(<button>File toolbar action</button>, toolbarHost)}
      {detailsHost && createPortal(<button>File details</button>, detailsHost)}
      {lineJump && <p>Jump to line {lineJump.line}</p>}
      {anchorJump && <p>Jump to heading {anchorJump.anchor}</p>}
    </>
  ),
}));
vi.mock("./diff-stream", () => ({
  DiffView: ({
    selection,
    openFile,
    showFilePicker,
    onVisibleChange,
    navigationRequest,
    toolbarHost,
  }: {
    selection: { path: string };
    openFile: (path: string) => void;
    showFilePicker?: boolean;
    onVisibleChange?: (selection: {
      repository_path: string;
      path: string;
      comparison: "unstaged";
    }) => void;
    navigationRequest?: number;
    toolbarHost?: HTMLElement | null;
  }) => (
    <div
      data-testid="mock-diff-view"
      data-picker={String(!!showFilePicker)}
      data-navigation-request={navigationRequest}
      data-toolbar-host={String(!!toolbarHost)}
    >
      <p>Patch {selection.path}</p>
      <button
        onClick={() =>
          onVisibleChange?.({
            repository_path: "/native",
            path: "first.txt",
            comparison: "unstaged",
          })
        }
      >
        Scroll to first diff
      </button>
      <button onClick={() => openFile("/native/deleted.txt")}>
        Open diff file
      </button>
    </div>
  ),
}));
vi.mock("./changes", () => ({
  Changes: ({
    path,
    selected,
    highlighted,
    select,
    onChoices,
  }: {
    path: string;
    selected: { path: string } | null;
    highlighted?: { path: string } | null;
    select: (value: unknown) => void;
    onChoices?: (choices: unknown[]) => void;
  }) => (
    <div data-testid="mock-changes" data-highlighted={highlighted?.path ?? ""}>
      <p>
        Repository {path} - Diff {selected?.path}
      </p>
      <button
        onClick={() =>
          select({
            repository_path: "/native",
            path: "second.txt",
            comparison: "staged",
          })
        }
      >
        Select staged diff
      </button>
      <button
        onClick={() =>
          onChoices?.([
            {
              repository_path: path,
              path: "first.txt",
              comparison: "unstaged",
            },
            {
              repository_path: path,
              path: "second.txt",
              comparison: "staged",
            },
          ])
        }
      >
        Publish choices
      </button>
    </div>
  ),
}));
vi.mock("./terminal", () => ({
  TerminalPanel: ({
    visible,
    directory,
    projectId,
    selected,
    select,
    onActive,
    request,
  }: {
    request?: { cwd: string; projectId: string };
    visible: boolean;
    directory: string;
    projectId: string;
    selected: string;
    select: (id: string) => void;
    onActive: (id: string) => void;
  }) => {
    useEffect(() => {
      onActive(
        visible && projectId && selected === "terminal-current" ? selected : "",
      );
    }, [visible, projectId, selected, onActive]);
    return (
      <section aria-label="Terminal panel" hidden={!visible}>
        <p>
          Terminal context {projectId} - {directory}
        </p>
        {request && (
          <p>
            New terminal request {request.projectId} - {request.cwd}
          </p>
        )}
        <button onClick={() => select("")}>Close selected terminal</button>
      </section>
    );
  },
}));
let chatConfiguration: Partial<Schema<"ThreadConfigurationView">>;
let botHasThread: boolean;
beforeEach(() => {
  chatConfiguration = {};
  botHasThread = false;
  Object.defineProperty(Element.prototype, "getAnimations", {
    configurable: true,
    value: () => [],
  });
  // Resource interaction tests start with an explicitly opened supporting panel.
  for (const chat of ["current", "other", "new"]) {
    localStorage.setItem(`a13n-harness-ui.native-panel.${chat}`, "open");
  }
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
  delete document.documentElement.dataset.debug;
  live.display.browserActivityRunId = undefined;
});
const remoteBindings: Schema<"EnvironmentBindingSelection">[] = [
  { alias: "build", device_id: "device-build", working_directory: "/build" },
  { alias: "test", device_id: "device-test", working_directory: "/test" },
];
const remoteObservations = remoteBindings.map(({ device_id, alias }) => ({
  id: device_id,
  name: alias,
  transport: "http",
  status: "waiting",
  roots: [],
}));

function setup(
  initial: string,
  sharing = true,
  metadata?: Promise<{ data: { kind: string } }>,
  currentProject: string | null = "project-one",
  otherProject: string | null = currentProject,
  currentRoots: string[] = ["/native"],
  content?: ReactNode,
  buffers = new Map(),
  shortcuts?: Partial<WorkbenchShortcuts>,
  links: Schema<"ThreadLinksView"> = {
    worktrees: [],
    urls: [],
    worktree_mode_available: false,
  },
  threadRole?: Schema<"ThreadSummary">["role"],
  narrow = false,
) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: narrow && /max-width/.test(query),
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      disconnect() {}
    },
  );
  const focus = vi.fn();
  const get = vi.fn(
    async (
      url: string,
      options?: {
        params?: {
          path?: { thread_id?: string; target_id?: string };
          query?: { path?: string };
        };
      },
    ) =>
      url.endsWith("/work")
        ? {
            data: {
              tasks: { total: 0, available: true, page: { tasks: [] } },
              notes: { total: 0, available: true, page: { notes: [] } },
            },
          }
        : url.endsWith("/children")
          ? { data: { executions: [], total: 0 } }
          : url.endsWith("/tool-executions")
            ? { data: [] }
            : url.endsWith("/transcript")
              ? { data: { entries: [], turns: [], total: 0 } }
              : url === "/api/host/files/metadata" && metadata
                ? metadata
                : {
                    data:
                      url === "/api/status"
                        ? {
                            features: {
                              host_files: sharing,
                              host_git: sharing,
                              host_terminal: sharing,
                              browser: sharing,
                            },
                          }
                        : url === "/api/projects"
                          ? [
                              {
                                project_id: "project-unrelated",
                                name: "Unrelated",
                                roots: ["/unrelated"],
                              },
                              {
                                project_id: "project-one",
                                name: "Current project",
                                defaults: {
                                  environment_bindings: remoteBindings,
                                },
                                roots: initial.startsWith("/threads/")
                                  ? ["/changed-project-root"]
                                  : currentRoots,
                              },
                              {
                                project_id: "project-two",
                                name: "Other project",
                                roots: ["/other"],
                              },
                            ]
                          : url === "/api/bot"
                            ? {
                                available: true,
                                thread: botHasThread
                                  ? { thread_id: "thread_bot" }
                                  : undefined,
                                state: { activated: false, paused: false },
                                messages: [],
                                inputs: [],
                              }
                            : url === "/api/threads/{thread_id}"
                              ? {
                                  thread: {
                                    title: "Current chat",
                                    role: threadRole,
                                    coordinator_thread_id:
                                      threadRole === "worker"
                                        ? "owner"
                                        : undefined,
                                    configuration: {
                                      agent_source: {
                                        kind: "agent",
                                        id: "agent-main",
                                      },
                                      local_roots:
                                        options?.params?.path?.thread_id ===
                                        "other"
                                          ? otherProject === "project-two"
                                            ? ["/other"]
                                            : currentRoots
                                          : currentProject
                                            ? currentRoots
                                            : [],
                                      project_id:
                                        options?.params?.path?.thread_id ===
                                        "other"
                                          ? otherProject
                                          : currentProject,
                                      ...chatConfiguration,
                                    },
                                  },
                                }
                              : {
                                  kind: options?.params?.query?.path?.match(
                                    /\.(?:txt|md)$/,
                                  )
                                    ? "file"
                                    : "directory",
                                },
                  },
  );
  const removeLink = vi.fn(async () => {
    links = { ...links, urls: [] };
    return { response: new Response(null, { status: 204 }) };
  });
  const post = vi.fn();
  const transport = {
    client: {
      POST: post,
      GET: async (url: string, options?: Parameters<typeof get>[1]) => {
        if (url === "/api/threads/{thread_id}/links") return { data: links };
        if (url === "/api/environment-monitoring")
          return { data: { environments: remoteObservations, omitted: 0 } };
        if (url === "/api/environment-monitoring/{target_id}")
          return {
            data: {
              environment: remoteObservations.find(
                ({ id }) => id === options?.params?.path?.target_id,
              ),
              history: [],
            },
          };
        return get(url, options);
      },
      DELETE: removeLink,
    },
  } as unknown as Transport;
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  function Page() {
    const navigate = useNavigate();
    const location = useLocation();
    return (
      <>
        <NativeWorkspace onFocus={focus} unauthorized={vi.fn()}>
          <p
            data-testid="chat"
            data-location={location.pathname + location.search}
          >
            Chat remains mounted {location.pathname}
          </p>
          {content}
        </NativeWorkspace>
        <button
          onClick={() =>
            navigate(
              "/threads/current?native=changes&native_path=%2Fother-repository",
            )
          }
        >
          Open peer repository
        </button>
        <button onClick={() => navigate("/new")}>New chat</button>
        <button onClick={() => navigate("/threads/other")}>Another chat</button>
        <button onClick={() => navigate("/threads/current")}>
          Current chat
        </button>
        <button onClick={() => navigate({ ...location, hash: "#L5" })}>
          Change URL fragment to line five
        </button>
        <button
          onClick={() =>
            navigate("/settings/source?path=agents%2Ffixture.yaml")
          }
        >
          Open peer resource
        </button>
        <button
          onClick={() =>
            navigate(
              "/threads/current?native=changes&native_path=%2Fother-repository&diff_path=reviewed.txt&comparison=staged",
            )
          }
        >
          Open peer diff
        </button>
      </>
    );
  }
  let nativeActions: NativeAppActions | undefined;
  function registerNativeActions(actions: NativeAppActions) {
    nativeActions = actions;
    return () => {
      nativeActions = undefined;
    };
  }
  const activeTab = vi.fn();
  render(
    <MemoryRouter initialEntries={[initial]}>
      <QueryClientProvider client={queries}>
        <TransportContext value={transport}>
          <FileBuffers value={buffers}>
            <WorkbenchShortcutsContext value={shortcuts}>
              <RegisterNativeAppActions value={registerNativeActions}>
                <ReportNativeAppTab value={activeTab}>
                  <DebugProvider>
                    <Page />
                  </DebugProvider>
                </ReportNativeAppTab>
              </RegisterNativeAppActions>
            </WorkbenchShortcutsContext>
          </FileBuffers>
        </TransportContext>
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return { focus, get, post, queries, removeLink, nativeActions, activeTab };
}

it.each([
  ["test", "device-test"],
  ["workspace", "device-build"],
])(
  "shows a Monitor in the chat header with default alias %s and selects %s",
  async (defaultEnvironment, deviceId) => {
    chatConfiguration = {
      environment_bindings: remoteBindings,
      default_environment: defaultEnvironment,
    };
    const { get } = setup("/threads/current");
    const heading = await screen.findByRole("heading", {
      name: "Current chat",
    });
    const monitor = within(heading.closest("header")!).getByRole("button", {
      name: "Environment monitor",
    });
    expect(document.documentElement.hasAttribute("data-debug")).toBe(false);
    expect(
      screen.getAllByRole("button", { name: "Environment monitor" }),
    ).toEqual([monitor]);
    fireEvent.click(monitor);
    const dialog = await screen.findByRole("dialog", {
      name: "Environment monitor",
    });
    const device = await within(dialog).findByRole<HTMLSelectElement>(
      "combobox",
      { name: "Device" },
    );
    expect(device.value).toBe(deviceId);
    await within(dialog).findByText("Waiting for a sample");
    expect(
      get.mock.calls.some(
        ([path]) => path === "/api/threads/{thread_id}/configuration",
      ),
    ).toBe(false);
  },
);

it("has no Monitor in a local-only chat or its supporting panel even in Debug mode", async () => {
  localStorage.setItem("a13n-harness-ui.debug", "on");
  setup("/threads/current");
  await screen.findByRole("heading", { name: "Current chat" });
  await screen.findByRole("navigation", { name: "Workbench views" });
  expect(document.documentElement.hasAttribute("data-debug")).toBe(true);
  expect(
    screen.queryByRole("button", { name: "Environment monitor" }),
  ).toBeNull();
});

it("ignores remote binding metadata for a local ACP chat", async () => {
  chatConfiguration = {
    agent_source: { kind: "acp_agent", id: "agent-acp" },
    environment_bindings: remoteBindings,
  };
  setup("/threads/current");
  await screen.findByRole("heading", { name: "Current chat" });
  expect(
    screen.queryByRole("button", { name: "Environment monitor" }),
  ).toBeNull();
});

it("does not monitor Project defaults before a chat exists", async () => {
  setup("/new?project=project-one");
  await screen.findByText("Current project");
  expect(
    screen.queryByRole("button", { name: "Environment monitor" }),
  ).toBeNull();
});

it("does not offer a Monitor for Bot's local workspace when other Projects have remote bindings", async () => {
  botHasThread = true;
  const { queries } = setup("/bot");
  await waitFor(() =>
    expect(
      queries.getQueryData(["thread", "thread_bot", "detail"]),
    ).toBeDefined(),
  );
  expect(
    screen.queryByRole("button", { name: "Environment monitor" }),
  ).toBeNull();
});

it("opens a native tab on demand outside workspace routes", async () => {
  const { nativeActions } = setup("/inbox");
  expect(screen.queryByRole("tabpanel", { name: "Browser" })).toBeNull();
  await waitFor(() => {
    act(() => nativeActions!.openNativeTab("browser"));
    expect(screen.getByRole("tabpanel", { name: "Browser" })).toBeTruthy();
  });
  expect(screen.getByTestId("chat").dataset.location).toBe("/inbox");
  fireEvent.click(screen.getByRole("button", { name: "Open peer resource" }));
  await waitFor(() =>
    expect(screen.queryByRole("tabpanel", { name: "Browser" })).toBeNull(),
  );
});

it("switches from an App deep link to a native tab in single-view layout", async () => {
  localStorage.setItem("a13n-harness-ui.native-layout", "tabs");
  const { nativeActions } = setup(
    "/threads/current" +
      appTabSearch("", { appId: "fixture", tabId: "panel-2" }),
  );
  await screen.findByRole("tab", { name: "App tab" });
  act(() => nativeActions!.openNativeTab("files"));
  const files = await screen.findByRole("tab", { name: "Files" });
  expect(files.getAttribute("aria-selected")).toBe("true");
  expect(screen.getByTestId("chat").dataset.location).toBe("/threads/current");
});

it("does not replay a native deep link when switching away from an App tab", async () => {
  const tab = appTabSearch("", { appId: "fixture", tabId: "panel-2" });
  const { nativeActions } = setup(
    `/threads/current${tab}&native=changes&native_path=%2Fnative`,
  );
  await screen.findByRole("tab", { name: "App tab" });
  act(() => nativeActions!.openNativeTab("browser"));
  expect(
    await screen.findByRole("tab", { name: "Browser", selected: true }),
  ).toBeTruthy();
  expect(
    screen.queryByRole("tab", { name: "Changes", selected: true }),
  ).toBeNull();
  expect(screen.getByTestId("chat").dataset.location).toBe("/threads/current");
});

it("shows every linked resource and closes Activity when opening a split-panel tab", async () => {
  const url = "https://github.com/example/repo/pull/42";
  const worktreePath = "/tmp/wt-feature-3";
  const { removeLink } = setup(
    "/threads/current",
    true,
    undefined,
    "project-one",
    "project-one",
    undefined,
    undefined,
    undefined,
    undefined,
    {
      worktrees: Array.from({ length: 4 }, (_, index) => ({
        label: null,
        path: `/tmp/wt-feature-${index}`,
        implicit: false,
        state: "ready",
        branch: "feat/activity-links",
        head_oid: "1234567890",
      })),
      worktree_mode_available: true,
      urls: [
        {
          kind: "url",
          label: null,
          url,
          created_at: "2026-11-27",
          updated_at: "2026-11-27",
          github: {
            kind: "pr",
            number: 42,
            status: "merged",
            title: "Improve retries",
          },
        },
        ...Array.from({ length: 4 }, (_, index) => ({
          kind: "url" as const,
          label: `Reference ${index}`,
          url: `https://example.test/${index}`,
          created_at: "2026-11-27",
          updated_at: "2026-11-27",
        })),
      ],
    },
  );
  const trigger = await screen.findByRole("button", { name: "Activity" });
  await waitFor(() => {
    expect(
      trigger.querySelector('[data-link-kind="worktrees"]')?.textContent,
    ).toBe("4");
    expect(trigger.querySelector('[data-link-kind="links"]')?.textContent).toBe(
      "5",
    );
  });
  fireEvent.click(trigger);
  const card = within(screen.getByRole("region", { name: "Activity" }));
  const worktrees = within(card.getByRole("region", { name: "Worktrees" }));
  const links = within(card.getByRole("region", { name: "Links" }));
  expect(worktrees.getByRole("heading", { name: "Worktrees 4" })).toBeTruthy();
  expect(worktrees.getAllByRole("listitem")).toHaveLength(4);
  expect(links.getByRole("heading", { name: "Links 5" })).toBeTruthy();
  expect(links.getAllByRole("link")).toHaveLength(5);
  const link = await screen.findByRole("link", { name: /Improve retries/ });
  expect(link.getAttribute("href")).toBe(url);
  expect(link.textContent).toContain("example/repo");
  expect(link.textContent).toContain("#42");
  expect(link.textContent).toContain("Merged");
  fireEvent.click(links.getByRole("button", { name: "Open in side panel" }));
  expect(
    await screen.findByRole("tab", { name: "Links", selected: true }),
  ).toBeTruthy();
  expect(screen.queryByRole("region", { name: "Activity" })).toBeNull();
  expect(screen.getByTestId("chat")).toBeTruthy();

  for (const [action, panelText] of [
    ["Changes", `Repository ${worktreePath} - Diff`],
    ["Files", `Folder ${worktreePath}`],
    ["Terminal", `New terminal request project-one - ${worktreePath}`],
  ]) {
    fireEvent.click(trigger);
    const reopened = within(screen.getByRole("region", { name: "Activity" }));
    const lastWorktree = reopened.getByText("wt-feature-3").closest("li")!;
    fireEvent.click(within(lastWorktree).getByRole("button", { name: action }));
    expect(await screen.findByText(panelText)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Activity" })).toBeNull();
  }

  fireEvent.click(trigger);
  const reopenedLink = within(
    screen.getByRole("region", { name: "Activity" }),
  ).getByRole("link", { name: /Improve retries/ });
  fireEvent.click(
    within(reopenedLink.closest("li")!).getByRole("button", { name: "Unlink" }),
  );
  await waitFor(() =>
    expect(removeLink).toHaveBeenCalledWith("/api/threads/{thread_id}/links", {
      params: { path: { thread_id: "current" } },
      body: { kind: "url", target: url },
    }),
  );
  await waitFor(() =>
    expect(trigger.querySelector('[data-link-kind="links"]')).toBeNull(),
  );
  expect(
    trigger.querySelector('[data-link-kind="worktrees"]')?.textContent,
  ).toBe("4");
  expect(screen.getByRole("region", { name: "Activity" })).toBeTruthy();
});

it("keeps the full chat title available while bounding the document title", async () => {
  const { queries } = setup("/threads/current");
  await screen.findByRole("heading", { name: "Current chat" });
  const title =
    `Investigate the latest failure: ${"diagnostic details ".repeat(20)}`.trimEnd();
  act(() => {
    queries.setQueriesData<{ thread: { title: string } }>(
      { queryKey: ["thread", "current", "detail"] },
      (previous) =>
        previous && {
          ...previous,
          thread: { ...previous.thread, title },
        },
    );
  });
  const heading = await screen.findByRole("heading", { name: title });
  expect(heading.getAttribute("title")).toBe(title);
  expect(document.title).toBe(`${title.slice(0, 79).trimEnd()}… - Harness UI`);
  expect(screen.getByTitle("Current project").textContent).toBe(
    "Current project",
  );

  fireEvent.click(screen.getByRole("button", { name: "Chat actions" }));
  expect(await screen.findByRole("menuitem", { name: "Rename" })).toBeTruthy();
  fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "New chat" }));
  await screen.findByRole("heading", { name: "New chat" });
  expect(document.title).toBe("New chat - Harness UI");
});

it("opens Bot in the existing native workspace before activation without loading a missing Thread", async () => {
  localStorage.setItem("a13n-harness-ui.native-panel.thread_bot", "open");
  const { get } = setup("/bot");
  await screen.findByRole("heading", { name: "Bot" });
  await screen.findByRole("link", { name: "Bot settings" });
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "New tab" }).hasAttribute("disabled"),
    ).toBe(false),
  );
  expect(
    get.mock.calls.some(([path]) => path === "/api/threads/{thread_id}"),
  ).toBe(false);
  expect(screen.queryByRole("button", { name: "Chat actions" })).toBeNull();
  await chooseView("Browser");
  expect(screen.getByTestId("chat").textContent).toContain("/bot");
});

async function chooseView(name: "Files" | "Changes" | "Browser" | "Terminal") {
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "New tab" }).hasAttribute("disabled"),
    ).toBe(false),
  );
  const existing = screen.queryByRole("tab", { name });
  if (existing) {
    fireEvent.click(existing);
    return;
  }
  if (!screen.queryByRole("button", { name }))
    fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  fireEvent.click(await screen.findByRole("button", { name }));
}

function expandSupportingPanel() {
  for (let i = 0; i < 25; i++) {
    const splitter = screen.queryByRole("separator", {
      name: "Resize supporting panel",
    });
    if (!splitter) break;
    fireEvent.keyDown(splitter, { key: "ArrowLeft" });
  }
}
function restoreSideBySide() {
  fireEvent.click(
    screen.getByRole("button", { name: "Close supporting panel" }),
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Open supporting panel" }),
  );
}

it.each(["/threads/current"])(
  "keeps the supporting panel closed by default on %s, including with a legacy open preference",
  async (path) => {
    localStorage.clear();
    localStorage.setItem("a13n-harness-ui.native-panel", "open");
    setup(path);
    const toggle = await screen.findByRole("button", {
      name: "Open supporting panel",
    });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(
      screen.queryByRole("tablist", { name: "Workspace views" }),
    ).toBeNull();
    fireEvent.click(toggle);
    expect(
      screen.getByRole("button", { name: "Close supporting panel" }),
    ).toBeTruthy();
    expect(
      localStorage.getItem(
        `a13n-harness-ui.native-panel.${path.startsWith("/threads/") ? "current" : "new"}`,
      ),
    ).toBe("open");
    fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
    await screen.findByText("Chat remains mounted /threads/other");
    expect(
      screen.getByRole("button", { name: "Open supporting panel" }),
    ).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", {
        name: path.startsWith("/threads/") ? "Current chat" : "New chat",
      }),
    );
    expect(
      await screen.findByRole("button", { name: "Close supporting panel" }),
    ).toBeTruthy();
  },
);

it("adds files through the new-tab picker in one strip and closes views without discarding private buffers", async () => {
  const dirty = { dirty: true, text: "Keep this private edit" };
  const buffers = new Map([["/native/first.txt", dirty]]);
  setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <textarea aria-label="Private draft" defaultValue="Keep my draft" />,
    buffers,
  );
  await screen.findByText("Editor /native/first.txt");
  const conversation = screen.getByTestId("chat");
  const draft = screen.getByLabelText("Private draft");
  expect(screen.queryByRole("navigation", { name: "Open files" })).toBeNull();
  expect(
    screen.queryByRole("button", { name: "Close file explorer" }),
  ).toBeNull();
  expect(screen.queryByRole("tab", { name: "Files" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  expect(
    screen.getByRole("tab", { name: "New tab", selected: true }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Files" }));
  fireEvent.click(screen.getByRole("button", { name: "Open second file" }));
  await screen.findByText("Editor /native/second.txt");
  const strip = screen.getByRole("tablist", { name: "Workspace views" });
  expect(within(strip).getAllByRole("tab")).toHaveLength(2);
  expect(
    screen.getByRole("tab", { name: "second.txt", selected: true }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "first.txt - Unsaved" }));
  const editor = await screen.findByText("Editor /native/first.txt");
  fireEvent.click(
    screen.getByRole("button", { name: "Close tab: second.txt" }),
  );
  expect(screen.getByText("Editor /native/first.txt")).toBe(editor);
  expect(
    screen.getByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
  fireEvent.click(
    screen.getByRole("button", { name: "Close tab: first.txt - Unsaved" }),
  );
  expect(screen.queryByRole("tablist", { name: "Workspace views" })).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "Open supporting panel" }),
  );
  expect(
    screen.getByRole("tab", { name: "New tab", selected: true }),
  ).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Open a new tab" })).toBeTruthy();
  expect(buffers.get("/native/first.txt")).toBe(dirty);
  expect(screen.getByTestId("chat")).toBe(conversation);
  expect(screen.getByLabelText("Private draft")).toBe(draft);
});

it.each(["sidebar", "tabs"])(
  "closing the last blank tab collapses the %s layout and returns focus to Chat",
  async (layout) => {
    localStorage.setItem("a13n-harness-ui.native-layout", layout);
    const { focus } = setup("/threads/current");
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Close tab: New tab" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("tab", { name: "New tab" }));
    fireEvent.click(screen.getByRole("button", { name: "Close tab: New tab" }));
    expect(
      screen.queryByRole("tablist", { name: "Workspace views" }),
    ).toBeNull();
    expect(
      screen.getByRole("button", { name: "Open supporting panel" }),
    ).toBeTruthy();
    const chat = screen.getByTestId("chat");
    expect(chat.closest("[hidden]")).toBeNull();
    await waitFor(() =>
      expect(document.activeElement?.contains(chat)).toBe(true),
    );
    expect(focus).toHaveBeenLastCalledWith(null);
    fireEvent.click(
      screen.getByRole("button", { name: "Open supporting panel" }),
    );
    expect(
      screen.getByRole("tab", { name: "New tab", selected: true }),
    ).toBeTruthy();
  },
);

it("closing an active tab selects its neighbor without collapsing the panel", async () => {
  setup("/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt");
  await screen.findByText("Editor /native/first.txt");
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  fireEvent.click(screen.getByRole("button", { name: "Close tab: New tab" }));
  expect(
    screen.getByRole("tab", { name: "first.txt", selected: true }),
  ).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
  expect(screen.getByText("Editor /native/first.txt")).toBeTruthy();
});

it("opening a new tab cancels a pending file open and its late response cannot replace the picker", async () => {
  let finish!: (value: { data: { kind: string } }) => void;
  const metadata = new Promise<{ data: { kind: string } }>((resolve) => {
    finish = resolve;
  });
  setup(
    "/threads/current?native=files&native_path=%2Fnative%2Fslow.txt",
    true,
    metadata,
  );
  await screen.findByText("Opening…");
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  await act(async () => {
    finish({ data: { kind: "file" } });
  });
  expect(screen.queryByRole("tab", { name: "slow.txt" })).toBeNull();
  expect(
    screen.getByRole("tab", { name: "New tab", selected: true }),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "Files" })).toBeTruthy();
});

it("an initial file link opens only its resource tab after the selected Project resolves", async () => {
  setup("/?project=project-one&native=files&native_path=%2Fnative%2Ffirst.txt");
  await screen.findByText("Editor /native/first.txt");
  expect(
    within(
      screen.getByRole("tablist", { name: "Workspace views" }),
    ).getAllByRole("tab"),
  ).toHaveLength(1);
  expect(
    screen.getByRole("tab", { name: "first.txt", selected: true }),
  ).toBeTruthy();
});

it("an initial directory link navigates the Project's initial tab to Files", async () => {
  setup("/?project=project-one&native=files&native_path=%2Fnative%2Fsrc");
  await screen.findByText("Folder /native/src");
  expect(screen.getAllByRole("tab")).toHaveLength(1);
  expect(
    screen.getByRole("tab", { name: "Files", selected: true }),
  ).toBeTruthy();
});

it("restores each Project's resource tabs without mixing their locations", async () => {
  setup("/threads/current", true, undefined, "project-one", "project-two");
  await chooseView("Files");
  fireEvent.click(screen.getByRole("button", { name: "Open second file" }));
  await screen.findByText("Editor /native/second.txt");
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  await chooseView("Browser");
  expect(screen.queryByRole("tab", { name: "second.txt" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Current chat" }));
  await screen.findByText("Editor /native/second.txt");
  expect(
    screen.getByRole("tab", { name: "second.txt", selected: true }),
  ).toBeTruthy();
  expect(screen.queryByRole("tab", { name: "Browser" })).toBeNull();
});

it("native deep links, file tabs and diff selection update personal focus without moving the selected conversation", async () => {
  const { focus } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
  );
  await screen.findByText("Editor /native/first.txt");
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "file",
      path: "/native/first.txt",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  fireEvent.click(screen.getByRole("button", { name: "Files" }));
  fireEvent.click(screen.getByRole("button", { name: "Open second file" }));
  await screen.findByText("Editor /native/second.txt");
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "file",
      path: "/native/second.txt",
    }),
  );
  fireEvent.click(screen.getByRole("tab", { name: "first.txt" }));
  await screen.findByText("Editor /native/first.txt");
  fireEvent.pointerDown(screen.getByTestId("chat"));
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
  await chooseView("Changes");
  fireEvent.click(screen.getByRole("button", { name: "Select staged diff" }));
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "changes",
      repository_root: "/native",
      path: "second.txt",
      comparison: "staged",
    }),
  );
  expect(screen.getByTestId("chat").textContent).toContain("/threads/current");
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
  expect(screen.getByTestId("chat").textContent).toContain("/threads/other");
});
it("opens an assistant Host file link in the current chat drawer", async () => {
  setup(
    "/threads/current",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <MessageText text="[Open report](/threads/current?native=files&native_path=%2Fnative%2Freport.txt)" />,
  );
  await chooseView("Files");
  await screen.findByText("Folder /native");
  fireEvent.pointerDown(screen.getByTestId("chat"));
  fireEvent.click(screen.getByRole("link", { name: "Open report" }));
  await screen.findByText("Editor /native/report.txt");
  expect(screen.getByTestId("chat").textContent).toContain("/threads/current");
});

it.each(["&line=3", "#l3-L8"])(
  "opens a fresh file at a deep-linked line (%s) and jumps within the same tab",
  async (target) => {
    setup(
      `/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt${target}`,
      true,
      undefined,
      "project-one",
      "project-one",
      ["/native"],
      <MessageText text="[Next line](file:///native/first.txt#L8)" />,
    );
    await screen.findByText("Jump to line 3");
    const tab = screen.getByRole("tab", { name: "first.txt", selected: true });
    fireEvent.click(screen.getByRole("link", { name: "Next line" }));
    await screen.findByText("Jump to line 8");
    expect(screen.getByRole("tab", { name: "first.txt", selected: true })).toBe(
      tab,
    );
    expect(screen.getAllByRole("tab")).toHaveLength(1);
    fireEvent.click(
      screen.getByRole("button", { name: "Change URL fragment to line five" }),
    );
    if (target.startsWith("#")) await screen.findByText("Jump to line 5");
    else expect(screen.getByText("Jump to line 8")).toBeTruthy();
  },
);

it("opens heading deep links and reuses file and directory tabs from relative links", async () => {
  setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.md#%E7%AB%A0%E8%8A%82",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <MessageText
      basePath="/native/first.md"
      text="[Folder](./nested/) [Section](second.md#overview) [Lines](second.md#L4) [Top](second.md)"
    />,
  );
  await screen.findByText("Jump to heading 章节");
  const fileTab = screen.getByRole("tab", { name: "first.md", selected: true });
  const click = (name: string) =>
    fireEvent.click(screen.getByRole("link", { name }));
  click("Folder");
  await screen.findByText("Folder /native/nested");
  expect(fileTab.getAttribute("aria-selected")).toBe("false");
  const folderTab = screen.getByRole("tab", { name: "Files", selected: true });
  fireEvent.click(fileTab);
  await screen.findByText("Editor /native/first.md");
  expect(screen.queryByText("Jump to heading 章节")).toBeNull();
  click("Folder");
  await screen.findByText("Folder /native/nested");
  expect(screen.getByRole("tab", { name: "Files", selected: true })).toBe(
    folderTab,
  );
  expect(screen.getAllByRole("tab")).toHaveLength(2);

  fireEvent.click(fileTab);
  click("Section");
  await screen.findByText("Jump to heading overview");
  const secondTab = screen.getByRole("tab", {
    name: "second.md",
    selected: true,
  });
  click("Lines");
  await screen.findByText("Jump to line 4");
  expect(screen.queryByText("Jump to heading overview")).toBeNull();
  click("Section");
  await screen.findByText("Jump to heading overview");
  expect(screen.queryByText("Jump to line 4")).toBeNull();
  click("Top");
  await waitFor(() =>
    expect(screen.queryByText("Jump to heading overview")).toBeNull(),
  );
  expect(screen.getByRole("tab", { name: "second.md", selected: true })).toBe(
    secondTab,
  );
  expect(screen.getAllByRole("tab")).toHaveLength(3);
});

it("a native deep link cannot bypass disabled sharing or trigger metadata requests", async () => {
  const { get } = setup(
    "/?native=files&native_path=%2Fnative%2Ffirst.txt",
    false,
  );
  await waitFor(() =>
    expect(get.mock.calls.some(([path]) => path === "/api/status")).toBe(true),
  );
  expect(get.mock.calls.some(([path]) => path.startsWith("/api/host"))).toBe(
    false,
  );
  expect(screen.queryByRole("button", { name: "Files" })).toBeNull();
});

it("leaves Chat unobstructed when sidebar supporting views are disabled", async () => {
  localStorage.setItem("a13n-harness-ui.native-layout", "sidebar");
  setup("/threads/current", false);
  await screen.findByText("Current project");
  expect(screen.getByTestId("chat").closest("[hidden]")).toBeNull();
  expect(
    screen.queryByRole("navigation", { name: "Workbench views" }),
  ).toBeNull();
  expect(screen.queryByRole("tabpanel")).toBeNull();
  expect(screen.queryByRole("button", { name: /supporting panel/ })).toBeNull();
  expect(
    screen.queryByRole("separator", { name: "Resize supporting panel" }),
  ).toBeNull();
});

it("disabling supporting views reveals Chat even when a resource tab was active", async () => {
  localStorage.setItem("a13n-harness-ui.native-layout", "tabs");
  const { queries } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
  );
  await screen.findByText("Editor /native/first.txt");
  expect(screen.getByTestId("chat").closest("[hidden]")).not.toBeNull();
  act(() => {
    queries.setQueryData(["status"], {
      features: {
        host_files: false,
        host_git: false,
        host_terminal: false,
        browser: false,
      },
    });
  });
  await waitFor(() =>
    expect(screen.getByTestId("chat").closest("[hidden]")).toBeNull(),
  );
  expect(screen.queryByRole("tabpanel")).toBeNull();
  expect(
    screen.queryByRole("navigation", { name: "Workbench views" }),
  ).toBeNull();
});

it("cross-project file links use the destination root and preserve its restored tabs", async () => {
  function CrossProjectLink() {
    const navigate = useNavigate();
    return (
      <button
        onClick={() =>
          navigate(
            "/threads/other?native=files&native_path=%2Fother%2Ffirst.txt",
          )
        }
      >
        Cross project file
      </button>
    );
  }
  setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
    true,
    undefined,
    "project-one",
    "project-two",
    ["/native"],
    <CrossProjectLink />,
  );
  await screen.findByText("Editor /native/first.txt");
  fireEvent.click(screen.getByRole("button", { name: "Cross project file" }));
  await screen.findByText("Editor /other/first.txt");
  expect(screen.getAllByRole("tab")).toHaveLength(1);
  await chooseView("Changes");
  expect(screen.getByText(/Repository .* - Diff/).textContent).toBe(
    "Repository /other - Diff ",
  );
  fireEvent.click(screen.getByRole("button", { name: "Current chat" }));
  await screen.findByText("Editor /native/first.txt");
  fireEvent.click(screen.getByRole("button", { name: "Cross project file" }));
  await screen.findByText("Editor /other/first.txt");
  expect(screen.getAllByRole("tab")).toHaveLength(2);
  await chooseView("Changes");
  expect(screen.getByText(/Repository .* - Diff/).textContent).toBe(
    "Repository /other - Diff ",
  );
});

it("a peer diff supersedes a pending file read rather than mixing repository identities", async () => {
  let finish!: (value: { data: { kind: string } }) => void;
  const metadata = new Promise<{ data: { kind: string } }>((resolve) => {
    finish = resolve;
  });
  const { get, focus } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Fslow.txt",
    true,
    metadata,
  );
  await waitFor(() =>
    expect(
      get.mock.calls.some(([url]) => url === "/api/host/files/metadata"),
    ).toBe(true),
  );
  fireEvent.click(screen.getByRole("button", { name: "Open peer diff" }));
  await screen.findByText("Patch reviewed.txt");
  finish({ data: { kind: "directory" } });
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "changes",
      repository_root: "/other-repository",
      path: "reviewed.txt",
      comparison: "staged",
    }),
  );
  expect(screen.getByText("Patch reviewed.txt")).toBeTruthy();
  expect(screen.queryByText("Opening…")).toBeNull();
});
it("shortcut collapse and confirmed process removal clear terminal page presence", async () => {
  const { focus } = setup("/threads/current?terminal=terminal-current");
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "terminal",
      terminal_id: "terminal-current",
    }),
  );
  fireEvent.keyDown(window, { code: "Backquote", key: "`", ctrlKey: true });
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
  fireEvent.keyDown(window, { code: "Backquote", key: "`", ctrlKey: true });
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "terminal",
      terminal_id: "terminal-current",
    }),
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Close selected terminal" }),
  );
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
});

it("narrow peer navigation reveals the requested native or configuration view, not a hidden view behind Terminal", async () => {
  const { focus } = setup("/threads/current?terminal=terminal-current");
  await screen.findByRole("tab", { name: "Terminal" });
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener() {},
    removeEventListener() {},
  }));
  fireEvent.click(screen.getByRole("button", { name: "Open peer diff" }));
  await screen.findByText("Patch reviewed.txt");
  expect(screen.getByLabelText("File explorer")).toBeTruthy();
  expect(screen.getByLabelText("Terminal panel").hasAttribute("hidden")).toBe(
    true,
  );
  fireEvent.click(screen.getByRole("button", { name: "Open peer resource" }));
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
  expect(screen.getByTestId("chat").textContent).toContain("/settings/source");
  expect(screen.queryByLabelText("File explorer")).toBeNull();
  expect(screen.queryByRole("button", { name: "Files" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Terminal" })).toBeNull();
});

it("Settings supersedes a pending file open and returning to Chat cannot be stolen by its late response", async () => {
  let finish!: (value: { data: { kind: string } }) => void;
  const metadata = new Promise<{ data: { kind: string } }>((resolve) => {
    finish = resolve;
  });
  const { get, focus } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Fslow.txt",
    true,
    metadata,
  );
  await waitFor(() =>
    expect(
      get.mock.calls.some(([url]) => url === "/api/host/files/metadata"),
    ).toBe(true),
  );
  fireEvent.click(screen.getByRole("button", { name: "Open peer resource" }));
  expect(screen.queryByLabelText("Workbench views")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  finish({ data: { kind: "file" } });
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
  expect(screen.queryByRole("button", { name: "slow.txt" })).toBeNull();
  expect(screen.getByTestId("chat").parentElement?.hidden).toBe(false);
});

it("switches layouts and tabs without remounting the conversation or rereading the open file", async () => {
  localStorage.setItem("a13n-harness-ui.native-layout", "tabs");
  const { get, focus } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <textarea aria-label="Private draft" defaultValue="Keep this draft" />,
  );
  const editor = await screen.findByText("Editor /native/first.txt");
  const conversation = screen.getByTestId("chat");
  const draft = screen.getByLabelText("Private draft");
  const reads = get.mock.calls.filter(
    ([url]) => url === "/api/host/files/metadata",
  ).length;
  expect(
    conversation.closest('[role="tabpanel"]')?.hasAttribute("hidden"),
  ).toBe(true);
  fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
  expect(screen.getByTestId("chat")).toBe(conversation);
  expect(screen.getByLabelText("Private draft")).toBe(draft);
  expect(editor.closest('[role="tabpanel"]')?.hasAttribute("hidden")).toBe(
    true,
  );
  fireEvent.click(screen.getByRole("tab", { name: "first.txt" }));
  expect(screen.getByText("Editor /native/first.txt")).toBe(editor);
  expect(
    get.mock.calls.filter(([url]) => url === "/api/host/files/metadata"),
  ).toHaveLength(reads);
  restoreSideBySide();
  expect(screen.getByRole("tablist", { name: "Workspace views" })).toBeTruthy();
  expect(screen.queryByRole("tab", { name: "Chat" })).toBeNull();
  expect(
    screen.getByRole("tab", { name: "first.txt", selected: true }),
  ).toBeTruthy();
  expect(screen.getByTestId("chat")).toBe(conversation);
  expect(screen.getByText("Editor /native/first.txt")).toBe(editor);
  expect(
    screen.getByRole("separator", { name: "Resize supporting panel" }),
  ).toBeTruthy();
  expect(localStorage.getItem("a13n-harness-ui.native-layout")).toBe("sidebar");
  expect(
    screen.queryByRole("button", { name: "Open panel as tab" }),
  ).toBeNull();
  expandSupportingPanel();
  expect(
    screen.getByRole("tab", { name: "first.txt", selected: true }),
  ).toBeTruthy();
  expect(localStorage.getItem("a13n-harness-ui.native-layout")).toBe("tabs");
  await chooseView("Browser");
  fireEvent.click(screen.getByRole("tab", { name: "first.txt" }));
  const files = screen.getByRole("tab", { name: "first.txt" });
  files.focus();
  fireEvent.keyDown(files, { key: "Home" });
  expect(document.activeElement).toBe(
    screen.getByRole("tab", { name: "Chat", selected: true }),
  );
  fireEvent.keyDown(document.activeElement!, { key: "End" });
  expect(document.activeElement).toBe(
    screen.getByRole("tab", { name: "Browser", selected: true }),
  );
  expect(screen.getByRole("tabpanel", { name: "Browser" })).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Dock panel to the side" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
  expect(screen.queryByRole("tabpanel", { name: "Browser" })).toBeNull();
});

it("shows tab overflow hints only on edges with more content after scrolling or resizing", async () => {
  setup("/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt");
  const measurements: Array<() => void> = [];
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(measure: () => void) {
        measurements.push(measure);
      }
      observe() {}
      disconnect() {}
    },
  );
  await screen.findByText("Editor /native/first.txt");
  const tabs = screen.getByRole("tablist", { name: "Workspace views" });
  let available = 160;
  Object.defineProperties(tabs, {
    clientWidth: { get: () => available },
    scrollWidth: { value: 300 },
  });
  act(() => measurements.forEach((measure) => measure()));
  expect(tabs.hasAttribute("data-overflow-left")).toBe(false);
  expect(tabs.hasAttribute("data-overflow-right")).toBe(true);
  tabs.scrollLeft = 60;
  fireEvent.scroll(tabs);
  expect(tabs.hasAttribute("data-overflow-left")).toBe(true);
  expect(tabs.hasAttribute("data-overflow-right")).toBe(true);
  tabs.scrollLeft = 140;
  fireEvent.scroll(tabs);
  expect(tabs.hasAttribute("data-overflow-right")).toBe(false);
  available = 400;
  tabs.scrollLeft = 0;
  act(() => measurements.forEach((measure) => measure()));
  expect(tabs.hasAttribute("data-overflow-left")).toBe(false);
  expect(tabs.hasAttribute("data-overflow-right")).toBe(false);
});

it("keeps one drag reversible across tabs, split, and closed until release", async () => {
  vi.stubGlobal(
    "PointerEvent",
    class extends MouseEvent {
      pointerId: number;
      constructor(type: string, init: PointerEventInit) {
        super(type, init);
        this.pointerId = init.pointerId ?? 0;
      }
    },
  );
  setup("/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt");
  const editor = await screen.findByText("Editor /native/first.txt");
  const conversation = screen.getByTestId("chat");
  const prepareDrag = () => {
    const separator = screen.getByRole("separator", {
      name: "Resize supporting panel",
    });
    Object.defineProperty(separator.parentElement, "clientWidth", {
      configurable: true,
      value: 1000,
    });
    separator.parentElement!.setPointerCapture = vi.fn();
    fireEvent.pointerDown(separator, { clientX: 560, pointerId: 1 });
    return separator;
  };
  const separator = prepareDrag();
  const layout = separator.parentElement!;
  expect(layout.setPointerCapture).toHaveBeenCalledWith(1);
  fireEvent.pointerMove(layout, { clientX: 260, pointerId: 2 });
  expect(separator.getAttribute("aria-valuenow")).toBe("44");
  fireEvent.pointerMove(separator, { clientX: 320, pointerId: 1 });
  expect(separator.getAttribute("aria-valuenow")).toBe("68");
  fireEvent.pointerMove(separator, { clientX: 260, pointerId: 1 });
  expect(screen.queryByRole("separator")).toBeNull();
  expect(
    screen.getByRole("tab", { name: "first.txt", selected: true }),
  ).toBeTruthy();
  expect(
    conversation.closest('[role="tabpanel"]')?.hasAttribute("hidden"),
  ).toBe(true);
  expect(screen.getByText("Editor /native/first.txt")).toBe(editor);
  fireEvent.pointerMove(layout, { clientX: 500, pointerId: 1 });
  expect(screen.queryByRole("tab", { name: "Chat" })).toBeNull();
  expect(screen.getByRole("separator").getAttribute("aria-valuenow")).toBe(
    "50",
  );
  fireEvent.pointerMove(layout, { clientX: 760, pointerId: 1 });
  expect(screen.queryByRole("separator")).toBeNull();
  expect(
    screen.queryByRole("navigation", { name: "Workbench views" }),
  ).toBeNull();
  expect(screen.getByTestId("chat")).toBe(conversation);
  expect(screen.queryByRole("tabpanel", { name: "first.txt" })).toBeNull();
  // One held pointer can cross both edges repeatedly, even with no separator.
  fireEvent.pointerMove(layout, { clientX: 560, pointerId: 1 });
  expect(screen.getByRole("separator").getAttribute("aria-valuenow")).toBe(
    "44",
  );
  fireEvent.pointerMove(layout, { clientX: 260, pointerId: 1 });
  expect(screen.getByRole("tab", { name: "Chat" })).toBeTruthy();
  fireEvent.pointerMove(layout, { clientX: 760, pointerId: 1 });
  expect(screen.queryByRole("separator")).toBeNull();
  expect(screen.queryByRole("tab", { name: "Chat" })).toBeNull();
  fireEvent.pointerUp(layout, { clientX: 760, pointerId: 1 });
  fireEvent.pointerMove(layout, { clientX: 560, pointerId: 1 });
  expect(screen.queryByRole("separator")).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "Open supporting panel" }),
  );
  expect(
    screen.getByRole("tab", { name: "first.txt", selected: true }),
  ).toBeTruthy();
  expect(screen.getByRole("separator").getAttribute("aria-valuenow")).toBe(
    "44",
  );
  expect(screen.getByText("Editor /native/first.txt")).toBe(editor);
});

it("ignores superseded animation updates during a drag and ends on pointer cancellation", async () => {
  vi.stubGlobal("PointerEvent", MouseEvent);
  setup("/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt");
  await screen.findByText("Editor /native/first.txt");
  const separator = screen.getByRole("separator");
  const layout = separator.parentElement!;
  Object.defineProperty(layout, "clientWidth", { value: 1000 });
  layout.setPointerCapture = vi.fn();
  const updates: Array<() => void> = [];
  const motions: Set<string>[] = [];
  const original = Object.getOwnPropertyDescriptor(
    document,
    "startViewTransition",
  );
  Object.defineProperty(document, "startViewTransition", {
    configurable: true,
    value: (update: () => void) => {
      updates.push(update);
      const types = new Set<string>();
      motions.push(types);
      return { ready: Promise.resolve(), skipTransition: vi.fn(), types };
    },
  });
  try {
    fireEvent.pointerDown(separator, { clientX: 560 });
    fireEvent.pointerMove(layout, { clientX: 260 });
    fireEvent.pointerMove(layout, { clientX: 760 });
    fireEvent.pointerMove(layout, { clientX: 500 });
    fireEvent.pointerMove(layout, { clientX: 460 });
    expect(updates).toHaveLength(3);
    expect(motions[1]?.has("panel-close")).toBe(true);
    act(() => updates[2]!());
    act(() => updates[1]!());
    act(() => updates[0]!());
    expect(screen.queryByRole("tab", { name: "Chat" })).toBeNull();
    expect(screen.getByRole("separator").getAttribute("aria-valuenow")).toBe(
      "54",
    );
    fireEvent.pointerCancel(layout);
    fireEvent.pointerMove(layout, { clientX: 260 });
    expect(updates).toHaveLength(3);
    expect(layout.hasAttribute("data-resizing")).toBe(false);
  } finally {
    if (original)
      Object.defineProperty(document, "startViewTransition", original);
    else Reflect.deleteProperty(document, "startViewTransition");
  }
});

it("uses tabs in narrow windows without replacing the saved desktop layout", async () => {
  setup("/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt");
  await screen.findByText("Editor /native/first.txt");
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 999px)",
    addEventListener() {},
    removeEventListener() {},
  }));
  fireEvent.click(screen.getByRole("button", { name: "Back to files" }));
  fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
  expect(
    screen
      .getByTestId("chat")
      .closest('[role="tabpanel"]')
      ?.hasAttribute("hidden"),
  ).toBe(false);
  fireEvent.click(screen.getByRole("tab", { name: "Files" }));
  expect(
    screen.getByRole("tab", { name: "Files", selected: true }),
  ).toBeTruthy();
  expect(localStorage.getItem("a13n-harness-ui.native-layout")).toBe("sidebar");
  restoreSideBySide();
  expect(screen.getByRole("tablist", { name: "Workspace views" })).toBeTruthy();
  expect(screen.queryByRole("tab", { name: "Chat" })).toBeNull();
  expect(
    screen.getByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
});

it("keeps one view on phones even after the side-by-side toggle", async () => {
  setup("/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt");
  await screen.findByText("Editor /native/first.txt");
  vi.stubGlobal("matchMedia", () => ({
    matches: true,
    addEventListener() {},
    removeEventListener() {},
  }));
  fireEvent.click(screen.getByRole("button", { name: "Back to files" }));
  restoreSideBySide();
  expect(screen.getByRole("tab", { name: "Chat" })).toBeTruthy();
  expect(screen.queryByRole("separator")).toBeNull();
  expect(localStorage.getItem("a13n-harness-ui.native-layout")).toBe("sidebar");
});

it("retains resource tabs through Settings and direct Chat interaction updates focus", async () => {
  const { focus } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
  );
  await screen.findByText("Editor /native/first.txt");
  fireEvent.pointerDown(screen.getByTestId("chat"));
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));

  fireEvent.click(screen.getByRole("button", { name: "Open peer resource" }));
  expect(screen.queryByLabelText("Open files")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  fireEvent.click(screen.getByRole("tab", { name: "first.txt" }));
  await screen.findByText("Editor /native/first.txt");
});

it("Chat and chat navigation detach the Terminal viewer while retaining its tab", async () => {
  localStorage.setItem("a13n-harness-ui.native-layout", "tabs");
  setup("/threads/current?terminal=terminal-current");
  await screen.findByRole("tab", { name: "Terminal" });
  const terminal = screen.getByLabelText("Terminal panel");
  fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
  expect(terminal.hasAttribute("hidden")).toBe(true);
  await chooseView("Terminal");
  expect(terminal.hasAttribute("hidden")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  expect(terminal.hasAttribute("hidden")).toBe(true);
  expect(screen.getByRole("tab", { name: "Terminal" })).toBeTruthy();
});

it.each(["Chat"])(
  "an explicit %s view supersedes a pending file open without a route change",
  async (target) => {
    let finish!: (value: { data: { kind: string } }) => void;
    const metadata = new Promise<{ data: { kind: string } }>((resolve) => {
      finish = resolve;
    });
    const { focus, get } = setup(
      "/threads/current?native=files&native_path=%2Fnative%2Fslow.txt",
      true,
      metadata,
    );
    await waitFor(() =>
      expect(
        get.mock.calls.some(([url]) => url === "/api/host/files/metadata"),
      ).toBe(true),
    );
    if (target === "Chat") fireEvent.pointerDown(screen.getByTestId("chat"));
    else {
      await chooseView("Changes");
      fireEvent.click(
        screen.getByRole("button", { name: "Select staged diff" }),
      );
    }
    finish({ data: { kind: "file" } });
    await waitFor(() =>
      expect(focus).toHaveBeenLastCalledWith(
        target !== "diff"
          ? null
          : {
              kind: "changes",
              repository_root: "/native",
              path: "second.txt",
              comparison: "staged",
            },
      ),
    );
    expect(screen.queryByText("Editor /native/slow.txt")).toBeNull();
    if (target !== "diff")
      expect(screen.getByTestId("chat").closest("[hidden]")).toBeNull();
    else expect(screen.getByText("Patch second.txt")).toBeTruthy();
  },
);

it.each(["file"])(
  "a repository-only peer link replaces a prior %s editor with its actual Changes explorer",
  async (view) => {
    const { focus } = setup(
      view === "file"
        ? "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt"
        : "/threads/current?native=changes&native_path=%2Fnative&diff_path=first.txt&comparison=staged",
    );
    await screen.findByText(
      view === "file" ? "Editor /native/first.txt" : "Patch first.txt",
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Open peer repository" }),
    );
    await screen.findByText("Repository /other-repository - Diff");
    expect(screen.queryByText("Editor /native/first.txt")).toBeNull();
    expect(
      screen.queryByRole("button", { name: "File toolbar action" }),
    ).toBeNull();
    expect(screen.queryByText("Patch first.txt")).toBeNull();
    await waitFor(() =>
      expect(focus).toHaveBeenLastCalledWith({
        kind: "changes",
        repository_root: "/other-repository",
      }),
    );
  },
);
it.each(["Browser", "Terminal"] as const)(
  "a pending or failed Host file link retains the active %s tab and exposes feedback",
  async (pane) => {
    const { get } = setup(
      "/threads/current",
      true,
      undefined,
      "project-one",
      "project-one",
      ["/native"],
      <MessageText text="[Open report](/threads/current?native=files&native_path=%2Fnative%2Freport.txt)" />,
    );
    await chooseView(pane);
    let reject!: (error: Error) => void;
    const pending = new Promise<{ data: { kind: string } }>(
      (_resolve, fail) => {
        reject = fail;
      },
    );
    get.mockImplementationOnce(() => pending);
    fireEvent.click(screen.getByRole("link", { name: "Open report" }));
    const panel = screen.getByRole("tabpanel", { name: pane });
    await within(panel).findByText("Opening…");
    expect(
      screen.getByRole("tab", { name: pane, selected: true }),
    ).toBeTruthy();
    reject(new Error("File unavailable"));
    await within(panel).findByText("File unavailable");
    expect(
      screen.getByRole("tab", { name: pane, selected: true }),
    ).toBeTruthy();
    expect(panel.closest("[hidden]")).toBeNull();
    expect(screen.queryByText("Opening…")).toBeNull();
    expect(screen.queryByRole("tab", { name: "report.txt" })).toBeNull();
  },
);

it("shows pending and failed file opens beside the retained diff instead of hiding feedback in the explorer", async () => {
  const { get } = setup(
    "/threads/current?native=changes&native_path=%2Fnative&diff_path=deleted.txt&comparison=staged",
  );
  await screen.findByText("Patch deleted.txt");
  let reject!: (error: Error) => void;
  const pending = new Promise<{ data: { kind: string } }>((_resolve, fail) => {
    reject = fail;
  });
  get.mockImplementationOnce(() => pending);
  fireEvent.click(screen.getByRole("button", { name: "Open diff file" }));
  await screen.findByText("Opening…");
  reject(new Error("The file was deleted"));
  await screen.findByText("The file was deleted");
  expect(screen.getByText("Patch deleted.txt")).toBeTruthy();
  expect(
    screen
      .getByRole("tab", { name: "deleted.txt - Changes" })
      .getAttribute("aria-selected"),
  ).toBe("true");
  expect(screen.queryByText("Opening…")).toBeNull();
});

it("Files, Changes and new-terminal context follow Thread roots instead of changed Project roots or remembered folders", async () => {
  localStorage.setItem("a13n-harness-ui.native-directory", "/unrelated");
  setup("/threads/current", true, undefined, "project-one", "project-two");
  await chooseView("Files");
  await screen.findByText("Folder /native");
  expect(screen.queryByLabelText("Folder or file path")).toBeNull();
  expect(screen.queryByLabelText("Project root")).toBeNull();
  await chooseView("Changes");
  await screen.findByText("Repository /native - Diff");
  await chooseView("Terminal");
  await screen.findByText("Terminal context project-one - /native");
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  await chooseView("Changes");
  await screen.findByText("Repository /other - Diff");
  await chooseView("Terminal");
  await screen.findByText("Terminal context project-two - /other");
  await chooseView("Files");
  await screen.findByText("Folder /other");
});

it("a chat without a Project does not pick another Project's folder", async () => {
  const { get } = setup("/threads/current", true, undefined, null);
  await chooseView("Files");
  await screen.findByText(
    "Open a chat in a project to see its files and changes.",
  );
  expect(screen.queryByText(/Folder \/unrelated/)).toBeNull();
  expect(
    get.mock.calls.some(([url]) => url === "/api/host/files/metadata"),
  ).toBe(false);
});

it.each(["/native"])(
  "Changes shows the project folder switcher only inside its working folders: %s",
  async (root) => {
    setup(
      `/threads/current?native=changes&native_path=${encodeURIComponent(root)}`,
      true,
      undefined,
      "project-one",
      "project-one",
      ["/native", "/other"],
    );
    await screen.findByText(`Repository ${root} - Diff`);
    const folders = screen.queryByRole("navigation", {
      name: "Working folders",
    });
    if (root === "/native") {
      expect(folders).not.toBeNull();
      fireEvent.click(within(folders!).getByRole("button", { name: "other" }));
      await screen.findByText("Repository /other - Diff");
    } else {
      expect(folders).toBeNull();
    }
  },
);

it.each(["file"])(
  "explicit projectless %s links retain their explorer without a folder chooser",
  async (target) => {
    setup(
      target === "file"
        ? `/?native=files&native_path=${encodeURIComponent("/native/first.txt")}`
        : "/?native=changes&native_path=%2Fnative&diff_path=first.txt&comparison=staged",
      true,
      undefined,
      null,
    );
    await screen.findByText(
      target === "file" ? "Editor /native/first.txt" : "Patch first.txt",
    );
    fireEvent.click(
      screen.getByRole("button", { name: /Back to (files|changes)/ }),
    );
    await screen.findByText(
      target === "file" ? "Folder /native" : "Repository /native - Diff",
    );
    expect(screen.queryByLabelText("Folder or file path")).toBeNull();
  },
);

it.each(["/threads/current?terminal=terminal-foreign"])(
  "an unavailable terminal link never publishes terminal focus: %s",
  async (url) => {
    const { focus } = setup(url);
    await screen.findByText(/Terminal context/);
    expect(
      focus.mock.calls.some(([target]) => target?.kind === "terminal"),
    ).toBe(false);
  },
);

it.each(["/native", "C:\\native"])(
  "folder navigation shows the current location, goes up, and returns to the Project root: %s",
  async (root) => {
    const first = joinPath(root, "nested");
    const second = joinPath(first, "nested");
    const { focus } = setup(
      "/threads/current",
      true,
      undefined,
      "project-one",
      "project-one",
      [root],
    );
    await chooseView("Files");
    await screen.findByText(`Folder ${root}`);
    expect(
      screen.queryByRole("navigation", { name: "Current folder" }),
    ).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Open child folder" }));
    await screen.findByText(`Folder ${first}`);
    fireEvent.click(screen.getByRole("button", { name: "Open child folder" }));
    await screen.findByText(`Folder ${second}`);
    const trail = screen.getByRole("navigation", { name: "Current folder" });
    expect(
      trail.querySelector('[aria-current="location"]')?.getAttribute("title"),
    ).toBe(second);
    fireEvent.click(within(trail).getByRole("button", { name: "nested" }));
    await screen.findByText(`Folder ${first}`);
    fireEvent.click(within(trail).getByRole("button", { name: "native" }));
    await screen.findByText(`Folder ${root}`);
    expect(
      screen.queryByRole("navigation", { name: "Current folder" }),
    ).not.toBeNull();
    await waitFor(() =>
      expect(focus).toHaveBeenLastCalledWith({ kind: "file", path: root }),
    );
  },
);

async function chooseWorkingFolder(name: string) {
  fireEvent.click(screen.getByRole("button", { name: "Working folders" }));
  fireEvent.click(await screen.findByRole("menuitem", { name }));
}

it.each(["breadcrumb", "working folder"])(
  "%s navigation from a file stays in its current tab even when the destination is already open",
  async (action) => {
    setup(
      "/threads/current?native=files&native_path=%2Fnative%2Fsrc%2Ffirst.txt",
      true,
      undefined,
      "project-one",
      "project-one",
      ["/native", "/other"],
    );
    await screen.findByText("Editor /native/src/first.txt");
    const fileTab = screen.getByRole("tab", { name: "first.txt" });
    const id = fileTab.id;
    fireEvent.click(screen.getByRole("button", { name: "New tab" }));
    fireEvent.click(screen.getByRole("button", { name: "Files" }));
    if (action === "working folder") await chooseWorkingFolder("other");
    else await chooseWorkingFolder("native");
    const destination = action === "working folder" ? "/other" : "/native";
    await screen.findByText(`Folder ${destination}`);
    const otherTab = screen.getByRole("tab", { name: "Files", selected: true });
    fireEvent.click(fileTab);
    if (action === "breadcrumb") await chooseWorkingFolder("native");
    else await chooseWorkingFolder("other");
    await screen.findByText(`Folder ${destination}`);
    expect(screen.getByRole("tab", { name: "Files", selected: true }).id).toBe(
      id,
    );
    expect(otherTab.getAttribute("aria-selected")).toBe("false");
    expect(screen.getAllByRole("tab")).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Open child folder" }));
    await screen.findByText(`Folder ${destination}/nested`);
    expect(screen.getByRole("tab", { name: "Files", selected: true }).id).toBe(
      id,
    );
    expect(screen.getAllByRole("tab")).toHaveLength(2);
  },
);

it("Back to files navigates within the current tab even when that folder is already open and retains its private buffer", async () => {
  const dirty = { dirty: true, text: "Keep this private edit" };
  const buffers = new Map([["/native/src/first.txt", dirty]]);
  setup(
    "/threads/current?native=files&native_path=%2Fnative%2Fsrc%2Ffirst.txt",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <MessageText text="[Reopen file](/threads/current?native=files&native_path=%2Fnative%2Fsrc%2Ffirst.txt)" />,
    buffers,
  );
  await screen.findByText("Editor /native/src/first.txt");
  const fileTab = screen.getByRole("tab", { name: "first.txt - Unsaved" });
  const id = fileTab.id;
  const trail = screen.getByRole("navigation", { name: "Current folder" });
  expect(within(trail).getByText("src").getAttribute("aria-current")).toBe(
    "location",
  );
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  fireEvent.click(screen.getByRole("button", { name: "Files" }));
  const otherFolderTab = screen.getByRole("tab", {
    name: "Files",
    selected: true,
  });
  fireEvent.click(fileTab);
  fireEvent.click(screen.getByRole("button", { name: "Back to files" }));
  await screen.findByText("Folder /native/src");
  expect(screen.getByRole("tab", { name: "Files", selected: true }).id).toBe(
    id,
  );
  expect(otherFolderTab.getAttribute("aria-selected")).toBe("false");
  expect(screen.getAllByRole("tab")).toHaveLength(2);
  expect(buffers.get("/native/src/first.txt")).toBe(dirty);
  fireEvent.click(screen.getByRole("link", { name: "Reopen file" }));
  await screen.findByText("Editor /native/src/first.txt");
  expect(
    screen.getByRole("tab", { name: "first.txt - Unsaved", selected: true }).id,
  ).toBe(id);
  expect(screen.getAllByRole("tab")).toHaveLength(2);
  expect(buffers.get("/native/src/first.txt")).toBe(dirty);
});

it("a failed parent open keeps the actual location and a late child response cannot undo successful Up navigation", async () => {
  const { get } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Fsrc",
  );
  await screen.findByText("Folder /native/src");
  get.mockRejectedValueOnce(new Error("Folder unavailable"));
  fireEvent.click(
    within(
      screen.getByRole("navigation", { name: "Current folder" }),
    ).getByTitle("/native"),
  );
  await screen.findByText("Folder unavailable");
  expect(screen.getByText("Folder /native/src")).toBeTruthy();
  let finish!: (value: { data: { kind: string } }) => void;
  get.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Open child folder" }));
  await screen.findByText("Opening…");
  fireEvent.click(
    within(
      screen.getByRole("navigation", { name: "Current folder" }),
    ).getByTitle("/native"),
  );
  await screen.findByText("Folder /native");
  finish({ data: { kind: "directory" } });
  await waitFor(() => expect(screen.queryByText("Opening…")).toBeNull());
  expect(screen.getByText("Folder /native")).toBeTruthy();
});

it("explicit external native links keep usable ancestry rather than an empty Project breadcrumb", async () => {
  setup("/threads/current?native=files&native_path=%2Fexternal%2Ffolder");
  await screen.findByText("Folder /external/folder");
  const trail = screen.getByRole("navigation", { name: "Current folder" });
  expect(
    within(trail).queryByRole("button", { name: "Current project" }),
  ).toBeNull();
  fireEvent.click(within(trail).getByTitle("/external"));
  await screen.findByText("Folder /external");
  await chooseWorkingFolder("/");
  await screen.findByText("Folder /");
  expect(
    screen.queryByRole("navigation", { name: "Current folder" }),
  ).not.toBeNull();
});

it("switching configured roots from a file view returns to the selected folder instead of leaving a stale editor", async () => {
  setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native", "/second-root"],
  );
  await screen.findByText("Editor /native/first.txt");
  const action = screen.getByRole("button", { name: "File toolbar action" });
  const details = screen.getByRole("button", { name: "File details" });
  const header = action.closest("header");
  expect(header).not.toBeNull();
  expect(details.closest("header")).toBe(header);
  expect(details.parentElement).not.toBe(action.parentElement);
  expect(Array.from(header!.querySelectorAll("button")).at(-1)).toBe(details);
  await chooseWorkingFolder("second-root");
  await screen.findByText("Folder /second-root");
  expect(screen.queryByText("Editor /native/first.txt")).toBeNull();
  expect(screen.queryByRole("button", { name: "File details" })).toBeNull();
  expect(
    screen.queryByRole("navigation", { name: "Current folder" }),
  ).not.toBeNull();
});

it("opens tool paths through existing private buffers without re-reading or replacing dirty text", async () => {
  const dirty = { dirty: true, text: "Unsaved private edit" };
  const buffers = new Map([["/native/deleted.txt", dirty]]);
  const { get } = setup(
    "/threads/current",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <ToolCall
      tool={{
        id: "edit-one",
        name: "edit",
        input: { file_path: "/native/deleted.txt" },
        result: { ok: true },
      }}
    />,
    buffers,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Open on host" }));
  await screen.findByText("Editor /native/deleted.txt");
  expect(buffers.get("/native/deleted.txt")).toBe(dirty);
  expect(dirty.text).toBe("Unsaved private edit");
  expect(
    get.mock.calls.some(([url]) => url === "/api/host/files/metadata"),
  ).toBe(false);
  expect(screen.getByTestId("chat").textContent).toContain("/threads/current");
});

it("does not offer tool-to-host lookup when sharing is disabled", async () => {
  setup(
    "/threads/current",
    false,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <ToolCall
      tool={{
        id: "edit-one",
        name: "edit",
        input: { file_path: "/native/a.txt" },
      }}
    />,
  );
  await screen.findByText("Edit");
  expect(screen.queryByRole("button", { name: "Open on host" })).toBeNull();
});

it.each(["/new?project=project-one"])(
  "uses the selected local Project for Files, Changes and Terminal on %s",
  async (path) => {
    setup(path);
    await chooseView("Files");
    await screen.findByText("Folder /native");
    await chooseView("Changes");
    await screen.findByText("Repository /native - Diff");
    await chooseView("Terminal");
    await screen.findByText("Terminal context project-one - /native");
  },
);

it.each(["Message"])(
  "returns focus to the composer independently of its accessible name (%s)",
  async (label) => {
    function Content() {
      const returnToChat = useContext(ReturnToChat);
      return (
        <>
          <input aria-label={label} data-composer-editor="" />
          <button onClick={returnToChat}>Return to message</button>
        </>
      );
    }
    setup(
      "/threads/current?native=files",
      true,
      undefined,
      "project-one",
      "project-one",
      ["/native"],
      <Content />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Return to message" }));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("textbox", { name: label }),
      ),
    );
  },
);

it("terminal shortcuts toggle the panel, ignore repeat/modal/composition, and create with the current Project root", async () => {
  setup("/threads/current");
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "New tab" }).hasAttribute("disabled"),
    ).toBe(false),
  );
  const terminalVisible = () =>
    screen.queryByLabelText("Terminal panel")?.hasAttribute("hidden") === false;
  const chord = { code: "Backquote", key: "`", ctrlKey: true };
  fireEvent.keyDown(window, { ...chord, repeat: true });
  fireEvent.keyDown(window, { ...chord, isComposing: true });
  expect(terminalVisible()).toBe(false);
  fireEvent.keyDown(window, chord);
  expect(terminalVisible()).toBe(true);
  fireEvent.keyDown(window, { ...chord, repeat: true });
  expect(terminalVisible()).toBe(true);
  fireEvent.keyDown(window, chord);
  expect(terminalVisible()).toBe(false);
  const dialog = document.createElement("div");
  dialog.setAttribute("role", "dialog");
  document.body.append(dialog);
  fireEvent.keyDown(window, { ...chord, shiftKey: true });
  expect(screen.queryByText(/New terminal request/)).toBeNull();
  dialog.remove();
  fireEvent.keyDown(window, { ...chord, shiftKey: true });
  expect(terminalVisible()).toBe(true);
  expect(
    screen.getByText("New terminal request project-one - /native"),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Open peer resource" }));
  await screen.findByText(/Chat remains mounted \/settings/);
  expect(fireEvent.keyDown(window, chord)).toBe(true);
});

it("keeps Terminal chords disabled and only handles eligible native view actions outside input surfaces", async () => {
  setup(
    "/threads/current",
    true,
    undefined,
    undefined,
    undefined,
    undefined,
    <>
      <div data-browser-screen>
        <button>Remote input</button>
      </div>
      <div data-terminal-input>
        <button>Shell input</button>
      </div>
    </>,
    undefined,
    {
      terminal: "off",
      open_files: "mod-shift-e",
      open_changes: "mod-shift-g",
      toggle_supporting_panel: "mod-j",
    },
  );
  const toggle = await screen.findByRole("button", {
    name: "Close supporting panel",
  });
  expect(toggle.getAttribute("aria-keyshortcuts")).toBe("Control+J");
  const panel = { key: "j", ctrlKey: true };
  const files = { key: "e", ctrlKey: true, shiftKey: true };
  const changes = { key: "g", ctrlKey: true, shiftKey: true };
  for (const target of ["Remote input", "Shell input"]) {
    const input = screen.getByRole("button", { name: target });
    for (const chord of [panel, files, changes]) {
      expect(fireEvent.keyDown(input, chord)).toBe(true);
    }
  }
  for (const shiftKey of [false, true]) {
    expect(
      fireEvent.keyDown(window, {
        key: "`",
        code: "Backquote",
        ctrlKey: true,
        shiftKey,
      }),
    ).toBe(true);
  }
  expect(fireEvent.keyDown(window, panel)).toBe(false);
  await screen.findByRole("button", { name: "Open supporting panel" });
  expect(fireEvent.keyDown(window, files)).toBe(false);
  await screen.findByRole("tabpanel", { name: "Files" });
  expect(fireEvent.keyDown(window, changes)).toBe(false);
  await screen.findByRole("tabpanel", { name: "Changes" });
});

const newChatChord = { key: "o", ctrlKey: true, shiftKey: true };

function setupNewChatShortcut(
  initial: string,
  projectId: string | null = "project-one",
  role?: Schema<"ThreadSummary">["role"],
) {
  return setup(
    initial,
    false,
    undefined,
    projectId,
    undefined,
    undefined,
    undefined,
    undefined,
    { new_chat: "mod-shift-o" },
    undefined,
    role,
  );
}

it.each(["ordinary", "worker"] as const)(
  "opens an independent New chat in the current Project from a %s chat",
  async (role) => {
    setupNewChatShortcut("/threads/current?native=files", "project-one", role);
    await screen.findByRole("heading", { name: "Current chat" });

    expect(fireEvent.keyDown(window, newChatChord)).toBe(false);
    expect(screen.getByTestId("chat").getAttribute("data-location")).toBe(
      "/new?project=project-one",
    );
  },
);

it.each([
  [null, "/new"],
  ["project-removed", "/new?project=project-removed"],
])(
  "uses the current chat's Project ID (%s)",
  async (projectId, destination) => {
    setupNewChatShortcut("/threads/current", projectId);
    await screen.findByRole("heading", { name: "Current chat" });

    fireEvent.keyDown(window, newChatChord);
    expect(screen.getByTestId("chat").getAttribute("data-location")).toBe(
      destination,
    );
  },
);

it("opens New chat at /new while the current chat's Project is unknown", () => {
  const { queries } = setupNewChatShortcut("/threads/current");
  expect(queries.getQueryState(["thread", "current", "detail"])?.status).toBe(
    "pending",
  );

  fireEvent.keyDown(window, newChatChord);
  expect(screen.getByTestId("chat").getAttribute("data-location")).toBe("/new");
});

it.each(["/bot", "/memory?project=project-two"])(
  "opens New chat at /new from %s",
  (initial) => {
    setupNewChatShortcut(initial);

    fireEvent.keyDown(window, newChatChord);
    expect(screen.getByTestId("chat").getAttribute("data-location")).toBe(
      "/new",
    );
  },
);

it("opens New chat at /new from Settings without using the retained Project", async () => {
  setupNewChatShortcut("/threads/current");
  await screen.findByTitle("Current project");
  fireEvent.click(screen.getByRole("button", { name: "Open peer resource" }));

  fireEvent.keyDown(window, newChatChord);
  expect(screen.getByTestId("chat").getAttribute("data-location")).toBe("/new");
});

it.each(["/", "/new?project=project-one"])(
  "returns to the current composer on %s when a separate Files tab is active",
  async (initial) => {
    localStorage.setItem("a13n-harness-ui.native-layout", "tabs");
    setup(
      initial,
      true,
      undefined,
      undefined,
      undefined,
      undefined,
      <textarea aria-label="Draft message" data-composer-editor />,
      undefined,
      { new_chat: "mod-shift-o", open_files: "mod-shift-e" },
    );
    await screen.findByRole("button", { name: "Open supporting panel" });
    expect(
      fireEvent.keyDown(window, { key: "e", ctrlKey: true, shiftKey: true }),
    ).toBe(false);
    const files = await screen.findByRole("tabpanel", { name: "Files" });
    expect(screen.queryByRole("textbox", { name: "Draft message" })).toBeNull();
    expect(fireEvent.keyDown(files, newChatChord)).toBe(false);
    const draft = await screen.findByRole("textbox", { name: "Draft message" });
    await waitFor(() => expect(document.activeElement).toBe(draft));
    expect(screen.getByTestId("chat").getAttribute("data-location")).toBe(
      initial,
    );
  },
);

it.each([false, true])(
  "terminal creation shortcut respects sharing=%s and missing Project context",
  async (sharing) => {
    setup("/threads/current", sharing, undefined, null);
    await screen.findByText("Chat remains mounted /threads/current");
    if (sharing)
      await waitFor(() =>
        expect(
          screen
            .getByRole("button", { name: "New tab" })
            .hasAttribute("disabled"),
        ).toBe(false),
      );
    expect(
      fireEvent.keyDown(window, {
        code: "Backquote",
        ctrlKey: true,
        shiftKey: true,
      }),
    ).toBe(true);
    expect(screen.queryByText(/New terminal request/)).toBeNull();
    if (!sharing) {
      expect(
        fireEvent.keyDown(window, { code: "Backquote", ctrlKey: true }),
      ).toBe(true);
      expect(screen.queryByText(/Terminal context/)).toBeNull();
    }
  },
);

it("keeps Browser and Files in one resizable tabbed supporting pane", async () => {
  setup("/threads/current");
  await chooseView("Browser");
  const browserTab = screen.getByRole("tab", { name: "Browser" });
  expect(await screen.findByRole("tabpanel", { name: "Browser" })).toBeTruthy();
  expect(screen.queryByRole("tabpanel", { name: "Files" })).toBeNull();
  expect(
    screen.getByRole("separator", { name: "Resize supporting panel" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  const newTab = screen.getByRole("tab", { name: "New tab", selected: true });
  fireEvent.click(screen.getByRole("button", { name: "Browser" }));
  expect(screen.getAllByRole("tab", { name: "Browser" })).toHaveLength(1);
  expect(screen.getByRole("tab", { name: "Browser", selected: true })).toBe(
    browserTab,
  );
  expect(screen.getByRole("tab", { name: "New tab" })).toBe(newTab);
  fireEvent.click(newTab);
  expect(screen.getByRole("heading", { name: "Open a new tab" })).toBeTruthy();
  await chooseView("Files");
  expect(await screen.findByRole("tabpanel", { name: "Files" })).toBeTruthy();
  expect(screen.queryByRole("tabpanel", { name: "Browser" })).toBeNull();
});

it("opens browser activity from a closed pane once per Thread without moving composer focus", async () => {
  setup(
    "/threads/current",
    true,
    undefined,
    "project-one",
    "project-one",
    ["/native"],
    <textarea
      aria-label="Draft"
      data-composer-editor
      defaultValue="Keep my draft"
    />,
  );
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "New tab" }).hasAttribute("disabled"),
    ).toBe(false),
  );
  fireEvent.click(
    screen.getByRole("button", { name: "Close supporting panel" }),
  );
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByTestId("chat").parentElement,
    ),
  );
  const draft = screen.getByRole("textbox", { name: "Draft" });
  draft.focus();
  browserActivity("run-new");
  const browser = await screen.findByRole("tab", { name: "Browser" });
  expect(browser.getAttribute("aria-selected")).toBe("true");
  expect(
    screen.getByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
  expect(document.activeElement).toBe(draft);
  fireEvent.click(
    screen.getByRole("button", { name: "Close supporting panel" }),
  );
  browserActivity("run-later");
  expect(
    screen.getByRole("button", { name: "Open supporting panel" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  await screen.findByText("Chat remains mounted /threads/other");
  browserActivity("other-run");
  expect(
    await screen.findByRole("tab", { name: "Browser", selected: true }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Current chat" }));
  await screen.findByText("Chat remains mounted /threads/current");
  browserActivity("run-returned");
  expect(
    screen.getByRole("button", { name: "Open supporting panel" }),
  ).toBeTruthy();
});

it("browser activity suggests the existing Browser without replacing a new tab", async () => {
  setup("/threads/current");
  await chooseView("Browser");
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  expandSupportingPanel();
  live.display.browserActivityRunId = "run-new";
  fireEvent.click(screen.getByRole("tab", { name: "New tab" }));
  const suggestion = await screen.findByRole("button", {
    name: "View browser",
  });
  const newTabs = screen.getAllByRole("tab", { name: "New tab" }).length;
  expect(
    screen.getByRole("tab", { name: "Browser" }).getAttribute("aria-selected"),
  ).toBe("false");
  fireEvent.click(suggestion);
  expect(screen.getAllByRole("tab", { name: "Browser" })).toHaveLength(1);
  expect(
    screen.getByRole("tab", { name: "Browser" }).getAttribute("aria-selected"),
  ).toBe("true");
  expect(screen.getAllByRole("tab", { name: "New tab" })).toHaveLength(newTabs);
});

it("keeps Terminal in the shared pane across layout switches and retains its viewer when closing its tab", async () => {
  const { get } = setup("/threads/current?terminal=terminal-current");
  const terminalTab = await screen.findByRole("tab", { name: "Terminal" });
  const viewer = screen.getByLabelText("Terminal panel");
  const pane = screen.getByRole("tabpanel", { name: "Terminal" });
  expect(pane.contains(viewer)).toBe(true);
  expect(
    pane.parentElement?.contains(
      screen.getByRole("separator", { name: "Resize supporting panel" }),
    ),
  ).toBe(true);
  expect(
    screen.queryByRole("separator", { name: "Resize terminal" }),
  ).toBeNull();
  expandSupportingPanel();
  expect(screen.getByLabelText("Terminal panel")).toBe(viewer);
  expect(screen.getByRole("tab", { name: "Terminal" })).toBe(terminalTab);
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  const newTab = screen.getByRole("tab", { name: "New tab" });
  fireEvent.click(screen.getByRole("button", { name: "Terminal" }));
  expect(screen.getByRole("tab", { name: "New tab" })).toBe(newTab);
  expect(screen.getAllByRole("tab", { name: "Terminal" })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Close tab: Terminal" }));
  expect(viewer.hasAttribute("hidden")).toBe(true);
  await chooseView("Terminal");
  expect(screen.getByLabelText("Terminal panel")).toBe(viewer);
  expect(viewer.hasAttribute("hidden")).toBe(false);
  expect(
    get.mock.calls.filter(([url]) => url === "/api/host/terminals"),
  ).toHaveLength(0);
});

it("snapping the Terminal pane to full-width retains terminal focus and its session", async () => {
  const { focus } = setup("/threads/current?terminal=terminal-current");
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "terminal",
      terminal_id: "terminal-current",
    }),
  );
  for (let i = 0; i < 10; i++) {
    const splitter = screen.queryByRole("separator", {
      name: "Resize supporting panel",
    });
    if (!splitter) break;
    fireEvent.keyDown(splitter, { key: "ArrowLeft" });
  }
  expect(screen.getByRole("tab", { name: "Chat" })).toBeTruthy();
  expect(screen.getByRole("tabpanel", { name: "Terminal" })).toBeTruthy();
  await waitFor(() =>
    expect(focus).toHaveBeenLastCalledWith({
      kind: "terminal",
      terminal_id: "terminal-current",
    }),
  );
});

it("the sidebar toggle maximizes Chat and restores the selected resource beside it", async () => {
  const { focus } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
  );
  const editor = await screen.findByText("Editor /native/first.txt");
  expandSupportingPanel();
  const close = screen.getByRole("button", { name: "Close supporting panel" });
  expect(close.getAttribute("aria-expanded")).toBe("true");
  fireEvent.click(close);
  await waitFor(() => expect(focus).toHaveBeenLastCalledWith(null));
  expect(screen.queryByRole("tabpanel", { name: "first.txt" })).toBeNull();
  expect(screen.queryByRole("tab", { name: "Chat" })).toBeNull();
  const open = screen.getByRole("button", { name: "Open supporting panel" });
  expect(open.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(open);
  expect(screen.getByText("Editor /native/first.txt")).toBe(editor);
  expect(
    screen.getByRole("separator", { name: "Resize supporting panel" }),
  ).toBeTruthy();
  expandSupportingPanel();
  fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
  fireEvent.click(
    screen.getByRole("button", { name: "Open supporting panel" }),
  );
  expect(
    screen.getByRole("separator", { name: "Resize supporting panel" }),
  ).toBeTruthy();
  expect(screen.getByText("Editor /native/first.txt")).toBe(editor);
});

it("remembers each chat's supporting-panel choice across navigation and remounts", async () => {
  setup("/threads/current");
  fireEvent.click(
    await screen.findByRole("button", { name: "Close supporting panel" }),
  );
  expect(localStorage.getItem("a13n-harness-ui.native-panel.current")).toBe(
    "closed",
  );
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  expect(
    await screen.findByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
  // Give the other chat an explicit open choice, then return to the closed one.
  restoreSideBySide();
  fireEvent.click(screen.getByRole("button", { name: "Current chat" }));
  expect(
    await screen.findByRole("button", { name: "Open supporting panel" }),
  ).toBeTruthy();
  expect(localStorage.getItem("a13n-harness-ui.native-panel.other")).toBe(
    "open",
  );
  fireEvent.click(screen.getByRole("button", { name: "Open peer resource" }));
  fireEvent.click(screen.getByRole("button", { name: "Current chat" }));
  expect(
    await screen.findByRole("button", { name: "Open supporting panel" }),
  ).toBeTruthy();

  cleanup();
  setup("/threads/other");
  expect(
    await screen.findByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Current chat" }));
  expect(
    await screen.findByRole("button", { name: "Open supporting panel" }),
  ).toBeTruthy();
});

it("keeps New chat's choice separate without updating the old global preference", async () => {
  localStorage.clear();
  localStorage.setItem("a13n-harness-ui.native-panel", "closed");
  setup("/new");
  fireEvent.click(
    await screen.findByRole("button", { name: "Open supporting panel" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Current chat" }));
  expect(
    await screen.findByRole("button", { name: "Open supporting panel" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "New chat" }));
  expect(
    await screen.findByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
  expect(localStorage.getItem("a13n-harness-ui.native-panel")).toBe("closed");
  expect(localStorage.getItem("a13n-harness-ui.native-panel.new")).toBe("open");
  expect(
    localStorage.getItem("a13n-harness-ui.native-panel.current"),
  ).toBeNull();
});

it("explicit native links reopen only their destination chat's saved closed panel", async () => {
  localStorage.setItem("a13n-harness-ui.native-panel.current", "closed");
  localStorage.setItem("a13n-harness-ui.native-panel.other", "closed");
  setup("/threads/other");
  await screen.findByRole("button", { name: "Open supporting panel" });
  fireEvent.click(screen.getByRole("button", { name: "Open peer repository" }));
  await screen.findByText("Repository /other-repository - Diff");
  expect(
    screen.getByRole("button", { name: "Close supporting panel" }),
  ).toBeTruthy();
  expect(localStorage.getItem("a13n-harness-ui.native-panel.current")).toBe(
    "open",
  );
  fireEvent.click(screen.getByRole("button", { name: "Another chat" }));
  expect(
    await screen.findByRole("button", { name: "Open supporting panel" }),
  ).toBeTruthy();
  expect(localStorage.getItem("a13n-harness-ui.native-panel.other")).toBe(
    "closed",
  );
});

it("keeps only Chat details in the reserved Bot Activity actions", async () => {
  setup("/threads/thread_bot");
  const actions = await screen.findByRole("button", { name: "Chat actions" });
  fireEvent.click(actions);
  expect(
    await screen.findByRole("menuitem", { name: "Chat details" }),
  ).toBeTruthy();
  expect(screen.queryByRole("menuitem", { name: "Share" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Rename" })).toBeNull();
});

it("keeps the selected diff across the Changes split breakpoint and retains the split when the pane is hidden", async () => {
  localStorage.setItem("a13n-harness-ui.native-panel.current", "open");
  let explorerWidth = 800;
  const rectSpy = vi
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockImplementation(function (this: HTMLElement) {
      const width =
        this.getAttribute("aria-label") === "File explorer" ? explorerWidth : 0;
      return {
        x: 0,
        y: 0,
        top: 0,
        left: 0,
        bottom: 600,
        right: width,
        width,
        height: 600,
        toJSON: () => ({}),
      };
    });
  try {
    const { focus } = setup("/threads/current");
    let measureExplorer: ResizeObserverCallback | undefined;
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(private callback: ResizeObserverCallback) {}
        observe(target: Element) {
          if (target.getAttribute("aria-label") === "File explorer")
            measureExplorer = this.callback;
        }
        disconnect() {}
      },
    );
    await chooseView("Changes");
    await screen.findByText("Repository /native - Diff");

    fireEvent.click(screen.getByRole("button", { name: "Publish choices" }));
    // Auto-selects the first change and keeps both the tree and DiffView visible.
    expect(await screen.findByText("Patch first.txt")).toBeTruthy();
    expect(
      screen.getByText("Repository /native - Diff first.txt"),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Back to changes" }),
    ).toBeNull();
    expect(
      screen.getByTestId("mock-diff-view").getAttribute("data-picker"),
    ).toBe("false");

    const diff = screen.getByTestId("mock-diff-view");
    const diffAction = screen.getByRole("button", { name: "Open diff file" });
    act(() => diffAction.focus());
    expect(focus).toHaveBeenLastCalledWith({
      kind: "changes",
      repository_root: "/native",
      path: "first.txt",
      comparison: "unstaged",
    });
    const resize = (width: number) =>
      act(() =>
        measureExplorer!(
          [{ contentRect: { width } }] as ResizeObserverEntry[],
          {} as ResizeObserver,
        ),
      );
    resize(719);
    expect(
      screen.getByRole("button", { name: "Back to changes" }),
    ).toBeTruthy();
    expect(screen.getByTestId("mock-diff-view")).toBe(diff);
    expect(document.activeElement).toBe(diffAction);
    expect(diff.getAttribute("data-picker")).toBe("true");
    resize(720);
    expect(screen.getByTestId("mock-diff-view")).toBe(diff);
    expect(document.activeElement).toBe(diffAction);
    expect(diff.getAttribute("data-picker")).toBe("false");

    explorerWidth = 0;
    fireEvent.click(
      screen.getByRole("button", { name: "Close supporting panel" }),
    );
    resize(0);
    fireEvent.click(
      screen.getByRole("button", { name: "Open supporting panel" }),
    );
    // Before the observer delivers the next real width, keep the existing layout.
    expect(screen.getByTestId("mock-diff-view")).toBe(diff);
    expect(diff.getAttribute("data-picker")).toBe("false");
    expect(
      screen.queryByRole("button", { name: "Back to changes" }),
    ).toBeNull();

    // Clicking another change updates DiffView in place and requests a jump.
    const initialRequest = diff.getAttribute("data-navigation-request");
    fireEvent.click(screen.getByRole("button", { name: "Select staged diff" }));
    expect(await screen.findByText("Patch second.txt")).toBeTruthy();
    expect(
      screen.getByText("Repository /native - Diff second.txt"),
    ).toBeTruthy();

    expect(screen.getByTestId("mock-diff-view")).toBe(diff);
    const explicitRequest = diff.getAttribute("data-navigation-request");
    expect(explicitRequest).not.toBe(initialRequest);

    // A scroll-spy update changes the sidebar and presence without requesting a jump.
    fireEvent.click(
      screen.getByRole("button", { name: "Scroll to first diff" }),
    );
    expect(
      screen.getByText("Repository /native - Diff first.txt"),
    ).toBeTruthy();
    expect(screen.getByTestId("mock-diff-view")).toBe(diff);
    expect(diff.getAttribute("data-navigation-request")).toBe(explicitRequest);
    expect(focus).toHaveBeenLastCalledWith({
      kind: "changes",
      repository_root: "/native",
      path: "first.txt",
      comparison: "unstaged",
    });

    // Collapsing the tree sidebar hides it and enables DiffView's quick file picker.
    const hideTree = screen.getByRole("button", { name: "Hide changed files" });
    fireEvent.click(hideTree);
    expect(
      screen.getByRole("button", { name: "Show changed files" }),
    ).toBeTruthy();
    expect(
      screen.getByTestId("mock-diff-view").getAttribute("data-picker"),
    ).toBe("true");
  } finally {
    rectSpy.mockRestore();
  }
});

it("keeps single-column Changes on narrow panes and retains the last selected file on Back to changes", async () => {
  localStorage.setItem("a13n-harness-ui.native-panel.current", "open");
  setup("/threads/current");
  await chooseView("Changes");
  await screen.findByText("Repository /native - Diff");

  fireEvent.click(screen.getByRole("button", { name: "Select staged diff" }));
  expect(await screen.findByText("Patch second.txt")).toBeTruthy();
  expect(screen.getByTestId("mock-diff-view").getAttribute("data-picker")).toBe(
    "true",
  );

  fireEvent.click(screen.getByRole("button", { name: "Back to changes" }));
  await waitFor(() =>
    expect(screen.queryByText("Patch second.txt")).toBeNull(),
  );
  expect(screen.getByText("Repository /native - Diff")).toBeTruthy();
  expect(
    screen.getByTestId("mock-changes").getAttribute("data-highlighted"),
  ).toBe("second.txt");
});

it("reports only the visible active workspace tab to Apps", async () => {
  const { activeTab } = setup(
    "/threads/current?native=files&native_path=%2Fnative%2Ffirst.txt",
  );
  await screen.findByText("Editor /native/first.txt");
  expect(activeTab).toHaveBeenLastCalledWith({
    kind: "file",
    path: "/native/first.txt",
  });
  fireEvent.click(
    screen.getByRole("button", { name: "Close supporting panel" }),
  );
  expect(activeTab).toHaveBeenLastCalledWith(undefined);
  fireEvent.click(
    screen.getByRole("button", { name: "Open supporting panel" }),
  );
  expect(activeTab).toHaveBeenLastCalledWith({
    kind: "file",
    path: "/native/first.txt",
  });
  fireEvent.click(screen.getByRole("button", { name: "New tab" }));
  expect(activeTab).toHaveBeenLastCalledWith(undefined);
});

it("reports an active side in the header even after Back to main", async () => {
  const { post } = setup(
    "/threads/current",
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    true,
  );
  post.mockResolvedValue({
    data: {
      kind: "side",
      epoch: "process",
      revision: 1,
      side: { side_id: "side-one", turn_id: null, messages: [] },
    },
  });
  const header = await screen.findByRole("button", {
    name: "Ask a side question",
  });
  expect(header.getAttribute("aria-pressed")).toBe("false");
  fireEvent.click(header);
  fireEvent.click(await screen.findByRole("button", { name: "Back to main" }));
  expect(header.getAttribute("aria-pressed")).toBe("true");
  expect(screen.queryByRole("textbox", { name: "Side question" })).toBeNull();
  fireEvent.click(header);
  await screen.findByRole("textbox", { name: "Side question" });
  expect(post).toHaveBeenCalledTimes(2);
  expect(post.mock.calls[1]?.[1].body).toEqual({
    question: null,
    fresh: false,
  });
});

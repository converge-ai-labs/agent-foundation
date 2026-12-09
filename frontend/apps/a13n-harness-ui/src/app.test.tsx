// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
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
import { parse } from "yaml";
import { useContext, useEffect } from "react";
import { appearanceStore } from "./appearance/store";
import { BrowserApp } from "./app";
import { useHostActions, useHostContext } from "./app-plugins/context";
import { HostIcon, type AppIcon } from "./app-plugins/icons";
import type { AppContribution } from "./app-plugins/contract";
import { NewDraftStore } from "./conversations/new-draft";
import { FileBuffer, FileBuffers } from "./native/buffer";
import { ThreadDraft } from "./conversations/draft";
import { ComposerDrafts } from "./conversations/composer";
import * as pageLifecycle from "./page-lifecycle";
import { i18n } from "./i18n";
import { Realtime } from "./transport/realtime";
import * as push from "./shell/push";
import { IDBFactory } from "fake-indexeddb";
import {
  focusManager,
  onlineManager,
  QueryClient,
  useQueryClient,
} from "@tanstack/react-query";

const appLoaders = {
  module: vi.fn(async () => ({ default: {} as AppContribution })),
  style: async () => {},
};
vi.mock("./app-plugins/registry", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("./app-plugins/registry")>();
  return {
    ...actual,
    AppPluginsProvider: (
      props: React.ComponentProps<typeof actual.AppPluginsProvider>,
    ) => <actual.AppPluginsProvider {...props} loaders={appLoaders} />,
  };
});

function appInventory(home = "fixture") {
  return {
    apps: [
      {
        app_id: "fixture",
        name: "Fixture",
        version: "1",
        enabled: true,
        origin: "local/fixture",
        source: "local",
        surfaces: ["home"],
        harness_plugin: true,
        native_attachments: 0,
        backend: "absent",
        bridge: 1,
        entry_url: "/api/app-plugins/fixture/assets/1/index.js",
      },
    ],
    diagnostics: [],
    surfaces: {
      home,
      notification_presenter: "core",
      notification_urgent: "core",
    },
  };
}

const status = {
  api_version: "1",
  version: "1.2.3rc2",
  app: { state: "ready", object_count: 0 },
  features: { page_presence: false },
  access: "api_key",
  host: "localhost",
};
const source = {
  relative_path: "agents/assistant.yaml",
  source_digest: "a",
  resource_kind: "agent",
  resource_ids: ["agent-assistant"],
  writable: true,
  content_available: true,
  generation_digest: "g",
  content:
    'schema_version: "1"\nkind: agent\nid: agent-assistant\nname: Assistant\nmodel: null\ninstructions: Original\n',
};
function json(body: unknown, code = 200) {
  return new Response(JSON.stringify(body), {
    status: code,
    headers: { "Content-Type": "application/json" },
  });
}
function fixture(request: Request): Response | Promise<Response> {
  const path = decodeURIComponent(new URL(request.url).pathname);
  if (path === "/api/web-providers") return json({ types: [], accounts: [] });
  if (path === "/api/subscriptions")
    return json({
      accounts: [
        {
          account: {
            id: "acct-codex-default",
            name: "Codex default",
            provider: "codex",
            enabled: true,
          },
          authentication: {
            usable: false,
            availability: "absent",
            required_action: "login",
          },
          usage: { observed_at: 0 },
        },
      ],
      groups: [],
      adoption: {},
    });
  if (path.startsWith("/api/subscriptions/accounts/"))
    return json({
      usable: false,
      availability: "absent",
      required_action: "login",
      shared_with_cli: false,
    });
  if (path === "/api/status") return json(status);
  if (path === "/api/app-plugins/")
    return json({
      apps: [],
      diagnostics: [],
      surfaces: {
        home: "core",
        notification_presenter: "core",
        notification_urgent: "core",
      },
    });
  if (path === "/api/app-plugins/session/clear")
    return new Response(null, { status: 204 });
  if (path === "/api/update-notices")
    return json({
      current_version: status.version,
      latest_stable: null,
      advisories: [],
      install_method: "other",
    });
  if (path === "/api/threads") return json({ threads: [], total: 0 });
  if (path === "/api/threads/activity")
    return json({ rows: [], total: 0, next_cursor: null });
  if (path === "/api/setup")
    return json({
      needed: true,
      providers: [],
      agents: {},
      projects: {},
      project_paths: {},
      configuration_path: "/tmp/config.yaml",
      system_prompt: "Be helpful.",
    });
  if (path === "/api/models/choices")
    return json({
      connections: [
        {
          id: "codex",
          account: {
            provider: "codex",
            label: "Codex",
            managed_accounts: true,
            login_methods: ["device", "browser"],
          },
        },
        {
          id: "grok-subscription",
          account: {
            provider: "grok",
            label: "Grok",
            managed_accounts: true,
            login_methods: ["device", "browser"],
          },
        },
      ],
    });
  if (path === "/api/agents/agent-assistant/tool-search")
    return json({
      agent_id: "agent-assistant",
      tool_search: { groups: {} },
      sources: [],
    });
  if (path === "/api/selectors")
    return json({
      agents: [],
      environments: [],
      harness_plugins: [],
      environment_run_extensions: [],
      mcp_servers: [],
    });
  if (path === "/api/configuration/sources")
    return json({ generation_digest: "g", sources: [source] });
  if (path === "/api/configuration/sources/agents/assistant.yaml")
    return json(source);
  return json([]);
}
const geometry = [
  [Element.prototype, "getAnimations"],
  [Range.prototype, "getClientRects"],
] as const;
const geometryDescriptors = geometry.map(([target, key]) =>
  Object.getOwnPropertyDescriptor(target, key),
);

beforeEach(() => {
  appLoaders.module.mockReset();
  vi.spyOn(Realtime.prototype, "subscribe").mockImplementation(
    (subscription) => {
      let active = true;
      const emit = () =>
        queueMicrotask(() => {
          if (!active) return;
          if (subscription.stream === "focus") {
            subscription.state("Reconnecting");
            return;
          }
          subscription.receive({
            kind: "open",
            resume_cursor: "epoch:1",
            resumed: false,
          });
        });
      emit();
      const close = () => {
        active = false;
      };
      close.restart = emit;
      close.retry = emit;
      return close;
    },
  );
  vi.stubGlobal("indexedDB", new IDBFactory());
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }));
  // jsdom has no layout or Web Animations API.
  Object.defineProperty(Element.prototype, "getAnimations", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
  localStorage.clear();
  window.history.replaceState(null, "", "/");
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) => Promise.resolve(fixture(request))),
  );
});
afterEach(() => {
  cleanup();
  geometry.forEach(([target, key], index) => {
    const descriptor = geometryDescriptors[index];
    if (descriptor) Object.defineProperty(target, key, descriptor);
    else Reflect.deleteProperty(target, key);
  });
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("refreshes incomplete ACP options on opening Agent & Model in a saved chat", async () => {
  await i18n.changeLanguage("en");
  localStorage.setItem("a13n-harness-ui.api-key", "retained-key");
  vi.spyOn(ThreadDraft.prototype, "connect").mockImplementation(function (
    this: ThreadDraft,
  ) {
    this.status = "Connected";
    this.notify();
    return { close() {}, presence() {} };
  });
  const threadPath = "/api/threads/external";
  const optionsPath = `${threadPath}/acp-options`;
  window.history.replaceState(null, "", "/threads/external");
  const configuration = {
    agent_source: { kind: "acp_agent", id: "external" },
    version: 1,
  };
  const mode = {
    id: "mode",
    name: "Mode",
    value: "default",
    choices: [{ value: "default", name: "Default" }],
  };
  const model = {
    id: "engine",
    category: "model",
    name: "Model",
    value: "",
    choices: [
      { value: "model-a", name: "Fixture Model A" },
      { value: "model-b", name: "Fixture Model B" },
    ],
  };
  let now = Date.now();
  vi.spyOn(Date, "now").mockImplementation(() => now);
  let reads = 0;
  let staleRead: AbortSignal | undefined;
  let finishBackgroundRead!: () => void;
  const backgroundReadReady = new Promise<void>(
    (resolve) => (finishBackgroundRead = resolve),
  );
  let finishWrite!: () => void;
  let finishStaleRead!: () => void;
  const writeReady = new Promise<void>((resolve) => (finishWrite = resolve));
  const staleReadReady = new Promise<void>(
    (resolve) => (finishStaleRead = resolve),
  );
  const writes: unknown[] = [];
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    if (path === "/api/setup") return json({ needed: false });
    if (path === "/api/selectors")
      return json({
        agents: [
          { agent_id: "external", name: "Fixture Agent", kind: "acp_agent" },
        ],
        environments: [],
        models: [],
      });
    if (path === "/api/threads/configuration-preview")
      return json({ configuration });
    if (path === threadPath)
      return json({
        available_actions: ["run"],
        thread: {
          configuration,
          thread_id: "external",
          title: "Fixture chat",
          root_activity: { state: "inactive" },
          archived: false,
          metadata_version: 1,
          role: "ordinary",
        },
      });
    if (path === `${threadPath}/inputs` || path === `${threadPath}/transcript`)
      return json({ entries: [], turns: [], next_cursor: null });
    if (path === `${threadPath}/children`)
      return json({ executions: [], next_cursor: null });
    if (path === `${threadPath}/work`)
      return json({ tasks: { completed: 0, total: 0 }, notes: { total: 0 } });
    if (path === optionsPath) {
      if (request.method === "GET") {
        const options = ++reads === 1 ? [mode] : [mode, model];
        if (reads === 3) {
          await backgroundReadReady;
          request.signal.throwIfAborted();
          return json([mode, { ...model, value: "model-b" }]);
        }
        if (reads === 4) {
          staleRead = request.signal;
          await staleReadReady;
          return json([mode, { ...model, value: "model-b" }]);
        }
        return json(options);
      }
      writes.push(await request.json());
      await writeReady;
      request.signal.throwIfAborted();
      return json([mode, { ...model, value: "model-a" }]);
    }
    return fixture(request);
  });

  try {
    render(<BrowserApp />);
    // The first saved chat waits for the cold route and its initial reads.
    const panel = await screen.findByLabelText<HTMLButtonElement>(
      "Agent & Model settings",
      { selector: "button" },
    );
    await waitFor(() => expect(reads).toBe(1));
    expect(panel.textContent).not.toContain("Fixture Model A");
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await user.click(panel);
    const row = await screen.findByRole("button", { name: "Model" });
    expect(within(row).getByText("Not selected")).toBeTruthy();
    expect(panel.textContent).toContain("No model selected");
    expect(reads).toBe(2);
    await user.keyboard("{Escape}");
    // A complete catalog stays fresh past both the workbench polling interval
    // and the normal query stale time.
    now += 60_000;
    await user.click(panel);
    expect(
      within(await screen.findByRole("button", { name: "Model" })).getByText(
        "Not selected",
      ),
    ).toBeTruthy();
    expect(reads).toBe(2);
    const summary = vi
      .mocked(Realtime.prototype.subscribe)
      .mock.calls.find(([stream]) => stream.stream === "summary")?.[0];
    const invalidateOptions = (sequence: number) =>
      act(() =>
        summary!.receive({
          kind: "invalidation",
          resume_cursor: `epoch:${sequence}`,
          event: {
            kind: "acp_options",
            epoch: "epoch",
            sequence,
            thread_id: "external",
          },
        }),
      );
    await user.keyboard("{Escape}");
    const composer = screen.getByRole("region", {
      name: "Message composer",
    });
    await user.type(within(composer).getByRole("textbox"), "a");
    const send = screen.getByRole<HTMLButtonElement>("button", {
      name: "Send",
    });
    await waitFor(() => expect(send.disabled).toBe(false));
    invalidateOptions(2);
    await waitFor(() => expect(reads).toBe(3));
    expect(panel.querySelector("[data-acp-loading]")).toBeNull();
    expect(send.disabled).toBe(false);
    await act(async () => finishBackgroundRead());
    await waitFor(() => expect(panel.textContent).toContain("Fixture Model B"));
    await user.click(panel);
    await user.click(await screen.findByRole("button", { name: "Model" }));
    await user.click(screen.getByRole("button", { name: "Fixture Model A" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    await user.keyboard("{Escape}");
    await waitFor(() =>
      expect(panel.getAttribute("aria-expanded")).toBe("false"),
    );
    await user.click(panel);
    expect(reads).toBe(3);
    // A genuinely concurrent read may still be admitted by an observation.
    // The successful PUT must cancel it before updating the cache.
    invalidateOptions(3);
    await waitFor(() => expect(reads).toBe(4));
    finishWrite();
    await waitFor(() => expect(panel.textContent).toContain("Fixture Model A"));
    expect(staleRead?.aborted).toBe(true);
    await act(async () => finishStaleRead());
    expect(panel.textContent).toContain("Fixture Model A");
    expect(writes).toEqual([{ id: "engine", value: "model-a" }]);
  } finally {
    finishBackgroundRead();
    finishWrite();
    finishStaleRead();
  }
}, 15_000);

it.each(["inactive", "running"] as const)(
  "shows retained ACP choices in a cold %s Thread without prewarming the peer",
  async (state) => {
    await i18n.changeLanguage("en");
    localStorage.setItem("a13n-harness-ui.api-key", "retained-key");
    window.history.replaceState(null, "", "/threads/external");
    vi.spyOn(ThreadDraft.prototype, "connect").mockImplementation(function (
      this: ThreadDraft,
    ) {
      this.status = "Connected";
      this.notify();
      return { close() {}, presence() {} };
    });
    const agent = {
      agent_id: "external",
      name: "Fixture Agent",
      kind: "acp_agent",
      preset: "antigravity",
    };
    let reads = 0;
    let finishCatalog!: () => void;
    const catalogReady = new Promise<void>(
      (resolve) => (finishCatalog = resolve),
    );
    vi.mocked(fetch).mockImplementation(async (input) => {
      const request = input as Request;
      const path = new URL(request.url).pathname;
      if (path === "/api/setup") return json({ needed: false });
      if (path === "/api/selectors")
        return json({ agents: [agent], environments: [], models: [] });
      if (path === "/api/threads/external")
        return json({
          available_actions: state === "inactive" ? ["run"] : ["cancel"],
          model_display: {
            agent_name: agent.name,
            model_name: "Gemini 3 Pro",
            thinking_summary: "High reasoning",
          },
          thread: {
            configuration: {
              agent_source: { kind: "acp_agent", id: agent.agent_id },
              version: 1,
            },
            thread_id: "external",
            title: "Retained ACP chat",
            root_activity:
              state === "inactive"
                ? { state }
                : { state, receipt_id: "receipt-one", run_id: "run-one" },
            archived: false,
            metadata_version: 1,
            role: "ordinary",
          },
        });
      if (path.endsWith("/transcript") || path.endsWith("/inputs"))
        return json({ entries: [], turns: [], next_cursor: null });
      if (path.endsWith("/children"))
        return json({ executions: [], next_cursor: null });
      if (path.endsWith("/work"))
        return json({ tasks: { completed: 0, total: 0 }, notes: { total: 0 } });
      if (path === "/api/operations/receipt-one")
        return json(
          state === "inactive"
            ? null
            : {
                receipt: { receipt_id: "receipt-one", thread_id: "external" },
                status: "running",
                run_id: "run-one",
                available_actions: ["cancel"],
              },
        );
      if (path === "/api/threads/external/acp-options") {
        reads++;
        await catalogReady;
        return json([
          {
            id: "model",
            name: "Model",
            value: "gemini-3-pro",
            choices: [{ value: "gemini-3-pro", name: "Gemini 3 Pro (live)" }],
          },
        ]);
      }
      return fixture(request);
    });
    render(<BrowserApp />);
    const panel = await screen.findByLabelText<HTMLButtonElement>(
      "Agent & Model settings",
      { selector: "button" },
    );
    await waitFor(() => expect(panel.textContent).toContain("Gemini 3 Pro"));
    expect(panel.textContent).toContain("High reasoning");
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    if (state === "running") {
      await user.click(panel);
      expect(reads).toBe(0);
      return;
    }
    const composer = screen.getByRole("region", { name: "Message composer" });
    await user.type(within(composer).getByRole("textbox"), "a");
    const send = screen.getByRole<HTMLButtonElement>("button", {
      name: "Send",
    });
    await waitFor(() => expect(send.disabled).toBe(false));
    expect(reads).toBe(0);
    await user.click(panel);
    await screen.findByText("Loading Agent options…");
    expect(reads).toBe(1);
    expect(send.disabled).toBe(false);
    await act(async () => finishCatalog());
    await waitFor(() =>
      expect(panel.textContent).toContain("Gemini 3 Pro (live)"),
    );
    expect(reads).toBe(1);
  },
  15_000,
);

it("observes Memory with the shared Thread viewer and scoped files without mounting an editor", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "retained-key");
  window.history.replaceState(null, "", "/memory");
  const reads: string[] = [];
  const thread = {
    thread_id: "memory-global",
    memory_scope: "global",
    title: "Global memory",
    created_at: "2026-09-01",
    updated_at: "2026-09-01",
    metadata_version: 1,
    archived: false,
    continuation_state: "selected",
    root_activity: { state: "inactive" },
    configuration: {
      version: 1,
      agent_source: { kind: "memory", id: "memory" },
      environment_profile_id: "environment-native",
    },
  };
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const url = new URL(request.url);
    reads.push(url.pathname + url.search);
    expect(request.method).toBe("GET");
    if (url.pathname === "/api/status")
      return json({
        ...status,
        app: {
          ...status.app,
          memory_organization: {
            memory_enabled: true,
            availability: "disabled",
          },
        },
      });
    if (url.pathname === "/api/bot")
      return json({
        state: {},
        available: false,
        enabled: true,
        heartbeat_enabled: false,
        interval_seconds: 3600,
      });
    if (url.pathname === "/api/projects")
      return json([{ project_id: "project-main", name: "Main" }]);
    if (url.pathname === "/api/threads") {
      if (url.searchParams.get("unread") === "true")
        return json({ threads: [], total: 0 });
      expect(url.searchParams.get("memory")).toBe("true");
      return json({
        threads: url.searchParams.has("project_id") ? [] : [thread],
        total: 1,
      });
    }
    if (url.pathname === "/api/threads/memory-global")
      return json({ thread, available_actions: [], continuation_id: "saved" });
    if (url.pathname === "/api/threads/memory-global/mcp/inputs")
      return json([]);
    if (url.pathname === "/api/threads/memory-global/inputs")
      return json({ turns: [], next_cursor: null });
    if (url.pathname.endsWith("/transcript"))
      return json({
        continuation_id: "saved",
        entries: [],
        turns: [],
        next_cursor: null,
      });
    if (url.pathname.endsWith("/children"))
      return json({ executions: [], next_cursor: null });
    if (url.pathname === "/api/memory/files")
      return json([{ path: "MEMORY.md" }]);
    if (url.pathname === "/api/memory/file")
      return json({
        path: "MEMORY.md",
        text: url.searchParams.has("project_id")
          ? "Project-only memory"
          : "Global-only memory",
      });
    return fixture(request);
  });
  render(<BrowserApp />);
  await screen.findByText("Global-only memory");
  expect(
    screen.getByRole("tab", { name: "Files" }).getAttribute("aria-selected"),
  ).toBe("true");
  expect(screen.queryByRole("button", { name: "Usage & details" })).toBeNull();
  fireEvent.click(screen.getByRole("tab", { name: "History" }));
  await screen.findByRole("button", { name: "Usage & details" });
  await waitFor(() =>
    expect(
      vi
        .mocked(Realtime.prototype.subscribe)
        .mock.calls.some(
          ([channel]) =>
            channel.stream === "focus" && channel.root === "memory-global",
        ),
    ).toBe(true),
  );
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.queryByRole("button", { name: "Send" })).toBeNull();
  expect(
    reads.some((path) =>
      /memory-global\/draft|configuration-preview/.test(path),
    ),
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Usage & details" }));
  await screen.findByRole("dialog", { name: "Chat details" });
  expect(
    screen.getByRole("tab", { name: "Activity" }).getAttribute("aria-selected"),
  ).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  fireEvent.click(screen.getByRole("link", { name: "Main" }));
  await screen.findByText("Project-only memory");
  expect(
    screen.getByRole("tab", { name: "Files" }).getAttribute("aria-selected"),
  ).toBe("true");
  fireEvent.click(screen.getByRole("tab", { name: "History" }));
  await screen.findByText("No updates yet");
  expect(screen.queryByText("Global-only memory")).toBeNull();
  expect(screen.queryByRole("button", { name: "Usage & details" })).toBeNull();
  expect(reads.some((path) => path.includes("project_id=project-main"))).toBe(
    true,
  );
  fireEvent.click(screen.getByRole("link", { name: "Back to chats" }));
  const shortcuts = await screen.findByRole("navigation", {
    name: "Chat shortcuts",
  });
  fireEvent.click(within(shortcuts).getByRole("link", { name: "Bot" }));
  await waitFor(() => expect(window.location.pathname).toBe("/bot"));
});

it("avoids a redundant startup screen or login flash while checking a retained key", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "retained-key");
  window.history.replaceState(
    null,
    "",
    "/settings/source?path=agents%2Fassistant.yaml",
  );
  let release!: () => void;
  const delayed = new Promise<void>((resolve) => {
    release = resolve;
  });
  const requests: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      requests.push(path);
      if (path === "/api/status") await delayed;
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  expect(screen.queryByText("Connecting to Harness UI…")).toBeNull();
  expect(screen.queryByLabelText("API key")).toBeNull();
  expect(screen.queryByLabelText("Name")).toBeNull();
  expect(requests).toEqual(["/api/status"]);
  release();
  await screen.findByLabelText("Name");
  expect(
    screen.queryByRole("heading", { name: "Log in to Harness UI" }),
  ).toBeNull();
  expect(window.location.pathname + window.location.search).toBe(
    "/settings/source?path=agents%2Fassistant.yaml",
  );
});

it("distinguishes an unavailable listener from rejected credentials and automatically retries the same key", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "retained-key");
  let unavailable = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      if (unavailable) throw new TypeError("Network unavailable");
      expect(request.headers.get("Authorization")).toBe("Bearer retained-key");
      return fixture(request);
    }),
  );
  vi.useFakeTimers();
  try {
    render(<BrowserApp />);
    await act(() => vi.advanceTimersByTimeAsync(1600));
    expect(
      screen.getByRole("status", { name: "Server connection" }),
    ).toBeTruthy();
    expect(screen.queryByLabelText("API key")).toBeNull();
    unavailable = false;
    await act(() => vi.advanceTimersByTimeAsync(2500));
    vi.useRealTimers();
    fireEvent.click(
      await screen.findByRole("button", { name: "Workspace menu" }),
    );
    await screen.findByRole("menuitem", { name: "Settings" });
    expect(localStorage.getItem("a13n-harness-ui.api-key")).toBe(
      "retained-key",
    );
  } finally {
    vi.useRealTimers();
  }
});

it("consumes the fragment before all network requests and retains only an accepted key", async () => {
  window.history.replaceState(null, "", "/#api_key=generated%2Bkey&keep=yes");
  const fetcher = vi.fn((request: Request) => {
    expect(window.location.hash).toBe("#keep=yes");
    expect(request.headers.get("Authorization")).toBe("Bearer generated+key");
    expect(request.url).not.toContain("generated");
    return Promise.resolve(fixture(request));
  });
  vi.stubGlobal("fetch", fetcher);
  render(<BrowserApp />);
  await userEvent.click(
    await screen.findByRole("button", { name: "Workspace menu" }),
  );
  await screen.findByRole("menuitem", { name: "Settings" });
  expect(localStorage.getItem("a13n-harness-ui.api-key")).toBe("generated+key");
  expect(document.body.textContent).not.toContain("generated+key");
});

it("starts login quietly and reports a rejected key only after an attempt", async () => {
  appearanceStore().setCompanion("default");
  const fetcher = vi.fn((_request: Request) => Promise.resolve(json({}, 401)));
  vi.stubGlobal("fetch", fetcher);
  render(<BrowserApp />);
  const input = await screen.findByLabelText("Instance API key");
  expect(document.activeElement).toBe(input);
  expect(screen.queryByRole("button", { name: /Desktop pet/ })).toBeNull();
  expect(
    fetcher.mock.calls.some(
      ([r]) => new URL(r.url).pathname === "/api/host-activity",
    ),
  ).toBe(false);
  act(() => appearanceStore().reset());
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByRole("button", { name: "Log in" })).toHaveProperty(
    "disabled",
    true,
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  fireEvent.change(input, { target: { value: "incorrect-key" } });
  await user.click(screen.getByRole("button", { name: "Log in" }));
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "This instance key wasn't accepted. Check it and try again.",
  );
  expect(localStorage.getItem("a13n-harness-ui.api-key")).toBeNull();
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("accepts a replacement key after authentication failure without replaying mutations", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "old-key");
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) =>
      Promise.resolve(
        request.headers.get("Authorization") === "Bearer old-key"
          ? json({}, 401)
          : fixture(request),
      ),
    ),
  );
  render(<BrowserApp />);
  await screen.findByText(
    "This instance key wasn't accepted. Check it and try again.",
  );
  fireEvent.change(screen.getByLabelText("Instance API key"), {
    target: { value: "new-key" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await userEvent.click(
    await screen.findByRole("button", { name: "Workspace menu" }),
  );
  await screen.findByRole("menuitem", { name: "Settings" });
  expect(localStorage.getItem("a13n-harness-ui.api-key")).toBe("new-key");
});

it("supports explicit server bypass without inventing a frontend version", async () => {
  window.history.replaceState(null, "", "/settings/diagnostics");
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) => {
      expect(request.headers.has("Authorization")).toBe(false);
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (path === "/api/status")
        return json({
          ...status,
          version: "0.0.0",
          access: "dangerous_bypass",
        });
      if (path === "/api/update-notices")
        return json({
          current_version: "0.0.0",
          latest_stable: null,
          advisories: [],
          install_method: "other",
        });
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  await screen.findByText(/v0\.0\.0/);
  expect(screen.getByText(/Server login is disabled/)).toBeTruthy();
});

it.each([true])(
  "retains startup error provenance across language changes (local: %s)",
  async (local) => {
    const message = "This server returned an incompatible status response.";
    const fetcher = vi
      .fn()
      .mockResolvedValue(local ? json({}) : json({ error: { message } }, 500));
    if (local) window.history.replaceState(null, "", "/#api_key=candidate");
    vi.stubGlobal("fetch", fetcher);
    render(<BrowserApp />);
    try {
      await screen.findByText(message);
      await act(async () => {
        await i18n.changeLanguage("zh-CN");
      });
      expect(screen.getByRole("status").textContent).toBe(
        local ? "服务器返回了不兼容的状态响应。" : message,
      );
      expect(fetcher).toHaveBeenCalledOnce();
      expect(localStorage.getItem("a13n-harness-ui.api-key")).toBeNull();
    } finally {
      await act(async () => {
        await i18n.changeLanguage("en");
      });
    }
  },
);

it.each([true])(
  "translates only locally generated HTTP fallback errors (fallback: %s)",
  async (fallback) => {
    const message = "Request failed (500).";
    const fetcher = vi
      .fn()
      .mockResolvedValue(
        fallback
          ? new Response("bad gateway", { status: 500 })
          : json({ error: { message } }, 500),
      );
    vi.stubGlobal("fetch", fetcher);
    render(<BrowserApp />);
    try {
      await screen.findByText(message);
      await act(async () => {
        await i18n.changeLanguage("zh-CN");
      });
      expect(screen.getByRole("status").textContent).toBe(
        fallback ? "请求失败（500）。" : message,
      );
      expect(fetcher).toHaveBeenCalledOnce();
    } finally {
      await act(async () => {
        await i18n.changeLanguage("en");
      });
    }
  },
);

it("forgets the retained credential and closes protected views", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "remembered");
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) =>
      Promise.resolve(
        request.headers.has("Authorization") ? fixture(request) : json({}, 401),
      ),
    ),
  );
  render(<BrowserApp />);
  await userEvent.click(
    await screen.findByRole("button", { name: "Workspace menu" }),
  );
  await screen.findByRole("menuitem", { name: "Settings" });
  fireEvent.click(screen.getByRole("menuitem", { name: "Log out" }));
  await screen.findByRole("heading", { name: "Log in to Harness UI" });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(localStorage.getItem("a13n-harness-ui.api-key")).toBeNull();
  expect(
    screen.queryByRole("heading", { name: "What can I help with?" }),
  ).toBeNull();
});

it("recovers configured App Home after the first inventory request fails", async () => {
  let finishInventory!: () => void;
  const firstInventory = new Promise<void>((resolve) => {
    finishInventory = resolve;
  });
  let available = false;
  appLoaders.module.mockResolvedValue({
    default: { home: () => <p>Recovered Home</p> },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      if (new URL(request.url).pathname === "/api/app-plugins/") {
        if (available) return json(appInventory());
        await firstInventory;
        return json({}, 500);
      }
      return fixture(request);
    }),
  );
  const draft = new NewDraftStore().get(new Map());
  draft.defaults = { project_id: "project-test" };
  draft.save();
  focusManager.setFocused(false);
  try {
    render(<BrowserApp />);
    await screen.findByRole("heading", { name: "What can I help with?" });
    expect(window.location.pathname).toBe("/");
    expect(window.location.search).toBe("");
    await act(async () => finishInventory());
    await screen.findByRole("link", { name: "App inventory unavailable" });
    expect(
      screen.getByRole("heading", { name: "What can I help with?" }),
    ).toBeTruthy();
    available = true;
    await act(async () => focusManager.setFocused(true));
    expect(await screen.findByText("Recovered Home")).toBeTruthy();
    expect(window.location.pathname).toBe("/");
    expect(window.location.search).toBe("");
  } finally {
    finishInventory();
    focusManager.setFocused(undefined);
  }
});

it.each([
  ["host", "checklist", "checklist"],
  [
    "failed",
    () => {
      throw new Error("App icon failed");
    },
    "puzzle",
  ],
] as const)(
  "uses the %s icon in the App launcher and opened tab",
  async (_, icon: AppIcon, expected) => {
    window.history.replaceState(null, "", "/new");
    appLoaders.module.mockResolvedValue({
      default: {
        workbenchTabs: [
          {
            id: "panel",
            label: "Fixture panel",
            component: () => <p>App pane contents</p>,
            icon,
          },
        ],
      },
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        if (new URL(request.url).pathname === "/api/app-plugins/")
          return json(appInventory("core"));
        return fixture(request);
      }),
    );
    render(
      <>
        <BrowserApp />
        {expected && (
          <HostIcon name={expected} data-testid="expected-app-icon" />
        )}
      </>,
      {
        onCaughtError() {},
      },
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Open supporting panel" }),
    );
    const launcher = await screen.findByRole("button", {
      name: "Fixture panel",
    });
    function assertIcon(container: HTMLElement) {
      if (expected) {
        expect(container.querySelector("svg")?.innerHTML).toBe(
          screen.getByTestId("expected-app-icon").innerHTML,
        );
      } else {
        expect(container.querySelector("img")?.getAttribute("src")).toBe(
          "/app-icon.svg",
        );
      }
    }
    assertIcon(launcher);
    await userEvent.click(launcher);
    assertIcon(
      await screen.findByRole("tab", { name: "Fixture panel", selected: true }),
    );
    expect(await screen.findByText("App pane contents")).toBeTruthy();
    await userEvent.click(
      screen.getByRole("button", { name: "Close tab: Fixture panel" }),
    );
    expect(screen.queryByRole("tab", { name: "Fixture panel" })).toBeNull();
  },
);

it("keeps App Home mounted through supporting tab changes and a failed setup refresh", async () => {
  const unmounted = vi.fn();
  let queries!: QueryClient;
  let failSetup = false;
  function Home() {
    const { openWorkbenchTab } = useHostActions();
    queries = useQueryClient();
    useEffect(() => unmounted, []);
    return (
      <button
        onClick={() => openWorkbenchTab({ appId: "fixture", tabId: "panel" })}
      >
        Open fixture panel
      </button>
    );
  }
  appLoaders.module.mockResolvedValue({
    default: {
      home: Home,
      workbenchTabs: [
        {
          id: "panel",
          label: "Fixture panel",
          component: () => <p>Fixture pane contents</p>,
        },
      ],
    },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/app-plugins/") return json(appInventory());
      if (path === "/api/setup" && failSetup) return json({}, 503);
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  await userEvent.click(
    await screen.findByRole("button", { name: "Open fixture panel" }),
  );
  expect(await screen.findByText("Fixture pane contents")).toBeTruthy();
  failSetup = true;
  await act(async () => queries.invalidateQueries({ queryKey: ["setup"] }));
  expect(queries.getQueryState(["setup"])?.status).toBe("error");
  expect(
    screen.getByRole("button", { name: "Open fixture panel" }),
  ).toBeTruthy();
  expect(unmounted).not.toHaveBeenCalled();
  expect(new URLSearchParams(window.location.search).has("appTab")).toBe(true);
});

it("keeps core New Chat available when first-use setup cannot be read", async () => {
  let failSetup!: (response: Response) => void;
  const setup = new Promise<Response>((resolve) => {
    failSetup = resolve;
  });
  appLoaders.module.mockResolvedValue({
    default: { home: () => <p>Fixture Home</p> },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/app-plugins/") return json(appInventory());
      if (path === "/api/setup") return setup;
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  await waitFor(() => expect(appLoaders.module).toHaveBeenCalled());
  expect(screen.getByText("Checking setup…")).toBeTruthy();
  expect(screen.queryByText("Fixture Home")).toBeNull();
  await act(async () =>
    failSetup(json({ message: "Setup is not ready" }, 503)),
  );
  expect(
    await screen.findByRole("heading", { name: "What can I help with?" }),
  ).toBeTruthy();
  expect(screen.queryByText("Fixture Home")).toBeNull();
});

it("restores the saved draft Project URL when Home is core", async () => {
  const draft = new NewDraftStore().get(new Map());
  draft.defaults = { project_id: "project-test" };
  draft.save();
  render(<BrowserApp />);
  await waitFor(() =>
    expect(window.location.search).toBe("?project=project-test"),
  );
  expect(
    await screen.findByRole("heading", { name: "What can I help with?" }),
  ).toBeTruthy();
});

it("provides the active Bot thread to App views on /bot", async () => {
  const thread = {
    thread_id: "thread_bot",
    title: "Fixture Bot",
    root_activity: { state: "inactive" },
    configuration: {
      version: 1,
      agent_source: { kind: "bot", id: "bot" },
      local_roots: [],
    },
  };
  function BotContext() {
    const { activeThread, activeThreadId } = useHostContext();
    return (
      <p>
        {activeThreadId}: {activeThread?.title}
      </p>
    );
  }
  appLoaders.module.mockResolvedValue({
    default: { overlays: [{ id: "context", component: BotContext }] },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/app-plugins/") return json(appInventory("core"));
      if (path === "/api/bot")
        return json({
          thread,
          thread_id: thread.thread_id,
          state: { activated: false, paused: false },
          available: true,
          enabled: true,
          heartbeat_enabled: false,
          interval_seconds: 3600,
          messages: [],
          inputs: [],
        });
      if (path === "/api/threads/thread_bot")
        return json({ thread, available_actions: [], deferred_requests: [] });
      if (path === "/api/bot/messages")
        return json({ messages: [], next_cursor: null });
      if (path === "/api/threads/thread_bot/children")
        return json({ executions: [], total: 0 });
      if (path === "/api/threads/thread_bot/transcript")
        return json({ entries: [], turns: [], total: 0 });
      if (path === "/api/threads/thread_bot/work")
        return json({ tasks: { completed: 0, total: 0 }, notes: { total: 0 } });
      return fixture(request);
    }),
  );
  window.history.replaceState(null, "", "/bot");
  render(<BrowserApp />);
  expect(await screen.findByText("thread_bot: Fixture Bot")).toBeTruthy();
});

it("allows another login and logout if unsaved files keep the App document open", async () => {
  function DirtyFile() {
    const files = useContext(FileBuffers);
    useEffect(() => {
      const path = "/fixture.txt";
      const buffer = new FileBuffer({
        entry: {
          path,
          kind: "file",
          revision: "1",
          modified_ns: 0,
          size: 0,
          mode: 0,
        },
        resolved_path: path,
        presentation: "text",
        text: "",
      });
      buffer.value = "Unsaved edit";
      files.set(path, buffer);
    }, [files]);
    return <p>App with an unsaved file</p>;
  }
  appLoaders.module.mockResolvedValue({ default: { home: DirtyFile } });
  const revocations: (string | null)[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      const credential = request.headers.get("Authorization");
      if (!credential) return json({}, 401);
      if (path === "/api/app-plugins/") return json(appInventory());
      if (path === "/api/app-plugins/session/clear")
        revocations.push(credential);
      return fixture(request);
    }),
  );
  localStorage.setItem("a13n-harness-ui.api-key", "first-key");
  render(<BrowserApp />);
  await screen.findByText("App with an unsaved file");
  const beforeUnload = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(beforeUnload);
  expect(beforeUnload.defaultPrevented).toBe(true);
  async function logout() {
    await userEvent.click(
      await screen.findByRole("button", { name: "Workspace menu" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Log out" }),
    );
    await screen.findByRole("heading", { name: "Log in to Harness UI" });
  }
  // jsdom keeps the document alive when reload is requested.
  await logout();
  fireEvent.change(screen.getByLabelText("Instance API key"), {
    target: { value: "second-key" },
  });
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  await screen.findByText("App with an unsaved file");
  await logout();
  expect(revocations).toEqual(["Bearer first-key", "Bearer second-key"]);
});

it.each([false, true])(
  "standalone logout reload only requests confirmation for data loss (unsaved draft: %s)",
  async (unsavedDraft) => {
    vi.spyOn(pageLifecycle, "isStandalone").mockReturnValue(true);
    const unloadPrevented = () => {
      const event = new Event("beforeunload", { cancelable: true });
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };
    const reload = vi
      .spyOn(pageLifecycle, "reloadDocument")
      .mockImplementation(() => expect(unloadPrevented()).toBe(unsavedDraft));

    function PluginHome() {
      const composers = useContext(ComposerDrafts);
      useEffect(() => {
        if (!unsavedDraft) return;
        const draft = new ThreadDraft();
        draft.doc.getText("text").insert(0, "Keep this unsent message");
        composers.set("thread-unsent", draft);
      }, [composers]);
      return <p>Plugin home loaded</p>;
    }
    appLoaders.module.mockResolvedValue({ default: { home: PluginHome } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname;
        if (!request.headers.get("Authorization")) return json({}, 401);
        if (path === "/api/app-plugins/") return json(appInventory());
        return fixture(request);
      }),
    );
    localStorage.setItem("a13n-harness-ui.api-key", "first-key");
    render(<BrowserApp />);
    await screen.findByText("Plugin home loaded");
    expect(unloadPrevented()).toBe(true);
    await userEvent.click(
      await screen.findByRole("button", { name: "Workspace menu" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Log out" }),
    );
    await screen.findByRole("heading", { name: "Log in to Harness UI" });
    expect(reload).toHaveBeenCalledTimes(1);
    expect(unloadPrevented()).toBe(unsavedDraft);
  },
);

it("keeps logout cleanup authenticated and warns when background delivery cannot be disabled", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "remembered");
  const cleanupPush = vi
    .spyOn(push, "disablePush")
    .mockImplementation(async (transport) => {
      if (!transport) return;
      // A real request proves logout has not closed the transport yet.
      const response = await transport.fetch(
        "/api/push/subscriptions/subscription-one",
        { method: "DELETE" },
      );
      expect(response.status).toBe(204);
      throw new Error("Browser and server cleanup could not be confirmed");
    });
  let inventorySignal: AbortSignal | undefined;
  const clearApp = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/app-plugins/") {
        inventorySignal = request.signal;
        return new Promise<Response>((_, reject) => {
          request.signal.addEventListener(
            "abort",
            () => reject(request.signal.reason),
            { once: true },
          );
        });
      }
      if (path === "/api/app-plugins/session/clear") {
        expect(inventorySignal?.aborted).toBe(true);
        expect(request.method).toBe("POST");
        expect(request.headers.get("Authorization")).toBe("Bearer remembered");
        expect(request.signal.aborted).toBe(false);
        clearApp();
        return new Response(null, { status: 204 });
      }
      if (request.method === "DELETE") {
        expect(request.headers.get("Authorization")).toBe("Bearer remembered");
        expect(request.signal.aborted).toBe(false);
        return new Response(null, { status: 204 });
      }
      return request.headers.has("Authorization")
        ? fixture(request)
        : json({}, 401);
    }),
  );
  render(<BrowserApp />);
  await userEvent.click(
    await screen.findByRole("button", { name: "Workspace menu" }),
  );
  await screen.findByRole("menuitem", { name: "Settings" });
  await waitFor(() => expect(inventorySignal).toBeDefined());
  fireEvent.click(screen.getByRole("menuitem", { name: "Log out" }));
  await screen.findByRole("heading", { name: "Log in to Harness UI" });
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    expect.stringContaining(
      "Block this site's notifications in your browser settings",
    ),
  );
  expect(localStorage.getItem("a13n-harness-ui.api-key")).toBeNull();
  expect(cleanupPush).toHaveBeenCalled();
  expect(clearApp).toHaveBeenCalledOnce();
});

it("retains dirty source fields through navigation and external invalidation", async () => {
  window.history.replaceState(
    null,
    "",
    "/settings/source?path=agents%2Fassistant.yaml",
  );
  render(<BrowserApp />);
  const name = await screen.findByLabelText("Name");
  fireEvent.change(name, { target: { value: "My draft" } });
  fireEvent.click(screen.getByRole("link", { name: "Models" }));
  await screen.findByRole("heading", { name: "Models" });
  fireEvent.click(screen.getByRole("link", { name: "Configuration files" }));
  fireEvent.click(await screen.findByRole("link", { name: /agent-assistant/ }));
  await waitFor(() =>
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
      "My draft",
    ),
  );
  expect(screen.getByText(/Unsaved changes/)).toBeTruthy();
});

it("does not pretend unavailable MCP source is an editable empty document", async () => {
  window.history.replaceState(
    null,
    "",
    "/settings/source?path=mcp%2Fprivate.json",
  );
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) =>
      Promise.resolve(
        decodeURIComponent(new URL(request.url).pathname) ===
          "/api/configuration/sources/mcp/private.json"
          ? json({
              ...source,
              relative_path: "mcp/private.json",
              resource_kind: "mcp_server",
              resource_ids: ["mcp-one", "mcp-two"],
              content_available: false,
              content: null,
            })
          : /^\/api\/mcp\/mcp-(one|two)\/tools$/.test(
                new URL(request.url).pathname,
              )
            ? json({
                server_id: new URL(request.url).pathname.split("/")[3],
                name: "Private MCP server",
                resource_digest: "a",
                tools: null,
              })
            : fixture(request),
      ),
    ),
  );
  render(<BrowserApp />);
  await screen.findByRole("heading", {
    name: "Saved connection details are hidden",
  });
  expect(screen.queryByText(/Unsaved changes/)).toBeNull();
  expect(screen.queryByLabelText("YAML source")).toBeNull();
  await waitFor(() =>
    expect(screen.getAllByRole("button", { name: "Save" })).toHaveLength(2),
  );
  const toolSaves = screen.getAllByRole("button", { name: "Save" });
  for (const button of toolSaves)
    expect(button).toHaveProperty("disabled", true);
  expect(screen.getByRole("button", { name: "Replace file" })).toBeTruthy();
  expect(
    screen.getByText(/Tool selections are saved separately/).textContent,
  ).toContain("mcp-one, mcp-two");
  await userEvent.click(screen.getByRole("button", { name: "Replace file" }));
  expect(
    screen.getByRole("tab", { name: "YAML", selected: true }),
  ).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Discard" }));
  await userEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", {
      name: "Discard",
    }),
  );
  await screen.findByRole("button", { name: "Replace file" });
  expect(screen.queryByRole("tab", { name: "YAML" })).toBeNull();
});

it("reopens an unpublished resource draft without treating it as a missing server source", async () => {
  window.history.replaceState(null, "", "/settings/resources");
  render(<BrowserApp />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Add configuration" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  fireEvent.change(await screen.findByLabelText("Name"), {
    target: { value: "Unpublished model" },
  });
  fireEvent.click(screen.getByRole("link", { name: "Configuration files" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Add configuration" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Continue" }));
  await waitFor(() =>
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
      "Unpublished model",
    ),
  );
  expect(screen.getByRole("button", { name: "Create" })).toBeTruthy();
  expect(window.location.search).toContain("new=1");
});

it("keeps incomplete existing configuration in focused repair without initialization", async () => {
  window.history.replaceState(null, "", "/setup");
  render(<BrowserApp />);
  await screen.findByRole("heading", { name: "Setup & readiness" });
  expect(screen.getByRole("link", { name: "Fix connection" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Save and start/ })).toBeNull();
  expect(
    vi
      .mocked(fetch)
      .mock.calls.every(([request]) => (request as Request).method === "GET"),
  ).toBe(true);
});

it("attempts offline publication immediately and does not queue it for reconnect", async () => {
  window.history.replaceState(
    null,
    "",
    "/settings/source?path=agents%2Fassistant.yaml",
  );
  let writes = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) => {
      if (request.method === "PUT") {
        writes++;
        return Promise.reject(new TypeError("Offline request failed"));
      }
      return Promise.resolve(fixture(request));
    }),
  );
  render(<BrowserApp />);
  fireEvent.change(await screen.findByLabelText("Name"), {
    target: { value: "Offline edit" },
  });
  try {
    onlineManager.setOnline(false);
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText(
      "Unable to reach the server. Check your connection and try again.",
    );
    expect(writes).toBe(1);
    const resume = vi.spyOn(QueryClient.prototype, "resumePausedMutations");
    await act(async () => onlineManager.setOnline(true));
    await waitFor(() => expect(resume).toHaveBeenCalled());
    await act(async () => {
      await Promise.all(resume.mock.results.map((result) => result.value));
    });
    expect(writes).toBe(1);
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
      "Offline edit",
    );
  } finally {
    onlineManager.setOnline(true);
  }
});

it("keeps a dirty draft when summary invalidation discovers an external publication", async () => {
  window.history.replaceState(
    null,
    "",
    "/settings/source?path=agents%2Fassistant.yaml",
  );
  let accepted = source;
  let summary!: (frame: unknown) => void;
  vi.mocked(Realtime.prototype.subscribe).mockImplementation((subscription) => {
    summary = subscription.receive;
    const close = () => {};
    close.restart = () => {};
    close.retry = () => {};
    return close;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) => {
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (path === "/api/configuration/sources/agents/assistant.yaml")
        return Promise.resolve(json(accepted));
      return Promise.resolve(fixture(request));
    }),
  );
  render(<BrowserApp />);
  fireEvent.change(await screen.findByLabelText("Name"), {
    target: { value: "Retained local name" },
  });
  accepted = {
    ...source,
    source_digest: "new-generation",
    content: source.content.replace("Assistant", "Other author"),
  };
  summary({
    kind: "invalidation",
    resume_cursor: "epoch:2",
    event: { kind: "configuration" },
  });
  await screen.findByText(/This file changed elsewhere/);
  expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe(
    "Retained local name",
  );
});

it("retains source edits across rejected access and reauthentication", async () => {
  window.history.replaceState(
    null,
    "",
    "/settings/source?path=agents%2Fassistant.yaml",
  );
  let expire = false;
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) =>
      Promise.resolve(expire ? json({}, 401) : fixture(request)),
    ),
  );
  render(<BrowserApp />);
  fireEvent.change(await screen.findByLabelText("Name"), {
    target: { value: "Before access expired" },
  });
  expire = true;
  fireEvent.click(screen.getByRole("tab", { name: "YAML" }));
  fireEvent.click(screen.getByRole("button", { name: "Check settings" }));
  await screen.findByText(
    "Access expired. Enter the API key printed by this server.",
  );
  expect(screen.getByText(/Your edits are still here/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Instance API key"), {
    target: { value: "incorrect-replacement" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  await screen.findByText(
    "This instance key wasn't accepted. Check it and try again.",
  );
  expect(screen.getByText(/Your edits are still here/)).toBeTruthy();
  expire = false;
  fireEvent.change(screen.getByLabelText("Instance API key"), {
    target: { value: "replacement" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
  expect(
    ((await screen.findByLabelText("Name")) as HTMLInputElement).value,
  ).toBe("Before access expired");
});

it("collapses and restores desktop navigation without losing expanded Projects", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "retained-key");
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    if (new URL(request.url).pathname === "/api/projects")
      return json([{ project_id: "project-main", name: "Main" }]);
    return fixture(request);
  });
  render(<BrowserApp />);
  const sidebar = await screen.findByRole("complementary", {
    name: "Workbench navigation",
  });
  const project = await within(sidebar).findByRole("button", {
    name: "Main",
    expanded: false,
  });
  await userEvent.click(project);
  await userEvent.click(
    within(sidebar).getByRole("button", { name: "Collapse navigation" }),
  );
  const expand = await screen.findByRole("button", {
    name: "Expand navigation",
  });
  expect(localStorage.getItem("a13n-harness-ui.sidebar")).toBe("collapsed");
  await waitFor(() => expect(document.activeElement).toBe(expand));
  await userEvent.keyboard("{Enter}");
  await waitFor(() =>
    expect(document.activeElement).toBe(
      within(sidebar).getByRole("button", { name: "Collapse navigation" }),
    ),
  );
  expect(
    within(sidebar).getByRole("button", { name: "Main", expanded: true }),
  ).toBe(project);
  expect(localStorage.getItem("a13n-harness-ui.sidebar")).toBe("expanded");
});

it("works without browser storage", async () => {
  const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new Error("Storage disabled");
  });
  const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new Error("Storage disabled");
  });
  const remove = vi
    .spyOn(Storage.prototype, "removeItem")
    .mockImplementation(() => {
      throw new Error("Storage disabled");
    });
  try {
    render(<BrowserApp />);
    await screen.findByRole("heading", {
      name: "What can I help with?",
    });
    await userEvent.click(
      screen.getByRole("button", { name: "Workspace menu" }),
    );
    await userEvent.click(
      await screen.findByRole("menuitem", { name: "Settings" }),
    );
    await userEvent.click(
      await screen.findByRole("combobox", { name: "Theme" }),
    );
    await userEvent.click(
      await screen.findByRole("option", { name: "Default Dark" }),
    );
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  } finally {
    get.mockRestore();
    set.mockRestore();
    remove.mockRestore();
  }
});

it("restores the native account login across navigation and respects completed cancellation", async () => {
  window.history.replaceState(null, "", "/settings/accounts");
  const starts: Record<string, unknown>[] = [];
  let succeeded = false;
  let login = {
    session_id: "login-one",
    provider: "codex",
    method: "device",
    account_id: "acct-codex-default",
    state: "waiting",
    error_code: "",
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path.startsWith("/api/subscriptions/accounts/"))
        return json({
          provider: "codex",
          usable: succeeded,
          source: "file",
          expiry: "not_applicable",
          required_action: "none",
        });
      if (path === "/api/auth/logins") {
        if (request.method === "GET") return json(starts.length ? login : null);
        starts.push(await request.json());
        return json(login);
      }
      if (path === "/api/auth/logins/login-one") {
        if (request.method === "DELETE") {
          succeeded = true;
          login = { ...login, state: "succeeded" };
        }
        return json(login);
      }
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  await screen.findByRole("heading", { name: "Accounts & keys" });
  fireEvent.click(
    await screen.findByRole("button", { name: "Manage account" }),
  );
  fireEvent.click(
    await screen.findByRole("menuitem", { name: "Sign-in & logout" }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "Connect account" }),
  );
  await screen.findByRole("button", { name: "Cancel login" });
  fireEvent.click(screen.getByRole("button", { name: "Done" }));
  fireEvent.click(screen.getByRole("link", { name: "Preferences" }));
  await screen.findByRole("heading", { name: "Preferences" });
  fireEvent.click(screen.getByRole("link", { name: "Accounts & keys" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Manage account" }),
  );
  fireEvent.click(
    await screen.findByRole("menuitem", { name: "Sign-in & logout" }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Cancel login" }));
  await screen.findByText("Login: succeeded");
  expect(starts).toHaveLength(1);
  expect(starts[0]).toMatchObject({
    account_id: "acct-codex-default",
    allow_account_switch: false,
  });
  expect(screen.queryByText("Login: cancelled")).toBeNull();
});

it.each([
  ["kind: project\nroots: [null]\n", /Fix the folder list/],
  ["kind: agent\ncapabilities: null\n", /Fix the tool and subagent lists/],
])(
  "keeps incomplete advanced YAML repairable: %s",
  async (content, message) => {
    window.history.replaceState(
      null,
      "",
      "/settings/source?path=agents%2Fassistant.yaml",
    );
    vi.stubGlobal(
      "fetch",
      vi.fn((request: Request) =>
        Promise.resolve(
          decodeURIComponent(new URL(request.url).pathname) ===
            "/api/configuration/sources/agents/assistant.yaml"
            ? json({ ...source, content })
            : fixture(request),
        ),
      ),
    );
    render(<BrowserApp />);
    await screen.findByText(message);
    fireEvent.click(screen.getByRole("tab", { name: "YAML" }));
    expect(
      screen.getByRole("tab", { name: "YAML", selected: true }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check settings" })).toBeTruthy();
  },
);

it("adds a configurable capability to the chosen agent and preserves unrelated configuration on save", async () => {
  window.history.replaceState(null, "", "/settings/agents");
  const original =
    source.content +
    "capabilities:\n  - capability: existing\n    configuration: {keep: true}\ncustom_options: {retain: 42}\n";
  let saved = "";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (path === "/api/selectors")
        return json({
          agents: [{ agent_id: "agent-assistant", name: "Assistant" }],
          environments: [],
          harness_plugins: [],
          environment_run_extensions: [],
          mcp_servers: [],
        });
      if (path === "/api/catalog")
        return json([
          {
            kind: "capability",
            key: "available",
            source: "pydantic",
            configurable: true,
          },
          {
            kind: "capability",
            key: "ambiguous",
            source: "installed",
            distribution_name: "example-capabilities",
            configurable: false,
          },
        ]);
      if (path === "/api/configuration/sources/agents/assistant.yaml") {
        if (request.method === "PUT") {
          saved = (await request.json()).content;
          return json({ source_digest: "saved" });
        }
        return json({ ...source, content: original });
      }
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByText("Installed capabilities"));
  const catalog = screen
    .getByText("Installed capabilities")
    .closest("details")!;
  expect(await within(catalog).findByText("Available")).toBeTruthy();
  expect(within(catalog).getByText("Built-in")).toBeTruthy();
  expect(within(catalog).queryByText("pydantic")).toBeNull();
  expect(within(catalog).getByText("example-capabilities")).toBeTruthy();
  expect(within(catalog).getByText("No setup form")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  await user.click(
    await screen.findByRole("link", { name: /Assistant.*No model selected/ }),
  );
  expect(window.location.search).toBe("?path=agents%2Fassistant.yaml");
  fireEvent.change(await screen.findByLabelText("Additional instructions"), {
    target: { value: "Unfinished instructions" },
  });
  await user.click(
    within(
      screen.getByRole("navigation", { name: "Settings sections" }),
    ).getByRole("link", { name: "Agents" }),
  );
  await user.click(
    await screen.findByRole("link", { name: /Assistant.*No model selected/ }),
  );
  expect(
    (
      (await screen.findByLabelText(
        "Additional instructions",
      )) as HTMLTextAreaElement
    ).value,
  ).toBe("Unfinished instructions");
  await user.click(
    await screen.findByRole("combobox", { name: "Add capability" }),
  );
  expect(screen.queryByRole("option", { name: "Ambiguous" })).toBeNull();
  await user.click(await screen.findByRole("option", { name: "Available" }));
  expect(saved).toBe("");
  expect(
    screen.getByRole("button", { name: "Remove capability Available" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(saved).toContain("capability: available"));
  expect(saved).toContain("keep: true");
  expect(saved).toContain("retain: 42");
  expect(saved).toContain("instructions: Unfinished instructions");
});

it("opens the owning agent editor to repair malformed capability YAML", async () => {
  window.history.replaceState(null, "", "/settings/capabilities");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (path === "/api/selectors")
        return json({
          agents: [{ agent_id: "agent-assistant", name: "Assistant" }],
          environments: [],
          harness_plugins: [],
          environment_run_extensions: [],
          mcp_servers: [],
        });
      if (path === "/api/configuration/sources/agents/assistant.yaml")
        return json({ ...source, content: "capabilities: [" });
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  fireEvent.click(
    await screen.findByRole("link", { name: /Assistant.*No model selected/ }),
  );
  await screen.findByRole("tab", { name: "YAML", selected: true });
  fireEvent.click(screen.getByRole("tab", { name: "Settings" }));
  expect(
    screen.getByText("Fix the YAML syntax before editing settings."),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Open YAML" }));
  expect(
    screen.getByRole("tab", { name: "YAML", selected: true }),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "Check settings" })).toBeTruthy();
});

it.each(["read-only"])(
  "keeps the capability catalog available with a %s agent source",
  async (availability) => {
    window.history.replaceState(null, "", "/settings/agents");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        const path = decodeURIComponent(new URL(request.url).pathname);
        if (path === "/api/selectors")
          return json({
            agents: [{ agent_id: "agent-assistant", name: "Assistant" }],
          });
        if (path === "/api/catalog")
          return json([
            { kind: "capability", key: "available", configurable: true },
          ]);
        if (path === "/api/configuration/sources")
          return json({
            sources:
              availability === "missing"
                ? []
                : [{ ...source, writable: false }],
          });
        if (path === "/api/configuration/sources/agents/assistant.yaml")
          return json({ ...source, writable: false });
        return fixture(request);
      }),
    );
    render(<BrowserApp />);
    fireEvent.click(await screen.findByText("Installed capabilities"));
    expect(await screen.findByText("Available to agents")).toBeTruthy();
    if (availability === "missing") {
      expect(
        screen.queryByRole("link", { name: /Assistant.*No model selected/ }),
      ).toBeNull();
    } else {
      fireEvent.click(
        await screen.findByRole("link", {
          name: /Assistant.*No model selected/,
        }),
      );
      expect(
        (await screen.findByLabelText("YAML source")).getAttribute(
          "contenteditable",
        ),
      ).toBe("false");
    }

    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(
      vi
        .mocked(fetch)
        .mock.calls.every(([request]) => (request as Request).method === "GET"),
    ).toBe(true);
  },
);

it("keeps capabilities available when the agent list fails", async () => {
  window.history.replaceState(null, "", "/settings/agents");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/selectors")
        return json(
          {
            error: { code: "unavailable", message: "Agent list unavailable" },
          },
          503,
        );
      if (path === "/api/catalog")
        return json([
          { kind: "capability", key: "available", configurable: true },
        ]);
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  fireEvent.click(await screen.findByText("Installed capabilities"));
  expect(await screen.findByText("Available to agents")).toBeTruthy();
  await screen.findByText("Agent list unavailable");
  expect(screen.getByRole("button", { name: "Add agent" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
});

it("reopens a one-click agent draft from its own settings list without writing or fetching a nonexistent file", async () => {
  window.history.replaceState(null, "", "/settings/agents");
  const fetcher = vi.mocked(fetch);
  render(<BrowserApp />);
  fireEvent.click(await screen.findByRole("button", { name: "Add agent" }));
  fireEvent.change(await screen.findByLabelText("Name"), {
    target: { value: "Unfinished assistant" },
  });
  const draftPath = new URLSearchParams(window.location.search).get("path")!;
  expect(
    within(screen.getByRole("navigation", { name: "Settings sections" }))
      .getByRole("link", { name: "Agents" })
      .getAttribute("aria-current"),
  ).toBe("page");
  expect(
    screen
      .getByRole("link", { name: "Configuration files" })
      .getAttribute("aria-current"),
  ).toBeNull();
  fireEvent.click(
    within(
      screen.getByRole("navigation", { name: "Settings sections" }),
    ).getByRole("link", { name: "Agents" }),
  );
  fireEvent.click(
    await screen.findByRole("link", {
      name: /Unfinished assistant.*Unsaved draft/,
    }),
  );
  expect(
    ((await screen.findByLabelText("Name")) as HTMLInputElement).value,
  ).toBe("Unfinished assistant");
  expect(window.location.search).toContain("new=1");
  expect(
    within(screen.getByRole("navigation", { name: "Settings sections" }))
      .getByRole("link", { name: "Agents" })
      .getAttribute("aria-current"),
  ).toBe("page");
  expect(
    fetcher.mock.calls.some(
      ([request]) => (request as Request).method === "PUT",
    ),
  ).toBe(false);
  expect(
    fetcher.mock.calls.some(([request]) =>
      decodeURIComponent((request as Request).url).includes(
        `/sources/${draftPath}`,
      ),
    ),
  ).toBe(false);
});

it("shows built-in environments as read-only and does not offer configuration for an unavailable provider", async () => {
  window.history.replaceState(null, "", "/settings/environments?tab=profiles");
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/selectors")
        return json({
          agents: [],
          environments: [
            {
              profile_id: "environment-native",
              name: "Full Control",
              mode: "full-control",
              release_owned: true,
            },
          ],
          harness_plugins: [],
          environment_run_extensions: [],
          mcp_servers: [],
        });
      if (path === "/api/catalog")
        return json([
          {
            kind: "environment_provider",
            key: "unavailable-provider",
            configurable: false,
          },
        ]);
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  await screen.findByText("Built in");
  const profiles = screen.getByRole("region", {
    name: "Local profiles",
  });
  expect(
    within(profiles).getByRole("button", { name: "Add local profile" }),
  ).toBeTruthy();
  const providers = screen.getByText("Environment providers");
  expect(providers.closest("details")?.open).toBe(false);
  fireEvent.click(providers);
  await screen.findByText("No setup form");
  expect(screen.queryByRole("link", { name: /Full Control/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Configure" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Terminal" })).toBeNull();
});

it("edits project defaults directly while preserving unknown project fields", async () => {
  window.history.replaceState(null, "", "/projects/project-test");
  const projectSource = {
    ...source,
    relative_path: "projects/test.yaml",
    resource_kind: "project",
    resource_ids: ["project-test"],
    content:
      'schema_version: "1"\nkind: project\nid: project-test\nname: Test project\nroots: [{path: /test}]\ndefaults: {}\ncustom_options: {retain: true}\n',
  };
  let saved = "";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (path === "/api/projects")
        return json([
          {
            project_id: "project-test",
            name: "Test project",
            roots: ["/test"],
          },
        ]);
      if (path === "/api/selectors")
        return json({
          agents: [{ agent_id: "agent-assistant", name: "Assistant" }],
          environments: [],
          harness_plugins: [],
          environment_run_extensions: [],
          mcp_servers: [],
        });
      if (path === "/api/configuration/sources")
        return json({ generation_digest: "g", sources: [projectSource] });
      if (path === "/api/configuration/sources/projects/test.yaml") {
        if (request.method === "PUT") {
          saved = (await request.json()).content;
          return json({ source_digest: "saved" });
        }
        return json(projectSource);
      }
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    await screen.findByRole("combobox", { name: "Default agent" }),
  );
  await user.click(await screen.findByRole("option", { name: "Assistant" }));
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(saved).toContain("agent: agent-assistant"));
  expect(saved).toContain("retain: true");
  expect(saved).toContain("/test");
});

it("shows Live entries only after enabling and saving, and hides them again without a reload", async () => {
  window.history.replaceState(null, "", "/settings/voice");
  const rootSource = {
    ...source,
    relative_path: "custom-root.yaml",
    resource_kind: "root",
    resource_ids: [],
  };
  let content =
    'schema_version: "1"\nlive: {enabled: false, model: model-codex}\n';
  let writes = 0;
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const path = decodeURIComponent(new URL(request.url).pathname);
    if (path === "/api/voice")
      return json({ enabled: parse(content).live.enabled });
    if (path === "/api/configuration/sources")
      return json({ generation_digest: "g", sources: [rootSource] });
    if (path === "/api/configuration/sources/custom-root.yaml") {
      if (request.method === "PUT") {
        content = (await request.json()).content;
        writes += 1;
        return json({ source_digest: `saved-${writes}` });
      }
      return json({ ...rootSource, source_digest: `saved-${writes}`, content });
    }
    return fixture(request);
  });
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const live = await screen.findByRole("switch", {
    name: "Live",
  });
  const expectHidden = () => {
    expect(screen.queryByRole("link", { name: "Open Live" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start voice" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Set up voice" })).toBeNull();
  };
  expectHidden();
  fireEvent.click(live);
  expectHidden();
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  fireEvent.click(await screen.findByRole("link", { name: "Open Live" }));
  expect(
    await screen.findByRole("button", { name: "Start voice" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("link", { name: "Settings" }));
  fireEvent.click(await screen.findByRole("switch", { name: "Live" }));
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  fireEvent.click(screen.getByRole("link", { name: "Back to chats" }));
  await waitFor(expectHidden);
  await user.click(screen.getByRole("button", { name: "Workspace menu" }));
  expect(screen.queryByRole("menuitem", { name: "Live" })).toBeNull();
  expect(writes).toBe(2);
  const writesToExecution = vi.mocked(fetch).mock.calls.filter(([input]) => {
    const request = input as Request;
    return (
      request.method === "POST" &&
      new URL(request.url).pathname !== "/api/threads/configuration-preview"
    );
  });
  expect(writesToExecution).toEqual([]);
});

it("creates a collaboration profile and restores defaults and edits across visits", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "test-key");
  const random = vi.spyOn(Math, "random").mockReturnValue(0.5);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  window.history.replaceState(null, "", "/settings/people");
  try {
    const view = render(<BrowserApp />);
    const color = await screen.findByRole("combobox", { name: "Color" });
    const name =
      await screen.findByLabelText<HTMLInputElement>("Your display name");
    expect(color.textContent).toBe("Purple");
    const generated = localStorage.getItem("a13n-harness-ui.display-name");
    expect(generated).toMatch(/^Guest [a-f0-9]{6}$/);
    expect(name.value).toBe(generated);
    fireEvent.change(name, { target: { value: "   " } });
    fireEvent.blur(name);
    expect(name.value).toBe(generated);
    expect(localStorage.getItem("a13n-harness-ui.display-name")).toBe(
      generated,
    );
    fireEvent.change(name, { target: { value: "  Alex  " } });
    fireEvent.blur(name);
    await user.click(color);
    await user.click(await screen.findByRole("option", { name: "Green" }));
    await waitFor(() => {
      expect(localStorage.getItem("a13n-harness-ui.display-name")).toBe("Alex");
      expect(localStorage.getItem("a13n-harness-ui.color")).toBe("#059669");
    });
    view.unmount();
    random.mockReturnValue(0.99);

    render(<BrowserApp />);
    expect(
      (await screen.findByRole("combobox", { name: "Color" })).textContent,
    ).toBe("Green");
    expect(
      (await screen.findByLabelText<HTMLInputElement>("Your display name"))
        .value,
    ).toBe("Alex");
  } finally {
    random.mockRestore();
  }
});

it("keeps destructive configuration actions secondary and requires named confirmation", async () => {
  window.history.replaceState(
    null,
    "",
    "/settings/source?path=agents%2Fassistant.yaml",
  );
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    await screen.findByRole("button", { name: "More configuration actions" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Delete" }));
  const dialog = await screen.findByRole("dialog", {
    name: "Delete this configuration?",
  });
  expect(dialog.textContent).toContain("agents/assistant.yaml");
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(
    vi
      .mocked(fetch)
      .mock.calls.some(([request]) => (request as Request).method === "DELETE"),
  ).toBe(false);
});

it("shows one connection notice for server loss and reconciles on retry without replaying writes", async () => {
  let unavailable = true;
  let summaryRequests = 0;
  let retrySummary = () => {};
  let bootstrap = true;
  vi.spyOn(Realtime.prototype, "retry").mockImplementation(() =>
    retrySummary(),
  );
  vi.mocked(Realtime.prototype.subscribe).mockImplementation((subscription) => {
    let active = true;
    const emit = () => {
      if (subscription.stream !== "summary") return;
      summaryRequests++;
      queueMicrotask(() => {
        if (!active) return;
        if (unavailable) subscription.state("Reconnecting");
        else
          subscription.receive({
            kind: "open",
            resume_cursor: "restored",
            resumed: true,
          });
      });
    };
    if (subscription.stream === "summary") retrySummary = emit;
    emit();
    const close = () => {
      active = false;
    };
    close.restart = emit;
    close.retry = emit;
    return close;
  });
  const fetcher = vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname;
    if (path === "/api/status" && bootstrap) {
      bootstrap = false;
      return json(status);
    }
    if (unavailable) throw new TypeError("Failed to fetch");
    return fixture(request);
  });
  vi.stubGlobal("fetch", fetcher);
  vi.useFakeTimers();
  try {
    render(<BrowserApp />);
    await act(() => vi.advanceTimersByTimeAsync(1600));
    expect(
      screen.getByRole("status", { name: "Server connection" }),
    ).toBeTruthy();
    expect(screen.queryAllByRole("alert")).toHaveLength(0);
    expect(screen.getAllByText("Connection interrupted")).toHaveLength(1);
    expect(screen.queryByText("Failed to fetch")).toBeNull();
    expect(screen.queryByText("0 online")).toBeNull();
    expect(
      screen.getByRole("complementary", { name: "Workbench navigation" }),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();

    const attempts = summaryRequests;
    fireEvent.click(screen.getByRole("button", { name: "Retry now" }));
    await act(() => vi.advanceTimersByTimeAsync(50));
    expect(summaryRequests).toBeGreaterThan(attempts);
    expect(
      screen.getByRole("status", { name: "Server connection" }),
    ).toBeTruthy();

    unavailable = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry now" }));
    await act(() => vi.advanceTimersByTimeAsync(50));
    expect(screen.getByText("Reconnected")).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(2500));
    expect(
      screen.queryByRole("status", { name: "Server connection" }),
    ).toBeNull();
    expect(screen.queryAllByRole("alert")).toHaveLength(0);
    expect(
      screen.getByRole("heading", {
        name: "What can I help with?",
      }),
    ).toBeTruthy();
    expect(
      fetcher.mock.calls.every(
        ([request]) =>
          request.method === "GET" ||
          (request.method === "POST" &&
            new URL(request.url).pathname ===
              "/api/threads/configuration-preview"),
      ),
    ).toBe(true);
  } finally {
    vi.useRealTimers();
  }
}, 15000);

it("synchronizes quick rename with the mounted clean Project editor before saving other fields", async () => {
  window.history.replaceState(null, "", "/projects/project-test");
  const projectSource = {
    ...source,
    relative_path: "projects/test.yaml",
    resource_kind: "project",
    resource_ids: ["project-test"],
    content:
      'schema_version: "1"\nkind: project\nid: project-test\nname: Test project\nroots: [{path: /test}]\ndefaults: {}\n',
  };
  const writes: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = decodeURIComponent(new URL(request.url).pathname);
      if (path === "/api/projects")
        return json([
          {
            project_id: "project-test",
            name: parse(projectSource.content).name,
            roots: ["/test"],
          },
        ]);
      if (path === "/api/configuration/sources")
        return json({ generation_digest: "g", sources: [projectSource] });
      if (path === "/api/configuration/sources/projects/test.yaml") {
        if (request.method === "PUT") {
          projectSource.content = (await request.json()).content;
          writes.push(projectSource.content);
          projectSource.source_digest = `saved-${writes.length}`;
          return json({ source_digest: projectSource.source_digest });
        }
        return json(projectSource);
      }
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const nameField = await screen.findByLabelText<HTMLInputElement>("Name", {
    selector: "input",
  });
  expect((nameField as HTMLInputElement).value).toBe("Test project");
  await user.click(
    screen.getByRole("button", { name: "Actions for Test project" }),
  );
  await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
  fireEvent.change(
    await screen.findByRole("textbox", { name: "Project name" }),
    { target: { value: "Renamed" } },
  );
  await user.click(screen.getByRole("button", { name: "Save name" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Rename project" })).toBeNull(),
  );
  await waitFor(() =>
    expect((nameField as HTMLInputElement).value).toBe("Renamed"),
  );
  expect(screen.getByRole("button", { name: "Save" })).toHaveProperty(
    "disabled",
    true,
  );
  await user.click(screen.getByRole("button", { name: "Edit directory 1" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Server directory" }), {
    target: { value: "/changed" },
  });
  fireEvent.keyDown(screen.getByRole("textbox", { name: "Server directory" }), {
    key: "Enter",
  });
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(writes).toHaveLength(2));
  expect(parse(writes[1])).toMatchObject({
    id: "project-test",
    name: "Renamed",
    roots: [{ path: "/changed" }],
  });
});

it("opens worker selection from Defaults and keeps the unsaved Defaults draft", async () => {
  window.history.replaceState(null, "", "/settings/defaults");
  const rootSource = {
    ...source,
    relative_path: "config.yaml",
    resource_kind: "root",
    resource_ids: [],
  };
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const path = decodeURIComponent(new URL(request.url).pathname);
    expect(request.method).toBe("GET");
    if (path === "/api/configuration/sources")
      return json({ generation_digest: "g", sources: [rootSource] });
    if (path === "/api/configuration/sources/config.yaml") {
      return json({
        ...rootSource,
        content: 'schema_version: "1"\n',
        source_digest: "d1",
      });
    }
    return fixture(request);
  });
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const coordinate = await screen.findByRole("switch", {
    name: "Coordinate agents by default",
  });
  await user.click(coordinate);
  const shortcut = within(
    coordinate.closest('[data-slot="settings-row"]')!,
  ).getByRole("link", {
    name: "Choose worker agents",
  });
  expect(shortcut.getAttribute("href")).toBe("/settings/agents?tab=policies");
  await user.click(shortcut);

  const heading = await screen.findByRole("heading", {
    name: "New chats & workers",
  });
  const workers = within(heading.closest("section")!);
  expect(workers.getByRole("button", { name: "All configured" })).toBeTruthy();
  expect(
    workers.getByRole("combobox", {
      name: "Default for agent-created chats & workers",
    }),
  ).toBeTruthy();
  const sidebar = within(
    screen.getByRole("navigation", { name: "Settings sections" }),
  );
  const sidebarTabs = within(
    sidebar.getByRole("list", { name: "Agent sections" }),
  );
  const pageTabs = within(
    screen.getByRole("navigation", { name: "Agent sections" }),
  );
  for (const tabs of [sidebarTabs, pageTabs]) {
    expect(tabs.getByRole("link", { current: "page" }).textContent).toBe(
      "Policies & execution",
    );
  }
  const defaults = sidebar.getByRole("link", { name: "Defaults" });
  expect(defaults.getAttribute("aria-description")).toBe("Unsaved changes");
  await user.click(defaults);
  expect(
    (
      await screen.findByRole("switch", {
        name: "Coordinate agents by default",
      })
    ).getAttribute("aria-checked"),
  ).toBe("true");
  expect(sidebar.queryByRole("list", { name: "Agent sections" })).toBeNull();
});

it("shares the root draft across Voice and Defaults and summarizes pending sections", async () => {
  window.history.replaceState(null, "", "/settings/voice");
  const rootSource = {
    ...source,
    relative_path: "config.yaml",
    resource_kind: "root",
    resource_ids: [],
  };
  let content =
    '# Preserve me\nschema_version: "1"\ndefaults: {environment_profile: environment-native}\nlive: {enabled: false}\n';
  const writes: string[] = [];
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const path = decodeURIComponent(new URL(request.url).pathname);
    if (path === "/api/configuration/sources")
      return json({ generation_digest: "g", sources: [rootSource] });
    if (path === "/api/configuration/sources/config.yaml") {
      if (request.method === "PUT") {
        content = (await request.json()).content;
        writes.push(content);
      }
      return json({
        ...rootSource,
        content,
        source_digest: String(writes.length),
      });
    }
    expect(request.method).toBe("GET");
    return fixture(request);
  });
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const live = await screen.findByRole("switch", { name: "Live" });
  expect(screen.queryByRole("combobox", { name: "Codex model" })).toBeNull();
  await user.click(live);
  expect(screen.getByRole("combobox", { name: "Codex model" })).toBeTruthy();
  await user.click(screen.getByRole("link", { name: "Defaults" }));
  await user.click(await screen.findByRole("combobox", { name: "Runtime" }));
  await user.click(await screen.findByRole("option", { name: "envd" }));
  expect(writes).toEqual([]);
  expect(
    screen.getByText(/Unsaved: .*Defaults.*Voice|Unsaved: .*Voice.*Defaults/),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(parse(content)).toMatchObject({
    live: { enabled: true },
    defaults: { environment_profile: "environment-envd" },
  });
  expect(content).toContain("# Preserve me");
  await user.click(screen.getByRole("link", { name: "Chats" }));
  await user.click(
    within(
      screen.getByRole("navigation", { name: "Settings sections" }),
    ).getByRole("link", { name: "Voice" }),
  );
  expect(
    (await screen.findByRole("switch", { name: "Live" })).getAttribute(
      "aria-checked",
    ),
  ).toBe("true");
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
});

it.each([
  ["/settings#notifications", "/settings/notifications", ""],
  ["/settings/runtime", "/settings/environments", ""],
  ["/settings/environments?tab=local", "/settings/defaults", ""],
  ["/settings/people", "/settings", "#profile"],
])("redirects the legacy settings route %s", async (legacy, pathname, hash) => {
  window.history.replaceState(null, "", legacy);
  render(<BrowserApp />);
  await waitFor(() => expect(window.location.pathname).toBe(pathname));
  expect(window.location.hash).toBe(hash);
  if (legacy.endsWith("runtime") || legacy.endsWith("envd"))
    expect(window.location.search).toBe("?tab=runtime");
  if (legacy.endsWith("#browser"))
    expect(window.location.search).toBe("?tab=browser");
  if (pathname === "/settings/notifications")
    await waitFor(() =>
      expect(
        within(document.getElementById("notifications")!).getByRole("switch", {
          name: "Enable browser notifications",
        }),
      ).toBeTruthy(),
    );
});

it("replaces chat navigation in Settings and returns to the same chat route", async () => {
  window.history.replaceState(null, "", "/?project=project-test");
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await screen.findByRole("navigation", { name: "Chat shortcuts" });
  const chatRoute = window.location.pathname + window.location.search;
  await user.click(screen.getByRole("button", { name: "Workspace menu" }));
  await user.click(await screen.findByRole("menuitem", { name: "Settings" }));
  await screen.findByRole("navigation", { name: "Settings sections" });
  expect(
    screen.queryByRole("navigation", { name: "Chat shortcuts" }),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: "Search chats" })).toBeNull();
  expect(
    screen.getByRole("link", { name: "Back to chats" }).getAttribute("href"),
  ).toBe(chatRoute);
  await user.click(screen.getByRole("link", { name: "Back to chats" }));
  await screen.findByRole("navigation", { name: "Chat shortcuts" });
  expect(
    screen.queryByRole("navigation", { name: "Settings sections" }),
  ).toBeNull();
  expect(window.location.pathname + window.location.search).toBe(chatRoute);
});

it("shows the sidebar update notice strip, popover, and collapsed-nav indicator before Settings and Diagnostics", async () => {
  localStorage.setItem("a13n-harness-ui.api-key", "test-key");
  vi.stubGlobal(
    "fetch",
    vi.fn((request: Request) => {
      if (new URL(request.url).pathname === "/api/update-notices")
        return json({
          current_version: "1.9.0",
          latest_stable: {
            version: "1.10.0",
            is_newer: true,
            url: "https://github.com/releases",
          },
          advisories: [],
          install_method: "other",
        });
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const description = "Harness UI update available";
  const strip = await screen.findByRole("button", {
    name: "v1.10.0 available",
  });
  expect(strip.getAttribute("aria-description")).toBe(description);
  const menu = screen.getByRole("button", { name: "Workspace menu" });
  expect(menu.getAttribute("aria-description")).toBeNull();
  expect(
    screen
      .getByRole("button", { name: "Open navigation" })
      .getAttribute("aria-description"),
  ).toBe(description);

  await user.click(strip);
  expect(await screen.findByText("Update available")).toBeTruthy();
  expect(
    screen.getByText("Update with the original package manager."),
  ).toBeTruthy();
  await user.click(menu);
  const settings = await screen.findByRole("menuitem", { name: "Settings" });
  expect(settings.getAttribute("aria-description")).toBe(description);
  await user.click(settings);
  const diagnostics = await screen.findByRole("link", {
    name: "Health & updates",
  });
  expect(diagnostics.getAttribute("aria-description")).toBe(description);
  await user.click(diagnostics);

  const about = await screen.findByRole("region", { name: "About" });
  expect(
    within(about).getByRole("link", { name: "v1.10.0 available" }),
  ).toBeTruthy();
  await user.click(within(about).getByRole("button", { name: "Hide badge" }));
  expect(
    screen.queryByRole("button", { name: "v1.10.0 available" }),
  ).toBeNull();
  expect(
    screen
      .getByRole("button", { name: "Open navigation" })
      .getAttribute("aria-description"),
  ).toBeNull();
  expect(
    screen
      .getByRole("link", { name: "Health & updates" })
      .getAttribute("aria-description"),
  ).toBeNull();
  expect(
    within(about).getByRole("link", { name: "v1.10.0 available" }),
  ).toBeTruthy();
});

it("keeps streaming chat output and one sidebar recovery action when the listener is reachable", async () => {
  const thread = {
    thread_id: "active-chat",
    title: "Active chat",
    archived: false,
    role: "ordinary",
    metadata_version: 1,
    configuration: {
      project_id: "atlas",
      agent_source: { kind: "agent", id: "assistant" },
    },
    root_activity: {
      state: "running",
      run_id: "run-one",
      receipt_id: "receipt-one",
    },
  };
  const detail = {
    thread,
    continuation_id: null,
    available_actions: ["cancel"],
  };
  window.history.replaceState(null, "", "/threads/active-chat");
  let focus: Parameters<Realtime["subscribe"]>[0] | undefined;
  const subscribe = vi.mocked(Realtime.prototype.subscribe);
  subscribe.mockImplementation(function (this: Realtime, subscription) {
    if (subscription.stream !== "focus") {
      let active = true;
      const emitSummary = () =>
        queueMicrotask(() => {
          if (!active) return;
          subscription.receive({
            kind: "open",
            resume_cursor: "epoch:1",
            resumed: true,
          });
        });
      emitSummary();
      const close = () => {
        active = false;
      };
      close.restart = emitSummary;
      close.retry = emitSummary;
      return close;
    }
    focus = subscription;
    const emit = () =>
      queueMicrotask(() => {
        subscription.receive({
          kind: "snapshot",
          resume_cursor: "first",
          snapshot: {
            epoch: "epoch-one",
            cutover_sequence: 100,
            thread: detail,
            root_stream: {
              thread_id: thread.thread_id,
              run_id: "run-one",
              base_continuation_id: null,
              event_count: 0,
            },
            children: { executions: [], total: 0 },
          },
        });
        subscription.receive({ kind: "ready", resume_cursor: "ready" });
      });
    emit();
    return Object.assign(() => {}, { retry: emit, restart: emit });
  });
  const emit = (sequence: number, delta: string) =>
    act(() =>
      focus!.receive({
        kind: "event",
        resume_cursor: `cursor-${sequence}`,
        event: {
          sequence,
          epoch: "epoch-one",
          run_kind: "root",
          thread_id: thread.thread_id,
          root_thread_id: thread.thread_id,
          run_id: "run-one",
          event_type: "TEXT_MESSAGE_CONTENT",
          payload: {
            type: "TEXT_MESSAGE_CONTENT",
            messageId: "message-one",
            delta,
          },
          payload_omitted: false,
        },
      }),
    );
  let failing = false;
  const warn = vi.spyOn(console, "warn");
  const attempts: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const { pathname, searchParams } = new URL(request.url);
      if (pathname === "/api/setup") return json({ needed: false });
      if (pathname === "/api/threads/active-chat") return json(detail);
      if (pathname.endsWith("/transcript") || pathname.endsWith("/inputs"))
        return json({ entries: [], turns: [], next_cursor: null });
      if (pathname.endsWith("/children"))
        return json({ executions: [], total: 0 });
      if (pathname.endsWith("/work"))
        return json({ tasks: { total: 0 }, notes: { total: 0 } });
      if (pathname === "/api/operations/receipt-one")
        return json({
          receipt: { receipt_id: "receipt-one", thread_id: thread.thread_id },
          status: "running",
          run_id: "run-one",
        });
      const pinned = searchParams.get("pinned") === "true";
      const target =
        pathname === "/api/projects"
          ? "projects"
          : pathname === "/api/threads/activity"
            ? pinned
              ? "pinned"
              : "atlas"
            : undefined;
      if (target) {
        attempts.push(target);
        if (failing && target !== "pinned")
          throw new TypeError("Isolated request failed");
      }
      if (target === "projects")
        return json([
          { project_id: "atlas", name: "Atlas", roots: ["/atlas"] },
        ]);
      if (target)
        return json({
          rows: [
            {
              thread: pinned
                ? {
                    ...thread,
                    pinned: true,
                    root_activity: { state: "inactive" },
                    thread_id: "pin",
                    title: "Saved pin",
                  }
                : thread,
              project_name: "Atlas",
            },
          ],
          total: 1,
          next_cursor: null,
        });
      return fixture(request);
    }),
  );
  render(<BrowserApp />);
  const sidebar = await screen.findByRole("complementary", {
    name: "Workbench navigation",
  });
  const row = await within(sidebar).findByRole("link", { name: /Active chat/ });
  await within(sidebar).findByRole("link", { name: "Saved pin" });
  await waitFor(() => expect(focus).toBeDefined());
  emit(101, "Streaming before the failure");
  await screen.findByText("Streaming before the failure");
  row.focus();
  const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 16_000);
  const failed =
    "Some sidebar items couldn't be refreshed. Existing items are kept.";
  try {
    failing = true;
    attempts.length = 0;
    await act(async () => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });
    await within(sidebar).findByText(failed);
    await waitFor(() =>
      expect(attempts.toSorted()).toEqual([
        "atlas",
        "atlas",
        "pinned",
        "projects",
        "projects",
      ]),
    );
  } finally {
    clock.mockRestore();
    focusManager.setFocused(undefined);
  }
  emit(102, " and still going");
  await screen.findByText("Streaming before the failure and still going");
  expect(within(sidebar).getAllByText(failed)).toHaveLength(1);
  expect(
    screen.queryByRole("status", { name: "Server connection" }),
  ).toBeNull();
  expect(document.activeElement).toBe(row);
  expect(
    within(sidebar)
      .getByRole("button", { name: "Atlas" })
      .getAttribute("aria-expanded"),
  ).toBe("true");
  failing = false;
  attempts.length = 0;
  fireEvent.click(within(sidebar).getByRole("button", { name: "Retry" }));
  await waitFor(() => expect(within(sidebar).queryByText(failed)).toBeNull());
  expect(attempts.toSorted()).toEqual(["atlas", "projects"]);
  const diagnostics = warn.mock.calls.filter(
    ([label]) => label === "Sidebar read failed",
  );
  expect(diagnostics.map(([, diagnostic]) => diagnostic)).toEqual(
    expect.arrayContaining([
      { method: "GET", route: "/api/projects", category: "fetch" },
      { method: "GET", route: "/api/threads/activity", category: "fetch" },
    ]),
  );
  expect(diagnostics).toHaveLength(2);
});

it("only reads Pinned with mobile chat navigation open, and isolates Settings from its failure", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 760px)",
    addEventListener() {},
    removeEventListener() {},
  }));
  const pinnedReadPaths: string[] = [];
  vi.mocked(fetch).mockImplementation(async (input) => {
    const request = input as Request;
    const url = new URL(request.url);
    if (
      url.pathname === "/api/threads/activity" &&
      url.searchParams.get("pinned") === "true"
    ) {
      pinnedReadPaths.push(window.location.pathname);
      return json({}, 500);
    }
    return fixture(request);
  });
  render(<BrowserApp />);
  const open = await screen.findByRole("button", { name: "Open navigation" });
  const chatPath = window.location.pathname;
  expect(pinnedReadPaths).toEqual([]);
  await userEvent.click(open);
  const drawer = await screen.findByRole("dialog", { name: "Harness UI" });
  const failure = "Couldn't load pinned chats.";
  await within(drawer).findByText(failure);
  expect(screen.getAllByText(failure)).toHaveLength(1);
  expect(pinnedReadPaths).not.toEqual([]);
  await userEvent.click(
    within(drawer).getByRole("button", { name: "Workspace menu" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Settings" }),
  );
  await waitFor(() => expect(window.location.pathname).toMatch(/^\/settings/));
  expect(screen.queryByText(failure)).toBeNull();
  // Background invalidation may refetch while the drawer is still open.
  expect(new Set(pinnedReadPaths)).toEqual(new Set([chatPath]));
});

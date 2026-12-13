import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createClient, type Client } from "../../service-client";
import type { Schema } from "../../shared/api";
import { conversationKeys } from "../conversations/api";
import {
  fixtureSession,
  fixtureThread,
} from "../conversations/transcript/fixture";
import { BrowserLifecycle, BrowsersPage, CreateBrowser } from "./page";
import { ThreadBrowserPanel } from "./thread-browser";

let client: Client;
let cache: QueryClient;
let verbs: string[];
let thread: Schema["ThreadView"];
let session: Schema["SessionView"];
let browser: Schema["Browser"];
let options: Schema["Browser"][];
let bindings: Schema["BrowserBinding"][];
let catalogFails: boolean;
let refuse: boolean;
let requests: Request[];
let detailRequests: string[];
let supportsStop: boolean;
let supportsViewer: boolean;
let recipeSchema: Record<string, unknown> | undefined;
vi.mock("../../auth/context", () => ({ useClient: () => client }));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws" },
    basePath: "/workspace/ws",
    can: (verb: string) => verbs.includes(verb),
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/{{(\w+)}}/g, (_, name: string) =>
        String(values?.[name] ?? name),
      ),
    i18n: { resolvedLanguage: "en" },
  }),
}));
vi.mock("./viewer", () => ({ BrowserViewer: () => <div>Mounted viewer</div> }));
beforeEach(() => {
  supportsStop = true;
  supportsViewer = true;
  recipeSchema = undefined;
  verbs = ["read", "run", "write"];
  thread = fixtureThread({ version: 1 });
  session = fixtureSession();
  browser = {
    id: "browser_1",
    name: "Retained browser",
    version: 3,
    status: "ready",
    control: "automation",
    source: "managed",
    get supports_stop() {
      return supportsStop;
    },
    get supports_viewer() {
      return supportsViewer;
    },
    provider_id: "provider_1",
    generation: 1,
    episode: 0,
  } as Schema["Browser"];
  options = [browser];
  bindings = [
    { browser_id: browser.id, tab_access: "thread", preparation: "first_use" },
  ];
  catalogFails = false;
  refuse = false;
  requests = [];
  detailRequests = [];
  cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client = createClient({
    baseUrl: "https://service.test",
    auth: { type: "session", csrfToken: "test-csrf" },
    maxReadRetries: 0,
    fetch: async (input, init) => {
      const request = new Request(input, init);
      const path = new URL(request.url).pathname;
      if (request.method !== "GET") {
        requests.push(request);
        if (refuse)
          return Response.json(
            { error: { code: "precondition_failed", message: "Changed" } },
            { status: 412 },
          );
        if (path.endsWith("/threads/thr_1/browsers")) {
          const payload = (await request.clone().json()) as {
            items: typeof bindings;
          };
          bindings = payload.items;
          return Response.json(payload, {
            headers: { ETag: `"thr_1:${thread.version}"` },
          });
        }
        return Response.json(browser);
      }
      if (path.endsWith("/provider-types/browser"))
        return Response.json({
          items: [
            {
              type: "fake",
              supports_stop: supportsStop,
              supports_viewer: supportsViewer,
              browser_recipe_schema: recipeSchema,
            },
          ],
        });
      if (path.endsWith("/browser-providers"))
        return Response.json({
          items: [
            { id: "provider_1", type: "fake", name: "Fake", enabled: true },
          ],
          next_cursor: null,
        });
      if (path.endsWith("/threads/thr_1/browsers"))
        return Response.json(
          { items: bindings },
          { headers: { ETag: `"thr_1:${thread.version}"` } },
        );
      if (path.endsWith("/threads/thr_1")) return Response.json(thread);
      if (path.endsWith("/sessions/ses_1")) return Response.json(session);
      if (path.endsWith("/browsers/browser_1")) {
        detailRequests.push("browser_1");
        return Response.json(browser);
      }
      if (path.endsWith("/browsers/browser_2")) {
        detailRequests.push("browser_2");
        return Response.json(options[1]);
      }
      if (path.endsWith("/browsers"))
        return catalogFails
          ? Response.json(
              {
                error: { code: "unavailable", message: "Catalog unavailable" },
              },
              { status: 503 },
            )
          : Response.json({ items: options, next_cursor: null });
      throw new Error(`Unexpected request ${request.method} ${path}`);
    },
  });
});
afterEach(() => {
  cleanup();
  cache.clear();
});
function start(lifecycle = false) {
  return render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        {lifecycle ? (
          <BrowserLifecycle browser={browser} />
        ) : (
          <ThreadBrowserPanel thread={thread} onClose={() => {}} />
        )}
      </MemoryRouter>
    </QueryClientProvider>,
  );
}
it("preserves the binding draft while a closed panel disconnects only its viewer", async () => {
  const user = userEvent.setup();
  browser = { ...browser, control: "human", episode: 1 };
  const panel = (active: boolean) => (
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <ThreadBrowserPanel
          thread={thread}
          active={active}
          onClose={() => {}}
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(panel(true));
  await user.click(await screen.findByRole("button", { name: "Open viewer" }));
  await screen.findByText("Mounted viewer");
  await user.click(screen.getByRole("button", { name: "Edit browsers" }));
  await user.click(screen.getByRole("combobox", { name: "Tab access" }));
  await user.click(
    await screen.findByRole("option", { name: "All browser tabs" }),
  );
  view.rerender(panel(false));
  expect(screen.queryByText("Mounted viewer")).toBeNull();
  expect(requests).toEqual([]);
  thread = fixtureThread({ version: 2 });
  act(() =>
    cache.setQueryData(conversationKeys("ws").thread(thread.id), thread),
  );
  view.rerender(panel(true));
  await screen.findByText("Mounted viewer");
  await user.click(screen.getByRole("button", { name: "Save selection" }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0].headers.get("If-Match")).toBe('\"thr_1:1\"');
  expect(await requests[0].clone().json()).toMatchObject({
    items: [{ tab_access: "global" }],
  });
});
it.each(["viewer", "application", "child", "archived"])(
  "withholds Thread mutation and control for %s",
  async (kind) => {
    if (kind === "viewer") verbs = ["read"];
    if (kind === "application") session = fixtureSession({ labels: {} });
    if (kind === "child") thread = fixtureThread({ origin: "child" });
    if (kind === "archived")
      thread = fixtureThread({ archived_at: "2026-10-31T00:00:00Z" });
    start();
    await screen.findByText("Retained browser");
    expect(screen.queryByRole("button", { name: "Edit browsers" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Take control" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop browser" })).toBeNull();
    expect(requests).toEqual([]);
  },
);
it("reloads remote bindings and their Thread version after a conflict", async () => {
  const user = userEvent.setup();
  options.push({ ...browser, id: "browser_2", name: "Remote browser" });
  start();
  await user.click(
    await screen.findByRole("button", { name: "Edit browsers" }),
  );
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Save selection",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  thread = fixtureThread({ version: 2 });
  act(() =>
    cache.setQueryData(conversationKeys("ws").thread(thread.id), thread),
  );
  refuse = true;
  await user.click(screen.getByRole("button", { name: "Save selection" }));
  await screen.findByRole("button", { name: "Reload" });
  expect(requests[0].headers.get("If-Match")).toBe('"thr_1:1"');
  expect(await requests[0].clone().json()).toEqual({
    items: [
      {
        browser_id: "browser_1",
        tab_access: "thread",
        preparation: "first_use",
      },
    ],
  });
  const remote = {
    browser_id: "browser_2",
    tab_access: "global",
    preparation: "run_start",
  } as const;
  bindings = [...bindings, remote];
  await user.click(screen.getByRole("button", { name: "Reload" }));
  await waitFor(() =>
    expect(
      screen.getAllByRole("button", { name: "Remove browser" }),
    ).toHaveLength(2),
  );
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: "Reload" })).toBeNull(),
  );
  refuse = false;
  await user.click(screen.getByRole("button", { name: "Save selection" }));
  await waitFor(() => expect(requests).toHaveLength(2));
  expect(requests[1].headers.get("If-Match")).toBe('"thr_1:2"');
  expect(await requests[1].clone().json()).toEqual({ items: bindings });
  expect(bindings[1]).toEqual(remote);
});
it("defers detail queries for all bindings until the panel opens", async () => {
  options.push({ ...browser, id: "browser_2", name: "Other browser" });
  bindings.push({ ...bindings[0], browser_id: "browser_2" });
  const panel = (active: boolean) => (
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <ThreadBrowserPanel
          thread={thread}
          active={active}
          onClose={() => {}}
        />
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(panel(false));
  await screen.findByText("browser_2");
  expect(detailRequests).toEqual([]);
  view.rerender(panel(true));
  await screen.findByText("Other browser");
  expect(detailRequests.sort()).toEqual(["browser_1", "browser_2"]);
});
it("does not pair a cached binding with a newer streamed Thread version before editing", async () => {
  const user = userEvent.setup();
  start();
  await screen.findByText("Retained browser");
  // Another client changed the binding; only its Thread update reached this client.
  thread = fixtureThread({ version: 2 });
  act(() =>
    cache.setQueryData(conversationKeys("ws").thread(thread.id), thread),
  );
  await user.click(screen.getByRole("button", { name: "Edit browsers" }));
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Save selection",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  refuse = true;
  await user.click(screen.getByRole("button", { name: "Save selection" }));
  await screen.findByRole("button", { name: "Reload" });
  expect(requests[0].headers.get("If-Match")).toBe('\"thr_1:1\"');
  expect(await requests[0].clone().json()).toMatchObject({
    items: [{ browser_id: "browser_1" }],
  });
});
it.each(["missing", "failed"])(
  "retains a saved selection when the browser catalog is %s",
  async (kind) => {
    options = [];
    catalogFails = kind === "failed";
    start();
    await userEvent.click(
      await screen.findByRole("button", { name: "Edit browsers" }),
    );
    await screen.findByText("browser_1");
    await waitFor(() =>
      expect(
        (
          screen.getByRole("button", {
            name: "Save selection",
          }) as HTMLButtonElement
        ).disabled,
      ).toBe(true),
    );
    expect(requests).toEqual([]);
  },
);
it("uses the observed Browser version for takeover and handback and disconnects the viewer", async () => {
  const user = userEvent.setup();
  start();
  await user.click(await screen.findByRole("button", { name: "Take control" }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0].headers.get("If-Match")).toBe('"browser_1:3"');
  expect(await requests[0].clone().json()).toEqual({ thread_id: "thr_1" });
  browser = { ...browser, control: "human", episode: 1, version: 4 };
  act(() =>
    cache.setQueryData(["browsers", "ws", "detail", browser.id], browser),
  );
  await user.click(await screen.findByRole("button", { name: "Open viewer" }));
  expect(screen.getByText("Mounted viewer")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Return control" }));
  await waitFor(() => expect(requests).toHaveLength(2));
  expect(requests[1].headers.get("If-Match")).toBe('"browser_1:4"');
  expect(screen.queryByText("Mounted viewer")).toBeNull();
  expect(screen.queryByRole("button", { name: "Delete browser" })).toBeNull();
});
it("offers start but not takeover for a retained stopped Browser", async () => {
  browser = { ...browser, status: "stopped" };
  start();
  await userEvent.click(
    await screen.findByRole("button", { name: "Start browser" }),
  );
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0].url).toContain("/prepare");
  expect(screen.queryByRole("button", { name: "Take control" })).toBeNull();
});
it("shows the legacy terminal idle timeout in Browser details", async () => {
  browser = {
    ...browser,
    idle_seconds: 1800,
    stop_after_seconds: null,
    delete_after_seconds: null,
  };
  options = [browser];
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <BrowsersPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByText("Retained browser"));
  await screen.findByText("Delete after idle");
  expect(screen.getByText("30 minutes")).toBeTruthy();
  expect(screen.getAllByText("Never")).toHaveLength(1);
});
it("stops the observed generation and keeps deletion on the resource surface", async () => {
  start(true);
  await userEvent.click(
    await screen.findByRole("button", { name: "Stop browser" }),
  );
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0].url).toContain("/stop");
  expect(requests[0].headers.get("If-Match")).toBe('"browser_1:3"');
  expect(screen.getByRole("button", { name: "Delete browser" })).toBeTruthy();
});

it("does not offer stop when the provider cannot retain a stopped profile", async () => {
  supportsStop = false;
  start(true);
  await screen.findByRole("button", { name: "Delete browser" });
  expect(screen.queryByRole("button", { name: "Stop browser" })).toBeNull();
  expect(screen.getByRole("button", { name: "Delete browser" })).toBeTruthy();
});

it.each(["", "60"])(
  "uses the non-stop provider policy for delete value %s minutes",
  async (remove) => {
    supportsStop = false;
    const user = userEvent.setup();
    render(
      <QueryClientProvider client={cache}>
        <MemoryRouter>
          <CreateBrowser onCreated={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await user.click(screen.getByRole("button", { name: "Create browser" }));
    await user.type(screen.getByLabelText("Name"), "Example");
    await user.click(await screen.findByRole("combobox", { name: "Provider" }));
    await user.click(await screen.findByRole("option", { name: "Fake" }));
    expect(
      screen.queryByRole("spinbutton", { name: "Stop after idle" }),
    ).toBeNull();
    if (remove)
      await user.type(
        screen.getByRole("spinbutton", { name: "Delete after idle" }),
        remove,
      );
    await user.click(screen.getByRole("button", { name: "Create browser" }));
    await waitFor(() => expect(requests).toHaveLength(1));
    const body = await requests[0].json();
    expect(body).toEqual({
      name: "Example",
      provider_id: "provider_1",
      ...(remove ? { delete_after_seconds: 3600 } : {}),
    });
  },
);

it("renders provider recipe defaults and submits edited values", async () => {
  recipeSchema = {
    type: "object",
    properties: {
      region: { type: "string", title: "Region", default: "us-west" },
      timeout: { type: "integer", title: "Timeout seconds", default: 300 },
    },
  };
  supportsStop = false;
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <CreateBrowser onCreated={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole("button", { name: "Create browser" }));
  await user.type(screen.getByLabelText("Name"), "Example");
  await user.click(await screen.findByRole("combobox", { name: "Provider" }));
  await user.click(await screen.findByRole("option", { name: "Fake" }));
  expect((screen.getByLabelText("Region") as HTMLInputElement).value).toBe(
    "us-west",
  );
  const timeout = screen.getByRole("spinbutton", { name: "Timeout" });
  expect(timeout).toHaveProperty("value", "5");
  await user.clear(timeout);
  await user.type(timeout, "2");
  await user.click(screen.getByRole("button", { name: "Create browser" }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(await requests[0].json()).toMatchObject({
    recipe: { region: "us-west", timeout: 120 },
  });
});

it("explains when a managed provider cannot offer human control", async () => {
  supportsViewer = false;
  start();
  await screen.findByText(
    "This browser provider does not support a viewer or human control.",
  );
  expect(screen.queryByRole("button", { name: "Take control" })).toBeNull();
});

it("saves reordered browser bindings and shows the new default", async () => {
  const user = userEvent.setup();
  options.push({ ...browser, id: "browser_2", name: "Second browser" });
  start();
  await user.click(
    await screen.findByRole("button", { name: "Edit browsers" }),
  );
  await waitFor(() =>
    expect(
      (screen.getByRole("button", { name: "Add browser" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false),
  );
  await user.click(screen.getByRole("button", { name: "Add browser" }));
  await user.click(
    screen.getAllByRole("button", { name: "Move browser up" })[1],
  );
  await user.click(screen.getByRole("button", { name: "Save selection" }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(await requests[0].clone().json()).toMatchObject({
    items: [{ browser_id: "browser_2" }, { browser_id: "browser_1" }],
  });
  const selected = await screen.findByRole("button", {
    name: /Second browser.*Default/,
  });
  expect(selected.getAttribute("aria-pressed")).toBe("true");
});

it("keeps stop and delete available from the instance after its App is disabled", async () => {
  browser.provider_availability = "app_disabled";
  start(true);
  expect(
    await screen.findByText(/The App Plugin for this provider is disabled/),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Take control" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Start browser" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Stop browser" }));
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0].url).toContain("/stop");
  expect(screen.getByRole("button", { name: "Delete browser" })).toBeTruthy();
});

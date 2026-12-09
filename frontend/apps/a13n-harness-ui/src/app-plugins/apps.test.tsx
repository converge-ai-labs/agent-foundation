// @vitest-environment jsdom
import { StrictMode, type ReactNode, useState } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { createTransport, type Schema } from "../transport/client";
import { GuestAccessContext, TransportContext } from "../transport/context";
import { ConversationTranscript } from "../conversations/transcript";
import { LiveThreadsProvider } from "../conversations/live-threads";
import type { DisplayBlock } from "../conversations/stream";
import { createPortal } from "react-dom";
import { HostIcon, hostIconNames } from "./bridge";
import { AppComposerActions } from "./composer-actions";
import type {
  AppContribution,
  AppNotification,
  AppCard,
  HostContext,
  Json,
} from "./contract";
import { HostViewContext, useApp, useWorkbenchTab } from "./context";
import {
  NotificationSettings,
  NotificationsProvider,
} from "../shell/notifications";
import { AppearanceProvider } from "../appearance/react";
import { AppearanceStore } from "../appearance/store";
import { useAppNotifications } from "./notification-presenter";
import { useHostNotifications } from "./host-events";
import { focusedPhase, useHostActivity } from "./host-activity";
import { AgentPicker, ModelPicker } from "./resource-pickers";
import {
  AppPluginsProvider,
  createPeer,
  useAppRegistry,
  validateContribution,
  type InventoryEntry,
} from "./registry";
import {
  AppCardSlot,
  AppHeaderActions,
  AppHome,
  AppOverlays,
  AppRoute,
  AppSettingsLinks,
  AppSidebarItems,
} from "./slots";
import { AppWorkbenchPanel } from "./workbench-tab";

const epoch = "2026-12-03T00:00:00Z";
const card: AppCard = {
  id: `appcard_${"a".repeat(32)}`,
  app_id: "fixture",
  kind: "greeting",
  schema_version: 1,
  anchor: { thread_id: "thread-fixture", run_id: "run-fixture" },
  payload: "Private example",
};
function appEntry(
  app_id: string,
  surfaces: InventoryEntry["surfaces"] = [],
): InventoryEntry {
  return {
    app_id,
    name: app_id,
    version: "1",
    enabled: true,
    origin: `local/${app_id}`,
    source: "local",
    surfaces,
    harness_plugin: true,
    native_attachments: 0,
    backend: "absent",
    bridge: 1,
    entry_url: `/api/app-plugins/${app_id}/assets/1/index.js`,
    styles: [`/api/app-plugins/${app_id}/assets/1/style.css`],
  };
}
function harness({
  entries = [appEntry("fixture", ["home", "notification_presenter"])],
  modules,
  initial = "/",
  urgent = "core",
  presenter = "fixture",
  styles,
}: {
  entries?: InventoryEntry[];
  modules: Record<string, AppContribution | Promise<AppContribution>>;
  initial?: string;
  urgent?: string;
  presenter?: string;
  styles?: (url: string, signal: AbortSignal) => Promise<void>;
}) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const transport = createTransport("fixture-test", vi.fn());
  const inventory = {
    apps: entries,
    surfaces: {
      home: "fixture",
      notification_presenter: presenter,
      notification_urgent: urgent,
    },
    diagnostics: [],
  };
  const requests = vi.fn(async (request: Request) =>
    new URL(request.url).pathname === "/api/app-plugins/"
      ? Response.json(inventory)
      : new Response(null, { status: 404 }),
  );
  vi.stubGlobal("fetch", requests);
  const module = vi.fn(async (url: string) => ({
    default: await modules[url.split("/")[3]!],
  }));
  const loadStyle = vi.fn(styles ?? (async () => {}));
  const marked = vi.fn();
  const wrap = (children: ReactNode) => (
    <StrictMode>
      <QueryClientProvider client={queries}>
        <TransportContext value={transport}>
          <MemoryRouter initialEntries={[initial]}>
            <AppPluginsProvider
              loaders={{ style: loadStyle, module }}
              markModuleLoaded={marked}
            >
              {children}
            </AppPluginsProvider>
          </MemoryRouter>
        </TransportContext>
      </QueryClientProvider>
    </StrictMode>
  );
  return { wrap, queries, transport, requests, module, loadStyle, marked };
}
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("uses owner transport for App and host requests under their respective roots", async () => {
  const { wrap, requests } = harness({ modules: { fixture: {} } });
  requests.mockImplementation(async (request) => {
    if (new URL(request.url).pathname === "/api/app-plugins/") {
      return Response.json({
        apps: [appEntry("fixture")],
        surfaces: {},
        diagnostics: [],
      });
    }
    if (request.redirect === "manual")
      return Object.defineProperty(
        new Response(null, { status: 302 }),
        "type",
        { value: "opaqueredirect" },
      );
    return Response.json({ path: new URL(request.url).pathname });
  });
  function RequestProbe() {
    const registry = useAppRegistry();
    const app = registry.apps[0];
    if (!app) return null;
    const api = registry.appContext(app.entry);
    return (
      <button
        onClick={async () => {
          await api.request("/hello/", { method: "POST", body: "payload" });
          await api.hostRequest("/api/threads?limit=3");
          await api.hostRequest("projects");
          const manual = await api.hostRequest("/api/app-plugins", {
            redirect: "manual",
          });
          expect(manual.type).toBe("opaqueredirect");
          await expect(api.hostRequest("/api/../outside")).rejects.toThrow();
          await expect(
            api.hostRequest("https://example.invalid/threads"),
          ).rejects.toThrow();
          await expect(api.request("../other/hello")).rejects.toThrow();
        }}
      >
        Run owner requests
      </button>
    );
  }
  render(wrap(<RequestProbe />));
  const run = await screen.findByRole("button", { name: "Run owner requests" });
  await act(async () => {
    fireEvent.click(run);
  });
  const ownerCalls = () =>
    requests.mock.calls.filter(
      ([request]) => new URL(request.url).pathname !== "/api/app-plugins/",
    );
  await waitFor(() => expect(ownerCalls()).toHaveLength(4));
  expect(
    ownerCalls().map(([request]) => ({
      url: new URL(request.url).pathname + new URL(request.url).search,
      method: request.method,
      authorization: request.headers.get("Authorization"),
      redirect: request.redirect,
    })),
  ).toEqual([
    {
      url: "/api/apps/fixture/hello/",
      method: "POST",
      authorization: "Bearer fixture-test",
      redirect: "follow",
    },
    {
      url: "/api/threads?limit=3",
      method: "GET",
      authorization: "Bearer fixture-test",
      redirect: "follow",
    },
    {
      url: "/api/projects",
      method: "GET",
      authorization: "Bearer fixture-test",
      redirect: "follow",
    },
    {
      url: "/api/app-plugins",
      method: "GET",
      authorization: "Bearer fixture-test",
      redirect: "manual",
    },
  ]);
});

it("mounts a healthy App without waiting on a sibling and isolates failing CSS", async () => {
  let unblock!: (app: AppContribution) => void;
  const pending = new Promise<AppContribution>((resolve) => {
    unblock = resolve;
  });
  const { wrap, marked } = harness({
    entries: [
      appEntry("slow"),
      appEntry("fixture", ["home"]),
      appEntry("broken"),
    ],
    modules: {
      slow: pending,
      fixture: { home: () => <p>Healthy home</p> },
      broken: {},
    },
    styles: async (url) => {
      if (url.includes("/broken/")) throw Error("Private path");
    },
  });
  function Status() {
    const { records, issues } = useAppRegistry();
    return (
      <output>
        {[...records].map(([id, { state }]) => `${id}:${state}`).join(" ")}{" "}
        {issues.length}
      </output>
    );
  }
  render(
    wrap(
      <>
        <Status />
        <AppHome>Core draft</AppHome>
      </>,
    ),
  );
  expect(await screen.findByText("Healthy home")).toBeTruthy();
  expect(
    screen.getByText(/slow:loading.*fixture:ready.*broken:failed/),
  ).toBeTruthy();
  expect(marked).toHaveBeenCalledTimes(3);
  await act(async () => {
    unblock({});
  });
  expect(await screen.findByText(/slow:ready/)).toBeTruthy();
});

it.each([
  "pages",
  "sidebarItems",
  "settings",
  "workbenchTabs",
  "composerActions",
] as const)(
  "admits host and custom icons and rejects unknown icon names in %s",
  (slot) => {
    const component = () => null;
    const view = { id: "fixture", label: "Fixture", component };
    for (const icon of ["checklist", component]) {
      expect(
        validateContribution({
          pages: [view],
          [slot]: [
            { ...view, pageId: view.id, kind: "button", run() {}, icon },
          ],
        })[slot]?.[0],
      ).toMatchObject({ icon });
    }
    for (const icon of ["not-an-icon", "constructor", {}]) {
      expect(() =>
        validateContribution({
          pages: [view],
          [slot]: [
            { ...view, pageId: view.id, kind: "button", run() {}, icon },
          ],
        }),
      ).toThrow("Invalid App contribution slot.");
    }
  },
);

it("uses page, sidebar, settings and composer icons without changing accessible labels", async () => {
  const { wrap } = harness({
    modules: {
      fixture: {
        pages: [
          {
            id: "inherit",
            label: "Page icon",
            component: () => null,
            icon: "book",
          },
          {
            id: "override",
            label: "Sidebar override",
            component: () => null,
            icon: "book",
          },
        ],
        sidebarItems: [
          { pageId: "inherit" },
          {
            pageId: "override",
            icon: () => <img src="/custom-mark.svg" alt="" />,
          },
        ],
        settings: [
          {
            id: "preferences",
            label: "Preferences",
            component: () => null,
            icon: "gear",
          },
        ],
        composerActions: [
          {
            id: "start",
            label: "Start",
            kind: "button",
            run() {},
            icon: "play",
          },
        ],
      },
    },
  });
  expect(hostIconNames).toEqual(
    expect.arrayContaining(["book", "gear", "play"]),
  );
  render(
    wrap(
      <>
        <AppSidebarItems />
        <AppSettingsLinks />
        <AppComposerActions
          disabled={false}
          composer={{ getText: () => "", replaceText() {}, insertText() {} }}
        />
        <HostIcon name="book" data-testid="book" />
        <HostIcon name="gear" data-testid="gear" size={24} />
        <HostIcon name="play" data-testid="play" />
      </>,
    ),
  );
  for (const [role, label, icon] of [
    ["link", "Page icon", "book"],
    ["link", "Preferences", "gear"],
    ["button", "Start", "play"],
  ]) {
    expect(
      (await screen.findByRole(role!, { name: label })).querySelector("svg")
        ?.innerHTML,
    ).toBe(screen.getByTestId(icon!).innerHTML);
  }
  expect(screen.getByTestId("gear").getAttribute("width")).toBe("24");
  expect(
    screen
      .getByRole("link", { name: "Sidebar override" })
      .querySelector("img")
      ?.getAttribute("src"),
  ).toBe("/custom-mark.svg");
});

it("provides the five owner slots, route views, reactive sidebar badges and workbench context", async () => {
  const title = vi.fn();
  const close = vi.fn();
  function Badge() {
    const [count, setCount] = useState(1);
    return (
      <span data-testid="badge" onMouseEnter={() => setCount(2)}>
        {count}
      </span>
    );
  }
  const { wrap } = harness({
    initial: "/apps/fixture-2/panel-2/child",
    entries: [appEntry("fixture-2")],
    modules: {
      "fixture-2": {
        sidebarItems: [
          { pageId: "panel-2", badge: Badge },
          { pageId: "other" },
        ],
        pages: [
          {
            id: "panel-2",
            label: "Panel",
            component: () => <p>Page for {useApp().appId}</p>,
          },
          { id: "other", label: "Other", component: () => null },
        ],
        overlays: [
          { id: "overlay", component: () => <button>App overlay</button> },
        ],
        settings: [
          {
            id: "panel-2",
            label: "App preferences",
            component: () => <p>Configuration</p>,
          },
        ],
        headerActions: [
          {
            id: "action",
            label: "Header App",
            component: () => <button>App action</button>,
          },
        ],
        workbenchTabs: [
          {
            id: "editor-2",
            label: "App editor",
            component: () => {
              const tab = useWorkbenchTab();
              return (
                <button
                  onClick={() => {
                    tab.setTitle(String(tab.params?.title));
                    tab.close();
                  }}
                >
                  {tab.instanceKey}
                </button>
              );
            },
          },
        ],
      },
    },
  });
  render(
    wrap(
      <>
        <AppSidebarItems />
        <AppSettingsLinks />
        <AppOverlays />
        <AppHeaderActions />
        <AppWorkbenchPanel
          tab={{
            appId: "fixture-2",
            tabId: "editor-2",
            instanceKey: "instance-one",
            params: { title: "Updated" },
          }}
          close={close}
          setTitle={title}
        />
        <Routes>
          <Route path="/apps/:appId/:pageId/*" element={<AppRoute />} />
          <Route
            path="/settings/apps/:appId/:sectionId"
            element={<AppRoute section />}
          />
        </Routes>
      </>,
    ),
  );
  expect(await screen.findByText("Page for fixture-2")).toBeTruthy();
  const badge = screen.getByTestId("badge");
  expect(badge.textContent).toBe("1");
  fireEvent.mouseEnter(badge);
  expect(badge.textContent).toBe("2");
  expect(screen.getByRole("button", { name: "App overlay" })).toBeTruthy();
  expect(screen.getByRole("group", { name: "Header App" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "instance-one" }));
  expect(close).toHaveBeenCalledOnce();
  expect(title).toHaveBeenCalledWith("Updated");
  fireEvent.click(screen.getByRole("link", { name: "App preferences" }));
  expect(await screen.findByText("Configuration")).toBeTruthy();
});

it("preserves core Home fallback and healthy siblings after an App slot throws", async () => {
  const log = vi.spyOn(console, "error").mockImplementation(() => {});
  const { wrap } = harness({
    modules: {
      fixture: {
        home() {
          throw Error("private stack");
        },
        headerActions: [
          { id: "ok", label: "Healthy", component: () => <p>Still working</p> },
        ],
      },
    },
  });
  render(
    wrap(
      <>
        <AppHome>
          <input aria-label="Draft" defaultValue="Keep me" />
        </AppHome>
        <AppHeaderActions />
      </>,
    ),
  );
  expect(await screen.findByText("Still working")).toBeTruthy();
  expect(
    (screen.getByRole("textbox", { name: "Draft" }) as HTMLInputElement).value,
  ).toBe("Keep me");
  expect(screen.queryByText(/private stack/)).toBeNull();
  expect(log).toHaveBeenCalled();
});

it("inserts via host-owned composer callbacks for buttons, toggles and popovers", async () => {
  const insertText = vi.fn();
  const replaceText = vi.fn();
  const composer = { insertText, replaceText, getText: () => "draft" };
  const { wrap } = harness({
    modules: {
      fixture: {
        composerActions: [
          {
            id: "insert",
            label: "Insert hint",
            kind: "button",
            run: ({ insertText }) => insertText("Hint"),
          },
          {
            id: "toggle",
            label: "App mode",
            kind: "toggle",
            run: ({ insertText }, next) =>
              insertText(String(next), { at: "end" }),
          },
          {
            id: "palette",
            label: "Open palette",
            kind: "popover",
            component: ({ getText, replaceText }) => (
              <button onClick={() => replaceText(getText().toUpperCase())}>
                Pick color
              </button>
            ),
          },
        ],
      },
    },
  });
  const view = render(
    wrap(<AppComposerActions disabled={false} composer={composer} />),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Insert hint" }));
  const toggle = screen.getByRole("button", { name: "App mode" });
  fireEvent.click(toggle);
  await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
  fireEvent.click(screen.getByRole("button", { name: "Open palette" }));
  fireEvent.click(await screen.findByRole("button", { name: "Pick color" }));
  expect(insertText.mock.calls).toEqual([["Hint"], ["true", { at: "end" }]]);
  expect(replaceText).toHaveBeenCalledWith("DRAFT");
  view.rerender(wrap(<AppComposerActions disabled composer={composer} />));
  expect(
    (screen.getByRole("button", { name: "Insert hint" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
});

it("deduplicates saved/live App cards by identity and keeps card payloads off guest views", async () => {
  const live: DisplayBlock = {
    id: `app-card:${card.id}`,
    kind: "app_card",
    text: "",
    done: true,
    card,
  };
  const saved = {
    position: 1,
    message_kind: "response",
    timestamp: epoch,
    failures: [],
    parts: [
      {
        kind: "app_card",
        app_card: { ...card, payload: "Previous checkpoint" },
      },
    ],
  } satisfies Schema<"TranscriptEntry">;
  const { wrap } = harness({
    modules: {
      fixture: {
        appCards: [
          {
            kind: "greeting",
            schemaVersion: 1,
            component: ({ card }) => <strong>{String(card.payload)}</strong>,
          },
        ],
      },
    },
  });
  const format = (entries: Schema<"TranscriptEntry">[]) => (
    <ConversationTranscript
      blocks={[live]}
      entries={entries}
      threadId={card.anchor.thread_id}
      localInputs={[]}
    />
  );
  const ui = render(wrap(format([])));
  expect(await screen.findByText("Private example")).toBeTruthy();
  ui.rerender(wrap(format([saved, { ...saved, position: 2 }])));
  expect(screen.getAllByText("Private example")).toHaveLength(1);
  expect(screen.queryByText("Previous checkpoint")).toBeNull();
  ui.rerender(
    wrap(
      <GuestAccessContext value={{} as Schema<"ShareAccess">}>
        {format([saved])}
      </GuestAccessContext>,
    ),
  );
  expect(screen.queryByText("Private example")).toBeNull();
  expect(screen.queryByText("App card unavailable")).toBeNull();
  expect(screen.queryByText("Previous checkpoint")).toBeNull();
  ui.rerender(wrap(<AppCardSlot card={{ ...card, schema_version: 2 }} />));
  expect(screen.getByText("App card unavailable")).toBeTruthy();
});

it.each([
  "accept",
  "portal",
  "external-portal",
  "decline",
  "throw",
  "temporarily-empty",
  "expiry",
  "unmount",
  "urgent-core",
  "urgent-presenter",
] as const)("routes foreground notices: %s", async (mode) => {
  const fallback =
    vi.fn<(remaining: number, notice: AppNotification) => void>();
  const open = vi.fn();
  let presenterNotice: AppNotification | undefined;
  const listener = vi.fn();
  const another = vi.fn();
  const error = vi.spyOn(console, "error").mockImplementation(() => {});
  const urgent = mode.startsWith("urgent");
  const { wrap } = harness({
    urgent: mode === "urgent-presenter" ? "presenter" : "core",
    modules: {
      fixture: {
        notificationPresenter: {
          accepts: () => mode !== "decline",
          component: ({
            notice,
            decline,
            portalTarget,
          }: {
            notice: AppNotification;
            decline(): void;
            portalTarget: HTMLElement;
          }) => {
            presenterNotice = notice;
            if (mode === "throw") throw Error("private failure");
            if (mode === "temporarily-empty") return null;
            const control = (
              <button
                onClick={() => {
                  decline();
                  decline();
                }}
              >
                {notice.message}
              </button>
            );
            return mode === "portal"
              ? createPortal(control, portalTarget)
              : mode === "external-portal"
                ? createPortal(control, document.body)
                : control;
          },
        },
      },
    },
  });
  function Receive() {
    const ready = useAppRegistry().apps.length > 0;
    const { present, presentation, setCompanionAnchor } = useAppNotifications();
    useHostNotifications(listener);
    useHostNotifications(another);
    const [shown, setShown] = useState(true);
    return (
      <>
        <button
          disabled={!ready}
          onClick={() =>
            present(
              {
                id: "one",
                kind: "inbox",
                status: urgent ? "needs_human" : "result",
                title: "Test",
                message: "From App",
                timeout: urgent ? 0 : mode === "expiry" ? 100 : 8000,
                threadId: "thread-notice",
                projectId: "project-notice",
                inboxItemId: "inbox-notice",
                open,
              },
              fallback,
            )
          }
        >
          Publish
        </button>
        <button onClick={() => setShown(false)}>Hide App surface</button>
        <div ref={setCompanionAnchor} />
        {shown && presentation}
      </>
    );
  }
  render(wrap(<Receive />));
  const publish = screen.getByRole("button", {
    name: "Publish",
  }) as HTMLButtonElement;
  await waitFor(() => expect(publish.disabled).toBe(false));
  fireEvent.click(publish);
  expect(listener).toHaveBeenCalledExactlyOnceWith({
    type: "arrived",
    notice: expect.objectContaining({
      id: "one",
      threadId: "thread-notice",
      projectId: "project-notice",
      inboxItemId: "inbox-notice",
      urgent,
    }),
  });
  expect(listener.mock.calls[0]?.[0].notice).not.toHaveProperty("open");
  if (mode === "expiry") {
    const control = await screen.findByRole("button", { name: "From App" });
    fireEvent.mouseEnter(control);
    act(() => control.focus());
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "From App" })).toBeNull(),
    );
    expect(fallback).not.toHaveBeenCalled();
    expect(listener.mock.calls.map(([event]) => event.type)).toEqual([
      "arrived",
      "dismissed",
    ]);
    expect(another.mock.calls).toEqual(listener.mock.calls);
    expect(open).not.toHaveBeenCalled();
    return;
  }
  if (mode === "temporarily-empty") {
    await act(async () => {});
    expect(fallback).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Hide App surface" }));
  }
  if (
    mode === "accept" ||
    mode === "portal" ||
    mode === "external-portal" ||
    mode === "urgent-presenter" ||
    mode === "unmount"
  ) {
    const presenter = await screen.findByRole("button", { name: "From App" });
    expect(fallback).not.toHaveBeenCalled();
    if (mode === "unmount")
      fireEvent.click(screen.getByRole("button", { name: "Hide App surface" }));
    else fireEvent.click(presenter);
  }
  await waitFor(() => expect(fallback).toHaveBeenCalledOnce());
  const [remaining, coreNotice] = fallback.mock.calls[0]!;
  act(() => {
    presenterNotice?.dismiss();
    presenterNotice?.open();
  });
  expect(open).not.toHaveBeenCalled();
  const clock = vi.spyOn(Date, "now").mockReturnValue(coreNotice.expiresAt + 1);
  act(() => {
    coreNotice.open();
    coreNotice.dismiss();
    coreNotice.open();
  });
  clock.mockRestore();
  expect(open).toHaveBeenCalledOnce();
  expect(listener.mock.calls.map(([event]) => event.type)).toEqual([
    "arrived",
    "opened",
  ]);
  expect(another.mock.calls).toEqual(listener.mock.calls);
  if (urgent) expect(remaining).toBe(0);
  else expect(remaining).toBeGreaterThan(0);
  expect(remaining).toBeLessThanOrEqual(8000);
  if (mode === "throw") expect(error).toHaveBeenCalled();
});

it("runs READY peer calls with detached JSON, version negotiation, cancellation and cycle-only ancestry", async () => {
  const lifetime = new AbortController();
  let resolveSlow!: (value: Json) => void;
  const slow = new Promise<Json>((resolve) => {
    resolveSlow = resolve;
  });
  const records = new Map([
    [
      "caller",
      {
        state: "ready" as const,
        entry: appEntry("caller"),
        contribution: {} as AppContribution,
      },
    ],
    [
      "other",
      {
        state: "ready" as const,
        entry: appEntry("other"),
        contribution: {
          exports: [
            {
              capability: "echo",
              majorVersion: 1,
              handler: (payload: Json) => payload,
            },
          ],
        } as AppContribution,
      },
    ],
    [
      "target",
      {
        state: "ready" as const,
        entry: appEntry("target"),
        contribution: {
          exports: [
            {
              capability: "echo",
              majorVersion: 1,
              handler: (payload: Json) => payload,
            },
            { capability: "slow", majorVersion: 1, handler: () => slow },
            {
              capability: "nest",
              majorVersion: 2,
              handler: async (_payload, _signal, context) => {
                await Promise.resolve();
                return Promise.all([
                  context.peer
                    .call("other", "echo", 1, 5)
                    .then(({ status }) => status),
                  context.peer
                    .call("caller", "echo", 1, 5)
                    .then(({ status }) => status),
                  context.peer
                    .call("target", "echo", 1, 5)
                    .then(({ status }) => status),
                ]);
              },
            },
          ],
        } as AppContribution,
      },
    ],
  ]);
  const call = createPeer(() => records, lifetime.signal);
  const input = { value: [3] };
  expect(await call("caller", "caller", "echo", 1, input)).toEqual({
    status: "failed",
  });
  const echoed = await call("caller", "target", "echo", 1, input);
  expect(echoed).toEqual({ status: "ok", value: input });
  if (echoed.status === "ok") expect(echoed.value).not.toBe(input);
  expect(await call("caller", "target", "nest", 1, null)).toEqual({
    status: "incompatible",
  });
  expect(await call("caller", "target", "nest", 2, null)).toEqual({
    status: "ok",
    value: ["ok", "failed", "failed"],
  });
  expect(await call("caller", "missing", "echo", 1, null)).toEqual({
    status: "missing",
  });
  const signal = new AbortController();
  const pending = call("caller", "target", "slow", 1, null, signal.signal);
  expect(await call("other", "target", "echo", 1, 6)).toEqual({
    status: "ok",
    value: 6,
  });
  expect(await call("target", "other", "echo", 1, 7)).toEqual({
    status: "ok",
    value: 7,
  });
  signal.abort();
  expect(await pending).toEqual({ status: "failed" });
  resolveSlow(null);
  lifetime.abort();
  expect(await call("caller", "target", "echo", 1, input)).toEqual({
    status: "unavailable",
  });
});

it("reuses a single initial host activity snapshot and reports unknown then focused waiting", async () => {
  const { wrap, requests } = harness({ modules: {} });
  let reply!: (value: Response) => void;
  const initial = new Promise<Response>((resolve) => {
    reply = resolve;
  });
  const request = requests.getMockImplementation()!;
  requests.mockImplementation(async (input) => {
    switch (new URL(input.url).pathname) {
      case "/api/host-activity":
        return initial;
      case "/api/inbox":
        return Response.json({ unread_count: 3 });
      case "/api/threads/thread-focused":
        return new Promise(() => {});
      default:
        return request(input);
    }
  });
  function Probe() {
    const activity = useHostActivity();
    return (
      <p>
        {activity.freshness}/{activity.state ?? "unknown"}/
        {activity.activePhase ?? "unknown"}/{activity.unreadInboxCount}
      </p>
    );
  }
  render(
    wrap(
      <HostViewContext
        value={{ activeThreadId: "thread-focused" } as HostContext}
      >
        <LiveThreadsProvider>
          <Probe />
          <Probe />
        </LiveThreadsProvider>
      </HostViewContext>,
    ),
  );
  expect(screen.getAllByText(/^loading\/unknown\/unknown\//)).toHaveLength(2);
  act(() => window.dispatchEvent(new Event("pagehide")));
  expect(screen.getAllByText(/^unavailable\/unknown\/unknown\//)).toHaveLength(
    2,
  );
  act(() => window.dispatchEvent(new Event("pageshow")));
  reply(
    Response.json({
      state: "busy",
      running_count: 1,
      waiting_count: 1,
      running_threads: ["thread-running"],
      waiting_threads: ["thread-focused"],
    }),
  );
  expect(await screen.findAllByText("fresh/busy/waiting_input/3")).toHaveLength(
    2,
  );
  expect(
    requests.mock.calls.filter(
      ([input]) =>
        !input.signal.aborted &&
        new URL(input.url).pathname === "/api/host-activity",
    ),
  ).toHaveLength(1);
  act(() => window.dispatchEvent(new Event("pagehide")));
  expect(screen.getAllByText("stale/busy/waiting_input/3")).toHaveLength(2);
  act(() => window.dispatchEvent(new Event("pageshow")));
});

it("projects focused activity without mistaking preparation or tool work for streaming", () => {
  const thread = (state: "preparing" | "running" | "inactive") =>
    ({ root_activity: { state } }) as Schema<"ThreadSummary">;
  expect(focusedPhase(undefined, "focused", undefined, [])).toEqual({});
  expect(focusedPhase(undefined, "focused", thread("preparing"), [])).toEqual({
    activePhase: "preparing",
  });
  expect(focusedPhase(undefined, "focused", thread("running"), [])).toEqual({
    activePhase: "thinking",
  });
  expect(
    focusedPhase(undefined, "focused", thread("running"), [
      { id: "tool", kind: "tool", name: "review", text: "" },
    ]),
  ).toEqual({ activePhase: "running_tool", activeToolName: "review" });
  expect(
    focusedPhase(undefined, "focused", thread("running"), [
      { id: "text", kind: "assistant", text: "Reply" },
    ]),
  ).toEqual({ activePhase: "streaming" });
  expect(focusedPhase(undefined, "focused", thread("inactive"), [])).toEqual({
    activePhase: "idle",
  });
});

it("uses one selectors request for controlled Model and native Agent pickers", async () => {
  const { wrap, requests } = harness({ modules: {} });
  const fetch = requests.getMockImplementation()!;
  requests.mockImplementation(async (input) =>
    new URL(input.url).pathname === "/api/selectors"
      ? Response.json({
          models: Array.from({ length: 7 }, (_, n) => ({
            model_id: `model-${n}`,
            name: `Model ${n}`,
            provider: "openai",
          })),
          agents: [
            { kind: "agent", agent_id: "agent-review", name: "Review agent" },
            {
              kind: "acp_agent",
              agent_id: "acp-external",
              name: "External agent",
            },
          ],
        })
      : fetch(input),
  );
  function Pickers() {
    const [model, setModel] = useState<string | null>("model-missing");
    const [agent, setAgent] = useState<string | null>(null);
    return (
      <>
        <ModelPicker value={model} onValueChange={setModel} />
        <AgentPicker value={agent} onValueChange={setAgent} />
        <output>
          {model}/{agent}
        </output>
      </>
    );
  }
  render(wrap(<Pickers />));
  const model = () => screen.getByRole("combobox", { name: "Model" });
  await waitFor(() => expect(model().textContent).toContain("model-missing"));
  fireEvent.click(model());
  const search = await screen.findByPlaceholderText("Workspace default");
  fireEvent.change(search, { target: { value: "Model 6" } });
  fireEvent.click(await screen.findByRole("option", { name: "Model 6" }));
  const user = userEvent.setup();
  await user.click(screen.getByRole("combobox", { name: "Agent" }));
  expect(screen.queryByRole("option", { name: "External agent" })).toBeNull();
  await user.click(await screen.findByRole("option", { name: "Review agent" }));
  expect(screen.getByText("model-6/agent-review")).toBeTruthy();
  expect(
    requests.mock.calls.filter(
      ([input]) =>
        !input.signal.aborted &&
        new URL(input.url).pathname === "/api/selectors",
    ),
  ).toHaveLength(1);
});

it("keeps legacy overlays mounted while switching exclusive managed companions", async () => {
  const { wrap } = harness({
    modules: {
      fixture: {
        overlays: [
          { id: "legacy", component: () => <span>Legacy overlay</span> },
          {
            id: "one",
            component: () => <span>Companion one</span>,
            managedCompanion: true,
          },
          {
            id: "two",
            component: () => <span>Companion two</span>,
            managedCompanion: true,
            label: { en: "Cat" },
          },
        ],
      },
    },
  });
  const store = new AppearanceStore(window);
  render(
    wrap(
      <AppearanceProvider store={store}>
        <AppOverlays />
      </AppearanceProvider>,
    ),
  );
  const old = await screen.findByText("Legacy overlay");
  for (const [value, text] of [
    ["current", null],
    ["fixture:one", "Companion one"],
    ["fixture:two", "Companion two"],
    ["missing:two", null],
    ["default", null],
  ] as const) {
    act(() => store.setCompanion(value));
    expect(screen.getByText("Legacy overlay")).toBe(old);
    expect(
      screen.queryAllByText(/^Companion /).map((node) => node.textContent),
    ).toEqual(text ? [text] : []);
    expect(store.getSnapshot().appearance.companion).toBe(value);
  }
  store.reset();
});

it.each(["switch", "hide", "open", "dismiss", "resume"] as const)(
  "leases a single notice to the desktop pet: %s",
  async (mode) => {
    const { wrap } = harness({ presenter: "core", modules: { fixture: {} } });
    const fallback =
      vi.fn<(remaining: number, notice: AppNotification) => void>();
    const open = vi.fn();
    const observed = vi.fn();
    function Receive() {
      const { present, presentation, setCompanionAnchor } =
        useAppNotifications();
      const ready = !!useAppRegistry().inventory;
      const [shown, setShown] = useState(true);
      useHostNotifications(observed);
      function send(id: string, status = "result") {
        present(
          {
            id,
            kind: "inbox",
            status,
            title: id,
            message: "Details",
            timeout: 8000,
            open,
          },
          fallback,
        );
      }
      return (
        <>
          <button
            disabled={!ready}
            onClick={() => {
              send("urgent", "needs_human");
              send("first");
              send("second");
            }}
          >
            Send burst
          </button>
          <button onClick={() => setShown(false)}>Remove desktop pet</button>
          {shown && <div ref={setCompanionAnchor} />} {presentation}
        </>
      );
    }
    render(wrap(<Receive />));
    const publish = screen.getByRole("button", {
      name: "Send burst",
    }) as HTMLButtonElement;
    await waitFor(() => expect(publish.disabled).toBe(false));
    vi.useFakeTimers();
    try {
      fireEvent.click(publish);
      const region = () =>
        screen.queryByRole("region", { name: "Desktop pet notification" });
      const bubble = screen.getByRole("region", {
        name: "Desktop pet notification",
      });
      expect(bubble.textContent).toContain("first");
      expect(fallback.mock.calls.map((call) => call[1].id)).toEqual([
        "urgent",
        "second",
      ]);
      const openAction = screen.getByRole("button", { name: "Open" });
      const dismiss = screen.getByRole("button", { name: "Dismiss" });
      const advance = (ms: number) => act(() => vi.advanceTimersByTime(ms));
      advance(2000);
      if (mode === "open" || mode === "resume") fireEvent.mouseEnter(bubble);
      if (mode === "switch" || mode === "resume") act(() => openAction.focus());
      if (mode === "resume") {
        // Moving focus inside and leaving hover still leaves a keyboard user reading.
        act(() => dismiss.focus());
        fireEvent.mouseLeave(bubble);
        advance(10000);
        expect(region()).toBe(bubble);
        act(() => dismiss.blur());
        advance(5999);
        expect(region()).toBe(bubble);
        advance(1);
      } else if (mode === "open" || mode === "dismiss") {
        if (mode === "open") advance(10000);
        expect(region()).toBe(bubble);
        fireEvent.click(mode === "open" ? openAction : dismiss);
      } else {
        if (mode === "switch") {
          advance(10000);
          expect(region()).toBe(bubble);
          fireEvent.click(
            screen.getByRole("button", { name: "Remove desktop pet" }),
          );
        } else {
          vi.spyOn(document, "visibilityState", "get").mockReturnValue(
            "hidden",
          );
          fireEvent(document, new Event("visibilitychange"));
        }
        expect(fallback).toHaveBeenCalledTimes(3);
        const [remaining, notice] = fallback.mock.calls[2]!;
        expect(remaining).toBe(6000);
        act(() => {
          notice.open();
          notice.dismiss();
        });
      }
    } finally {
      vi.useRealTimers();
    }
    expect(
      screen.queryByRole("region", { name: "Desktop pet notification" }),
    ).toBeNull();
    expect(open).toHaveBeenCalledTimes(
      mode === "dismiss" || mode === "resume" ? 0 : 1,
    );
    expect(
      observed.mock.calls.map(([event]) => [event.type, event.notice.id]),
    ).toEqual([
      ["arrived", "urgent"],
      ["arrived", "first"],
      ["arrived", "second"],
      [
        mode === "dismiss" || mode === "resume" ? "dismissed" : "opened",
        "first",
      ],
    ]);
  },
);

it("selects localized companion overlays in Notifications and keeps a missing preference visible", async () => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  const store = new AppearanceStore(window);
  store.setCompanion("gone:pet");
  const { wrap } = harness({
    initial: "/settings/notifications",
    modules: {
      fixture: {
        overlays: [
          {
            id: "cat",
            component: () => <span>Mounted pet</span>,
            managedCompanion: true,
            label: { en: "Mitten" },
          },
        ],
      },
    },
  });
  render(
    wrap(
      <AppearanceProvider store={store}>
        <NotificationsProvider>
          <NotificationSettings />
          <AppOverlays />
        </NotificationsProvider>
      </AppearanceProvider>,
    ),
  );
  const picker = screen.getByRole("combobox", {
    name: "Foreground presentation",
  });
  expect(picker.textContent).toContain("gone:pet (unavailable)");
  expect(screen.queryByText("Mounted pet")).toBeNull();
  const reset = () =>
    screen.queryByRole("button", {
      name: "Reset desktop pet position",
    }) as HTMLButtonElement | null;
  expect(reset()).toBeNull();
  const user = userEvent.setup();
  await user.click(picker);
  await user.click(
    screen.getByRole("option", { name: "Default (desktop pet)" }),
  );
  expect(reset()?.disabled).toBe(true);
  act(() => store.setCompanionPosition({ x: 45, y: 75 }));
  expect(reset()?.disabled).toBe(false);
  await user.click(reset()!);
  expect(store.getSnapshot().appearance.companionPosition).toBeNull();
  expect(reset()?.disabled).toBe(true);
  await user.click(picker);
  await user.click(await screen.findByRole("option", { name: "Mitten" }));
  expect(await screen.findByText("Mounted pet")).toBeTruthy();
  expect(store.getSnapshot().appearance.companion).toBe("fixture:cat");
  expect(reset()).toBeNull();
  await user.click(picker);
  await user.click(
    screen.getByRole("option", { name: "Current presentation" }),
  );
  expect(screen.queryByText("Mounted pet")).toBeNull();
  expect(store.getSnapshot().appearance.companion).toBe("current");
  expect(reset()).toBeNull();
});

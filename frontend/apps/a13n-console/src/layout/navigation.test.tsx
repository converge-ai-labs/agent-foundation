import { PuzzlePieceIcon, RobotIcon } from "@phosphor-icons/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  render as renderUI,
  screen,
  within,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { lazy, type ReactNode } from "react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SettingsLayout } from "../features/settings/layout";
import type { LoadedApp } from "../app-plugins/types";
import { Shell } from "./shell";
import { AppearanceProvider } from "./appearance";

function render(ui: ReactNode) {
  return renderUI(<AppearanceProvider>{ui}</AppearanceProvider>);
}

vi.mock("../auth/context", () => ({
  useClient: () => ({ workspace: () => ({ GET: vi.fn() }) }),
  useAuth: () => ({
    data: { user: { value: { name: "Alex", email: "alex@example.com" } } },
    logout: vi.fn(),
  }),
}));
const access = vi.hoisted(() => ({
  organizationAdmin: false,
  denied: "",
  apps: [] as LoadedApp[],
  language: "en",
  resolvedLanguage: "en" as string | undefined,
  translations: {} as Record<string, string>,
}));
vi.mock("../app-plugins/registry", () => ({
  useAppPlugins: () => ({ apps: access.apps }),
}));
vi.mock("./workspace", () => {
  const useAccess = () => ({
    basePath: "/workspace/ws_design",
    workspace: { id: "ws_design", name: "Design" },
    organization: { key: "acme", name: "Organization" },
    workspaces: [{ id: "ws_design", name: "Design" }],
    organizationCan: () => access.organizationAdmin,
    can: (permission: string) => permission !== access.denied,
  });
  return { useWorkspace: useAccess, useOptionalAccess: useAccess, useAccess };
});
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string) => access.translations[key] ?? key,
    i18n: {
      resolvedLanguage: access.resolvedLanguage,
      language: access.language,
    },
  }),
}));
beforeEach(() =>
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  ),
);
beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  localStorage.removeItem("a13n-console-theme");
});
afterEach(() => {
  cleanup();
  localStorage.removeItem("a13n-console-theme");
  document.documentElement.classList.remove("dark");
  access.organizationAdmin = false;
  access.denied = "";
  access.apps = [];
  access.language = "en";
  access.resolvedLanguage = "en";
  access.translations = {};
  localStorage.removeItem("a13n-console-sidebar");
  vi.unstubAllGlobals();
});

it("changes appearance in place and opens settings without losing navigation", async () => {
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/workspace/ws_design/agents"]}>
        <Routes>
          <Route path="/workspace/:workspaceId" element={<Shell />}>
            <Route path="agents" element={<h1>Agent directory</h1>} />
            <Route
              path="api-keys"
              element={
                <>
                  <h1>Workspace keys</h1>
                  <input aria-label="Key name" />
                </>
              }
            />
            <Route
              path="settings/:section?"
              element={
                <SettingsLayout
                  scope="workspace"
                  content={{
                    general: <p>Workspace general</p>,
                    members: <p>Workspace members</p>,
                  }}
                />
              }
            />
          </Route>
          <Route
            path="/settings/:section?"
            element={
              <SettingsLayout
                scope="personal"
                content={{
                  profile: <p>Personal profile</p>,
                  language: <p>Display language choice</p>,
                }}
              />
            }
          />
          <Route path="/" element={<Shell />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(
    screen.getByRole("complementary", { name: "Main navigation" }),
  ).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Settings" })).toBeNull();
  const main = screen.getByRole("main");
  expect(main.id).toBe("main-content");
  main.focus();
  expect(document.activeElement).toBe(main);
  await user.click(screen.getByRole("link", { name: "API keys" }));
  expect(screen.getByRole("heading", { name: "Workspace keys" })).toBeTruthy();
  expect(
    screen.getByRole("complementary", { name: "Main navigation" }),
  ).toBeTruthy();
  await user.type(
    screen.getByRole("textbox", { name: "Key name" }),
    "Draft key",
  );
  await user.click(screen.getByRole("button", { name: /Alex$/ }));
  await user.click(await screen.findByRole("menuitemradio", { name: "Dark" }));
  expect(document.documentElement.classList.contains("dark")).toBe(true);
  expect(localStorage.getItem("a13n-console-theme")).toBe("dark");
  expect(
    screen
      .getByRole("menuitemradio", { name: "Dark" })
      .getAttribute("aria-checked"),
  ).toBe("true");
  expect(
    (screen.getByRole("textbox", { name: "Key name" }) as HTMLInputElement)
      .value,
  ).toBe("Draft key");
  await user.keyboard("{ArrowDown}{Enter}");
  expect(
    screen
      .getByRole("menuitemradio", { name: "Follow system" })
      .getAttribute("aria-checked"),
  ).toBe("true");
  expect(localStorage.getItem("a13n-console-theme")).toBe("system");
  expect(document.documentElement.classList.contains("dark")).toBe(false);
  expect(screen.getByRole("heading", { name: "Workspace keys" })).toBeTruthy();
  expect(screen.queryByRole("menuitem", { name: "Profile" })).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Preferences" })).toBeNull();
  await user.click(await screen.findByRole("menuitem", { name: "Settings" }));
  expect(screen.getByText("Workspace general")).toBeTruthy();
  expect(
    screen.queryByRole("complementary", { name: "Main navigation" }),
  ).toBeNull();
  expect(
    screen.getByRole("navigation", { name: "Settings navigation" }),
  ).toBeTruthy();
  expect(screen.getAllByRole("complementary")).toHaveLength(1);
  await user.click(
    within(
      screen.getByRole("navigation", { name: "Settings navigation" }),
    ).getByRole("link", { name: "Members" }),
  );
  expect(screen.getByText("Workspace members")).toBeTruthy();
  expect(screen.queryByText("Workspace general")).toBeNull();
  await user.click(screen.getByRole("link", { name: "Back to workspace" }));
  expect(
    screen.getByRole("complementary", { name: "Main navigation" }),
  ).toBeTruthy();
  expect(
    screen.queryByRole("navigation", { name: "Settings navigation" }),
  ).toBeNull();
});

it("keeps resource categories in sidebar links and restores the selected category from its URL", async () => {
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/workspace/ws_design/models"]}>
        <Routes>
          <Route path="/workspace/:workspaceId" element={<Shell />}>
            <Route path="models" element={<p>Model directory</p>} />
            <Route path="memory-spaces" element={<p>Space directory</p>} />
            <Route path="memories" element={<p>Memory directory</p>} />
            <Route path="environments" element={<p>Template directory</p>} />
            <Route path="monitoring" element={<p>Environment metrics</p>} />
            <Route
              path="environments/instances"
              element={<p>Instance directory</p>}
            />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(screen.queryByRole("link", { name: "Providers" })).toBeNull();
  await user.click(screen.getByRole("link", { name: "Models" }));
  expect(screen.getByText("Model directory")).toBeTruthy();
  await user.click(screen.getByRole("link", { name: "Memories" }));
  expect(screen.getByText("Memory directory")).toBeTruthy();
  await user.click(screen.getByRole("link", { name: "Collections" }));
  expect(screen.getByText("Memory directory")).toBeTruthy();
  // The group stays open, with its selected child highlighted.
  expect(screen.getByRole("link", { name: "Spaces" })).toBeTruthy();
  expect(
    screen
      .getByRole("link", { name: "Collections" })
      .getAttribute("aria-current"),
  ).toBe("page");
  await user.click(screen.getByRole("link", { name: "Environments" }));
  await user.click(screen.getByRole("link", { name: "Instances" }));
  expect(screen.getByText("Instance directory")).toBeTruthy();
  expect(
    screen
      .getByRole("link", { name: "Instances" })
      .getAttribute("aria-current"),
  ).toBe("page");
  await user.click(screen.getByRole("link", { name: "Metrics" }));
  expect(screen.getByText("Environment metrics")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Templates" })).toBeTruthy();
  expect(
    screen.getByRole("link", { name: "Metrics" }).getAttribute("aria-current"),
  ).toBe("page");
  expect(screen.queryByRole("tablist")).toBeNull();
});

it("lists workspaces in the switcher and marks the current one", async () => {
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/workspace/ws_design/agents"]}>
        <Routes>
          <Route path="/workspace/:workspaceId/*" element={<Shell />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole("button", { name: "Workspace menu" }));
  expect(
    screen.queryByRole("menuitem", { name: "Workspace settings" }),
  ).toBeNull();
  expect(
    (await screen.findByRole("menuitem", { name: "Design" })).getAttribute(
      "aria-current",
    ),
  ).toBe("true");
  expect(
    screen.queryByRole("menuitem", { name: "Create workspace" }),
  ).toBeNull();
});

it("searches the settings navigation without changing the selected page", async () => {
  access.organizationAdmin = true;
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={["/workspace/ws_design/settings/general"]}>
      <Routes>
        <Route
          path="/workspace/:workspaceId/settings/:section?"
          element={
            <SettingsLayout
              scope="workspace"
              content={{ general: <p>Workspace general</p> }}
            />
          }
        />
      </Routes>
    </MemoryRouter>,
  );
  const navigation = within(
    screen.getByRole("navigation", { name: "Settings navigation" }),
  );
  expect(navigation.getByRole("link", { name: "Providers" })).toBeTruthy();
  await user.type(
    screen.getByRole("searchbox", { name: "Search settings" }),
    "password",
  );
  expect(screen.getByText("No matching settings")).toBeTruthy();
  expect(screen.getByText("Workspace general")).toBeTruthy();
  await user.clear(screen.getByRole("searchbox", { name: "Search settings" }));
  await user.type(
    screen.getByRole("searchbox", { name: "Search settings" }),
    "members",
  );
  expect(navigation.getAllByRole("link")).toHaveLength(2);
});

it("collapses the settings navigation after selecting a section", async () => {
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={["/settings/profile"]}>
      <Routes>
        <Route
          path="/settings/:section?"
          element={
            <SettingsLayout
              scope="personal"
              content={{
                profile: <p>Profile form</p>,
                security: <p>Security form</p>,
              }}
            />
          }
        />
      </Routes>
    </MemoryRouter>,
  );
  const toggle = screen.getByRole("button", { name: "Settings" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  await user.click(toggle);
  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  await user.click(screen.getByRole("link", { name: "Security" }));
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  expect(screen.getByText("Security form")).toBeTruthy();
});

it("groups permitted App pages, opens deep links and restores rail focus", async () => {
  const user = userEvent.setup();
  access.apps = [
    {
      app: {
        app_id: "sample",
        name: "Sample",
        distribution: "sample",
        enabled: true,
        factory_keys: [],
        provider_types: [],
        frontend: null,
        version: "1",
      },
      contribution: {
        bridge: 1,
        navigation: { label: { en: "My App" }, icon: "robot" },
        pages: [
          { id: "one", label: "First", component: () => null },
          {
            id: "two",
            label: "Second",
            component: () => null,
            permission: "admin",
          },
        ],
      },
    },
  ];
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter
        initialEntries={["/workspace/ws_design/apps/sample/two/detail"]}
      >
        <Routes>
          <Route path="/workspace/:workspaceId" element={<Shell />}>
            <Route path="*" element={<div>Page</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const group = screen.getByRole("button", { name: "My App" });
  expect(group.getAttribute("aria-expanded")).toBe("true");
  expect(
    screen.getByRole("link", { name: "Second" }).getAttribute("href"),
  ).toBe("/workspace/ws_design/apps/sample/two");
  await user.click(group);
  expect(screen.queryByRole("link", { name: "Second" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Collapse navigation" }));
  const rail = screen.getByRole("button", { name: "My App" });
  await user.click(rail);
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "My App" }),
  );
  expect(screen.getByRole("link", { name: "First" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Second" })).toBeTruthy();
});

it("renders a direct App link when permissions leave one page", () => {
  access.denied = "admin";
  access.apps = [
    {
      app: {
        app_id: "sample",
        name: "Sample",
        distribution: "sample",
        enabled: true,
        factory_keys: [],
        provider_types: [],
        frontend: null,
        version: "1",
      },
      contribution: {
        bridge: 1,
        pages: [
          { id: "one", label: "First", component: () => null },
          {
            id: "two",
            label: "Second",
            component: () => null,
            permission: "admin",
          },
        ],
      },
    },
  ];
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/workspace/ws_design/agents"]}>
        <Routes>
          <Route path="/workspace/:workspaceId" element={<Shell />}>
            <Route path="*" element={<div>Page</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(screen.getByRole("link", { name: "First" }).getAttribute("href")).toBe(
    "/workspace/ws_design/apps/sample/one",
  );
  expect(screen.queryByRole("button", { name: "Sample" })).toBeNull();
  expect(screen.queryByText("Second")).toBeNull();
});

it("opens a multi-page App in the mobile drawer and closes it after selection", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("1024"),
    media: query,
    onchange: null,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
    dispatchEvent: () => true,
  }));
  access.apps = [
    {
      app: {
        app_id: "sample",
        name: "Sample",
        distribution: "sample",
        enabled: true,
        factory_keys: [],
        provider_types: [],
        frontend: null,
        version: "1",
      },
      contribution: {
        bridge: 1,
        pages: [
          { id: "one", label: "First", component: () => null },
          { id: "two", label: "Second", component: () => null },
        ],
      },
    },
  ];
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={["/workspace/ws_design/agents"]}>
        <Routes>
          <Route path="/workspace/:workspaceId" element={<Shell />}>
            <Route path="*" element={<div>Page</div>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const main = screen.getByRole("main");
  expect(main.id).toBe("main-content");
  expect(
    main.contains(screen.getByRole("button", { name: "Open navigation" })),
  ).toBe(false);
  await user.click(screen.getByRole("button", { name: "Open navigation" }));
  await user.click(screen.getByRole("button", { name: "Sample" }));
  await user.click(screen.getByRole("link", { name: "Second" }));
  await waitFor(() =>
    expect(screen.queryByRole("link", { name: "Second" })).toBeNull(),
  );
});

it("reopens the active App when navigating back to a deep link", async () => {
  function History() {
    const navigate = useNavigate();
    return (
      <>
        <button onClick={() => navigate("/workspace/ws_design/agents")}>
          Away
        </button>
        <button onClick={() => navigate(-1)}>Back</button>
      </>
    );
  }
  access.apps = [
    {
      app: {
        app_id: "sample",
        name: "Sample",
        distribution: "sample",
        enabled: true,
        factory_keys: [],
        provider_types: [],
        frontend: null,
        version: "1",
      },
      contribution: {
        bridge: 1,
        pages: [
          { id: "one", label: "First", component: () => null },
          { id: "two", label: "Second", component: () => null },
        ],
      },
    },
  ];
  const user = userEvent.setup();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter
        initialEntries={["/workspace/ws_design/apps/sample/two/detail"]}
      >
        <Routes>
          <Route path="/workspace/:workspaceId" element={<Shell />}>
            <Route path="*" element={<History />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole("button", { name: "Sample" }));
  expect(
    screen
      .getByRole("button", { name: "Sample" })
      .getAttribute("aria-expanded"),
  ).toBe("false");
  await user.click(screen.getByRole("button", { name: "Away" }));
  await user.click(screen.getByRole("button", { name: "Back" }));
  expect(
    screen
      .getByRole("button", { name: "Sample" })
      .getAttribute("aria-expanded"),
  ).toBe("true");
  expect(screen.getByRole("link", { name: "Second" })).toBeTruthy();
});

function sampleApp(
  contribution: NonNullable<LoadedApp["contribution"]>,
): LoadedApp {
  return {
    app: {
      app_id: "sample",
      name: "Sample",
      distribution: "sample",
      enabled: true,
      factory_keys: [],
      provider_types: [],
      frontend: null,
      version: "1",
    },
    contribution,
  };
}

it("uses the resolved App locale before falling back to the configured language", () => {
  access.resolvedLanguage = "en";
  access.language = "zh-CN";
  access.apps = [
    sampleApp({
      bridge: 1,
      navigation: { label: { en: "Reports", "zh-CN": "报告" } },
      pages: [
        {
          id: "one",
          label: { en: "Overview", "zh-CN": "概览" },
          component: () => null,
        },
        { id: "two", label: "Details", component: () => null },
      ],
    }),
  ];
  const client = new QueryClient();
  const content = () => (
    <AppearanceProvider>
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/workspace/ws_design/apps/sample/one"]}>
          <Routes>
            <Route path="/workspace/:workspaceId" element={<Shell />}>
              <Route path="*" element={<p>App content</p>} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </AppearanceProvider>
  );
  const { rerender } = renderUI(content());
  expect(screen.getByRole("button", { name: "Reports" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Overview" })).toBeTruthy();
  expect(document.title).toBe("Overview");

  access.resolvedLanguage = undefined;
  rerender(content());
  expect(screen.getByRole("button", { name: "报告" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "概览" })).toBeTruthy();
  expect(document.title).toBe("概览");
});

it("shows a page skeleton while a deep App route suspends", () => {
  const Pending = lazy(() => new Promise(() => {}));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter
        initialEntries={[
          "/workspace/ws_design/apps/sample/one/sessions/history",
        ]}
      >
        <Routes>
          <Route path="/workspace/:workspaceId" element={<Shell />}>
            <Route path="apps/:appId/:pageId/*" element={<Pending />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(
    within(screen.getByRole("main"))
      .getByRole("status")
      .getAttribute("data-variant"),
  ).toBe("page");
});

it("uses explicit and default App settings icons without translating contributed text in the host catalog", async () => {
  access.resolvedLanguage = "zh-CN";
  access.translations = {
    General: "常规",
    "App heading": "Wrong host heading",
    "App description": "Wrong host description",
  };
  const key = "app.sample.reporting";
  access.apps = [
    sampleApp({
      bridge: 1,
      navigation: { icon: "robot" },
      settings: [
        {
          scope: "workspace",
          id: "reporting",
          label: { en: "Reports", "zh-CN": "App heading" },
          description: { en: "Report options", "zh-CN": "App description" },
          component: () => null,
        },
      ],
    }),
  ];
  const fallback = sampleApp({
    bridge: 1,
    settings: [
      {
        scope: "workspace",
        id: "fallback",
        label: "Fallback",
        component: () => null,
      },
    ],
  });
  access.apps.push({
    ...fallback,
    app: { ...fallback.app, app_id: "fallback" },
  });
  const { container } = render(
    <MemoryRouter initialEntries={[`/workspace/ws_design/settings/${key}`]}>
      <Routes>
        <Route
          path="/workspace/:workspaceId/settings/:section"
          element={
            <SettingsLayout
              scope="workspace"
              content={{ [key]: <p>Report content</p> }}
            />
          }
        />
      </Routes>
    </MemoryRouter>,
  );
  const navigation = within(
    screen.getByRole("navigation", { name: "Settings navigation" }),
  );
  expect(navigation.getByRole("link", { name: "常规" })).toBeTruthy();
  const link = navigation.getByRole("link", {
    name: "App heading",
    current: "page",
  });
  const references = renderUI(
    <>
      <RobotIcon size={14} />
      <PuzzlePieceIcon size={14} />
    </>,
  );
  const [robot, puzzle] = references.container.querySelectorAll("svg");
  expect(link.querySelector("svg")).toEqual(robot);
  expect(
    navigation.getByRole("link", { name: "Fallback" }).querySelector("svg"),
  ).toEqual(puzzle);
  expect(
    screen.getByRole("heading", { level: 1, name: "App heading" }),
  ).toBeTruthy();
  expect(
    container.querySelector('button[aria-controls="settings-outline"] + span')
      ?.textContent,
  ).toBe("App heading");
  expect(screen.getByText("App description")).toBeTruthy();
  await userEvent
    .setup()
    .type(
      screen.getByRole("searchbox", { name: "Search settings" }),
      "app heading",
    );
  expect(navigation.getAllByRole("link")).toEqual([link]);
});

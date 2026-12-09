// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useNavigate } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { a13nLogoUrl } from "a13n-ui";
import { AppearanceProvider } from "../appearance/react";
import { appearanceStore } from "../appearance/store";
import { AppearanceSettings } from "../configuration/appearance";
import { readSkinDiagramTheme } from "../conversations/markdown-block";
import { TransportContext } from "../transport/context";
import type { Schema, Transport } from "../transport/client";
import { AppPluginsProvider, useAppRegistry } from "./registry";
import { BUILTIN_THEMES, resolveTheme } from "a13n-ui/themes";
import { AppSkinProvider, availableSkins, useAppSkin } from "./skins";
import { AppSurfaceFields } from "./surface-fields";

function makeInventory(
  overrides: Partial<Schema<"AppInventory">> = {},
): Schema<"AppInventory"> {
  return {
    apps: [
      {
        app_id: "skins",
        name: "Skins Pack",
        version: "1.0.0",
        enabled: true,
        harness_plugin: true,
        origin: "app-plugins/skins/app.toml",
        source: "local",
        surfaces: [],
        native_attachments: 0,
        backend: "absent",
        entry_url: null,
        styles: [],
        themes: [
          {
            id: "mocha",
            label: "Catppuccin Mocha",
            description: "Warm dark pastel palette",
            appearance: "dark",
            stylesheet_url: "/api/app-plugins/skins/assets/1.0.0/mocha.css",
            preview: ["#1e1e2e", "#cba6f7"],
            title: "Mocha Workbench",
            logo_url: "/api/app-plugins/skins/assets/1.0.0/logo.svg",
            favicon_url: "/api/app-plugins/skins/assets/1.0.0/favicon.svg",
          },
          {
            id: "latte",
            label: "Catppuccin Latte",
            description: null,
            appearance: "light",
            stylesheet_url: "/api/app-plugins/skins/assets/1.0.0/latte.css",
            preview: ["#eff1f5", "#8839ef"],
            title: null,
            logo_url: null,
            favicon_url: null,
          },
        ],
        bridge: 1,
        model_profile: null,
      },
    ],
    surfaces: {
      home: "core",
      notification_presenter: "core",
      notification_urgent: "core",
      theme: "core",
    },
    diagnostics: [],
    ...overrides,
  };
}

function makeTransport(inventory: Schema<"AppInventory">): Transport {
  return {
    key: "secret",
    signal: new AbortController().signal,
    client: {
      GET: vi.fn(async (path: string) => {
        if (path === "/api/app-plugins/") return { data: inventory };
        return { data: {} };
      }),
    },
    appFetch: vi.fn(),
    socketUrl: (path: string) => `ws://localhost${path}`,
  } as unknown as Transport;
}

let favicon: HTMLLinkElement;

beforeEach(() => {
  localStorage.clear();
  appearanceStore().reset();
  appearanceStore().setLoadedStylesheet(null);
  appearanceStore().setExternalContext({
    themes: BUILTIN_THEMES,
    defaultRef: null,
    bypassActive: false,
  });
  favicon = document.createElement("link");
  favicon.id = "a13n-favicon";
  favicon.rel = "icon";
  favicon.href = a13nLogoUrl;
  document.head.append(favicon);
});

afterEach(() => {
  cleanup();
  for (const link of document.head.querySelectorAll("link[data-a13n-skin]")) {
    link.remove();
  }
  favicon.remove();
  delete document.documentElement.dataset.skin;
  appearanceStore().setLoadedStylesheet(null);
  appearanceStore().setExternalContext({
    themes: BUILTIN_THEMES,
    defaultRef: null,
    bypassActive: false,
  });
  appearanceStore().reset();
  localStorage.clear();
  vi.restoreAllMocks();
});

it("resolves theme precedence across URL bypass, local choice, system pairing, and server default", () => {
  const skins = availableSkins(makeInventory());
  expect(skins).toHaveLength(BUILTIN_THEMES.length + 2);
  expect(skins.some((skin) => skin.ref === "core:dracula")).toBe(true);
  expect(
    resolveTheme({
      selection: "default",
      defaultRef: "core:dracula",
      systemPrefersDark: false,
      themes: skins,
    }).entry.ref,
  ).toBe("core:dracula");
  expect(
    resolveTheme({
      selection: "default",
      defaultRef: "skins:mocha",
      systemPrefersDark: false,
      themes: skins,
    }).entry.ref,
  ).toBe("skins:mocha");
  expect(
    resolveTheme({
      selection: "core:light",
      defaultRef: "skins:mocha",
      systemPrefersDark: true,
      themes: skins,
    }),
  ).toMatchObject({ dark: false, skinAttr: null });
  expect(
    resolveTheme({
      selection: "skins:latte",
      defaultRef: "skins:mocha",
      systemPrefersDark: false,
      themes: skins,
    }).entry.ref,
  ).toBe("skins:latte");
  expect(
    resolveTheme({
      selection: "skins:latte",
      defaultRef: "skins:mocha",
      systemPrefersDark: false,
      themes: skins,
      bypassActive: true,
    }),
  ).toMatchObject({ skinAttr: null, bypassActive: true });
  expect(
    resolveTheme({
      selection: "skins:missing",
      defaultRef: "skins:mocha",
      systemPrefersDark: false,
      themes: skins,
    }).skinAttr,
  ).toBeNull();
});

it("loads pure-skin plugins without JS modules, swaps stylesheets atomically, and restores defaults", async () => {
  const markModuleLoaded = vi.fn();
  const inventory = makeInventory({
    surfaces: {
      home: "core",
      notification_presenter: "core",
      notification_urgent: "core",
      theme: "skins:mocha",
    },
  });
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  function Probe() {
    const { activeSkin } = useAppSkin();
    const { issues } = useAppRegistry();
    return (
      <>
        <div data-testid="active-skin">{activeSkin?.ref ?? "none"}</div>
        <div data-testid="active-title">{activeSkin?.title ?? "default"}</div>
        <div data-testid="issue-count">{issues.length}</div>
      </>
    );
  }

  const { unmount } = render(
    <QueryClientProvider client={queries}>
      <TransportContext.Provider value={makeTransport(inventory)}>
        <AppearanceProvider>
          <MemoryRouter initialEntries={["/settings/preferences"]}>
            <AppPluginsProvider markModuleLoaded={markModuleLoaded}>
              <AppSkinProvider>
                <Probe />
                <AppearanceSettings />
              </AppSkinProvider>
            </AppPluginsProvider>
          </MemoryRouter>
        </AppearanceProvider>
      </TransportContext.Provider>
    </QueryClientProvider>,
  );

  await waitFor(() => {
    const link = document.head.querySelector<HTMLLinkElement>(
      'link[data-a13n-skin="skins:mocha"]',
    );
    expect(link).not.toBeNull();
  });
  expect(markModuleLoaded).not.toHaveBeenCalled();

  const mochaLink = document.head.querySelector<HTMLLinkElement>(
    'link[data-a13n-skin="skins:mocha"]',
  )!;
  act(() => {
    mochaLink.dispatchEvent(new Event("load"));
  });

  await waitFor(() => {
    expect(screen.getByTestId("active-skin").textContent).toBe("skins:mocha");
  });
  expect(document.documentElement.dataset.skin).toBe("skins:mocha");
  expect(document.documentElement.classList.contains("dark")).toBe(true);
  expect(screen.getByTestId("active-title").textContent).toBe(
    "Mocha Workbench",
  );
  expect(favicon.getAttribute("href")).toBe(
    "/api/app-plugins/skins/assets/1.0.0/favicon.svg",
  );
  // Single unified Theme picker (no separate Color theme lock message).
  expect(screen.queryByText("Locked to Dark by the active skin.")).toBeNull();

  // Switching to latte keeps mocha mounted until latte finishes loading (atomic swap).
  act(() => {
    appearanceStore().setTheme("skins:latte");
  });
  await waitFor(() => {
    expect(
      document.head.querySelector('link[data-a13n-skin="skins:latte"]'),
    ).not.toBeNull();
  });
  expect(
    document.head.querySelector('link[data-a13n-skin="skins:mocha"]'),
  ).not.toBeNull();

  const latteLink = document.head.querySelector<HTMLLinkElement>(
    'link[data-a13n-skin="skins:latte"]',
  )!;
  act(() => {
    latteLink.dispatchEvent(new Event("load"));
  });

  await waitFor(() => {
    expect(screen.getByTestId("active-skin").textContent).toBe("skins:latte");
  });
  expect(
    document.head.querySelector('link[data-a13n-skin="skins:mocha"]'),
  ).toBeNull();
  expect(document.documentElement.classList.contains("dark")).toBe(false);
  expect(favicon.getAttribute("href")).toBe(a13nLogoUrl);

  // Follow system reveals Light theme and Dark theme pairing selectors.
  act(() => {
    appearanceStore().setTheme("system");
  });
  expect(
    await screen.findByRole("combobox", { name: "Light theme" }),
  ).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "Dark theme" })).toBeTruthy();

  // Switching to built-in Dracula activates synchronously without injecting a plugin <link>.
  act(() => {
    appearanceStore().setTheme("core:dracula");
  });
  await waitFor(() => {
    expect(screen.getByTestId("active-skin").textContent).toBe("core:dracula");
  });
  expect(document.head.querySelector("link[data-a13n-skin]")).toBeNull();
  expect(document.documentElement.dataset.skin).toBe("core:dracula");
  expect(document.documentElement.classList.contains("dark")).toBe(true);

  // Unmounting while a plugin theme is active clears plugin link and skin cleanly.
  act(() => {
    appearanceStore().setTheme("skins:latte");
  });
  unmount();
  expect(document.head.querySelector("link[data-a13n-skin]")).toBeNull();
  expect(document.documentElement.dataset.skin).toBeUndefined();
});

it("falls back to Built-in and reports a theme issue when a skin stylesheet fails to load", async () => {
  const inventory = makeInventory({
    surfaces: {
      home: "core",
      notification_presenter: "core",
      notification_urgent: "core",
      theme: "skins:mocha",
    },
  });
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  function Probe() {
    const { activeSkin } = useAppSkin();
    const { issues } = useAppRegistry();
    return (
      <>
        <div data-testid="active-skin">{activeSkin?.ref ?? "none"}</div>
        <div data-testid="issues">
          {issues.map((item) => `${item.appId}:${item.slot}`).join(",")}
        </div>
      </>
    );
  }

  render(
    <QueryClientProvider client={queries}>
      <TransportContext.Provider value={makeTransport(inventory)}>
        <AppearanceProvider>
          <MemoryRouter>
            <AppPluginsProvider markModuleLoaded={vi.fn()}>
              <AppSkinProvider>
                <Probe />
              </AppSkinProvider>
            </AppPluginsProvider>
          </MemoryRouter>
        </AppearanceProvider>
      </TransportContext.Provider>
    </QueryClientProvider>,
  );

  const link = await waitFor(() => {
    const el = document.head.querySelector<HTMLLinkElement>(
      'link[data-a13n-skin="skins:mocha"]',
    );
    expect(el).not.toBeNull();
    return el!;
  });
  act(() => {
    link.dispatchEvent(new Event("error"));
  });

  await waitFor(() => {
    expect(screen.getByTestId("issues").textContent).toBe("skins:theme");
  });
  expect(screen.getByTestId("active-skin").textContent).toBe("none");
  expect(document.documentElement.dataset.skin).toBeUndefined();
});

it("renders Default theme in AppSurfaceFields and updates YAML live", async () => {
  const inventory = makeInventory();
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onChange = vi.fn();

  render(
    <QueryClientProvider client={queries}>
      <TransportContext.Provider value={makeTransport(inventory)}>
        <AppPluginsProvider markModuleLoaded={vi.fn()}>
          <AppSurfaceFields
            source={'schema_version: "1"\n'}
            onChange={onChange}
          />
        </AppPluginsProvider>
      </TransportContext.Provider>
    </QueryClientProvider>,
  );

  const user = userEvent.setup();
  const select = await screen.findByRole("combobox", {
    name: "Default theme",
  });
  await waitFor(() => {
    expect(
      screen.getAllByText("Currently active: Built-in").length,
    ).toBeGreaterThan(0);
  });
  await user.click(select);
  const option = await screen.findByRole("option", {
    name: "Catppuccin Mocha (Skins Pack)",
  });
  await user.click(option);
  expect(onChange).toHaveBeenCalledWith(
    expect.stringContaining("theme: skins:mocha"),
  );
});

it("latches ?skin=core across in-app navigation, clears SVG favicon type for .ico, and omits undefined Mermaid colors", async () => {
  const inventory = makeInventory({
    apps: [
      {
        ...makeInventory().apps[0]!,
        themes: [
          {
            ...makeInventory().apps[0]!.themes![0]!,
            favicon_url: "/api/app-plugins/skins/assets/1.0.0/favicon.ico",
          },
        ],
      },
    ],
    surfaces: {
      home: "core",
      notification_presenter: "core",
      notification_urgent: "core",
      theme: "skins:mocha",
    },
  });
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  function NavProbe() {
    const navigate = useNavigate();
    const { activeSkin, bypassActive, clearBypass } = useAppSkin();
    return (
      <>
        <div data-testid="skin">{activeSkin?.ref ?? "none"}</div>
        <div data-testid="bypass">{String(bypassActive)}</div>
        <button type="button" onClick={() => void navigate("/settings")}>
          Go Settings
        </button>
        <button type="button" onClick={clearBypass}>
          Clear Bypass
        </button>
      </>
    );
  }

  const user = userEvent.setup();
  const { unmount } = render(
    <QueryClientProvider client={queries}>
      <TransportContext.Provider value={makeTransport(inventory)}>
        <AppearanceProvider>
          <MemoryRouter initialEntries={["/?skin=core"]}>
            <AppPluginsProvider markModuleLoaded={vi.fn()}>
              <AppSkinProvider>
                <NavProbe />
              </AppSkinProvider>
            </AppPluginsProvider>
          </MemoryRouter>
        </AppearanceProvider>
      </TransportContext.Provider>
    </QueryClientProvider>,
  );

  expect(screen.getByTestId("bypass").textContent).toBe("true");
  expect(screen.getByTestId("skin").textContent).toBe("none");

  // Navigating to /settings without ?skin=core keeps bypass latched.
  await user.click(screen.getByRole("button", { name: "Go Settings" }));
  expect(screen.getByTestId("bypass").textContent).toBe("true");
  expect(document.head.querySelector("link[data-a13n-skin]")).toBeNull();

  // Clearing bypass activates the skin and removes type="image/svg+xml" for .ico favicon.
  await user.click(screen.getByRole("button", { name: "Clear Bypass" }));
  const link = await waitFor(() => {
    const el = document.head.querySelector<HTMLLinkElement>(
      'link[data-a13n-skin="skins:mocha"]',
    );
    expect(el).not.toBeNull();
    return el!;
  });
  act(() => {
    link.dispatchEvent(new Event("load"));
  });
  await waitFor(() => {
    expect(screen.getByTestId("skin").textContent).toBe("skins:mocha");
  });
  expect(favicon.getAttribute("href")).toBe(
    "/api/app-plugins/skins/assets/1.0.0/favicon.ico",
  );
  expect(favicon.getAttribute("type")).toBeNull();

  // Mermaid theme reader omits unresolved/empty values and resolves concrete colors only.
  document.documentElement.style.setProperty("--background", "#1e1e2e");
  document.documentElement.style.setProperty("--border", "oklch(0.5 0.1 200)");
  const diagramTheme = readSkinDiagramTheme();
  expect(diagramTheme?.background).toBe("#1e1e2e");
  expect("primaryBorderColor" in (diagramTheme ?? {})).toBe(false);
  document.documentElement.style.removeProperty("--background");
  document.documentElement.style.removeProperty("--border");

  document.title = "Preferences - Mocha Workbench";
  unmount();
  expect(document.title).toBe("Harness UI");
  expect(favicon.getAttribute("type")).toBe("image/svg+xml");
});

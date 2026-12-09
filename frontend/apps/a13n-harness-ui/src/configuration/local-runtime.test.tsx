// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import { createTransport, type Schema } from "../transport/client";
import { SourceDocument } from "./sources";
import { DraftContext } from "./drafts";
import { EnvdRuntime, RuntimePage } from "./envd";
import { i18n } from "../i18n";

vi.mock("./editor", () => ({ SourceEditor: () => null }));
let queries: QueryClient;
let requests: string[];
let ready: boolean;
let sandboxReady: boolean;
let running: number;
let runtimeInstances: Schema<"EnvdStatus">["instances"];
const localObservations = ["local-sandbox", "local-full"].map((id) => ({
  id,
  name: "Local envd",
  status: "waiting",
  transport: "stdio",
  roots: [],
}));
let installed: boolean;
let cachedVersions: string[];
let content: string;
let preflight: ((request: Request) => Promise<Response>) | undefined;
const json = (value: unknown) =>
  new Response(JSON.stringify(value), {
    headers: { "Content-Type": "application/json" },
  });
beforeEach(() => {
  queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  requests = [];
  ready = true;
  sandboxReady = true;
  running = 0;
  runtimeInstances = undefined;
  installed = false;
  cachedVersions = [];
  preflight = undefined;
  content =
    '# Keep this comment\nschema_version: "1"\ndefaults: {environment_profile: environment-native}\ntools: {enable_codeact: false}\n';
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      requests.push(`${request.method} ${path}`);
      if (path === "/api/selectors")
        return json({
          agents: [],
          models: [],
          harness_plugins: [],
          environment_run_extensions: [],
          mcp_servers: [],
          environments: [
            {
              profile_id: "environment-review",
              name: "Review workspace",
              release_owned: false,
            },
          ],
        });
      if (path === "/api/envd")
        return json({
          host: "test-host",
          source: "managed",
          required_version: "1.2.3",
          installed,
          cached_versions: cachedVersions,
          phase: "idle",
          downloaded_bytes: 0,
          instances:
            runtimeInstances ??
            (running
              ? [
                  {
                    device_id: "device-test",
                    sandbox: false,
                    computer_use: false,
                    running: true,
                    roots: [],
                  },
                ]
              : []),
          readiness: [],
          computer_use: false,
          running_devices: running,
        });
      if (path === "/api/environment-monitoring")
        return json({ environments: localObservations, omitted: 0 });
      if (path.startsWith("/api/environment-monitoring/"))
        return json({
          environment: localObservations.find(({ id }) =>
            path.endsWith(`/${id}`),
          ),
          history: [],
        });
      if (path === "/api/configuration/sources/config.yaml") {
        if (request.method === "PUT") content = (await request.json()).content;
        return json({
          content,
          content_available: true,
          writable: true,
          source_digest: content,
          resource_kind: "root",
          resource_ids: [],
        });
      }
      if (
        [
          "/api/envd/start",
          "/api/envd/restart",
          "/api/envd/reinstall",
        ].includes(path)
      ) {
        if (preflight) return preflight(request);
        running = ready ? 1 : 0;
        if (ready) {
          installed = true;
          cachedVersions = [...new Set([...cachedVersions, "1.2.3"])];
        }
        return json({
          profile_id: "environment-envd",
          ready,
          code: ready ? "ready" : "offline",
          message: ready ? "Runtime started" : "Download failed",
          instructions: [],
        });
      }
      if (path === "/api/environments/preflight") {
        return json({
          ready: sandboxReady,
          message: sandboxReady ? "Sandbox ready" : "Isolation unavailable",
          instructions: [],
        });
      }
      if (path === "/api/envd/stop") {
        running = 0;
        return new Response(null, { status: 204 });
      }
      throw new Error(`Unexpected ${request.method} ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  void i18n.changeLanguage("en");
  queries.clear();
  vi.unstubAllGlobals();
});
function mount(section: "execution" | "envd" | "runtime" | "runtime-page") {
  render(
    <MemoryRouter>
      <QueryClientProvider client={queries}>
        <TransportContext.Provider
          value={createTransport("test-key", () => undefined)}
        >
          <DraftContext.Provider value={new Map()}>
            {section === "runtime" ? (
              <EnvdRuntime />
            ) : section === "runtime-page" ? (
              <RuntimePage embedded />
            ) : (
              <SourceDocument path="config.yaml" embedded section={section} />
            )}
          </DraftContext.Provider>
        </TransportContext.Provider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}
it("omits the Monitor controls when no local runtime is running", async () => {
  installed = true;
  runtimeInstances = [
    {
      device_id: "stopped",
      sandbox: false,
      computer_use: false,
      running: false,
      roots: [],
    },
  ];
  mount("runtime-page");
  await screen.findByText("Installed - stopped");
  await userEvent.click(screen.getByText("Installation details"));
  expect(await screen.findByText("Not running")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Monitor" })).toBeNull();
});

it("monitors the first running local runtime or a specific running instance", async () => {
  installed = true;
  running = 2;
  runtimeInstances = [
    {
      device_id: "stopped",
      sandbox: false,
      computer_use: false,
      running: false,
      roots: [],
    },
    {
      device_id: "full",
      sandbox: false,
      computer_use: false,
      running: true,
      roots: [],
    },
    {
      device_id: "sandbox",
      sandbox: true,
      computer_use: false,
      running: true,
      roots: [],
    },
  ];
  mount("runtime-page");
  const user = userEvent.setup();
  async function openMonitor(button: HTMLElement, expectedTarget: string) {
    await user.click(button);
    const dialog = await screen.findByRole("dialog", {
      name: "Environment monitor",
    });
    const device = await within(dialog).findByRole("combobox", {
      name: "Device",
    });
    expect(device.textContent).toContain("Local envd");
    expect(device.textContent).toContain(expectedTarget.slice(-6));
    await within(dialog).findByText("Waiting for a sample");
    expect(requests).toContain(
      `GET /api/environment-monitoring/${expectedTarget}`,
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Close environment monitor" }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  }
  const runtime = screen.getByRole("region", { name: "Local runtime" });
  await openMonitor(
    await within(runtime).findByRole("button", { name: "Monitor" }),
    "local-full",
  );
  await user.click(screen.getByText("Installation details"));
  const details = screen.getByText("Installation details").closest("details")!;
  const instanceMonitors = within(details).getAllByRole("button", {
    name: "Monitor",
  });
  expect(instanceMonitors).toHaveLength(2);
  await openMonitor(instanceMonitors[1], "local-sandbox");
  expect(requests.some((item) => item.startsWith("POST"))).toBe(false);
});

it("saves execution defaults through the source owner without preparing envd", async () => {
  mount("execution");
  const runtime = await screen.findByRole("combobox", { name: "Runtime" });
  await waitFor(() => expect(runtime.hasAttribute("disabled")).toBe(false));
  await userEvent.click(runtime);
  await userEvent.click(await screen.findByRole("option", { name: "envd" }));
  expect(
    screen
      .getByRole("link", { name: /Manage local runtime/ })
      .getAttribute("href"),
  ).toBe("/settings/environments?tab=runtime");
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText("Saved", { exact: true });
  expect(content).toContain("environment-envd");
  expect(content).toContain("# Keep this comment");
  expect(content).toContain("enable_codeact: false");
  expect(requests.some((item) => item.startsWith("POST"))).toBe(false);
  expect(screen.queryByText("Installation details")).toBeNull();
});
it("selects a configured profile as the global execution default", async () => {
  mount("execution");
  await userEvent.click(
    await screen.findByRole("combobox", { name: "Runtime" }),
  );
  await userEvent.click(
    await screen.findByRole("option", { name: "Review workspace" }),
  );
  expect(screen.queryByRole("combobox", { name: "Permissions" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText("Saved", { exact: true });
  expect(content).toContain("environment-review");
  expect(requests.some((item) => item.startsWith("POST"))).toBe(false);
});
it("saves Host desktop capability without launching or changing execution defaults", async () => {
  mount("envd");
  const toggle = await screen.findByRole("switch", {
    name: "Desktop capability",
  });
  await waitFor(() => expect(toggle.hasAttribute("disabled")).toBe(false));
  await userEvent.click(toggle);
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText("Saved", { exact: true });
  expect(content).toContain("computer_use: true");
  expect(content).toContain("environment-native");
  expect(requests.some((item) => item.startsWith("POST"))).toBe(false);
});
it("saves collection cadence without starting or restarting a runtime", async () => {
  content +=
    "envd: {executable: /custom/envd, computer_use: true, monitoring_interval_seconds: 20}\n";
  mount("envd");
  const interval = await screen.findByRole("combobox", {
    name: "Metrics collection interval",
  });
  await waitFor(() => expect(interval.hasAttribute("disabled")).toBe(false));
  expect(interval.textContent).toContain("Every 20 seconds");
  await userEvent.click(interval);
  await userEvent.click(
    await screen.findByRole("option", { name: "Every 30 seconds" }),
  );
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  await screen.findByText("Saved", { exact: true });
  expect(content).toContain("monitoring_interval_seconds: 30");
  expect(content).toContain("/custom/envd");
  expect(content).toContain("computer_use: true");
  expect(requests.some((item) => item.startsWith("POST"))).toBe(false);
});
it("starts envd only on explicit action and never publishes a default", async () => {
  mount("runtime");
  await screen.findByText("test-host");
  expect(requests.some((item) => item.startsWith("POST"))).toBe(false);
  await userEvent.click(
    screen.getByRole("button", { name: "Install & start" }),
  );
  await screen.findByText("Runtime and Sandbox ready.");
  expect(content).toContain("environment-native");
  expect(requests.filter((item) => item.startsWith("PUT"))).toEqual([]);
  expect(requests.filter((item) => item.startsWith("POST"))).toEqual([
    "POST /api/envd/start",
    "POST /api/environments/preflight",
  ]);
});
it("keeps Full Control running when the automatic Sandbox check fails", async () => {
  sandboxReady = false;
  mount("runtime");
  await userEvent.click(
    await screen.findByRole("button", { name: "Install & start" }),
  );
  await screen.findByText("Runtime ready. Sandbox: Isolation unavailable");
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(
    screen.getByText(
      i18n.t("Runtime ready. Sandbox: {{message}}", {
        message: "Isolation unavailable",
      }),
    ),
  ).toBeTruthy();
  await act(() => i18n.changeLanguage("en"));
  expect(running).toBe(1);
  expect(content).toContain("environment-native");
  expect(requests).not.toContain("POST /api/envd/stop");
  sandboxReady = true;
  await userEvent.click(await screen.findByRole("button", { name: "Check" }));
  await screen.findByText("Runtime and Sandbox ready.");
});
it("updates to the required version when another release is cached", async () => {
  cachedVersions = ["1.2.2"];
  mount("runtime");
  await screen.findByText("Update required");
  expect(screen.queryByRole("button", { name: "Reinstall…" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Update & start" }));
  await screen.findByText("Runtime and Sandbox ready.");
  await screen.findByRole("button", { name: "Reinstall…" });
  expect(cachedVersions).toEqual(["1.2.2", "1.2.3"]);
  expect(requests.filter((item) => item.startsWith("POST"))).toEqual([
    "POST /api/envd/start",
    "POST /api/environments/preflight",
  ]);
  expect(content).toContain("environment-native");
});
it("retains defaults and permits retry after preparation failure", async () => {
  ready = false;
  mount("runtime");
  await userEvent.click(
    await screen.findByRole("button", { name: "Install & start" }),
  );
  await screen.findByText("Download failed");
  expect(content).toContain("environment-native");
  ready = true;
  await userEvent.click(
    screen.getByRole("button", { name: "Install & start" }),
  );
  await screen.findByText("Runtime and Sandbox ready.");
});
it("cancels preparation without publishing configuration", async () => {
  let signal: AbortSignal | undefined;
  preflight = (request) => {
    signal = request.signal;
    return new Promise((_resolve, reject) =>
      signal!.addEventListener("abort", () => reject(signal!.reason), {
        once: true,
      }),
    );
  };
  mount("runtime");
  await userEvent.click(
    await screen.findByRole("button", { name: "Install & start" }),
  );
  await userEvent.click(
    await screen.findByRole("button", { name: "Cancel preparation" }),
  );
  await screen.findByText(/Preparation cancelled/);
  expect(signal?.aborted).toBe(true);
  expect(requests.filter((item) => item.startsWith("PUT"))).toEqual([]);
});
it("requires confirmation before stopping shared runtimes", async () => {
  running = 1;
  mount("runtime");
  await userEvent.click(await screen.findByRole("button", { name: "Stop" }));
  await screen.findByRole("dialog", { name: "Stop all local envd runtimes?" });
  expect(requests).not.toContain("POST /api/envd/stop");
  await userEvent.click(
    screen.getByRole("button", { name: "Stop all runtimes" }),
  );
  await screen.findByText("Runtimes stopped.");
  expect(requests).toContain("POST /api/envd/stop");
});

it.each([
  ["Restart", "Restart envd", "/api/envd/restart"],
  ["Reinstall…", "Reinstall & restart envd", "/api/envd/reinstall"],
])(
  "confirms %s before interrupting Sessions",
  async (trigger, confirm, path) => {
    running = 1;
    installed = true;
    mount("runtime");
    await userEvent.click(await screen.findByRole("button", { name: trigger }));
    await screen.findByRole("dialog");
    expect(requests).not.toContain(`POST ${path}`);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(requests).not.toContain(`POST ${path}`);
    await userEvent.click(screen.getByRole("button", { name: trigger }));
    await userEvent.click(screen.getByRole("button", { name: confirm }));
    await screen.findByText("Runtime and Sandbox ready.");
    expect(requests).toContain(`POST ${path}`);
    expect(content).toContain("environment-native");
  },
);

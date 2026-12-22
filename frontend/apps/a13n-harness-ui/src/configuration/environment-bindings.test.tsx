// @vitest-environment jsdom
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { i18n } from "../i18n";
import { TransportContext } from "../transport/context";
import { createTransport, type Schema } from "../transport/client";
import {
  EnvironmentBindings,
  type EnvironmentBinding,
} from "./environment-bindings";
import { EnvironmentsEditor } from "./environments";
import { ForgetEnvironment } from "./forget-environment";
import { fullControl, readOnly } from "./environment-permissions";

let queries: QueryClient;
let requests: Request[];
let available: boolean;
let discovery: boolean;
let blocked: boolean;
let browserStatus: Schema<"DeviceBrowserStatus">;
const binding: EnvironmentBinding = {
  device_id: "device-build",
  alias: "build",
  working_directory: "/work",
};
function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
beforeEach(() => {
  queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  requests = [];
  available = true;
  discovery = true;
  blocked = false;
  browserStatus = {
    device_id: binding.device_id,
    online: true,
    browser_supported: true,
    phase: "idle",
    policy: "auto",
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request);
      const url = new URL(request.url);
      if (request.method === "DELETE")
        return blocked
          ? json(
              {
                error: {
                  code: "configuration_invalid",
                  message: "Configuration references are invalid.",
                },
              },
              400,
            )
          : json({ action: "deleted" });
      if (url.pathname === "/api/devices")
        return json([
          { id: "device-build", name: "Build machine", transport: "websocket" },
          {
            id: "device-other",
            name: "Second machine",
            transport: "websocket",
          },
        ]);
      if (url.pathname === "/api/devices/device-build/browser")
        return json(browserStatus);
      if (url.pathname === "/api/devices/device-other/browser")
        return json({
          device_id: "device-other",
          online: false,
          browser_supported: false,
          phase: "disconnected",
          reason: "device_offline",
        });
      if (url.pathname === "/api/devices/device-other")
        return json({
          id: "device-other",
          available: false,
          directory_discovery: false,
        });
      if (url.pathname === "/api/devices/device-build")
        return json({
          id: "device-build",
          name: "Build machine",
          transport: "websocket",
          available,
          directory_discovery: discovery,
          default_working_directory: available ? "/work" : null,
        });
      if (url.pathname === "/api/devices/device-build/directories") {
        const path = url.searchParams.get("path")!;
        return json({
          path,
          parent_path: path === "/work" ? "/" : "/work",
          entries:
            path === "/work" ? [{ name: "alpha", path: "/work/alpha" }] : [],
          next_offset: null,
        });
      }
      if (url.pathname === "/api/setup")
        return json({ suggested_project_path: "/local" });
      if (url.pathname === "/api/projects")
        return json([
          {
            project_id: "project-build",
            name: "Build project",
            roots: ["/local"],
            defaults: { environment_bindings: [binding] },
          },
          {
            project_id: "project-browser",
            name: "Browser project",
            roots: [],
            defaults: { browser_bindings: ["device-build"] },
          },
        ]);
      if (url.pathname === "/api/configuration/sources")
        return json({
          sources: [
            {
              relative_path: "projects/build.yaml",
              resource_ids: ["project-build"],
            },
          ],
        });
      throw new Error(`Unexpected request: ${request.method} ${url}`);
    }),
  );
});
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  queries.clear();
  vi.unstubAllGlobals();
});
function mount(component: React.ReactNode) {
  render(
    <MemoryRouter>
      <QueryClientProvider client={queries}>
        <TransportContext value={createTransport("fixture", () => {})}>
          {component}
        </TransportContext>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}
function Fields({
  initial = [],
  localRoots = ["/local"],
  initialDefault,
}: {
  initial?: EnvironmentBinding[];
  localRoots?: string[];
  initialDefault?: string | null;
}) {
  const [bindings, setBindings] = useState(initial);
  const [browsers, setBrowsers] = useState(["host"]);
  const [defaultEnvironment, setDefault] = useState<string | null | undefined>(
    localRoots.length ? "workspace" : initialDefault,
  );
  return (
    <>
      <EnvironmentBindings
        bindings={bindings}
        browserBindings={browsers}
        onBrowsersChange={setBrowsers}
        defaultEnvironment={defaultEnvironment}
        localRoots={localRoots}
        onChange={(next, value) => {
          setBindings(next);
          setDefault(value);
        }}
      />
      <output data-testid="selection">
        {JSON.stringify({ bindings, defaultEnvironment })}
      </output>
    </>
  );
}
async function chooseDevice(alias = "build") {
  const user = userEvent.setup();
  await user.click(
    screen.getByRole("button", { name: "Add remote environment" }),
  );
  await user.click(screen.getByRole("combobox", { name: "Device" }));
  await user.click(
    await screen.findByRole("option", { name: "Build machine" }),
  );
  if (alias) {
    await user.click(screen.getByText("Advanced routing"));
    await user.type(
      screen.getByRole("textbox", { name: "Directory alias" }),
      alias,
    );
  }
  return user;
}
it("shows the Host client prerequisite and prevents enabling the unavailable Device browser", async () => {
  browserStatus = {
    device_id: binding.device_id,
    online: true,
    browser_supported: false,
    phase: "failed",
    reason: "envd_client_upgrade_required",
  };
  mount(<Fields />);
  const row = within(
    await screen.findByRole("region", { name: "Build machine" }),
  );
  const toggle = await row.findByRole<HTMLButtonElement>("switch", {
    name: "Browser control for Build machine",
    description: "Host client update required",
  });
  expect(
    toggle.disabled || toggle.getAttribute("aria-disabled") === "true",
  ).toBe(true);
  expect(toggle.getAttribute("aria-checked")).toBe("false");
  await userEvent
    .setup()
    .click(row.getByRole("button", { name: "Host client update required" }));
  expect(
    await screen.findByText(/Update a13n-envd-client on the Harness Host/),
  ).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Copy browser option" }),
  ).toBeNull();
});

it("copies only the browser option for an existing device and refreshes support on recheck", async () => {
  browserStatus = {
    ...browserStatus,
    browser_supported: false,
    reason: "browser_disabled",
  };
  mount(<Fields />);
  const user = userEvent.setup();
  const help = await screen.findByRole("button", {
    name: "Browser control is off on this Device",
  });
  help.focus();
  await user.keyboard("{Enter}");
  await user.click(
    await screen.findByRole("button", { name: "Copy browser option" }),
  );
  expect(await navigator.clipboard.readText()).toBe("--browser auto");
  expect(screen.queryByText(/a13n-envd connect/)).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Copy remote debugging address" }),
  );
  expect(await navigator.clipboard.readText()).toBe(
    "chrome://inspect/#remote-debugging",
  );
  expect(
    screen.getByRole("link", { name: "Setup guide" }).getAttribute("href"),
  ).toBe("https://a13n.dev/docs/a13n-harness-ui/host-browser#device-browser");
  await user.keyboard("{Escape}");
  browserStatus = { ...browserStatus, browser_supported: true, reason: null };
  const row = within(screen.getByRole("region", { name: "Build machine" }));
  await user.click(row.getByRole("button", { name: "Check connection" }));
  await waitFor(() =>
    expect(
      row.queryByRole("button", {
        name: "Browser control is off on this Device",
      }),
    ).toBeNull(),
  );
  const toggle = row.getByRole("switch");
  await user.click(toggle);
  expect(toggle.getAttribute("aria-checked")).toBe("true");
});

it("blocks HTTP browser control even without a reverse carrier", async () => {
  browserStatus = {
    device_id: binding.device_id,
    online: false,
    browser_supported: false,
    phase: "disconnected",
    reason: "transport_unsupported",
  };
  mount(<Fields />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: /HTTP devices/ }));
  expect(await screen.findByText(/pair over WebSocket/)).toBeTruthy();
  const toggle = screen.getByRole<HTMLButtonElement>("switch", {
    name: "Browser control for Build machine",
  });
  expect(
    toggle.disabled || toggle.getAttribute("aria-disabled") === "true",
  ).toBe(true);
  expect(
    screen.queryByRole("button", { name: "Copy browser option" }),
  ).toBeNull();
});

it("selects an explicit Device directory and preserves it when reopening", async () => {
  mount(<Fields />);
  const user = await chooseDevice();
  await user.click(
    await screen.findByRole("button", { name: "Browse directories" }),
  );
  await user.click(await screen.findByRole("button", { name: "alpha" }));
  await screen.findByText("No subdirectories.");
  expect(
    (
      screen.getByRole("textbox", {
        name: "Working directory",
      }) as HTMLInputElement
    ).value,
  ).toBe("");
  await user.click(screen.getByRole("button", { name: "Choose a directory" }));
  await user.click(screen.getByRole("button", { name: "Add environment" }));
  expect(JSON.parse(screen.getByTestId("selection").textContent!)).toEqual({
    bindings: [
      {
        ...binding,
        working_directory: "/work/alpha",
        permission_ceiling: { operations: fullControl },
      },
    ],
    defaultEnvironment: "workspace",
  });
  await user.click(
    await screen.findByRole("button", {
      name: "Edit Build machine environment",
    }),
  );
  expect(
    (
      screen.getByRole("textbox", {
        name: "Working directory",
      }) as HTMLInputElement
    ).value,
  ).toBe("/work/alpha");
  expect(requests.every((request) => request.method === "GET")).toBe(true);
});
it("retains manual paths offline, retries observations, and respects disabled discovery", async () => {
  available = false;
  mount(<Fields />);
  const user = await chooseDevice();
  await screen.findByText(/Device offline/);
  await user.type(
    screen.getByRole("textbox", { name: "Working directory" }),
    "/known",
  );
  expect(
    screen.queryByRole("button", { name: "Browse directories" }),
  ).toBeNull();
  available = true;
  discovery = false;
  await user.click(screen.getByRole("button", { name: "Retry connection" }));
  await screen.findByText(/Directory browsing is off/);
  expect(
    (
      screen.getByRole("textbox", {
        name: "Working directory",
      }) as HTMLInputElement
    ).value,
  ).toBe("/known");
  await user.click(screen.getByRole("button", { name: "Use Device default" }));
  expect(
    (
      screen.getByRole("textbox", {
        name: "Working directory",
      }) as HTMLInputElement
    ).value,
  ).toBe("/work");
  await user.click(screen.getByRole("button", { name: "Add environment" }));
  expect(
    JSON.parse(screen.getByTestId("selection").textContent!).bindings,
  ).toEqual([{ ...binding, permission_ceiling: { operations: fullControl } }]);
  expect(requests.some((request) => request.url.includes("/directories"))).toBe(
    false,
  );
});
it("defaults to full control and can save and reopen read-only access", async () => {
  mount(<Fields />);
  const user = await chooseDevice();
  const actions = screen.getByRole("combobox", { name: "Allowed actions" });
  expect(actions.textContent).toBe("Full control");
  await user.click(actions);
  await user.click(await screen.findByRole("option", { name: "Read only" }));
  await user.click(
    await screen.findByRole("button", { name: "Use Device default" }),
  );
  await user.click(screen.getByRole("button", { name: "Add environment" }));
  expect(
    JSON.parse(screen.getByTestId("selection").textContent!).bindings,
  ).toEqual([{ ...binding, permission_ceiling: { operations: readOnly } }]);
  await user.click(
    await screen.findByRole("button", {
      name: "Edit Build machine environment",
    }),
  );
  expect(
    screen.getByRole("combobox", { name: "Allowed actions" }).textContent,
  ).toBe("Read only");
  await user.click(screen.getByRole("combobox", { name: "Allowed actions" }));
  await user.click(await screen.findByRole("option", { name: "Full control" }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(
    JSON.parse(screen.getByTestId("selection").textContent!).bindings,
  ).toEqual([{ ...binding, permission_ceiling: { operations: fullControl } }]);
  await user.click(
    await screen.findByRole("button", {
      name: "Edit Build machine environment",
    }),
  );
  expect(
    screen.getByRole("combobox", { name: "Allowed actions" }).textContent,
  ).toBe("Full control");
});
it.each([
  undefined,
  { operations: ["environment.file.read_text"] },
] satisfies EnvironmentBinding["permission_ceiling"][])(
  "keeps custom action ceilings when editing only a path: %j",
  async (ceiling) => {
    const initial: EnvironmentBinding = {
      ...binding,
      permission_ceiling: ceiling,
      expected_boundary: { sandbox: { mode: "disabled" }, egress: "inherit" },
      session: {
        commands: false,
        egress_mode: "controlled",
        egress: { destinations: { mode: "allowlist", hosts: ["example.com"] } },
      },
    };
    mount(<Fields initial={[initial]} />);
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", {
        name: "Edit Build machine environment",
      }),
    );
    expect(
      screen.getByRole("combobox", { name: "Allowed actions" }).textContent,
    ).toBe("Keep existing permissions");
    await user.clear(
      screen.getByRole("textbox", { name: "Working directory" }),
    );
    await user.type(
      screen.getByRole("textbox", { name: "Working directory" }),
      "/other",
    );
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(
      JSON.parse(screen.getByTestId("selection").textContent!).bindings,
    ).toEqual([{ ...initial, working_directory: "/other" }]);
  },
);
it("forgets local configuration through the existing API without any Device connection", async () => {
  mount(
    <ForgetEnvironment
      path="devices/build.yaml"
      name="Build machine"
      resourceId="device-build"
    />,
  );
  const user = userEvent.setup();
  await user.click(
    screen.getByRole("button", { name: "Forget Build machine" }),
  );
  const link = await screen.findByRole("link", { name: "Build project" });
  expect(link.getAttribute("href")).toContain("projects%2Fbuild.yaml");
  expect(await screen.findByText("Browser project")).toBeTruthy();
  blocked = true;
  await user.click(screen.getByRole("button", { name: "Forget" }));
  await screen.findByText("Configuration references are invalid.");
  expect(screen.getByRole("dialog")).toBeTruthy();
  blocked = false;
  await user.click(screen.getByRole("button", { name: "Forget" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(
    requests
      .filter((request) => request.method === "DELETE")
      .map((request) => new URL(request.url).pathname),
  ).toEqual([
    "/api/configuration/sources/devices%2Fbuild.yaml",
    "/api/configuration/sources/devices%2Fbuild.yaml",
  ]);
  expect(
    requests.some((request) =>
      new URL(request.url).pathname.startsWith("/api/devices/"),
    ),
  ).toBe(false);
});

it("adds directories inside an existing environment and applies access changes to the group", async () => {
  const initial: EnvironmentBinding = {
    ...binding,
    permission_ceiling: { operations: [...readOnly].reverse() },
  };
  mount(<Fields initial={[initial]} />);
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", {
      name: "Add directory to Build machine",
    }),
  );
  await user.type(
    screen.getByRole("textbox", { name: "Working directory 2" }),
    "/notes",
  );
  await user.click(screen.getByRole("button", { name: "Save" }));
  const saved = JSON.parse(screen.getByTestId("selection").textContent!);
  expect(saved.bindings).toEqual([
    initial,
    { ...initial, alias: "notes", working_directory: "/notes" },
  ]);
  expect(
    screen.getAllByRole("region", { name: "Build machine environment" }),
  ).toHaveLength(1);
  expect(screen.getByText("Read only · 2 directories")).toBeTruthy();
  await user.click(
    screen.getByRole("button", { name: "Edit Build machine environment" }),
  );
  await user.click(screen.getByRole("combobox", { name: "Allowed actions" }));
  await user.click(await screen.findByRole("option", { name: "Full control" }));
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(
    JSON.parse(screen.getByTestId("selection").textContent!).bindings,
  ).toEqual(
    saved.bindings.map((item: EnvironmentBinding) => ({
      ...item,
      permission_ceiling: { operations: fullControl },
    })),
  );
  await user.click(
    screen.getByRole("button", { name: "Add directory to Build machine" }),
  );
  await user.type(
    screen.getByRole("textbox", { name: "Working directory 3" }),
    "/discarded",
  );
  await user.click(screen.getByText("Cancel", { selector: "button" }));
  expect(screen.queryByText("/discarded")).toBeNull();
  expect(
    JSON.parse(screen.getByTestId("selection").textContent!).bindings,
  ).toHaveLength(2);
});

it.each([
  [undefined, "work"],
  [null, "work"],
  ["thread-files", "thread-files"],
] as const)(
  "sets the first remote default without overriding %s",
  async (initialDefault, expected) => {
    mount(<Fields localRoots={[]} initialDefault={initialDefault} />);
    const user = await chooseDevice("");
    await user.click(
      await screen.findByRole("button", { name: "Use Device default" }),
    );
    await user.click(screen.getByRole("button", { name: "Add environment" }));
    expect(
      JSON.parse(screen.getByTestId("selection").textContent!),
    ).toMatchObject({
      bindings: [{ alias: "work" }],
      defaultEnvironment: expected,
    });
  },
);

it("inherits the same Device Session and boundary when adding a distinct action ceiling", async () => {
  const initial: EnvironmentBinding = {
    ...binding,
    session: { commands: false },
    expected_boundary: { sandbox: { mode: "disabled" }, egress: "inherit" },
    permission_ceiling: { operations: readOnly },
  };
  mount(<Fields initial={[initial]} />);
  const user = await chooseDevice("");
  await user.type(
    screen.getByRole("textbox", { name: "Working directory" }),
    "/notes",
  );
  await user.click(screen.getByRole("button", { name: "Add environment" }));
  const saved = JSON.parse(screen.getByTestId("selection").textContent!);
  expect(saved.bindings).toEqual([
    initial,
    {
      ...initial,
      alias: "notes",
      working_directory: "/notes",
      permission_ceiling: { operations: fullControl },
    },
  ]);
  expect(
    screen.getAllByRole("region", { name: "Build machine environment" }),
  ).toHaveLength(2);
});

it("blocks a Device switch that would discard a restricted card policy", async () => {
  const restricted: EnvironmentBinding = {
    ...binding,
    session: { commands: false, sandbox: { mode: "restricted" } },
    expected_boundary: { sandbox: { mode: "restricted" }, egress: "inherit" },
  };
  const other = { ...binding, alias: "second", device_id: "device-other" };
  mount(<Fields initial={[restricted, other]} />);
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", {
      name: "Edit Build machine environment",
    }),
  );
  await user.click(screen.getByRole("combobox", { name: "Device" }));
  await user.click(
    await screen.findByRole("option", { name: "Second machine" }),
  );
  expect(await screen.findByRole("alert")).toHaveProperty(
    "textContent",
    "This device already uses a different session configuration or expected boundary.",
  );
  expect(screen.getByRole("button", { name: "Save" })).toHaveProperty(
    "disabled",
    true,
  );
  const saved = () =>
    JSON.parse(screen.getByTestId("selection").textContent!).bindings;
  expect(saved()).toEqual([restricted, other]);
  await user.click(screen.getByRole("combobox", { name: "Device" }));
  await user.click(
    await screen.findByRole("option", { name: "Build machine" }),
  );
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(saved()).toEqual([restricted, other]);
});

it("edits a persisted colliding alias but rejects a new alias shadowing its local directory", async () => {
  mount(<Fields initial={[binding]} localRoots={["/home/me/build"]} />);
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", {
      name: "Edit Build machine environment",
    }),
  );
  await user.click(screen.getByText("Advanced routing"));
  const alias = screen.getByRole("textbox", { name: "Directory alias" });
  await user.clear(alias);
  await user.type(alias, "me-build");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(
    await screen.findByText(/local directory aliases are reserved/),
  ).toBeTruthy();
  await user.clear(alias);
  await user.type(alias, "build");
  await user.click(screen.getByRole("button", { name: "Save" }));
  expect(screen.queryByRole("dialog", { name: "Edit environment" })).toBeNull();
  expect(
    JSON.parse(screen.getByTestId("selection").textContent!).bindings,
  ).toEqual([binding]);
});

it("keeps Device controls when switching a local ACP Agent to Full Control", async () => {
  const user = userEvent.setup();
  const onChange = vi.fn();
  mount(
    <EnvironmentsEditor
      localAcp
      value={{
        local_roots: ["/local"],
        environment_profile_id: "environment-sandbox",
        environment_bindings: [binding],
        default_environment: "workspace",
      }}
      onChange={onChange}
    />,
  );
  await user.click(screen.getByRole("button", { name: "Use Full Control" }));
  expect(onChange).toHaveBeenCalledWith({
    environment_profile_id: "environment-native",
  });
  expect(
    screen.getByRole("button", { name: "Add remote environment" }),
  ).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Default directory" }));
  await user.click(
    await screen.findByRole("option", { name: "Build machine - /work" }),
  );
  expect(onChange).toHaveBeenLastCalledWith({ default_environment: "build" });
});

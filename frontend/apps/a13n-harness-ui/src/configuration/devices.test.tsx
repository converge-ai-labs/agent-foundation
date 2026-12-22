// @vitest-environment jsdom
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
import { DevicesSection } from "./devices";
import { NewProject } from "../conversations/new-project";
import { parse } from "yaml";
import { DeviceFields } from "./device-fields";
import { ConnectDevice } from "./connect-device";

const browserPreferenceKey = "a13n-harness-ui.connect-device.browser";

let queries: QueryClient;
let requests: string[];
let pending: boolean;
let savedContent: string | undefined;
let online: boolean;
let browserStatus: Schema<"DeviceBrowserStatus"> | undefined;
let registration: "paired" | "revoked" | null;
const device = {
  id: "device-one",
  name: "My workstation",
  transport: "websocket",
};
const observedDevice = { ...device, status: "offline", roots: [] };
function json(value: unknown) {
  return new Response(JSON.stringify(value), {
    headers: { "Content-Type": "application/json" },
  });
}
beforeEach(() => {
  window.localStorage.removeItem(browserPreferenceKey);
  queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  requests = [];
  pending = true;
  registration = null;
  savedContent = undefined;
  online = true;
  browserStatus = undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      requests.push(`${request.method} ${path}`);
      if (path === "/api/status") return json({});
      if (path === "/api/selectors")
        return json({ agents: [], models: [], environments: [] });
      if (path === "/api/setup") return json({});
      if (
        decodeURIComponent(path).startsWith(
          "/api/configuration/sources/projects/",
        ) &&
        request.method === "PUT"
      ) {
        savedContent = (await request.json()).content;
        return json({});
      }
      if (path === "/api/configuration/sources") return json({ sources: [] });
      if (path === "/api/device-pairings")
        return json(
          pending
            ? [
                {
                  pairing_id: "pair-one",
                  device_id: "native-one",
                  name: device.name,
                  verification_code: "ABCD-1234",
                  expires_at: "2099-01-01T12:00:00Z",
                },
              ]
            : [],
        );
      if (path === "/api/device-pairings/pair-one/approve") {
        pending = false;
        registration = "paired";
        return json({ ...device, registration });
      }
      if (path === "/api/device-pairings/pair-one/reject") {
        pending = false;
        return new Response(null, { status: 204 });
      }
      if (path === "/api/devices")
        return json(registration ? [{ ...device, registration }] : []);
      if (path === "/api/environment-monitoring")
        return json({
          environments: [
            { ...observedDevice, id: "device-other" },
            observedDevice,
          ],
          omitted: 0,
        });
      if (path === "/api/environment-monitoring/device-one")
        return json({ environment: observedDevice, history: [] });
      if (path === "/api/devices/device-one/revoke") {
        registration = "revoked";
        return json({ ...device, registration });
      }
      if (path === "/api/devices/device-one/browser")
        return json(
          browserStatus ?? {
            device_id: device.id,
            online,
            browser_supported: online,
            phase: "idle",
            policy: "auto",
          },
        );
      if (path === "/api/devices/device-one")
        return json({
          ...device,
          registration,
          available: online,
          default_working_directory: "/work",
        });
      throw new Error(`Unexpected request ${path}`);
    }),
  );
});
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  queries.clear();
  vi.unstubAllGlobals();
});
function mount(component = <DevicesSection />) {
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

it("approves the matching Device and independently revokes its online registration", async () => {
  const user = userEvent.setup();
  mount();
  expect(await screen.findByText("ABCD-1234")).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "Approve Device" }));
  await waitFor(() =>
    expect(screen.queryByText("Waiting for approval")).toBeNull(),
  );
  await user.click(
    await screen.findByRole("button", { name: "Check connection" }),
  );
  expect(await screen.findByText("Online")).not.toBeNull();
  await user.click(screen.getByRole("button", { name: "Revoke" }));
  const dialog = await screen.findByRole("dialog");
  expect(
    within(dialog).getByText(/Active runs will lose access/),
  ).not.toBeNull();
  await user.click(
    within(dialog).getByRole("button", { name: "Revoke connection" }),
  );
  expect(
    await screen.findByText("Revoked - connections are blocked"),
  ).not.toBeNull();
  expect(requests).toContain("POST /api/devices/device-one/revoke");
  expect(screen.queryByRole("button", { name: "Check connection" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Monitor" })).toBeNull();
});

it("rejects an unrecognized request without adding a Device", async () => {
  const user = userEvent.setup();
  mount();
  await user.click(await screen.findByRole("button", { name: "Reject" }));
  await waitFor(() => expect(screen.queryByText("ABCD-1234")).toBeNull());
  expect(screen.getByText("No devices connected yet.")).not.toBeNull();
  expect(requests).not.toContain("POST /api/device-pairings/pair-one/approve");
});

it("keeps paired credential management out of the manual API-key editor", () => {
  render(
    <DeviceFields
      source={JSON.stringify({
        device_id: "native-one",
        transport: { kind: "websocket" },
        authentication: {
          kind: "paired",
          credential_digest: "a".repeat(64),
          revoked: false,
        },
      })}
      onChange={vi.fn()}
    />,
  );
  expect(screen.getByText("Paired Device")).not.toBeNull();
  expect(screen.queryByText("Credential source")).toBeNull();
  expect(screen.queryByText("a".repeat(64))).toBeNull();
});

it("connects inline, waits for the approved resource ID, and saves a remote-only Project only at the outer action", async () => {
  const user = userEvent.setup();
  const created = vi.fn();
  online = false;
  mount(<NewProject close={() => {}} created={created} />);
  await user.type(
    screen.getByRole("textbox", { name: "Project name" }),
    "Remote work",
  );
  await user.click(
    screen.getByRole("button", { name: "Add remote environment" }),
  );
  expect(
    screen.getByRole("combobox", { name: "Device" }).hasAttribute("disabled"),
  ).toBe(true);
  expect(screen.getByText("No devices connected")).not.toBeNull();
  expect(
    screen.queryByRole("combobox", { name: "Allowed actions" }),
  ).toBeNull();
  await user.click(screen.getByRole("button", { name: "Connect new device" }));
  let wizard = await screen.findByRole("dialog", { name: "Connect device" });
  expect(await within(wizard).findByText("ABCD-1234")).not.toBeNull();
  await user.click(
    within(wizard).getByRole("switch", { name: /Shell execution/ }),
  );
  await user.click(
    within(wizard).getByRole("button", { name: "Copy command" }),
  );
  expect(await navigator.clipboard.readText()).toBe(
    `A13N_ENVD_FULL_CONTROL=1 a13n-envd connect '${window.location.origin}' --computer-use false`,
  );
  await user.click(
    within(wizard).getByRole("button", { name: "Approve Device" }),
  );
  expect(
    await within(wizard).findByText("Approved - waiting for Device connection"),
  ).not.toBeNull();
  expect(
    (
      within(wizard).getByRole("button", {
        name: "Choose a directory",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(requests).toContain("GET /api/devices/device-one");
  expect(requests).not.toContain("GET /api/devices/native-one");
  expect(savedContent).toBeUndefined();
  online = true;
  await queries.invalidateQueries({ queryKey: ["device", "device-one"] });
  await within(wizard).findByText("Device online");
  await user.click(
    within(wizard).getByRole("button", { name: "Choose a directory" }),
  );
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Connect device" })).toBeNull(),
  );
  await user.click(screen.getByRole("button", { name: "Use Device default" }));
  expect(
    screen.getByRole("combobox", { name: "Allowed actions" }).textContent,
  ).toContain("Full control");
  await user.click(screen.getByRole("button", { name: "Add environment" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", { name: "Add environment" }),
    ).toBeNull(),
  );
  expect(savedContent).toBeUndefined();
  expect(
    screen.getByRole("combobox", { name: "Default directory" }).textContent,
  ).toBe("My workstation - /work");
  await user.click(screen.getByRole("button", { name: "Add project" }));
  await waitFor(() => expect(created).toHaveBeenCalled());
  expect(parse(savedContent!)).toMatchObject({
    name: "Remote work",
    roots: [],
    defaults: {
      environment_bindings: [
        {
          device_id: "device-one",
          alias: "work",
          working_directory: "/work",
        },
      ],
      default_environment: "work",
    },
  });
});

it("closing a pending wizard does not reject, and closing an approved wizard does not revoke", async () => {
  const user = userEvent.setup();
  mount();
  await user.click(screen.getByRole("button", { name: "Connect device" }));
  let wizard = await screen.findByRole("dialog", { name: "Connect device" });
  await user.click(within(wizard).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(requests).not.toContain("POST /api/device-pairings/pair-one/reject");
  await user.click(screen.getByRole("button", { name: "Connect device" }));
  wizard = await screen.findByRole("dialog", { name: "Connect device" });
  await user.click(
    await within(wizard).findByRole("button", { name: "Approve Device" }),
  );
  await within(wizard).findByText("Device online");
  await user.click(within(wizard).getByRole("button", { name: "Close" }));
  expect(registration).toBe("paired");
  expect(requests).not.toContain("POST /api/devices/device-one/revoke");
});

it("remembers the wizard's browser toggle and channel when reopened", async () => {
  const user = userEvent.setup();
  mount(<ConnectDevice />);
  async function openWizard() {
    await user.click(screen.getByRole("button", { name: "Connect device" }));
    return within(
      await screen.findByRole("dialog", { name: "Connect device" }),
    );
  }
  async function closeWizard(wizard: Awaited<ReturnType<typeof openWizard>>) {
    await user.click(wizard.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  }

  let wizard = await openWizard();
  expect(
    wizard.queryByRole("combobox", { name: "Browser channel" }),
  ).toBeNull();
  await user.click(wizard.getByRole("switch", { name: "Browser control" }));
  const channel = wizard.getByRole("combobox", { name: "Browser channel" });
  expect(channel.textContent).toBe("Google Chrome");
  expect(
    wizard.getByRole("link", { name: "Setup guide" }).getAttribute("href"),
  ).toBe(
    "https://a13n.dev/docs/a13n-harness-ui/environments-and-projects#connect-and-approve-envd",
  );
  await user.click(channel);
  await user.click(
    await screen.findByRole("option", { name: "Microsoft Edge" }),
  );
  expect(wizard.getByText(/^A13N_ENVD_/).textContent).toContain(
    "--browser auto --browser-channel edge",
  );
  expect(
    JSON.parse(window.localStorage.getItem(browserPreferenceKey)!),
  ).toEqual({
    browser: true,
    channel: "edge",
  });

  await closeWizard(wizard);
  wizard = await openWizard();
  const browser = wizard.getByRole("switch", { name: "Browser control" });
  expect(browser.getAttribute("aria-checked")).toBe("true");
  expect(
    wizard.getByRole("combobox", { name: "Browser channel" }).textContent,
  ).toBe("Microsoft Edge");
  expect(wizard.getByText(/^A13N_ENVD_/).textContent).toContain(
    "--browser auto --browser-channel edge",
  );

  await user.click(browser);
  await closeWizard(wizard);
  wizard = await openWizard();
  expect(
    wizard.queryByRole("combobox", { name: "Browser channel" }),
  ).toBeNull();
  expect(wizard.getByText(/^A13N_ENVD_/).textContent).not.toContain(
    "--browser",
  );
  await user.click(wizard.getByRole("switch", { name: "Browser control" }));
  expect(
    wizard.getByRole("combobox", { name: "Browser channel" }).textContent,
  ).toBe("Microsoft Edge");
});

it.each([
  "{broken",
  '{"browser":true,"channel":"unknown"}',
  '{"browser":"true","channel":"edge"}',
])(
  "falls back to the wizard defaults for invalid stored preference %s",
  async (stored) => {
    window.localStorage.setItem(browserPreferenceKey, stored);
    const user = userEvent.setup();
    mount(<ConnectDevice />);
    await user.click(screen.getByRole("button", { name: "Connect device" }));
    const wizard = within(
      await screen.findByRole("dialog", { name: "Connect device" }),
    );
    const browser = wizard.getByRole("switch", { name: "Browser control" });
    expect(browser.getAttribute("aria-checked")).toBe("false");
    expect(
      wizard.queryByRole("combobox", { name: "Browser channel" }),
    ).toBeNull();
    await user.click(browser);
    expect(
      wizard.getByRole("combobox", { name: "Browser channel" }).textContent,
    ).toBe("Google Chrome");
  },
);

it("offers Browser control during pairing and shows the connected Device capability", async () => {
  const user = userEvent.setup();
  mount(<ConnectDevice />);
  await user.click(screen.getByRole("button", { name: "Connect device" }));
  const wizard = within(
    await screen.findByRole("dialog", { name: "Connect device" }),
  );
  const browser = wizard.getByRole("switch", { name: "Browser control" });
  expect(browser.getAttribute("aria-checked")).toBe("false");
  await user.click(browser);
  expect(wizard.getByText(/^A13N_ENVD_/).textContent).toMatch(
    /A13N_ENVD_FULL_CONTROL=0 .* --computer-use false --browser auto/,
  );
  await user.click(
    await wizard.findByRole("button", { name: "Approve Device" }),
  );
  expect(
    await wizard.findByText(
      /Directory browsing is off · Browser control available/,
    ),
  ).toBeTruthy();
});

it("explains the Host client prerequisite after approving an online Device", async () => {
  browserStatus = {
    device_id: device.id,
    online: true,
    browser_supported: false,
    phase: "failed",
    reason: "envd_client_upgrade_required",
  };
  const user = userEvent.setup();
  mount(<ConnectDevice />);
  await user.click(screen.getByRole("button", { name: "Connect device" }));
  const wizard = within(
    await screen.findByRole("dialog", { name: "Connect device" }),
  );
  await user.click(
    await wizard.findByRole("button", { name: "Approve Device" }),
  );
  await wizard.findByText("Device online");
  expect(
    await wizard.findByText(
      /Directory browsing is off · Host client update required/,
    ),
  ).toBeTruthy();
  expect(
    wizard.getByText(/Update a13n-envd-client on the Harness Host/),
  ).toBeTruthy();
  expect(wizard.queryByText(/Browser control is off/)).toBeNull();
});

it("saves a Project with a default Device browser and no mounted directories", async () => {
  registration = "paired";
  pending = false;
  const user = userEvent.setup();
  mount(<NewProject close={() => {}} created={() => {}} />);
  await user.type(
    screen.getByRole("textbox", { name: "Project name" }),
    "Browser work",
  );
  const save = screen.getByRole<HTMLButtonElement>("button", {
    name: "Add project",
  });
  expect(save.disabled).toBe(true);
  const browser = await screen.findByRole("switch", {
    name: "Browser control for My workstation",
  });
  await user.click(browser);
  expect(
    screen.getByText("No directories mounted from this Device"),
  ).toBeTruthy();
  const selection = screen.getByRole("combobox", { name: "Default browser" });
  await user.click(selection);
  await user.click(
    await screen.findByRole("option", { name: "My workstation" }),
  );
  expect(selection.textContent).toContain("My workstation");
  await user.click(browser);
  expect(
    screen.queryByRole("combobox", { name: "Default browser" }),
  ).toBeNull();
  expect(save.disabled).toBe(true);
  await user.click(browser);
  await user.click(screen.getByRole("combobox", { name: "Default browser" }));
  await user.click(
    await screen.findByRole("option", { name: "My workstation" }),
  );
  await user.click(save);
  await waitFor(() =>
    expect(parse(savedContent!)).toMatchObject({
      roots: [],
      defaults: { browser_bindings: ["device-one", "host"] },
    }),
  );
  expect(parse(savedContent!).defaults.environment_bindings).toEqual([]);
});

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
import { i18n } from "../i18n";
import { TransportContext } from "../transport/context";
import { createTransport } from "../transport/client";
import { DevicesSection } from "./devices";
import { NewProject } from "../conversations/new-project";
import { parse } from "yaml";
import { DeviceFields } from "./device-fields";

let queries: QueryClient;
let requests: string[];
let pending: boolean;
let savedContent: string | undefined;
let online: boolean;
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
  queries = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  requests = [];
  pending = true;
  registration = null;
  savedContent = undefined;
  online = true;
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

it("opens the row's Monitor without checking the connection", async () => {
  pending = false;
  registration = "paired";
  const user = userEvent.setup();
  mount();
  const check = await screen.findByRole("button", { name: "Check connection" });
  const monitor = screen.getByRole("button", { name: "Monitor" });
  expect(check.nextElementSibling).toBe(monitor);
  expect(requests).not.toContain("GET /api/environment-monitoring");
  await user.click(monitor);
  const dialog = await screen.findByRole("dialog", {
    name: "Environment monitor",
  });
  const selection = await within(dialog).findByRole<HTMLSelectElement>(
    "combobox",
    { name: "Device" },
  );
  expect(selection.value).toBe(device.id);
  await within(dialog).findByText("Offline");
  expect(requests).toContain("GET /api/environment-monitoring/device-one");
  expect(requests).not.toContain("GET /api/devices/device-one");
});

it("rejects an unrecognized request without adding a Device", async () => {
  const user = userEvent.setup();
  mount();
  await user.click(await screen.findByRole("button", { name: "Reject" }));
  await waitFor(() => expect(screen.queryByText("ABCD-1234")).toBeNull());
  expect(screen.getByText("No devices connected yet.")).not.toBeNull();
  expect(requests).not.toContain("POST /api/device-pairings/pair-one/approve");
});

it("generates the connect command from the browser origin without a status request", async () => {
  const user = userEvent.setup();
  mount();
  await user.click(screen.getByRole("button", { name: "Connect device" }));
  const dialog = await screen.findByRole("dialog");
  expect(
    within(dialog).getByText(
      `A13N_ENVD_FULL_CONTROL=0 a13n-envd connect '${window.location.origin}' --computer-use false`,
    ),
  ).not.toBeNull();
  expect(
    within(dialog).getByText(/Localhost means the device itself/),
  ).not.toBeNull();
  expect(
    within(dialog).getByText(/Saved credentials are reused/),
  ).not.toBeNull();
  expect(requests).not.toContain("GET /api/status");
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
    within(wizard).getByRole("switch", { name: /Enable shell execution/ }),
  );
  expect(
    within(wizard).getByText(
      `A13N_ENVD_FULL_CONTROL=1 a13n-envd connect '${window.location.origin}' --computer-use false`,
    ),
  ).not.toBeNull();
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
  await user.click(screen.getByRole("button", { name: "Use environment" }));
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", { name: "Add environment" }),
    ).toBeNull(),
  );
  expect(savedContent).toBeUndefined();
  await user.click(screen.getByRole("combobox", { name: "Default folder" }));
  await user.click(
    await screen.findByRole("option", { name: "My workstation - /work" }),
  );
  await user.click(screen.getByRole("button", { name: "Add project" }));
  await waitFor(() => expect(created).toHaveBeenCalled());
  expect(parse(savedContent!)).toMatchObject({
    name: "Remote work",
    roots: [],
    defaults: {
      environment_bindings: [
        {
          device_id: "device-one",
          alias: "my-workstation",
          working_directory: "/work",
        },
      ],
      default_environment: "my-workstation",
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

it("retains connection options and pending verification across locale changes", async () => {
  const user = userEvent.setup();
  mount();
  await user.click(screen.getByRole("button", { name: "Connect device" }));
  const wizard = await screen.findByRole("dialog", { name: "Connect device" });
  await within(wizard).findByText("ABCD-1234");
  await user.click(
    within(wizard).getByRole("switch", { name: /Enable shell execution/ }),
  );
  const command = `A13N_ENVD_FULL_CONTROL=1 a13n-envd connect '${window.location.origin}' --computer-use false`;
  expect(within(wizard).getByText(command)).not.toBeNull();
  await act(() => i18n.changeLanguage("zh-CN"));
  const localized = screen.getByRole("dialog", {
    name: i18n.t("Connect device"),
  });
  expect(within(localized).getByText(command)).not.toBeNull();
  expect(within(localized).getByText("ABCD-1234")).not.toBeNull();
  expect(
    within(localized).getByRole("switch", {
      name: i18n.t("Enable shell execution"),
      checked: true,
    }),
  ).not.toBeNull();
  expect(requests).not.toContain("POST /api/device-pairings/pair-one/approve");
});

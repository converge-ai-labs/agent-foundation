// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import type { Schema, Transport } from "../transport/client";
import { TransportContext } from "../transport/context";
import { DeviceBrowserChip } from "./device-browser-chip";

const workshop: Schema<"DeviceBrowserStatus"> = {
  device_id: "device-workshop",
  online: true,
  browser_supported: true,
  policy: "auto",
  channel: "chrome",
  browser_name: "Google Chrome",
  mode: "managed",
  phase: "connected",
  reason: "no_endpoint",
};
const studio: Schema<"DeviceBrowserStatus"> = {
  ...workshop,
  device_id: "device-studio",
  policy: "attach",
  mode: "attach",
  phase: "awaiting_approval",
  reason: null,
};

afterEach(cleanup);

function mount(shareId?: string) {
  let primary = workshop;
  const get = vi.fn(async (route: string) => ({
    data:
      route === "/api/threads/{thread_id}/device-browsers"
        ? [primary, studio]
        : [
            { id: workshop.device_id, name: "Workshop" },
            { id: studio.device_id, name: "Studio" },
          ],
  }));
  const post = vi.fn(
    async (
      _route: string,
      { body }: { body: { action: string; mode?: "attach" | "managed" } },
    ) => {
      primary = {
        ...primary,
        reason: null,
        phase:
          body.action === "disconnect"
            ? "disconnected"
            : body.action === "stop"
              ? "stopped"
              : body.action === "switch"
                ? "preparing"
                : "connected",
        mode: body.mode ?? primary.mode,
      };
      return { data: primary };
    },
  );
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <TransportContext
        value={
          { client: { GET: get, POST: post }, shareId } as unknown as Transport
        }
      >
        <DeviceBrowserChip
          threadId="thread-test"
          bindings={[workshop.device_id, "host", studio.device_id]}
        />
      </TransportContext>
    </QueryClientProvider>,
  );
  return { get, post };
}

it("explains Chrome approval and fallback without exposing viewer or handback controls", async () => {
  const { get, post } = mount();
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", {
      name: "Device Browser: approval needed",
    }),
  );
  const dialog = screen.getByRole("dialog", { name: "Device browsers" });
  const workshopRow = within(
    await within(dialog).findByRole("region", { name: "Workshop" }),
  );
  const studioRow = within(
    await within(dialog).findByRole("region", { name: "Studio" }),
  );
  expect(workshopRow.getByText("Default")).toBeTruthy();
  expect(
    workshopRow.getByText(/Online · Connected · Managed · Google Chrome/),
  ).toBeTruthy();
  expect(workshopRow.getByText(/does not inherit your sign-ins/)).toBeTruthy();
  expect(
    workshopRow.getByText("chrome://inspect/#remote-debugging"),
  ).toBeTruthy();
  expect(
    workshopRow.getByRole("button", { name: "Copy Chrome debugging address" }),
  ).toBeTruthy();
  expect(
    studioRow.getByText(/Approve the remote debugging dialog/),
  ).toBeTruthy();
  expect(studioRow.queryByText("Default")).toBeNull();
  expect(studioRow.queryByRole("button", { name: /switch to/i })).toBeNull();
  expect(
    within(dialog).queryByRole("button", {
      name: /pause|resume|hand back|take control|view browser/i,
    }),
  ).toBeNull();
  expect(screen.queryByRole("tabpanel", { name: /browser/i })).toBeNull();
  expect(get.mock.calls.map(([route]) => route)).toEqual(
    expect.arrayContaining([
      "/api/threads/{thread_id}/device-browsers",
      "/api/devices",
    ]),
  );
  expect(get.mock.calls.some(([route]) => route.includes("ticket"))).toBe(
    false,
  );
  expect(post).not.toHaveBeenCalled();
});

it("routes Disconnect, Retry, Stop and Switch to the owner's Device resource", async () => {
  const { post } = mount();
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", {
      name: "Device Browser: approval needed",
    }),
  );
  const row = within(await screen.findByRole("region", { name: "Workshop" }));
  expect(row.getByText(/affects all chats/)).toBeTruthy();
  const params = { path: { device_id: workshop.device_id } };
  await user.click(row.getByRole("button", { name: "Disconnect" }));
  await user.click(await row.findByRole("button", { name: "Retry" }));
  await row.findByText(/Online · Connected/);
  await user.click(row.getByRole("button", { name: "Stop browser" }));
  await row.findByText(/Online · Stopped/);
  await user.click(row.getByRole("button", { name: "Switch to Attach" }));
  await waitFor(() =>
    expect(post.mock.calls).toEqual([
      [
        "/api/devices/{device_id}/browser/stop",
        { params, body: { action: "disconnect" } },
      ],
      [
        "/api/devices/{device_id}/browser/prepare",
        { params, body: { action: "retry" } },
      ],
      [
        "/api/devices/{device_id}/browser/stop",
        { params, body: { action: "stop" } },
      ],
      [
        "/api/devices/{device_id}/browser/prepare",
        { params, body: { action: "switch", mode: "attach" } },
      ],
    ]),
  );
});

it("does not show or request Device browser data in scoped guest views", () => {
  const { get, post } = mount("share-test");
  expect(screen.queryByRole("button", { name: /device browser/i })).toBeNull();
  expect(get).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
});

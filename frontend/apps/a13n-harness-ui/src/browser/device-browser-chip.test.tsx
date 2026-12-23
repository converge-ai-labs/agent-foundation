// @vitest-environment jsdom
import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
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

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function mount(
  shareId?: string,
  primary = workshop,
  active = false,
  secondary = studio,
) {
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const bindings = [workshop.device_id, "host", studio.device_id];
  const queryKey = ["thread-device-browsers", "thread-test", bindings];
  const get = vi.fn(async (route: string) => ({
    data:
      route === "/api/threads/{thread_id}/device-browsers"
        ? [primary, secondary]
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
  function Fixture() {
    const [noticeHost, setNoticeHost] = useState<HTMLDivElement | null>(null);
    return (
      <>
        <DeviceBrowserChip
          threadId="thread-test"
          bindings={bindings}
          active={active}
          noticeHost={noticeHost}
        />
        <div ref={setNoticeHost} />
      </>
    );
  }
  render(
    <QueryClientProvider client={queries}>
      <TransportContext
        value={
          { client: { GET: get, POST: post }, shareId } as unknown as Transport
        }
      >
        <Fixture />
      </TransportContext>
    </QueryClientProvider>,
  );
  return {
    get,
    post,
    async updateStudio(phase: Schema<"DeviceBrowserStatus">["phase"]) {
      secondary = { ...secondary, phase };
      await queries.invalidateQueries({ queryKey });
    },
    seedApproval() {
      queries.setQueryData(queryKey, [primary, secondary]);
    },
  };
}

it("explains browser approval and fallback without exposing viewer or handback controls", async () => {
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
    workshopRow.getByRole("button", { name: "Copy remote debugging address" }),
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

it.each([
  ["edge", "edge://inspect/#remote-debugging"],
  ["brave", "chrome://inspect/#remote-debugging"],
  [null, "chrome://inspect/#remote-debugging"],
] as const)(
  "shows and copies the remote debugging address for channel %s",
  async (channel, url) => {
    mount(undefined, { ...workshop, channel, browser_name: null });
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", {
        name: "Device Browser: approval needed",
      }),
    );
    const row = within(await screen.findByRole("region", { name: "Workshop" }));
    expect(row.getByText(url)).toBeTruthy();
    await user.click(
      row.getByRole("button", { name: "Copy remote debugging address" }),
    );
    await row.findByText("Copied");
    expect(await navigator.clipboard.readText()).toBe(url);
  },
);

it("guides owners to update the Host client when an opted-in Device browser is unavailable", async () => {
  const { post } = mount(undefined, {
    device_id: workshop.device_id,
    online: true,
    browser_supported: false,
    phase: "failed",
    reason: "envd_client_upgrade_required",
  });
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", {
      name: "Device Browser: approval needed",
    }),
  );
  const row = within(await screen.findByRole("region", { name: "Workshop" }));
  expect(row.getByText("Online · Host client update required")).toBeTruthy();
  expect(
    row.getByText(/Update a13n-envd-client on the Harness Host/),
  ).toBeTruthy();
  expect(
    row.queryByText(/Browser control is off|remote debugging/i),
  ).toBeNull();
  expect(row.queryByRole("button")).toBeNull();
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

it("shows the Chrome approval notice until the Device connects and opens browser details from the notice", async () => {
  const { updateStudio } = mount();
  const user = userEvent.setup();
  const waiting = /Waiting for remote debugging approval on Studio\./;
  const notice = await screen.findByRole("status");
  expect(await within(notice).findByText(waiting)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Details" }));
  expect(
    await screen.findByRole("dialog", { name: "Device browsers" }),
  ).toBeTruthy();
  await act(() => updateStudio("connected"));
  await waitFor(() => expect(screen.queryByText(waiting)).toBeNull());
  expect(screen.queryByRole("button", { name: "Details" })).toBeNull();
});

it("does not show or request Device browser data in scoped guest views", () => {
  const { get, post, seedApproval } = mount("share-test");
  seedApproval();
  expect(screen.queryByRole("button", { name: /device browser/i })).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(get).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
});

it.each([false, true])(
  "backs off stable Device status only for idle chats (active: %s)",
  async (active) => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const { get } = mount(undefined, workshop, active, {
      ...studio,
      phase: "disconnected",
    });
    const reads = () =>
      get.mock.calls.filter(([route]) => route.endsWith("/device-browsers"))
        .length;
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(reads()).toBe(1);
    await act(() => vi.advanceTimersByTimeAsync(8000));
    expect(reads()).toBe(active ? 2 : 1);
    if (!active) {
      get.mockRejectedValueOnce(new Error("Device offline"));
      await act(() => vi.advanceTimersByTimeAsync(22_000));
      expect(reads()).toBe(2);
      // A failed status read should not switch an idle chat to active polling.
      await act(() => vi.advanceTimersByTimeAsync(8000));
      expect(reads()).toBe(2);
    }
    await userEvent
      .setup()
      .click(screen.getByRole("button", { name: "Device Browser" }));
    expect(reads()).toBe(3);
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(reads()).toBe(3);
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(reads()).toBe(4);
  },
);

it("keeps checking approval with the popover closed", async () => {
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  const { get } = mount();
  await act(() => vi.advanceTimersByTimeAsync(0));
  await act(() => vi.advanceTimersByTimeAsync(2000));
  expect(
    get.mock.calls.filter(([route]) => route.endsWith("/device-browsers")),
  ).toHaveLength(2);
});

it("resumes an approved session without retrying preparation", async () => {
  const { post } = mount(undefined, {
    ...studio,
    device_id: workshop.device_id,
    phase: "disconnected",
    reason: "timeout",
    resumable: true,
  });
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: /Device Browser/ }),
  );
  const row = within(await screen.findByRole("region", { name: "Workshop" }));
  expect(
    row.getByText(/timed out.*without another browser prompt/),
  ).toBeTruthy();
  expect(row.queryByRole("button", { name: "Retry" })).toBeNull();
  await user.click(row.getByRole("button", { name: "Reconnect" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith(
      "/api/devices/{device_id}/browser/prepare",
      {
        params: { path: { device_id: workshop.device_id } },
        body: { action: "reconnect" },
      },
    ),
  );
});

it("cancels reconnect offline and refreshes on focus and network return", async () => {
  const { get, post } = mount(
    undefined,
    {
      ...workshop,
      online: false,
      browser_supported: false,
      reason: "device_offline",
      phase: "disconnected",
      auto_reconnect: true,
    },
    false,
    { ...studio, phase: "disconnected", reason: "local_closed" },
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "Device Browser" }),
  );
  const row = within(await screen.findByRole("region", { name: "Workshop" }));
  expect(row.getByText(/Waiting for device…/)).toBeTruthy();
  expect(
    screen.getByText(/closed on the device.*approve remote debugging again/),
  ).toBeTruthy();
  for (const event of ["focus", "online"]) {
    get.mockClear();
    await act(async () => {
      window.dispatchEvent(new Event(event));
    });
    expect(
      get.mock.calls.some(([route]) => route.endsWith("/device-browsers")),
    ).toBe(true);
  }
  await user.click(row.getByRole("button", { name: "Cancel reconnect" }));
  await waitFor(() =>
    expect(post).toHaveBeenCalledWith("/api/devices/{device_id}/browser/stop", {
      params: { path: { device_id: workshop.device_id } },
      body: { action: "disconnect" },
    }),
  );
});

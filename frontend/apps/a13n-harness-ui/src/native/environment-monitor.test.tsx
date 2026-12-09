// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  act,
  within,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { i18n } from "../i18n";
import { TransportContext } from "../transport/context";
import type { Transport, Schema } from "../transport/client";
import { EnvironmentMonitor, MonitorContent } from "./environment-monitor";
import { niceCeiling } from "./environment-trend";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const environment = (
  id: string,
  status: Schema<"EnvironmentObservation">["status"],
): Schema<"EnvironmentObservation"> => ({
  id,
  name: id,
  transport: "http",
  roots: [],
  status,
  system_info: { os: "linux" },
});

function setup(
  dialog = false,
  history: Schema<"HistoryPoint">[] = [],
  initialTargetId?: string,
) {
  const environments = [
    environment("Build", "disabled"),
    environment("Test", "offline"),
  ];
  const get = vi.fn(
    async (
      path: string,
      options?: { params?: { path?: { target_id: string } } },
    ) => ({
      response: new Response(),
      data:
        path === "/api/environment-monitoring"
          ? { environments, omitted: 0 }
          : {
              environment: environments.find(
                (item) => item.id === options?.params?.path?.target_id,
              ),
              history,
            },
    }),
  );
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  const { rerender } = render(
    dialog ? (
      <EnvironmentMonitor iconOnly initialTargetId={initialTargetId} />
    ) : (
      <MonitorContent initialTargetId={initialTargetId} />
    ),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={queries}>
          <TransportContext
            value={{ client: { GET: get } } as unknown as Transport}
          >
            {children}
          </TransportContext>
        </QueryClientProvider>
      ),
    },
  );
  return { get, queries, rerender };
}

async function chooseOption(
  comboboxName: string,
  optionLabel: RegExp | string,
  user = userEvent.setup(),
) {
  await user.click(screen.getByRole("combobox", { name: comboboxName }));
  await user.click(await screen.findByRole("option", { name: optionLabel }));
}

it("computes clean Y-axis ceilings and omits fake byte ticks when empty", async () => {
  expect(niceCeiling(0, "bytes")).toBe(1024);
  expect(niceCeiling(6 * 1024 ** 3, "bytes")).toBe(8 * 1024 ** 3);
  expect(niceCeiling(14, "count")).toBe(20);
  expect(niceCeiling(42, "percent")).toBe(100);
  setup();
  await screen.findByText("Monitoring disabled");
  expect(screen.queryByText("1.1 B")).toBeNull();
  expect(screen.queryByText("0.55 B")).toBeNull();
  expect(
    screen.getAllByText("No observations in this range").length,
  ).toBeGreaterThan(0);
});

it("selects Device identity without reusing another Device's sample", async () => {
  const { get } = setup();
  await screen.findByText("Monitoring disabled");
  expect(screen.getByText(/linux/)).toBeTruthy();
  await chooseOption("Device", /Test/);
  await screen.findByText("Offline");
  expect(screen.queryByText("Monitoring disabled")).toBeNull();
  expect(
    get.mock.calls.some(
      ([, options]) => options?.params?.path?.target_id === "Test",
    ),
  ).toBe(true);
  expect(screen.getAllByText("—").length).toBeGreaterThan(0);
});

it("starts with the first device when the requested target is missing", async () => {
  setup(false, [], "Removed");
  const device = await screen.findByRole("combobox", {
    name: "Device",
  });
  expect(device.textContent).toContain("Build");
  await screen.findByText("Monitoring disabled");
});

it("pre-selects the requested target on each open and allows switching devices", async () => {
  const { get, rerender } = setup(true, [], "Test");
  const open = () =>
    fireEvent.click(
      screen.getByRole("button", { name: "Environment monitor" }),
    );
  open();
  await screen.findByText("Offline");
  const device = screen.getByRole("combobox", { name: "Device" });
  expect(device.textContent).toContain("Test");
  expect(
    get.mock.calls.flatMap(
      ([, options]) => options?.params?.path?.target_id ?? [],
    ),
  ).toEqual(["Test"]);
  await chooseOption("Device", /Build/);
  await screen.findByText("Monitoring disabled");
  await chooseOption("Device", /Test/);
  await screen.findByText("Offline");
  fireEvent.click(
    screen.getByRole("button", { name: "Close environment monitor" }),
  );
  rerender(<EnvironmentMonitor iconOnly initialTargetId="Build" />);
  open();
  expect(
    (await screen.findByRole("combobox", { name: "Device" })).textContent,
  ).toContain("Build");
});

it("starts browser queries on open and removes their observers on close", async () => {
  const { get, queries } = setup(true);
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Environment monitor" }));
  await screen.findByText("Monitoring disabled");
  fireEvent.click(
    screen.getByRole("button", { name: "Close environment monitor" }),
  );
  await waitFor(() =>
    expect(
      queries
        .getQueryCache()
        .findAll()
        .every((query) => query.getObserversCount() === 0),
    ).toBe(true),
  );
});

it("refreshes automatically, pauses browser polling and allows manual refresh", async () => {
  vi.useFakeTimers();
  const { get } = setup();
  await act(() => vi.advanceTimersByTimeAsync(100));
  get.mockClear();
  await act(() => vi.advanceTimersByTimeAsync(59000));
  expect(get).not.toHaveBeenCalled();
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(
    get.mock.calls.some(
      ([path]) => path === "/api/environment-monitoring/{target_id}",
    ),
  ).toBe(true);
  fireEvent.click(screen.getByRole("combobox", { name: "Auto-refresh" }));
  await act(() => vi.advanceTimersByTimeAsync(50));
  const offOption = screen.getByRole("option", { name: "Off" });
  fireEvent.pointerDown(offOption);
  fireEvent.mouseUp(offOption);
  fireEvent.click(offOption);
  await act(() => vi.advanceTimersByTimeAsync(50));
  expect(screen.getByText("Refresh paused")).toBeTruthy();
  get.mockClear();
  await act(() => vi.advanceTimersByTimeAsync(60000));
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Refresh observations" }));
  await act(() => vi.advanceTimersByTimeAsync(100));
  expect(get).toHaveBeenCalledTimes(2);
});

it("shares zoom and cursor across charts, pins history through refresh and returns to live", async () => {
  const now = Math.floor(Date.now() / 60000);
  vi.spyOn(Date, "now").mockReturnValue((now + 0.5) * 60000);
  const history = Array.from({ length: 15 }, (_, i) => ({
    minute: now - 14 + i,
    segment: 1,
    cpu_busy_percent: { average: i, peak: i + 1 },
    memory_used_bytes: { average: 1024 * i, peak: 1024 * (i + 1) },
  }));
  const { queries } = setup(false, history);
  await screen.findByText("Monitoring disabled");
  const cpu = screen.getByRole("group", {
    name: "System CPU interactive chart",
  });
  const memory = screen.getByRole("group", {
    name: "System memory used interactive chart",
  });
  // JSDOM has no layout or native pointer capture.
  vi.stubGlobal("PointerEvent", MouseEvent);
  vi.spyOn(cpu, "getBoundingClientRect").mockReturnValue({
    left: 0,
    width: 700,
  } as DOMRect);
  Object.defineProperty(cpu, "setPointerCapture", { value: vi.fn() });
  fireEvent.pointerDown(cpu, { clientX: 250, button: 0 });
  fireEvent.pointerMove(cpu, { clientX: 650 });
  fireEvent.pointerUp(cpu, { clientX: 650 });
  const rangeGroup = screen.getByRole("group", { name: "Time range" });
  expect(
    within(rangeGroup)
      .getByRole("button", { name: "15m" })
      .getAttribute("aria-pressed"),
  ).toBe("false");
  expect(screen.getByText("Historical range")).toBeTruthy();
  const cpuSection = screen.getByRole("region", { name: "System CPU history" });
  const memorySection = screen.getByRole("region", {
    name: "System memory used history",
  });
  const axes = () =>
    [cpuSection, memorySection].map(
      (section) =>
        section.querySelector('[data-slot="time-axis"]')!.textContent,
    );
  expect(axes()[0]).toBe(axes()[1]);
  const pinned = axes();
  await act(async () => {
    await queries.invalidateQueries({ queryKey: ["environment-metrics"] });
  });
  expect(axes()).toEqual(pinned);
  fireEvent.keyDown(cpu, { key: "ArrowLeft" });
  expect(within(cpuSection).getByText("12.0%")).toBeTruthy();
  expect(within(memorySection).getByText("12 KiB")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Back to live" }));
  expect(
    within(rangeGroup)
      .getByRole("button", { name: "15m" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  expect(screen.getByText("Live - auto-refreshing")).toBeTruthy();
  fireEvent.click(within(rangeGroup).getByRole("button", { name: "1h" }));
  expect(
    within(rangeGroup)
      .getByRole("button", { name: "1h" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
  expect(screen.getByText("Historical range")).toBeTruthy();
  await chooseOption("Device", /Test/);
  await screen.findByText("Offline");
  expect(
    within(screen.getByRole("group", { name: "Time range" }))
      .getByRole("button", { name: "15m" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  vi.unstubAllGlobals();
});

it("switches resource views and keeps rates per source with unavailable daemon totals", async () => {
  const { queries } = setup();
  await screen.findByText("Monitoring disabled");
  const minute = Math.floor(Date.now() / 60000) - 1;
  const data: Schema<"MonitoringDetail"> = {
    environment: {
      ...environment("Build", "ready"),
      sample: {
        sequence: 2,
        sampled_at: new Date().toISOString(),
        sample_age_ms: 0,
        collection_duration_ms: 1,
        system: { memory_wired_bytes: 1024 },
        network: {
          interfaces: {
            eth0: { identity: "if-1", received_bytes: 1234 },
            eth1: { identity: "if-2", received_bytes: 5678 },
          },
          truncated: false,
        },
        daemon: { sessions: 2, connections: 1 },
        local_filesystems: {
          filesystems: {
            volume1: {
              metrics: {
                total_bytes: 2048,
                free_bytes: 1024,
                available_bytes: 512,
              },
            },
          },
          truncated: true,
        },
      },
    },
    history: [],
    resources: [
      {
        kind: "network",
        name: "eth0",
        identity: "if-1",
        history: [
          {
            minute,
            segment: 1,
            rates: { received_bytes_per_second: { average: 512, peak: 1024 } },
          },
        ],
      },
      {
        kind: "network",
        name: "eth1",
        identity: "if-2",
        history: [
          {
            minute,
            segment: 1,
            rates: { received_bytes_per_second: { average: 2048, peak: 4096 } },
          },
        ],
      },
    ],
    omitted_rate_sources: 2,
  };
  await act(async () => {
    queries.setQueryData(["environment-metrics", "Build"], data);
  });
  await screen.findByText("Sampling");
  fireEvent.click(screen.getByRole("button", { name: "Network" }));
  expect(screen.getByText("512 B/s")).toBeTruthy();
  await chooseOption("Interface", "eth1");
  expect(screen.getByText("2 KiB/s")).toBeTruthy();
  expect(screen.queryByText("512 B/s")).toBeNull();
  expect(screen.getByText(/2 sources exceed the history limit/)).toBeTruthy();
  expect(
    screen.getByRole("group", { name: "Transmit interactive chart" }),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Storage" }));
  expect(screen.getByText("Filesystem volume1")).toBeTruthy();
  expect(
    screen
      .getByRole("meter", { name: "Filesystem volume1 used capacity" })
      .getAttribute("value"),
  ).toBe("1024");
  expect(screen.getByText(/16-volume limit/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Envd" }));
  expect(screen.queryByRole("group", { name: "Time range" })).toBeNull();
  expect(
    screen.getByText("Command groups").nextElementSibling?.textContent,
  ).toBe("—");
  expect(screen.getByText("Sessions").nextElementSibling?.textContent).toBe(
    "2",
  );
});

it("preserves the selected device and refresh setting through language changes", async () => {
  const user = userEvent.setup();
  await i18n.changeLanguage("en");
  const { get } = setup();
  await screen.findByText("Monitoring disabled");
  await user.click(screen.getByRole("combobox", { name: "Device" }));
  await user.click(await screen.findByRole("option", { name: /Test/ }));
  await screen.findByText("Offline");
  await user.click(screen.getByRole("combobox", { name: "Auto-refresh" }));
  await user.click(await screen.findByRole("option", { name: "Off" }));
  const requests = get.mock.calls.length;
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(screen.getByText("离线")).toBeTruthy();
  expect(screen.getByRole("combobox", { name: "设备" }).textContent).toContain(
    "Test",
  );
  expect(
    screen.getByRole("combobox", { name: "自动刷新" }).textContent,
  ).toContain("关闭");
  expect(get).toHaveBeenCalledTimes(requests);
  await act(() => i18n.changeLanguage("en"));
});

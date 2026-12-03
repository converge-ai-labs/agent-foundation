// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { preferenceStorageKey } from "../shell/preferences";
import { createTransport, type Schema } from "../transport/client";
import { TransportContext, useUpdateNotices } from "../transport/context";
import {
  UpdateNotices,
  UpdateNoticeStrip,
  useUpdateNoticeState,
} from "./update-notices";

const queryKey = ["update-notices"];
const advisory: Schema<"SecurityAdvisory"> = {
  id: "GHSA-cfff-gggg-hhhh",
  summary: "Security update <strong>available</strong>",
  severity: "high",
  updated_at: "2026-10-05T12:00:00Z",
  url: "https://github.com/converge-ai-labs/agent-foundation/security/advisories/GHSA-cfff-gggg-hhhh",
};
const snapshot: Schema<"UpdateNotices"> = {
  current_version: "1.9.0",
  latest_stable: {
    is_newer: true,
    version: "1.10.0",
    url: "https://github.com/converge-ai-labs/agent-foundation/releases/tag/release/a13n-harness-ui-v1.10.0",
  },
  install_method: "uv_tool",
  advisories: [advisory],
  check_enabled: true,
  checked_at: "2026-12-03T18:20:00Z",
};

function About() {
  const notices = useUpdateNoticeState();
  return (
    <>
      <button aria-description={notices.indicator?.description}>Menu</button>
      <UpdateNotices
        notices={notices}
        installedVersion="1.9.0"
        disconnected={false}
      />
    </>
  );
}

function show(data: Schema<"UpdateNotices">) {
  const query = new QueryClient();
  query.setQueryData(queryKey, data);
  return {
    query,
    ...render(
      <QueryClientProvider client={query}>
        <TransportContext.Provider value={createTransport("test", vi.fn())}>
          <About />
        </TransportContext.Provider>
      </QueryClientProvider>,
    ),
  };
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("shows release and advisory links as external destinations and copies the upgrade command", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  show(snapshot);
  expect(screen.getByText("v1.9.0 · Connected")).toBeTruthy();
  const release = screen.getByRole("link", { name: "v1.10.0 available" });
  const report = screen.getByRole("link", { name: "View advisory on GitHub" });
  expect(release.getAttribute("href")).toBe(snapshot.latest_stable?.url);
  expect(report.getAttribute("href")).toBe(advisory.url);
  for (const link of [release, report]) {
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noreferrer");
  }
  expect(screen.getByRole("alert").querySelector("strong")).toBeNull();
  expect(screen.getByText(advisory.summary)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Copy command" }));
  await screen.findByText("Copied");
  expect(writeText).toHaveBeenCalledExactlyOnceWith("a13n-harness-ui update");
});

it("dismisses the current release badge and advisory revision and restores a changed revision", async () => {
  const description = () =>
    screen
      .getByRole("button", { name: "Menu" })
      .getAttribute("aria-description");
  const { unmount } = show(snapshot);
  expect(description()).toBe("Security advisory for this installation");
  fireEvent.click(screen.getByRole("button", { name: "Hide on this browser" }));
  expect(description()).toBe("Harness UI update available");
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Hide badge" }));
  expect(description()).toBeNull();
  expect(screen.getByRole("link", { name: "v1.10.0 available" })).toBeTruthy();
  unmount();

  const { query } = show(snapshot);
  expect(description()).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
  const latest = snapshot.latest_stable!;
  await act(() => {
    query.setQueryData(queryKey, {
      ...snapshot,
      latest_stable: { ...latest, version: "1.11.0" },
      advisories: [],
    });
  });
  await screen.findByRole("link", { name: "v1.11.0 available" });
  expect(description()).toBe("Harness UI update available");
  await act(() => {
    query.setQueryData(queryKey, {
      ...snapshot,
      advisories: [
        {
          ...advisory,
          severity: "critical",
          updated_at: "2026-10-06T12:00:00Z",
        },
      ],
    });
  });
  expect(await screen.findByText("Critical security advisory")).toBeTruthy();
  expect(description()).toBe("Security advisory for this installation");
});

it("copies the upgrade command and resets the label after two seconds", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("navigator", {
    clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
  });
  show(snapshot);
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Copy command" }));
  });
  expect(screen.getByText("Copied")).toBeTruthy();
  act(() => {
    vi.advanceTimersByTime(2000);
  });
  expect(screen.getByText("Copy")).toBeTruthy();
});

it("syncs badge and advisory dismissals from another tab without hiding the release link", () => {
  show(snapshot);
  const storage = (key: string, value: string) => {
    act(() => {
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: preferenceStorageKey(key),
          newValue: value,
          storageArea: localStorage,
        }),
      );
    });
  };
  storage(
    `advisory.${advisory.id}`,
    JSON.stringify([
      snapshot.current_version,
      advisory.updated_at,
      advisory.severity,
      advisory.summary,
    ]),
  );
  expect(screen.queryByRole("alert")).toBeNull();
  storage("dismissed-update-version", "1.10.0");
  expect(screen.getByRole("button", { name: "Show badge" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "v1.10.0 available" })).toBeTruthy();
  storage("dismissed-update-version", "");
  expect(screen.getByRole("button", { name: "Hide badge" })).toBeTruthy();
});

it("shows a manual check only when enabled, replacing the shared snapshot on success", async () => {
  const { unmount } = show({ ...snapshot, check_enabled: false });
  expect(
    screen.queryByRole("button", { name: "Check for updates" }),
  ).toBeNull();
  unmount();

  const refreshed = { ...snapshot, checked_at: "2026-12-03T18:21:00Z" };
  let resolveFetch!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => {
    resolveFetch = resolve;
  });
  const fetch = vi.fn((_request: Request) => pending);
  vi.stubGlobal("fetch", fetch);
  const { query } = show({
    ...snapshot,
    checked_at: null,
    latest_stable: null,
  });
  expect(screen.getByText("No completed checks yet")).toBeTruthy();
  const button = screen.getByRole<HTMLButtonElement>("button", {
    name: "Check for updates",
  });
  fireEvent.click(button);
  await waitFor(() => expect(button.disabled).toBe(true));
  expect(fetch).toHaveBeenCalledTimes(1);
  const [[request]] = fetch.mock.calls;
  expect(request.method).toBe("POST");
  expect(new URL(request.url).pathname).toBe("/api/update-notices/check");
  resolveFetch(Response.json(refreshed));
  expect(
    await screen.findByRole("link", { name: "v1.10.0 available" }),
  ).toBeTruthy();
  expect(screen.getByText(/Last checked:/)).toBeTruthy();
  expect(button.disabled).toBe(false);
  expect(query.getQueryData(queryKey)).toEqual(refreshed);
});

it("shows the checked status for a current install and preserves an update on manual failure", async () => {
  const { unmount } = show({
    ...snapshot,
    latest_stable: { ...snapshot.latest_stable!, is_newer: false },
  });
  expect(screen.getByRole("status").textContent).toMatch(
    /^Up to date · Last checked:/,
  );
  unmount();

  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(
      Response.json(
        {
          error: {
            code: "update_check_failed",
            message: "Could not check for updates.",
          },
        },
        { status: 503 },
      ),
    ),
  );
  const { query } = show(snapshot);
  fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
  expect(
    await screen.findByText("Could not check for updates. Try again."),
  ).toBeTruthy();
  expect(screen.getByRole("link", { name: "v1.10.0 available" })).toBeTruthy();
  expect(query.getQueryData(queryKey)).toEqual(snapshot);
});

it("shows manual package-manager guidance without offering an installer command", () => {
  show({ ...snapshot, install_method: "other" });
  expect(
    screen.getByText("Update with the original package manager."),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Copy command" })).toBeNull();
});

it("does not request notices for a shared-view transport", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  function GuestNoticeQuery() {
    const query = useUpdateNotices();
    return <output>{query.fetchStatus}</output>;
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TransportContext.Provider
        value={createTransport("guest", vi.fn(), "share-test")}
      >
        <GuestNoticeQuery />
      </TransportContext.Provider>
    </QueryClientProvider>,
  );
  expect(screen.getByText("idle")).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
});

function StripHarness() {
  const notices = useUpdateNoticeState();
  return <UpdateNoticeStrip notices={notices} installedVersion="1.9.0" />;
}

function showStrip(data: Schema<"UpdateNotices">) {
  const query = new QueryClient();
  query.setQueryData(queryKey, data);
  return {
    query,
    ...render(
      <QueryClientProvider client={query}>
        <TransportContext.Provider value={createTransport("test", vi.fn())}>
          <StripHarness />
        </TransportContext.Provider>
      </QueryClientProvider>,
    ),
  };
}

it("shows a compact sidebar update strip with an in-place popover and inline dismiss", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal("navigator", { clipboard: { writeText } });
  showStrip({ ...snapshot, advisories: [] });

  const trigger = screen.getByRole("button", { name: "v1.10.0 available" });
  expect(trigger.getAttribute("aria-description")).toBe(
    "Harness UI update available",
  );
  fireEvent.click(trigger);

  expect(await screen.findByText("Update available")).toBeTruthy();
  expect(screen.getByText("v1.9.0 → v1.10.0")).toBeTruthy();
  const release = screen.getByRole("link", { name: "Release notes" });
  expect(release.getAttribute("href")).toBe(snapshot.latest_stable?.url);

  fireEvent.click(screen.getByRole("button", { name: "Copy command" }));
  await screen.findByText("Copied");
  expect(writeText).toHaveBeenCalledExactlyOnceWith("a13n-harness-ui update");

  fireEvent.click(
    screen.getByRole("button", { name: "Dismiss update notice" }),
  );
  expect(
    screen.queryByRole("button", { name: "v1.10.0 available" }),
  ).toBeNull();
});

it("prioritizes security advisories in the sidebar strip without blind inline dismissal", async () => {
  showStrip(snapshot);

  const trigger = screen.getByRole("button", { name: "Security advisory" });
  expect(trigger.getAttribute("aria-description")).toBe(
    "Security advisory for this installation",
  );
  expect(
    screen.queryByRole("button", { name: "Dismiss update notice" }),
  ).toBeNull();

  fireEvent.click(trigger);
  expect(
    await screen.findByText("High severity security advisory"),
  ).toBeTruthy();
  expect(screen.getByText(advisory.summary)).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Hide on this browser" }));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(
    await screen.findByRole("button", { name: "v1.10.0 available" }),
  ).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Dismiss update notice" }),
  ).toBeTruthy();
});

// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { Link, MemoryRouter, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  NotificationSettings,
  notificationPermission,
  NotificationsProvider,
  useNotifications,
} from "./notifications";
import {
  createTransport,
  type Schema,
  type Transport,
} from "../transport/client";
import { TransportContext } from "../transport/context";
import * as push from "./push";
import { writePreference } from "./preferences";
import { i18n } from "../i18n";

let permission: NotificationPermission;
let request: ReturnType<typeof vi.fn>;
let native: ReturnType<typeof vi.fn>;
let queries: QueryClient;
const notice = (
  receipt = "receipt-1",
  status: Schema<"RootOperationNotice">["status"] = "completed",
): Schema<"SummaryInvalidation"> => ({
  epoch: "epoch-1",
  sequence: 1,
  kind: "root_operation",
  root_thread_id: "thread-1",
  thread_id: "thread-1",
  notice: {
    receipt_id: receipt,
    status,
    brief:
      status === "suspended"
        ? "Which project should I update?"
        : "Fixed project expansion and archived filtering.",
  },
});
let event = notice();
beforeEach(() => {
  localStorage.clear();
  permission = "default";
  event = notice();
  request = vi.fn(async () => {
    permission = "granted";
    return permission;
  });
  native = vi.fn(function () {
    return { close: vi.fn(), onclick: null, onclose: null };
  });
  Object.defineProperty(native, "permission", { get: () => permission });
  Object.assign(native, { requestPermission: request });
  vi.stubGlobal("Notification", native);
  vi.stubGlobal("isSecureContext", true);
  vi.stubGlobal("PushManager", function () {});
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: {},
  });
  vi.spyOn(push, "reportPushActivity").mockResolvedValue(undefined);
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  vi.spyOn(document, "hasFocus").mockReturnValue(false);
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  queries.setQueryData(["thread", "thread-1", "detail"], {
    thread: { title: "UI polish" },
  });
});
afterEach(() => {
  cleanup();
  queries.clear();
  Reflect.deleteProperty(navigator, "serviceWorker");
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function Controls() {
  const notifications = useNotifications()!;
  const location = useLocation();
  return (
    <>
      <button onClick={() => notifications.receive(event)}>Emit</button>
      <output>{location.pathname}</output>
      <Link to="/threads/thread-other">Other thread</Link>
      <Link to="/threads/thread-1">Current thread</Link>
      <NotificationSettings />
    </>
  );
}
function mount(path = "/threads/thread-1", transport: Transport | null = null) {
  return render(
    <QueryClientProvider client={queries}>
      <TransportContext.Provider value={transport}>
        <MemoryRouter initialEntries={[path]}>
          <NotificationsProvider>
            <Controls />
          </NotificationsProvider>
        </MemoryRouter>
      </TransportContext.Provider>
    </QueryClientProvider>,
  );
}
it("opens Bot chat for a suspended notification", async () => {
  mount("/threads/thread-other");
  event = {
    ...notice(`bot-suspended`, "suspended"),
    root_thread_id: "thread_bot",
    thread_id: "thread_bot",
  };
  fireEvent.click(screen.getByText("Emit"));
  fireEvent.click(await screen.findByRole("button", { name: "Open chat" }));
  expect(screen.getByText("/bot")).toBeTruthy();
});

it("requires explicit background opt-in for granted permission and suppresses page-native duplicates", async () => {
  permission = "granted";
  const transport = createTransport("fixture-key", vi.fn());
  vi.spyOn(push, "supportsPush").mockReturnValue(true);
  const enable = vi.spyOn(push, "enablePush").mockImplementation(async () => {
    writePreference("notifications.push-subscription", "subscription-one");
  });
  const test = vi.spyOn(push, "testPush").mockResolvedValue();
  vi.spyOn(push, "disablePush").mockImplementation(async () => {
    writePreference("notifications.push-subscription", "");
  });
  mount("/threads/thread-1", transport);
  expect(enable).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "Enable background notifications" }),
  );
  await screen.findByText("Enabled on this device");
  expect(enable).toHaveBeenCalledWith(transport);
  fireEvent.click(screen.getByText("Emit"));
  expect(native).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "Send test notification" }),
  );
  await screen.findByText(
    /Test accepted by the push service; delivery is not confirmed/,
  );
  expect(test).toHaveBeenCalledWith(transport);
  fireEvent.click(
    screen.getByRole("switch", { name: "Enable browser notifications" }),
  );
  await screen.findByText("Not enabled");
  expect(push.disablePush).toHaveBeenCalled();
  transport.close();
});

it("schedules cleanup even when a first opt-in has not returned its subscription ID", async () => {
  permission = "granted";
  const transport = createTransport("fixture-key", vi.fn());
  vi.spyOn(push, "supportsPush").mockReturnValue(true);
  let finish!: () => void;
  vi.spyOn(push, "enablePush").mockImplementation(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  const disable = vi.spyOn(push, "disablePush").mockResolvedValue();
  mount("/threads/thread-1", transport);
  fireEvent.click(
    screen.getByRole("button", { name: "Enable background notifications" }),
  );
  expect(screen.queryByLabelText("Notification permission")).toBeNull();
  fireEvent.click(
    screen.getByRole("switch", { name: "Enable browser notifications" }),
  );
  expect(disable).toHaveBeenCalledWith(transport);
  await act(async () => finish());
  transport.close();
});

it("explains denied and unavailable permission instead of repeatedly requesting it", () => {
  permission = "denied";
  mount();
  expect(screen.getByText("Blocked by browser")).toBeTruthy();
  expect(
    screen.queryByRole("button", { name: "Enable notifications" }),
  ).toBeNull();
  expect(request).not.toHaveBeenCalled();
  vi.stubGlobal("isSecureContext", false);
  fireEvent(document, new Event("visibilitychange"));
  expect(screen.getByText("Unavailable here")).toBeTruthy();
});

it("reflects permission revocation and another tab disabling reminders", () => {
  permission = "granted";
  mount();
  permission = "denied";
  fireEvent(document, new Event("visibilitychange"));
  expect(screen.getByText("Blocked by browser")).toBeTruthy();
  localStorage.setItem("a13n-harness-ui.notifications.enabled", "false");
  fireEvent(
    window,
    new StorageEvent("storage", {
      key: "a13n-harness-ui.notifications.enabled",
    }),
  );
  expect(screen.queryByLabelText("Notification permission")).toBeNull();
});
it("retains a failed subscription as reconnect intent, not enabled delivery, and retries on reconnect", async () => {
  permission = "granted";
  writePreference("notifications.push-subscription", "stale-subscription");
  const transport = createTransport("fixture-key", vi.fn());
  vi.spyOn(push, "supportsPush").mockReturnValue(true);
  const enable = vi
    .spyOn(push, "enablePush")
    .mockRejectedValue(new Error("offline"));
  mount("/threads/thread-other", transport);
  expect(screen.getByText("Checking subscription…")).toBeTruthy();
  expect(screen.queryByLabelText("Notification permission")).toBeNull();
  expect(screen.queryByText("Enabled on this device")).toBeNull();
  await screen.findByText("Subscription needs attention");
  expect(push.pushSubscriptionId()).toBe("stale-subscription");
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findByText(event.notice!.brief)).toBeTruthy();
  expect(native).not.toHaveBeenCalled();
  expect(screen.getByText("Background alerts paused")).toBeTruthy();
  let finish!: () => void;
  enable.mockImplementation(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  fireEvent(window, new Event("online"));
  expect(screen.getByText("Checking subscription…")).toBeTruthy();
  // The previous error is not proof that this in-flight reconciliation failed.
  expect(screen.queryByLabelText("Notification permission")).toBeNull();
  await act(async () => finish());
  await screen.findByText("Enabled on this device");
  expect(screen.queryByLabelText("Notification permission")).toBeNull();
  expect(enable).toHaveBeenCalledTimes(2);
  expect(screen.queryByText(/could not be synchronized/)).toBeNull();
  transport.close();
});

it("marks a rejected background test as needing attention instead of claiming enabled delivery", async () => {
  permission = "granted";
  writePreference("notifications.push-subscription", "subscription-one");
  const transport = createTransport("fixture-key", vi.fn());
  vi.spyOn(push, "enablePush").mockResolvedValue();
  vi.spyOn(push, "testPush").mockRejectedValue(
    new Error("Reconnect background notifications"),
  );
  mount("/settings#notifications", transport);
  await screen.findByText("Enabled on this device");
  fireEvent.click(
    screen.getByRole("button", { name: "Send test notification" }),
  );
  await screen.findByText("Subscription needs attention");
  expect(screen.getByRole("alert").textContent).toContain("Reconnect");
  transport.close();
});

it("uses real capabilities in the installed iPad app without blocking permission on a platform hint", async () => {
  vi.stubGlobal("navigator", {
    userAgent: "iPad",
    standalone: true,
    serviceWorker: {},
  });
  vi.stubGlobal("PushManager", function () {});
  expect(notificationPermission()).toBe("default");
  const transport = createTransport("fixture-key", vi.fn());
  const enable = vi.spyOn(push, "enablePush").mockImplementation(async () => {
    permission = "granted";
    writePreference("notifications.push-subscription", "ipad-subscription");
  });
  mount("/settings#notifications", transport);
  expect(enable).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Enable alerts" }));
  await screen.findByText("Enabled on this device");
  expect(enable).toHaveBeenCalledWith(transport);
  transport.close();
});

it("suppresses current-thread suspended notices but retains other-thread notices regardless of opt-in", async () => {
  writePreference("notifications.enabled", "false");
  vi.mocked(document.hasFocus).mockReturnValue(true);
  event = notice("current", "suspended");
  mount();
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText(event.notice!.brief)).toBeNull();
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText(event.notice!.brief)).toBeNull();
  event = {
    ...notice("unvisited", "suspended"),
    root_thread_id: "never-visited",
  };
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.getAllByText(event.notice!.brief)).toHaveLength(1);
  fireEvent.click(screen.getAllByRole("button", { name: "Open chat" })[0]);
  expect(await screen.findByText("/threads/never-visited")).toBeTruthy();
  expect(native).not.toHaveBeenCalled();
});

it("does not synthesize history and deduplicates receipts only within an epoch", () => {
  mount("/settings#notifications");
  expect(screen.queryByText(event.notice!.brief)).toBeNull();
  fireEvent.click(screen.getByText("Emit"));
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.getAllByText(event.notice!.brief)).toHaveLength(1);
  event = { ...event, epoch: "epoch-2" };
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.getAllByText(event.notice!.brief)).toHaveLength(2);
});

it("has no permission-only setup or local test fallback without Push support", () => {
  vi.spyOn(push, "supportsPush").mockReturnValue(false);
  permission = "granted";
  mount("/threads/thread-other");
  expect(screen.getByText("Unavailable here")).toBeTruthy();
  expect(
    screen
      .getByRole("button", { name: "Send test notification" })
      .hasAttribute("disabled"),
  ).toBe(true);
  expect(screen.queryByRole("button", { name: "Enable alerts" })).toBeNull();
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.getByText(event.notice!.brief)).toBeTruthy();
  expect(native).not.toHaveBeenCalled();
  expect(request).not.toHaveBeenCalled();
});

it("pulses visible pages immediately and every twelve minutes, coalesces waits, and stops on hide or unmount", async () => {
  permission = "granted";
  writePreference("notifications.push-subscription", "subscription-one");
  vi.spyOn(push, "enablePush").mockResolvedValue();
  const transport = createTransport("fixture-key", vi.fn());
  vi.useFakeTimers();
  const view = mount("/settings#notifications", transport);
  await act(async () => {});
  expect(screen.getByText("Enabled on this device")).toBeTruthy();
  const activity = vi.mocked(push.reportPushActivity);
  expect(activity).toHaveBeenCalled();
  activity.mockClear();
  await act(async () => vi.advanceTimersByTime(60_000));
  expect(activity).not.toHaveBeenCalled();
  await act(async () => vi.advanceTimersByTime(11 * 60_000));
  expect(activity).toHaveBeenCalledOnce();
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  fireEvent(document, new Event("visibilitychange"));
  await act(async () => vi.advanceTimersByTime(2 * 12 * 60_000));
  expect(activity).toHaveBeenCalledOnce();
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  await act(async () => fireEvent(document, new Event("visibilitychange")));
  expect(activity.mock.calls.length).toBeGreaterThan(1);
  activity.mockClear();
  let finish!: () => void;
  activity.mockImplementation(
    () =>
      new Promise<number | undefined>((resolve) => {
        finish = () => resolve(undefined);
      }),
  );
  await act(async () => vi.advanceTimersByTime(12 * 60_000));
  await act(async () => vi.advanceTimersByTime(2 * 12 * 60_000));
  expect(activity).toHaveBeenCalledOnce();
  const signal = activity.mock.calls[0][1];
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
  fireEvent(document, new Event("visibilitychange"));
  expect(signal.aborted).toBe(true);
  view.unmount();
  await act(async () => finish());
  await act(async () => vi.advanceTimersByTime(2 * 12 * 60_000));
  expect(activity).toHaveBeenCalledOnce();
  transport.close();
});

it("schedules the next heartbeat from the reported due time after lock wait and latency", async () => {
  permission = "granted";
  writePreference("notifications.push-subscription", "subscription-one");
  vi.spyOn(push, "enablePush").mockResolvedValue();
  const transport = createTransport("fixture-key", vi.fn());
  const activity = vi.mocked(push.reportPushActivity);
  vi.useFakeTimers();
  activity.mockImplementation(async () => {
    await new Promise((resolve) => setTimeout(resolve, 200));
    const nextAt = Date.now() + push.pushActivityInterval;
    await new Promise((resolve) => setTimeout(resolve, 300));
    return nextAt;
  });
  const view = mount("/settings#notifications", transport);
  try {
    await act(async () => {});
    expect(activity).toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTimeAsync(500));
    activity.mockClear();
    await act(async () =>
      vi.advanceTimersByTimeAsync(push.pushActivityInterval - 301),
    );
    expect(activity).not.toHaveBeenCalled();
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(activity).toHaveBeenCalledOnce();
  } finally {
    view.unmount();
    transport.close();
  }
});

it("uses the current route without replaying suppressed completion after navigation", () => {
  mount("/threads/thread-1?compose=1");
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText(event.notice!.brief)).toBeNull();
  fireEvent.click(screen.getByRole("link", { name: "Other thread" }));
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText(event.notice!.brief)).toBeNull();
  event = notice("new-receipt");
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.getAllByText(event.notice!.brief)).toHaveLength(1);
  fireEvent.click(screen.getByRole("link", { name: "Current thread" }));
  event = notice("another-receipt");
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.getAllByText(event.notice!.brief)).toHaveLength(1);
});

it.each([
  ["goal_verified", "Goal verified by the Agent"],
  ["goal_incomplete", "Goal not verified"],
] as const)(
  "presents %s from the receipt, not the currently cached Goal",
  async (status, title) => {
    queries.setQueryData(["thread", "thread-1", "detail"], {
      thread: { title: "UI polish", goal: { status: "working" } },
    });
    mount("/threads/thread-other");
    event = notice("goal-receipt", status);
    fireEvent.click(screen.getByText("Emit"));
    expect(await screen.findByText(`${title} - UI polish`)).toBeTruthy();
    expect(screen.queryByText("Task completed - UI polish")).toBeNull();
  },
);

function botMessage(id: string): Schema<"SummaryInvalidation"> {
  const event = notice("same-bot-receipt");
  return {
    ...event,
    root_thread_id: "thread_bot",
    thread_id: "thread_bot",
    notice: { ...event.notice!, message_id: id, brief: `Message ${id}` },
  };
}

it("presents distinct Bot messages from one run and opens the Bot conversation", async () => {
  mount("/settings/notifications");
  event = botMessage("one");
  fireEvent.click(screen.getByText("Emit"));
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findAllByText("New message from Bot")).toHaveLength(1);
  event = botMessage("two");
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findAllByText("New message from Bot")).toHaveLength(2);
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(screen.getAllByText("Bot 给你发了消息")).toHaveLength(2);
  fireEvent.click(screen.getAllByRole("button", { name: "查看消息" })[0]);
  expect(screen.getByText("/bot")).toBeTruthy();
  await act(() => i18n.changeLanguage("en"));
});

it("suppresses viewed Bot messages on /bot without hiding other-thread completion or replaying after navigation", async () => {
  mount("/bot");
  const viewed = botMessage("viewed");
  event = viewed;
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText("New message from Bot")).toBeNull();
  event = notice("other-thread-completion");
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findByText("Task completed - UI polish")).toBeTruthy();
  fireEvent.click(screen.getByText("Other thread"));
  event = viewed;
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText("New message from Bot")).toBeNull();
  event = botMessage("after-navigation");
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findAllByText("New message from Bot")).toHaveLength(1);
});

it("suppresses a viewed Bot completed operation notice", () => {
  mount("/bot");
  event = {
    ...notice(`bot-completed`, "completed"),
    root_thread_id: "thread_bot",
    thread_id: "thread_bot",
  };
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText(event.notice!.brief)).toBeNull();
});

it("persists Bot-only scope, filters ordinary notices and keeps Bot attention", async () => {
  mount("/settings/notifications");
  fireEvent.click(screen.getByRole("button", { name: "Bot only" }));
  expect(localStorage.getItem("a13n-harness-ui.notifications.scope")).toBe(
    "bot",
  );
  event = notice("filtered-failure", "failed");
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText("Task failed - UI polish")).toBeNull();
  event = {
    ...notice("bot-attention", "suspended"),
    root_thread_id: "thread_bot",
  };
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findByText("Bot needs your response")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "All" }));
  event = notice("all-failure", "failed");
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findByText("Task failed - UI polish")).toBeTruthy();
});

it("filters by originating browser within a shared conversation and consumes suppressed notices", async () => {
  const own = "browser_" + "a".repeat(32);
  writePreference("notifications.browser-id", own);
  mount("/settings/notifications");
  fireEvent.click(screen.getByRole("button", { name: "My runs only" }));
  for (const origin of [null, "browser_" + "b".repeat(32)]) {
    event = notice("foreign-" + origin, "failed");
    event.notice!.origin_browser_id = origin;
    fireEvent.click(screen.getByText("Emit"));
    expect(screen.queryByText("Task failed - UI polish")).toBeNull();
  }
  fireEvent.click(screen.getByRole("button", { name: "Entire workspace" }));
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText("Task failed - UI polish")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "My runs only" }));
  event = notice("own", "failed");
  event.notice!.origin_browser_id = own;
  fireEvent.click(screen.getByText("Emit"));
  expect(await screen.findByText("Task failed - UI polish")).toBeTruthy();
});

it("combines Inbox-only notifications with the originating browser", async () => {
  const own = "browser_" + "a".repeat(32);
  writePreference("notifications.browser-id", own);
  writePreference("notifications.audience", "mine");
  writePreference("notifications.scope", "inbox");
  mount("/settings/notifications");
  event = notice("own");
  event.notice!.origin_browser_id = own;
  fireEvent.click(screen.getByText("Emit"));
  expect(screen.queryByText("Task completed - UI polish")).toBeNull();
  for (const [itemId, origin] of [
    ["external", null],
    ["mine", own],
  ] as const) {
    event = {
      ...notice(),
      kind: "inbox",
      notice: null,
      inbox: {
        item_id: itemId,
        origin_browser_id: origin,
        kind: "result",
        title: itemId,
        brief: "Inbox " + itemId,
      },
    };
    fireEvent.click(screen.getByText("Emit"));
  }
  expect(await screen.findByText("Inbox mine")).toBeTruthy();
  expect(screen.queryByText("Inbox external")).toBeNull();
});

it("restores scope across reload and synchronizes existing push on scope and language changes", async () => {
  permission = "granted";
  writePreference("notifications.scope", "bot");
  writePreference("notifications.push-subscription", "subscription-one");
  const enable = vi.spyOn(push, "enablePush").mockResolvedValue();
  mount("/settings/notifications", createTransport("fixture-key", vi.fn()));
  expect(
    screen
      .getByRole("button", { name: "Bot only" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  await waitFor(() =>
    expect(enable).toHaveBeenCalledWith(expect.anything(), false),
  );
  enable.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "All" }));
  await waitFor(() => expect(enable).toHaveBeenCalledOnce());
  enable.mockClear();
  await act(() => i18n.changeLanguage("zh-CN"));
  await waitFor(() => expect(enable).toHaveBeenCalledOnce());
  await act(() => i18n.changeLanguage("en"));
});

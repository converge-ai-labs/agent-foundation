// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { i18n } from "./i18n";
import { createTransport } from "./transport/client";
import { TransportContext } from "./transport/context";
import { VoiceIndicator, VoicePage, VoiceProvider } from "./voice";
import type { VoiceState } from "./voice-session";

const voice = vi.hoisted(() => ({
  state: { status: "idle", error: "", snapshot: null } as VoiceState,
  listeners: new Set<() => void>(),
  start: vi.fn(),
  stop: vi.fn(),
}));
vi.mock("./voice-session", () => ({
  VoiceSession: class {
    start = voice.start;
    stop = voice.stop;
    getSnapshot = () => voice.state;
    subscribe = (listener: () => void) => {
      voice.listeners.add(listener);
      return () => voice.listeners.delete(listener);
    };
  },
}));
function publish(patch: Partial<VoiceState>) {
  voice.state = { ...voice.state, ...patch };
  voice.listeners.forEach((listener) => listener());
}
beforeEach(() => {
  voice.state = { status: "idle", error: "", snapshot: null };
  voice.listeners.clear();
  voice.start
    .mockReset()
    .mockImplementation(async () => publish({ status: "starting", error: "" }));
  voice.stop
    .mockReset()
    .mockImplementation(() => publish({ status: "idle", error: "" }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
function Workspace() {
  const location = useLocation();
  return (
    <>
      <h1>Workspace</h1>
      <p>{location.pathname}</p>
      <Link to="/live">Live</Link>
      <VoiceIndicator />
    </>
  );
}
function mount(enabled = true, response?: () => Promise<Response>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      response ??
        (async () =>
          new Response(JSON.stringify({ enabled }), {
            headers: { "Content-Type": "application/json" },
          })),
    ),
  );
  const transport = createTransport("test", vi.fn());
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <TransportContext.Provider value={transport}>
        <MemoryRouter initialEntries={["/threads/thread-example"]}>
          <VoiceProvider>
            <Routes>
              <Route path="/" element={<Workspace />} />
              <Route path="/threads/:id" element={<Workspace />} />
              <Route path="/live" element={<VoicePage />} />
            </Routes>
          </VoiceProvider>
        </MemoryRouter>
      </TransportContext.Provider>
    </QueryClientProvider>,
  );
  return client;
}

async function startFromLivePage() {
  fireEvent.click(screen.getByRole("link", { name: "Live" }));
  const start = await screen.findByRole("button", { name: "Start voice" });
  await waitFor(() => expect(start.hasAttribute("disabled")).toBe(false));
  expect(voice.start).not.toHaveBeenCalled();
  fireEvent.click(start);
  fireEvent.click(screen.getByRole("link", { name: "Workspace" }));
}

it("starts voice on the Live page, retains the call on navigation, and hides pending captions after stop", async () => {
  mount();
  await startFromLivePage();
  expect(voice.start).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("button", { name: "Stop voice" })).toBeTruthy();
  act(() =>
    publish({
      status: "active",
      snapshot: {
        status: "active",
        enabled: true,
        user_text: "My question",
        assistant_text: "My answer",
        transcript: [],
      },
    }),
  );
  fireEvent.click(screen.getByRole("link", { name: "Open Live chat" }));
  expect(
    await screen.findByRole("heading", { name: "Live chat" }),
  ).toBeTruthy();
  expect(screen.getByRole("status").textContent).toBe("Connected");
  expect(screen.getByText("You")).toBeTruthy();
  expect(screen.getByText("Assistant")).toBeTruthy();
  expect(screen.getByText("My question")).toBeTruthy();
  expect(screen.getByText("My answer")).toBeTruthy();
  expect(voice.start).toHaveBeenCalledTimes(1);
  expect(voice.stop).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Stop voice" }));
  expect(voice.stop).toHaveBeenCalledTimes(1);
  expect(screen.queryByText("My question")).toBeNull();
  expect(screen.queryByText("My answer")).toBeNull();
});

it("shows workspace connection errors and allows explicit retry or startup cancellation", async () => {
  mount();
  await startFromLivePage();
  act(() =>
    publish({ status: "failed", error: "Microphone permission denied" }),
  );
  expect(screen.getByRole("alert").textContent).toBe(
    "Microphone permission denied",
  );
  expect(voice.start).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Retry voice" }));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(voice.start).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: "Stop voice" }));
  expect(voice.stop).toHaveBeenCalledTimes(1);
});

it("hides workspace voice controls when settings are disabled", async () => {
  const client = mount(false, undefined);
  await waitFor(() => expect(client.isFetching()).toBe(0));
  expect(client.getQueryState(["voice-status"])?.status).toBe("success");
  expect(screen.queryByRole("button", { name: "Start voice" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Set up voice" })).toBeNull();
  expect(voice.start).not.toHaveBeenCalled();
});

it("retains Stop when Live is disabled during an active call", async () => {
  const client = mount();
  act(() => {
    publish({ status: "active" });
    client.setQueryData(["voice-status"], { enabled: false });
  });
  await waitFor(() =>
    expect(client.getQueryData(["voice-status"])).toEqual({ enabled: false }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Stop voice" }));
  expect(voice.stop).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole("button", { name: "Start voice" })).toBeNull();
  expect(screen.queryByRole("link", { name: "Open Live chat" })).toBeNull();
});

it("changes language during a call without restarting it or changing captions", async () => {
  mount();
  await startFromLivePage();
  act(() =>
    publish({
      status: "active",
      snapshot: {
        status: "active",
        enabled: true,
        user_text: "Original caption",
        transcript: [],
      },
    }),
  );
  fireEvent.click(screen.getByRole("link", { name: "Open Live chat" }));
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(screen.getByRole("button", { name: "停止语音" })).toBeTruthy();
  expect(screen.getByText("Original caption")).toBeTruthy();
  expect(voice.start).toHaveBeenCalledTimes(1);
  expect(voice.stop).not.toHaveBeenCalled();
  await act(async () => {
    await i18n.changeLanguage("en");
  });
});

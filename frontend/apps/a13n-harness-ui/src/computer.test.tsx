// @vitest-environment jsdom
import { useState, type ReactNode } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ComputerNavigation, ComputerPage } from "./computer";
import { ComputerFields } from "./configuration/computer-fields";
import { DesktopRuntimeReadiness } from "./configuration/desktop-runtime-readiness";
import { readDocument } from "./configuration/documents";
import { ThreadDraft } from "./conversations/draft";
import { createTransport } from "./transport/client";
import { TransportContext } from "./transport/context";

vi.mock("./conversations/conversation", () => ({
  Conversation: ({ publication }: { publication: { composer: ReactNode } }) =>
    publication.composer,
}));
vi.mock("./conversations/composer", () => ({
  Composer: ({
    runBlock,
    queuedInput,
  }: {
    runBlock: { message: string } | null;
    queuedInput: { pending: boolean; locked: boolean; submit: () => void };
  }) => (
    <>
      {runBlock?.message}
      <button
        disabled={queuedInput.pending || queuedInput.locked}
        onClick={queuedInput.submit}
      >
        Send
      </button>
    </>
  ),
  useDraft: () => draft,
}));

const model = {
  id: "model-gemini-4-live",
  route: "google-gemini:gemini-4-live",
  name: "Gemini Live",
  provider: "google",
};
const target = {
  target_id: "display-1",
  name: "Main display",
  width: 100,
  height: 100,
};
const secondTarget = {
  ...target,
  target_id: "display-2",
  name: "Second display",
};
const state = {
  type: "state",
  mode: "guide",
  target_id: target.target_id,
  share_epoch: 0,
  yielded: false,
  native_overlay: false,
  native_requested: false,
  input_rate: 16000,
  output_rate: 24000,
  audio_output: true,
};
const calls = vi.fn();
let inputReady: boolean;
let observeReady: boolean;
let harnessAvailable: boolean | undefined;
let draft: ThreadDraft;

class Socket {
  static OPEN = 1;
  static current?: Socket;
  readyState = Socket.OPEN;
  onopen?: () => void;
  onmessage?: (event: MessageEvent) => void;
  send = vi.fn();
  close = vi.fn();
  constructor() {
    Socket.current = this;
  }
  receive(message: object) {
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(message) }),
    );
  }
}

beforeEach(() => {
  inputReady = false;
  observeReady = true;
  harnessAvailable = undefined;
  draft = new ThreadDraft();
  calls.mockClear();
  Socket.current = undefined;
  vi.stubGlobal("WebSocket", Socket);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      calls(
        request.method,
        path,
        request.method === "POST" ? await request.json() : null,
      );
      const data =
        path === "/api/computer"
          ? {
              has_thread: false,
              active: false,
              configuration: { enabled: true, model: model.id },
              harness_available: harnessAvailable,
              models: [model],
              google_key_source: "GEMINI_API_KEY",
            }
          : path === "/api/computer/quick-model"
            ? model
            : path === "/api/envd"
              ? {
                  computer_use: true,
                  computer_use_allowed: true,
                  macos_settings: true,
                  installed: true,
                  phase: "idle",
                  desktop_targets: [target, secondTarget],
                  readiness: [
                    {
                      profile_id: "environment-desktop",
                      ready: observeReady && inputReady,
                      observe_ready: observeReady,
                      input_ready: inputReady,
                    },
                  ],
                }
              : path === "/api/envd/start"
                ? { ready: true }
                : null;
      return data == null
        ? new Response(null, { status: 204 })
        : Response.json(data);
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function mount(path: string, view: ReactNode) {
  const transport = createTransport("test-key", vi.fn());
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <TransportContext value={transport}>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path={path} element={view} />
          </Routes>
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  return client;
}

it("unlocks Guide without input permission and starts text-first with a live overlay", async () => {
  mount(
    "/computer",
    <>
      <ComputerNavigation />
      <ComputerPage
        profile={{ display_name: "Tester", color: "" }}
        unauthorized={vi.fn()}
      />
    </>,
  );
  expect(await screen.findByRole("link", { name: "Computer" })).toBeTruthy();
  const start = await screen.findByRole("button", { name: "Start" });
  await waitFor(() =>
    expect((start as HTMLButtonElement).disabled).toBe(false),
  );
  expect(
    (
      screen.getByRole("button", {
        name: "Control",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  const send = screen.getByRole<HTMLButtonElement>("button", { name: "Send" });
  const prompt = draft.doc.getText("text");
  prompt.insert(0, "Point out the chart.");
  expect(send.disabled).toBe(false);
  fireEvent.click(send);
  expect(send.disabled).toBe(true);
  expect(prompt.toString()).toBe("Point out the chart.");
  const socket = Socket.current!;
  act(() => socket.onopen?.());
  expect(socket.send.mock.calls.map(([json]) => JSON.parse(json))).toEqual([
    { api_key: "test-key" },
    {
      type: "start",
      target_id: "display-1",
      mode: "guide",
      native_overlay: false,
    },
  ]);
  act(() => {
    prompt.insert(prompt.length, " Unsaved edit.");
    socket.receive({ ...state, yielded: true, native_requested: true });
    socket.receive({ ...state, yielded: true, native_requested: true });
    socket.receive({
      type: "preview",
      target_id: target.target_id,
      share_epoch: 0,
      frame: { ...target, share_epoch: 0, jpeg: "AAAA" },
    });
    socket.receive({
      type: "overlay",
      snapshot: {
        target: { target_id: target.target_id, share_epoch: 0 },
        items: [
          {
            id: "hint",
            kind: "label",
            x: 100,
            y: 200,
            text: "Select this panel",
          },
        ],
      },
    });
  });
  expect(screen.getByText("Yielded")).toBeTruthy();
  const textFrames = socket.send.mock.calls
    .map(([json]) => JSON.parse(json))
    .filter((message) => message.type === "text");
  expect(textFrames).toEqual([{ type: "text", text: "Point out the chart." }]);
  expect(prompt.toString()).toBe(" Unsaved edit.");
  expect(screen.getByAltText("Live desktop frame")).toBeTruthy();
  expect(screen.getByText("Select this panel")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Mic" }).getAttribute("aria-pressed"),
  ).toBe("false");
  expect(screen.getByText("Unavailable")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Native overlay" }));
  expect(socket.send).toHaveBeenLastCalledWith(
    '{"type":"switch","native_overlay":false}',
  );
  fireEvent.change(screen.getByLabelText("Display"), {
    target: { value: secondTarget.target_id },
  });
  expect(socket.send).toHaveBeenLastCalledWith(
    '{"type":"switch","target_id":"display-2"}',
  );
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(socket.send).toHaveBeenLastCalledWith('{"type":"stop"}');
});

it("keeps the draft after a failed start and does not replay it after a manual restart", async () => {
  mount(
    "/computer",
    <ComputerPage
      profile={{ display_name: "Tester", color: "" }}
      unauthorized={vi.fn()}
    />,
  );
  const send = screen.getByRole<HTMLButtonElement>("button", { name: "Send" });
  expect(send.disabled).toBe(true);
  const prompt = draft.doc.getText("text");
  prompt.insert(0, "Keep this draft.");
  await waitFor(() => expect(send.disabled).toBe(false));
  fireEvent.click(send);
  const failed = Socket.current!;
  act(() => {
    failed.onopen?.();
    failed.receive({ type: "failed", message: "Could not start." });
  });
  expect(prompt.toString()).toBe("Keep this draft.");
  fireEvent.click(screen.getByRole("button", { name: "Start" }));
  const retry = Socket.current!;
  expect(retry).not.toBe(failed);
  act(() => {
    retry.onopen?.();
    retry.receive(state);
  });
  expect(retry.send.mock.calls).toHaveLength(2);
  expect(prompt.toString()).toBe("Keep this draft.");
  fireEvent.click(send);
  expect(retry.send).toHaveBeenLastCalledWith(
    '{"type":"text","text":"Keep this draft."}',
  );
  expect(prompt.toString()).toBe("");
});

it("drops preview and nested overlay frames from earlier shares of the same display", async () => {
  mount(
    "/computer",
    <ComputerPage
      profile={{ display_name: "Tester", color: "" }}
      unauthorized={vi.fn()}
    />,
  );
  const start = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Start",
  });
  await waitFor(() => expect(start.disabled).toBe(false));
  fireEvent.click(start);
  const socket = Socket.current!;
  const preview = (epoch: number, jpeg: string) => ({
    type: "preview",
    target_id: target.target_id,
    share_epoch: epoch,
    frame: { ...target, share_epoch: epoch, jpeg },
  });
  const overlay = (
    epoch: number,
    text: string,
    target_id = target.target_id,
  ) => ({
    type: "overlay",
    snapshot: {
      target: { target_id, share_epoch: epoch },
      items: [{ id: "mark", kind: "label", x: 100, y: 200, text }],
    },
  });
  act(() => {
    socket.onopen?.();
    socket.receive(state);
    socket.receive(preview(0, "AAAA"));
    socket.receive(overlay(0, "First share"));
  });
  expect(screen.getByText("First share")).toBeTruthy();
  act(() => {
    socket.receive({
      ...state,
      target_id: secondTarget.target_id,
      share_epoch: 1,
    });
    socket.receive({ ...state, share_epoch: 2 });
    socket.receive(preview(2, "BBBB"));
    socket.receive(overlay(2, "Current share"));
    socket.receive(preview(0, "AAAA"));
    socket.receive({ ...preview(2, "AAAA"), frame: preview(0, "AAAA").frame });
    socket.receive(overlay(0, "Stale overlay"));
    socket.receive(overlay(2, "Wrong display", secondTarget.target_id));
    socket.receive({
      type: "preview",
      ...{ target_id: target.target_id, share_epoch: 0 },
      frame: null,
    });
  });
  expect(screen.getByAltText("Live desktop frame").getAttribute("src")).toBe(
    "data:image/jpeg;base64,BBBB",
  );
  expect(screen.getByText("Current share")).toBeTruthy();
  expect(screen.queryByText("Stale overlay")).toBeNull();
  expect(screen.queryByText("Wrong display")).toBeNull();
});

it("does not start the workbench on an unavailable Harness, even when desktop permissions are ready", async () => {
  harnessAvailable = false;
  inputReady = true;
  mount(
    "/computer",
    <ComputerPage
      profile={{ display_name: "Tester", color: "" }}
      unauthorized={vi.fn()}
    />,
  );
  await screen.findByText(
    "Live Computer requires an updated a13n-harness runtime.",
  );
  const start = screen.getByRole<HTMLButtonElement>("button", {
    name: "Start",
  });
  expect(start.disabled).toBe(true);
  fireEvent.click(start);
  expect(Socket.current).toBeUndefined();
  expect(screen.queryByText("Desktop preview")).toBeNull();
});

it.each([false, true])(
  "keeps Computer settings disable-only on an unavailable Harness (enabled=%s)",
  async (enabled) => {
    harnessAvailable = false;
    function Draft() {
      const [source, set] = useState(
        `schema_version: "1"\nwebui: {computer: {enabled: ${enabled}}}\n`,
      );
      return <ComputerFields source={source} onChange={set} />;
    }
    mount("/settings/computer", <Draft />);
    await screen.findByText(
      "Live Computer requires an updated a13n-harness runtime.",
    );
    const toggle = screen.getByRole("switch", { name: "Enable Live Computer" });
    expect(toggle.getAttribute("aria-disabled") === "true").toBe(!enabled);
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect(toggle.getAttribute("aria-disabled")).toBe("true");
  },
);

it("updates a single root draft and selects the quick-added Model in Computer settings", async () => {
  function Draft() {
    const [source, set] = useState('schema_version: "1"\n');
    return (
      <>
        <DesktopRuntimeReadiness />
        <ComputerFields source={source} onChange={set} />
        <pre data-testid="draft">{source}</pre>
      </>
    );
  }
  mount("/settings/computer", <Draft />);
  fireEvent.click(screen.getByRole("switch", { name: "Enable Live Computer" }));
  const document = () =>
    readDocument(screen.getByTestId("draft").textContent ?? "");
  expect(document()?.getIn(["webui", "computer", "enabled"])).toBe(true);
  expect(document()?.getIn(["envd", "computer_use"])).toBe(true);
  await screen.findByText("Uses the host credential GEMINI_API_KEY.");
  fireEvent.click(screen.getByRole("button", { name: "Quick add" }));
  await waitFor(() =>
    expect(document()?.getIn(["webui", "computer", "model"])).toBe(model.id),
  );
  const readiness = screen.getByRole("heading", { name: "Desktop readiness" })
    .parentElement!.parentElement!;
  fireEvent.click(
    within(readiness).getByRole("button", { name: "Open System Settings" }),
  );
  await waitFor(() =>
    expect(calls).toHaveBeenCalledWith("POST", "/api/envd/macos-settings", {
      pane: "accessibility",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Re-check" }));
  await waitFor(() =>
    expect(calls).toHaveBeenCalledWith("POST", "/api/envd/start", {
      computer_use: true,
    }),
  );
});

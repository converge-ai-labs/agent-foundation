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
    queuedInput: { submit: () => void };
  }) => runBlock?.message ?? <button onClick={queuedInput.submit}>Send</button>,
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
const calls = vi.fn();
let inputReady: boolean;
let observeReady: boolean;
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
                  desktop_targets: [target],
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
  expect(
    screen.getByText("Start Live Computer to send instructions."),
  ).toBeTruthy();
  fireEvent.click(start);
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
    socket.receive({
      type: "state",
      target_id: "display-1",
      mode: "guide",
      yielded: true,
      input_rate: 16000,
      output_rate: 24000,
      audio_output: true,
    });
    socket.receive({ type: "preview", frame: { ...target, jpeg: "AAAA" } });
    socket.receive({
      type: "overlay",
      snapshot: {
        target_id: "display-1",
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
  const prompt = draft.doc.getText("text");
  prompt.insert(0, "Point out the chart.");
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(socket.send).toHaveBeenLastCalledWith(
    '{"type":"text","text":"Point out the chart."}',
  );
  expect(prompt.toString()).toBe("");
  expect(screen.getByAltText("Live desktop frame")).toBeTruthy();
  expect(screen.getByText("Select this panel")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Mic" }).getAttribute("aria-pressed"),
  ).toBe("false");
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(socket.send).toHaveBeenLastCalledWith('{"type":"stop"}');
});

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

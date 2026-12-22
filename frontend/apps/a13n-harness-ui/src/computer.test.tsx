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
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ComputerNavigation, ComputerPage } from "./computer";
import { ComputerFields } from "./configuration/computer-fields";
import { DesktopRuntimeReadiness } from "./configuration/desktop-runtime-readiness";
import { readDocument } from "./configuration/documents";
import { ThreadDraft } from "./conversations/draft";
import { createTransport, type Schema } from "./transport/client";
import { TransportContext } from "./transport/context";

vi.mock("./conversations/conversation", () => ({
  Conversation: ({
    publication,
  }: {
    publication: {
      composer: ReactNode;
      liveBlocks: { id: string; text: string; name?: string }[];
    };
  }) => (
    <>
      <section aria-label="Transcript">
        {publication.liveBlocks.map(({ id, text, name }) => (
          <p key={id}>{name ?? text}</p>
        ))}
      </section>
      {publication.composer}
    </>
  ),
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
  name: "Gemini 4 Live",
  provider: "google",
  supports_live_screen: true,
  supports_thinking: true,
  supports_audio_output: true,
};
const openaiModel = {
  id: "model-gpt-realtime",
  route: "openai:gpt-realtime",
  name: "GPT Realtime",
  provider: "openai",
  supports_live_screen: false,
  supports_thinking: false,
  supports_audio_output: true,
};
const presets: Schema<"ComputerQuickModelPreset">[] = [
  {
    id: "gemini-4-live",
    name: "Gemini 4 Live",
    route: "google-gemini:gemini-4-live",
    provider: "google",
    default_base_url: "https://generativelanguage.googleapis.com",
    recommended: true,
    supports_live_screen: true,
    supports_thinking: true,
    supports_audio_output: true,
    existing_model_id: null,
    credential_source: "env",
    credential_hint: "GEMINI_API_KEY",
    reusable_base_url: null,
  },
  {
    id: "gpt-realtime",
    name: "GPT Realtime",
    route: "openai:gpt-realtime",
    provider: "openai",
    default_base_url: "https://api.openai.com/v1",
    recommended: false,
    supports_live_screen: false,
    supports_thinking: false,
    supports_audio_output: true,
    existing_model_id: null,
    credential_source: "none",
    credential_hint: null,
    reusable_base_url: null,
  },
  {
    id: "gpt-realtime-2.1",
    name: "GPT Realtime 2.1",
    route: "openai:gpt-realtime-2.1",
    provider: "openai",
    default_base_url: "https://api.openai.com/v1",
    recommended: false,
    supports_live_screen: false,
    supports_thinking: false,
    supports_audio_output: true,
    existing_model_id: null,
    credential_source: "none",
    credential_hint: null,
    reusable_base_url: null,
  },
  {
    id: "gpt-live-1",
    name: "GPT Live 1",
    route: "openai:gpt-live-1",
    provider: "openai",
    default_base_url: "https://api.openai.com/v1",
    recommended: false,
    supports_live_screen: false,
    supports_thinking: true,
    supports_audio_output: true,
    existing_model_id: null,
    credential_source: "none",
    credential_hint: null,
    reusable_base_url: null,
  },
];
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
  input_rate: 16000,
  output_rate: 24000,
  audio_output: true,
};
const calls = vi.fn();
let inputReady: boolean;
let observeReady: boolean;
let harnessAvailable: boolean | undefined;
let computerModels = [model];
let computerPresets = presets;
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
  computerModels = [model];
  computerPresets = presets;
  draft = new ThreadDraft();
  calls.mockClear();
  Socket.current = undefined;
  vi.stubGlobal("WebSocket", Socket);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      const body = request.method === "POST" ? await request.json() : null;
      calls(request.method, path, body);
      const data =
        path === "/api/computer"
          ? {
              has_thread: false,
              active: false,
              configuration: { enabled: true, model: model.id },
              harness_available: harnessAvailable,
              models: computerModels,
              presets: computerPresets,
              google_key_source: "GEMINI_API_KEY",
            }
          : path === "/api/computer/quick-model"
            ? body?.preset === "gpt-realtime"
              ? openaiModel
              : model
            : path === "/api/auth/keys"
              ? [{ credential_ref: "key-saved-openai" }]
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

it("unlocks Guide without input permission and starts text-first into the transcript", async () => {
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
    },
  ]);
  act(() => {
    prompt.insert(prompt.length, " Unsaved edit.");
    socket.receive({ ...state, yielded: true });
    socket.receive({ ...state, yielded: true });
    const timing = {
      started_at: "2026-12-16T02:30:00Z",
      first_stream_id: "1-1",
      last_stream_id: "1-1",
    };
    socket.receive({
      type: "display",
      reset: false,
      items: [
        {
          ...timing,
          id: "turn",
          ordinal: 1,
          kind: "text_message",
          state: "completed",
          content: { role: "assistant", text: "The chart is on the right." },
        },
        {
          ...timing,
          id: "tool",
          ordinal: 2,
          kind: "tool_call",
          state: "completed",
          content: {
            toolCallName: "computer_zoom",
            arguments: "{}",
            result: "Completed",
          },
        },
      ],
    });
  });
  expect(screen.getByText("Yielded")).toBeTruthy();
  const textFrames = socket.send.mock.calls
    .map(([json]) => JSON.parse(json))
    .filter((message) => message.type === "text");
  expect(textFrames).toEqual([{ type: "text", text: "Point out the chart." }]);
  expect(prompt.toString()).toBe(" Unsaved edit.");
  const transcript = within(screen.getByRole("region", { name: "Transcript" }));
  expect(transcript.getByText("The chart is on the right.")).toBeTruthy();
  expect(transcript.getByText("computer_zoom")).toBeTruthy();
  expect(screen.queryByText("Desktop preview")).toBeNull();
  expect(screen.queryByText("Native overlay active")).toBeNull();
  expect(
    screen.getByRole("button", { name: "Mic" }).getAttribute("aria-pressed"),
  ).toBe("false");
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

it("shows a read-only native indicator only while the local helper is active", async () => {
  inputReady = true;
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
  expect(screen.queryByText("Native overlay active")).toBeNull();
  fireEvent.click(start);
  const socket = Socket.current!;
  act(() => {
    socket.onopen?.();
    socket.receive({ ...state, mode: "control", native_overlay: true });
  });
  const toolbar = within(
    screen.getByRole("group", { name: "Desktop controls" }),
  );
  expect(toolbar.getByText("Native overlay active")).toBeTruthy();
  expect(toolbar.queryByRole("button", { name: /native overlay/i })).toBeNull();
  fireEvent.click(toolbar.getByRole("button", { name: "Yield control" }));
  expect(socket.send).toHaveBeenLastCalledWith('{"type":"yield"}');
  act(() => socket.receive({ ...state, yielded: true }));
  expect(toolbar.getByText("Yielded")).toBeTruthy();
  expect(toolbar.queryByText("Native overlay active")).toBeNull();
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

it("updates a single root draft and quick-adds models directly from the realtime model dropdown", async () => {
  computerModels = [];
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
  const user = userEvent.setup();
  const trigger = await screen.findByRole("combobox", {
    name: "Realtime model",
  });
  await waitFor(() =>
    expect((trigger as HTMLButtonElement).disabled).toBe(false),
  );
  await user.click(trigger);
  await user.click(
    await screen.findByRole("option", {
      name: /Gemini 4 Live/,
    }),
  );
  const dialog = await screen.findByRole("dialog", {
    name: "Add Gemini 4 Live",
  });
  await user.click(within(dialog).getByRole("button", { name: "Add model" }));
  await waitFor(() =>
    expect(calls).toHaveBeenCalledWith("POST", "/api/computer/quick-model", {
      preset: "gemini-4-live",
      base_url: null,
    }),
  );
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

it("prompts for an OpenAI key on quick add and hides thinking level for gpt-realtime", async () => {
  computerModels = [];
  function Draft() {
    const [source, set] = useState('schema_version: "1"\n');
    return (
      <>
        <ComputerFields source={source} onChange={set} />
        <pre data-testid="draft">{source}</pre>
      </>
    );
  }
  mount("/settings/computer", <Draft />);
  const user = userEvent.setup();
  const trigger = await screen.findByRole("combobox", {
    name: "Realtime model",
  });
  await waitFor(() =>
    expect((trigger as HTMLButtonElement).disabled).toBe(false),
  );
  await user.click(trigger);
  await user.click(await screen.findByText("GPT Realtime"));
  const dialog = await screen.findByRole("dialog", {
    name: "Add GPT Realtime",
  });
  computerModels = [openaiModel];
  fireEvent.change(within(dialog).getByLabelText("OpenAI API key"), {
    target: { value: "sk-test-openai" },
  });
  fireEvent.change(within(dialog).getByLabelText("Base URL (optional)"), {
    target: { value: "https://proxy.example.com/v1" },
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Add model" }));
  await waitFor(() =>
    expect(calls).toHaveBeenCalledWith("POST", "/api/computer/quick-model", {
      preset: "gpt-realtime",
      api_key: "sk-test-openai",
      base_url: "https://proxy.example.com/v1",
    }),
  );
  await waitFor(() =>
    expect(
      readDocument(screen.getByTestId("draft").textContent ?? "")?.getIn([
        "webui",
        "computer",
        "model",
      ]),
    ).toBe(openaiModel.id),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole("combobox", { name: "Thinking level" }),
    ).toBeNull(),
  );
  expect(screen.getByText("Uses on-demand screenshots.")).toBeTruthy();
});

it("sends base_url: null when the user clears a prefilled reusable Base URL", async () => {
  computerModels = [];
  computerPresets = presets.map((preset) =>
    preset.id === "gpt-live-1"
      ? {
          ...preset,
          credential_source: "existing_model",
          credential_hint: "Existing OpenAI",
          reusable_base_url: "https://proxy.example.com/v1",
        }
      : preset,
  );
  function Draft() {
    const [source, set] = useState('schema_version: "1"\n');
    return <ComputerFields source={source} onChange={set} />;
  }
  mount("/settings/computer", <Draft />);
  const user = userEvent.setup();
  const trigger = await screen.findByRole("combobox", {
    name: "Realtime model",
  });
  await waitFor(() =>
    expect((trigger as HTMLButtonElement).disabled).toBe(false),
  );
  await user.click(trigger);
  await user.click(await screen.findByText("GPT Live 1"));
  const dialog = await screen.findByRole("dialog", { name: "Add GPT Live 1" });
  const baseUrlInput = within(dialog).getByLabelText(
    "Base URL (optional)",
  ) as HTMLInputElement;
  expect(baseUrlInput.value).toBe("https://proxy.example.com/v1");
  fireEvent.change(baseUrlInput, { target: { value: "" } });
  await user.click(within(dialog).getByRole("button", { name: "Add model" }));
  await waitFor(() =>
    expect(calls).toHaveBeenCalledWith("POST", "/api/computer/quick-model", {
      preset: "gpt-live-1",
      base_url: null,
    }),
  );
});

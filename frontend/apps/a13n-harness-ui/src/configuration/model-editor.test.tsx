// @vitest-environment jsdom
import { useEffect, useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { parse } from "yaml";
import { MemoryRouter } from "react-router";
import { ModelEditor, ModelFields } from "./model-editor";
import { ResourceEditorTabs } from "./resource-editor-shell";
import { normalizeModelSourceForSave } from "./documents";
import { AddModelButton } from "./models";
import { i18n } from "../i18n";

const mocks = vi.hoisted(() => ({
  prepare: vi.fn(),
  accountReady: false,
  groups: [] as {
    id: string;
    name: string;
    provider: string;
    accounts: { account: string }[];
  }[],
  members: [] as unknown[],
  accountIdentity: "first-source",
  identityChanged: undefined as undefined | ((identity: string) => void),
  discover: vi.fn(async () => ({
    data: [{ value: "account-chat", label: "Account chat" }],
  })),
  put: vi.fn(async () => ({ data: {} })),
  apply: vi.fn(async (_body: unknown) => ({ data: { completed: true } })),
  get: vi.fn(async (path: string) => ({
    data:
      path === "/api/models/choices"
        ? {
            base_models: [
              {
                value: "anthropic:claude-fable-5-2",
                label: "Claude Fable 5.2",
              },
            ],
            connections: [
              {
                id: "codex",
                label: "Codex subscription",
                provider: "openai-codex",
                authentication: "codex_subscription",
                default_model: "reviewed",
                models: [],
                account: {
                  provider: "codex",
                  managed_accounts: true,
                  supports_groups: true,
                  supports_usage: true,
                  supports_allow_credits: true,
                  supports_reset_vouchers: true,
                  label: "Codex",
                  login_methods: ["device", "browser"],
                },
              },
              {
                id: "grok-subscription",
                label: "Grok subscription",
                provider: "grok",
                authentication: "grok_subscription",
                default_model: "grok-reviewed",
                models: [],
                account: {
                  provider: "grok",
                  managed_accounts: true,
                  supports_groups: true,
                  supports_usage: true,
                  label: "Grok",
                  login_methods: ["device", "browser"],
                },
              },
              {
                id: "copilot-subscription",
                label: "GitHub Copilot subscription",
                provider: "github-copilot",
                authentication: "copilot_subscription",
                default_model: "",
                models: [],
                account: {
                  provider: "copilot",
                  label: "GitHub Copilot",
                  login_methods: ["device"],
                  model_discovery: true,
                },
              },
              {
                id: "grok",
                label: "Grok API",
                provider: "grok",
                authentication: "api_key",
                models: [],
                default_model: "grok-reviewed",
              },
              {
                id: "anthropic",
                label: "Anthropic API",
                provider: "anthropic",
                authentication: "api_key",
                default_model: "claude-sonnet-4-6",
                models: [],
              },
              {
                id: "openrouter",
                label: "OpenRouter API",
                provider: "openrouter",
                authentication: "api_key",
                default_model: "anthropic/claude-sonnet-4.6",
                models: [],
              },
              {
                id: "openai-responses",
                label: "API",
                provider: "openai-responses",
                authentication: "api_key",
                models: [],
                default_model: "reviewed",
                supports_base_url: true,
              },
              {
                id: "openai-chat",
                label: "Chat API",
                provider: "openai-chat",
                authentication: "api_key",
                models: [],
                default_model: "reviewed",
                supports_base_url: true,
              },
              {
                id: "example-cloud",
                label: "Example Cloud",
                provider: "example-cloud",
                authentication: "plugin_subscription",
                default_model: "demo",
                models: [],
                configuration_schema: {
                  type: "object",
                  required: ["workspace"],
                  properties: {
                    workspace: { type: "string", title: "Workspace" },
                  },
                },
                account: {
                  provider: "example-cloud",
                  label: "Example Cloud",
                  login_methods: ["device"],
                  managed_accounts: true,
                  supports_groups: true,
                  model_discovery: true,
                },
              },
            ],
          }
        : path === "/api/subscriptions"
          ? { accounts: mocks.members, groups: mocks.groups, adoption: {} }
          : path === "/api/auth/keys"
            ? [{ credential_ref: "key-saved" }]
            : { items: [], status: "unavailable" },
  })),
}));
vi.mock("../transport/context", () => ({
  useTransport: () => ({
    client: {
      GET: mocks.get,
      PUT: mocks.put,
      POST: (path: string, body: unknown) =>
        path === "/api/models/prepare"
          ? mocks.prepare(body)
          : path === "/api/setup/apply"
            ? mocks.apply(body)
            : path === "/api/auth/accounts/{provider}/models"
              ? mocks.discover()
              : Promise.resolve({
                  data: {
                    name: "Reviewed model",
                    supports_service_tier: [
                      "codex",
                      "openai-responses",
                      "openai-chat",
                    ].includes(
                      String(
                        (body as { body?: { connection?: string } })?.body
                          ?.connection ?? "",
                      ),
                    ),
                    presets: [
                      {
                        value: "high",
                        label: "High reasoning",
                        settings: { thinking: "high", max_tokens: 4000 },
                      },
                      {
                        value: "default",
                        label: "Provider defaults",
                        settings: {},
                      },
                    ],
                    context_choices: [
                      { value: 128000, label: "Standard" },
                      { value: 64000, label: "Compact" },
                    ],
                    native_tools: [],
                    reasoning_mode: { supported: true, state: "default" },
                  },
                }),
    },
  }),
}));
vi.mock("../setup/accounts", () => ({
  ProviderAccount: ({
    onReady,
    onIdentity,
  }: {
    onReady?: (ready: boolean) => void;
    onIdentity?: (identity: string) => void;
  }) => {
    useEffect(() => {
      onReady?.(mocks.accountReady);
      onIdentity?.(mocks.accountIdentity);
      mocks.identityChanged = onIdentity;
    }, [onReady, onIdentity]);
    return null;
  },
}));
afterEach(async () => {
  cleanup();
  await i18n.changeLanguage("en");
  vi.clearAllMocks();
  mocks.accountReady = false;
  mocks.groups = [];
  mocks.members = [];
});
const original = `# Model comment
schema_version: '1'
kind: model
id: model-edit
name: Existing
route: openai-responses:old-custom
authentication: {kind: api_key, credential_ref: key-saved}
settings:
  # Keep custom setting
  temperature: 0.3
  thinking: high
  max_tokens: 4000
model_characteristics:
  # Local budget
  context_window: 128000
  capabilities: []
`;
function mount(initial = original, onReady = vi.fn()) {
  function Editor() {
    const [source, setSource] = useState(initial);
    return (
      <>
        <ModelFields source={source} onChange={setSource} onReady={onReady} />
        <textarea
          aria-label="Advanced source"
          value={source}
          onChange={(event) => setSource(event.target.value)}
        />
      </>
    );
  }
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={
          new QueryClient({
            defaultOptions: {
              queries: { retry: false },
              mutations: { retry: false },
            },
          })
        }
      >
        <Editor />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

it("keeps malformed authentication editable on the YAML tab and recovers the structured view", async () => {
  const onReady = vi.fn();
  const checkSettings = vi.fn();
  const user = userEvent.setup();
  function Editor() {
    const [source, setSource] = useState(original);
    const [tab, setTab] = useState("connection");
    const [defaultsAvailable, setDefaultsAvailable] = useState(false);
    return (
      <>
        <button onClick={() => checkSettings(source)}>Check settings</button>
        <ResourceEditorTabs
          value={tab}
          onValueChange={setTab}
          model={{ defaultsAvailable }}
          source={
            <textarea
              aria-label="Advanced source"
              value={source}
              onChange={(event) => setSource(event.target.value)}
            />
          }
        >
          <ModelFields
            source={source}
            onChange={setSource}
            onReady={onReady}
            onDefaultsAvailable={setDefaultsAvailable}
          />
        </ResourceEditorTabs>
      </>
    );
  }
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <Editor />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(true));
  await user.click(screen.getByRole("tab", { name: "YAML" }));
  const source = screen.getByRole("textbox", { name: "Advanced source" });
  const malformed = original.replace(
    /authentication:.*/,
    "authentication: custom",
  );
  fireEvent.change(source, { target: { value: malformed } });
  expect(onReady).toHaveBeenLastCalledWith(false);
  expect(
    screen.getByRole("tab", { name: "YAML", selected: true }),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Check settings" }));
  expect(checkSettings).toHaveBeenCalledWith(malformed);
  await user.click(screen.getByRole("tab", { name: "Connection" }));
  expect(screen.getByRole("status").textContent).toContain(
    "Fix the model settings in YAML",
  );
  await user.click(screen.getByRole("tab", { name: "YAML" }));
  fireEvent.change(source, { target: { value: original } });
  await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(true));
});

it("selects a base model and returns to automatic without editing the gateway route", async () => {
  mount();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByRole("combobox", { name: "Base model" }));
  fireEvent.change(await screen.findByPlaceholderText("Search base models…"), {
    target: { value: "fable" },
  });
  fireEvent.click(await screen.findByRole("option", { name: /Claude Fable/ }));
  expect(parse(source())).toMatchObject({
    route: "openai-responses:old-custom",
    base_model: "anthropic:claude-fable-5-2",
  });
  await user.click(screen.getByRole("combobox", { name: "Base model" }));
  fireEvent.click(await screen.findByRole("option", { name: /Automatic/ }));
  expect(parse(source()).base_model).toBeUndefined();
  expect(parse(source()).route).toBe("openai-responses:old-custom");
});

it.each(["websocket"])(
  "reflects and edits persisted WebSocket settings (%s) without losing YAML",
  async (transport) => {
    const initial = transport
      ? original.replace(
          "  temperature: 0.3",
          `  openai_transport: ${transport}\n  temperature: 0.3`,
        )
      : original;
    mount(initial);
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await openDefaults(user);
    const checkbox = screen.getByRole("checkbox", { name: "Use WebSocket" });
    expect(checkbox.getAttribute("aria-checked")).toBe(String(true));
    expect(source()).toBe(initial);
    fireEvent.click(checkbox);
    expect(parse(source()).settings.openai_transport).toBe("http");
    expect(parse(source()).settings.temperature).toBe(0.3);
    expect(source()).toContain("# Keep custom setting");
    fireEvent.change(screen.getByLabelText("Advanced source"), {
      target: {
        value: initial.replace("  temperature: 0.3", "  temperature: 0.7"),
      },
    });
    expect(checkbox.getAttribute("aria-checked")).toBe(String(true));
  },
);

async function openDefaults(_user: ReturnType<typeof userEvent.setup>) {
  const tab = await screen.findByRole("tab", { name: "Model defaults" });
  await waitFor(() => expect(tab.hasAttribute("disabled")).toBe(false));
  fireEvent.click(tab);
  await screen.findByRole("tabpanel", { name: "Model defaults" });
}
it("edits media and typed inference options without dropping existing model settings", async () => {
  const user = userEvent.setup();
  mount(
    original.replace(
      "  thinking: high",
      "  extra_body: {penalty: 2, controls: {fast: false}}",
    ),
  );
  await openDefaults(user);
  const advanced = screen.getByText("Media inputs").closest("details")!;
  expect(advanced.open).toBe(false);
  await user.click(advanced.querySelector("summary")!);
  await user.click(screen.getByRole("switch", { name: "Image input" }));
  const penalty = screen.getByLabelText("penalty");
  await user.clear(penalty);
  await user.type(penalty, "3");
  const controls = screen.getByLabelText<HTMLInputElement>("controls");
  fireEvent.change(controls, { target: { value: "{" } });
  expect(controls.checkValidity()).toBe(false);
  fireEvent.change(controls, { target: { value: '{"fast":true}' } });
  expect(controls.checkValidity()).toBe(true);
  const edited = parse(source());
  expect(edited.model_characteristics.capabilities).toContain(
    "image_understanding",
  );
  expect(edited.settings).toMatchObject({
    temperature: 0.3,
    max_tokens: 4000,
    extra_body: { penalty: 3, controls: { fast: true } },
  });
});

async function chooseModel(id: string) {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByRole("combobox", { name: "Model" }));
  const search = await screen.findByPlaceholderText("Find a model");
  fireEvent.change(search, { target: { value: id } });
  fireEvent.click(await screen.findByRole("option", { name: new RegExp(id) }));
}
function source() {
  return (screen.getByLabelText("Advanced source") as HTMLTextAreaElement)
    .value;
}
it.each([true])(
  "preserves comments and saves only the canonical context field (both fields: %s)",
  async (both) => {
    const initial = original.replace(
      "context_window: 128000",
      "context_window: 128000\n  context_window_tokens: 128000",
    );
    mount(initial);
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await openDefaults(user);
    await user.click(
      await screen.findByRole("combobox", { name: "Context budget" }),
    );
    await user.click(
      await screen.findByRole("option", { name: "Custom budget" }),
    );
    const input = await screen.findByLabelText("Working context budget");
    expect((input as HTMLInputElement).value).toBe("128000");
    expect(source()).toBe(initial);
    fireEvent.change(input, { target: { value: "64000" } });
    expect(parse(source()).model_characteristics).toEqual({
      context_window_tokens: 64000,
      capabilities: [],
    });
    expect(source()).toContain("# Local budget");
    expect(source()).toContain("# Keep custom setting");
    expect(parse(source()).settings).toEqual(parse(original).settings);
    fireEvent.click(screen.getByRole("tab", { name: "Connection" }));
    await openDefaults(user);
    expect(
      (screen.getByLabelText("Working context budget") as HTMLInputElement)
        .value,
    ).toBe("64000");
  },
);
it("edits context thresholds as percentages and clears overrides independently", async () => {
  const initial = original.replace(
    "context_window: 128000",
    "context_window_tokens: 128000\n  compact_threshold: 0.8 # Keep threshold comment\n  proactive_context_management_threshold: null",
  );
  mount(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await openDefaults(user);

  const compact = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Auto-compaction threshold (%)",
  });
  const reminder = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Context reminder threshold (%)",
  });
  expect(compact.value).toBe("80");
  expect(reminder.placeholder).toBe("Off");
  expect(screen.getByText(/About 102,400 tokens/)).toBeTruthy();

  fireEvent.change(compact, { target: { value: "80.05" } });
  expect(compact.value).toBe("80.05");
  expect(parse(source()).model_characteristics).toMatchObject({
    context_window_tokens: 128000,
    compact_threshold: 0.8005,
    proactive_context_management_threshold: null,
  });
  expect(source()).toContain("# Keep threshold comment");
  expect(
    screen.getByText(/Default: 90%\. About 102,464 tokens\./),
  ).toBeTruthy();

  fireEvent.change(reminder, { target: { value: "72.05" } });
  expect(reminder.value).toBe("72.05");
  expect(
    parse(source()).model_characteristics
      .proactive_context_management_threshold,
  ).toBeCloseTo(0.7205, 12);
  await user.clear(compact);
  expect(parse(source()).model_characteristics).not.toHaveProperty(
    "compact_threshold",
  );
  expect(screen.getByText(/About 115,200 tokens/)).toBeTruthy();
  await user.clear(reminder);
  expect(parse(source()).model_characteristics).not.toHaveProperty(
    "proactive_context_management_threshold",
  );
  expect(screen.getByText(/About 83,200 tokens/)).toBeTruthy();
  expect(parse(source()).settings).toEqual(parse(initial).settings);
});

it("distinguishes zero compaction from a zero reminder threshold", async () => {
  mount(
    `${original}  compact_threshold: 0\n  proactive_context_management_threshold: 0\n`,
  );
  await openDefaults(userEvent.setup({ pointerEventsCheck: 0 }));

  const compact = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Auto-compaction threshold (%)",
  });
  const reminder = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Context reminder threshold (%)",
  });
  expect(compact.validity.rangeUnderflow).toBe(true);
  expect(reminder.validity.valid).toBe(true);
  expect(
    screen.getByText(
      "Automatically compacts context at this threshold. Default: 90%.",
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(
      "Reminds the Agent to manage context. Default: 65%. About 0 tokens.",
    ),
  ).toBeTruthy();
  fireEvent.change(compact, { target: { value: "0.1" } });
  expect(compact.validity.valid).toBe(true);
  expect(screen.getByText(/About 128 tokens\./)).toBeTruthy();
});

it("resyncs threshold drafts after external source edits and ignores malformed values", async () => {
  const initial = `${original}  compact_threshold: 0.8\n`;
  mount(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await openDefaults(user);
  const compact = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Auto-compaction threshold (%)",
  });
  const reminder = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Context reminder threshold (%)",
  });
  fireEvent.change(compact, { target: { value: "80.0" } });
  expect(compact.value).toBe("80.0");
  expect(parse(source()).model_characteristics.compact_threshold).toBe(0.8);

  const malformed = `${original}  compact_threshold: "abc"\n  proactive_context_management_threshold: .inf\n`;
  const advanced = screen.getByLabelText("Advanced source");
  fireEvent.change(advanced, { target: { value: malformed } });
  expect(compact.value).toBe("");
  expect(reminder.value).toBe("");
  expect(screen.queryByText(/About .* tokens\./)).toBeNull();
  expect(source()).toBe(malformed);

  fireEvent.change(advanced, { target: { value: initial } });
  expect(compact.value).toBe("80");
  expect(screen.getByText(/About 102,400 tokens\./)).toBeTruthy();
});

it("provider defaults remove preset-owned fields without removing custom native settings", async () => {
  mount();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await openDefaults(user);
  const preset = await screen.findByRole("combobox", {
    name: "Settings preset",
  });
  await waitFor(() =>
    expect(preset.textContent).toContain("High reasoning (default)"),
  );
  const budget = screen.getByRole("combobox", { name: "Context budget" });
  expect(budget.textContent).toContain("128,000 tokens");
  await user.click(budget);
  await user.click(
    await screen.findByRole("option", { name: "Compact - 64,000 tokens" }),
  );
  expect(budget.textContent).toContain("64,000 tokens");
  await user.click(budget);
  await user.click(
    await screen.findByRole("option", { name: "Custom budget" }),
  );
  fireEvent.change(screen.getByLabelText("Working context budget"), {
    target: { value: "32000" },
  });
  expect(budget.textContent).toContain("Custom budget");
  await user.click(preset);
  expect(screen.queryByRole("option", { name: /Keep current/ })).toBeNull();
  await user.click(
    await screen.findByRole("option", { name: "Provider defaults" }),
  );
  expect(preset.textContent).toContain("Provider defaults");
  expect(parse(source()).settings).toEqual({ temperature: 0.3 });
  expect(source()).toContain("# Keep custom setting");
});

it("an old prepare cannot overwrite advanced source edits", async () => {
  let complete!: (value: unknown) => void;
  mocks.prepare.mockImplementation(
    () =>
      new Promise((resolve) => {
        complete = resolve;
      }),
  );
  mount();
  await chooseModel("new-model");
  await waitFor(() => expect(mocks.prepare).toHaveBeenCalledTimes(1));
  const advanced = original
    .replace("old-custom", "advanced-new")
    .replace("temperature: 0.3", "temperature: 0.9");
  fireEvent.change(screen.getByLabelText("Advanced source"), {
    target: { value: advanced },
  });
  await act(async () =>
    complete({
      data: {
        route: "openai-responses:new-model",
        authentication: { kind: "api_key", credential_ref: "key-saved" },
        settings: {},
      },
    }),
  );
  expect(source()).toBe(advanced);
});

it("edits the permanent reasoning mode without clobbering effort, and removes only mode for provider default", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount(
    original.replace(
      "  thinking: high",
      "  thinking: high\n  openai_reasoning_mode: pro\n  openai_reasoning_summary: detailed",
    ),
  );
  await openDefaults(user);
  await user.click(
    await screen.findByRole("combobox", { name: "Reasoning mode" }),
  );
  await user.click(await screen.findByRole("option", { name: "Standard" }));
  expect(parse(source()).settings).toMatchObject({
    thinking: "high",
    openai_reasoning_mode: "standard",
    openai_reasoning_summary: "detailed",
  });
  await user.click(screen.getByRole("combobox", { name: "Settings preset" }));
  await user.click(
    await screen.findByRole("option", { name: "Provider defaults" }),
  );
  expect(parse(source()).settings.openai_reasoning_mode).toBe("standard");
  await user.click(screen.getByRole("combobox", { name: "Reasoning mode" }));
  await user.click(
    await screen.findByRole("option", {
      name: "Provider default",
    }),
  );
  expect(parse(source()).settings).toEqual({
    temperature: 0.3,
    openai_reasoning_summary: "detailed",
  });
});

it("hides Codex reasoning mode and removes the old setting only when saving", async () => {
  const initial = original
    .replace("openai-responses:old-custom", "openai-codex:reviewed")
    .replace(
      "kind: api_key, credential_ref: key-saved",
      "kind: codex_subscription",
    )
    .replace(
      "  thinking: high",
      "  thinking: high\n  openai_reasoning_mode: pro",
    );
  mount(initial);
  await openDefaults(userEvent.setup({ pointerEventsCheck: 0 }));
  expect(screen.queryByRole("combobox", { name: "Reasoning mode" })).toBeNull();
  expect(source()).toBe(initial);
  const saved = normalizeModelSourceForSave(source());
  expect(saved).toContain("# Keep custom setting");
  expect(parse(saved).settings).toEqual({
    temperature: 0.3,
    thinking: "high",
    max_tokens: 4000,
  });
  const api = initial.replace("openai-codex:", "openai-responses:");
  expect(normalizeModelSourceForSave(api)).toBe(api);
});

function mountAddModel() {
  const onSaved = vi.fn();
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={
          new QueryClient({
            defaultOptions: {
              queries: { retry: false },
              mutations: { retry: false },
            },
          })
        }
      >
        <AddModelButton onSaved={onSaved} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return onSaved;
}

it("saves an unauthenticated subscription recipe independently of the Agent draft", async () => {
  mocks.prepare.mockResolvedValue({
    data: {
      route: "openai-codex:reviewed",
      authentication: { kind: "codex_subscription" },
      settings: {},
      model_configuration: {},
    },
  });
  const onSaved = mountAddModel();
  fireEvent.click(screen.getByRole("button", { name: "Add model" }));
  expect(screen.queryByRole("button", { name: "Use this model" })).toBeNull();
  const save = screen.getByRole("button", { name: "Save" });
  await waitFor(() => expect((save as HTMLButtonElement).disabled).toBe(false));
  expect(
    screen.getByText(/Connect an account before running this model/),
  ).toBeTruthy();
  fireEvent.click(save);
  await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
  expect(mocks.apply).toHaveBeenCalledExactlyOnceWith({
    body: {
      selection: {
        model: {
          route: "openai-codex:reviewed",
          authentication: { kind: "codex_subscription" },
          settings: {},
          model_configuration: {},
        },
        new_model_id: onSaved.mock.calls[0]![0],
        new_model_name: "openai-codex:reviewed",
        environment_profile: "environment-native",
        enable_live: false,
      },
    },
  });
  expect(mocks.put).not.toHaveBeenCalled();
});

it("cannot save the previous recipe after changing the visible connection or model", async () => {
  mocks.prepare.mockResolvedValue({
    data: {
      route: "openai-codex:reviewed",
      authentication: { kind: "codex_subscription" },
      settings: {},
      model_configuration: {},
    },
  });
  mountAddModel();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("button", { name: "Add model" }));

  const save = screen.getByRole("button", {
    name: "Save",
  }) as HTMLButtonElement;
  await waitFor(() => expect(save.disabled).toBe(false));
  mocks.prepare.mockImplementation(() => new Promise(() => {}));
  await chooseModel("different-model");
  await waitFor(() => expect(save.disabled).toBe(true));
  await chooseModel("reviewed");
  await waitFor(() => expect(save.disabled).toBe(false));
  await user.click(screen.getByRole("combobox", { name: "Model connection" }));
  await user.click(
    await screen.findByRole("option", { name: "Grok subscription" }),
  );
  await waitFor(() => expect(save.disabled).toBe(true));
  await user.click(save);
  expect(mocks.apply).not.toHaveBeenCalled();
});

const copilotSource = `schema_version: '1'
kind: model
id: model-copilot
name: Copilot
route: github-copilot:custom-chat
authentication: {kind: copilot_subscription}
settings: {}
`;

it("only fetches account models on an explicit action and leaves the saved recipe untouched", async () => {
  mocks.accountReady = true;
  mount(copilotSource);
  const fetch = await screen.findByRole("button", {
    name: "Load models",
  });
  await waitFor(() =>
    expect((fetch as HTMLButtonElement).disabled).toBe(false),
  );
  expect(mocks.discover).not.toHaveBeenCalled();
  fireEvent.click(fetch);
  await waitFor(() => expect(mocks.discover).toHaveBeenCalledOnce());
  expect(source()).toBe(copilotSource);
  expect(mocks.prepare).not.toHaveBeenCalled();
});

it("discards a catalog response after the ready account changes source", async () => {
  mocks.accountReady = true;
  let complete!: (value: { data: { value: string; label: string }[] }) => void;
  mocks.discover.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        complete = resolve;
      }),
  );
  mount(copilotSource);
  const fetch = await screen.findByRole("button", {
    name: "Load models",
  });
  await waitFor(() =>
    expect((fetch as HTMLButtonElement).disabled).toBe(false),
  );
  fireEvent.click(fetch);
  await waitFor(() => expect(mocks.discover).toHaveBeenCalledOnce());
  act(() => mocks.identityChanged?.("other-source:same-account"));
  await act(async () =>
    complete({ data: [{ value: "stale-model", label: "Stale model" }] }),
  );
  expect(screen.queryByText("Stale model")).toBeNull();
  expect(source()).toBe(copilotSource);
  expect(mocks.prepare).not.toHaveBeenCalled();
});

it("removes a completed account catalog immediately after an identity-only change", async () => {
  mocks.accountReady = true;
  mount(copilotSource);
  const fetch = await screen.findByRole("button", {
    name: "Load models",
  });
  await waitFor(() =>
    expect((fetch as HTMLButtonElement).disabled).toBe(false),
  );
  fireEvent.click(fetch);
  await waitFor(() => expect(mocks.discover).toHaveBeenCalledOnce());
  await userEvent.click(screen.getByRole("combobox", { name: "Model" }));
  await screen.findByRole("option", { name: /Account chat/ });
  act(() => mocks.identityChanged?.("other-source:same-account"));
  await waitFor(() =>
    expect(screen.queryByRole("option", { name: /Account chat/ })).toBeNull(),
  );
});

it("restores the API connection when discarding a same-route subscription change", async () => {
  const initial = original.replace(
    "openai-responses:old-custom",
    "grok:grok-reviewed",
  );
  mocks.prepare.mockResolvedValue({
    data: {
      route: "grok:grok-reviewed",
      authentication: { kind: "grok_subscription" },
      model_configuration: {},
    },
  });
  mount(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    await screen.findByRole("combobox", { name: "Model connection" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "Grok subscription" }),
  );
  await waitFor(() =>
    expect(parse(source()).authentication.kind).toBe("grok_subscription"),
  );
  vi.useFakeTimers();
  try {
    await act(async () => {
      fireEvent.change(screen.getByLabelText("Advanced source"), {
        target: { value: initial },
      });
    });
    expect(
      screen.getByRole("combobox", { name: "Model connection" }).textContent,
    ).toContain("Grok API");
    // Cross the owner's 200 ms preparation debounce after restoring the source.
    await act(async () => vi.advanceTimersByTimeAsync(250));
  } finally {
    vi.useRealTimers();
  }
  expect(source()).toBe(initial);
  expect(mocks.prepare).toHaveBeenCalledTimes(1);
});

it("clears API endpoint configuration on a subscription transition", async () => {
  mocks.prepare.mockResolvedValue({
    data: {
      route: "openai-codex:reviewed",
      authentication: { kind: "codex_subscription" },
      model_configuration: {},
    },
  });
  mount(
    `${original}model_configuration:\n  base_url: https://gateway.example/v1\n  session_affinity_header: X-Session-Id\n`,
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    await screen.findByRole("combobox", { name: "Model connection" }),
  );
  await user.click(
    await screen.findByRole("option", { name: "Codex subscription" }),
  );
  await waitFor(() =>
    expect(parse(source()).route).toBe("openai-codex:reviewed"),
  );
  expect(parse(source()).model_configuration).toEqual({});
});

it("preserves custom API configuration when changing models", async () => {
  mocks.prepare.mockResolvedValue({
    data: {
      route: "openai-responses:new-model",
      authentication: { kind: "api_key", credential_ref: "key-saved" },
      model_configuration: {},
    },
  });
  mount(
    `${original}model_configuration:\n  session_affinity_header: X-Session-Id\n`,
  );
  await chooseModel("new-model");
  await waitFor(() =>
    expect(parse(source()).route).toBe("openai-responses:new-model"),
  );
  expect(parse(source()).model_configuration).toEqual({
    session_affinity_header: "X-Session-Id",
  });
});

it("edits Anthropic caching independently of the native settings preset", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount(
    original
      .replace("openai-responses:old-custom", "anthropic:claude-sonnet-4-6")
      .replace("  thinking: high", "  anthropic_cache: 1h\n  thinking: high"),
  );
  await openDefaults(user);
  const cache = screen.getByRole("combobox", { name: "Prompt caching" });
  await waitFor(() => expect(cache.textContent).toBe("Custom"));
  expect(parse(source()).settings.anthropic_cache).toBe("1h");
  const preset = screen.getByRole("combobox", { name: "Settings preset" });
  await waitFor(() => expect(preset.textContent).toContain("High reasoning"));
  const selectCache = async (label: string) => {
    await user.click(cache);
    await user.click(await screen.findByRole("option", { name: label }));
  };
  await selectCache("Block caching (1 hour)");
  expect(parse(source()).settings).toEqual({
    temperature: 0.3,
    thinking: "high",
    max_tokens: 4000,
    anthropic_cache_instructions: "1h",
    anthropic_cache_tool_definitions: "1h",
    anthropic_cache_messages: "1h",
  });
  await selectCache("Block caching (5 min)");
  expect(parse(source()).settings.anthropic_cache_messages).toBe("5m");
  await user.click(preset);
  await user.click(
    await screen.findByRole("option", { name: "Provider defaults" }),
  );
  expect(parse(source()).settings.anthropic_cache_messages).toBe("5m");
  await selectCache("Disabled");
  expect(parse(source()).settings).toEqual({ temperature: 0.3, cache: false });
  await selectCache("Automatic");
  expect(parse(source()).settings).toEqual({ temperature: 0.3 });
  expect(source()).toContain("# Keep custom setting");
});

it("clears explicit cache overrides when disabling OpenRouter caching", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  mount(
    original
      .replace(
        "openai-responses:old-custom",
        "openrouter:anthropic/claude-sonnet-4.6",
      )
      .replace(
        "  thinking: high",
        `  openrouter_cache_instructions: 1h
  openrouter_cache_messages: 5m
  openrouter_cache_tool_definitions: false
  thinking: high`,
      ),
  );
  await openDefaults(user);
  const cache = screen.getByRole("combobox", { name: "Prompt caching" });
  expect(cache.textContent).toBe("Custom");
  await user.click(cache);
  await user.click(await screen.findByRole("option", { name: "Disabled" }));
  expect(parse(source()).settings).toEqual({
    temperature: 0.3,
    thinking: "high",
    max_tokens: 4000,
    cache: false,
  });
});

it("writes default for Standard and removes both tier keys for Provider default", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const codexPriority = `schema_version: '1'
kind: model
id: model-codex
name: Codex
route: openai-codex:gpt-6.3-astra
authentication: {kind: codex_subscription}
settings:
  openai_service_tier: priority
  service_tier: flex
`;
  mount(codexPriority);
  await openDefaults(user);
  const speed = await screen.findByRole("combobox", { name: "Service speed" });
  expect(speed.textContent).toBe("Fast - priority usage");

  await user.click(speed);
  await user.click(await screen.findByRole("option", { name: "Standard" }));
  expect(parse(source()).settings).toEqual({ openai_service_tier: "default" });
  expect(
    (await screen.findByRole("combobox", { name: "Service speed" }))
      .textContent,
  ).toBe("Standard");

  // Reloading the saved YAML renders Standard rather than a custom tier.
  const savedStandard = source();
  cleanup();
  mount(savedStandard);
  await openDefaults(user);
  const reloadedSpeed = await screen.findByRole("combobox", {
    name: "Service speed",
  });
  expect(reloadedSpeed.textContent).toBe("Standard");

  // Switching to Provider default deletes both tier keys and retains settings: {}.
  await user.click(reloadedSpeed);
  await user.click(
    await screen.findByRole("option", { name: "Provider default" }),
  );
  expect(parse(source()).settings).toEqual({});
  expect(
    (await screen.findByRole("combobox", { name: "Service speed" }))
      .textContent,
  ).toBe("Provider default");
});

it("reads generic service_tier and clears it when changing Service speed", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const genericPriority = `schema_version: '1'
kind: model
id: model-generic
name: Generic tier
route: openai-responses:gpt-6.3-astra
authentication: {kind: api_key, credential_ref: key-saved}
settings:
  service_tier: priority
`;
  mount(genericPriority);
  expect(await screen.findByText(/Priority speed/)).toBeTruthy();
  await openDefaults(user);
  const speed = await screen.findByRole("combobox", { name: "Service speed" });
  expect(speed.textContent).toBe("Fast - priority usage");

  await user.click(speed);
  await user.click(
    await screen.findByRole("option", { name: "Provider default" }),
  );
  expect(parse(source()).settings).toEqual({});

  // Falsy native scalar falls back to generic service_tier, matching Python truthiness.
  cleanup();
  mount(`schema_version: '1'
kind: model
id: model-falsy-native
name: Falsy native tier
route: openai-responses:gpt-6.3-astra
authentication: {kind: api_key, credential_ref: key-saved}
settings:
  openai_service_tier: false
  service_tier: priority
`);
  expect(await screen.findByText(/Priority speed/)).toBeTruthy();
  await openDefaults(user);
  expect(
    (await screen.findByRole("combobox", { name: "Service speed" }))
      .textContent,
  ).toBe("Fast - priority usage");
});

it("preserves existing auto or custom service_tier on unrelated edits and disables on extra_body conflict", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const legacyAuto = `schema_version: '1'
kind: model
id: model-auto
name: Legacy auto
route: openai-codex:gpt-6.3-astra
authentication: {kind: codex_subscription}
settings:
  openai_service_tier: auto
`;
  mount(legacyAuto);
  await openDefaults(user);
  const speed = await screen.findByRole("combobox", { name: "Service speed" });
  expect(speed.textContent).toBe("Current: auto");
  const contextBudget = screen.getByRole("combobox", {
    name: "Context budget",
  });
  await user.click(contextBudget);
  await user.click(
    await screen.findByRole("option", { name: /Compact - 64,000 tokens/ }),
  );
  expect(parse(source()).settings).toEqual({ openai_service_tier: "auto" });
  expect(parse(source()).model_characteristics.context_window_tokens).toBe(
    64000,
  );

  cleanup();
  const extraBodyConflict = `schema_version: '1'
kind: model
id: model-extra
name: Extra body tier
route: openai-codex:gpt-6.3-astra
authentication: {kind: codex_subscription}
settings:
  openai_service_tier: priority
  extra_body:
    service_tier: auto
`;
  mount(extraBodyConflict);
  await waitFor(() => expect(screen.queryByText(/Priority speed/)).toBeNull());
  await openDefaults(user);
  const conflictSpeed = await screen.findByRole("combobox", {
    name: "Service speed",
  });
  expect(conflictSpeed.textContent).toBe("Custom (extra_body)");
  expect(
    screen.getByText(
      "Fast is controlled by extra_body or extra_headers. Edit the Model configuration first.",
    ),
  ).toBeTruthy();
  await user.click(conflictSpeed);
  const standardOption = await screen.findByRole("option", {
    name: "Standard",
  });
  expect(standardOption.getAttribute("aria-disabled")).toBe("true");
  expect(parse(source()).settings).toEqual({
    openai_service_tier: "priority",
    extra_body: { service_tier: "auto" },
  });
});

it.each([
  ["reauthenticate", true, false],
  ["refresh", true, true],
  ["refresh", false, false],
] as const)(
  "checks every member, including %s (enabled: %s), in setup",
  async (action, enabled, ready) => {
    const onReady = vi.fn();
    const onRecipeReady = vi.fn();
    mocks.groups = [
      {
        id: "codex-default",
        provider: "codex",
        name: "Studio",
        accounts: [
          { account: "acct-codex-default" },
          { account: "acct-other" },
        ],
      },
    ];
    mocks.members = mocks.groups[0].accounts.map(({ account }, index) => ({
      account: {
        id: account,
        provider: "codex",
        enabled: index ? enabled : true,
      },
      authentication: {
        availability: "available",
        required_action: index ? action : "reauthenticate",
        usable: false,
      },
    }));
    render(
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient()}>
          <ModelEditor
            value={{
              route: "openai-codex:reviewed",
              authentication: { kind: "codex_subscription" },
              settings: {},
              model_configuration: {},
            }}
            onChange={vi.fn()}
            setup={{ detectedEnvKeys: [] }}
            onReady={onReady}
            onRecipeReady={onRecipeReady}
          />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    const member = await screen.findByRole("link", { name: "acct-other" });
    expect(member.getAttribute("href")).toBe(
      "/settings/accounts?account=acct-other",
    );
    expect(member.parentElement?.textContent).toContain(
      !enabled
        ? "Paused"
        : ready
          ? "Refreshes on first use"
          : "Reauthentication required",
    );
    await waitFor(() => expect(onReady).toHaveBeenLastCalledWith(ready));
    expect(onRecipeReady).toHaveBeenLastCalledWith(true);
  },
);

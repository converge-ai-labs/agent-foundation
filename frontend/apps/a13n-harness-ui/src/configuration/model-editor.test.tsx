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
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { parse } from "yaml";
import { MemoryRouter } from "react-router";
import { ModelFields } from "./model-editor";
import { ResourceEditorTabs } from "./resource-editor-shell";
import { normalizeModelSourceForSave } from "./documents";
import { AddModelButton } from "./models";
import { i18n } from "../i18n";

const mocks = vi.hoisted(() => ({
  prepare: vi.fn(),
  accountReady: false,
  groups: [] as { id: string; name: string; provider: string; accounts: [] }[],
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
          ? { accounts: [], groups: mocks.groups, adoption: {} }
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
it("edits the model's task guidance from the Connection panel", async () => {
  const initial = original.replace(
    "name: Existing",
    "name: Existing\ndescription: Best for exploration",
  );
  mount(initial);
  const panel = await screen.findByRole("tabpanel", { name: "Connection" });
  const guidance = within(panel).getByRole<HTMLTextAreaElement>("textbox", {
    name: "When to use",
  });
  expect(guidance.value).toBe("Best for exploration");
  expect(source()).toBe(initial);

  fireEvent.change(guidance, { target: { value: "Best for deep coding" } });
  expect(parse(source())).toMatchObject({
    description: "Best for deep coding",
    route: parse(original).route,
    settings: parse(original).settings,
  });
  fireEvent.change(guidance, { target: { value: "" } });
  expect(parse(source()).description).toBeUndefined();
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
    expect(checkbox.getAttribute("aria-checked")).toBe(
      String(transport === "websocket"),
    );
    expect(source()).toBe(initial);
    fireEvent.click(checkbox);
    expect(parse(source()).settings.openai_transport).toBe(
      transport === "websocket" ? "http" : "websocket",
    );
    expect(parse(source()).settings.temperature).toBe(0.3);
    expect(source()).toContain("# Keep custom setting");
    fireEvent.change(screen.getByLabelText("Advanced source"), {
      target: {
        value: initial.replace("  temperature: 0.3", "  temperature: 0.7"),
      },
    });
    expect(checkbox.getAttribute("aria-checked")).toBe(
      String(transport === "websocket"),
    );
  },
);

it("changes the WebSocket label without changing the edited model draft", async () => {
  mount();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await openDefaults(user);
  fireEvent.click(screen.getByRole("checkbox", { name: "Use WebSocket" }));
  const draft = source();
  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(
    screen
      .getByRole("checkbox", { name: "使用 WebSocket" })
      .getAttribute("aria-checked"),
  ).toBe("true");
  expect(source()).toBe(draft);
  expect(parse(source()).settings.openai_transport).toBe("websocket");
});

it("shares one tablist with YAML without remounting the model defaults panel", async () => {
  function FullPageModel() {
    const [source, setSource] = useState(original);
    const [tab, setTab] = useState("connection");
    const [defaultsAvailable, setDefaultsAvailable] = useState(false);
    return (
      <ResourceEditorTabs
        value={tab}
        onValueChange={setTab}
        model={{ defaultsAvailable }}
        source={
          <textarea
            aria-label="Model YAML"
            value={source}
            onChange={(event) => setSource(event.target.value)}
          />
        }
      >
        <ModelFields
          source={source}
          onChange={setSource}
          onDefaultsAvailable={setDefaultsAvailable}
        />
      </ResourceEditorTabs>
    );
  }
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <FullPageModel />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await openDefaults(user);
  expect(screen.getAllByRole("tablist")).toHaveLength(1);
  const websocket = screen.getByRole("checkbox", { name: "Use WebSocket" });
  fireEvent.click(websocket);
  fireEvent.click(screen.getByRole("tab", { name: "YAML" }));
  expect(
    screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Model YAML" })
      .value,
  ).toContain("openai_transport: websocket");
  await openDefaults(user);
  expect(screen.getByRole("checkbox", { name: "Use WebSocket" })).toBe(
    websocket,
  );
  expect(websocket.getAttribute("aria-checked")).toBe("true");
});

async function openDefaults(_user: ReturnType<typeof userEvent.setup>) {
  const tab = await screen.findByRole("tab", { name: "Model defaults" });
  await waitFor(() => expect(tab.hasAttribute("disabled")).toBe(false));
  fireEvent.click(tab);
  await screen.findByRole("tabpanel", { name: "Model defaults" });
}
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
    const initial = both
      ? original.replace(
          "context_window: 128000",
          "context_window: 128000\n  context_window_tokens: 128000",
        )
      : original;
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

it.each([
  ["Auto-compaction threshold (%)", "compact_threshold", "Increase", 91, ""],
  [
    "Context reminder threshold (%)",
    "proactive_context_management_threshold",
    "Decrease",
    64,
    "  proactive_context_management_threshold: null\n",
  ],
] as const)(
  "steps %s from its default (%s, %s)",
  async (label, key, action, percent, override) => {
    mount(`${original}${override}`);
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    await openDefaults(user);
    const input = screen.getByRole<HTMLInputElement>("spinbutton", {
      name: label,
    });
    expect(input.value).toBe("");
    await user.click(
      screen.getByRole("button", { name: `${action} ${label}` }),
    );
    expect(input.value).toBe(String(percent));
    expect(parse(source()).model_characteristics[key]).toBe(percent / 100);
  },
);

it("steps decimal thresholds the same way by button and keyboard while preserving YAML comments", async () => {
  mount(
    `${original}  compact_threshold: 0.8005 # Keep threshold comment\n  proactive_context_management_threshold: 0.805\n`,
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await openDefaults(user);
  const label = "Auto-compaction threshold (%)";
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: label,
  });
  await user.click(screen.getByRole("button", { name: `Increase ${label}` }));
  expect(input.value).toBe("81.05");
  expect(parse(source()).model_characteristics.compact_threshold).toBe(0.8105);
  await user.click(input);
  await user.keyboard("{ArrowDown}");
  expect(input.value).toBe("80.05");
  await user.keyboard("{ArrowUp}");
  expect(input.value).toBe("81.05");
  expect(source()).toContain(
    "compact_threshold: 0.8105 # Keep threshold comment",
  );

  const reminder = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Context reminder threshold (%)",
  });
  await user.click(reminder);
  await user.keyboard("{ArrowDown}");
  expect(reminder.value).toBe("79.5");
  await user.click(
    screen.getByRole("button", {
      name: "Increase Context reminder threshold (%)",
    }),
  );
  expect(reminder.value).toBe("80.5");
});

it("clamps steps and disables buttons at each threshold's bounds", async () => {
  mount(
    `${original}  compact_threshold: 0.015\n  proactive_context_management_threshold: 0.995\n`,
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await openDefaults(user);
  const compact = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Auto-compaction threshold (%)",
  });
  const reminder = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Context reminder threshold (%)",
  });
  const compactDown = screen.getByRole<HTMLButtonElement>("button", {
    name: "Decrease Auto-compaction threshold (%)",
  });
  const reminderUp = screen.getByRole<HTMLButtonElement>("button", {
    name: "Increase Context reminder threshold (%)",
  });
  const reminderDown = screen.getByRole<HTMLButtonElement>("button", {
    name: "Decrease Context reminder threshold (%)",
  });

  await user.click(compactDown);
  expect(compact.value).toBe("1");
  expect(compactDown.disabled).toBe(true);
  await user.click(compact);
  await user.keyboard("{ArrowDown}");
  expect(parse(source()).model_characteristics.compact_threshold).toBe(0.01);
  fireEvent.change(compact, { target: { value: "0.5" } });
  expect(compact.validity.valid).toBe(true);
  expect(compactDown.disabled).toBe(true);
  expect(parse(source()).model_characteristics.compact_threshold).toBe(0.005);

  await user.click(reminderUp);
  expect(reminder.value).toBe("100");
  expect(reminderUp.disabled).toBe(true);
  await user.click(reminder);
  await user.keyboard("{ArrowUp}");
  expect(
    parse(source()).model_characteristics
      .proactive_context_management_threshold,
  ).toBe(1);
  fireEvent.change(reminder, { target: { value: "0.5" } });
  await user.click(reminderDown);
  expect(reminder.value).toBe("0");
  expect(reminderDown.disabled).toBe(true);
  expect(
    parse(source()).model_characteristics
      .proactive_context_management_threshold,
  ).toBe(0);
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

it("renders complete localized descriptions for the active context thresholds", async () => {
  mount(`${original}  compact_threshold: 0.805\n`);
  await openDefaults(userEvent.setup({ pointerEventsCheck: 0 }));
  expect(
    screen.getByText("Token budget Harness uses for context management."),
  ).toBeTruthy();

  await act(async () => {
    await i18n.changeLanguage("zh-CN");
  });
  expect(
    screen.getByText("Harness 用于管理上下文的 token 预算。"),
  ).toBeTruthy();
  expect(
    screen.getByText(
      "达到此阈值时自动压缩上下文。默认：90%。约 103,040 token。",
    ),
  ).toBeTruthy();
  expect(
    screen.getByText(
      "达到此阈值时提醒智能体管理上下文。默认：65%。约 83,200 token。",
    ),
  ).toBeTruthy();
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
it("localizes preset labels without changing the draft or replaying preparation", async () => {
  mount();
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await screen.findByText(/High reasoning -/);
  await openDefaults(user);
  const before = source();
  const prepareCalls = mocks.prepare.mock.calls.length;

  await act(() => i18n.changeLanguage("zh-CN"));
  const preset = screen.getByRole("combobox", { name: "设置预设" });
  expect(preset.textContent).toContain("高强度推理（默认）");
  expect(source()).toBe(before);
  await user.click(preset);
  await user.click(
    await screen.findByRole("option", { name: "提供商默认设置" }),
  );
  expect(preset.textContent).toContain("提供商默认设置");
  expect(parse(source()).settings).toEqual({ temperature: 0.3 });
  expect(source()).toContain("# Keep custom setting");

  await user.click(screen.getByRole("tab", { name: "连接" }));
  await screen.findByText(/提供商默认设置 -/);
  const updated = source();
  await act(() => i18n.changeLanguage("en"));
  await screen.findByText(/Provider defaults -/);
  await openDefaults(user);
  expect(
    screen.getByRole("combobox", { name: "Settings preset" }).textContent,
  ).toContain("Provider defaults");
  expect(source()).toBe(updated);
  expect(mocks.prepare).toHaveBeenCalledTimes(prepareCalls);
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

it("maps a saved Copilot recipe through shared declarations without login or catalog requests", async () => {
  mount(copilotSource);
  expect(
    (await screen.findByRole("combobox", { name: "Model connection" }))
      .textContent,
  ).toContain("GitHub Copilot subscription");
  expect(
    (
      (await screen.findByRole("button", {
        name: "Load models",
      })) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(mocks.discover).not.toHaveBeenCalled();
  expect(source()).toBe(copilotSource);
  expect(mocks.prepare).not.toHaveBeenCalled();
});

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

it.each([
  [undefined, undefined, "/settings/accounts?tab=groups"],
  [
    "codex-work",
    "codex-work",
    "/settings/accounts?tab=groups&group=codex-work",
  ],
])(
  "links group management to the resolved group (%s, %s)",
  async (selected, existing, expected) => {
    mocks.groups = existing
      ? [{ id: existing, name: "Work group", provider: "codex", accounts: [] }]
      : [];
    mount(`schema_version: '1'
kind: model
id: model-subscription
name: Subscription
route: openai-codex:reviewed
authentication: {kind: codex_subscription${selected ? `, group: ${selected}` : ""}}
`);
    await waitFor(() =>
      expect(
        screen
          .getByRole("link", { name: "Manage accounts" })
          .getAttribute("href"),
      ).toBe(expected),
    );
  },
);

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

it.each(["google-cloud:gemini-2.5-pro"])(
  "keeps advanced-only route %s saveable without normalizing it",
  async (route) => {
    const initial = original.replace("openai-responses:old-custom", route);
    const ready = vi.fn();
    mount(initial, ready);
    await waitFor(() => expect(ready).toHaveBeenLastCalledWith(true));
    const edited = initial.replace("name: Existing", "name: Renamed");
    fireEvent.change(screen.getByLabelText("Advanced source"), {
      target: { value: edited },
    });
    expect(source()).toBe(edited);
    expect(mocks.prepare).not.toHaveBeenCalled();
    expect(screen.queryByText("Reset defaults")).toBeNull();
  },
);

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

it("edits nonsecret configuration from an installed Provider schema", async () => {
  mount(`schema_version: '1'
kind: model
id: model-edit
name: Example
route: example-cloud:demo
authentication: {kind: plugin_subscription, provider: example-cloud}
model_configuration: {workspace: demo}
`);
  const field = await screen.findByRole("textbox", { name: /Workspace/ });
  fireEvent.change(field, { target: { value: "research" } });
  await waitFor(() => expect(source()).toContain("workspace: research"));
  expect(source()).toContain("kind: plugin_subscription");
  expect(mocks.prepare).not.toHaveBeenCalled();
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

it.each([
  [
    "openrouter:anthropic/claude-sonnet-4.6",
    "  openrouter_cache_instructions: 1h\n  openrouter_cache_messages: 5m\n  openrouter_cache_tool_definitions: false\n",
  ],
  ["openai-responses:old-custom", "  openai_cache_instructions: false\n"],
])(
  "clears explicit cache overrides when disabling caching for %s (%s)",
  async (route, overrides) => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    mount(
      original
        .replace("openai-responses:old-custom", route)
        .replace("  thinking: high", `${overrides}  thinking: high`),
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
  },
);

it.each([
  [
    "openrouter:anthropic/claude-sonnet-4.6",
    "1h",
    "1 hour",
    ["Automatic", "5 min", "1 hour", "Disabled"],
  ],
  [
    "openai-responses:old-custom",
    "12h",
    "12 hours",
    ["Automatic", "30 min", "12 hours", "Disabled"],
  ],
  [
    "openrouter:google/gemini-2.5-pro",
    "1h",
    "Custom",
    ["Automatic", "Disabled", "Custom"],
  ],
])(
  "offers retention for the exact API route %s",
  async (route, ttl, label, options) => {
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    mount(
      original
        .replace("openai-responses:old-custom", route)
        .replace("  thinking: high", `  cache: ${ttl}\n  thinking: high`),
    );
    await openDefaults(user);
    const cache = screen.getByRole("combobox", { name: "Prompt caching" });
    expect(cache.textContent).toBe(label);
    expect(parse(source()).settings.cache).toBe(ttl);
    await user.click(cache);
    expect(
      (await screen.findAllByRole("option")).map(
        (option) => option.textContent,
      ),
    ).toEqual(options);
  },
);

it("hides the cache control on unsupported routes until cache settings are authored", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const initial = original.replace(
    "openai-responses:old-custom",
    "google-cloud:gemini-2.5-pro",
  );
  mount(initial);
  await screen.findByRole("tab", { name: "Model defaults" });
  expect(screen.queryByRole("combobox", { name: "Prompt caching" })).toBeNull();
  fireEvent.change(screen.getByLabelText("Advanced source"), {
    target: {
      value: initial.replace(
        "  thinking: high",
        "  cache: 5m\n  thinking: high",
      ),
    },
  });
  await openDefaults(user);
  expect(
    screen.getByRole("combobox", { name: "Prompt caching" }).textContent,
  ).toBe("Custom");
});

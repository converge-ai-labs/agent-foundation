// @vitest-environment jsdom
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { parse } from "yaml";
import { ResourceFields, type RootSettingsGroup } from "./fields";
import { i18n } from "../i18n";

const agentCatalog = vi.hoisted(() => ({ acpOnly: false }));

const get = vi.hoisted(() =>
  vi.fn(async (path: string) => ({
    data:
      path === "/api/auth/keys"
        ? [{ credential_ref: "key-work" }]
        : path === "/api/acp-agents/presets"
          ? [
              {
                id: "antigravity",
                name: "Antigravity",
                executable: "agy",
                detected_path: "/usr/local/bin/agy",
                args: ["acp"],
                install_url: "https://antigravity.google/docs",
              },
              {
                id: "claude_code",
                name: "Claude Code",
                executable: "npx",
                args: ["-y", "@agentclientprotocol/claude-agent-acp"],
                install_url:
                  "https://github.com/agentclientprotocol/claude-agent-acp",
              },
              { id: "custom", name: "Custom ACP Agent" },
            ]
          : path === "/api/models/choices"
            ? {
                connections: [
                  {
                    id: "openai-responses",
                    label: "OpenAI",
                    provider: "openai-responses",
                    authentication: "api_key",
                    models: [],
                    default_model: "gpt-5.4",
                    supports_base_url: true,
                  },
                ],
              }
            : path === "/api/models/catalog"
              ? { items: [], status: "unavailable" }
              : [],
  })),
);
vi.mock("../transport/context", () => ({
  useTransport: () => ({
    client: {
      GET: get,
      POST: async () => ({ data: { presets: [], native_tools: [] } }),
    },
  }),
  useStatus: () => ({ data: { features: { host_files: false } } }),
  useSetup: () => ({ data: { suggested_project_path: "/srv" } }),
  useSources: () => ({ data: { sources: [] }, isPending: false }),
  useWebProviders: () => ({
    data: { types: [], accounts: [] },
    isPending: false,
  }),
  useSelectors: () => ({
    data: {
      agents: [
        {
          agent_id: "agent-default",
          kind: "agent",
          name: "Default assistant",
          model_id: "model-primary",
        },
        {
          agent_id: "agent-coordinator",
          kind: "agent",
          name: "Coordinator",
          model_id: "model-alternate",
        },
        {
          agent_id: "acp-claude",
          name: "Claude Code",
          kind: "acp_agent",
          preset: "claude_code",
          default_options: { model: "claude-sonnet", mode: false },
          description: "Review implementation changes.",
        },
        {
          agent_id: "acp-other",
          name: "Claude Code profile",
          kind: "acp_agent",
          preset: "claude_code",
          default_options: { model: "claude-opus" },
        },
      ].filter((agent) => !agentCatalog.acpOnly || agent.kind === "acp_agent"),
      models: [
        { model_id: "model-primary", name: "Primary", route: "openai:primary" },
        {
          model_id: "model-alternate",
          name: "Alternate",
          route: "openai:alternate",
        },
      ],
      environments: [],
      harness_plugins: [],
      mcp_servers: [],
      environment_run_extensions: [],
    },
    isPending: false,
  }),
}));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  agentCatalog.acpOnly = false;
});
function renderFields(initial: string, group?: RootSettingsGroup) {
  function Fields() {
    const [source, setSource] = useState(initial);
    return (
      <>
        <ResourceFields source={source} onChange={setSource} group={group} />
        <output data-testid="source">{source}</output>
      </>
    );
  }
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <Fields />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

it("configures server instructions and omits the default in an MCP resource", async () => {
  renderFields(
    'schema_version: "2"\nkind: mcp_server\nid: mcp-docs\nname: Docs\ntransport: {url: https://example.com/mcp}\n',
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const choice = screen.getByRole("combobox", { name: "Server instructions" });
  expect(choice.textContent).toContain("System (default)");
  await user.click(choice);
  await user.click(await screen.findByRole("option", { name: "User context" }));
  expect(parse(screen.getByTestId("source").textContent!).authority).toBe(
    "user",
  );
  await user.click(choice);
  await user.click(
    await screen.findByRole("option", { name: "System (default)" }),
  );
  expect(parse(screen.getByTestId("source").textContent!)).not.toHaveProperty(
    "authority",
  );
});

it("localizes the complete Live setup instruction with its Models link", async () => {
  try {
    await i18n.changeLanguage("zh-CN");
    renderFields('schema_version: "1"\nlive: {enabled: true}\n', "voice");
    const link = screen.getByRole("link", { name: "模型" });
    expect(link.getAttribute("href")).toBe("/settings/models");
    expect(link.parentElement?.textContent).toBe(
      "在模型中添加一个 Codex 订阅模型，即可使用实时语音。",
    );
  } finally {
    cleanup();
    await i18n.changeLanguage("en");
  }
});

it("edits and clears title instructions in the Chat titles section", () => {
  renderFields(
    'schema_version: "1"\nchat_title_model: model-alternate\n',
    "chats",
  );
  const heading = screen.getByRole("heading", { name: "Chat titles" });
  const group = within(heading.closest("section")!);
  const instructions = group.getByRole("textbox", {
    name: "Title instructions",
  });
  expect(
    group.getByRole("switch", { name: "Automatically generate chat titles" }),
  ).toBeTruthy();
  expect(
    group.getByRole("combobox", { name: "Title generation model" }).textContent,
  ).toContain("Alternate");
  fireEvent.change(instructions, {
    target: { value: "Use English.\nPrefix with [Area]." },
  });
  const yaml = () => parse(screen.getByTestId("source").textContent!);
  expect(yaml().chat_title_instructions).toBe(
    "Use English.\nPrefix with [Area].",
  );
  fireEvent.change(instructions, { target: { value: "" } });
  expect(yaml()).not.toHaveProperty("chat_title_instructions");
  expect(yaml().chat_title_model).toBe("model-alternate");
});

it("edits the instance send shortcut without changing other WebUI settings", async () => {
  renderFields('schema_version: "1"\nwebui: {bot: {enabled: true}}\n');
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const choice = screen.getByRole("combobox", { name: "Send messages with" });
  expect(choice.textContent).toContain("Enter (default)");
  await user.click(choice);
  await user.click(await screen.findByRole("option", { name: "Ctrl + Enter" }));
  expect(parse(screen.getByTestId("source").textContent!).webui).toEqual({
    bot: { enabled: true },
    send_shortcut: "mod-enter",
  });
  await user.click(choice);
  await user.click(
    await screen.findByRole("option", { name: "Enter (default)" }),
  );
  expect(
    parse(screen.getByTestId("source").textContent!).webui.send_shortcut,
  ).toBe("enter");
});

it("writes only non-default workbench shortcuts and removes an empty shortcuts map", async () => {
  renderFields(
    'schema_version: "1"\nwebui: {send_shortcut: mod-enter}\n',
    "shortcuts",
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const source = () => parse(screen.getByTestId("source").textContent!);
  const search = screen.getByRole("combobox", { name: "Search chats" });
  const terminal = screen.getByRole("combobox", { name: "Terminal" });
  expect(search.textContent).toContain("Ctrl+F");
  expect(terminal.textContent).toContain("Ctrl+`");
  const choose = async (control: HTMLElement, name: string) => {
    await user.click(control);
    await user.click(await screen.findByRole("option", { name }));
  };
  await choose(search, "Ctrl+F / Ctrl+K");
  await choose(terminal, "Off");
  expect(screen.getByTestId("source").textContent).toContain('terminal: "off"');
  expect(source().webui).toEqual({
    send_shortcut: "mod-enter",
    shortcuts: { search_chats: "both", terminal: "off" },
  });
  await choose(search, "Ctrl+F");
  expect(source().webui.shortcuts).toEqual({ terminal: "off" });
  await choose(terminal, "Ctrl+` / Ctrl+Shift+`");
  expect(source().webui).toEqual({ send_shortcut: "mod-enter" });
});

it("persists the new-task summary reminder from Chats settings", async () => {
  renderFields(
    'schema_version: "1"\nwebui: {send_shortcut: mod-enter}\n',
    "chats",
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const control = screen.getByRole("switch", {
    name: "Suggest summarizing before a new task",
  });
  const settings = () => parse(screen.getByTestId("source").textContent!).webui;

  expect(control.getAttribute("aria-checked")).toBe("false");
  fireEvent.click(control);
  expect(control.getAttribute("aria-checked")).toBe("true");
  expect(settings()).toEqual({
    send_shortcut: "mod-enter",
    new_run_summary_reminder: true,
  });
  fireEvent.click(control);
  expect(control.getAttribute("aria-checked")).toBe("false");
  expect(settings().new_run_summary_reminder).toBe(false);
});

it("edits the Coordinator default without changing other WebUI settings", async () => {
  renderFields('schema_version: "1"\nwebui: {send_shortcut: mod-enter}\n');
  const toggle = screen.getByRole("switch", {
    name: "Coordinate agents by default",
  });
  expect(toggle.getAttribute("aria-checked")).toBe("false");
  fireEvent.click(toggle);
  expect(parse(screen.getByTestId("source").textContent!).webui).toEqual({
    send_shortcut: "mod-enter",
    coordinator_by_default: true,
  });
  fireEvent.click(toggle);
  expect(
    parse(screen.getByTestId("source").textContent!).webui
      .coordinator_by_default,
  ).toBe(false);
});

it("configures Bot's Agent and Model defaults, custom instructions and hourly heartbeat", async () => {
  const initial = 'schema_version: "1"\n';
  renderFields(initial);
  expect(screen.queryByRole("combobox", { name: "Bot model" })).toBeNull();
  expect(screen.getByTestId("source").textContent).toBe(initial);
  fireEvent.click(screen.getByRole("switch", { name: "Bot" }));
  expect(screen.getByRole("combobox", { name: "Bot model" })).toBeTruthy();
  expect(
    screen.getByRole("combobox", { name: "Bot agent" }).textContent,
  ).toContain("Default (built-in settings)");
  expect(
    screen.getByRole("combobox", { name: "Check in every" }).textContent,
  ).toContain("1 hour");
  fireEvent.change(
    screen.getByRole("textbox", { name: "Custom instructions" }),
    { target: { value: "Coordinate my projects." } },
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("combobox", { name: "Check in every" }));
  await user.click(await screen.findByRole("option", { name: "2 hours" }));
  fireEvent.click(screen.getByRole("switch", { name: "Heartbeat" }));
  expect(parse(screen.getByTestId("source").textContent!)).toEqual({
    schema_version: "1",
    webui: {
      bot: {
        enabled: true,
        instructions: "Coordinate my projects.",
        heartbeat_enabled: false,
        interval_seconds: 7200,
      },
    },
  });
});

it("preserves Bot access inheritance and independent true/false overrides", async () => {
  const initial =
    'schema_version: "1"\nwebui:\n  bot:\n    enabled: true\n    shell_enabled: false\n    computer_enabled: true\n';
  renderFields(initial);
  expect(screen.getByTestId("source").textContent).toBe(initial);
  expect(
    screen.getByRole("combobox", { name: "Files access" }).textContent,
  ).toContain("Follow Agent");
  expect(
    screen.getByRole("combobox", { name: "Shell access" }).textContent,
  ).toContain("Disabled");
  expect(
    screen.getByRole("combobox", { name: "Computer access" }).textContent,
  ).toContain("Enabled");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("combobox", { name: "Files access" }));
  await user.click(await screen.findByRole("option", { name: "Disabled" }));
  await user.click(screen.getByRole("combobox", { name: "Shell access" }));
  await user.click(await screen.findByRole("option", { name: "Enabled" }));
  await user.click(screen.getByRole("combobox", { name: "Computer access" }));
  await user.click(await screen.findByRole("option", { name: "Follow Agent" }));
  expect(parse(screen.getByTestId("source").textContent!).webui.bot).toEqual({
    enabled: true,
    files_enabled: false,
    shell_enabled: true,
    computer_enabled: null,
  });
});

it("selects saved key metadata without rewriting model settings or dropping an unresolved reference on load", async () => {
  const initial =
    'schema_version: "1"\nkind: model\nid: model-one\nname: Model\nroute: openai-responses:custom-model\nauthentication: {kind: api_key, credential_ref: key-missing}\nsettings: {temperature: 0.3}\n';
  renderFields(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    await screen.findByRole("button", { name: "Change credential" }),
  );
  const key = await screen.findByRole("combobox", {
    name: "Credential source",
  });
  await waitFor(() =>
    expect(key.textContent).toContain("key-missing (saved reference)"),
  );
  expect(screen.getByTestId("source").textContent).toBe(initial);
  await user.click(key);
  await user.click(await screen.findByRole("option", { name: "key-work" }));
  expect(parse(screen.getByTestId("source").textContent ?? "")).toEqual({
    ...parse(initial),
    authentication: { kind: "api_key", credential_ref: "key-work" },
  });
  expect(get.mock.calls.map(([path]) => path)).toContain("/api/auth/keys");
});

it("keeps an empty environment-variable draft in its chosen credential mode", async () => {
  renderFields(
    'schema_version: "1"\nkind: model\nid: model-one\nname: Model\nroute: openai-responses:custom-model\nauthentication: {kind: api_key, env: MODEL_KEY}\n',
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    await screen.findByRole("button", { name: "Change credential" }),
  );
  await user.clear(
    await screen.findByRole("textbox", { name: "Environment variable" }),
  );
  expect(
    screen.getByRole("combobox", { name: "Credential source" }).textContent,
  ).toContain("Server environment variable");
  fireEvent.change(
    screen.getByRole("textbox", { name: "Environment variable" }),
    { target: { value: "NEW_KEY" } },
  );
  expect(
    parse(screen.getByTestId("source").textContent ?? "").authentication,
  ).toEqual({ kind: "api_key", env: "NEW_KEY" });
});

it("keeps HTTP transport selected while replacing its entire URL", () => {
  renderFields(
    'schema_version: "1"\nkind: mcp_server\nid: mcp-one\nname: Remote\ntransport: {url: "https://old.example.test", headers: {custom: value}}\n',
  );
  const url = screen.getByRole("textbox", { name: "Server URL" });
  fireEvent.change(url, { target: { value: "" } });
  expect(
    screen.getByRole("combobox", { name: "Transport" }).textContent,
  ).toContain("Remote HTTP");
  fireEvent.change(url, { target: { value: "https://new.example.test" } });
  expect(
    parse(screen.getByTestId("source").textContent ?? "").transport,
  ).toEqual({ url: "https://new.example.test", headers: { custom: "value" } });
});

it("keeps Project environment axes unspecified until explicitly edited", async () => {
  const initial =
    'schema_version: "1"\nkind: project\nid: project-one\nname: Local\nroots: [{path: /one}]\ndefaults: {agent: agent-main}\n';
  renderFields(initial);
  expect(screen.getByTestId("source").textContent).toBe(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("combobox", { name: "Default folder" }));
  await user.click(
    await screen.findByRole("option", { name: "Local - Chat files" }),
  );
  let value = parse(screen.getByTestId("source").textContent ?? "");
  expect(value.defaults).toEqual({
    agent: "agent-main",
    default_environment: "thread-files",
  });
  await user.click(
    screen.getByRole("combobox", {
      name: "Remote environments when applying Project defaults",
    }),
  );
  await user.click(
    await screen.findByRole("option", {
      name: "Remove remote environments (local only)",
    }),
  );
  value = parse(screen.getByTestId("source").textContent ?? "");
  expect(value.defaults).toEqual({
    agent: "agent-main",
    default_environment: "thread-files",
    environment_bindings: [],
  });
  await user.click(
    screen.getByRole("combobox", {
      name: "Remote environments when applying Project defaults",
    }),
  );
  await user.click(
    await screen.findByRole("option", {
      name: "Keep existing remote environments",
    }),
  );
  expect(
    parse(screen.getByTestId("source").textContent ?? "").defaults,
  ).toEqual({
    agent: "agent-main",
    default_environment: "thread-files",
  });
});

it("allows the last local Project root to be removed only with Device bindings", async () => {
  const initial =
    'schema_version: "1"\nkind: project\nid: project-one\nname: Remote\nroots: [{path: /one}]\ndefaults:\n  agent: agent-main\n  default_environment: build\n  environment_bindings: [{device_id: device-missing, alias: build, working_directory: /remote}]\n';
  renderFields(initial);
  await screen.findByText(/Device not configured/);
  fireEvent.click(screen.getByRole("button", { name: "Remove directory 1" }));
  expect(parse(screen.getByTestId("source").textContent ?? "")).toEqual({
    ...parse(initial),
    roots: [],
  });
  expect(
    (
      screen.getByRole("button", {
        name: "Remove directory /remote",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(
    screen.queryByRole("combobox", {
      name: "Remote environments when applying Project defaults",
    }),
  ).toBeNull();
});

it("removes a missing Device offline and saves its replacement default with the collection", async () => {
  const initial =
    'schema_version: "1"\nkind: project\nid: project-one\nname: Mixed\nroots: [{path: /one}]\ndefaults:\n  agent: agent-main\n  default_environment: build\n  environment_bindings: [{device_id: device-missing, alias: build, working_directory: /remote}]\n';
  renderFields(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    screen.getByRole("button", { name: "Remove directory /remote" }),
  );
  expect(
    (
      screen.getByRole("button", {
        name: "Remove selection",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  await user.click(
    screen.getByRole("combobox", { name: "Replacement default" }),
  );
  await user.click(await screen.findByRole("option", { name: "Local - /one" }));
  await user.click(screen.getByRole("button", { name: "Remove selection" }));
  expect(
    parse(screen.getByTestId("source").textContent ?? "").defaults,
  ).toEqual({
    agent: "agent-main",
    environment_bindings: [],
    default_environment: "workspace",
  });
  expect(
    get.mock.calls.every(([path]) => !path.startsWith("/api/devices/")),
  ).toBe(true);
});

it("authors HTTP and reverse WebSocket Devices with credential references", async () => {
  const initial =
    'schema_version: "1"\nkind: device\nid: device-one\nname: Build\ndevice_id: native-one\ntransport: {kind: http, configuration: {endpoint: https://device.example}}\nauthentication: {kind: api_key, env: DEVICE_TOKEN}\n';
  renderFields(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  fireEvent.change(screen.getByRole("textbox", { name: "Device endpoint" }), {
    target: { value: "https://build.example" },
  });
  expect(
    parse(screen.getByTestId("source").textContent ?? "").transport
      .configuration.endpoint,
  ).toBe("https://build.example");
  await user.click(screen.getByRole("combobox", { name: "Transport" }));
  await user.click(
    await screen.findByRole("option", {
      name: "WebSocket - envd connects to this server",
    }),
  );
  expect(screen.queryByRole("textbox", { name: "Device endpoint" })).toBeNull();
  await user.click(screen.getByRole("combobox", { name: "Credential source" }));
  await user.click(
    await screen.findByRole("option", { name: "Saved API key reference" }),
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "Saved credential reference" }),
    { target: { value: "key-device" } },
  );
  expect(parse(screen.getByTestId("source").textContent ?? "")).toEqual({
    ...parse(initial),
    transport: { kind: "websocket", configuration: {} },
    authentication: { kind: "api_key", credential_ref: "key-device" },
  });
});

it("shows default-on memory without rewriting YAML and preserves organizer choices when disabled", async () => {
  const initial =
    'schema_version: "1"\nmemory:\n  auto_organize:\n    model: model-saved\n    instructions: Keep decisions concise.\n';
  renderFields(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  expect(
    (await screen.findByRole("switch", { name: "File memory" })).getAttribute(
      "aria-checked",
    ),
  ).toBe("true");
  expect(
    screen
      .getByRole("switch", { name: "Automatic organization" })
      .getAttribute("aria-checked"),
  ).toBe("true");
  expect(screen.getByTestId("source").textContent).toBe(initial);
  fireEvent.change(
    screen.getByRole("textbox", { name: "Update instructions" }),
    { target: { value: "Preserve decisions and preferences." } },
  );
  await user.click(
    screen.getByRole("switch", { name: "Automatic organization" }),
  );
  expect(screen.queryByRole("combobox", { name: "Update model" })).toBeNull();
  expect(
    screen.queryByRole("textbox", { name: "Update instructions" }),
  ).toBeNull();
  await user.click(screen.getByRole("switch", { name: "File memory" }));
  expect(parse(screen.getByTestId("source").textContent!).memory).toEqual({
    enabled: false,
    auto_organize: {
      enabled: false,
      model: "model-saved",
      instructions: "Preserve decisions and preferences.",
    },
  });
  expect(screen.queryByRole("combobox", { name: "Update model" })).toBeNull();
});

it("defaults organization to the global Agent model without rewriting YAML", async () => {
  const initial = 'schema_version: "1"\n';
  renderFields(initial);
  expect(
    (await screen.findByRole("combobox", { name: "Update model" })).textContent,
  ).toContain("Use default agent model");
  expect(screen.getByTestId("source").textContent).toBe(initial);
});

it("can clear an organization override to follow the global Agent model", async () => {
  renderFields(
    'schema_version: "1"\nmemory:\n  auto_organize:\n    model: model-saved\n    instructions: Keep decisions concise.\n',
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(
    await screen.findByRole("combobox", { name: "Update model" }),
  );
  await user.click(
    await screen.findByRole("option", {
      name: "Use default agent model",
    }),
  );
  expect(
    parse(screen.getByTestId("source").textContent!).memory.auto_organize,
  ).toEqual({
    instructions: "Keep decisions concise.",
  });
});

it("edits Agent working state without losing custom configuration", async () => {
  const initial =
    'schema_version: "1"\nkind: agent\nid: agent-one\nname: Helper\ncapabilities:\n  - capability: working_state\n    configuration: {task_mode: tools, notes_enabled: false}\n';
  renderFields(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  expect(
    (await screen.findByRole("switch", { name: "Tasks" })).getAttribute(
      "aria-checked",
    ),
  ).toBe("true");
  expect(
    screen.getByRole("switch", { name: "Notes" }).getAttribute("aria-checked"),
  ).toBe("false");
  expect(screen.getByTestId("source").textContent).toBe(initial);
  screen.getByRole("switch", { name: "Tasks" }).focus();
  await user.keyboard(" ");
  expect(
    parse(screen.getByTestId("source").textContent!).capabilities[0]
      .configuration,
  ).toEqual({ task_mode: "tools", notes_enabled: false, tasks_enabled: false });
});

it("allows typing multiple skill directories and preserves advanced options", async () => {
  renderFields(
    'schema_version: "1"\nkind: agent\nid: agent-one\nname: Helper\ncapabilities:\n  - capability: skills\n    configuration: {roots: [], custom: keep}\n',
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const roots = await screen.findByRole("textbox", {
    name: "Additional skill directories",
  });
  await user.type(roots, "/srv/skills{Enter}/srv/team{Enter}");
  expect((roots as HTMLTextAreaElement).value).toBe("/srv/skills\n/srv/team\n");
  await user.tab();
  expect(
    parse(screen.getByTestId("source").textContent!).capabilities[0]
      .configuration,
  ).toEqual({ roots: ["/srv/skills", "/srv/team"], custom: "keep" });
});

it("edits web options without replacing nested custom constraints", async () => {
  renderFields(
    'schema_version: "1"\nkind: agent\nid: agent-one\nname: Helper\ncapabilities:\n  - capability: web\n    configuration:\n      search: {backends: [native, default], allow_domains: [example.com]}\n      download: {max_bytes: 1234}\n',
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(await screen.findByText("Web options"));
  const search = within(screen.getByRole("region", { name: "Search" }));
  await user.click(search.getByRole("switch", { name: "Native" }));
  await user.click(
    screen.getByRole("switch", { name: "Download web resources" }),
  );
  expect(
    parse(screen.getByTestId("source").textContent!).capabilities[0]
      .configuration,
  ).toEqual({
    search: { backends: ["default"], allow_domains: ["example.com"] },
    download: { max_bytes: 1234, enabled: false },
  });
});

it("requires confirmation before turning Bot off and leaves policy untouched on cancel", async () => {
  const initial =
    'schema_version: "1"\nwebui:\n  bot: {enabled: true, instructions: "Keep", interval_seconds: 7200}\n';
  renderFields(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("switch", { name: "Bot" }));
  await screen.findByRole("dialog", { name: "Turn off Bot?" });
  expect(screen.getByTestId("source").textContent).toBe(initial);
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.getByTestId("source").textContent).toBe(initial);
  await user.click(screen.getByRole("switch", { name: "Bot" }));
  await user.click(await screen.findByRole("button", { name: "Turn off" }));
  expect(parse(screen.getByTestId("source").textContent!).webui.bot).toEqual({
    enabled: false,
    instructions: "Keep",
    interval_seconds: 7200,
  });
  expect(screen.queryByRole("combobox", { name: "Bot model" })).toBeNull();
});

it("keeps invalid custom Heartbeat intervals out of the YAML draft", async () => {
  renderFields(
    'schema_version: "1"\nwebui:\n  bot: {enabled: true, interval_seconds: 90}\n',
  );
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Custom interval",
  });
  expect(input.value).toBe("1.5");
  for (const value of ["", "0", "0.5", "1.01", "1441"]) {
    fireEvent.input(input, { target: { value } });
    expect(input.checkValidity()).toBe(false);
    expect(
      parse(screen.getByTestId("source").textContent!).webui.bot
        .interval_seconds,
    ).toBe(90);
  }
  fireEvent.paste(input, { clipboardData: { getData: () => "2.5m" } });
  expect(input.checkValidity()).toBe(true);
  expect(
    parse(screen.getByTestId("source").textContent!).webui.bot.interval_seconds,
  ).toBe(150);
});

it("stores foreground waits as seconds when editing or pasting other units", () => {
  renderFields('schema_version: "1"\n');
  const input = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Foreground wait",
  });
  expect(input.value).toBe("5");
  const source = () => parse(screen.getByTestId("source").textContent!);
  fireEvent.input(input, { target: { value: "-1" } });
  expect(input.checkValidity()).toBe(false);
  expect(source()).not.toHaveProperty("tools");
  fireEvent.paste(input, { clipboardData: { getData: () => "0.025m" } });
  expect(input.checkValidity()).toBe(true);
  expect(
    screen.getByRole("combobox", { name: "Foreground wait unit" }).textContent,
  ).toBe("min");
  expect(source().tools.execution.foreground_wait_seconds).toBe(1.5);
});

async function choose(
  user: ReturnType<typeof userEvent.setup>,
  control: string,
  option: RegExp,
) {
  await user.click(screen.getByRole("combobox", { name: control }));
  await user.click(await screen.findByRole("option", { name: option }));
}

function savedSource() {
  return parse(screen.getByTestId("source").textContent!);
}

it("adds models, changes or inherits the default, and configures built-in subagents", async () => {
  renderFields('schema_version: "1"\n', "agents");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  expect(
    screen.getByText("These settings apply only to native Harness agents."),
  ).toBeTruthy();
  expect(
    within(screen.getByRole("list", { name: "Allowed models" })).getByText(
      "Default",
    ),
  ).toBeTruthy();
  await user.click(
    screen.getByRole("switch", { name: "Let the agent create subagents" }),
  );
  await user.click(screen.getByRole("switch", { name: "Explorer" }));
  fireEvent.change(
    screen.getByRole("spinbutton", { name: "Maximum running subagents" }),
    { target: { value: "4" } },
  );
  await choose(user, "Add model", /Alternate/);
  await user.click(
    screen.getByRole("button", { name: "Set Alternate as default" }),
  );
  expect(savedSource()).toMatchObject({
    agent_creation: {
      allowed_models: ["model-alternate"],
      default_model: "model-alternate",
    },
    subagents: {
      dynamic: { enabled: true },
      max_concurrent: 4,
      include: ["explorer"],
    },
  });
  await user.click(
    screen.getByRole("button", { name: "Set Current chat model as default" }),
  );
  expect(savedSource().agent_creation).toEqual({
    allowed_models: ["model-alternate"],
  });
  await user.click(
    screen.getByRole("button", { name: "Set Alternate as default" }),
  );
  await user.click(screen.getByRole("button", { name: "Remove Alternate" }));
  expect(savedSource().agent_creation).toEqual({});
});

it("keeps saved subagent policy visible but unavailable when only ACP agents are configured", async () => {
  agentCatalog.acpOnly = true;
  const source =
    'schema_version: "1"\nsubagents: {dynamic: {enabled: true}, include: [explorer], max_concurrent: 4}\n';
  renderFields(source, "agents");
  expect(
    screen.getByText(/Unavailable until a native Harness agent/),
  ).toBeTruthy();
  const dynamic = screen.getByRole("switch", {
    name: "Let the agent create subagents",
  });
  const explorer = screen.getByRole("switch", {
    name: "Explorer",
  });
  const limit = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Maximum running subagents",
  });
  expect(dynamic.getAttribute("aria-disabled")).toBe("true");
  expect(explorer.getAttribute("aria-disabled")).toBe("true");
  expect(limit.disabled).toBe(true);
  expect(dynamic.getAttribute("aria-checked")).toBe("true");
  expect(explorer.getAttribute("aria-checked")).toBe("true");
  expect(limit.value).toBe("4");
  await userEvent.setup({ pointerEventsCheck: 0 }).click(dynamic);
  expect(screen.getByTestId("source").textContent).toBe(source);
});

it("separates all agents, selected agents and disabled creation", async () => {
  renderFields('schema_version: "1"\n', "agents");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await choose(
    user,
    "Default for agent-created chats & workers",
    /claude-sonnet · false/,
  );
  expect(savedSource().agent_creation).toEqual({ default_agent: "acp-claude" });
  await user.click(screen.getByRole("button", { name: "Selected only" }));
  expect(savedSource().agent_creation).toEqual({ default_agent: "acp-claude" });
  await choose(user, "Add agent", /Default assistant/);
  expect(savedSource().agent_creation).toEqual({
    allowed_agents: ["agent-default"],
  });
  await user.click(
    screen.getByRole("button", { name: "Set Default assistant as default" }),
  );
  expect(savedSource().agent_creation.default_agent).toBe("agent-default");
  await user.click(
    screen.getByRole("button", {
      name: "Set Same as current agent as default",
    }),
  );
  expect(savedSource().agent_creation).toEqual({
    allowed_agents: ["agent-default"],
  });
  await user.click(
    screen.getByRole("button", { name: "Remove Default assistant" }),
  );
  expect(savedSource().agent_creation).toEqual({ allowed_agents: [] });
  expect(
    screen
      .getByRole("button", { name: "Disabled" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  await user.click(screen.getByRole("button", { name: "All configured" }));
  expect(savedSource().agent_creation).toEqual({});
  expect(
    screen.getByRole("combobox", {
      name: "Default for agent-created chats & workers",
    }).textContent,
  ).toContain("Same as current agent");
});

it("keeps missing policy entries removable and clears their default", async () => {
  renderFields(
    'schema_version: "1"\nagent_creation: {allowed_agents: [agent-missing], default_agent: agent-missing}\n',
    "agents",
  );
  expect(
    within(screen.getByRole("list", { name: "Allowed agents" })).getByText(
      "Unavailable",
    ),
  ).toBeTruthy();
  await userEvent
    .setup()
    .click(screen.getByRole("button", { name: "Remove agent-missing" }));
  expect(savedSource().agent_creation).toEqual({ allowed_agents: [] });
});

it("migrates legacy model settings on either policy edit", async () => {
  const source =
    'schema_version: "1"\nsubagents:\n  dynamic:\n    enabled: true\n    allowed_models: [model-primary]\n    default_model: model-primary\n';
  renderFields(source, "agents");
  expect(screen.getByTestId("source").textContent).toBe(source);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  expect(
    screen
      .getByRole("button", { name: "Clear default for Primary" })
      .getAttribute("aria-pressed"),
  ).toBe("true");
  await choose(user, "Add model", /Alternate/);
  expect(savedSource()).toEqual({
    schema_version: "1",
    agent_creation: {
      allowed_models: ["model-primary", "model-alternate"],
      default_model: "model-primary",
    },
    subagents: { dynamic: { enabled: true } },
  });
  await user.click(
    screen.getByRole("button", { name: "Set Alternate as default" }),
  );
  expect(savedSource().agent_creation.default_model).toBe("model-alternate");
});

it("persists independent Bot selections and updates the inherited Model without clearing an override", async () => {
  const initial =
    'schema_version: "1"\ndefaults:\n  agent: agent-default\nwebui:\n  bot:\n    enabled: true\n';
  renderFields(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const agent = screen.getByRole("combobox", { name: "Bot agent" });
  const model = screen.getByRole("combobox", { name: "Bot model" });
  expect(agent.textContent).toContain("Default (Default assistant)");
  expect(model.textContent).toContain("Default (Primary)");
  expect(screen.getByTestId("source").textContent).toBe(initial);
  await user.click(agent);
  await user.click(await screen.findByRole("option", { name: "Coordinator" }));
  expect(model.textContent).toContain("Default (Alternate)");
  let document = parse(screen.getByTestId("source").textContent!);
  expect(document.webui.bot.agent).toBe("agent-coordinator");
  expect(document.webui.bot.model).toBeUndefined();
  await user.click(model);
  await user.click(await screen.findByRole("option", { name: "Primary" }));
  await user.click(agent);
  await user.click(
    await screen.findByRole("option", { name: "Default (Default assistant)" }),
  );
  document = parse(screen.getByTestId("source").textContent!);
  expect(document.webui.bot.agent).toBeNull();
  expect(document.webui.bot.model).toBe("model-primary");
  await user.click(model);
  await user.click(
    await screen.findByRole("option", { name: "Default (Primary)" }),
  );
  expect(
    parse(screen.getByTestId("source").textContent!).webui.bot.model,
  ).toBeNull();
});

it("keeps unavailable Bot references visible without changing the source", () => {
  const initial =
    'schema_version: "1"\nwebui:\n  bot:\n    enabled: true\n    agent: agent-missing\n    model: model-missing\n';
  renderFields(initial);
  expect(
    screen.getByRole("combobox", { name: "Bot agent" }).textContent,
  ).toContain("agent-missing (unavailable)");
  expect(
    screen.getByRole("combobox", { name: "Bot model" }).textContent,
  ).toContain("model-missing (unavailable)");
  expect(screen.getByTestId("source").textContent).toBe(initial);
});

it("keeps predictions opt-in and automatic titles independently enabled by default", () => {
  renderFields('schema_version: "1"\n');
  const titles = screen.getByRole("switch", {
    name: "Automatically generate chat titles",
  });
  const predictions = screen.getByRole("switch", {
    name: "Suggest follow-ups",
  });
  expect(titles.getAttribute("aria-checked")).toBe("true");
  expect(predictions.getAttribute("aria-checked")).toBe("false");
  fireEvent.click(titles);
  fireEvent.click(predictions);
  expect(parse(screen.getByTestId("source").textContent!)).toMatchObject({
    auto_chat_title: false,
    input_prediction: { enabled: true },
  });
  expect(
    screen.getByRole("combobox", { name: "Title generation model" }),
  ).toBeTruthy();
});

it("selects sync question mode and preserves it when questions are disabled", async () => {
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  renderFields('schema_version: "1"\n');
  const mode = screen.getByRole<HTMLButtonElement>("combobox", {
    name: "Question mode",
  });
  expect(mode.textContent).toContain("Async (floating, non-blocking)");
  await user.click(mode);
  await user.click(
    await screen.findByRole("option", { name: "Sync (blocking)" }),
  );
  await user.click(
    screen.getByRole("switch", { name: "Allow agents to ask questions" }),
  );
  expect(mode.disabled).toBe(true);
  expect(parse(screen.getByTestId("source").textContent!)).toMatchObject({
    tools: { ask_user_question_mode: "sync", enable_ask_user_question: false },
  });
});

it("defaults Inbox posting and automatic reads on and writes their independent opt-outs", () => {
  renderFields('schema_version: "1"\n');
  const inbox = screen.getByRole("switch", {
    name: "Let agents post to Inbox",
  });
  expect(inbox.getAttribute("aria-checked")).toBe("true");
  const automatic = screen.getByRole("switch", {
    name: "Automatically mark Inbox items as read in chats",
  });
  expect(automatic.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(inbox);
  expect(parse(screen.getByTestId("source").textContent!)).toMatchObject({
    inbox: { enabled: false },
  });
  expect(inbox.getAttribute("aria-checked")).toBe("false");
  expect(automatic.getAttribute("aria-checked")).toBe("true");
  fireEvent.click(automatic);
  expect(parse(screen.getByTestId("source").textContent!)).toMatchObject({
    inbox: { enabled: false, auto_mark_read: false },
  });
  expect(automatic.getAttribute("aria-checked")).toBe("false");
});

it("shows why Harness subagents are unavailable in the ACP agent editor", () => {
  renderFields(
    'schema_version: "1"\nkind: acp_agent\nid: acp-one\nname: External ACP\ncommand: mock-acp\n',
  );
  const row = screen
    .getByText("Subagents")
    .closest('[data-slot="settings-row"]') as HTMLElement;
  expect(within(row).getByText("Unavailable")).toBeTruthy();
  expect(
    within(row).getByText(
      "External ACP agents manage any subagents in their own runtime.",
    ),
  ).toBeTruthy();
  expect(within(row).queryByRole("button")).toBeNull();
});

it("auto-fills ACP preset defaults and toggles Antigravity unattended permissions without manual command edits", async () => {
  renderFields(
    'schema_version: "1"\nkind: acp_agent\nid: acp-one\nname: Antigravity\npreset: antigravity\nargs:\n  - acp\n  - --dangerously-skip-permissions\n',
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const skip = await screen.findByRole("switch", {
    name: "Skip permission prompts",
  });
  expect(skip.getAttribute("aria-checked")).toBe("true");
  await user.click(skip);
  expect(parse(screen.getByTestId("source").textContent!)).toMatchObject({
    name: "Antigravity",
    preset: "antigravity",
    args: ["acp"],
  });
  await user.click(screen.getByRole("combobox", { name: "ACP preset" }));
  await user.click(await screen.findByRole("option", { name: /Claude Code/ }));
  const updated = parse(screen.getByTestId("source").textContent!);
  expect(updated).toEqual({
    schema_version: "1",
    kind: "acp_agent",
    id: "acp-one",
    name: "Claude Code",
    preset: "claude_code",
  });
  await user.click(screen.getByRole("combobox", { name: "ACP preset" }));
  await user.click(await screen.findByRole("option", { name: /Antigravity/ }));
  expect(parse(screen.getByTestId("source").textContent!)).toEqual({
    schema_version: "1",
    kind: "acp_agent",
    id: "acp-one",
    name: "Antigravity",
    preset: "antigravity",
    args: ["acp", "--dangerously-skip-permissions"],
  });
});

it("shows Skip permission prompts unchecked when bare Antigravity preset omits args and adds the flag on toggle", async () => {
  renderFields(
    'schema_version: "1"\nkind: acp_agent\nid: acp-bare\nname: Antigravity\npreset: antigravity\n',
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const skip = await screen.findByRole("switch", {
    name: "Skip permission prompts",
  });
  expect(skip.getAttribute("aria-checked")).toBe("false");
  await user.click(skip);
  expect(parse(screen.getByTestId("source").textContent!)).toMatchObject({
    preset: "antigravity",
    args: ["acp", "--dangerously-skip-permissions"],
  });
});

it("shows ACP profile options alongside the policy badge and independent task guidance", async () => {
  renderFields(
    'schema_version: "1"\nagent_creation: {allowed_agents: [acp-claude]}\n',
    "agents",
  );
  const allowed = within(screen.getByRole("list", { name: "Allowed agents" }));
  expect(allowed.getByText("ACP")).toBeTruthy();
  expect(allowed.getByText(/claude-sonnet · false/)).toBeTruthy();
  expect(allowed.getByText("Review implementation changes.")).toBeTruthy();
  await choose(
    userEvent.setup({ pointerEventsCheck: 0 }),
    "Add agent",
    /claude-opus/,
  );
  expect(savedSource().agent_creation.allowed_agents).toEqual([
    "acp-claude",
    "acp-other",
  ]);
});

it("sets the global chat default from an ACP profile option", async () => {
  renderFields('schema_version: "1"\n', "defaults");
  await choose(
    userEvent.setup({ pointerEventsCheck: 0 }),
    "Default agent for new chats",
    /claude-sonnet · false/,
  );
  expect(savedSource().defaults.agent).toBe("acp-claude");
});

it("renders root settings forms even when schema_version is omitted from the YAML", () => {
  function Harness() {
    const [source, setSource] = useState("auto_chat_title: false\n");
    return (
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient()}>
          <ResourceFields
            source={source}
            onChange={setSource}
            group="chats"
            isRoot
          />
          <pre data-testid="source">{source}</pre>
        </QueryClientProvider>
      </MemoryRouter>
    );
  }
  render(<Harness />);
  const toggle = screen.getByRole("switch", {
    name: "Automatically generate chat titles",
  });
  expect(toggle.getAttribute("aria-checked")).toBe("false");
});

it("edits advanced steering, background compaction (preserving threshold), and CodeAct controls", async () => {
  renderFields(
    'schema_version: "1"\nbackground_compaction:\n  enabled: true\n  blocking_threshold: 0.9\n',
    "chats",
  );
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByText("Advanced"));
  await choose(user, "Message steering", /Queued/);
  expect(savedSource().input).toEqual({ steering_mode: "queued" });
  const compaction = screen.getByRole("switch", {
    name: "Background compaction",
  });
  expect(compaction.getAttribute("aria-checked")).toBe("true");
  await user.click(compaction);
  expect(savedSource().background_compaction).toEqual({
    enabled: false,
    blocking_threshold: 0.9,
  });

  cleanup();
  renderFields(
    'schema_version: "1"\nsecurity:\n  shell_review:\n    enable: true\n    model: model-reviewer\n',
    "agents",
  );
  await user.click(screen.getByText("Advanced"));
  const codeact = screen.getByRole("switch", { name: "CodeAct execution" });
  expect(codeact.getAttribute("aria-checked")).toBe("true");
  await user.click(codeact);
  expect(savedSource().tools).toEqual({ enable_codeact: false });
  expect(
    screen.getByText(
      "Enabled using reviewer model-reviewer. Overrides per-agent shell review rules.",
    ),
  ).toBeTruthy();
});

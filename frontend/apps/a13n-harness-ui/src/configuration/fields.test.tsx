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

it("keeps restart-required system edits manual and marks customized settings", async () => {
  const commit = vi.fn();
  const change = vi.fn();
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <ResourceFields
          source={'schema_version: "1"\nprocess: {log_level: DEBUG}\n'}
          group="system"
          onChange={change}
          onCommit={commit}
        />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  const disclosure = screen.getByText("System & storage").closest("details")!;
  expect(disclosure.open).toBe(false);
  expect(within(disclosure).getByText("Customized")).toBeTruthy();
  await userEvent.click(screen.getByText("System & storage"));
  await userEvent.click(
    screen.getByRole("switch", { name: "Terminal update checks" }),
  );
  expect(commit).not.toHaveBeenCalled();
  expect(parse(change.mock.calls[0][0]).process).toEqual({
    log_level: "DEBUG",
    terminal_update_check: false,
  });
});

it("edits MCP arguments as strings even while recovering incomplete transport YAML", async () => {
  renderFields(
    'schema_version: "1"\nkind: mcp_server\nid: mcp-files\nname: Files\ntransport:\n',
  );
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Command"), "files");
  await user.click(screen.getByRole("button", { name: "Add Arguments" }));
  await user.type(screen.getByLabelText("Arguments 1"), "off");
  const text = screen.getByTestId("source").textContent!;
  expect(parse(text, { version: "1.1" }).transport).toMatchObject({
    command: "files",
    arguments: ["off"],
  });
});

it("keeps each chat retention window independent and preserves explicit Never", async () => {
  renderFields('schema_version: "1"\n', "chats");
  const user = userEvent.setup();
  const source = () => parse(screen.getByTestId("source").textContent!);
  const archiveLabel = "Archive inactive chats after";
  const archive = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: archiveLabel,
  });
  const remove = screen.getByRole<HTMLInputElement>("spinbutton", {
    name: "Permanently delete archived chats after",
  });
  const never = screen.getByRole("button", { name: `Never: ${archiveLabel}` });
  expect(archive.value).toBe("30");
  expect(remove.value).toBe("7");
  await user.click(never);
  expect(archive.disabled).toBe(true);
  expect(source().thread_retention).toEqual({ archive_after_days: "never" });
  await user.clear(remove);
  await user.type(remove, "14");
  await user.tab();
  expect(source().thread_retention).toEqual({
    archive_after_days: "never",
    delete_after_archive_days: 14,
  });
  await user.click(never);
  expect(archive.disabled).toBe(false);
  expect(source().thread_retention).toEqual({ delete_after_archive_days: 14 });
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

it("keeps Project environment axes unspecified until explicitly edited", async () => {
  const initial =
    'schema_version: "1"\nkind: project\nid: project-one\nname: Local\nroots: [{path: /one}]\ndefaults: {agent: agent-main}\n';
  renderFields(initial);
  expect(screen.getByTestId("source").textContent).toBe(initial);
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  await user.click(screen.getByRole("combobox", { name: "Default directory" }));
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
        name: "Remove",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  await user.click(
    screen.getByRole("combobox", { name: "New default directory" }),
  );
  await user.click(await screen.findByRole("option", { name: "Local - /one" }));
  await user.click(screen.getByRole("button", { name: "Remove" }));
  expect(
    parse(screen.getByTestId("source").textContent ?? "").defaults,
  ).toEqual({
    agent: "agent-main",
    environment_bindings: [],
    default_environment: "one",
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
  await user.click(screen.getByRole("button", { name: "Change credential" }));
  await user.click(screen.getByRole("combobox", { name: "Credential source" }));
  await user.click(await screen.findByRole("option", { name: "key-work" }));
  expect(parse(screen.getByTestId("source").textContent ?? "")).toEqual({
    ...parse(initial),
    transport: { kind: "websocket", configuration: {} },
    authentication: { kind: "api_key", credential_ref: "key-work" },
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

it.each([undefined, false, true])(
  "edits the new-task summary threshold from the %s setting",
  async (legacyValue) => {
    const root = 'schema_version: "1"\n';
    renderFields(
      legacyValue === undefined
        ? root
        : `${root}webui:\n  new_run_summary_reminder: ${legacyValue}\n`,
      "chats",
    );
    const user = userEvent.setup({ pointerEventsCheck: 0 });
    const toggle = screen.getByRole("switch", {
      name: "Suggest summarizing before a new task",
    });
    const threshold = screen.getByRole<HTMLInputElement>("spinbutton", {
      name: "New-task summary threshold (%)",
    });
    const increase = screen.getByRole<HTMLButtonElement>("button", {
      name: "Increase New-task summary threshold (%)",
    });
    expect(toggle.getAttribute("aria-checked")).toBe(
      String(legacyValue === true),
    );
    expect(threshold.disabled).toBe(legacyValue !== true);
    expect(threshold.placeholder).toBe("50");
    if (legacyValue !== true) await user.click(toggle);
    expect(threshold.disabled).toBe(false);
    await user.type(threshold, "75.5");
    expect(savedSource().webui.new_run_summary_reminder).toEqual({
      enabled: true,
      threshold: 0.755,
    });
    await user.click(toggle);
    expect(threshold.disabled).toBe(true);
    expect(increase.disabled).toBe(true);
    expect(savedSource().webui.new_run_summary_reminder).toEqual({
      enabled: false,
      threshold: 0.755,
    });
    await user.click(toggle);
    expect(threshold.value).toBe("75.5");
    await user.clear(threshold);
    expect(savedSource().webui.new_run_summary_reminder).toEqual({
      enabled: true,
    });
    expect(threshold.placeholder).toBe("50");
  },
);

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
  await user.click(screen.getByText("Shell review"));
  await choose(user, "Risk threshold", /^High$/);
  expect(savedSource().security.shell_review).toEqual({
    enable: true,
    model: "model-reviewer",
    risk_threshold: "high",
  });
});

it("configures ACP and worker follow-up suggestions without discarding them when disabled", async () => {
  renderFields('schema_version: "1"\n', "chats");
  const user = userEvent.setup({ pointerEventsCheck: 0 });
  const source = () => parse(screen.getByTestId("source").textContent!);
  const enable = screen.getByRole("switch", { name: "Suggest follow-ups" });
  const workers = screen.getByRole("switch", {
    name: "Suggest follow-ups in Coordinator workers",
  });
  const model = screen.getByRole<HTMLButtonElement>("combobox", {
    name: "ACP follow-up model",
  });
  expect(workers.getAttribute("aria-checked")).toBe("false");
  expect(model.disabled).toBe(true);
  expect(workers.hasAttribute("data-disabled")).toBe(true);
  await user.click(enable);
  expect(model.disabled).toBe(false);
  expect(workers.hasAttribute("data-disabled")).toBe(false);
  await user.click(model);
  await user.click(await screen.findByRole("option", { name: "Alternate" }));
  await user.click(workers);
  expect(source().input_prediction).toEqual({
    enabled: true,
    model: "model-alternate",
    include_workers: true,
  });
  await user.click(enable);
  expect(model.disabled).toBe(true);
  expect(workers.hasAttribute("data-disabled")).toBe(true);
  expect(source().input_prediction).toEqual({
    enabled: false,
    model: "model-alternate",
    include_workers: true,
  });
  await user.click(enable);
  expect(model.disabled).toBe(false);
  expect(model.textContent).toContain("Alternate");
  expect(workers.hasAttribute("data-disabled")).toBe(false);
  expect(workers.getAttribute("aria-checked")).toBe("true");
  await user.click(model);
  await user.click(
    await screen.findByRole("option", { name: "No ACP suggestions" }),
  );
  await user.click(workers);
  expect(source().input_prediction).toEqual({ enabled: true });
});

it.each([
  ['schema_version: "1"\n', "All eligible tools"],
  ['schema_version: "1"\ntools: {execution: {mode: inline}}\n', "Shell only"],
])(
  "shows the effective execution mode without changing the source",
  (yaml, label) => {
    renderFields(yaml);
    expect(
      screen.getByRole("combobox", { name: "Automatic background execution" })
        .textContent,
    ).toBe(label);
    expect(screen.getByTestId("source").textContent).toBe(yaml);
  },
);

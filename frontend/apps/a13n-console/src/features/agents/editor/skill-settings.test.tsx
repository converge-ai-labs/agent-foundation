import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { initialConfig } from "../configuration";
import { AgentEditor } from "./editor";
import {
  dedupeTriggers,
  describeTrigger,
  normalizeSkillPolicy,
  validateFilePathTrigger,
  validateShellTrigger,
  validateToolGroupTrigger,
  validateToolTrigger,
} from "./skill-triggers";

const SKILL_ID = "sk_0123456789abcdef01234567";
const CONNECTION_ID = "conn_0123456789abcdef01234567";

const http = vi.hoisted(() => ({ GET: vi.fn() }));
vi.mock("../../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test", settings: {} },
    organization: { id: "org_test" },
    can: () => true,
    basePath: "/workspace/test",
  }),
}));
vi.mock("../toolsets", () => ({
  AgentToolsets: () => null,
  useToolsetCatalog: () => ({
    data: {
      items: [
        {
          key: "files",
          display_name: "Files",
          default_enabled: true,
          config_schema: {},
          tools: [
            {
              key: "edit",
              display_name: "Edit file",
              execution_id: "filesystem.edit",
              model_name: "edit",
              default_enabled: true,
              default_permission: "allow",
              deployment_supported: true,
              config_schema: {},
              resource_selector: null,
              supported_permissions: ["inherit", "allow", "ask", "deny"],
            },
          ],
        },
      ],
      discovery_defaults: { connections: true },
      discovery_sources: [
        {
          kind: "connections",
          display_name: "Connections",
          description: "",
          group_name: null,
        },
      ],
    },
  }),
}));
vi.mock("../choices", () => ({
  useAgentChoices: () => ({
    isPending: false,
    skills: { refetch: vi.fn(), isPending: false },
    connections: { refetch: vi.fn(), isPending: false },
    data: {
      models: [],
      providers: [],
      skills: [
        {
          id: SKILL_ID,
          name: "site-release",
          description: "Release docs safely.",
          archived_at: null,
        },
      ],
      connections: [
        {
          id: CONNECTION_ID,
          workspace_id: "ws_test",
          name: "Linear",
          type: "mcp",
          status: "connected",
          version: 1,
          archived: false,
          config: { url: "https://mcp.linear.app/sse" },
        },
      ],
      mcp: [],
      connectors: [],
    },
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      values
        ? key.replace(/\{\{(\w+)\}\}/g, (_, name) => String(values[name] ?? ""))
        : key,
    i18n: { resolvedLanguage: "en" },
  }),
}));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("validates and formats shell, file path, and MCP connection triggers", () => {
  expect(validateShellTrigger("site-cli", "publish")).toEqual({
    ok: true,
    trigger: {
      kind: "shell_command",
      executable: "site-cli",
      subcommands: ["publish"],
    },
  });
  expect(validateShellTrigger("bash", "script.sh").ok).toBe(false);
  expect(validateFilePathTrigger("docs/**").ok).toBe(true);
  expect(validateFilePathTrigger("../secret").ok).toBe(false);
  expect(validateToolTrigger("mcp/conn_linear/*").ok).toBe(true);
  expect(validateToolTrigger("mcp/*").ok).toBe(false);
  const group = { kind: "tool_group", group: "Linear-ops" } as const;
  expect(validateToolGroupTrigger(group.group)).toEqual({
    ok: true,
    trigger: group,
  });
  for (const invalid of [
    "1linear",
    "_linear",
    "linear__ops",
    "a".repeat(33),
    "linear\n",
  ]) {
    expect(validateToolGroupTrigger(invalid).ok).toBe(false);
  }
  expect(
    dedupeTriggers([group, { kind: "tool", tool_id: group.group }, group]),
  ).toEqual([group, { kind: "tool", tool_id: group.group }]);
  expect(
    normalizeSkillPolicy({
      max_blocks_per_skill: 5,
      max_skills_per_checkpoint: 3,
    }),
  ).toEqual({
    max_blocks_per_skill: 5,
    max_skills_per_checkpoint: 3,
  });

  const info = describeTrigger(
    { kind: "tool", tool_id: "mcp/conn_linear/*" },
    {
      connections: [
        {
          id: "conn_linear",
          name: "Linear",
          type: "mcp",
          status: "connected",
        } as never,
      ],
      toolsets: [],
      t: (key) => key,
    },
  );
  expect(info.badge).toBe("Tool");
  expect(info.label).toBe("Linear · All tools");

  expect(normalizeSkillPolicy({}, [])).toBeUndefined();
  expect(
    normalizeSkillPolicy(
      {
        instruction_catalog: "untriggered",
        gate_mode: "reject_and_inline",
        builtin_overrides: {
          "platform-operations": { expose_in_instructions: false },
          stale: { expose_in_instructions: false },
        } as never,
      },
      ["platform-operations"],
    ),
  ).toEqual({
    instruction_catalog: "untriggered",
    gate_mode: "reject_and_inline",
    builtin_overrides: {
      "platform-operations": { expose_in_instructions: false },
    },
  });
});

it("saves Tool Search group, MCP and shell triggers from the Skill editor", async () => {
  http.GET.mockImplementation(async (path: string) => {
    if (path === "/api/v1/skills/{skill_id}/revisions") {
      return {
        data: {
          items: [
            {
              id: "rev_1",
              number: 1,
              config: {
                name: "site-release",
                description: "Release docs safely.",
                expose_in_instructions: false,
                triggers: [
                  {
                    kind: "shell_command",
                    executable: "site-cli",
                    subcommands: ["publish"],
                  },
                ],
              },
            },
          ],
          next_cursor: null,
        },
        response: new Response(null, { status: 200 }),
      };
    }
    if (path === "/api/v1/connections/{connection_id}/tools") {
      return {
        data: {
          items: [{ name: "create_issue", description: "Create an issue" }],
        },
        response: new Response(null, { status: 200 }),
      };
    }
    return {
      data: { items: [], next_cursor: null },
      response: new Response(null, { status: 200 }),
    };
  });

  const user = userEvent.setup();
  const submit = vi.fn();
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <AgentEditor
          id="skill-policy-form"
          initial={{
            ...initialConfig(),
            model: "test-model",
            skills: [{ skill_id: SKILL_ID }],
            connection_tools: [{ connection_id: CONNECTION_ID, tools: null }],
            tool_search: {
              groups: {
                "linear-ops": {
                  description: "Linear operations",
                  connections: [CONNECTION_ID],
                },
              },
            },
          }}
          pending={false}
          error={undefined}
          submit={submit}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );

  // Wait for revision defaults to show on the skill row.
  await screen.findByText(/Hidden from prompt · 1 trigger/);

  // Open Skill Settings dialog.
  await user.click(
    screen.getByRole("button", { name: "Configure site-release" }),
  );
  await screen.findByText("Skill visibility & triggers");
  expect(screen.getByText("site-cli publish")).toBeTruthy();

  // Switch trigger mode to "Add to skill defaults".
  await user.click(screen.getByRole("combobox", { name: "Review triggers" }));
  await user.click(
    await screen.findByRole("option", { name: "Add to skill defaults" }),
  );

  // Pick attached MCP connection ("Linear · All tools") and add trigger.
  const toolSelect = await screen.findByRole("combobox", {
    name: "Choose a tool",
  });
  fireEvent.change(toolSelect, {
    target: { value: `mcp/${CONNECTION_ID}/*` },
  });
  await user.click(screen.getByRole("button", { name: "Add trigger" }));
  expect(
    screen.getByRole("button", { name: "Remove trigger Linear · All tools" }),
  ).toBeTruthy();

  const groupOption = screen.getByRole<HTMLOptionElement>("option", {
    name: "linear-ops · All tools in group",
  });
  expect(groupOption.parentElement?.getAttribute("label")).toBe(
    "Tool Search groups",
  );
  await user.selectOptions(toolSelect, groupOption);
  await user.click(screen.getByRole("button", { name: "Add trigger" }));
  expect(screen.getByText("Tool group")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Remove trigger linear-ops" }),
  ).toBeTruthy();

  // Switch builder to Shell command and add a second subcommand ("site-cli build").
  await user.click(screen.getByRole("button", { name: "Shell command" }));
  fireEvent.change(screen.getByPlaceholderText("For example: site-cli"), {
    target: { value: "site-cli" },
  });
  fireEvent.change(screen.getByPlaceholderText("For example: publish"), {
    target: { value: "build" },
  });
  await user.click(screen.getByRole("button", { name: "Add trigger" }));
  expect(screen.getByText("site-cli build")).toBeTruthy();

  // Apply modal changes to the agent draft.
  await user.click(screen.getByRole("button", { name: "Apply to draft" }));

  // Configure agent-wide prompt visibility & review policy.
  await user.click(
    await screen.findByRole("button", { name: /Prompt visibility & review/ }),
  );
  await user.click(screen.getByRole("combobox", { name: "Prompt catalog" }));
  await user.click(
    await screen.findByRole("option", { name: "Hide triggered skills" }),
  );
  await user.click(
    await screen.findByRole("combobox", { name: "When a trigger matches" }),
  );
  await user.click(
    await screen.findByRole("option", {
      name: "Pause and inline short SKILL.md",
    }),
  );

  // Submit agent form and verify saved config.
  const form = document.getElementById("skill-policy-form")!;
  fireEvent.submit(form);
  expect(submit).toHaveBeenCalledOnce();
  const savedConfig = submit.mock.calls[0][0];
  expect(savedConfig.skill_policy).toEqual({
    instruction_catalog: "untriggered",
    gate_mode: "reject_and_inline",
  });
  expect(savedConfig.skills).toEqual([
    {
      skill_id: SKILL_ID,
      trigger_override: {
        mode: "append",
        rules: [
          { kind: "tool", tool_id: `mcp/${CONNECTION_ID}/*` },
          { kind: "tool_group", group: "linear-ops" },
          {
            kind: "shell_command",
            executable: "site-cli",
            subcommands: ["build"],
          },
        ],
      },
    },
  ]);
});

import { expect, it } from "vitest";
import { botSetupChoices } from "./bot-configuration";
import { readDocument } from "./documents";

const selectors = {
  agents: [
    {
      agent_id: "assistant",
      source_path: "agents/assistant.yaml",
      name: "Assistant",
      kind: "agent",
      model_id: "primary",
    },
    {
      agent_id: "coordinator",
      source_path: "agents/coordinator.yaml",
      name: "Coordinator",
      kind: "agent",
      model_id: "alternate",
    },
    {
      agent_id: "empty",
      name: "No model",
      kind: "agent",
      source_path: "agents/empty.yaml",
    },
    {
      agent_id: "acp",
      name: "External",
      kind: "acp_agent",
      source_path: "acp_agents/external.yaml",
    },
  ],
  models: [
    { model_id: "primary", name: "Primary", route: "test:primary" },
    { model_id: "alternate", name: "Alternate", route: "test:alternate" },
  ],
} satisfies NonNullable<Parameters<typeof botSetupChoices>[1]>;

it.each([
  ["assistant", "{}", "primary", true],
  ["assistant", "{agent: empty}", undefined, false],
  ["assistant", "{agent: empty, model: primary}", "primary", true],
  ["assistant", "{agent: coordinator, model: primary}", "primary", true],
  ["acp", "{}", undefined, false],
  ["acp", "{model: primary}", "primary", true],
  ["assistant", "{agent: acp, model: primary}", "primary", false],
  ["assistant", "{agent: missing, model: primary}", "primary", false],
  ["assistant", "{model: missing}", "missing", false],
])(
  "validates Bot's own agent and model with global agent %s and Bot %s",
  (agent, bot, modelId, canEnable) => {
    const choices = botSetupChoices(
      readDocument(`defaults: {agent: ${agent}}\nwebui: {bot: ${bot}}`),
      selectors,
    );
    expect(choices).toMatchObject({ modelId, canEnable, heartbeat: true });
    expect(choices.agents.map((entry) => entry.agent_id)).toEqual([
      "assistant",
      "coordinator",
      "empty",
    ]);
  },
);

it("preserves an explicit Heartbeat opt-out", () => {
  expect(
    botSetupChoices(
      readDocument("webui: {bot: {heartbeat_enabled: false}}"),
      selectors,
    ).heartbeat,
  ).toBe(false);
});

import type { useSelectors } from "../transport/context";
import type { readDocument } from "./documents";

type Selectors = NonNullable<ReturnType<typeof useSelectors>["data"]>;

export function botSetupChoices(
  document: ReturnType<typeof readDocument>,
  selectors?: Pick<Selectors, "agents" | "models">,
) {
  const get = (key: string) => document?.getIn(["webui", "bot", key]);
  const agents = (selectors?.agents ?? []).filter(
    (agent) => agent.kind !== "acp_agent",
  );
  const models = selectors?.models ?? [];
  const defaultAgent = agents.find(
    (agent) => agent.agent_id === document?.getIn(["defaults", "agent"]),
  );
  const agentId = get("agent");
  const selectedAgent = agentId
    ? agents.find((agent) => agent.agent_id === agentId)
    : defaultAgent;
  const defaultModel = models.find(
    (model) => model.model_id === selectedAgent?.model_id,
  );
  const modelId = get("model") ?? selectedAgent?.model_id;
  return {
    agents,
    defaultAgent,
    defaultModel,
    modelId,
    canEnable:
      (!agentId || !!selectedAgent) &&
      models.some((model) => model.model_id === modelId),
    heartbeat: get("heartbeat_enabled") !== false,
  };
}

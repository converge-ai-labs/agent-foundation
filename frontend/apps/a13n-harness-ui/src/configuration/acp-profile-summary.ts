import type { Schema } from "../transport/client";

const profileKeys = ["model", "thought_level", "reasoning_effort", "mode"];

/** Static resource defaults, independent of any live ACP session. */
export function acpProfileSummary(agent?: Schema<"AgentSummary">) {
  if (agent?.kind !== "acp_agent") return undefined;
  return (
    profileKeys
      .map((key) => agent.default_options?.[key])
      .filter((value) => value !== undefined)
      .join(" · ") || undefined
  );
}

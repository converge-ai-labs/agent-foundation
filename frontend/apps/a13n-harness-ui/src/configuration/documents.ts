import { isMap, isScalar, isSeq, parseDocument, stringify } from "yaml";
import { isCodexRoute } from "../model-route";
import type { Schema } from "../transport/client";

export type ResourceKind =
  | "model"
  | "subscription_group"
  | "web_provider"
  | "agent"
  | "acp_agent"
  | "project"
  | "harness_plugin"
  | "environment_profile"
  | "device"
  | "environment_run_extension"
  | "mcp_server"
  | "subagent";
export const resourceKinds: {
  value: ResourceKind;
  label: string;
  directory: string;
  prefix: string;
}[] = [
  { value: "model", label: "Model", directory: "models", prefix: "model" },
  {
    value: "subscription_group",
    label: "Account group",
    directory: "subscription_groups",
    prefix: "group",
  },
  {
    value: "web_provider",
    label: "Web provider",
    directory: "web_providers",
    prefix: "web-provider",
  },
  { value: "device", label: "Device", directory: "devices", prefix: "device" },
  { value: "agent", label: "Agent", directory: "agents", prefix: "agent" },
  {
    value: "acp_agent",
    label: "ACP agent",
    directory: "acp_agents",
    prefix: "acp",
  },
  {
    value: "project",
    label: "Project",
    directory: "projects",
    prefix: "project",
  },
  {
    value: "harness_plugin",
    label: "Plugin",
    directory: "extensions",
    prefix: "plugin",
  },
  {
    value: "environment_profile",
    label: "Environment",
    directory: "extensions",
    prefix: "environment",
  },
  {
    value: "environment_run_extension",
    label: "Run extension",
    directory: "extensions",
    prefix: "extension",
  },
  { value: "mcp_server", label: "MCP server", directory: "mcp", prefix: "mcp" },
  {
    value: "subagent",
    label: "Markdown subagent",
    directory: "subagents",
    prefix: "subagent",
  },
];
export function template(kind: ResourceKind, id: string): string {
  if (kind === "subagent")
    return `---\nname: ${id.replace(/^subagent-/, "")}\nid: ${id}\ndescription: Describe when to delegate to this subagent.\n---\n\nWrite the subagent instructions here.\n`;
  const fields: Record<Exclude<ResourceKind, "subagent">, object> = {
    model: {},
    subscription_group: {
      provider: "",
      strategy: "ordered",
      allow_credits: false,
      accounts: [],
    },
    web_provider: { type: "", configuration: {} },
    device: {
      device_id: "",
      transport: { kind: "http", configuration: { endpoint: "" } },
      authentication: { kind: "api_key", env: "A13N_DEVICE_TOKEN" },
    },
    agent: { model: null, instructions: "", capabilities: [], subagents: [] },
    acp_agent: {
      preset: "antigravity",
      args: ["acp", "--dangerously-skip-permissions"],
      instructions: "",
    },
    project: { roots: [{ path: "" }], defaults: {} },
    harness_plugin: { plugin_key: "", configuration: {} },
    environment_profile: {
      provider_key: "",
      adapter_key: "",
      provider_configuration: {},
      adapter_configuration: {},
    },
    environment_run_extension: { extension_key: "", configuration: {} },
    mcp_server: { transport: { command: "", arguments: [] } },
  };
  return stringify({
    schema_version: kind === "mcp_server" ? "2" : "1",
    kind,
    id,
    name: kind === "acp_agent" ? "Antigravity" : "Untitled",
    ...fields[kind],
  });
}
export function readDocument(source: string) {
  // Quote strings such as CLI arguments "off" and "yes" for the PyYAML reader.
  const document = parseDocument(source, { compat: "yaml-1.1" });
  if (document.errors.length || !isMap(document.contents)) return null;
  return document;
}

export function duplicateAgentSource(
  source: string,
  document: NonNullable<ReturnType<typeof readDocument>>,
  id: string,
  copyName: (name: string) => string,
) {
  const idNode = document.get("id", true);
  const nameNode = document.get("name", true);
  if (
    !isScalar(idNode) ||
    !idNode.range ||
    !isScalar(nameNode) ||
    !nameNode.range
  )
    return null;

  // JS and the backend interpret some plain scalars differently. Patch only
  // the two identity values so every other field keeps its original meaning.
  return [
    { node: idNode, range: idNode.range, value: id },
    {
      node: nameNode,
      range: nameNode.range,
      value: copyName(nameNode.source ?? String(nameNode.value)),
    },
  ]
    .sort((left, right) => right.range[0] - left.range[0])
    .reduce((content, { node, range: [start, end], value }) => {
      const quoted = JSON.stringify(value).replace(
        /[\u007f-\u009f\u2028\u2029\ufffe\uffff]/gu,
        (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, "0")}`,
      );
      const block =
        node.type === "BLOCK_LITERAL" || node.type === "BLOCK_FOLDED";
      const comment = block && node.comment ? ` #${node.comment}` : "";
      const breaks = block
        ? (source.slice(start, end).match(/(?:\r\n|\r|\n)+$/)?.[0] ?? "")
        : "";
      return `${content.slice(0, start)}${quoted}${comment}${breaks}${content.slice(end)}`;
    }, source);
}

/** Structured controls are safe only when they can represent every entry. */
export function editableAgentLists(raw: {
  capabilities?: unknown;
  subagents?: unknown;
  tools?: unknown;
}) {
  return (
    (raw.capabilities === undefined ||
      (Array.isArray(raw.capabilities) &&
        raw.capabilities.every(
          (item) => item && typeof item.capability === "string",
        ))) &&
    (raw.subagents === undefined ||
      (Array.isArray(raw.subagents) &&
        raw.subagents.every(
          (item) =>
            item &&
            (typeof item.agent === "string" ||
              typeof item.markdown === "string"),
        ))) &&
    (raw.tools == null ||
      (Array.isArray(raw.tools) &&
        raw.tools.every((item) => typeof item === "string")))
  );
}

export function updateDocument(
  source: string,
  path: string[],
  value: unknown,
): string {
  const document = readDocument(source);
  if (!document) throw new Error("Fix the YAML syntax before editing fields.");
  if (value === undefined) {
    if (document.hasIn(path)) document.deleteIn(path);
  } else if (value !== null && typeof value === "object") {
    document.setIn(
      path,
      document.createNode(value, { aliasDuplicateObjects: false }),
    );
  } else {
    // Let YAML update an existing Scalar node in place, retaining its comment.
    document.setIn(path, value);
  }
  return document.toString();
}

export function normalizeModelSourceForSave(source: string): string {
  const document = readDocument(source);
  if (
    document?.get("kind") !== "model" ||
    !isCodexRoute(document.get("route")) ||
    !document.deleteIn(["settings", "openai_reasoning_mode"])
  )
    return source;
  return document.toString();
}

/** Replace only upgraded capability nodes so unrelated YAML comments survive. */
export function applyAgentCapabilityUpgrade(
  source: string,
  capabilities: Schema<"CapabilitySelection">[],
): string {
  const document = readDocument(source);
  const existing = document?.get("capabilities", true);
  if (!document || !isSeq(existing)) return source;
  const old = document.toJS().capabilities as Schema<"CapabilitySelection">[];
  const available = new Set(old.map((_, index) => index));
  existing.items = capabilities.map((item) => {
    const index = old.findIndex(
      (value, index) =>
        available.has(index) &&
        value.capability === item.capability &&
        (item.capability === "web" ||
          JSON.stringify(value.configuration ?? {}) ===
            JSON.stringify(item.configuration ?? {})),
    );
    if (index < 0)
      return document.createNode(item, { aliasDuplicateObjects: false });
    available.delete(index);
    const node = existing.items[index];
    if (isMap(node) && item.capability === "web") {
      node.set(
        "configuration",
        document.createNode(item.configuration ?? {}, {
          aliasDuplicateObjects: false,
        }),
      );
    }
    return node;
  });
  return document.toString();
}

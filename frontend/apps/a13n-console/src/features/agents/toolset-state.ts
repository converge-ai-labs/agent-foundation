import { credentialMode } from "../../shared/provider-authentication";
import type { Schema } from "../../shared/api";

type Tool = Schema["ToolsetDefinition"]["tools"][number];
type Selection = Schema["ToolSelection"];
export type ToolConfig = NonNullable<Selection["config"]>;
export type WebOperation = "search" | "scrape";
export type WebProvider = Schema["Provider"];
export type WebProviderMetadata = Schema["ProviderType"];

export function eligibleWebProvider(
  provider: WebProvider,
  definitions: WebProviderMetadata[],
  operation: WebOperation,
  restricted = false,
) {
  return (
    provider.enabled &&
    definitions.some(
      (definition) =>
        definition.type === provider.type &&
        (credentialMode(definition, provider.config) !== "required" ||
          provider.credential_configured) &&
        !!definition.operations?.includes(operation) &&
        (!restricted ||
          operation !== "scrape" ||
          definition.supports_restricted_scrape === true),
    )
  );
}

export function webBackends(config?: ToolConfig | null): string[] {
  if (Array.isArray(config?.backends))
    return config.backends.filter((id): id is string => typeof id === "string");
  return typeof config?.provider_id === "string" ? [config.provider_id] : [];
}

export function restrictedDomains(config?: ToolConfig | null) {
  return [config?.allow_domains, config?.deny_domains].some(
    (domains) => Array.isArray(domains) && domains.length > 0,
  );
}

export function withWebBackends(
  config: ToolConfig | null | undefined,
  backends: string[],
): ToolConfig {
  const next = { ...config, backends } as ToolConfig;
  delete next.provider_id;
  if (backends[0] !== "native") delete next.native;
  return next;
}

export function selectedPermission(tool: Tool, selection?: Selection) {
  return !selection?.permission || selection.permission === "inherit"
    ? tool.default_permission
    : selection.permission;
}

export function defaultWebBackend(
  tool: Tool,
  selection: Selection | undefined,
  providers: WebProvider[],
  definitions: WebProviderMetadata[],
) {
  const operation = tool.resource_selector?.operation;
  if (!operation) return undefined;
  const restricted = restrictedDomains(selection?.config);
  if (!restricted && selectedPermission(tool, selection) === "allow")
    return "native";
  return providers.find((provider) =>
    eligibleWebProvider(provider, definitions, operation, restricted),
  )?.id;
}

export function toolEnabled(
  groupEnabled: boolean,
  tool: Tool,
  selection?: Selection,
) {
  return groupEnabled && (selection?.enabled ?? tool.default_enabled);
}

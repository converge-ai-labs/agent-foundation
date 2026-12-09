import { credentialMode } from "../../shared/provider-authentication";
import type { Schema } from "../../shared/api";

type Tool = Schema["ToolsetDefinition"]["tools"][number];
type Selection = Schema["ToolSelection"];
export type ToolConfig = NonNullable<Selection["config"]>;
export type WebOperation = "search" | "scrape";
export type WebProvider = Schema["Provider"];
export type WebProviderMetadata = Schema["ProviderType"];

/** The first catalog-proven reason that a provider cannot serve this route. */
export function webProviderIssue(
  provider: WebProvider,
  definitions: WebProviderMetadata[],
  operation: WebOperation,
  restricted = false,
) {
  if (!provider.enabled) return "disabled";
  const definition = definitions.find((item) => item.type === provider.type);
  if (!definition) return "unknown-type";
  if (
    credentialMode(definition, provider.config) === "required" &&
    !provider.credential_configured
  )
    return "missing-credential";
  if (!definition.operations?.includes(operation))
    return "unsupported-operation";
  if (
    restricted &&
    operation === "scrape" &&
    definition.supports_restricted_scrape !== true
  )
    return "unsupported-restricted-scrape";
  return undefined;
}

/** Match exact Service refusals to the catalog explanation shown in the editor. */
export function webCatalogReason(
  id: string,
  provider: Pick<WebProvider, "type"> | undefined,
  issue: ReturnType<typeof webProviderIssue>,
  operation: WebOperation,
): string | undefined {
  if (!provider) return `web_provider ${id} not found`;
  switch (issue) {
    case "disabled":
      return `web_provider ${id} is disabled`;
    case "unsupported-operation":
      return `${provider.type} does not support ${operation}`;
    case "unsupported-restricted-scrape":
      return `${provider.type} cannot restrict scrape domains`;
    case "unknown-type":
      return `Provider type web:${provider.type} is not available`;
    default:
      return undefined;
  }
}

export function webValidationTarget(field: string) {
  const match =
    /^toolsets\.web\.tools\.(search|scrape|fetch|download)(?=\.|$)/.exec(field);
  if (!match) return undefined;
  const backend = /^\.config\.backends\.(\d+)$/.exec(
    field.slice(match[0].length),
  );
  return { tool: match[1], backend: backend ? Number(backend[1]) : undefined };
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
  return providers.find(
    (provider) =>
      !webProviderIssue(provider, definitions, operation, restricted),
  )?.id;
}

export function toolEnabled(
  groupEnabled: boolean,
  tool: Tool,
  selection?: Selection,
) {
  return groupEnabled && (selection?.enabled ?? tool.default_enabled);
}

import { isRecord } from "../../service-client";
import type { Schema } from "../../shared/api";
import {
  validateJsonObject,
  validateSettings,
  withSchemaValues,
} from "../../shared/forms";
import type { SecretStore, SecretStoreType } from "./secret-stores-api";

export type StoreDraft = Pick<SecretStore, "name" | "description" | "enabled">;

function canonical(value: Record<string, unknown>) {
  return JSON.stringify(value, (_key, item: unknown) =>
    isRecord(item)
      ? Object.fromEntries(
          Object.keys(item)
            .sort()
            .map((key) => [key, item[key]]),
        )
      : item,
  );
}

export function configurationChanged(
  type: SecretStoreType | undefined,
  draft: Record<string, unknown>,
  basis: SecretStore | undefined,
) {
  if (!basis || basis.profile !== null || !type) return false;
  const schema = type.configuration_schema;
  return (
    canonical(withSchemaValues(schema, draft)) !==
    canonical(withSchemaValues(schema, basis.config))
  );
}

export function storeMetadata(draft: StoreDraft, basis?: SecretStore) {
  const name = draft.name.trim();
  return {
    ...(name !== basis?.name ? { name } : {}),
    ...(draft.description !== basis?.description
      ? { description: draft.description }
      : {}),
    ...(draft.enabled !== basis?.enabled ? { enabled: draft.enabled } : {}),
  };
}

export function storeConnection(
  type: SecretStoreType,
  config: Record<string, unknown>,
  credential: Record<string, unknown>,
):
  | Required<Pick<Schema["SecretStoreCreate"], "config" | "credential">>
  | undefined {
  const settings = withSchemaValues(type.configuration_schema, config);
  const replacement = withSchemaValues(type.credential_schema, credential);
  try {
    validateSettings(type.configuration_schema, settings);
    validateSettings(type.credential_schema, replacement);
  } catch {
    return undefined;
  }
  if (validateJsonObject(settings) && validateJsonObject(replacement))
    return { config: settings, credential: replacement };
  return undefined;
}

/** Workspace credentials cannot select modes that use host identity. */
export function workspaceCredentialSchema(type: SecretStoreType) {
  const schema = type.credential_schema;
  if (!Array.isArray(schema.oneOf) || !isRecord(schema.$defs)) return schema;
  const definitions = { ...schema.$defs };
  const oneOf = schema.oneOf.filter((choice: unknown) => {
    if (
      !isRecord(choice) ||
      typeof choice.$ref !== "string" ||
      !choice.$ref.startsWith("#/$defs/")
    )
      return true;
    const key = choice.$ref.slice(8);
    const definition = definitions[key];
    if (
      !isRecord(definition) ||
      !isRecord(definition.properties) ||
      !isRecord(definition.properties.mode)
    )
      return true;
    const mode = definition.properties.mode.const;
    if (mode === "ambient" || mode === "kubernetes") return false;
    if (typeof mode === "string" && Object.hasOwn(authLabels, mode))
      definitions[key] = { ...definition, title: authLabels[mode] };
    return true;
  });
  if (type.type === "gcp_secret_manager") {
    const account = definitions.ServiceAccount;
    if (
      isRecord(account) &&
      isRecord(account.properties) &&
      isRecord(account.properties.private_key)
    ) {
      definitions.ServiceAccount = {
        ...account,
        properties: {
          ...account.properties,
          private_key: {
            ...account.properties.private_key,
            contentMediaType: "application/x-pem-file",
          },
        },
      };
    }
  }
  return { ...schema, $defs: definitions, oneOf };
}

const authLabels: Record<string, string> = {
  approle: "AppRole",
  token: "Token",
  static: "Access keys",
  assume_role: "Assume role",
  service_account: "Service account",
  client_credentials: "Client credentials",
  universal_auth: "Universal Auth",
};

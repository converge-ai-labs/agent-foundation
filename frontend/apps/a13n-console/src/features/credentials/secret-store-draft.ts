import { isRecord } from "../../service-client";
import type { Schema } from "../../shared/api";
import {
  validateJsonObject,
  validateSettings,
  withSchemaValues,
} from "../../shared/forms";
import type { SecretStore, SecretStoreType } from "./secret-stores-api";

export type StoreDraft = Pick<SecretStore, "name" | "description" | "enabled">;

function canonical(value: unknown) {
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

export function sameConfiguration(
  left: Record<string, unknown>,
  right: Record<string, unknown>,
) {
  return canonical(left) === canonical(right);
}

export function rebaseConnectionConfiguration(
  draft: Record<string, unknown>,
  reviewed: Record<string, unknown>,
  latest: Record<string, unknown>,
) {
  const next = { ...latest };
  for (const key of new Set([
    ...Object.keys(draft),
    ...Object.keys(reviewed),
  ])) {
    const original = canonical(reviewed[key]);
    // A concurrent change wins for that field so the operator reviews the saved value.
    if (
      canonical(draft[key]) === original ||
      canonical(latest[key]) !== original
    )
      continue;
    if (Object.hasOwn(draft, key)) next[key] = draft[key];
    else delete next[key];
  }
  return next;
}

export function configurationChanged(
  type: SecretStoreType | undefined,
  draft: Record<string, unknown>,
  basis: SecretStore | undefined,
) {
  if (!basis || basis.profile !== null || !type) return false;
  const schema = type.configuration_schema;
  return !sameConfiguration(
    withSchemaValues(schema, draft),
    withSchemaValues(schema, basis.config),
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
): Required<Pick<Schema["SecretStoreCreate"], "config" | "credential">> {
  const configurationSchema = workspaceConfigurationSchema(type);
  const credentialSchema = workspaceCredentialSchema(type);
  const settings = withSchemaValues(configurationSchema, config);
  const replacement = withSchemaValues(credentialSchema, credential);
  validateSettings(configurationSchema, settings);
  validateSettings(credentialSchema, replacement);
  if (!validateJsonObject(settings) || !validateJsonObject(replacement))
    throw new Error("Enter a JSON object.");
  return { config: settings, credential: replacement };
}

function requireNonNullField(schema: Record<string, unknown>, field: string) {
  const properties = schema.properties;
  if (!isRecord(properties) || !isRecord(properties[field])) return schema;
  const { anyOf, default: _default, ...property } = properties[field];
  const choices = Array.isArray(anyOf)
    ? anyOf.filter(
        (choice: unknown) => isRecord(choice) && choice.type !== "null",
      )
    : [];
  return {
    ...schema,
    required: [
      ...new Set([
        ...(Array.isArray(schema.required) ? schema.required : []),
        field,
      ]),
    ],
    properties: {
      ...properties,
      [field]: {
        ...property,
        ...(choices.length === 1
          ? choices[0]
          : choices.length
            ? { anyOf: choices }
            : {}),
      },
    },
  };
}

const workspaceContainer: Record<string, string> = {
  doppler: "config",
  bitwarden_sm: "project_id",
  onepassword_connect: "vault_id",
  onepassword_sdk: "vault_id",
};

/** Workspace stores supply their own container; profiles derive it from a binding. */
export function workspaceConfigurationSchema(type: SecretStoreType) {
  const field = workspaceContainer[type.type];
  return field
    ? requireNonNullField(type.configuration_schema, field)
    : type.configuration_schema;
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
    if (typeof mode === "string" && Object.hasOwn(authLabels, mode)) {
      const variant =
        mode === "assume_role"
          ? requireNonNullField(definition, "source")
          : definition;
      definitions[key] = { ...variant, title: authLabels[mode] };
    }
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

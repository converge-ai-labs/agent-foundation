import { expect, it } from "vitest";
import {
  configurationChanged,
  storeConnection,
  storeMetadata,
  workspaceConfigurationSchema,
  workspaceCredentialSchema,
} from "./secret-store-draft";
import type { SecretStore, SecretStoreType } from "./secret-stores-api";

const definition: SecretStoreType = {
  type: "vault_kv2",
  requires_field: true,
  profiles: ["operator"],
  configuration_schema: {
    type: "object",
    required: ["endpoint"],
    properties: {
      endpoint: { type: "string" },
      mount: { type: "string", default: "secret" },
    },
  },
  credential_schema: {
    type: "object",
    required: ["auth"],
    properties: {
      auth: {
        type: "object",
        required: ["role", "secret"],
        properties: { role: { type: "string" }, secret: { type: "string" } },
      },
    },
  },
};
const reviewed: SecretStore = {
  name: "Test",
  description: "",
  enabled: true,
  config: { endpoint: "https://store.test" },
  profile: null,
  id: "sstore_test",
  type: definition.type,
  version: 2,
  updated_at: "",
  created_at: "",
  updated_by_id: "",
  created_by_id: "",
  workspace_id: "",
  organization_id: "",
};

it("compares effective config without treating defaults or object order as a replacement", () => {
  expect(
    configurationChanged(
      definition,
      { mount: "secret", ...reviewed.config },
      reviewed,
    ),
  ).toBe(false);
  expect(
    configurationChanged(
      definition,
      { ...reviewed.config, mount: "other" },
      reviewed,
    ),
  ).toBe(true);
  expect(
    configurationChanged(definition, {}, { ...reviewed, profile: "operator" }),
  ).toBe(false);
});

it("requires a complete nested credential with a valid config", () => {
  expect(() =>
    storeConnection(definition, reviewed.config, {
      auth: { role: "automation" },
    }),
  ).toThrow(/required property 'secret'/);
  expect(() =>
    storeConnection(
      definition,
      {},
      { auth: { role: "automation", secret: "fixture" } },
    ),
  ).toThrow(/required property 'endpoint'/);
  expect(
    storeConnection(definition, reviewed.config, {
      auth: { role: "automation", secret: "fixture" },
    }),
  ).toEqual({
    config: { endpoint: "https://store.test", mount: "secret" },
    credential: { auth: { role: "automation", secret: "fixture" } },
  });
  expect(
    storeMetadata({ ...reviewed, name: " Test ", enabled: false }, reviewed),
  ).toEqual({ enabled: false });
});

it.each([
  ["doppler", "config"],
  ["bitwarden_sm", "project_id"],
  ["onepassword_connect", "vault_id"],
  ["onepassword_sdk", "vault_id"],
])(
  "requires the %s workspace container without changing the profile schema",
  (type, field) => {
    const rawField = {
      anyOf: [{ type: "string", minLength: 1 }, { type: "null" }],
      default: null,
    };
    const backend = {
      ...definition,
      type,
      configuration_schema: {
        type: "object",
        properties: { [field]: rawField },
      },
    };
    const credential = { auth: { role: "automation", secret: "fixture" } };
    expect(workspaceConfigurationSchema(backend)).toMatchObject({
      required: [field],
      properties: { [field]: { type: "string", minLength: 1 } },
    });
    expect(backend.configuration_schema.properties[field]).toBe(rawField);
    expect(() => storeConnection(backend, {}, credential)).toThrow(
      `required property '${field}'`,
    );
    expect(() =>
      storeConnection(backend, { [field]: null }, credential),
    ).toThrow(/must be string/);
    expect(
      storeConnection(backend, { [field]: "workspace-container" }, credential)
        .config,
    ).toEqual({ [field]: "workspace-container" });
  },
);

it("requires static source keys for workspace AWS AssumeRole", () => {
  const credentialSchema = {
    $defs: {
      AwsKey: {
        type: "object",
        required: ["mode", "access_key_id", "secret_access_key"],
        properties: {
          mode: { const: "static" },
          access_key_id: { type: "string" },
          secret_access_key: { type: "string" },
        },
      },
      AwsAssumeRole: {
        type: "object",
        required: ["mode", "role_arn"],
        properties: {
          mode: { const: "assume_role" },
          role_arn: { type: "string" },
          source: {
            anyOf: [{ $ref: "#/$defs/AwsKey" }, { type: "null" }],
            default: null,
          },
        },
      },
    },
    oneOf: [{ $ref: "#/$defs/AwsKey" }, { $ref: "#/$defs/AwsAssumeRole" }],
  };
  const type = {
    ...definition,
    type: "aws_secrets_manager",
    credential_schema: credentialSchema,
  };
  const assumeRole = { mode: "assume_role", role_arn: "test-role" };
  expect(() => storeConnection(type, reviewed.config, assumeRole)).toThrow(
    /settings\/source must have required property 'access_key_id'/,
  );
  expect(() =>
    storeConnection(type, reviewed.config, { ...assumeRole, source: null }),
  ).toThrow(/source must be object/);
  const sourced = {
    ...assumeRole,
    source: {
      mode: "static",
      access_key_id: "test-key",
      secret_access_key: "test-secret",
    },
  };
  expect(storeConnection(type, reviewed.config, sourced).credential).toEqual(
    sourced,
  );
});

it("filters operator-only identity and marks the GCP service-account PEM as multiline", () => {
  const credentialSchema = {
    $defs: {
      GcpKey: {
        type: "object",
        properties: {
          mode: { const: "service_account" },
          service_account: { $ref: "#/$defs/ServiceAccount" },
        },
      },
      GcpAmbient: {
        type: "object",
        properties: { mode: { const: "ambient" } },
      },
      ServiceAccount: {
        type: "object",
        properties: { private_key: { type: "string", format: "password" } },
      },
    },
    oneOf: [{ $ref: "#/$defs/GcpKey" }, { $ref: "#/$defs/GcpAmbient" }],
  };
  const workspace = workspaceCredentialSchema({
    ...definition,
    type: "gcp_secret_manager",
    credential_schema: credentialSchema,
  });
  expect(workspace.oneOf).toEqual([{ $ref: "#/$defs/GcpKey" }]);
  expect(workspace.$defs).toMatchObject({
    ServiceAccount: {
      properties: {
        private_key: {
          type: "string",
          format: "password",
          contentMediaType: "application/x-pem-file",
        },
      },
    },
  });
  expect(
    credentialSchema.$defs.ServiceAccount.properties.private_key,
  ).not.toHaveProperty("contentMediaType");
});

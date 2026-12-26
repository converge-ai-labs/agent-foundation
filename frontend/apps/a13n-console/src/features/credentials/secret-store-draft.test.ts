import { expect, it } from "vitest";
import {
  configurationChanged,
  storeConnection,
  storeMetadata,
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
  expect(
    storeConnection(definition, reviewed.config, {
      auth: { role: "automation" },
    }),
  ).toBeUndefined();
  expect(
    storeConnection(
      definition,
      {},
      { auth: { role: "automation", secret: "fixture" } },
    ),
  ).toBeUndefined();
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

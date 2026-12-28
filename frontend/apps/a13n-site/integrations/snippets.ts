import { stringify as toml } from "smol-toml";
import { stringify as yaml } from "yaml";
import type { Integration } from "./catalog.ts";

export const authLabels = {
  oauth: "OAuth",
  none: "No authentication",
  bearer: "Bearer token",
  headers: "Static headers",
};
const envName = (value: string) =>
  value.toUpperCase().replace(/[^A-Z0-9]/g, "_");

export interface SetupOptions {
  url?: string;
  harnessAuth?: "bearer";
  oauthScope?: string;
  requirements?: string;
}

export function snippets(item: Integration, setup: SetupOptions = {}) {
  const {
    url = item.url,
    harnessAuth = item.auth,
    oauthScope,
    requirements = item.requirements,
  } = setup;
  const { key, name, auth, header_names, description, documentation_url } =
    item;
  const console = [
    "Connections → New connection",
    item.source === "built-in"
      ? `Search for ${name} and select the preset.`
      : "Choose Custom Remote MCP.",
    `URL: ${url}`,
    `Auth: ${authLabels[auth]}`,
  ];
  if (url !== item.url)
    console.push("Set the endpoint URL above before connecting.");
  if (header_names) console.push(`Header names: ${header_names.join(", ")}`);
  const preset = {
    key,
    name,
    description,
    url,
    auth,
    ...(header_names && { header_names }),
    ...(documentation_url && { documentation_url }),
    ...(requirements && { requirements }),
  };
  const prefix = envName(key);
  const transport: {
    url: string;
    headers?: Record<string, { env: string }>;
    oauth?: { registration: "dcr"; scope?: string };
  } = { url };
  if (harnessAuth === "oauth")
    transport.oauth = {
      registration: "dcr",
      ...(oauthScope && { scope: oauthScope }),
    };
  if (harnessAuth === "bearer")
    transport.headers = { Authorization: { env: `${prefix}_AUTHORIZATION` } };
  if (header_names) {
    // Distinguish tokens that normalize to the same environment variable, e.g. x-key and x_key.
    transport.headers = Object.fromEntries(
      header_names.map((header, i) => [
        header,
        {
          env: `${prefix}_${header_names.length > 1 ? `${i + 1}_` : ""}${envName(header)}`,
        },
      ]),
    );
  }
  const resource = {
    schema_version: "2",
    kind: "mcp_server",
    id: `mcp-${key}`,
    name,
    transport,
  };
  return [
    {
      label: "Console",
      code: console.join("\n"),
      note: setup.harnessAuth
        ? "For token authentication instead of OAuth, choose Custom Remote MCP and Bearer authentication. Use the token type described in the setup guide."
        : undefined,
    },
    {
      label: "service.toml",
      lang: "toml",
      code: toml({ providers: { mcp_servers: [preset] } }).trimEnd(),
      note:
        item.source === "built-in"
          ? "A built-in key overrides the packaged preset. This configures the preset only; create and authorize the connection separately."
          : "This adds a deployment preset. Create and authorize the connection separately.",
    },
    {
      label: "Harness UI YAML",
      lang: "yaml",
      code: yaml(resource, { lineWidth: 0, version: "1.1" }).trimEnd(),
      note:
        `Save as mcp/${key}.yaml.` +
        (harnessAuth === "bearer"
          ? ` Set ${prefix}_AUTHORIZATION to the full Authorization header value: Bearer followed by a space and your token.`
          : harnessAuth === "oauth"
            ? " Requires OAuth dynamic client registration (DCR)."
            : harnessAuth === "headers"
              ? " Set the listed environment variables to your header values."
              : ""),
    },
  ];
}

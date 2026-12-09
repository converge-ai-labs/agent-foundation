import { describe, expect, it } from "vitest";
import {
  webCatalogReason,
  webProviderIssue,
  webValidationTarget,
  type WebProvider,
  type WebProviderMetadata,
} from "./toolset-state";

const provider = {
  id: "selected",
  type: "sample",
  enabled: true,
  credential_configured: true,
  config: {},
} satisfies Pick<
  WebProvider,
  "id" | "type" | "enabled" | "credential_configured" | "config"
> as WebProvider;
const definition = {
  type: provider.type,
  authentication: { mode: "required" },
  configuration_schema: {},
  operations: ["search", "scrape"],
  supports_restricted_scrape: true,
} satisfies Pick<
  WebProviderMetadata,
  | "type"
  | "authentication"
  | "configuration_schema"
  | "operations"
  | "supports_restricted_scrape"
> as WebProviderMetadata;

describe("webProviderIssue", () => {
  it("reports the catalog's first applicable restriction", () => {
    expect(
      webProviderIssue({ ...provider, enabled: false }, [], "search"),
    ).toBe("disabled");
    expect(webProviderIssue(provider, [], "search")).toBe("unknown-type");
    expect(
      webProviderIssue(
        { ...provider, credential_configured: false },
        [definition],
        "search",
      ),
    ).toBe("missing-credential");
    expect(
      webProviderIssue(
        provider,
        [{ ...definition, operations: ["search"] }],
        "scrape",
      ),
    ).toBe("unsupported-operation");
    const unrestricted = { ...definition, supports_restricted_scrape: false };
    expect(webProviderIssue(provider, [unrestricted], "scrape", true)).toBe(
      "unsupported-restricted-scrape",
    );
    expect(
      webProviderIssue(provider, [unrestricted], "scrape", false),
    ).toBeUndefined();
    expect(
      webProviderIssue(provider, [unrestricted], "search", true),
    ).toBeUndefined();
    expect(
      webProviderIssue(provider, [definition], "scrape", true),
    ).toBeUndefined();
  });

  it("uses conditional credential requirements including schema defaults", () => {
    const conditional: WebProviderMetadata = {
      ...definition,
      authentication: {
        mode: "required",
        cases: [{ field: "local", equals: true, mode: "forbidden" }],
      },
      configuration_schema: {
        properties: { local: { type: "boolean", default: true } },
      },
    };
    const noCredential = { ...provider, credential_configured: false };
    expect(
      webProviderIssue(noCredential, [conditional], "search"),
    ).toBeUndefined();
    expect(
      webProviderIssue(
        { ...noCredential, config: { local: false } },
        [conditional],
        "search",
      ),
    ).toBe("missing-credential");
  });
});

it.each([
  ["download", "download", undefined],
  ["fetch.config.max_content_bytes", "fetch", undefined],
  ["search.config.backends.0", "search", 0],
  ["search.config.backends.0.extra", "search", undefined],
  ["scrape.config.allow_domains", "scrape", undefined],
  ["scrape.config.backends", "scrape", undefined],
  ["searchable", undefined, undefined],
])("maps Web error path suffix %s", (suffix, tool, backend) => {
  expect(webValidationTarget(`toolsets.web.tools.${suffix}`)).toEqual(
    tool ? { tool, backend } : undefined,
  );
});

it("ignores the group-only field and similarly named toolsets", () => {
  expect(webValidationTarget("toolsets.web")).toBeUndefined();
  expect(
    webValidationTarget("toolsets.extension.tools.search.config.backends.0"),
  ).toBeUndefined();
});

it.each([
  [undefined, undefined, "web_provider selected not found"],
  [provider, "disabled", "web_provider selected is disabled"],
  [provider, "unsupported-operation", "sample does not support scrape"],
  [
    provider,
    "unsupported-restricted-scrape",
    "sample cannot restrict scrape domains",
  ],
  [provider, "unknown-type", "Provider type web:sample is not available"],
  [provider, "missing-credential", undefined],
  [provider, undefined, undefined],
] as const)(
  "identifies the exact Service reason for %j with issue %s",
  (account, issue, reason) => {
    expect(webCatalogReason(provider.id, account, issue, "scrape")).toBe(
      reason,
    );
  },
);

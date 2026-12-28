import { INTEGRATIONS_PATH } from "../blog/identity.ts";
import { codingPath, managedPath, useCases } from "../use-cases/content.ts";
import type { Integration } from "./catalog.ts";

interface Source {
  label: string;
  url: string;
  verifiedOn: string;
}

export interface Guide {
  key: string;
  summary: string;
  authAndScopes: readonly string[];
  verification: readonly string[];
  troubleshooting: readonly string[];
  sources: readonly Source[];
  relatedUseCases: readonly string[];
}

const verifiedOn = "2026-12-28";
export const guidesByKey: Readonly<Record<string, Guide>> = {
  github: {
    key: "github",
    summary:
      "Connect GitHub’s remote MCP server and verify access to a known pull request. Use a fine-grained token with private repository access limited to your selection.",
    authAndScopes: [
      "Create a fine-grained GitHub personal access token for the account or organization that owns the repository. Choose <strong>Only select repositories</strong> and select your verification repository. Fine-grained tokens also have read-only access to public repositories, including while organization approval is pending.",
      "Grant <strong>Pull requests: Read-only</strong> for the pull request lookup. GitHub includes <strong>Metadata: Read-only</strong> on fine-grained tokens. The check below needs no write permissions.",
      "Save the token in the Connection’s bearer credential field. In Harness UI, use the environment reference in the YAML below. These configurations send a bearer token; they do not use OAuth dynamic client registration.",
    ],
    verification: [
      "After saving a Service Connection, run <code>POST /api/v1/connections/{id}/test</code> with its Connection ID. A healthy result confirms that Service can reach and initialize the server.",
      "Request <code>GET /api/v1/connections/{id}/tools</code> and inspect the current schemas for a read-only pull request lookup. Discovery lists capabilities; repository access is checked on the actual request.",
      "Bind the Connection to a test agent, allow the discovered read tool, and ask for the title and URL of a known pull request in the selected repository. Verify that the response identifies the expected owner, repository, and PR number, and that the URL matches GitHub. Use a private repository you’re authorized to read if you need to confirm private access.",
    ],
    troubleshooting: [
      "<strong>Connection test fails:</strong> Check that the endpoint matches the preset and that the PAT is current. If the request cannot reach GitHub, check the Service deployment’s outbound rules for the MCP destination shown above.",
      "<strong>Tools list succeeds but the PR read is denied or not found:</strong> Check the owner, repository, and PR number, the token’s selected repositories and read permission, and any pending organization approval.",
      "<strong>Read tool is missing or unavailable to the agent:</strong> Inspect the Connection’s tool filter and the agent’s tool permissions. Check the server’s available toolsets against the vendor documentation.",
    ],
    sources: [
      {
        label: "GitHub remote MCP server",
        url: "https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md",
        verifiedOn,
      },
      {
        label: "GitHub fine-grained token setup",
        url: "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token",
        verifiedOn,
      },
      {
        label: "GitHub pull request read permissions",
        url: "https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request",
        verifiedOn,
      },
    ],
    relatedUseCases: [managedPath, codingPath],
  },
};

export const integrationGuidePath = (key: string) =>
  `${INTEGRATIONS_PATH}${key}/`;

export interface PublishedGuide extends Guide {
  integration: Integration;
}

export function joinGuides(
  entries: readonly Integration[],
  guides = guidesByKey,
): PublishedGuide[] {
  const builtIns = new Map(
    entries
      .filter((entry) => entry.source === "built-in")
      .map((entry) => [entry.key, entry]),
  );
  const casePaths = new Set(useCases.map(({ path }) => path));
  return Object.entries(guides).map(([key, guide]) => {
    const integration = builtIns.get(key);
    if (!integration || key !== guide.key)
      throw new Error(
        `Integration guide ${key}: expected a matching built-in catalog key`,
      );
    const vendor =
      integration.documentation_url &&
      new URL(integration.documentation_url).hostname;
    if (
      !vendor ||
      !guide.sources?.length ||
      guide.sources.some((source) => {
        const url = URL.parse(source.url);
        const date = new Date(source.verifiedOn);
        return (
          !source.label.trim() ||
          !url ||
          url.protocol !== "https:" ||
          url.username ||
          url.password ||
          !(url.hostname === vendor || url.hostname.endsWith(`.${vendor}`)) ||
          !/^\d{4}-\d{2}-\d{2}$/.test(source.verifiedOn) ||
          !Number.isFinite(date.getTime()) ||
          date.toISOString().slice(0, 10) !== source.verifiedOn
        );
      })
    )
      throw new Error(
        `Integration guide ${key}: expected verified official sources with ISO dates`,
      );
    for (const path of guide.relatedUseCases)
      if (!casePaths.has(path))
        throw new Error(`Integration guide ${key}: unknown use case ${path}`);
    return { ...guide, integration };
  });
}

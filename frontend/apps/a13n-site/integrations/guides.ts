import { INTEGRATIONS_PATH } from "../blog/identity.ts";
import {
  codingPath,
  managedPath,
  sandboxPath,
  useCases,
} from "../use-cases/content.ts";
import type { Integration } from "./catalog.ts";
import type { SetupOptions } from "./snippets.ts";

interface Source {
  label: string;
  url: string;
  verifiedOn: string;
}

export interface Guide {
  key: string;
  title?: string;
  summary: string;
  setup?: SetupOptions;
  authAndScopes: readonly string[];
  verification: readonly string[];
  troubleshooting: readonly string[];
  sourceRoots: readonly string[];
  sources: readonly Source[];
  relatedUseCases: readonly string[];
}

const verifiedOn = "2026-12-28";
const source = (label: string, url: string): Source => ({
  label,
  url,
  verifiedOn,
});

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
    sourceRoots: [
      "https://github.com/github/github-mcp-server",
      "https://docs.github.com/en",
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
  atlassian: {
    key: "atlassian",
    title: "Atlassian MCP setup for Jira and Confluence",
    summary:
      "Connect Jira, Confluence, Jira Service Management, and Bitbucket Cloud through Atlassian MCP. Verify access with a known Jira work item or Confluence page.",
    setup: { harnessAuth: "bearer" },
    authAndScopes: [
      "Use the v2 endpoint with an Atlassian Cloud account. In Service, create the OAuth Connection and authorize the intended site. Your organization must allow MCP access, and your account must already have permission to read the Jira project or Confluence space. Use a separate connection for each organization.",
      "Atlassian documents OAuth 2.1. The Harness UI YAML instead uses a service account API key, which Atlassian documents as a Bearer credential. Ask your admin to grant <code>read:me</code>, <code>read:account</code>, and only the product read scopes you need. A personal API token uses Basic authentication and is not interchangeable with the service account key.",
      "The preset already points to v2. On <strong>March 1, 2027</strong>, existing v1 clients start receiving v2 tools automatically. Upgrade the URL and reauthorize before then if you still use v1.",
    ],
    verification: [
      "Connect and inspect the available read tools. In Service, test the Connection, inspect its tools, and attach it to a test agent with only the lookup permission it needs.",
      "Ask for the title and status of a known Jira work item such as <code>PROJ-123</code>, or the title and link of a known Confluence page. Include the site URL when more than one site is accessible; confirm the result belongs to the intended site and project or space.",
    ],
    troubleshooting: [
      "<strong>Authentication breaks after migration:</strong> Update the endpoint, clear the client’s cached OAuth client IDs or <code>.well-known</code> credentials as Atlassian directs, and reconnect.",
      "<strong>A site is missing:</strong> Ask the organization admin to check external MCP access and multi-site policy. Reconnect and choose the expected site during consent. With an API key, use the site’s <code>cloudId</code> when the tool requires it.",
    ],
    sourceRoots: ["https://support.atlassian.com/atlassian-ai-gateway/docs"],
    sources: [
      source(
        "Atlassian MCP setup and v2 migration",
        "https://support.atlassian.com/atlassian-ai-gateway/docs/get-started-with-the-atlassian-remote-mcp-server/",
      ),
      source(
        "Atlassian API token authentication",
        "https://support.atlassian.com/atlassian-ai-gateway/docs/configure-authentication-via-api-token/",
      ),
      source(
        "Atlassian connection troubleshooting",
        "https://support.atlassian.com/atlassian-ai-gateway/docs/troubleshoot-and-verify-your-setup/",
      ),
    ],
    relatedUseCases: [managedPath],
  },
  gitlab: {
    key: "gitlab",
    summary:
      "Connect to GitLab over OAuth and verify access to a project, issue, or merge request in the intended namespace.",
    setup: { oauthScope: "mcp" },
    authAndScopes: [
      "On GitLab.com, allow MCP access on the top-level group. The separate Duo Agent Platform toolset requires a Premium or Ultimate top-level group with Duo Agent Platform enabled, or access through GitLab credits, plus permission to use it. For GitLab Self-Managed or Dedicated, use your instance host and confirm MCP is enabled.",
      "Use OAuth with the <code>mcp</code> scope. GitLab documents OAuth 2.0 Dynamic Client Registration (DCR, RFC 7591) and pre-registered OAuth apps. The <code>mcp</code> scope does not restrict individual actions; allow only the read tools needed for the check.",
      "GitLab 19.7 and later can enforce read-only tools with <code>X-Gitlab-Mcp-Server-Read-Only: true</code> if your client supports sending it alongside authentication. The OAuth examples below do not set that header.",
    ],
    verification: [
      "Authorize GitLab and list the tools. Choose a read tool for an existing issue or merge request and enable only that lookup for your test agent.",
      "Ask for the title and URL of a known issue or merge request by full project path and number. Confirm the returned URL uses the expected GitLab host and namespace.",
    ],
    troubleshooting: [
      "<strong>403 <code>insufficient_scope</code>:</strong> GitLab rejects legacy personal access tokens, project access tokens, and group access tokens. Use OAuth with <code>mcp</code> or a fine-grained personal access token with MCP tool Execute and the relevant read permissions. An OAuth token with only <code>mcp</code> is for MCP, not direct REST calls.",
      "<strong>Registration is rate-limited:</strong> GitLab limits DCR to 10 registrations per hour per IP. Shared office and VPN egress count together. Reuse the existing registration or use a pre-registered OAuth app in Service where appropriate.",
    ],
    sourceRoots: [
      "https://docs.gitlab.com/user/model_context_protocol/mcp_server",
    ],
    sources: [
      source(
        "GitLab MCP authentication, scopes, and tools",
        "https://docs.gitlab.com/user/model_context_protocol/mcp_server/",
      ),
    ],
    relatedUseCases: [managedPath, codingPath],
  },
  notion: {
    key: "notion",
    summary:
      "Connect Notion MCP over Streamable HTTP and read a known page in the workspace you authorized.",
    authAndScopes: [
      "Sign in as a member of the intended Notion workspace. Notion rejects workspace guests even if someone shared the verification page with them. Workspace or organization policy may also restrict the MCP client.",
      "Notion uses OAuth authorization code with PKCE S256. Its client docs describe Dynamic Client Registration via the advertised <code>registration_endpoint</code> and also support Client ID Metadata Documents (CIMD). The Harness UI example uses DCR, not CIMD.",
      "Notion MCP uses the signed-in member’s access. Keep the test agent restricted to search or fetch; choosing a read tool does not reduce the member’s underlying permissions.",
    ],
    verification: [
      "Authorize the expected workspace and confirm that Notion search or fetch tools are available.",
      "Ask for the title and URL of a page you know the member can open. Use the full page URL when titles collide, and confirm it matches the expected workspace.",
    ],
    troubleshooting: [
      "<strong>Legacy endpoint:</strong> Notion retires <code>/sse</code> on <strong>February 23, 2027</strong>. The a13n preset already uses Streamable HTTP at <code>/mcp</code>. Update old connections to that endpoint and reconnect.",
      "<strong>Consent or page lookup is denied:</strong> Check workspace membership, client policy, the selected workspace, and the signed-in member’s access to that page before retrying.",
    ],
    sourceRoots: ["https://developers.notion.com/guides/mcp"],
    sources: [
      source(
        "Notion MCP connection, membership, and SSE migration",
        "https://developers.notion.com/guides/mcp/get-started-with-mcp",
      ),
      source(
        "Notion MCP OAuth client registration and PKCE",
        "https://developers.notion.com/guides/mcp/build-mcp-client",
      ),
    ],
    relatedUseCases: [managedPath, sandboxPath],
  },
  context7: {
    key: "context7",
    summary:
      "Connect Context7 with a Bearer API key and look up documentation for a known library and version.",
    authAndScopes: [
      "Create an API key in your Context7 teamspace. The preset uses <code>/mcp</code> with Bearer authentication. Use the key in the Service credential field or keep the full Authorization header value in the environment variable referenced by the Harness UI YAML.",
      "Context7 also documents OAuth 2.0 at the separate <code>https://mcp.context7.com/mcp/oauth</code> endpoint. Use a custom OAuth Connection if your client can authorize that endpoint; the Bearer preset and YAML below are for <code>/mcp</code> only.",
    ],
    verification: [
      "Find the documented <code>resolve-library-id</code> and <code>query-docs</code> tools. Resolve a known public library such as Next.js.",
      "Pass the returned library ID to <code>query-docs</code> and ask about a single feature for the version you use. Check the result against the expected library and version.",
    ],
    troubleshooting: [
      "<strong>OAuth sign-in does not start:</strong> Confirm that the OAuth connection points to <code>/mcp/oauth</code>, not the Bearer preset’s <code>/mcp</code> endpoint.",
      "<strong>Private documentation is missing or requests are limited:</strong> Check that the key belongs to the intended teamspace and that it has access to the library. Review the teamspace’s usage and plan before retrying.",
    ],
    sourceRoots: ["https://context7.com/docs"],
    sources: [
      source(
        "Context7 MCP authentication and tool reference",
        "https://context7.com/docs/resources/all-clients",
      ),
    ],
    relatedUseCases: [codingPath],
  },
  linear: {
    key: "linear",
    summary:
      "Connect Linear MCP with read-only access and verify that you can read a known issue in the intended team.",
    setup: { url: "https://mcp.linear.app/mcp/readonly" },
    authAndScopes: [
      "Linear’s interactive setup uses OAuth 2.1 with Dynamic Client Registration. Sign in to the intended workspace and select only the teams needed. Team selection limits team data; workspace-level data remains available.",
      "Use the read-only endpoint shown below. The packaged <code>/mcp</code> preset is read-write by default; if you keep that endpoint, choose read-only access at consent or request only Linear’s <code>read</code> scope.",
    ],
    verification: [
      "Authorize Linear and inspect the exposed read tools. Choose an issue in a team you selected during consent.",
      "Ask for the title, state, and URL of a known issue key such as <code>ENG-123</code>. Confirm the team and issue key in the result.",
    ],
    troubleshooting: [
      "<strong>401 <code>invalid_token</code>:</strong> Reconnect if authorization expired or was revoked. Use a separate authorization for each workspace.",
      "<strong>Issue not found:</strong> Confirm the issue key, workspace, and authorized team access. Replace a legacy <code>/sse</code> URL with a Streamable HTTP endpoint.",
    ],
    sourceRoots: ["https://linear.app/docs/mcp"],
    sources: [
      source(
        "Linear MCP setup, read-only access, and team scoping",
        "https://linear.app/docs/mcp",
      ),
    ],
    relatedUseCases: [managedPath, codingPath],
  },
  supabase: {
    key: "supabase",
    summary:
      "Scope Supabase MCP to one project and verify access with read-only SQL and a narrow set of tools.",
    setup: {
      url: "https://mcp.supabase.com/mcp?project_ref=YOUR_PROJECT_REF&read_only=true&features=database,docs",
    },
    authAndScopes: [
      "Start with a development project. Supabase’s hosted MCP uses OAuth Dynamic Client Registration by default. Authorize the organization that owns the project and replace <code>YOUR_PROJECT_REF</code> with the target project’s reference before connecting.",
      "Keep <code>project_ref</code> to disable account tools, <code>read_only=true</code> to run SQL as a read-only database user, and only the <code>features</code> groups you use. For a credential-level project restriction, use a scoped PAT or scoped OAuth grant as documented by Supabase.",
    ],
    verification: [
      "Test the scoped connection. List the current tools and confirm that account-level project listing is no longer exposed.",
      "Use a read-only database tool to inspect a known table’s name and columns in the development project. Compare with the expected schema; the test does not need application rows or secrets.",
    ],
    troubleshooting: [
      "<strong>Wrong project or unexpected tools:</strong> Check the project reference and the <code>read_only</code> and <code>features</code> parameters on the saved connection. Check that OAuth was approved in the organization that owns the project.",
      "<strong>Headless job cannot sign in:</strong> Supabase documents a project-scoped PAT for CI. Store it as a Bearer credential and grant only the permissions required by the enabled tools.",
    ],
    sourceRoots: ["https://supabase.com/docs/guides/ai-tools/mcp"],
    sources: [
      source(
        "Supabase MCP authentication, project scoping, and read-only mode",
        "https://supabase.com/docs/guides/ai-tools/mcp",
      ),
    ],
    relatedUseCases: [sandboxPath, codingPath],
  },
  stripe: {
    key: "stripe",
    summary:
      "Connect Stripe MCP to a sandbox and read a known test-mode object before granting any production access.",
    setup: {
      harnessAuth: "bearer",
      requirements:
        "Authorize the intended Stripe sandbox with OAuth or use a sandbox Agent API key as a Bearer credential.",
    },
    authAndScopes: [
      "Enable MCP access for the sandbox in Stripe Dashboard. In Service, start an OAuth Connection and authorize the intended sandbox, keeping only the access needed for the test. Live access is configured separately.",
      "Stripe documents OAuth for interactive clients and Agent API keys for unattended clients. The Harness UI YAML uses a sandbox Agent API key with only the relevant read permissions. Keep it in the environment, not the YAML.",
      "From <strong>January 11, 2027</strong>, full-access secret keys and non-agent restricted keys receive <code>401</code> with an OAuth discovery challenge. Use OAuth or an Agent API key, even if an older preset mentions restricted keys.",
    ],
    verification: [
      "Confirm the authorization or Agent key belongs to the intended sandbox. Discover <code>stripe_api_read</code> and expose only the read tool to a test agent.",
      "Ask for a known test-mode product by ID. Check the result against the sandbox in Stripe Dashboard, and confirm the object is not live. Do not use production IDs or payment operations for this test.",
    ],
    troubleshooting: [
      "<strong>401 after the connection previously worked:</strong> Stripe’s OAuth session has a hard 14-day limit from initial authorization. Refreshing does not extend it. Reconnect and complete consent again; if using a key, confirm it has the Agent badge and belongs to that sandbox.",
      "<strong>Authorization is blocked:</strong> Check the Dashboard MCP access setting for the sandbox and, if applicable, ask IT whether <code>mcp.stripe.com</code> is allowed.",
    ],
    sourceRoots: ["https://docs.stripe.com/mcp"],
    sources: [
      source(
        "Stripe MCP authorization, credentials, and tool reference",
        "https://docs.stripe.com/mcp",
      ),
    ],
    relatedUseCases: [managedPath],
  },
  cloudflare: {
    key: "cloudflare",
    summary:
      "Connect Cloudflare MCP and verify read access to Workers in one Cloudflare account.",
    setup: { harnessAuth: "bearer" },
    authAndScopes: [
      "Cloudflare recommends interactive OAuth. In a Service OAuth Connection, authorize only the account and permissions needed for your lookup. The Harness UI YAML uses Cloudflare’s documented API-token alternative.",
      "For the API-token route, create a token scoped to the target account with Workers Scripts read access. For an account API token include <strong>Account Resources: Read</strong> so the server can determine the account ID. With a user token, pass the intended account ID in the lookup.",
    ],
    verification: [
      "Call the documented <code>whoami</code> tool and confirm the expected user or account identity.",
      "Ask for a read-only list of Workers scripts in the intended account and check for a known script name. Grant only read permissions to the token or OAuth connection; the server can also invoke write APIs with broader credentials.",
    ],
    troubleshooting: [
      "<strong>Permission error or unexpected empty list:</strong> Check the target account ID and Workers read permission. Reauthorize or replace an under-scoped credential only after confirming which permission the lookup needs.",
      "<strong>API token is rejected:</strong> Cloudflare MCP does not currently support tokens with Client IP Address Filtering enabled. Use OAuth if organizational policy requires that restriction for API tokens.",
    ],
    sourceRoots: ["https://github.com/cloudflare/mcp"],
    sources: [
      source(
        "Cloudflare MCP authentication and account tools",
        "https://github.com/cloudflare/mcp",
      ),
    ],
    relatedUseCases: [managedPath, sandboxPath],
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
    // Exact origins and path boundaries also pin vendor-owned GitHub repositories.
    const sourceRoots = guide.sourceRoots.map((url) => new URL(url));
    if (
      !guide.sources.length ||
      guide.sources.some((source) => {
        const url = URL.parse(source.url);
        const date = new Date(source.verifiedOn);
        return (
          !source.label.trim() ||
          !url ||
          url.protocol !== "https:" ||
          url.username ||
          url.password ||
          !sourceRoots.some(
            ({ origin, pathname }) =>
              url.origin === origin &&
              (url.pathname === pathname ||
                url.pathname.startsWith(`${pathname}/`)),
          ) ||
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

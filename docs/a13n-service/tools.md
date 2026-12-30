---
title: Tools and connections
description: Attach built-in capabilities, connect remote Model Context Protocol (MCP) servers, configure OAuth authorization, and enable dynamic tool discovery.
---

Agents in Service interact with environments, the web, and external systems through **built-in toolsets**, **platform tools**, and **Connections** (remote MCP servers and Composio SaaS connectors).

## Built-in toolsets

Inspect available toolsets and schemas via `GET /api/v1/toolsets`, and enable them per agent revision:

| Toolset    | Capability                                                     | Prerequisite                                        |
| ---------- | -------------------------------------------------------------- | --------------------------------------------------- |
| `files`    | Inspect, search, read, and edit workspace files                | Mounted [Environment](environments.md) (default on) |
| `shell`    | Run commands and manage processes                              | Mounted [Environment](environments.md) (default on) |
| `computer` | Desktop screenshot, pointer/keyboard, and accessibility        | Desktop-enabled sandbox template                    |
| `web`      | `search`, `scrape`, `fetch`, and `download`                    | Model-native or Web provider for search/scrape      |
| `memory`   | Read and update attached Memory Spaces                         | Attached [Memory](memory.md)                        |
| `assets`   | Publish environment files to the workspace asset store         | Enabled on the agent revision                       |
| `browser`  | Automate a managed or attached Chromium [Browser](browsers.md) | Thread browser binding                              |

## Platform tools

Enable granular platform groups under **Tools → Platform tools** (`agents`, `models`, `connections`, `skills`, `environment_templates`, `schedules`, `providers`, `execution`) so an agent can inspect or manage workspace resources within the caller's permissions (reads default to `allow`; mutations prompt for approval).

Under **Advanced → Tool availability**, **Platform tools** controls discovery for all selected platform toolsets. With **Discover tools on demand → Group by source**, each toolset with enabled tools has its own discovery group. Choose **Custom groups** to combine related toolsets, such as Agents and Models. In the API, set `tool_search.groups.<name>.platform_groups` to the toolset keys, such as `["agents", "models"]`.

Built-in Agent Composer uses **Group by source** so platform tool definitions load as needed. In an existing workspace, select the candidate Composer revision as the default to adopt this setting.

## Web search and scrape

Configure an ordered `backends` list for `search` and `scrape` in the agent's `web` toolset. Put `"native"` first to prefer the model provider (live web access defaults to `true`; set `native.external_web_access: false` to restrict to cached results), and add Web provider IDs registered under **Providers → Add provider** (Tavily, Brave Search, Firecrawl, Exa, etc.) for Host execution or fallback:

```json
{
  "toolsets": {
    "web": {
      "enabled": true,
      "tools": {
        "search": {
          "enabled": true,
          "config": {"backends": ["native", "wprov_search_123"], "max_results": 5}
        },
        "fetch": {"enabled": true}
      }
    }
  }
}
```

## Connections

If you are choosing how to extend an agent, [compare MCP, Agent Skills, and ACP](https://a13n.dev/blog/mcp-vs-skills-vs-acp/) to decide whether you need external tools, reusable procedures, or a separate runtime.

Register shared remote Streamable HTTP MCP servers or SaaS connectors under **Connections → New connection** or via `POST /api/v1/connections` (requires `write`; using a connection requires `run`):

```json
{
  "type": "mcp",
  "name": "Internal Knowledge Base",
  "auth": "bearer",
  "config": {
    "url": "https://mcp.internal.corp/v1",
    "tools": ["query_handbook", "search_docs"]
  },
  "credential": {"token": "secret_mcp_token_xyz"}
}
```

- Choose **Archive** from a Connection’s menu to hide it from the default list and new Agent choices. Existing Agents and event subscriptions can keep using it. Choose **Status → Archived** to find it and **Unarchive** to show it again.
- **Auth modes:** `none`, `bearer`, `headers`, or `oauth` (`authorization_code` browser flow or `client_credentials` M2M, with automatic token refresh). Test health via `POST /api/v1/connections/{id}/test` and inspect schemas via `GET /api/v1/connections/{id}/tools`.
- **Server instructions:** Set `config.authority` in the API or choose **Server instructions** in Console under **New connection** or **Details**. `operator` (System, the default) applies system instructions for direct connections; `user` passes user-level context, and `none` passes reference data with no instruction authority. Deferred Tool Search groups receive `operator` text in their discovery results. Changing the setting preserves credentials and tool permissions. At `user` or `none`, the model reads the tool catalog as data and invokes tools through a local definition gate. The target tool keeps its identity and permissions. Use `operator` for provider-native MCP, explicit Proxy Tool Search groups, or Live sessions. Each successful gated call uses two `tool_calls_limit` units, and approval cannot override the original arguments.
- **Bind to an agent:** Add entries to `connection_tools` with default `permission` (`"ask"`, `"allow"`, `"deny"`) and per-tool `permissions` overrides. Pass non-secret per-session headers via `mcp_headers`. Disabling a connection immediately blocks subsequent calls.
- **Tool discovery for large catalogs:** Configure `tool_search` on the agent (`{"mode": "native", "sources": {}}` or domain `groups` mapping `connections` and `capabilities`) so tool schemas load on demand. See [Embed MCP Apps](mcp-apps.md) for interactive tool UIs. Automatic Proxy Tool Search leaves these connections ungrouped and keeps their normal tool prefixes.

### Composio connections

Add a `composio` connector provider in workspace settings, then create a Connection for the target SaaS app (Jira, Slack, GitHub, Google Drive, etc.), complete hosted OAuth in your browser, and attach it in `connection_tools`.

### MCP server suggestions

Browse setup examples in the [integrations directory](https://a13n.dev/integrations/), or follow the [GitHub MCP guide](https://a13n.dev/integrations/github/) to set up a bearer token and verify read access to a pull request. Third-party providers can [submit a community listing](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md#mcp-integrations).

Operators can pre-populate recommended MCP endpoints in Console via `service.toml`:

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## Call a tool from a backend

In Console, open **Workspace settings → Service accounts**, select the account, and use **Connection access** to check the connections the application needs. The list shows connected, enabled connections that are not archived. Use the ID, creation time, or **Details** link to identify connections with the same name. The change takes effect immediately and covers all tools the connection exposes, including write tools. Clear a checkbox to revoke direct access. Existing deployment grants for individual tools appear as **Configured tools only**. They keep their original scope until you change the connection.

Use the account's workspace API key. It needs the run verb and the connection must expose the tool. Call `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute` with a JSON body such as `{"arguments":{"project_id":"123"}}`. Control supplies the upstream credentials.

Each request executes once and returns a call ID and status. Successful Composio responses carry the provider result under `result.data`; MCP structured results and content blocks are in `result.data` and `result.content`. Results over 8 MiB return `result_too_large`. Use the call ID to find the execution log. Control logs identifiers, the tool name, status and reason. Arguments and results are excluded. Sending the request again starts a new call. Check the external system after an uncertain write before issuing another.

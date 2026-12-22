---
title: MCP servers
description: Connect stdio and Streamable HTTP MCP servers in Harness UI, configure OAuth DCR and tool filters, and manage host-owned connections and human input.
---

Connect Model Context Protocol (MCP) servers in three steps: register a file under `mcp/*.yaml` beside your root `a13n-harness-ui.yaml` (or under **Settings → Connections → MCP**), select the server on an Agent or Project, and validate with `a13n-harness-ui config validate`.

## Add an MCP server

Save either a **Streamable HTTP** remote transport or a local **stdio command** transport under `mcp/`:

```yaml title="mcp/docs.yaml — Streamable HTTP server"
schema_version: "2"
kind: mcp_server
id: mcp-docs
name: Documentation service
transport:
  url: https://mcp.example.com/mcp
  init_timeout_seconds: 20
  headers:
    Authorization:
      env: DOCS_MCP_AUTHORIZATION
```

```yaml title="mcp/local.yaml — stdio command server"
schema_version: "2"
kind: mcp_server
id: mcp-local
name: Local tools
transport:
  command: /absolute/path/to/mcp-server
  arguments: ["--readonly"]
  environment:
    API_TOKEN:
      env: LOCAL_MCP_TOKEN
```

Enable the server by adding `mcp_servers: [mcp-docs]` on an Agent (`agents/*.yaml`), in a Project's `defaults.mcp_servers`, or in conversation settings (`null` inherits defaults; `[]` selects none). You can also paste standard client `{"mcpServers": {...}}` JSON into **Settings → Connections**.

## MCP field reference

| Field                    | Purpose                                                                                                                                                                                       |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `kind` | `"2"` and `mcp_server`                                                                                                                                                                        |
| `id`, `name`             | Unique `mcp-` ID and display name                                                                                                                                                             |
| `transport`              | Either `{url, init_timeout_seconds, headers, oauth}` (HTTPS, or loopback HTTP without headers) or `{command, arguments, environment}` (launched on Host)                                      |
| `tools`                  | `null`/omitted (all tools), `[]` (no tools), or `[exact_name, ...]` allowlist                                                                                                                 |
| `tool_prefix`            | `true` derives a prefix from the server ID, a string sets it explicitly, and `false` keeps raw tool names.                                                                                    |
| `object_ref_tools`       | Optional list/patterns of tools opted into [Object Reference Transport](../a13n-harness/capabilities.md#object-reference-transport)                                                           |
| `expose_roots`           | Share the Thread’s saved local roots. Defaults to `true` for stdio and `false` for HTTP.                                                                                                      |
| `on_error`               | MCP connection startup: `skip` (default) skips an unavailable server; `raise` propagates the startup error.                                                                                   |
| `authority`              | How to apply server instructions: `operator` (default, system instructions for direct connections), `user` (user context), or `none` (reference data). Serialized resources omit the default. |

Set `authority` on the resource or inside a named `mcpServers` entry. To edit an existing server in the WebUI, open **Settings → Connections**, select the server, and change **Advanced → Server instructions**. The editor keeps saved credentials hidden and leaves tool permissions unchanged.

MCP Roots let a server discover the Thread’s saved local directories by name and `file://` URI. This includes local directories on projectless Threads and excludes Device bindings. A Project edit only changes the defaults for new Threads; use **Apply Project environments** to update an existing Thread.

On upgrade, existing stdio servers without this field start receiving Roots. Set `expose_roots: false` to keep paths private from a command server. Set `expose_roots: true` only for HTTP servers you trust with local absolute paths. This field belongs at the resource level or inside a named `mcpServers` entry.

### Literal values and secret references

Open **Settings → Connections → MCP servers** and select the server. For `transport.headers` or `transport.environment`, choose **Environment variable** (`{env: VAR_NAME}`) to keep credentials out of the file. **Saved value** writes a literal into the file. Leave the row untouched to keep it, choose **Replace** to change it, or remove the row to delete it. Save the connection separately from tool selection.

## Tool names and prefixes

In WebUI, open **Advanced → Tool prefix** for the server. You can also set `tool_prefix` in a YAML server resource or `mcpServers` entry. For example, the server `mcp-openviking` exposes its `write` tool as `openviking_write` by default. Choose a custom prefix to distinguish servers with similar names, or choose **None (raw names)** to keep `write`.

| Where you enter a tool name           | Name to use                                                        |
| ------------------------------------- | ------------------------------------------------------------------ |
| Server `tools` and `object_ref_tools` | The server-native name, such as `write`.                           |
| Tool permission rule                  | The server ID and native name, such as `mcp/mcp-openviking/write`. |
| Agent `tools`                         | The canonical name shown to the model, such as `openviking_write`. |

A Tool Search group replaces the automatic prefix. In the `openviking` group, the model calls `write` by its group and local name, and an Agent `tools` allowlist uses `openviking__write`. A distinct custom prefix stays on the local name; a custom prefix equal to the group is omitted to avoid repeating it.

## OAuth authorization

For HTTPS servers supporting OAuth Dynamic Client Registration (DCR), omit `headers` and configure `transport.oauth`:

```yaml title="mcp/oauth-docs.yaml"
schema_version: "2"
kind: mcp_server
id: mcp-oauth-docs
name: OAuth documentation service
transport:
  url: https://mcp.example.com/mcp
  oauth:
    registration: dcr
    scope: read
```

Open **Settings → Connections** in WebUI, select the server, and click **Connect** to complete browser consent (for remote WebUI deployments, configure the exact public HTTPS origin in `webui.allowed_origins` and route `/oauth/mcp/callback`). Tokens refresh automatically across WebUI and TUI runs sharing the same data root.

## Connection lifetime and protocol

- **Per-Run vs. Host-owned:** By default, MCP clients open per Run. Add server IDs to `mcp.host_owned_servers` in `a13n-harness-ui.yaml` to retain warm connections across Runs (inspect or close via `mcp_status` / WebUI **Connections**).
- **Protocol overrides:** Set `mcp.protocol_overrides` per server ID (`auto`, `legacy`, or `2026-07-28`) when a server requires a specific MCP protocol revision.

## Human input from MCP servers

When an active MCP server requests a form elicitation or URL confirmation, Harness UI surfaces an interactive prompt card in WebUI or TUI outside any tool iframe (`accept` with form content, `decline`, or `cancel`).

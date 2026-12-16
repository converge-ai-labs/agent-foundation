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

| Field                    | Purpose                                                                                                                                                                                         |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `schema_version`, `kind` | `"2"` and `mcp_server`                                                                                                                                                                          |
| `id`, `name`             | Unique `mcp-` ID and display name                                                                                                                                                               |
| `transport`              | Either `{url, init_timeout_seconds, headers, oauth}` (HTTPS, or loopback HTTP without headers) or `{command, arguments, environment}` (launched on Host)                                        |
| `tools`                  | `null`/omitted (all tools), `[]` (no tools), or `[exact_name, ...]` allowlist                                                                                                                   |
| `object_ref_tools`       | Optional list/patterns of tools opted into [Object Reference Transport](../a13n-harness/capabilities.md#object-reference-transport)                                                             |
| `expose_roots`           | Share the Thread’s saved local roots. Defaults to `true` for stdio and `false` for HTTP.                                                                                                        |
| `on_error`               | Startup failure handling (`fail` or `skip` where supported)                                                                                                                                     |
| `authority`              | How to apply server instructions: `operator` (default, system instructions for direct connections), `user` (user context), or `none` (reference data). Serialized resources omit the default.   |
| `tool_prefix`            | Model-visible tool namespace: omitted/`true` derives a prefix from the server ID (default), `false`/`null` keeps server-native names, or a string sets an explicit prefix such as `openviking`. |

Set `authority` on the resource or inside a named `mcpServers` entry. To edit an existing server in the WebUI, open **Settings → Connections**, select the server, and change **Server instructions → Apply as**. The editor keeps saved credentials hidden and leaves tool permissions unchanged.

MCP Roots let a server discover the Thread’s saved local directories by name and `file://` URI. This includes local directories on projectless Threads and excludes Device bindings. A Project edit only changes the defaults for new Threads; use **Apply Project environments** to update an existing Thread.

On upgrade, existing stdio servers without this field start receiving Roots. Set `expose_roots: false` to keep paths private from a command server. Set `expose_roots: true` only for HTTP servers you trust with local absolute paths. This field belongs at the resource level or inside a named `mcpServers` entry.

### Literal values and secret references

Inside `transport.headers` and `transport.environment`, reference secrets with `{env: VAR_NAME}` or `{credential_ref: key-id}` (or `"Bearer ${TOKEN}"` string interpolation where supported) to keep YAML files free of plaintext credentials.

## Tool names and prefixes

Model-facing MCP tools are prefixed by default to keep server tools separate from built-in tools and from other servers. For example, `mcp-openviking` exposes its native `write` and `find` tools as `openviking_write` and `openviking_find`; `mcp-lcu` uses `lcu_`. An explicit `tool_prefix: openviking` selects that prefix, `tool_prefix: false` keeps native names, and selected servers cannot share a prefix.

The resource `tools` allowlist and `object_ref_tools` always match server-native names. Permission rules also keep the stable identity `mcp/<server-id>/<server-native-name>`, for example `mcp/mcp-openviking/write`. Agent `tools` allowlists and ToolSearch group calls use the model-visible prefixed name, such as `openviking_write` or `knowledge__openviking_find`. Existing recipes captured before prefixing was introduced retain their original unprefixed names.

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

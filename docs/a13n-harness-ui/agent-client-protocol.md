---
title: Connect an ACP client to Harness UI
description: Use Harness UI as an ACP v1 agent in Zed or JetBrains, or launch it over stdio from another program without interactive approvals.
---

`a13n-harness-ui acp` serves [Agent Client Protocol (ACP)](https://agentclientprotocol.com/) v1 over `stdin` and `stdout` on macOS, Linux, and Windows, backed by your local Harness UI configuration and durable SQLite Threads. Diagnostics go to `stderr`.

## Connect your editor

Find the executable's absolute path with `command -v a13n-harness-ui` on macOS or Linux, or `(Get-Command a13n-harness-ui).Source` in Windows PowerShell. An absolute path works even if your editor uses a different `PATH`.

In Zed, add a custom agent to your settings:

```json
{
  "agent_servers": {
    "Harness UI": {
      "type": "custom",
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

In JetBrains AI Assistant, add a custom ACP agent (for clients configured through `~/.jetbrains/acp.json`):

```json
{
  "agent_servers": {
    "Harness UI": {
      "command": "/absolute/path/to/a13n-harness-ui",
      "args": ["acp"]
    }
  }
}
```

Select **Harness UI** in the client. If the client offers **Set up Harness UI**, select it to connect a Model and configure an Agent in a terminal, then retry the session. You can also run `a13n-harness-ui acp --setup` yourself or follow the [Harness UI setup guide](setup.md). After setup, send a short prompt. In interactive mode, Harness UI forwards tool approval requests to the editor with one-shot **Allow once** and **Reject once** choices (saved permission rules remain unchanged).

To select another configuration tree, pass global flags before `acp`:

```json
"args": ["--config", "/absolute/path/to/a13n-harness-ui.yaml", "acp"]
```

Both `acp` and `acp --setup` accept the global `--config`, `--data-root`, and `--no-update-check` flags. Use the same configuration and data paths for your editor and setup. `--resume`, `--agent`, `--environment-mode`, and `--environment-profile` are rejected on startup because ACP selects Threads over the protocol and uses configured Agent and Environment defaults.

## Run from another program

Spawn `a13n-harness-ui acp --unattended` with pipes for `stdin` and `stdout`, attach an ACP v1 client to those pipes, and read diagnostics from `stderr`:

1. Call `initialize`.
2. Call `session/new` with an absolute workspace `cwd`, or `session/resume` with an existing session ID and its first saved local root (resume failures return an error without creating a new session).
3. Send `session/prompt`, follow live `session/update` notifications while awaiting the response, and use `session/cancel` to stop an active turn. Wait for the terminal prompt result before treating streamed text as the final answer.

Use `auth/status` to check local credentials and `session/options` to preview Model controls. On `session/new`, `session/load`, `session/resume`, or `session/fork`, send the complete `additionalDirectories` list alongside `cwd`. Omitting it selects only `cwd`. Send `configOptions` in order, with the Model first, and use `systemPrompt` with `mode: "append"` for text instructions. Resend these settings when reopening. Prompts accept images, audio and embedded resources. The client supplies the content; Harness UI does not fetch resource links.

In a local Full Control session, the editor can receive file locations and diffs for files under the selected roots. When the session also mounts a remote Device, Harness UI omits these hints so the editor does not open a local file with the same path.

Use `session/status` to distinguish `open` from `saved`. `session/load` replays saved text and tool calls; `session/resume` skips replay. `session/fork` opens an independent copy at the same `cwd`. Rename it with `session/set_title`. `session/close` stops the current turn and keeps the Thread. `session/archive` also hides it from the default list. Use `session/list` with `archived: "only"`, then `session/unarchive` to restore it. `session/delete` permanently removes the Thread.

Unattended mode hides tools that need external input or have an effective `ask` or `deny` permission. Configured MCP tools and other non-interactive tools remain available under their usual permissions. Shell remains available where permitted, and any Shell command whose review requires human approval fails that tool call. A Thread with a saved pending decision blocks admission until you resolve it in an interactive surface (TUI or WebUI). For a single headless prompt, use [`a13n-harness-ui run`](command-reference.md#run), which always runs unattended.

## Use the a13n profile

A standard ACP client can render tool progress, file diffs that map to the local workspace, session titles, available commands, and observed usage. Clients that support ACP notices, compaction, and subagents can request those features during `initialize`.

### Inspect the current session

Type `/status`, `/context`, `/usage`, `/tools`, `/work`, `/subagents`, `/executions`, or `/config` in an interactive ACP session. These commands read the current Thread without calling a model or adding a message to its history. `/usage root` limits the totals to the root Agent; `/usage subagents` shows descendants. Unattended sessions require explicit slash-command opt-in.

For programmatic inspection, call `_a13n/inspect` with the admitted `sessionId`. For example, use `sections: ["context", "usage", "inventory"]` to get current context occupancy, observed cumulative Thread usage, and the inventory. The same request accepts `transcript`, `savedOutput`, and `childOutput` reads. Use the cursors and saved-output targets the server returns. You can inspect a Thread while a prompt is running.

### Negotiate structured updates

The `initialize` response advertises `dev.a13n.harness-ui` (`version: 2`) and its features. Standard ACP stays on `protocolVersion: 1`. Profile-aware clients can send the following `clientCapabilities` on `initialize`:

```json
{
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "events": true,
      "contextBreakdown": true,
      "slashCommands": true
    }
  }
}
```

The `version` field is optional in requests; if supplied, it must be `2`. `events` enables `_a13n/event`, detailed usage reports, and citation patches. A citation patch is an empty `agent_message_chunk` with the native `messageId` of the text it annotates. `contextBreakdown` adds the optional text-character breakdown. `slashCommands` enables local commands in unattended sessions. Without these options, a client can still use standard ACP updates and read `_a13n/inspect`.

Use `usage_update` to render the current context window and known cumulative USD cost. The prompt result's `usage` measures the current turn. Thread totals in profile metadata distinguish root and descendant usage and identify unknown model costs. Usage report chunks describe changes, so use the reported Thread totals for aggregate displays.

For identified steering, supply a fresh `turnId` and per-block `inputIds` under the profile namespace in prompt `_meta`. `_a13n/input_accepted` confirms that an input entered the primary request; `_a13n/steer` addresses the open turn with `sessionId`, `turnId`, `inputId`, and `text`. Do not replay a steering input after a connection loss or `delivery: "unknown"`. On success, the prompt result's profile metadata identifies the committed answer with `finalMessage` when available.

### Pass session-scoped MCP servers

Send trusted stdio, Streamable HTTP or SSE entries in `mcpServers` each time you open a session. Use HTTPS for remote servers. Loopback servers can use HTTP with authorization headers. Servers start on demand for a Run.

**With `--unattended`, omitting `unattendedSafeMcpServers` allows every supplied server to start.** To block all client-supplied servers, send `[]`. To allow only selected servers, list their names as shown below. Tool permissions still apply, and unattended servers cannot request human input. Check `omittedMcpServers` for excluded entries:

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 2,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

`_meta["dev.a13n.harness-ui"].omittedMcpServers`: `[{"name": "...", "reason": "unattended_safety_not_declared"}]`

Use the [WebUI management MCP endpoint](http-api.md#manage-projects-threads-and-inbox-over-mcp) separately for Project, Thread, and Inbox management.

> [!WARNING]
> The ACP process runs under the configured Harness UI Environment; editor sandbox rules do not apply to it. Supply only trusted stdio MCP commands, as they execute directly on the ACP host.

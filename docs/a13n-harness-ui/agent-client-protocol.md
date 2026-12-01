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

Unattended mode hides tools that need external input or have an effective `ask` or `deny` permission. Configured MCP tools and other non-interactive tools remain available under their usual permissions. Shell remains available where permitted, and any Shell command whose review requires human approval fails that tool call. A Thread with a saved pending decision blocks admission until you resolve it in an interactive surface (TUI or WebUI). For a single headless prompt, use [`a13n-harness-ui run`](command-reference.md#run), which always runs unattended.

## Use the a13n profile

The `initialize` response advertises `dev.a13n.harness-ui` (`version: 1`) under `_meta`. Standard ACP clients can ignore this namespace; profile-aware clients gain inventory discovery, usage reporting, strict steering, and unattended session MCP declarations:

| Message / method                          | Placement / direction                              | Fields and behavior                                                                                                                                                                      |
| ----------------------------------------- | -------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `initialize`                              | Response `_meta["dev.a13n.harness-ui"]`            | Reports `version: 1` and whether the agent is `unattended`.                                                                                                                              |
| `_a13n/inventory`                         | `sessionId`                                        | Lists models, reasoning options, Skills, selected MCP server names, and omitted entries with reasons. Tool omissions reflect the last prepared Run, when available.                      |
| `session/set_config_option`               | Standard ACP request (between turns)               | Sets connection-local `model` and `thought_level` overrides without modifying saved defaults (cleared on resume).                                                                        |
| `session/prompt`                          | Request `_meta["dev.a13n.harness-ui"]`             | Optional fresh `turnId` (enables `_a13n/steer`) and `inputIds` (one unique ID per content block).                                                                                        |
| `_a13n/input_accepted`                    | Server notification                                | `{"sessionId", "turnId", "inputId"}` emitted when the input enters the primary model-request checkpoint.                                                                                 |
| `_a13n/steer`                             | Request (`sessionId`, `turnId`, `inputId`, `text`) | Returns `{"delivery": "accepted" \| "not_delivered" \| "unknown"}`. `not_delivered` means that turn did not receive the input; on `unknown` or connection loss, do not replay the input. |
| `session/update` and `_a13n/usage_report` | Server notifications                               | `usage_update` carries `usageReport` when context size and occupancy are known. Otherwise the server sends `_a13n/usage_report`. Standard ACP clients may ignore the extension.          |
| `session/prompt` result                   | Response `_meta["dev.a13n.harness-ui"]`            | Carries `finalOutput`, `finalOutputOmitted`, and committed `finalMessage` (`continuationId`, `position`), separating the committed final answer from earlier live commentary.            |

Use a new `turnId` for each prompt where you supply an ID in the same session and connection. The server only tracks the open turn, so the client must prevent reuse.

### Pass session-scoped stdio MCP servers

Pass stdio MCP entries in `mcpServers` on `session/new` or `session/resume` (they are connection-local and must be sent again after reconnecting). In `--unattended` mode, list the client-supplied stdio commands you trust to start without a person under `_meta["dev.a13n.harness-ui"]` in the same request. This declaration only permits launch. Each tool call still follows the configured permissions, and MCP servers cannot ask the user for input through elicitation:

```json
{
  "cwd": "/absolute/path/to/workspace",
  "mcpServers": [
    { "name": "repo-tools", "command": "/absolute/path/to/mcp-server", "args": [], "env": [] }
  ],
  "_meta": {
    "dev.a13n.harness-ui": {
      "version": 1,
      "unattendedSafeMcpServers": ["repo-tools"]
    }
  }
}
```

Undeclared entries in unattended mode do not launch and are reported in `_meta["dev.a13n.harness-ui"].omittedMcpServers` (`[{"name": "...", "reason": "unattended_safety_not_declared"}]`).

Use the [WebUI management MCP endpoint](http-api.md#manage-projects-threads-and-inbox-over-mcp) separately for Project, Thread, and Inbox management.

> [!WARNING]
> The ACP process runs under the configured Harness UI Environment; editor sandbox rules do not apply to it. Supply only trusted stdio MCP commands, as they execute directly on the ACP host.

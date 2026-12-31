---
title: Configuration reference
description: Reference for Harness UI's root a13n-harness-ui.yaml file, resource directories, precedence rules, built-in tools, memory, and WebUI server settings.
---

Harness UI reads `a13n-harness-ui.yaml` and the resource directories beside it: `models/`, `agents/`, `acp_agents/`, `projects/`, `devices/`, `extensions/`, `mcp/`, `subagents/`, `subscription_groups/`, and `web_providers/`.

## Locate and validate your files

```console
a13n-harness-ui config path
a13n-harness-ui config validate
```

Default root path: `~/.a13n-harness-ui/a13n-harness-ui.yaml`. Pass `--config /path/to/a13n-harness-ui.yaml` before any subcommand to use an alternate tree.

`config path` resolves paths without reading YAML. `config validate` checks the candidate files and installed extensions. Neither command starts the App, imports logins, or changes the data root. `config show` and `config subagents` start the App and read the accepted configuration.

| Resource directory / file    | Owns                                                                                                         |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `models/*.yaml`              | [Provider connections, credentials, and request settings](models-and-authentication.md#model-file-reference) |
| `agents/*.yaml`              | [Instructions, Model selection, Capabilities, and children](agents-and-subagents.md#agent-file-reference)    |
| `web_providers/*.yaml`       | [Reusable Host search/scrape accounts](native-and-web-tools.md#web-provider-accounts)                        |
| `subscription_groups/*.yaml` | [Ordered subscription account groups](models-and-authentication.md#account-store-locations)                  |
| `projects/*.yaml`            | [Working roots, Device bindings, and defaults](environments-and-projects.md#project-file-reference)          |
| `devices/*.yaml`             | [Remote Envd Device connections](environments-and-projects.md#add-device-bindings)                           |
| `mcp/*.yaml`                 | [MCP server definitions](mcp.md#mcp-field-reference)                                                         |
| `subagents/*.md`             | [Lightweight Markdown subagents](agents-and-subagents.md#write-a-markdown-subagent)                          |
| `AGENTS.md`                  | [Global agent instructions](agents-and-subagents.md#instructions-and-guidance)                               |

## What wins and when edits apply

New conversations resolve defaults in order: **explicit CLI/UI choice → Project defaults → Agent defaults → root `defaults`**. Active Runs keep their captured configuration; edits apply to subsequent Runs.

Harness UI defaults to `run_configuration.private_network_access: allow_local` so native chats can reach local models and tools. Set the root value to `deny` to restrict direct connections to public addresses. An Agent YAML resource may set `private_network_access` at its top level. A Thread’s configuration may set the same field and takes precedence over its Agent; set an override to `null` to inherit. Changes apply to later Runs.

## Minimal root file

```yaml title="a13n-harness-ui.yaml"
schema_version: "1"
defaults:
  agent: agent-coder
  environment_profile: environment-native
```

## Built-in tools and subagents

```yaml title="a13n-harness-ui.yaml — tools, input, and subagents"
tools:
  enable_ask_user_question: true
  ask_user_question_mode: async
  enable_codeact: true
  execution:
    mode: auto
    foreground_wait_seconds: 5
  interaction_timeout_seconds: 120
input:
  steering_mode: immediate # or queued
agent_creation:
  allowed_agents: null # omit/null for all agents, [] to disable, or list IDs
  default_agent: null
  allowed_models: [model-primary]
  default_model: model-primary
subagents:
  include: [explorer, code-reviewer, executor]
  max_concurrent: 8
  dynamic:
    enabled: true
```

- `tools.enable_ask_user_question` / `enable_codeact`: Global switches that gate both automatic and explicit Agent selections.
- `tools.ask_user_question_mode`: `async` (default) lets interactive Agents keep working while you answer in [WebUI](webui.md#pending-questions-approvals-and-external-results) or [the terminal](everyday-use.md#approvals-and-questions). Choose `sync` for questions that pause the Run. In WebUI, change the mode in **Settings → Chats**.
- `tools.execution`: `mode: auto` (default) hands eligible Host tools, including CodeAct and downstream MCP calls, to the background after five seconds. This applies to native and ACP Agents. Set `mode: inline` to keep waiting for those calls; process-backed Shell still hands off after `foreground_wait_seconds`. In WebUI, open **Settings → Agents → Policies & execution → Tool execution**.
- `input.steering_mode`: `immediate` (default) interrupts model generation or releases supported tool waits; `queued` delivers at the next safe boundary.
- `agent_creation`: Governs allowed/default Agents and Models for agent-initiated creation; legacy `subagents.dynamic.{allowed_models, default_model}` keys continue to lift into `agent_creation` at load time (with conflict checking) and migrate automatically when saved in WebUI.

Model, native Agent, and ACP Agent YAML each accept an optional `description` (up to 2048 characters). Describe the tasks the resource is suited for; keep execution instructions in the Agent’s `instructions` field.

## Shell review shortcut

Open **Settings → Agents → Policies & execution → Shell review** to review `environment.shell_exec` calls in both root and child Runs. You can also set `security.shell_review` in `a13n-harness-ui.yaml`:

```yaml title="a13n-harness-ui.yaml — security.shell_review"
security:
  shell_review:
    enable: true
    model: model-reviewer
    risk_threshold: extra_high
    on_flagged: approval_required
    on_error: allow
```

See [Configure shell review](configuration-recipes.md#configure-shell-review) for approval thresholds and Codex Guardian linking.

## Context recovery

Automatic context recovery is enabled by default to recover from provider context-window overflow independently of proactive compaction.

## Display settings

Choose the WebUI appearance and notifications in **Settings → Preferences**. Set terminal display defaults in **Settings → Health & updates → Terminal CLI** or under `display` in `a13n-harness-ui.yaml`.

Set instance-wide Inbox options (`inbox.enabled` and `inbox.auto_mark_read`, both defaulting to `true`) in `a13n-harness-ui.yaml` or **Settings → Chats → Behavior → Advanced**. See [Read your Inbox](webui.md#read-your-inbox) for what each switch controls.

## Follow-up suggestions

Open **Settings → Chats → Behavior → Advanced** and turn on **Suggest follow-ups**. After a reply, a suggestion may appear in the empty composer. Press Tab to insert it or Escape to dismiss it. You decide whether to send it.

Native chats use the model and context from the last reply. For ACP chats, pick an **ACP follow-up model**; Harness UI sends a short excerpt of the conversation, Thread and task summaries, and selected excerpts from enabled memory. If the conversation has no human-written text, the model also gets a brief excerpt of global guidance to help it choose a language. Turn on **Suggest follow-ups in Coordinator workers** if you also want suggestions in worker chats. These settings correspond to `input_prediction.enabled`, `input_prediction.model`, and `input_prediction.include_workers` in `a13n-harness-ui.yaml`.

## Chat titles

Open **Settings → Chats → Behavior → Advanced** to choose the title model or give it instructions such as “Use English and keep titles under five words.” The same instructions (`chat_title_instructions` in `a13n-harness-ui.yaml`) apply to new chats and **Rename chat → Generate title**. Turning off automatic titles leaves **Generate title** available.

Title requests send up to 4,000 characters of your global `AGENTS.md` to the title model for reference. Without custom instructions, the title follows the language of your messages and uses the global communication preference only when there is no clear language, such as for an image alone.

Chat title URL hints use public destinations only and respect the Run’s host rules, even when the Run allows private network access.

## Chat retention

Harness UI archives eligible chats after 30 days of inactivity and permanently deletes eligible archived chats after 7 days. Change these windows under **Settings → Chats → Behavior → Chat retention**, or set `thread_retention.archive_after_days` and `thread_retention.delete_after_archive_days` in the root YAML. Use a positive whole number of days or `never` for either setting. The accepted policy applies at the next maintenance sweep.

Pinned and starred chats, open **Needs you** Inbox items, active direct shares, unsent drafts, scheduled chats, and active work are protected. In **Archived chats**, check the remaining grace time or restore a chat to restart its inactivity clock.

## File memory

Enable persistent Global and Project Markdown memory under `memory/`:

```yaml title="a13n-harness-ui.yaml — memory"
memory:
  enabled: true
  auto_organize:
    enabled: true
    model: model-primary
```

View memory files and organization history in WebUI's **Memory** panel.

## Media understanding and voice input

- `media_understanding` (`image`, `audio`, `video`): Fallback saved Model IDs when the active Model cannot read that media natively. See [Media understanding defaults](models-and-authentication.md#media-understanding-defaults).
- `dictation`: Configure Codex subscription or audio-input Model voice dictation in **Settings → Chats → Voice** (see [Voice input](webui.md#voice-input)).

## Local envd runtime

Configure the managed or custom `a13n-envd` executable, local Computer Use (`computer_use: true`), and resource monitoring interval (`monitoring_interval_seconds: 60`, range 10–60) under `envd:` in `a13n-harness-ui.yaml`. See [Manage local envd](environments-and-projects.md#manage-local-envd).

## Host browser

Use `browser.mode` in `a13n-harness-ui.yaml` to prepare the Host browser at startup (`auto`, the default) or turn it off (`disabled`). The local backend accepts absolute paths in `browser.executable` and `browser.vnc_executable`. Save and restart Harness UI to apply changes.

Set `defaults.browser_bindings` in a Project file to choose the browsers for its conversations. Use `host` or configured Device IDs, each once. The first entry is the default. For example, `browser_bindings: [device-studio, host]` selects `device-studio` first. Use `[]` to turn off browser tools or change the selection in the conversation's **Environments**. See [Host and Device browsers](host-browser.md).

## WebUI allowed origins

Behind a reverse proxy, set the allowed origins in **Settings → Health & updates → System & storage** or in `a13n-harness-ui.yaml`. Restart Harness UI to apply the change:

```yaml title="a13n-harness-ui.yaml — webui.allowed_origins"
webui:
  allowed_origins:
    - https://workbench.example.com
```

Default `[]` allows only the listener address; `["*"]` permits any origin. See [Reverse proxies](running-webui.md#reverse-proxies-and-public-addresses).

## WebUI Bot

Configure the optional always-on Bot under `webui.bot:` in `a13n-harness-ui.yaml`. See [Bot](bot.md).

## MCP host ownership

Choose which servers the Host manages and set per-server protocol versions in **Settings → Connections → MCP servers → Advanced** or in `a13n-harness-ui.yaml`:

- `mcp.host_owned_servers`: List of MCP server IDs whose clients stay alive across Runs.
- `mcp.protocol_overrides`: Map of server IDs to `auto`, `legacy`, or `2026-07-28`.

## Object store

The Object Store lets tools reuse media and large outputs within a chat. Set the maximum object size, temporary lifetime, count and storage limits in **Settings → Health & updates → System & storage** or under `process.max_object_bytes` and `process.object_store` in `a13n-harness-ui.yaml`. Restart Harness UI to apply the limits.

## Subagent detail retention

Harness UI keeps the detailed history and resumable checkpoint of an idle, settled subagent for seven days by default. After expiry, you can still inspect its status, failure if any, and saved final answer. To continue the work after the checkpoint expires, delegate a new subagent and give it the retained answer as context.

Set the retention period in **Settings → Health & updates → System & storage** or in `a13n-harness-ui.yaml`. Use a positive number of days or `"never"` to keep details indefinitely. Restart Harness UI to apply the change.

```yaml
process:
  subagent_detail_retention_days: "never"
```

---
title: Agents and subagents
description: Define custom YAML Agents and lightweight Markdown subagent roles with tailored instructions, inherited or dedicated models, and filtered tool permissions.
---

An **Agent** (`agents/*.yaml`) pairs a Model with instructions, Capabilities, and optional subagents. Start with one root Agent, then add built-in, dynamic, or custom subagents when you want to delegate focused tasks.

## Create an Agent from files

Run `a13n-harness-ui config path` to locate your config directory (normally `~/.a13n-harness-ui/`).

1. **Create a Model** (or reuse an existing Model ID from [setup](setup.md)):

```yaml title="models/primary.yaml"
schema_version: "1"
kind: model
id: model-primary
name: Primary API model
route: openai-responses:gpt-5
authentication:
  kind: api_key
  env: OPENAI_API_KEY
```

2. **Create the root Agent** in `agents/coder.yaml`:

```yaml title="agents/coder.yaml"
schema_version: "1"
kind: agent
id: agent-coder
name: Coding agent
model: model-primary
instructions: |
  Make focused changes. Read the relevant code first, validate the changed
  behavior, and report the result.
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
subagents: []
```

3. **Validate and run:**

```console
a13n-harness-ui config validate
cd /absolute/path/to/your-repository
a13n-harness-ui --agent agent-coder
```

To make it the default Agent, set `defaults: {agent: agent-coder}` in `a13n-harness-ui.yaml`.

## Add an external ACP Agent

In the WebUI Setup Wizard, open **External CLI agents (ACP)** and choose Antigravity, Claude Code, Codex, or another preset. You can also add an ACP Agent from **Settings → Agents** or run `a13n-harness-ui setup` in a terminal. Install [Antigravity CLI](https://antigravity.google/docs/getting-started?tab=cli) on the Harness UI Host to use `agy acp`.

For Claude Code and Codex, an installed adapter on the Host’s `PATH` takes precedence. When you see **Can run with npx**, choose **Check connection** to launch the adapter. The first check may download the package and take a few minutes. Both adapters include their underlying CLI; the Claude Code adapter requires Node.js 22 or later.

| Preset                                                                 | Install the adapter on the Harness UI host             | ACP executable     |
| ---------------------------------------------------------------------- | ------------------------------------------------------ | ------------------ |
| [Claude Code](https://github.com/agentclientprotocol/claude-agent-acp) | `npm install -g @agentclientprotocol/claude-agent-acp` | `claude-agent-acp` |
| [Codex](https://github.com/agentclientprotocol/codex-acp)              | `npm install -g @agentclientprotocol/codex-acp`        | `codex-acp`        |

If you installed an older `@zed-industries` adapter, replace it with the package above. Both maintain the same executable names, so an older adapter on `PATH` still takes precedence over `npx`. If your resource sets a custom command for the old package, update it or clear it to return to preset discovery. Follow the connection check’s sign-in guidance. If a check or sign-in is taking too long, choose **Cancel**, then **Check again** to see the CLI’s current state. Run terminal sign-in commands on the Harness UI host, using PowerShell on Windows. If the adapter's terminal login requires additional environment variables, use the adapter's own sign-in instructions.

The current Claude Code adapter follows Claude's own project instruction settings. If a project has both files and you want Claude to use `AGENTS.md` alongside `CLAUDE.md`, add `@AGENTS.md` to `CLAUDE.md`.

## Set defaults for an external ACP Agent

In WebUI, open **Settings → Agents**, select the saved ACP Agent, and choose **Load options** under **Default options**. The catalog uses the default project’s workspace, which can supply its own credentials even when the Host-level check asks you to sign in. Changing the model refreshes dependent options such as thinking levels. Choose **Agent default** to remove a setting, then save changes.

You can also edit `default_options` in the resource under `acp_agents/`. Use IDs and values reported by your Agent, for example:

```yaml
default_options:
  mode: plan
```

The defaults seed new sessions in WebUI and the terminal, including sessions started for workers. Chat-specific choices take precedence, and previously prompted chats keep their saved choices. If the Agent no longer offers a default, a new session uses the peer's current value for that option.

## Built-in subagents

Harness UI ships three built-in helpers configured in your **root YAML** (`a13n-harness-ui.yaml`):

| Name            | Role                                                  |
| --------------- | ----------------------------------------------------- |
| `explorer`      | Locate implementations and return file references     |
| `code-reviewer` | Review changes and report material defects            |
| `executor`      | Complete a bounded task with a clear expected outcome |

```yaml title="a13n-harness-ui.yaml"
subagents:
  include: [explorer, code-reviewer]
```

Built-in helpers inherit the parent's Model, Capabilities, and visible tools. Inspect them with `a13n-harness-ui config subagents`. To attach a single built-in role to one Agent only, add `- markdown: subagent-builtin-explorer` to that Agent's `subagents` list.

## Dynamic subagents and result delivery

Enable `spawn_subagent` so root conversations can create task-specific leaf helpers on demand using the current conversation’s Model:

```yaml title="a13n-harness-ui.yaml"
subagents:
  dynamic:
    enabled: true
```

- Declared and dynamic subagents can use the parent’s effective Model even when `agent_creation.allowed_models` is empty. Add Model IDs to `allowed_models` to make other Models available. To use a different Model when `spawn_subagent` omits `model`, set `agent_creation.default_model` to one of those IDs.
- Use **When to use** on a Model or Agent to describe the work it suits. The parent sees this guidance when choosing a Model for a dynamic helper or delegating to a declared Agent.
- Dynamic helpers inherit the parent's tools and Environment, start with a clean history, and report final results back automatically.
- Agents manage running children with `subagent_info`, `wait_subagent`, `steer_subagent`, and `resume_subagent`.

## Write a Markdown subagent

In **Settings → Agents → Markdown subagents**, add a helper or open an existing one. Enter its name, description, and instructions. Under **Advanced**, you can restrict the tools it shares with its parent. The editor saves to `subagents/*.md`. You can also create the file directly:

```markdown title="subagents/investigator.md"
---
name: investigator
description: Trace a bounded repository question and report evidence.
instruction: Use for focused read-only discovery before implementation.
tools: [glob, grep, ls, view]
---

Find the relevant implementation and tests. Return exact file paths and explain
how the pieces connect. Do not modify files.
```

Reference it in `agents/coder.yaml`:

```yaml
subagents:
  - markdown: subagent-investigator
```

## Reference an existing Agent as a subagent

When a subagent needs its own Model, Capabilities, or MCP servers, define it as a normal `agents/*.yaml` file and reference it by ID (its `name` and `instructions` come from that Agent file):

```yaml title="agents/coder.yaml"
subagents:
  - agent: agent-specialist
```

## Instructions and guidance

- **`instructions`:** Defined on the Agent YAML.
- **Global `AGENTS.md`:** Open **Settings → Agents → Global instructions** to create or edit `AGENTS.md` in your Harness UI configuration directory. Its instructions apply to root and child conversations.
- **Project `AGENTS.md`:** Discovered automatically from the active workspace root.

## Tool search groups

Open **Settings → Agents**, select a native Agent, and expand **Tool groups**. Add a group, describe when to use it, and select its MCP servers, plugins, or capabilities. Turn on **Search tools on demand** under **Tool search** to defer loading tool schemas. These settings live under `tool_search` in the Agent file.

To group Host tools, choose **Browser** or **Schedules** under **Host tools**. Each Host domain needs a separate group with no other sources. The group appears only on root Runs where those tools are available. For example, `tool_search.groups.web: {description: Browser automation, host: browser}` groups Browser tools as `web`; an explicit Agent `tools` allowlist then uses names such as `web__browser_observe`.

## Agent file reference

| Field                            | Default  | Purpose                                                             |
| -------------------------------- | -------- | ------------------------------------------------------------------- |
| `id`, `name`                     | Required | Unique `agent-` ID and display name                                 |
| `model`                          | Required | Saved Model ID                                                      |
| `instructions`                   | `""`     | Role prompt for the Agent                                           |
| `capabilities`                   | `[]`     | Enabled Capabilities (`dynamic_environment`, `web`, `skills`, etc.) |
| `tools`                          | `null`   | Optional exact-name allowlist filtering visible tools               |
| `subagents`                      | `[]`     | List of `markdown:` or `agent:` child entries                       |
| `mcp_servers`, `harness_plugins` | `null`   | Selected MCP server IDs (`null` inherits defaults) and plugin IDs   |
| `tool_search`                    | `null`   | Optional grouped tool discovery plan                                |

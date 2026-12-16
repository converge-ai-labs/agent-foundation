---
title: Tools and extension types
description: Compare Skills, Content Plugins, MCP servers, Connectors, and Python Harness Plugins to pick the right extension mechanism for your workbench.
---

To give an Agent a new tool, first identify who provides it. Most built-in features are **Capabilities** selected in the Agent YAML. External servers use **MCP**. The Environment determines where file and shell operations run.

| I need to…                                           | Configure…                         | Follow…                                                     |
| ---------------------------------------------------- | ---------------------------------- | ----------------------------------------------------------- |
| Read files or run commands                           | `dynamic_environment` on the Agent | [Files and shell](#files-and-shell)                         |
| Search or generate images through the Model provider | Native tool Capabilities           | [Native tools](native-and-web-tools.md)                     |
| Connect an external tool server                      | An MCP resource and its selection  | [MCP setup](mcp.md)                                         |
| Add reusable written instructions                    | Skills or Markdown subagents       | [Skills and Content Plugins](skills-and-content-plugins.md) |
| Change the execution machine or isolation            | An Environment profile             | [Environments](environments-and-projects.md)                |
| Add installed Python middleware                      | A Harness Plugin resource          | [Plugin files](#harness-plugin-and-run-extension-files)     |

For instance-wide WebUI accounts, use [Connectors](connectors.md). Concrete service integrations such as GitHub have private account setup and join new root WebUI Runs automatically. Remote MCP support in the Connector SDK is a developer library; arbitrary MCP servers belong in the separate MCP configuration. File-defined MCP servers remain explicitly selected Agent resources, including in the terminal.

## Agent Capabilities

Use an existing [Agent](agents-and-subagents.md#create-an-agent-from-files). Run `a13n-harness-ui config path` to find its configuration tree. Edit the appropriate file under `agents/`, beside the root YAML shown as `configuration_path`.

1. Add the needed entry to the Agent's `capabilities` list, preserving unrelated entries and updating any existing entry for the same Capability in place.
2. Put that Capability's settings under its own `configuration` mapping.
3. Run `a13n-harness-ui config validate`. Inspect `capability_warnings` as well as `valid`. An unavailable or invalid ordinary Capability can be skipped while the rest of the configuration remains usable.
4. Start a new conversation with the Agent and ask it to use the feature. Inspect the actual tool result. After validating the configuration, run a test prompt that calls the tool to verify connectivity and Model support.

The installed Capability owns its settings schema. YAML selects the implementation by catalog key; it does not install Python code or import arbitrary modules. Permission and review Capabilities are excluded from the ordinary picker; configure shell review through the root shortcut below. Existing explicitly authored permission policies remain supported.

### Files and shell

Merge this fragment into the Agent file:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: dynamic_environment
    configuration:
      files_enabled: true
      shell_enabled: true
```

Select an [Environment](environments-and-projects.md) with the required file or shell operations. Then ask the Agent to list the working directory before requesting changes. Tools require both the Capability and an Environment that supports the operation; root tool switches can disable them globally.

An Agent `tools` list further filters visible tools by exact name. Use the [read-only helper example](agents-and-subagents.md#write-a-markdown-subagent) to expose only `glob`, `grep`, `ls`, and `view`.

### Shell review

To review shell requests, merge this fragment into the **root** `a13n-harness-ui.yaml`. `model-review` must identify an existing Model:

```yaml title="a13n-harness-ui.yaml — merge fragment"
security:
  shell_review:
    enable: true
    model: model-review
    risk_threshold: high
```

Validate, then use a new Run to exercise the policy. Root review fields override the corresponding shell-review settings while preserving unrelated Agent rules. Setting `enable: false` leaves explicitly authored Agent policies unchanged. Review evaluates requests; the Environment supplies isolation. Follow the [shell-review recipe](configuration-recipes.md#configure-shell-review) for approval behavior, error policy, and Guardian linking.

### Context management

Add these entries to the Agent when it should monitor context, summarize for handoff, and compact long histories:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: runtime_context
    configuration: {}
  - capability: handoff
    configuration: {}
  - capability: compaction
    configuration: {}
```

Set the context budget once in the Model's `model_characteristics`; see [Model budgets](models-and-authentication.md). To override the budget reported to the Agent, set `runtime_context.configuration.context_window_tokens`. To override when history compacts, set `compaction.configuration.trigger_tokens`.

Handoff has two reminder settings under `handoff.configuration`. `summary_reminder_tokens` sets the token count for reminders after tool results (`0` for every batch, `null` to turn them off). `new_task_summary_reminder_threshold` overrides the [instance threshold for new tasks](webui.md#organize-projects-and-work-in-a-conversation) as a fraction such as `0.75`; `null` turns off new-task reminders for that Agent. Set `include_summary_reminder: false` to turn off both reminders while keeping the `summarize` tool available.

### Repeated-action loops

Loop detection is opt-in. Add the native Capability to the Agent file:

```yaml title="Agent file — capabilities fragment"
capabilities:
  - capability: DetectLoops
    configuration:
      action: nudge
```

`nudge` asks the Model to change approach after repeated calls, identical results, alternating calls, or repeated text. Use `action: error` to fail the Run on detection. For expected polling, raise the thresholds/window or set `repeated_call_threshold: null` and `repeated_result_threshold: null`. Detection observes Model-level calls, so CodeAct's internal host calls are outside its scope. Counts start fresh for each native Model attempt, including continuation and recovery. Keep usage limits for a hard budget. See [Harness loop detection](../a13n-harness/capabilities.md#detect-repeated-action-loops) for defaults and Python composition.

### Tasks, questions, and CodeAct

Harness UI adds `file_context` and `working_state` by default. Root switches also add `user_interaction` and `codeact` when enabled. Other features, such as Skills, Web access, handoff, and proactive compaction, need their Agent selections. [Context recovery](configuration.md#context-recovery) is enabled by default, independently of proactive compaction.

| Feature              | Configuration                                                                            | Check                                                                      |
| -------------------- | ---------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Tasks and notes      | Default `working_state`; explicit `configuration: {notes_enabled: false}` disables notes | Ask for a task list; F2 shows saved task facts                             |
| Structured questions | Root `tools.enable_ask_user_question`                                                    | A question can pause for your answer                                       |
| CodeAct              | Root `tools.enable_codeact`                                                              | The Agent can compose eligible tool calls with `run_code` or `run_program` |

The question and CodeAct switches also gate explicit Agent selections. CodeAct runs restricted Python and uses tools for side effects, with their existing permissions. `store`, `load`, and `forget` manage explicit JSON state; stored key names are shown in context. Configure `max_state_bytes` and `max_state_entries` under the `codeact` Capability when you need different state limits. See [root tool settings](configuration.md#built-in-tools-and-subagents) and [question handling](everyday-use.md#approvals-and-questions).

## Native search and image generation

Use the [native search and image-generation recipe](native-and-web-tools.md#native-search-and-image-generation) when the Model provider supplies the tool. These Agent selections are separate from Host-side Web search and scrape providers.

## MCP servers

Use [MCP setup](mcp.md) to create a server resource, select its ID, and test one tool call. Creating the file and selecting the server are separate steps.

### MCP field reference

See the [MCP field reference](mcp.md#mcp-field-reference) for command, HTTP, authentication, and connection-lifetime settings.

## Skills

Use [Skills and Content Plugins](skills-and-content-plugins.md) to add a reusable procedure or reference material. Select the `skills` Capability and make the source available through the Environment. Skill discovery gives the Agent material to read; execution still uses its configured tools and permissions.

## Content Plugins

Content Plugins package editable Skills and Markdown subagents. [Install a bundle](skills-and-content-plugins.md#install-a-content-plugin), select the needed content, and test it in a new Run. [Uninstalling](skills-and-content-plugins.md#remove-a-content-plugin) removes the installed directory, including local edits. To distribute your own bundle, use the [repository format](skills-and-content-plugins.md#author-a-content-plugin-repository).

## Harness Plugin and Run Extension files

These resources select installed Python integrations. Before writing a file, install the integration into the same Python environment as Harness UI and obtain its factory key and configuration schema from the integration's documentation.

1. Create a resource file under `extensions/`, beside the selected root YAML.
2. Select the resource ID in the appropriate Agent, Project, or root defaults.
3. Run `a13n-harness-ui config validate`; repair missing factory or invalid configuration errors.
4. Start a new Thread with that selection and test the integration's documented behavior.

Use the following template by replacing `vendor.memory` and `configuration` with the factory key and settings from your installed integration:

```yaml title="extensions/memory.yaml — template; replace factory key"
schema_version: "1"
kind: harness_plugin
id: plugin-memory
name: Memory integration
plugin_key: vendor.memory
configuration: {}
```

For this resource, merge `harness_plugins: [plugin-memory]` into the Agent, preserving other selected IDs. Existing Threads retain their saved Plugin selections; changing a creation default does not rewrite them.

| Resource `kind`             | ID prefix      | Required implementation keys  | Settings                                                             | Selection                                                             |
| --------------------------- | -------------- | ----------------------------- | -------------------------------------------------------------------- | --------------------------------------------------------------------- |
| `harness_plugin`            | `plugin-`      | `plugin_key`                  | `configuration`, default `{}`                                        | Agent or root `defaults.harness_plugins`                              |
| `environment_run_extension` | `extension-`   | `extension_key`               | `configuration`, default `{}`                                        | Project or root `defaults.environment_run_extensions` for new Threads |
| `environment_profile`       | `environment-` | `provider_key`, `adapter_key` | `provider_configuration`, `adapter_configuration`, each default `{}` | Environment selection                                                 |

All three also require `schema_version: "1"`, `kind`, `id`, and `name`. Reference secrets through the integration's credential-reference fields so YAML files stay free of plaintext keys. See [custom Environment profiles](environments-and-projects.md#custom-environment-profiles) for a provider configuration workflow.

---
title: Environments and Projects
description: Organize multi-root repository Projects, switch between Full Control and Envd OS Sandboxes, and bind remote Envd devices to Harness UI.
---

An **Environment** controls where the Agent reads files and runs commands. A **Project** groups conversations and provides default working directories and settings.

## Select an Environment

Launch Harness UI from your project directory with either execution mode:

```console tab="Full Control"
a13n-harness-ui --environment-mode full-control
```

```console tab="Sandbox"
a13n-harness-ui --environment-mode sandbox
```

- Use `/environment` in the TUI or **Chat options → Environments** in the WebUI composer to change the mode for upcoming turns.
- Use `--environment-profile <id>` for a custom profile (`a13n-harness-ui environment list --format json`).

When several directories or Devices contain the same file, name the target in your request, for example “Copy `reports/june.csv` from `data` to `input.csv` on `build`.” The Agent selects each mount by alias, even for absolute paths. WebUI tool cards offer **Open on host** only for files Harness UI can locate on the Host.

## Execution permissions

| Built-in profile      | Runtime and authority                                                  |
| --------------------- | ---------------------------------------------------------------------- |
| `environment-native`  | Direct execution as your Host account (no Envd daemon required)        |
| `environment-envd`    | Full Control through local Envd (Computer Use off)                     |
| `environment-desktop` | Full Control through local Envd with Computer Use enabled              |
| `environment-sandbox` | Envd OS-sandboxed filesystem/process worker (inherits Host networking) |

- **Full Control** inherits your terminal’s `PATH`, exported variables, and account permissions. On ordinary local Full Control Threads, file tools and the initial Shell working directory accept absolute paths and `..` wherever the account has access, including from Thread scratch without a Project. Explicit reads follow symlinks to their targets. Start in the working directory and stay within the task scope. Removing Shell from an Agent or requiring Shell review does not limit the paths its file tools can reach. Choose Sandbox to enforce filesystem limits.
- **Sandbox** confines writes to Project roots and Thread `tmp/`. Linux and macOS also restrict reads; Windows (experimental MXC) restricts writes while permitting broad local disk reads. Sandbox failures are explicit and never silently fall back to Full Control. See [Envd isolation](../a13n-envd/isolation.md) for OS-specific boundaries.

### Manage local envd

Open **Settings → Environments → Local runtime** (or use the CLI) to install, start, check, or stop the managed Envd binary needed for Sandbox and local Computer Use:

```console
a13n-harness-ui environment status
a13n-harness-ui environment check --profile environment-envd
a13n-harness-ui environment configure --profile environment-envd
```

To enable local Computer Use, turn on **Desktop capability** in **Settings → Environments**, restart Harness UI, and run **Check permissions** on the Host.

## Project file reference

For multi-directory Projects or reusable defaults, save `projects/work.yaml` beside your root config:

```yaml title="projects/work.yaml"
schema_version: "1"
kind: project
id: project-work
name: Work
position: 0
roots:
  - path: /absolute/path/to/code
  - path: /absolute/path/to/notes
```

Validate with `a13n-harness-ui config validate`. The first root is the TUI launch directory and default working directory.

### Defaults for new conversations

Add a `defaults` block to a Project file (or edit **Project settings** in WebUI):

```yaml
defaults:
  agent: agent-reviewer
  environment_profile: environment-native
  harness_plugins: []
  environment_run_extensions: []
  mcp_servers: []
```

Precedence for new conversations: explicit launch/UI choices → Project defaults → Agent defaults → root YAML defaults. Existing conversations keep their saved selections unless you explicitly click **Apply Project defaults**.

## Add Device bindings

Connect another computer via Envd so Agents can work on remote files and commands.

### Connect and approve Envd

1. [Install Envd](../a13n-envd/installation.md) on the computer you want to connect. Put `a13n-envd` on its `PATH`. Open WebUI at an HTTPS address that computer can reach. The wizard uses the current address; `localhost` points to the computer running the command.
2. In **Settings → Environments → Devices**, choose **Connect device**. You can also start from **Chat options → Environments**. Select the Device terminal and the access you need, then choose **Copy command**.
3. Run the command on the Device and keep the terminal open. Compare the code in WebUI with the terminal. Choose **Approve Device** only if they match.
4. Wait for **Device online**. Choose **Done** in Settings or **Choose a directory** in the environment editor. To grant file access, select a working directory and **Allowed actions**, then save the environment. For browser access alone, turn on **Browser** beside the Device.

| Wizard option             | What the command enables                                                                                                                                                                               |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Shell execution           | `A13N_ENVD_FULL_CONTROL=1` permits unsandboxed commands as the Device user. Leave it off for file access alone.                                                                                        |
| Browser control           | `--browser auto` tries an existing browser, then a separate profile if no listener is available. Select **Browser channel** for another browser. See [Device browser](host-browser.md#device-browser). |
| Advanced → Desktop access | `--computer-use true` allows desktop observation and input. Grant desktop permissions on the Device. Screenshots can reach the model and conversation history.                                         |

To let the computer sleep normally during remote work, add `--keep-awake off` to the command. See [idle sleep during remote work](../a13n-envd/configuration.md#idle-sleep-during-remote-work).

**Reconnect:** Run the same command after a restart, including the environment variables and access options. Envd reuses saved credentials. After a Device restart, check the outcome of earlier commands before retrying them. The next Run can open a fresh Session.

**Multiple Hosts:** Run a separate process for each Host. Use `--instance` for a distinct Device identity and `--host` to name the saved connection. For example, reconnect to the first Host with `a13n-envd connect work --instance office`.

```console
a13n-envd connect https://work.example.com --instance office --host work
a13n-envd connect https://home.example.com --instance personal --host home
```

For existing HTTP or reverse WebSocket connections, choose **Connect manually** or configure `devices/*.yaml` with credential references. See [Envd connection settings](../a13n-envd/configuration.md#connect-to-harness-ui).

### Revoke a Device

In **Settings → Environments → Devices**, choose **Revoke** to invalidate the credential and disconnect the Device. **Forget** removes the saved configuration after you remove its references from defaults and Projects. Files stay on the Device.

## Custom Environment profiles

Create custom profiles under `extensions/*.yaml` (with `schema_version: "1"`, `kind: environment_profile`, `id`, and `name`) to bind cloud sandbox providers (Docker, E2B, Modal, Daytona, Vercel, Sprites) or custom Envd egress/isolation policies. See [Environments overview](../environments/index.md) for provider recipes.

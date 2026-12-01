---
title: Live Mode
description: Set up Codex subscription voice chat in WebUI, coordinate tasks through the Live Thread, and receive spoken results while work continues.
---

**Live Mode** lets you talk with an agent through bidirectional WebRTC audio while navigating WebUI. Codex Live handles the conversation, and a persistent Live Thread executes delegated tasks or coordinates work in other Threads. Stopping voice leaves those tasks running; review each task's results in the Thread that performed the work.

## Enable Live

Configure a [native Codex subscription Model](models-and-authentication.md#codex-model-example) and sign in to an account with access to Codex Live. Open WebUI over HTTPS or `localhost` in a browser with microphone support.

1. Open **Settings → Chats → Live voice** (`/settings/chats#live`) and turn on **Live**.
2. Expand **Voice settings** and select an existing **Codex model**. Live requires `authentication.kind: codex_subscription`.
3. Choose a supported voice, such as `cove` or `juniper`. Set **Workspace files** to control whether the Live executor can read and edit files in its own workspace.
4. Save the settings and click **Open Live**, or open **Live** from the workspace menu.
5. Click **Start voice** and grant microphone permission. Wait for **Connected**, then speak naturally. You can interrupt the spoken reply.
6. Try a short request, such as *"Create a task to review the latest changes in my project."* Check the captions and listen to the reply.
7. Click **Stop** in the workspace header or **Stop voice** on the Live page to end the call.

You can also configure Live in the root `a13n-harness-ui.yaml` file:

```yaml title="a13n-harness-ui.yaml"
live:
  enabled: true
  model: model-codex
  voice: cove
  files_enabled: true
  instructions: "Keep spoken answers concise and natural."
```

Replace `model-codex` with your existing Codex subscription Model ID, then run `a13n-harness-ui config validate`. The selected Model runs the Live executor and supplies the subscription account group for voice. Speech uses the Codex Live runtime preset. Saving settings or opening the Live page leaves the microphone off until you click **Start voice**.

## Talk and Work

Requests that need tools, files, project knowledge, or coordination are delegated to the Live Thread. It starts a Run when idle or passes additional instructions to a compatible active Run.

1. Describe the task and name the target Project or Thread when the work belongs to an existing project.
2. The Live executor uses notes, tasks, Thread collaboration, optional workspace files, and enabled global file memory. Its workspace is `<configuration-directory>/live-workspace`; it does not inherit the default Agent's Project, shell, MCP servers, plugins, Skills, CodeAct, or subagent roster. Broader work is coordinated through other root Threads or Coordinators with the required tools.
3. Click **Open tasks & decisions** to open the Live Thread, review coordination progress, and answer pending decisions. Open a delegated task's Thread for its detailed execution and results.
4. Continue navigating within the same WebUI tab while talking. The header's **Microphone on** indicator and **Stop** control remain available.
5. Stop voice whenever needed. Cancel a task separately in its Thread if you also want to stop its execution.

Each App process supports one browser owner for voice. Refreshing the page, leaving WebUI, or losing the connection ends the call; click **Start voice** again to reconnect. After changing Live settings during a call, restart voice before submitting another task.

## Results and Reports

When the Live executor saves a successful result, its final text is sent to Codex Live for a spoken response. Pending decisions direct you to the Live Thread. Partial output, private reasoning, and tool activity are not automatically spoken.

Other root Threads and Coordinators can report to an active call with the Thread messaging tool:

```python
send_thread_message(
    thread_id="live",
    message="The requested unit tests passed. Review the results in this Thread.",
    kind="report",
)
```

- `kind="report"` sends source-attributed text to the voice model as context for a spoken update.
- `kind="task"` submits work to the Live executor, subject to its current execution and pending-decision state.
- Managed workers and child Threads report through their owning Thread or Coordinator; they cannot directly send to the Live destination.
- If voice is offline, the message is skipped with `live_offline`. Reconnecting does not replay it; results remain available in the originating Thread.

Final speech transcripts are saved separately from task history. A new call can use recent saved speech as context. Check the originating Thread for the complete task outcome.

## Privacy and Connection Errors

Audio travels directly between your browser and OpenAI over encrypted WebRTC. Harness UI handles connection control, captions, and task delegation; subscription credentials stay in the backend. Speech and supplied conversation context are processed by OpenAI. File content read by an executor can enter its model requests, and task results sent for spoken replies enter the voice context. Choose file access and task permissions accordingly.

| Common issue                         | Troubleshooting step                                                                                       |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------- |
| **Start voice button disabled**      | Enable Live in **Settings → Chats → Live voice** and select a Codex subscription Model.                    |
| **Microphone permission blocked**    | Allow microphone access and use HTTPS or `localhost`.                                                      |
| **Another browser owns Live**        | Stop voice in the owning tab before starting it in another browser or tab.                                 |
| **Codex connection rejected**        | Check the selected subscription account, its access to Codex Live, and connectivity to ChatGPT and OpenAI. |
| **Unsupported voice**                | Select a current voice such as `cove`; legacy `marin` and `cedar` values cannot start a call.              |
| **Connection dropped**               | Check network access and start a new call manually.                                                        |
| **Task requires a decision**         | Click **Open tasks & decisions** and resolve the pending decision in the Live Thread.                      |
| **Audio disconnected during a task** | Review the task in its Thread; stopping or losing voice leaves execution running.                          |

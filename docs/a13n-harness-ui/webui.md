---
title: Use WebUI
description: Collaborate with agents in the browser using WebUI's conversation workspace, live file explorer, Git diff viewer, integrated terminals, and Coordinator workers.
---

WebUI is the browser workbench for Harness UI. It shares the same App and saved conversations as the TUI, and adds Projects, file/diff review, integrated terminals, host browser control, and collaboration.

| I want to…                                      | Start here                                                                                                                     |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Get a first answer                              | [Start the server](#start-the-server)                                                                                          |
| Change the Agent, Model, or working directories | [Agent and Model settings](#agent-and-model-settings)                                                                          |
| Steer active work or answer a decision          | [Steering](#tool-executions-and-immediate-steering) and [pending decisions](#pending-questions-approvals-and-external-results) |
| Review a file or diff with the Agent            | [Files and Changes](#read-and-capture-host-files-and-git-changes)                                                              |
| Let the Agent browse, or annotate a page        | [Host browser](host-browser.md#browse-on-the-host)                                                                             |
| Invite a collaborator or coordinate workers     | [Sharing](#share-a-thread-or-project) and [Coordinator](#work-with-a-coordinator)                                              |
| Run WebUI remotely or behind a proxy            | [Run and restart WebUI](running-webui.md)                                                                                      |

## Start the server

Install Harness UI using the [installation guide](installation.md), then run:

```bash
a13n-harness-ui webui
```

1. Wait for **WebUI ready** (default `http://127.0.0.1:8765`) and open the printed login link.
2. On first run, connect a Model in the setup wizard, choose **Full Control** or **Sandbox**, and click **Save and start**.
3. Send a short test prompt to verify end-to-end model connectivity.

To change the port or disable native Host surfaces (**Files**, **Changes**, **Terminal**, **Browser**):

```bash
a13n-harness-ui webui --host 127.0.0.1 --port 9000
a13n-harness-ui webui --no-share-computer
```

```mermaid
flowchart TB
    Browser -->|Files, Changes, Terminal| Host[WebUI server account]
    Browser -->|Send prompt| App[HarnessUiApp]
    App --> Agent[Agent Run]
    Agent --> Environment[Selected Environment or Device]

    class Browser app
    class App,Agent a13n
```

The instance login key grants full workbench and Host access. Give guests a [sharing link](#share-a-thread-or-project) instead, or use [Service](../a13n-service/index.md) for managed identities and RBAC.

## Organize Projects and work in a conversation

Use the sidebar menu to switch between **Projects** (grouped by directory) and **Conversations** (**Recent** flat list across Projects).

1. Click **Add project** to name a Project and attach one or more server directories.
2. Click **Home** or a Project's **+** button to start a new chat (projectless chats are also supported).
3. Check **Agent & Model settings**, write your prompt, and press **Send**.

### Everyday conversation actions

Right-click a sidebar conversation or open its three-dot menu to access the same actions. The archived chats list offers Restore and Delete beside each eligible chat.

| Action                        | How to do it                                                                                                                                                                                                                          |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Send / line break             | `Enter` sends by default; `Shift+Enter` inserts a new line                                                                                                                                                                            |
| Attach files                  | Attach, paste, or drop files into the composer                                                                                                                                                                                        |
| Search chats                  | Click **Search** or press `Cmd/Ctrl+F`                                                                                                                                                                                                |
| Rename, star, archive, delete | Open a conversation's **…** menu (**Delete chat** is permanent; stop active work first)                                                                                                                                               |
| Fork or branch                | Choose **… → Fork chat**, or hover a reply and select **Branch in new chat**                                                                                                                                                          |
| Edit a sent message           | Hover the input and choose **Edit message**. Select the checkmark to send again in this chat.                                                                                                                                         |
| Navigate history              | Use the left rail to jump to one of the last 12 inputs. Open **Input history** for a newest-first list, then select **Load older inputs** to go further back. On narrow screens, scroll the conversation to reveal **Input history**. |
| Inspect usage & cost          | Open conversation usage to see token totals and estimated USD cost by model                                                                                                                                                           |

Editing replaces the selected message and everything after it. Keep or remove its existing attachments as you edit. If a Run is active, **Stop & send** stops it before sending the replacement. Press `Escape` to cancel the edit and leave the Run alone.

To require `Ctrl+Enter` (`⌘+Enter` on Apple devices), go to **Settings → Chats → Chat input** and change **Send messages with**. The selection saves automatically. The setting is stored as `webui.send_shortcut` in the instance configuration and applies across browsers. In that mode, `Enter` and `Shift+Enter` both insert a new line. On touch-first devices, the on-screen Enter key inserts a new line in either mode.

To let Agents consider summarizing long histories before starting a task, open **Settings → Chats → Behavior → Advanced** and turn on **Suggest summarizing before a new task**. The **New-task summary threshold (%)** defaults to 50% of the Model's context window; adjust it if needed and save. The reminder can appear when a native chat or idle Coordinator worker starts a new run, or when a linked resume gives an existing subagent a new assignment. Steering an active run skips the reminder.

The instance setting starts off. In YAML, set `webui.new_run_summary_reminder` to `{ enabled: true, threshold: 0.75 }` to enable it at 75%. You can [override the threshold per Agent](extensions-and-mcp.md#context-management).

To customize workbench keys, open **Settings → Chats → Workbench shortcuts** and choose a binding for each action. By default, `Ctrl+F` (`⌘F` on Apple devices) opens chat search, and the terminal uses `` Ctrl+` `` to open or close and `` Ctrl+Shift+` `` to create a session. The other actions start off. Choose **Off** to disable a shortcut without hiding its control. The owner workbench reads these choices from `webui.shortcuts` in the instance configuration. If you edit the YAML directly, quote the value `"off"`.

New chat offers `Ctrl+Shift+O` (`⌘⇧O`) for browser tabs. When you're viewing a chat in a Project, the shortcut opens New chat with the same Project selected. Browsers normally reserve `Ctrl+N` (`⌘N`) for a new window; choose it for an installed app window or desktop shell. Similarly, use an installed app window or desktop shell for `⌘,` on macOS, where browsers use the chord for their own settings. Editors keep local find, and the Host Browser and terminal retain their own keyboard input.

Messages and Markdown previews render LaTeX math (`$inline$` and `$$display$$`). Shared drafts persist across reloads and show a pencil indicator on the sidebar row until sent or cleared.

## Agent and Model settings

Click the current Model in the composer footer to choose the **Agent**, **Model**, and supported controls such as **Thinking** and **Fast**. The choices save to this chat and apply to its next Run. Choose **Agent default** to follow the Agent’s Model, or **Default** on a control to inherit the Model setting. Changing Agent or Model resets the saved controls.

For a new or existing chat, open **Chat options → Connections** to select MCP servers, plugins, and run extensions.

Open **Chat options → Environments** to choose the local execution mode and working directories. **Follow Project** tracks the Project’s directories; owned workers can choose **Follow Coordinator**. Choose **Custom** to edit a copy for this chat, then select **Apply** for a new chat or **Save** for an existing one. **Chat Details → Configuration** shows the same settings. You can make these changes while a Run is active; the active Run keeps its original settings. ACP peer options such as its Model remain editable when the chat is idle.

## Tool executions and immediate steering

- **Steer:** Send guidance while the Agent is running. By default (`input.steering_mode: immediate`), steering interrupts model generation or releases supported tool waits; set `queued` in [configuration](configuration.md#built-in-tools-and-subagents) to wait for the next safe boundary.
- **Background work:** Open **Background work → View all** to inspect or cancel active retained tool executions.
- **Stop:** Cancels the active run and pauses automatic completion wake until your next message.

## Pending questions, approvals, and external results

When the Agent asks an async question, a card appears above the composer. Select options or enter a custom answer, then click **Send answer**. You can keep chatting, page through multiple questions, collapse the card without losing your draft, or click **Dismiss** to close it without waking the Agent. Async questions survive a restart and are visible only to the owner.

In **Settings → Chats → Behavior → Question mode**, choose **Sync (blocking)** to pause the Run for each question.

Respond to pending decisions and ACP/MCP input requests in the cards in the latest conversation window. If you are reading earlier messages, click **Response needed** to return to the bottom and review the request. Submit your answer from the card itself.

| Request           | What to do                                                            |
| ----------------- | --------------------------------------------------------------------- |
| Question          | Select an option or enter custom text                                 |
| Tool approval     | Review the command/arguments, then click **Approve once** or **Deny** |
| External result   | Enter the JSON result under **Provide a result**                      |
| Multiple requests | Complete every item in the batch and click **Submit responses**       |

### Questions and approval timeouts

Each blocking decision batch shares one server-side countdown (`tools.interaction_timeout_seconds`, default 120 seconds). If the timer expires, approvals are denied and unanswered questions instruct the Agent to proceed with reasonable assumptions.

## Read and capture Host files and Git changes

With a Project attached and computer sharing enabled:

- **Files:** Browse directories, preview Markdown, search (`Cmd/Ctrl+F`), rename/upload/delete files, or select lines and click **Add to chat** to attach a snapshot.
- **Changes:** Inspect Git diffs and attach selected hunks directly to the composer.
- **Terminal:** Open a shared native terminal running under the server account.
- **Browsers:** Open **Chat options → Environments** to select the [Host browser](host-browser.md#first-time-setup) or a [Device browser](host-browser.md#device-browser) for this conversation. Choose **Default browser** if you enable more than one. The next Run uses your selection.
- **Interactive MCP Apps:** Opted-in [MCP Apps](mcp-apps.md) render inline beside tool results; click **Open App** and **Enable controls** to use them.

### Work in a separate Git worktree

For a Git project in **Full Control** with computer sharing enabled, open the composer's **Chat options**, turn on **Worktree**, and send your task. The Agent uses the project's conventions to create and register an isolated Git worktree. You can also ask it to link a worktree, pull request, issue, or any HTTP(S) URL during an existing chat.

Open **Activity** in the chat header (which displays compact worktree and link icons when references exist) to see **Worktrees** and **Links** alongside **Tasks** and **Notes**, or click **View all** to open a dedicated supporting tab. Use **Changes**, **Files**, or **Terminal** to open a worktree at its path. **Unlink** removes the bookmark and leaves the files on disk. Links follow chat forks and branches; scoped guests don't see worktrees or links.

## Voice input

1. Open **Settings → Chats → Voice**, choose **Codex subscription** (or an audio-input Model), and enable **Voice input**.
2. Click the microphone in the composer or an **Add to chat** comment, speak, and click **Stop**.
3. The final transcript is inserted at your cursor without auto-sending (microphone capture requires `localhost` or HTTPS).

With **Codex subscription**, longer recordings show text as you speak. If an audio segment fails, choose **Retry**. After stopping, choose **Use raw** to insert the transcript without waiting for polishing. While the dictation controls have focus, **Enter** stops recording and **Esc** cancels.

## Read your Inbox

**Inbox** brings together requested deliverables, major milestones, and decision alerts across chats. For a **Needs you** item, open the originating chat and answer the structured question or reply there.

1. Open **Inbox** below conversation search. **Needs you** items appear first, followed by **Updates**.
2. Click a row to read it in place, **Open in chat** to jump to the originating turn, or **Mark as done** to clear it.
3. Use the two icons beside **Needs you** or **Updates**: **Mark all as read** clears unread marks and leaves items in **Open**; **Mark all as done** moves the entire section to **Done**. Both include items you have not loaded.
4. In a chat, use the **Sent to Inbox** card’s envelope and checkmark to change its read or Done state without leaving the conversation. On a Done card, use **Move back to Open** to reopen it.

By default, viewing the latest saved output in a focused chat, sending a message, or responding to a decision marks earlier Inbox items read. Turn off **Settings → Chats → Behavior → Advanced → Automatically mark Inbox items as read in chats** (`inbox.auto_mark_read: false`) to keep automatic reading off. Opening an item directly still reads that item. The separate **Let agents post to Inbox** switch controls posting for new runs (`inbox.enabled`).

## Share a Thread or Project

1. Click **Share** on a Thread or from a Project's menu and choose **Thread** or **Project** scope.
2. Pick **View only** or **Send messages** and choose when the link expires: **1 hour**, **1 day** (the default), **7 days**, or **Never expires**. A link with no expiration stays usable while the shared Thread or Project is available and the link has not been revoked.
3. Click **Create link** and **Copy link** (the secret is shown once). Manage or revoke links under **Manage links**.

> [!IMPORTANT]
> Only give **Send messages** links to trusted collaborators—their prompts run with the Agent's configured tools and Environment authority. Guests cannot change settings, approve tools, or use native Files/Terminal.

## Work with a Coordinator

A Coordinator plans the work, delegates to independent worker chats, and reviews their results. Workers report blockers to their Coordinator. If the next action falls outside the agreed scope, the Coordinator asks you to approve, narrow, or stop it.

1. Select a Project, enable **Coordinate agents** in **Chat options**, and send your objective (or convert an idle Project chat via **Make Coordinator**).
2. Expand the Coordinator in the sidebar to inspect its workers, or click **New worker** to assign a task directly.
3. Toggle **Pause/Enable automatic follow-up** in the Coordinator menu to control whether worker completion events automatically wake the Coordinator.

To preselect **Coordinate agents** in new Project chats, turn on **Settings → Defaults → Coordinate agents by default**. The instance setting is `webui.coordinator_by_default` (off by default). You can still turn **Coordinate agents** off before the first message.

## Agent collaboration

Independent roots, including Coordinators, Bot, and Live, can find and inspect visible root chats across Projects. Managed workers can see themselves and their Coordinator, and send messages only to their Coordinator.

| Tool                         | Creates / targets                                                                                                    | Who can call it                                          |
| ---------------------------- | -------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `list_threads`, `get_thread` | Find visible chats or inspect a chat’s history and active Run                                                        | Independent roots and workers, within the scope above    |
| `create_thread`              | An independent chat in any Project or without a Project; set `coordinator=true` to create a Coordinator in a Project | Independent roots                                        |
| `create_worker`              | A managed worker chat in the Coordinator's Project                                                                   | Coordinators only                                        |
| `spawn_subagent`             | A child execution inside the current conversation                                                                    | Root chats with dynamic subagents enabled                |
| `send_thread_message`        | Send a follow-up or steer an existing chat                                                                           | Independent roots; workers can message their Coordinator |
| `stop_thread`                | Request a stop for another chat’s exact active Run using its receipt from `get_thread`; use voice controls for Live  | Independent roots                                        |

Ask a Coordinator to “open a separate chat for release planning in the QA Project.” It sends you the chat link. To delegate work and receive reports through the Coordinator, ask for a worker. If agent-initiated creation is disabled, use the **+** button next to a Project to open a chat yourself.

Open **Settings → Agents → Policies & execution** to adjust creation policy:

- **New chats & workers:** Allow all configured Agents, select specific Agents, or disable agent-initiated creation. Manual chat creation is unaffected.
- **Subagents:** Enable dynamic spawning, select built-in roles, and set the concurrency limit.
- **Allowed models:** Add Models for subagent delegation and chat or worker overrides. Subagents can always use the **Current chat model**. Select its star to clear a fixed default.

Use **When to use** in a Model or Agent editor to describe suitable tasks. You can also edit the description directly from a selected policy row.

## Observe Memory and configure the workbench

- **Memory:** Open **Memory** in the bottom-left navigation to view Global or Project memory files and automatic organization runs. Manage settings under **Settings → Memory**.
- **Settings:** Manage **Agents**, **Models**, **Accounts & keys**, **Connections**, and **Environments**. Open **Chats → Voice** for dictation and Live, **Health & updates** for diagnostics, or **Configuration files** to edit source files. See [configuration recipes](configuration-recipes.md).
- **Notifications & PWA:** Enable browser/task notifications under **Settings → Preferences → Notifications**, and choose **Entire workspace** or **My runs only** for in-app and background alerts. My runs includes work started from this browser profile across its tabs. Another device has its own setting. You can also install WebUI as a desktop/mobile app from your browser's install menu.
- **Remote operations:** See [Run and restart WebUI](running-webui.md) for authentication keys, reverse proxies, restarts, and server logs.

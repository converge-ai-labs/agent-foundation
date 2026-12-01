---
title: Live 实时语音模式
description: 在 WebUI 中通过 Codex 订阅启用实时语音，使用 Live Thread 协调任务，并在后台工作继续运行时听取结果。
---

**Live Mode**（实时语音模式）让您在浏览 WebUI 时通过 WebRTC 双向音频与 Agent 交谈。Codex Live 负责语音对话，持久化的 Live Thread 负责执行委派的任务，或协调其他 Thread 完成工作。停止语音后，已提交的任务会继续运行：请到实际执行工作的 Thread 查看结果。

## 启用 Live

先配置一个[原生 Codex 订阅 Model](models-and-authentication.md#codex-model-example)，并登录有权使用 Codex Live 的账号。使用支持麦克风的浏览器，通过 HTTPS 或 `localhost` 打开 WebUI。

1. 进入 **Settings → Chats → Live voice**（`/settings/chats#live`），打开 **Live** 开关。
2. 展开 **Voice settings**，在 **Codex model** 中选择已有的 Model。Live 要求该 Model 使用 `authentication.kind: codex_subscription`。
3. 选择受支持的音色，例如 `cove` 或 `juniper`。通过 **Workspace files** 设置 Live 执行器是否可以读写自身工作区中的文件。
4. 保存设置后点击 **Open Live**，也可以从工作区菜单进入 **Live**。
5. 点击 **Start voice** 并允许浏览器使用麦克风。状态变为 **Connected** 后即可交谈，也可以随时打断语音回复。
6. 尝试一个简短请求，例如：*“创建一个任务，检查我的项目中最近的修改。”* 查看字幕并听取回复。
7. 点击工作区顶部的 **Stop** 或 Live 页面上的 **Stop voice** 结束通话。

也可以在根配置文件 `a13n-harness-ui.yaml` 中配置 Live：

```yaml title="a13n-harness-ui.yaml"
live:
  enabled: true
  model: model-codex
  voice: cove
  files_enabled: true
  instructions: "保持语音回复简洁、自然。"
```

将 `model-codex` 替换为已有的 Codex 订阅 Model ID，然后运行 `a13n-harness-ui config validate`。所选 Model 用于运行 Live 执行器，并确定语音所用的订阅账号组。语音部分使用 Codex Live 的预设模型。保存设置或打开 Live 页面后，麦克风保持关闭，直到您点击 **Start voice**。

## 交谈与工作

需要使用工具、文件、项目信息或协调其他工作的请求会交给 Live Thread。执行器空闲时会启动新的 Run；已有兼容的 Run 正在执行时，会向该 Run 补充指令。

1. 描述任务；如果工作属于已有项目，请说明目标 Project 或 Thread。
2. Live 执行器可以使用笔记、任务、Thread 协作、可选的工作区文件访问，以及已启用的全局文件记忆。它使用 `<configuration-directory>/live-workspace`，不会继承默认 Agent 的 Project、shell、MCP 服务器、插件、Skills、CodeAct 或子 Agent 列表。需要更多工具的工作会通过具备相应能力的其他根 Thread 或 Coordinator 完成。
3. 点击 **Open tasks & decisions** 打开 Live Thread，查看协调进展并处理待确认事项。委派任务的详细执行过程和结果在实际执行工作的 Thread 中查看。
4. 可以在同一个 WebUI 标签页内继续浏览其他页面。顶部会保留 **Microphone on** 指示和 **Stop** 控件。
5. 随时停止语音；如果还要停止任务，请在对应 Thread 中单独取消执行。

每个 App 进程同时只允许一个浏览器控制语音。刷新页面、离开 WebUI 或连接中断都会结束通话：需要再次点击 **Start voice** 才能重新连接。通话期间修改 Live 设置后，请先重启语音，再提交新任务。

## 结果与回报

Live 执行器保存成功结果后，会将最终文本发送给 Codex Live，用于生成语音回复。需要人工决定时，会提示您打开 Live Thread。中间输出、内部推理和工具执行过程不会自动朗读。

其他根 Thread 和 Coordinator 可以通过 Thread 消息工具向正在进行的通话报告结果：

```python
send_thread_message(
    thread_id="live",
    message="本次要求运行的单元测试已通过，请在当前 Thread 查看结果。",
    kind="report",
)
```

- `kind="report"`：将带有来源信息的文本发送给语音模型，作为语音回复的上下文。
- `kind="task"`：向 Live 执行器提交工作，是否接受取决于当前执行状态和待确认事项。
- 受管理的 Worker 和子 Thread 通过所属 Thread 或 Coordinator 汇报，不能直接向 Live 发送消息。
- 语音离线时，消息会跳过并返回 `live_offline`。重新连接后不会补播，结果仍保留在来源 Thread 中。

最终语音文字记录与任务历史分别保存。新通话可以使用最近保存的语音文字作为上下文；完整任务结果请在来源 Thread 中查看。

## 隐私与连接错误

音频通过加密的 WebRTC 通道在浏览器和 OpenAI 之间直接传输。Harness UI 负责连接控制、字幕和任务委派，订阅凭证保留在后端。OpenAI 会处理语音及提供给它的对话上下文。执行器读取的文件内容可能进入模型请求，发送给语音模型的任务结果也会进入语音上下文：请据此设置文件访问和任务权限。

| 常见问题                    | 排查与解决步骤                                                                        |
| --------------------------- | ------------------------------------------------------------------------------------- |
| **Start voice 按钮不可用**  | 在 **Settings → Chats → Live voice** 中启用 Live，并选择 Codex 订阅 Model。           |
| **麦克风无法开启**          | 允许浏览器使用麦克风，并通过 HTTPS 或 `localhost` 访问。                              |
| **提示其他浏览器占用 Live** | 先在拥有通话的标签页中停止语音，再从其他浏览器或标签页启动。                          |
| **Codex 拒绝连接**          | 检查所选订阅账号、该账号的 Codex Live 使用权限，以及到 ChatGPT 和 OpenAI 的网络连接。 |
| **音色不受支持**            | 选择当前支持的音色，例如 `cove`；旧值 `marin` 和 `cedar` 无法启动通话。               |
| **语音连接中断**            | 检查网络后，手动开始新的通话。                                                        |
| **任务等待人工决定**        | 点击 **Open tasks & decisions**，在 Live Thread 中处理待确认事项。                    |
| **任务执行期间语音断开**    | 在对应 Thread 中查看任务；停止语音或断线后，任务会继续执行。                          |

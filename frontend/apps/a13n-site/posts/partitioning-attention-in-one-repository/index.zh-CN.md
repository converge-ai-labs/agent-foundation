---
title: 用 a13n 开发 a13n（二）：自动管理 agent 的注意力
description: Harness UI 的 Coordinator 把设计、实现和审查分给不同的 Thread，自动把问题送回原工作树，直到变更符合仓库契约。
date: '2026-12-15'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

管理 agent 的注意力，首先要决定哪些信息必须贯穿每一轮工作，哪些细节留给经手的 agent 就够了。从第一次讨论设计到核对发布版本，用户目标、仓库契约和模块边界始终有效。一次搜索的结果、一个被否决的方案、一条编译报错，可能几分钟后就用不上了。

把这些信息塞进同一段对话，最近一次测试失败就会和最初的目标争夺注意力。等到 agent 自己审查代码时，它已经花了几十轮对话解释这套实现为什么行得通，很容易从最后修好的那一处开始看。手动拆开对话，又得有人在几个窗口间传递决定，盯着哪边停了，再把每条修改意见送回去。

[用 a13n 开发 a13n](/blog/zh-CN/building-a13n-with-a13n/) 讲了开发的外层循环。我们在公开的 Issue 里讨论，在 PR 里审查。人和 agent 都依据 `spec/` 理解契约，依据 `DEVELOPMENT.md` 判断代码质量，依据 `MAINTAINERS.md` 找到相应的负责人。上一篇的流程图里，负责人和 agent 一起实现、验证变更，只占一步。

这一篇展开讲这一步。几十项变更在 `.worktrees/` 下并行推进时，我们用 Harness UI 的 Coordinator 模式自动调度 agent 的注意力。[按需注入 Skill](/blog/zh-CN/just-in-time-skill-injection/) 在 agent 要执行某个操作时，把相应的规程交给它。Coordinator 在多条对话之间做类似的判断：**下一步该由哪个 Thread 来做，做这个判断需要哪些依据？**

## 自动化的注意力边界

![Coordinator 把设计、执行和独立审查分给不同的 worker。审查发现的问题回到原工作树，修正后再核验 PR。](attention-stage.svg "图 1. Coordinator 保留目标、调度工作。靛色表示契约，灰色短线表示各自的工具输出，黑色方块表示验证依据。")

Coordinator 和它负责的 worker 都是同一个 Project 下的独立根 Thread，各有自己的对话历史和执行周期。每次 Run 启动时都会确定本次使用的配置，因此可以按分工选择模型。图中由 Gemini 4 Carbon 负责协调，GPT-6.3 Astra 与它推敲设计，GPT-6.2 Sol 负责实现。审查时，再给 Astra 开一个全新的 Thread。

Coordinator 用 `list_threads` 列出自己负责的 worker，用 `get_thread` 查阅保存下来的结果。worker 可以查看自己和所属的 Coordinator，发消息也只能发给这个 Coordinator。设计上的决定影响实现时，Carbon 可以把结论和理由交给实现者，省去前面几轮争论的细节。

用 `create_worker` 分派新任务，或用 `send_thread_message` 继续已有任务后，Carbon 记下谁在负责、上次核实到了哪里、接下来要做什么。需要持续跟进时，可以把这几项写进 Bot Note，用 `link_thread_resource` 把工作树和之后的 PR 关联到 Thread。手上没有其他工作，Carbon 就结束这一轮。worker 接下来可以调用几十次工具，工具输出都留在自己的历史里，Carbon 也无需反复调用模型来轮询进度。

worker 会主动汇报结果。开启 `auto_followup` 后，worker 的一次 Run 结束时，Harness UI 还会尝试唤起 Coordinator，或把通知送进它正在进行的 Run。通知解决的是**什么时候来看**，保存下来的结果决定**下一步做什么**。检查失败，可以直接交回原 worker。要改变已经约定的产品行为，就交给用户判断。支持异步提问时，Carbon 可以通过 `ask_user_question_async` 提出问题，同时继续推进不依赖这个答案的工作。

## 动代码前先收敛契约

`coordinate-pair-design` 的第一步，是把用户已经确定的要求和 Carbon 自己设想的方案分开写。这样，Astra 可以保留目标，推翻方案。Carbon 要它找出相关契约、实际执行这条契约的代码路径，以及一个能让方案失效的情形。

Carbon 核实依据，再把剩下的问题发回同一个 Astra Thread。每一轮都能接着前一轮的判断往下推。等到接手实现的 worker 能说清接口是什么、哪些行为必须兼容、设计错了哪个测试会失败，设计就可以收敛了。整个讨论期间，主工作区保持原样。

以 `.worktrees/envd-screen-stream` 里正在开发的变更为例，设计要回答的是：旁观者看屏幕，会不会挤掉 agent 执行 `click` 或 `zoom` 所需的那次观察？EIP v1 的方案让 `computer.open_screen_stream` 返回 `FileReaderHandle`，后续图像帧走传输通道，整个过程不占用会话的 16 个观察槽位。

## 把执行噪音与主工作区隔离开

这里有两层隔离。`create_worker` 给 Sol 一份独立的对话历史。按 `coordinate-worktree-pr` 的约定，Sol 再拉取最新的 `origin/main`，记下起始提交，在 `.worktrees/<task>` 下为任务分支建立独立工作树。源码修改、生成的绑定和本地测试产物都留在这里。其他任务可以在各自的工作树里改同一份文件，到了集成时再处理重叠的改动。

Sol 依据 `CONTRIBUTING.md`，按变更影响的行为选择检查。一项横跨 Protobuf、Rust 原生截图和 Python 客户端的改动，可能要经过多轮代码生成、编译、格式化和传输测试。这些过程留在一起，Sol 排查下一次失败时就有据可查。Carbon 关心的是约定的行为有没有通过验证。

分派任务时就约定好：发布前先停下来。Sol 交回基线版本、`git status --short`、已跟踪文件的差异、新文件的内容，以及针对这份变更执行的命令和结果，包括失败和跳过的检查。Carbon 据此判断能否进入审查，省去了从构建日志里还原工作进度的过程。

## 用自动闭环维护仓库秩序

### 用未锚定的新历史做契约审查

Carbon 新开一个只读的 Astra Thread，给它最初的验收条件和待审的完整变更。模型还是参与设计的那个模型，对话历史换了一份。审查者先找出这份变更可能违反契约的地方，再看实现者为什么认为它能工作。

连待审变更的范围也需要核实。屏幕流开发期间，`git status` 一度把 `screen.rs`、`screen_stream.py` 和 `test_screen_stream.py` 都标成了 `??`。只读 `git diff HEAD`，就会同时漏掉生产者、消费者和把两端串起来的测试。

Carbon 对照实际文件核实审查意见。测试能区分承诺的新行为和旧行为吗？共享规则是否像 `DEVELOPMENT.md` 要求的那样，有明确且唯一的归属？契约变了，`spec/`、代码、测试和 `docs/` 是否一致？每个文件都属于这次变更吗？每份补丁单看都可能合理，合在一起能否长期维护，取决于这些问题有没有人持续追问。

### 自动打回收敛与发布核验

每确认一个问题，Carbon 就把违反的规则、相应的证据和验证修复的方法发回原来的 Sol Thread。Sol 在同一工作树里修改，交回新的差异和结果。Carbon 再检查受影响的路径。这样反复几轮，始终由同一个实现者接着改，判断是否完成的标准也保持不变。如果修复需要新的产品决定，或者超出了授权范围，Carbon 再把决定交给用户。

审查通过并获得发布授权后，Sol 按 `commit-push-pr` 提交、推送并创建或更新 PR。Carbon 核对目标分支和远端头提交的 SHA，确认发布内容与审过的版本一致，检查 PR 模板和验证说明，再查看该提交的 CI 状态。钩子或变基改变了内容，就重新审查和验证受影响的部分。CI 失败和维护者的反馈也交回原 worker。合并与清理分别按授权执行。

我们用 a13n 开发 a13n，这些日常需要也反过来塑造了 Harness UI。限定 Thread 的可见范围，Coordinator 就知道该去哪里查；自动跟进让它知道什么时候查；资源链接标明要核对哪个工作树和 PR。开启 Inbox 后，`post_to_inbox` 可以把待决的问题或已核实的结果送到用户面前。负责人把注意力留给真正需要自己判断的事，Coordinator 负责让每一轮工作都接得上下一轮。

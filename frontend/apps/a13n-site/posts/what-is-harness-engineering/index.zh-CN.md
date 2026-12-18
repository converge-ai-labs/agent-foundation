---
title: 什么是 Harness Engineering？
description: Agent Harness 决定模型看得到什么、哪些操作能执行、任务中断后从哪里继续。以软件包发布为例，拆解模型循环、工具审查、检查点和评测。
date: '2026-12-18'
authors: [a13n team]
---

**Agent Harness** 是 AI agent 的执行底座。它循环调用模型，为每一步决策准备上下文，控制工具调用，并把执行状态带到下一步。**Harness Engineering** 研究的是怎么设计这套机制，以及怎么衡量它对任务完成情况的影响。

以发布软件包为例。调用发布工具之前，agent 要读到发布规程；上传时，要有权访问指定的软件包仓库；请求超时后，还得查清这个版本到底发出去了没有。三件事发生在不同阶段。把它们都写进系统提示词，模型就知道了操作要求。至于每一步能否执行、执行后留下什么证据，则由 Harness 和宿主程序决定。

## Agent Harness 的执行循环

每次调用模型前，Harness 都会准备指令、相关历史和可用工具的定义。模型提出操作后，运行时校验参数、检查策略，把获准的调用交给工具执行，再把结果带回下一轮决策。模型给出通过校验的输出，循环就可以结束。任务也可能暂停等待输入，或因达到用量上限、执行失败而停止。

在 [a13n-harness](/docs/zh-CN/a13n-harness/) 中，下面三类信息各有自己的更新时机：

| 对象           | 生命周期                           | 在发布任务中的用途                                  |
| -------------- | ---------------------------------- | --------------------------------------------------- |
| `AgentSpec`    | 可以反复使用的定义                 | 指令、模型选择和用量限制                            |
| `RunBindings`  | 宿主程序为本次 Run 提供            | 执行环境、选用的 Skill 和运行时接入的服务           |
| `HarnessState` | 随对话（Thread）延续，可跨进程传递 | 消息历史、Capability 状态和执行环境提供方定义的状态 |

任务进行到一半，权限也可能发生变化。工程师可以批准构建，又在下一次 Run 开始前收回仓库访问权限。此时 agent 应当记得自己构建了哪个产物，再按当前权限判断能不能发布。

下面是两轮成功执行之间的交接。宿主程序已构建好 `executable`，并为两轮操作分别准备了运行时绑定。示例中把状态写成 JSON 再读回来的位置，就是宿主程序存取检查点的地方。

```python
from a13n_harness import HarnessState

first = await executable.run("Inspect the release candidate.", bindings=build_bindings)
first.output_or_raise()
saved = first.state.model_dump_json()

second = await executable.run(
    "Check whether this version is already in the registry.",
    previous_state=HarnessState.model_validate_json(saved),
    bindings=inspection_bindings,
)
assert first.thread_id == second.thread_id
assert first.run_id != second.run_id
```

[离线快速开始](/docs/zh-CN/a13n-harness/getting-started/)用一个输出确定的模型跑通了这两轮调用。要把执行过程展示在界面上，[a13n-stream-protocol](/docs/zh-CN/a13n-stream-protocol/) 会把增量文本、工具调用等观测信息转成 AG-UI 事件。浏览器显示“开始上传”时，宿主程序可能还在等仓库返回结果。

## 把注意力留给眼前的决策

上下文工程决定哪些信息会送到模型面前。这里有两笔开销：输入占了多少上下文窗口，模型又得从多少无关材料里筛出做决定所需的信息。目录即使命中了缓存，仍然占用上下文。构建失败的摘要再精简，也可能恰好漏掉了指出目标架构选错的那一行。

把产物名称、版本、摘要值和失败的检查项留在当前上下文里，完整构建日志留待按需查阅。管理大批操作规程时，也可以把本次 Run 能用的 Skill 和开场指令里列出的 Skill 分开。

例如，可以在发布 Skill 的 `SKILL.md` 文件头里加一条触发规则。下面用 `site-cli publish` 作为示例命令：

```yaml
expose-in-instructions: false
triggers:
  - shell: [site-cli, publish]
```

如果模型提出执行这条命令，却还没读过对应的 Skill，Harness 就会在分派前暂停调用。模型读完规程，可以检查发布目标、修改参数。[按需注入 Skill](/blog/zh-CN/just-in-time-skill-injection/) 减少了每轮开场的输入，代价是首次命中时多一道审查。如果规则过宽，一次就触发十几份规程，模型在调用工具时又得从头筛选材料。

让写补丁的 agent 审查自己的改动，遇到的则是另一类问题。压缩历史时，作者写补丁所依据的假设往往也保留了下来。审查者可以另开一段对话，只从契约、代码差异和测试结果入手。[在同一仓库中划分注意力](/blog/zh-CN/partitioning-attention-in-one-repository/)介绍了我们怎么在 [Harness UI](/docs/zh-CN/a13n-harness-ui/) 中做这种分工。

## 按操作分配权限

发布规程可以要求模型检查仓库地址。工具负责校验参数，宿主程序决定调用是否需要审批，[执行环境](/docs/zh-CN/environments/)则决定命令实际能读写哪些文件、访问哪些网络地址。

如果构建过程要运行来自拉取请求的脚本，而脚本已经拿到了发布令牌，那么把发布命令审得再细也很难保护仓库。构建时可以不提供这枚令牌，把审核过的产物和摘要值交给独立的发布步骤。在满足条件的 Linux 部署上，[Envd 出站控制](/docs/zh-CN/a13n-envd/egress/)还能在命令进程之外，给获准的 HTTPS 请求注入凭据。

还要看目标服务接受哪些操作。同一个仓库地址下可能托管了很多软件包。应当收窄凭据的权限，并在发送请求前核对包名。

## 恢复时，先查清外部操作的结果

发布工具发出上传请求，仓库已经收下软件包，工作进程却在工具结果写入持久化检查点之前退出了。接手的进程只看到一次没有结果的调用。即便请求压根没发出去，留下的记录也可能完全一样。

> 工具结果缺失，说明 agent 还不知道结果。仓库是否已经接受了这个版本，要到仓库里查。

恢复时，Harness 根据工具的 `recovery_retryable()` 声明和恢复策略，判断哪些未收到结果的调用可以按当前权限重试。遇到中断的发布操作，先按包名和版本查询仓库。摘要值一致，就记为成功；摘要值不同，就停下来处理冲突；仓库还给不出确定答复，就保留“结果未知”的状态。

[检查点的持久化](/docs/zh-CN/a13n-harness/state-and-resume/)由宿主程序负责。单进程应用可以在一轮结束后保存状态。多个工作进程协作时，还要防止旧进程覆盖新进度，并把待审批的调用和对应状态一起保存。[从 Harness 到 Agent 应用](/blog/zh-CN/from-harness-to-agent-app/)进一步介绍了 [Service](/docs/zh-CN/a13n-service/) 如何接手这些工作。

## 评测整个执行循环

评测框架为 agent 准备初始状态、执行预算和独立的判分方法。要测这次发布，就在仓库接受上传之后、工具返回之前制造一次中断。恢复后检查仓库和请求日志。即使 agent 最后说对了结果，只要又发起过一次上传，这项测试也应判为失败。

每次只改一个条件。用相同模型跑同一组任务，对比开场加载和按需注入 Skill 的效果。记录任务成功率、输入 token 数、第一次有效操作前的等待时间，以及有多少次调用暂停下来接受审查。测试集里也要有根本不需要发布的任务：它们照样为预先加载的目录付费，却用不到里面的规程。

以下两次评测说明了为什么公布分数时也要交代统计口径：

- [Terminal-Bench 4.0](/blog/zh-CN/terminal-bench-4-benchmark/) 中，GPT-6.1 Sol 搭配 a13n Harness，通过了 62 项任务中的 36 项。推理成本估算只覆盖官方用量记录完整的 61 项任务，并沿用了 Codex 各项任务的缓存命中率假设。
- [FrontierHarness Eval](/blog/zh-CN/frontierharness-eval-kimi-k3/) 中，Kimi K3 搭配 a13n Harness，通过了入选的 30 项任务中的 21 项。本地有 3 次 DeepSWE 试验超过了 3,600 秒，而基线数据在这个时长上呈现出截断迹象。哪些阶段计入时限，会直接影响比较结果。

对发布任务来说，最有价值的回归测试可能就是一次被打断的上传。要让它通过，设计者得回答三个具体问题：权限从哪里来，进程退出后留下了什么，拿到哪条证据才算发布成功。

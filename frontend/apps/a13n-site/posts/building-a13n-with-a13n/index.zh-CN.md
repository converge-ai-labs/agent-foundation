---
title: 用 a13n 开发 a13n
description: 公开开发、共享设计契约，以及我们在日常使用中持续改进的协作工具。
date: '2026-11-05'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

## 开发原则

开发 a13n 时，我们遵循两条原则：

- 公开开发，公开讨论。
- 让思考、讨论、实践和验证不断循环。

### 公开开发，公开讨论

我们用 Issue 和 PR 公开问题、设计讨论、行动项与实现结果。社区可以全程参与：提出需求、质疑设计、补充信息、实现改动、验证结果。

有时讨论也在线下同步中进行。我们会把结论和推理依据发到 Issue，让没到场的开发者和社区成员能够了解进展，从同一份信息接着讨论。后续行动也留在 Issue 里，让讨论与实际工作连在一起。

### 思考、讨论、实践、验证

Issue 和 PR 是这个循环中的协作节点。Issue 承载问题分析、延伸讨论和新的行动项；PR 收录实现结果与评审意见。思考和讨论明确这一轮的目标、约束和责任，实践与验证检验这些判断。

讨论形成结论后，我们把 Issue 交给具体的人推进。负责人自行选用合适的工具和 agent，留出连续的工作时间，在职责范围内独立思考、实现和检查。遇到新问题，可以回到 Issue 继续讨论，也可以先在 Slack 或 Lark 沟通。

工作中发现的问题回到 Issue。如果实践推翻了先前的判断，就基于新事实重新讨论、调整方案。每轮讨论都应该吸收实际工作带来的信息，并导出下一步行动。

实现通过 PR 进入评审。PR 合并后，测试和实际使用继续进行；也可能在评审中发现需要回到 Issue 再讨论的问题。验证所得的新发现和行动项进入下一轮思考、讨论和实践。

![以 Issue 和 PR 为节点的开发循环](development-cycle.svg "图 1. 社区讨论和线下同步的结论汇入 Issue。负责人选择工具与 agent 实现并检查改动，再提交 PR。评审可能让改动回到讨论；合并后的测试与使用继续产生新发现和行动项。")

## 设计契约与维护者

我们用设计契约（spec）和维护者责任制保证代码质量。Spec 定义系统行为、责任划分与边界。维护者在各自负责的范围内做设计判断、评审改动。人和 agent 都按这些约束工作。

仓库把已接受的产品与架构设计放在 `spec/`，提案和讨论留在 Issue，实现评审走 PR。设计契约发生变化时，相关 spec、实现、测试和文档一起更新，让设计依据与实际行为保持一致。之后的贡献者可以在这个基础上理解、修改和验证系统。

`MAINTAINERS.md` 按责任范围记录维护者。选择评审人以改动意图和受影响的架构边界为准，文件路径提供辅助线索。跨多个领域的改动需要各相关维护者评审；模块边界改变时，维护责任也随之调整。

`DEVELOPMENT.md` 规定代码质量要求：统一领域概念，明确职责，让共享规则有明确归属；执行路径保持直接，方便追踪状态、副作用、资源生命周期和失败处理。只为眼下的需要引入抽象，减少维护者一次要理解或改动的内容。在规则所属的位置解决问题，再检查受影响的调用方。

人工编写和 agent 生成的代码遵循同一套要求。一个改动能否留下，取决于它是否符合设计、解决真实问题，以及是否值得付出运行和维护成本。有了 AI，这些判断仍要做。评估技术债时，我们先看设计取舍、责任是否清楚，以及这部分是否有人持续维护。

![设计契约、维护者与变更评审如何配合](spec-owner.svg "图 2. Spec 为实现和评审提供共同依据。维护者按职责和架构边界评审改动。设计契约变化时，相关 spec、代码、测试和文档一起更新。人工编写和 agent 生成的代码采用同一质量标准。")

## 做自己的协作工具，在使用中改进 a13n

我们用 [a13n Harness UI](/docs/zh-CN/a13n-harness-ui/) 跑这套开发流程。[如何在同一个仓库里分配注意力](/blog/zh-CN/partitioning-attention-in-one-repository/)接着追踪一项变更，看看设计、实现和独立审查如何衔接。

为了更好地协作，我们用 a13n 做了自己的 bot，接入 Lark、Slack 和 GitHub。它参与日常开发，实际使用让我们看清 a13n 还需要改进哪些地方。

我们希望用统一的方式获取项目上下文。讨论可以散在不同平台；换一个平台时，应当能接着聊、接着做，不必重新介绍背景。我们的 bot 串起这些讨论的项目上下文。我们也持续改进 a13n 的上下文共享和跨 Thread 通信，让信息跟着工作走。[^shared-context]

我们希望主入口始终响应，消息及时回复，任务也能高质量交付。这促使我们改进异步执行和上下文管理，包括耗时工具自动转后台、执行中接收补充输入、在后台压缩上下文。这样主入口可以继续沟通，负责执行任务的 agent 也得到独立的工作空间和必要上下文。[^responsive-entry]

我们还希望系统能随着项目和任务一起增长，长时间持续运行。为此，我们不断改进记忆、环境管理和 Thread 管理：累积项目知识，为任务指定明确的执行环境，让跨 Thread 的工作可以组织、追踪和恢复。这些能力既支撑 bot 的日常协作，也沉淀为 a13n 可复用的基础能力。[^long-running]

![Bot 的讨论入口、任务协调和共享项目上下文](bot-architecture.svg "图 3. Lark、Slack 和 GitHub 提供讨论入口；每场讨论的 Main 规划并协调自己的 Work Thread。项目级 Core 串联各个 Main 的知识并维护共享记忆。各 Thread 保留自身的工作上下文，通过共享项目知识协作。")

这就是我们的自用反馈循环。协作需求确定目标，日常使用检验设计。发现的问题回到 Issue 讨论，由相关负责人推动改进，再经 PR 评审回到使用场景。思考、讨论、实践与验证同样用于改进我们自己的工具和开发流程。

![协作需求、a13n 改进与日常使用构成反馈循环](dogfooding-workflow.svg "图 4. 协作的目标是上下文连续、响应及时、运行持久。Issue 把问题转成讨论和行动项。负责人选择工具和 agent 完成工作，再通过 PR 交给维护者评审。改进后的 a13n 回到 bot 和日常开发，使用中又会产生新的证据与问题。")

[^shared-context]: 共享记忆：[PR #711](https://github.com/converge-ai-labs/agent-foundation/pull/711)。Thread 协调：[PR #672](https://github.com/converge-ai-labs/agent-foundation/pull/672)。

[^responsive-entry]: 异步执行和执行中追加指引：[Issue #1130](https://github.com/converge-ai-labs/agent-foundation/issues/1130)、[PR #1140](https://github.com/converge-ai-labs/agent-foundation/pull/1140)、[PR #1162](https://github.com/converge-ai-labs/agent-foundation/pull/1162)。后台上下文压缩：[PR #1241](https://github.com/converge-ai-labs/agent-foundation/pull/1241)、[PR #1250](https://github.com/converge-ai-labs/agent-foundation/pull/1250)。

[^long-running]: 记忆预算：[Issue #873](https://github.com/converge-ai-labs/agent-foundation/issues/873)、[PR #874](https://github.com/converge-ai-labs/agent-foundation/pull/874)。Environment 生命周期：[PR #584](https://github.com/converge-ai-labs/agent-foundation/pull/584)。Thread 资源回收：[PR #1339](https://github.com/converge-ai-labs/agent-foundation/pull/1339)。

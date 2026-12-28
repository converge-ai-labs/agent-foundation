---
title: Terminal-Bench 4.0 上的 a13n Harness 基准评测
description: a13n 通过了 Terminal-Bench 4.0 的 62 项任务中的 36 项；推理成本按 Codex 逐任务的缓存命中率，在 61 项任务上估算。
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × Terminal-Bench 4.0: Comparable pass rate and inference cost'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1015
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

我们用 [a13n Harness](/docs/zh-CN/a13n-harness/) 和推理强度设为最高的 GPT-6.1 Sol，运行了 Terminal-Bench 4.0 的 62 项任务。a13n **通过 36 项（58.06%）**；从 Codex 0.159.0 公布的结果中筛出同一组任务重新计算，**通过率为 58.77%**。两者的实测差距约为 **0.7 个百分点**。

在官方用量记录完整的 61 项任务中，a13n 的推理成本估算为 **$98.73**，Codex 每轮为 **$97.70**。**a13n 的金额以 Codex 逐任务缓存命中率为假设**，用于在统一缓存假设下比较用量。a13n 的实际缓存表现和账单金额需要另行测量。[评测报告](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

![a13n 与 Codex 的通过率和推理成本](results.svg "图 1. 通过率按共同的 62 项任务计算；成本按官方用量完整的 61 项任务计算。a13n 成本采用官方逐任务缓存命中率估算。两者均不计其他尝试和机器开销。")

费用口径包含选定的运行或最终运行，不计其他尝试及机器成本。

## 比较相同的 62 项任务

| 条件           | a13n Harness                                  | 官方 Codex                  |
| -------------- | --------------------------------------------- | --------------------------- |
| 模型与推理强度 | GPT-6.1 Sol，`max`                            | GPT-6.1 Sol，`max`          |
| 任务集         | Terminal-Bench 4.0.0 的 66 项任务中选取 62 项 | 相同的 62 项任务            |
| 有效评分结果   | 36 项通过，26 项失败                          | 308 条评分记录中 181 条成功 |
| 保留的运行     | 每项任务保留一条最终结果                      | 每项任务保留五条最终记录    |
| 构建版本       | 基于 `4eb06e8` 并带本地修改的开发构建         | Codex 0.159.0               |

官方 310 条最终记录中有 308 条有效评分。从 Codex 的分母中排除两条缺失评分的记录，比较范围仍涵盖全部 62 项任务。两边保留的运行次数不同，这组实测结果只能用于描述本次差距，无法据此认定统计等效。

## 推理成本是怎么估算的

`cumulative-layout-shift` 的五次官方运行中，有一次缺少用量记录，因此成本比较在两侧都排除了这项任务。在其余 61 项任务中，a13n 的估算值**每轮高出 $1.03**，约 **1.1%**。

我们保留 a13n 的输入和输出 token 数，对每项任务套用相应的官方缓存命中率，再把各项费用加总。固定缓存假设之后，两边的估算值相近，说明在该缓存假设下 token 用量折算出的费用接近。实测缓存命中率和实际推理支出需要独立数据。[成本计算方法](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)

如果纳入全部 62 项任务，a13n 的估算值为 $106.88，官方每轮已知费用为 $102.53。这组数据中官方用量记录不全，两项总额的覆盖范围不同。

## 主机资源限制排除了四项任务

Terminal-Bench 4.0 包含 66 项任务。我们的主机有 12 个 CPU 线程、约 32 GiB 内存，没有符合下列任务要求的 NVIDIA GPU。两侧都排除了这四项任务：

| 排除的任务              | 资源限制                           |
| ----------------------- | ---------------------------------- |
| `fp8-rmsnorm-gemm`      | 缺少所需的 GPU 能力                |
| `jax-speedrun-gpu`      | 缺少所需的 GPU 能力                |
| `math-eval-grader`      | 缺少所需的 GPU 能力                |
| `live-database-cutover` | 需要 16 个 CPU，主机只有 12 个线程 |

## 任务如何运行

Harbor 0.23.0 为每项任务准备对应的 Docker 容器。评测使用实际的 Harness UI App 驱动模型，通过原生文件和 Shell 工具工作，并按需连接任务声明的 Skill 和 MCP 服务。每项任务由自己的验证程序判定通过或失败。受评测的 a13n 构建在基础提交 `4eb06e8` 上包含本地修改。**公开报告缺少这些修改的补丁和完整构建清单。** 要精确复现评测，除了基础提交，还需取得这些构建信息和执行配置。

数据集版本是 Terminal-Bench 4.0.0。该版调整了资源、环境、指令与验证程序，所以版本也是比较条件的一部分。[Terminal-Bench 4.0 发布说明](https://www.tbench.ai/news/terminal-bench-4-0)

## 使用 a13n

可以用 [Harness UI](/docs/zh-CN/a13n-harness-ui/) 交互式完成任务，也可以按 [Harness 文档](/docs/zh-CN/a13n-harness/)把 agent 嵌入 Python 应用。

[完整评测报告](https://github.com/converge-ai-labs/agent-foundation/discussions/1015)包含结果、排除项与费用明细。使用不同模型和任务集的另一组评测见 [a13n Harness 搭配 Kimi K3 的 FrontierHarness Eval 评测](/blog/zh-CN/frontierharness-eval-kimi-k3/)。

[编程 Agent 工作台（英文）](/use-cases/coding-agent-workbench/)展示了交互式工作流程。[什么是 Harness Engineering](/blog/zh-CN/what-is-harness-engineering/)解释了 Harness 如何运行模型循环、检查工具调用并恢复执行。

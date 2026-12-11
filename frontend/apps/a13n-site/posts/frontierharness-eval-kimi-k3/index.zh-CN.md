---
title: a13n Harness 搭配 Kimi K3 的 FrontierHarness Eval 评测
description: 从入选的 30 项任务中通过了 21 项。本文用两种口径看推理成本，记录实际任务结果，并说明本地对比的时限问题。
date: '2026-11-03'
authors: [a13n team]
report:
  title: 'a13n Harness × FrontierHarness Eval: 21/30 tasks with Kimi K3'
  url: https://github.com/converge-ai-labs/agent-foundation/discussions/1064
  author:
    name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

我们用 a13n Harness 和 Kimi K3 跑了全部 30 项 FrontierHarness Eval 任务，**通过 21 项（70.0%）**。报告给出的单任务成本中位数为 **$0.41**，总费用除以通过数为 **$2.93**。**30 项任务中有 22 项**具备完整的原始用量记录。[评测报告](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

目前公开记录无法确认本地运行与已发布基线采用相同的 DeepSWE 时限。因此本文报告观测结果，不给出榜单排名。

锁定的 v1.0 评测集包括 **21 项 Terminal-Bench 2.1 任务**和 **9 项 DeepSWE v1.1 任务**。a13n 分别通过 **15/21** 和 **6/9**。这是特选任务集，与我们另一份报告的 Terminal-Bench 4.0 评测采用不同的数据。[锁定的基准清单](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/benchmark.json)

## 成绩背后的时限问题

锁定的基线数据中，**20 次 DeepSWE 失败恰好耗时 3,600 秒**，其余基线记录都在这之前结束。这个分布符合一小时截止的情形，但只看耗时无法确定这条时限覆盖了哪些执行阶段。上游方法说明指出，单元 watchdog 会记录所配置的时限。[基线记录](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/results/eval-data.json) · [时长定义](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

本地 a13n 的 DeepSWE 试验有三次超过 3,600 秒：

| 任务                              | 保留结果 |  全程耗时 |
| --------------------------------- | -------- | --------: |
| Arktype JSON schema refs          | 通过     | 4,902.6 s |
| Meriyah resource declarations     | 失败     | 4,834.6 s |
| Python statemachine state scoping | 失败     | 5,555.7 s |

这些本地耗时包含在 Apple Silicon 上通过 amd64 仿真完成的准备和验证阶段。要与基线对齐，需要公开报告未包含的分阶段耗时和截止时间配置。仿真或许能解释一部分开销，但无法据此确定双方留给 agent 的时间相同。

作为敏感性检查，如果把 Arktype 的通过改计为失败，成绩将是 **20/30（66.7%）**，通过数与锁定的 Codex 结果相同。若报告总费用仍为 $61.4333，则**每项通过成本为 $3.07**。这是按假设重新计数，没有重新运行或验证超时修正。要把这一项任务的差距归因于 Harness，得先对齐截止时间和各阶段的耗时。

## 通过率与两种成本口径

图表使用**单任务成本中位数**，成功和失败的任务都纳入。a13n 的报告中位数为 $0.4137；锁定的 Codex 中位数为 $0.2305。已公布的十二种基线配置中，有十一种的中位数低于 a13n 的报告值，各自的费用覆盖率和执行条件并不相同。

![a13n 和锁定的 12 种已公布配置的通过率与单任务成本中位数](comparison.svg "图 1. 单任务成本中位数使用可获得的首轮冷启动任务费用，包含失败任务。a13n 是未参与排名的本地运行，部分用量缺失，时限尚不可直接比较。空心基线点表示有任务费用缺失。成本轴采用对数刻度。")

表中同时列出**每项通过成本**。它回答的是另一个问题：包含失败任务的总报告成本，平均摊到每项通过任务上是多少。

<details>
<summary>全部 13 种配置及成本数据覆盖率</summary>

| Harness                  |    通过数 | 单任务中位数 | 每项通过成本 | 成本数据                 |
| ------------------------ | --------: | -----------: | -----------: | ------------------------ |
| **a13n Harness（本地）** | **21/30** |  **$0.4137** |  **$2.9254** | 30 项估算；**22 项完整** |
| Codex                    |     20/30 |      $0.2305 |      $3.4683 | 30/30 项                 |
| Claude Code              |     19/30 |      $0.3941 |     $18.3368 | 29/30 项                 |
| DSH Creator              |     19/30 |      $0.1697 |      $3.2849 | 27/30 项                 |
| DSH PTC                  |     18/30 |      $0.1648 |      $4.5774 | 27/30 项                 |
| DSH Standard             |     18/30 |      $0.3088 |      $3.4589 | 27/30 项                 |
| Pi                       |     18/30 |      $0.2347 |      $2.4330 | 30/30 项                 |
| DSH Minimal              |     17/30 |      $0.3385 |      $4.7180 | 26/30 项                 |
| Kimi Code                |     17/30 |      $0.2564 |      $3.6471 | 30/30 项                 |
| Oh My Pi                 |     17/30 |      $0.2392 |      $4.7455 | 30/30 项                 |
| Exo Harness              |     16/30 |      $0.3142 |      $1.0452 | 30/30 项                 |
| Hermes                   |     15/30 |      $0.4331 |      $2.9043 | 28/30 项                 |
| OpenCode                 |     15/30 |      $0.0870 |      $3.2443 | 29/30 项                 |

基线中位数用锁定数据中非空的规范字段 `cost_first_cold_usd` 重新计算，包含失败任务；缺失的任务费用不计入。a13n 的中位数来自报告中的 30 项任务估算，其中 8 项原始用量记录不完整。总费用和每项通过成本排除了 9 条费用未知的请求。部分记录只反映已取得的用量，与数据齐全的行覆盖程度不同。

Pi、Exo Harness 和 Hermes 报告的每项通过成本低于 a13n，通过的任务也更少。Hermes 有 30 项中的 28 项任务成本数据。本地运行成功任务的全程耗时中位数为 7 分 03 秒，Codex 为 6 分 43 秒，两者均包含准备与验证。

锁定版本的上游指南采用了相互冲突的成本命名，其中后加入的官网对齐规则以总费用除以通过数为准。本文的**中位数**始终是各任务费用的统计中位数；**每项通过成本**始终是报告总费用除以通过数。[上游指南](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/SKILL.md)

</details>

报告成本大部分来自九项 DeepSWE 任务。a13n 和 Codex 在两个子集上的成本高低正好相反：

| 入选任务子集                  | a13n 报告成本 | 锁定的 Codex 成本 |
| ----------------------------- | ------------: | ----------------: |
| DeepSWE，9 项任务             |        $54.80 |            $64.51 |
| Terminal-Bench 2.1，21 项任务 |         $6.63 |             $4.86 |

基线采用 Runta 恢复的环境与 Fireworks；a13n 使用本地 OrbStack、不同版本的 runner，并通过内部网关的 `bailian-kimi-k3` 路由访问模型。本次评测没有做条件匹配的对照实验。这些差异也会影响速度、缓存效果和成本。

## 三条保留下来的任务记录

**SCC 有界内存溢写任务约用 3,065 秒通过。** a13n 完成了 `datacurve/scc-bounded-memory-spilling`；锁定的已公布结果中，12 种配置均未通过这项任务。解释这一结果时，仍需考虑上文的时限和环境差异。[逐任务结果](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

**Merge-diff 后来重试通过，但仍记为失败。** 原始尝试超过了 agent 的 900 秒时限，runner 原始状态中的清理错误掩盖了这一超时。评测保留这个首次有效结果，排除后来通过的重试。

**Meriyah 保留首次有效的干净重跑。** 先前的一次尝试得到了上游参考答案，因而被隔离。在一次仅发生于准备阶段的失败之后，干净重跑通过了 49 项 fail-to-pass 测试中的 48 项，以及全部 51,469 项 pass-to-pass 测试。唯一失败项涉及在 `for-of` 里使用 `using`，且绑定名是 `of`。我们保留这次失败，没有挑选另一次改进质量的重试。

Meriyah 重跑使用离线依赖缓存，将 agent 的出站访问限制到模型网关，并使用独立的离线验证器。其他任务沿用各自任务或套件的策略。[结果选取及干净重跑审计](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

## 报告成本怎么算

我们按锁定的上游 [`kimi-k3-2026-08-20` 价目表](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/skills/frontierharness-eval/scripts/pricing.json)计算 token 费用：每百万未缓存输入或缓存写入 token 为 $3.00，每百万缓存读取 token 为 $0.30，每百万输出 token 为 $15.00。这是统一评测所用的费率，与供应商的实际账单是两套口径。

首轮冷启动归一化把每项任务首个纳入统计的根生成请求中的缓存读取，按未缓存输入计价。报告总额由 $60.91 增至 **$61.4332878**。除以 21 项通过任务，得**每项通过成本 $2.9254**；取 30 项报告估算的中位数，得**单任务成本中位数 $0.4137**。

费用覆盖 **1,119 条保留请求记录中的 1,110 条**。有 9 条请求没有可用的响应或用量，费用未知。早期冒烟测试、基础设施问题导致的无效尝试、隔离的尝试、已被替代的重试和机器成本均排除。30 项任务中 **22 项**有完整原始用量记录，公布的总额计入全部 30 项中可获得的用量。[费用明细](https://github.com/converge-ai-labs/agent-foundation/discussions/1064)

<details>
<summary>执行条件与复现范围</summary>

| 设置            | a13n 本地运行                                                                                                                            |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Foundation 提交 | [`c7e2871`](https://github.com/converge-ai-labs/agent-foundation/commit/c7e287142188dd581ef37daea8fdcfa59f310857)                        |
| 锁定的基准      | FrontierHarness Eval v1.0，提交 [`e837a70`](https://github.com/frontier-harness-eval/eval/tree/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63) |
| 任务来源        | Terminal-Bench 2.1 与 DeepSWE v1.1 的入选任务                                                                                            |
| 模型访问        | 通过内部 OpenAI 兼容网关的 `bailian-kimi-k3` 路由访问 Kimi K3；未显式覆盖模型设置                                                        |
| 应用            | 实际的 Harness UI App，使用原生文件、Shell 和读图工具                                                                                    |
| Runner          | Terminal-Bench 用 Harbor 0.23.0；DeepSWE 用 Pier 0.3.1                                                                                   |
| 主机            | Apple Silicon/macOS，配合 OrbStack 仿真运行 Linux amd64 任务镜像                                                                         |
| 评测日期        | 2026 年 10 月 15–16 日                                                                                                                   |

评测使用通用的 Harness UI 指令，所有任务采用同一套固定的适配器指引，没有针对基准调优指令来减少 token 或推理成本。每项任务的原始说明作为用户任务直接提交，适配器保留了 Agent 循环。上游的[复现流程](https://github.com/frontier-harness-eval/eval/blob/e837a70bd6beb4e72eeeda62dd06e3bd34f6cb63/README.md)要求用条件匹配的对照来确定结果可以比较。

公开报告包括选定结果、费用明细和产物标识。原始本地执行产物未公开，对齐比较条件所需的时序证据也未发布；报告的用途是呈现结果和账目，完整复现需要另外取得这些材料。

</details>

## 使用 a13n

可以用 [Harness UI](/docs/zh-CN/a13n-harness-ui/) 交互式完成任务，也可以按 [Harness 文档](/docs/zh-CN/a13n-harness/)把 agent 嵌入 Python 应用。

使用 GPT-6.1 Sol 和不同版本基准的评测见 [a13n Harness 的 Terminal-Bench 4.0 评测](/blog/zh-CN/terminal-bench-4-benchmark/)。

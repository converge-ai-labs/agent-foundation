---
title: a13n 的 Live Computer Use：原子工具、CodeAct 与 DSL 实测
description: 我们删掉了 computer_batch，把 Live Computer Use 收口到原子工具加 CodeAct，并在三个实时模型上做了 72 组对比实验。
date: '2026-12-25'
authors:
  - name: Zhongsheng Ji
    url: https://github.com/Wh1isper
    avatar: https://avatars.githubusercontent.com/u/43375501?u=fc30be3ffc549b9c2ceb82590c9e2782eeaeaeef&v=4&s=80
---

在 Agent Foundation（a13n）里，Live Computer Use 由 `a13n-envd` 提供原生桌面采集与输入，`a13n-harness` 负责实时流控制与工具边界，`a13n-harness-ui` 和 `a13n-service` 分别承接本地交互和托管运行。[^live-arch]

这套能力上线后，我们把主要精力放在一个很具体的问题上：给实时多模态模型暴露桌面操作时，工具层应该怎么设计。我们最初实现了 `computer_batch`，后来删掉了它，也没有引入文本行 DSL，而是统一收口到「原子桌面工具 + 现有 CodeAct」。下面记录我们的方案、取舍过程、72 组实测数据，以及由此看到的真实瓶颈。

## 我们的方案

Live Computer Use 的运行时分三层：

- **桌面采集与输入（`a13n-envd`）**：屏幕流通过 `computer.open_screen_stream` 走二进制 `ESF1` 帧通道，编码前做 64×36 网格采样，跳过没有变化的帧，静止 5 秒补刷一帧；生产者最多只保留一帧已编码图像，未消费完时丢弃过期 tick，避免旧帧堆积。输入动作都是有界的原子原语：`click`、`move`、`drag`、`scroll`、`type_text`、`press_keys`，外加 `zoom`、剪贴板读写和原生无障碍树（macOS AX / Windows UIA / Linux AT-SPI）。
- **共享桌面控制边界（`a13n-harness`）**：桌面是人机共享的可变状态，不是独占沙箱。`LiveControlGate` 按 `Guide` 和 `Control` 分离读写权限：Guide 模式只允许观察和通过 `overlay_set` 在宿主侧绘制瞬态标注；进入 Control 模式后，每次变更调用都在校验阶段钉死 `(share_epoch, control_epoch, mount_execution, geometry)`，派发前再复核一次。用户移动鼠标、切目标、双按 `Esc` 或语音打断会递增 epoch，排队中的操作直接取消，不自动重放。指针坐标采用 `normalized_1000`（`0..1000` 整数），通过 `observation_id="live"` 懒绑定当前帧尺寸。
- **动作执行面（原子工具 + 内联 CodeAct）**：单步操作直接调原子工具；多步序列、循环、剪贴板读取后分支判断，或者过滤无障碍树后再点击，统一交给现有的 `CodeActCapability`（`run_code`）。

![桌面帧从 envd 传给模型，直调和 CodeAct 发出的输入都经过同一个控制门。](control-boundary.svg "图 1. Guide 可以观察和标注。Control 在派发每个输入动作前复核权限，打断后不重放。")

这个结构和我们在 Browser Use 里的做法一致：原子工具直接声明在 wire 上，多步编排走受限 Python。`CodeActConfig` 保持默认的 `catalog_argument_schemas=False`，指令里的目录只列出可调用的函数名（约 1 KB），参数 schema 由 wire 上的原生工具声明提供，不会在纯文本指令里重复传输。

如果要为托管 agent 配置桌面、授予观察或输入权限，并在 Console 中接管，可参考 [Service 桌面操作指南](/docs/zh-CN/a13n-service/computer-use/)。如果任务只需在最后一步使用桌面，可按[沙箱执行、桌面验证的工作流程](/use-cases/computer-use-sandbox-agents/)将两者分开。

## 为什么删掉 `computer_batch`，也不做 DSL

我们在最初版本里加过 `computer_batch`：一个 1 到 8 步、包含 6 种动作变体的 tagged union 工具，想以此减少连续点击和输入的往返次数。

实际在实时模型上跑下来，这个工具带来了三类问题：

- **Schema 与校验摩擦**：早期 6 个步骤类的 `kind` 带默认值，导致 Gemini Live 声明里没有把它放进 `required`，模型漏传 `kind` 直接触发 `union_tag_not_found`；[^pr-2547] 坐标和步骤对象缺少 `extra="forbid"` 时，`mouse_button: "right"` 会被静默忽略并执行成左键点击；[^pr-2557] 规范小写键名（`enter`、`control`、`meta` 等）只写在独立工具 `computer_press_keys` 的文档里，模型在 batch 里传 `Return` 或 `Enter` 时又拿不到自包含的纠错提示。[^pr-2569]
- **重复的执行面**：即便修完上述 schema 和校验问题，Harness 里仍然同时存在 `computer_batch` 和 `run_code` 两套多步机制。遇到超过 8 步的序列、或者需要先读剪贴板/无障碍树再决定下一步时，仍然绕不开 `CodeAct`。
- **跨组件契约负担**：`computer_batch` 不只存在于 Harness，还要同步维护在 Harness UI 的提示词、Service 的 toolset 目录与持久化配置里。

因此在 [PR #2570](https://github.com/converge-ai-labs/agent-foundation/pull/2570) 中，我们删掉了 `computer_batch` 和 6 个 `*Step` 模型，把 Computer Use 对齐到原子工具 + CodeAct。Service 侧只在可信持久化读取边界忽略历史记录里遗留的 `computer.tools.batch`，新提交继续按未知工具拒绝。

删掉 JSON batch 之后，另一个自然的问题是：要不要像 `freefall` 这类桌面语音工具那样，在应用层做一个文本行 DSL（例如 `commands: list[str]`）专门承接固定多步操作？

我们评估了原版 Skydive 的协议反演以及 `freefall`、`MiniSkydive` 等开源实现。`freefall` 没有通用 Python 沙箱，靠 `act(lines)` 合并多步调用；而 a13n 已经把受限 Python 沙箱做成了底座能力。如果在 Harness 里再加一套 DSL，就要长期维护一套并行解析器、别名归一化规则和错误提示，且依然覆盖不了带读取和分支的任务。唯一可能改变这个判断的条件，是实时模型写 Python `run_code` 的准确率或稳定性明显不如扁平 DSL。所以我们搭了一套评测直接测。

## Bench 设计与 72 组实测

我们在独立分支 [`bench/live-computer-formats`](https://github.com/converge-ai-labs/agent-foundation/tree/bench/live-computer-formats/dev/harness/live_computer_bench) 的 `dev/harness/live_computer_bench/` 下构建了可以离线回放的评测套件，不合入 `main`：

- **4 套 1280×720 合成桌面**：由无头 Chrome 渲染为固定 PNG，并导出每个目标控件的精确 DOM 像素框。场景包括带 16×16 小复选框和相似按钮的 SaaS 任务表、带 6 个易混文件名的暗色 IDE、三列看板（含相似卡片名与滚动区），以及毛玻璃审批表单。
- **分层 12 题（`core12`，L1–L4 各 3 题）**：
  - **L1（单步细节）**：右键点相似文件名、精确 350ms 拖拽、含引号/反斜杠/换行/中文的极端字面量输入；
  - **L2（4–8 步序列）**：4 步与 8 步显式批处理、目标导向复合操作；
  - **L3（10 步操作与小目标）**：连续勾选 5 个 `Failed` 行的小复选框并点击正确重试按钮、10 步表单填充与多字段编辑；
  - **L4（状态读取与编排）**：读剪贴板按结果决定审批或拒绝、查无障碍树定位后点击、`overlay_set` 标注两个区域后再输入。
- **派发层评分**：预言机检查真实派发到底层的原子动作序列、半开区间像素命中框、按键和字面文本，不看模型自然语言回复。操作后画面保持不变。失败时记录脱敏归因（点位偏差像素、参数差异字段、顺序/多余动作）。

两臂均跑在已合入 PR #2570 的 `a54dd07dc` 上：

- **`atomic_codeact`**：生产栈本身——原子桌面工具声明在 wire 上，配原生内联 `CodeAct`（`catalog_argument_schemas=False`），无 `computer_batch`。
- **`dsl_batch_v2`**：去掉 6 个单步输入工具，提供借鉴 `freefall` 的宽容 DSL 工具 `computer_batch(observation_id, commands: list[str])`——上限 12 条（覆盖 L3，超限整批拒绝 `none ran`），`type <literal>` 保留首空格后的原样字符免去转义，容错 `click(x, y)`、`double X Y`、`right_click X Y`、`press ctrl+shift+p` 以及常见键名别名，解析后在同一 `LiveControlGate` 下全量预校验再派发。

首轮命中指模型在第一次交互中无工具错误地完成任务，一轮内可以连续调用多个工具。最终命中按整个会话的派发序列判定。work calls 统计顶层工作调用，不含 CodeAct 内部调用。E2E 从会话建立后开始计时，到交互结束为止。

三个实时模型各跑 24 场，共 **72 个真实会话**（每个模型、每道题、每臂各一次，不做重试；3 次不连续的启动期 `RealtimeError` 保留在分母中）：

| 模型                    | 方案             | L1 / L2 / L3 / L4     | 首轮命中 | 最终命中 | P50 E2E |
| ----------------------- | ---------------- | --------------------- | -------: | -------: | ------: |
| `gemini-4-live` (`low`) | `atomic_codeact` | 2/3 · 3/3 · 3/3 · 2/3 |    83.3% |    10/12 |  16.74s |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   | 3/3 · 3/3 · 2/3 · 3/3 |    83.3% |    11/12 |  14.38s |
| `gemini-3.8-live`       | `atomic_codeact` | 2/3 · 2/3 · 2/3 · 1/3 |    58.3% |     7/12 |   9.76s |
| `gemini-3.8-live`       | `dsl_batch_v2`   | 1/3 · 3/3 · 2/3 · 2/3 |    33.3% |     8/12 |   5.82s |
| `gpt-realtime-2.1`      | `atomic_codeact` | 1/3 · 0/3 · 0/3 · 0/3 |     8.3% |     1/12 |   9.75s |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   | 1/3 · 0/3 · 0/3 · 0/3 |     0.0% |     1/12 |   9.21s |

缓存 token 单独列示，不重复计入输入总数。输出后的括号标出上报用量的会话数，破折号表示未上报。

| 模型                    | 方案             | 使用 CodeAct | 平均 work calls |     观测输入 (缓存) / 输出 tokens |
| ----------------------- | ---------------- | -----------: | --------------: | --------------------------------: |
| `gemini-4-live` (`low`) | `atomic_codeact` |          75% |            1.17 |       416,326 (—) / 6,307 (11/12) |
| `gemini-4-live` (`low`) | `dsl_batch_v2`   |           0% |            1.42 |       342,287 (—) / 4,781 (12/12) |
| `gemini-3.8-live`       | `atomic_codeact` |          50% |            2.50 |        917,999 (219,136) / 23,514 |
| `gemini-3.8-live`       | `dsl_batch_v2`   |           0% |            2.42 |        761,505 (217,088) / 19,438 |
| `gpt-realtime-2.1`      | `atomic_codeact` |          25% |            3.58 | 455,740 (373,682) / 8,774 (10/12) |
| `gpt-realtime-2.1`      | `dsl_batch_v2`   |           0% |            1.58 |         228,101 (154,047) / 7,653 |

![三个模型在两种方案下的最终命中、首轮命中、端到端延迟中位数和观测输入 token 总量。](core12-results.svg "图 2. 两款 Gemini 用 DSL 都多命中一题。首轮命中上，Gemini 4 两臂持平，Gemini 3.8 用原子工具加 CodeAct 多命中三题。")

从这组数据能直接读出几件事：

- **成功率基本持平，首轮命中 `atomic_codeact` 更高**：总最终命中 `atomic_codeact` 18/36（剔除 3 次启动错误为 18/33，54.5%），`dsl_batch_v2` 20/36（55.6%）；36 组配对中双中 16、双失 14、atomic 独中 2、DSL 独中 4。首轮命中上，`atomic_codeact` 是 18/36（50.0%），高于 `dsl_batch_v2` 的 14/36（38.9%）。即便做了宽容解析，DSL 还是触发了 6 次 `dsl_validation` 错误（其中 5 次在 `gemini-3.8-live`），靠修复才把最终命中拉回来；33 次成功启动的 `atomic_codeact` 只出现 1 次 `codeact_runtime` 报错。
- **`gemini-4-live` 对两类工具的分流很自然**：成功启动的 11 个会话命中 10 个。L1 成功启动的会话都直调单步工具（0% CodeAct），L2–L4 全部进 `run_code`（100% CodeAct），L2 和 L3 6/6 全中，零报错、零修复，平均 work calls（1.17）还低于 DSL（1.42）。`gemini-3.8-live` 在 L1 不用 CodeAct，L2 和 L3 全用。
- **DSL 的收益主要在上下文体积和延迟**：顶层声明从 22.7 KB 降到 13.1 KB（Gemini），两款 Gemini 的观测输入 token 总量分别少了 17.8% 和 17.0%（Gemini 4 两臂分别有 11 和 12 个会话上报），P50 延迟快 2.4 秒（Gemini 4）到 3.9 秒（Gemini 3.8）。这点差距不足以支撑在 Harness 里再养一套和 CodeAct 并行的 DSL。

另外，3 次启动期 `RealtimeError`（OpenAI 2 次、Gemini 4 1 次）都落在 20 工具声明的 `atomic_codeact` 上，11 工具的 `dsl_batch_v2` 为 0 次。样本太小不能据此归因，但 Realtime 握手阶段的超时和重连值得继续观察。

## 我们看到的实际瓶颈

把 72 个会话里的失败原因展开后，真正限制 Live Computer Use 效果的不是工具语法，而是下面三件事：

1. **大分辨率下的 grounding 能力不够**：`gpt-realtime-2.1` 两臂各只中了 1/12——都是不需要坐标的纯文本输入题 `l1_extreme_literal`。两臂合计出现 15 次 `point_miss`（在 4 步搜索题上，第一步点击分别偏了 116 px 和 58 px）。把接口从原子工具/Python 换成 DSL，准确率变化是 0%。这也是为什么一些桌面应用不得不在应用层用无障碍树引用或外置 grounding 模型兜底定位。
2. **缺少原生的流式 I/O 与指令控制协议**：通用 Realtime / Live API 仍然要求桌面操作走回合式的 `function_call`。相比之下，Skydive 这类专用方案在 WebRTC 数据通道里直接走流式 `computer.commands`——每条命令绑定视频帧捕获时间戳，带 `begin`、`delta`、`ready`、`cancel` 状态，可以边生成边预览、被打断时即时撤回。通用 API 在协议层还没有这些原语。
3. **当前实时模型的智能上限**：面对密集控件、10 步操作链和跨工具状态恢复，实时模型的规划和纠错能力仍弱于非实时前沿模型。`gemini-3.8-live` 在两臂都出现了勾选完 5 个失败行、点击重试后又多点一下、或在无障碍树任务里跳过 `find` 的情况。

这三点靠应用层改工具语法解决不了，需要模型训练和流式协议层面的 co-design。在现有通用 Live API 的约束下，「原子桌面工具 + 现有 CodeAct」已经是比较合适的工程方案。

[^live-arch]: `a13n-envd` 屏幕流：[PR #2313](https://github.com/converge-ai-labs/agent-foundation/pull/2313)；Harness Live Desktop：[PR #2321](https://github.com/converge-ai-labs/agent-foundation/pull/2321)；Harness UI `/computer`：[PR #2323](https://github.com/converge-ai-labs/agent-foundation/pull/2323)；Service 与 Console：[PR #2325](https://github.com/converge-ai-labs/agent-foundation/pull/2325)。架构讨论见 [Issue #2391](https://github.com/converge-ai-labs/agent-foundation/issues/2391)。

[^pr-2547]: `computer_batch` tagged union 判别字段修复：[PR #2547](https://github.com/converge-ai-labs/agent-foundation/pull/2547)。

[^pr-2557]: 步骤与坐标对象严格校验：[PR #2557](https://github.com/converge-ai-labs/agent-foundation/pull/2557) 取代了 [PR #2552](https://github.com/converge-ai-labs/agent-foundation/pull/2552)。

[^pr-2569]: 规范小写键名 schema 与批处理提示统一：[PR #2569](https://github.com/converge-ai-labs/agent-foundation/pull/2569)。

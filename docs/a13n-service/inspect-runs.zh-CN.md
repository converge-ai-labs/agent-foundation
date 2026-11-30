---
title: 审查运行轨迹与持续优化 Agent
description: 在 Console 中深入分析 Token 消耗、首字延迟（TTFT）与工具调用轨迹，并通过结构化诊断发现（Findings）闭环优化 Agent 配置。
---

在 Console 中打开对话，切换到 **Debug**，检查运行状态、保存的配置、执行尝试和用量。这些记录不需要 trace 后端。查看模型和工具 span 或使用 Finding Agent 分析前，运维人员须另行配置 [trace 后端](configuration.md#logs-metrics-and-traces)。先核对证据，再提出改动。

## 用量

用 `GET /usage?session_id=...` 获取完整模型总量，用 `GET /usage/runs?session_id=...&limit=50` 获取运行分页明细。总量覆盖全部匹配记录，不受 UI 已加载运行数量影响。两个端点也支持按运行、线程和入库时间筛选。

`/usage` 返回 `{models:[...]}`。`/usage/runs` 返回 `{items:[{run_id,thread_id,run_number,models}],next_cursor}`。保持筛选条件不变，读取游标直到 null。运行按从早到晚排列，同一运行的模型组放在一起。`run_number` 计入该线程全部运行，包括没有用量的运行。

每个模型总量按保存价格记录请求数、token 和费用。缓存输入计入输入 token。无法归属的模型 key，以及完全没有计价记录的费用，为 null。`average_time_to_first_chunk_seconds` 对符合条件的已完成流式请求求平均。`output_tokens_per_second` 将完整输出 token 除以已完成且时长为正的请求总时长，包含非流式请求和首个分片之前的等待。缺少相应观测时，各指标为 null。

运行的 `usage_at_seal` 是结束时的用量。延迟报告仍进入 `/usage`，时间筛选按它们的入库时间选择。

## Trace

配置 [trace 后端](configuration.md#logs-metrics-and-traces)，再在 Console 打开 **Traces**，调查缓慢、昂贵或失败的执行。每次尝试导出 Harness span，包括内联子 agent。没有后端时，查询返回 `503 unavailable`。

1. 选择时间范围。
2. 按运行/线程/会话或根属性筛选。
3. 设置以秒为单位的耗时限制或以 USD 为单位的费用限制，再按**耗时**、**费用**或**开始时间**排序。
4. 打开 trace，检查相关 span 和证据。

例如，耗时最小值 `60`、费用最小值 `0.01`，按费用降序排列，可找到上报耗时至少一分钟、费用至少 $0.01 的 trace。范围包含边界。Trace 费用累加上报的 span 费用；缺失费用表示未知，trace 总量与 Service 运行账目独立。

调用 `/traces/search` 时，提供明确的 `started_after`、`started_before`、`order_by` 和 `direction`。使用 keyset 游标时保持筛选条件不变。查询有收集上限和 30 秒截止时间，超限时缩小范围或增加 ID 条件。结果受后端采样、入库和保留期影响，分页不会冻结变化的数据。Trace、span 和尝试端点见 [API 参考](api-reference/index.md)。

## 发现并改进执行问题

通过**洞察 → 发现**，把 trace 证据转化为经过审阅的改进：

1. 选择**分析 traces**，选择整个工作区、一个 Agent 或多个会话，然后设置检查项和时间范围，可补充**本次检查要求**。针对一条已结束 trace，使用**分析此 trace**。
2. 从**分析历史**打开分析运行，阅读摘要、证据及选择上限。
3. 打开发现项，选择**编辑审阅**，指定已确认、预期行为、证据不足或误判，填写**审阅理由**并**保存审阅**。
4. 对值得修改的发现项，选择**交给 Composer 审阅**，发送预填消息，检查建议，再按需要批准配置写入。

分析需要 trace 查询后端。启动时会自动维护内置 Finding Agent 所需的工具，保留你的模型、受支持的模型设置及补充指令，无需单独准备。选择过程最多扫描 100 个根节点，选择最多 20 条 trace。执行/恢复规则在扫描内优先选择失败运行及 error/fatal 根节点。计数分别统计纳入选择、实际读取与引用的 trace 数量；调整配置前请对照关联的 span 证据复核诊断结论。

在 `POST /api/v1/finding-analyses` 中使用 `attribute`，可按 Trace 列表支持的不以 `a13n.` 开头的根 span 属性筛选。最多指定八个 `key:value` 条件，所有条件须同时满足；值中可包含冒号。使用 `order.id` 等自定义业务键时，请将属性记录在根 span 上；Session 和 Run 标签单独保存。

```sh
curl -fsS "$A13N_URL/api/v1/finding-analyses" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: analyze-order-123' \
  -d '{"attribute":["order.id:123","deployment:production"],"max_traces":10}'
```

按工作区或 Session 分析时，先筛选再采样根 span。指定 `agent_id` 时，只搜索该 Agent 在时间窗内最近的 100 个已结束 Run；查找更早的匹配项时，可缩小时间窗或改用工作区范围。Console 的分析详情会显示记录的筛选条件，Finding Agent 会随分析目标收到这些条件。幂等重试会返回已接受的选择结果。`selection_truncated` 表示选择结果受到上限截断；没有匹配项时，API 返回错误，不启动分析。

通过 API 提交分析前，可用同一请求体调用 `POST /finding-analyses/preview`，查看符合条件的 Trace/Run 对及 `selection_truncated`。预览与启动分析要求相同的工作区权限，不会创建执行。`selected_traces` 为空表示在有界扫描范围内未找到符合条件的记录。将返回的 `selection` 提交到 `/finding-analyses`，并提供 `Idempotency-Key`，即可沿用已解析的时间范围。正式提交会根据当前数据重新选择并冻结目标，因此结果可能与预览不同。HTTP MCP 中对应的工具名为 `preview_finding_analysis`。

类别将可观测现象归为请求不清、指令问题、工具设计、工具使用、工具执行、回答质量、上下文缺失、流程问题和边界违规；具体根因请结合引用的 span 确认。符合权限策略的正常拒绝属于预期拦截；无依据的成功声明归入回答质量问题。

分析启动时会附上同一 agent 修订版本的一部分历史发现项和人工反馈。修改评审结论会清空旧理由，关闭或重开发现项会保留反馈。如果附带的记录不全，Finding Agent 可以补查历史发现项，读取当前的评审结论和备注。已接受的分析保留启动时的原始输入。

Finding Agent 可以对照用户请求、运行的最终回答和消息记录。判断一次失败是否已经恢复时，它可以查看各次执行尝试和保留的工具结果。它还可以按运行、线程或会话查找相关 trace，或在指定时段按耗时和成本筛选 trace。提交发现项前，它会打开所引用的 trace 核对证据。选定、读取和引用的数量分别统计。

分析运行页用于查看结果与控制：阅读摘要、停止进行中的工作，或从发现页开始新分析。普通聊天请使用 Finding Agent 的自定义副本。恢复过程保留同一个分析运行，读取已保留的工具结果，不重复已接受的操作。无法确定请求是否已被接受时，**重试上次请求**会重试原命令；**开始新分析**会将修改后的范围作为独立命令提交。外部提交方可调用 `POST /findings`，使用在工作空间/主体范围内唯一且稳定的 `source_key`。提交方负责 trace/span 引用；Service 校验所引运行和 agent 修订版本。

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
2. 按运行/线程/会话或根属性筛选。打开 **Agent 与 Skill**，按记录的 Agent ID、可用或已读取 Skill 的精确名称进一步筛选；排序搜索和后续分页也会保留全部条件。 在 **Metadata** 中可输入 `run.label.order_id` 等根属性名，也可选择当前页提供的建议；属性尚未在当前页出现时，仍可直接输入并查询。
3. 设置以秒为单位的耗时限制或以 USD 为单位的费用限制，再按**耗时**、**费用**或**开始时间**排序。
4. 打开 trace，检查相关 span 和证据。

例如，耗时最小值 `60`、费用最小值 `0.01`，按费用降序排列，可找到上报耗时至少一分钟、费用至少 $0.01 的 trace。范围包含边界。Trace 费用累加上报的 span 费用；缺失费用表示未知，trace 总量与 Service 运行账目独立。

调用 `/traces/search` 时，提供明确的 `started_after`、`started_before`、`order_by` 和 `direction`。使用 keyset 游标时保持筛选条件不变。查询有收集上限和 30 秒截止时间，超限时缩小范围或增加 ID 条件。结果受后端采样、入库和保留期影响，分页不会冻结变化的数据。Trace、span 和尝试端点见 [API 参考](api-reference/index.md)。

通过 API 或对应的 MCP 和平台工具调用 `/traces` 或 `/traces/search` 时，可以用 `agent_id` 筛选所属 Service 运行记录的 Agent，并与其他筛选条件一起使用。缺少 Agent 关联信息的 trace（包括旧记录）不会匹配此条件。排查历史 trace 时，可省略 `agent_id`，改用运行、线程或会话筛选。发现分析的筛选规则见下文。

查询已记录的 Skill 访问时，可向 `/traces` 或 `/traces/search` 传入 `skill_accessed=<名称>`；查询可用 Skill 时用 `skill_available=<名称>`，同时传入时必须都匹配。例如，`skill_accessed=review` 匹配根 span 中记录了读取名称 `review` 的 Trace。HTTP MCP 和原生 `list_traces` / `search_traces` 工具也支持这两个参数。请使用遥测中记录的完整名称（含命名空间），而非托管 Skill ID。名称区分大小写，最多 256 个 UTF-8 字节。

筛选只检查根 span 的遥测，每个列表最多保留 16 个名称。读取记录说明发生过访问，Skill 如何被应用需结合后续执行判断。缺失、截断或旧遥测可能使匹配项不可见，子 span 的活动也不会使根 span 命中。Langfuse 还需要 Harness 导出的 Skill 元数据别名。分页时应保持 Skill 条件不变。

要按业务标识查找 trace，可在线程中提交首条消息或后续输入时设置 `options.labels`。例如，提交 `{"options":{"labels":{"order_id":"order:123"}}}` 后，查询 `/traces` 或 `/traces/search` 时传入 `attribute=run.label.order_id:order:123`。筛选条件按原值精确匹配，也可以在「发现」中设置同样的条件。

- Service 在受理运行时保存标签。每次新的执行尝试都会把符合条件的标签以 `run.label.<key>` 的形式写入根 span。会话和线程有各自的标签，不参与导出。
- 最多导出 32 个标签。键不能为空，完整属性名最多 128 个字符，且不能含冒号；值最多占 256 个 UTF-8 字节。键或值含 ASCII 控制字符、无法用 UTF-8 编码，或疑似包含凭据时，Service 会跳过该标签。
- 即使关闭 trace 内容采集，也会导出这些标签。已导出的 trace 保留原有属性。

## 发现并改进执行问题

在**洞察 → 发现**中，可以按时间范围排查问题、复核 trace 证据，并追踪问题是否再次出现。使用前请配置 trace 查询后端。

1. 选择**分析 traces**，指定整个工作区、一个 Agent 或多个会话，再设置时间范围和检查项。需要时可填写 trace 属性、记录中的可用或已读取 Skill 名称，或分析指令。Skill 条件会与其他条件组合，并显示在分析历史详情中。要排查单条已结束的 trace，请使用**分析此 trace**。
2. 在**分析历史**中打开详情，查看范围、实际读取和引用的 trace 数量、新发现及复发记录。打开分析运行可查看结论及覆盖范围的限制。
3. 打开发现项，核实引用的 span 再编辑审阅。**复发记录**保留同一问题再次出现时的证据，原诊断和审阅备注保持不变。
4. 若要研究修复方案，选择**交给 Composer 审阅**，发送预填消息，核实配置改动后再决定是否批准。

如需定期排查，打开**自动分析 → 配置**，启用策略、选择频率，必要时限定到一个 Agent。**立即运行**按已保存的设置执行，并使用你的工作区权限。没有新的已结束运行时会跳过。点击最近一次分析的链接查看结果；**已覆盖至**显示下一轮检查的起点。启用自动重开时，关闭之后新出现并核实的证据可以重开已确认的发现项，原审阅结论和备注会保留。

API 的 `attribute` 最多接受八个筛选条件，每个条件都必须精确匹配根 span 上的一个属性。查询通过 `options.labels` 设置的业务标签时，使用 `run.label.<key>`；也可以查询 `deployment` 等不以保留前缀 `a13n.` 开头的自定义根 span 属性。

```sh
curl -fsS "${A13N_SERVICE_URL%/}/api/v1/finding-analyses" \
  -H "Authorization: Bearer $A13N_API_KEY" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: analyze-order-123' \
  -d '{"attribute":["run.label.order_id:order:123","deployment:production"]}'
```

通过 API 手动发起 Skill 专项分析时，可在请求体中加入 `"skill_accessed":"review"`、`"skill_available":"review"`，或同时指定两者。它们按记录的名称精确匹配，并与其他根属性条件组合使用；指定单个 `trace_id` 时走直接分析路径，不能再组合 Skill 条件。响应的 `scope` 和分析 Run 输入会保留已接受的条件，只有 Skill 条件相同的成功分析才会成为上次分析引用。省略字段或传入 null 可沿用原有的无 Skill 筛选行为。名称及采集范围的限制见 [Trace 筛选](#traces)；读取记录不代表 Skill 被成功应用。

Finding Agent 会在调查时查询当前运行、trace 和评审记录。即使时间范围内没有匹配 trace，也可以手动启动分析。如果不确定请求是否已受理，请用相同的请求键和请求体重试。外部提交方可调用 `POST /findings`，提供稳定的 `source_key` 和对应 Agent 修订版本的证据。

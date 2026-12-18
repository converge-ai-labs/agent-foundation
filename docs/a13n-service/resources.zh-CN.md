---
title: 工作空间资源模型与并发控制
description: 理解 Service 工作空间资源归属、基于 ETag/If-Match 的乐观并发更新、只写凭证安全语义以及运行期版本锁定。
---

创建项目笔记 agent 时，先连接 provider 账号，保存该 provider 下的模型，再在 agent 中选择模型。需要业务系统工具时添加连接，需要处理文件时添加环境模板。这些保存的对象就是**工作空间资源**。本页介绍如何识别、修改和停用它们。

具体创建步骤见[模型](models.md)、[工具与连接](tools.md)、[Skill](skills.md)、[环境](environments.md)、[记忆](memory.md)或[文件与 webhook](files-and-webhooks.md)。

## 工作空间

配置资源前先选定工作空间。每个资源只属于一个工作空间，且不能迁移；它只能引用同一工作空间的资源。例如，模型选择该工作空间中的模型 provider。请求其他工作空间中的资源会返回 `404`。

API 集合位于 `/api/v1` 下，例如 `/api/v1/agents`。凭据如何选择工作空间，见 [HTTP 约定](http.md#workspace)。创建和修改资源需要 `write` 权限；webhook 订阅需要 `admin` 权限。在 Console 中，通过**工作区设置 → 供应商**管理 provider 账号。

## 生命周期

根据修改对象选择操作：

| 修改                                            | 结果                                                                           |
| ----------------------------------------------- | ------------------------------------------------------------------------------ |
| 修改 provider、模型、连接、环境模板、订阅或记忆 | 直接修改实时资源。带版本字段发生变化时，`version` 增加；后续使用读取当前资源。 |
| 修改 agent 或 skill 配置                        | Service 发布不可变的编号修订版本。主记录标识资源，并选择默认修订版本。         |
| 修改 agent 或 skill 的名称、描述或标签          | 只修改主记录；配置修订版本保持不变。                                           |

Run 在被接纳时固定所用的修订版本。更改 agent 的默认版本后，后续未指定版本的 Run 使用新默认值，已接纳的 Run 继续使用各自固定的版本。Provider 和连接按当前状态使用，禁用后将无法发起新的使用。发布与当前默认版本相同的配置时，即使设置了 `make_default: false`，Service 也会以 `201` 返回原版本，主记录保持不变。

不再需要资源时，使用对应的停用操作：

| 资源           | 操作与结果                                                                      |
| -------------- | ------------------------------------------------------------------------------- |
| Provider、模型 | `PATCH {"enabled": false}` 阻止新的使用。未使用的 provider 还可以删除，见下文。 |
| 连接、环境模板 | `PATCH {"enabled": false}` 阻止新的使用。`POST …/revoke` 移除连接凭据。         |
| Agent、skill   | `POST …/archive` 保留主记录和版本历史；`POST …/unarchive` 恢复可用状态。        |
| 资产           | `DELETE` 停用资产，但保留供历史读取的内容。                                     |
| 订阅、环境     | 使用该类型的 `DELETE` 操作。                                                    |
| 独立记忆       | `DELETE` 移除挂载、文件和历史，或清空记录命名空间。参阅[记忆](memory.md)。      |

## 通用约定

在模型路径和 agent 配置中使用**模型 key**。Key 不可修改，且在工作空间内唯一：长度 1–128，由小写字母、数字、`-` 和 `.` 组成，以字母或数字开头（`^[a-z0-9][a-z0-9.-]{0,127}$`）。模型视图没有 `id`。其他资源使用带类型前缀的 ID，例如 agent 的 `ap_…` 和 skill 的 `sk_…`；修订版本也有各自的 ID。

更新前读取资源并保留 ETag，将原值作为 `If-Match` 提交。过期值返回 `412`，缺少必填值返回 `428`。按[条件更新示例](http.md#concurrency-control)操作，再次读取资源确认结果。

Agent、Skill 和环境模板最多可用 32 个 `labels` 来组织资源。通过 `?label=key:value` 筛选，最多八个条件需全部匹配。Agent 和 Skill 列表还接受 `q`，用于不区分大小写的名称或描述搜索，以及 `archived=true|false`。视图包含创建者、修改者 ID 和时间戳；[审计记录](identity.md#audit)记录资源变更。

## Provider

Provider 保存一个配置好的后端账号。按工作需要选择类型：

| 类别          | 用途                                               |
| ------------- | -------------------------------------------------- |
| `model`       | [模型推理](models.md)                              |
| `web`         | [Web 搜索和抓取](tools.md#web-search-and-scrape)   |
| `environment` | [执行环境](environments.md)                        |
| `connector`   | [Connector 连接](tools.md#composio-connections)    |
| `memory`      | [记录型记忆](standalone-memory.md#record-memories) |
| `browser`     | [托管浏览器账号](browsers.md)                      |

1. 打开**工作区设置 → 供应商**，选择类别，添加所需类型的 provider。
2. 填写配置和凭据。Console 根据 `GET /api/v1/provider-types/{kind}` 构建表单：响应包含配置和凭据的 JSON Schema、凭据要求和设置链接。模型类型还描述 API 和参数；web 类型列出操作；环境类型描述配方和生命周期支持。
3. 保存 provider，在创建依赖它的模型、连接、模板或记忆时使用其 ID。API 客户端向 `/{kind}-providers` 提交 `type`、`name`、`config` 和该类型要求的凭据。
4. 支持时先运行 provider 测试，再验证实际流程。`POST …/{provider_id}/test` 需要 `run` 权限，返回 `succeeded`、`failed` 或 `unsupported`。连通性探测通过后，建议在真实 Agent 会话中试跑一次任务，以完整验证模型与工具权限。

`unsupported` 表示该类型没有探测功能，应通过运行验证。Web 类型没有探测；环境类型中仅 Docker 支持测试，只 ping 引擎，不创建资源。模型类型使用其声明的连接探测；记忆 provider 会列出一个未被任何记忆使用的命名空间中的一页数据。

轮换凭据或更换端点时，注意以下更新规则：

- 凭据加密保存且只写，视图仅返回 `credential_configured` 字段以标明是否已配置。`PATCH` 中提交 `credential` 会替换凭据，传入 `null` 会移除，省略则保留。
- 修改 `config`（包括 Base URL）会保留未提交的凭据和模型 provider 额外请求头。空 `extra_headers` 也保留已存值；将指定请求头设为 `null` 才会移除。新配置必须允许保留的凭据和请求头名称。
- 端点必须通过部署的[出站策略](configuration.md#outbound-requests)。明文 HTTP 需要显式允许源地址。该策略允许私有 IP 地址；网络限制应在部署边界实施。

使用 `PATCH {"enabled": false}` 禁用 provider，停止新的使用，已有环境仍会继续维护。要移除未使用的 provider，打开编辑对话框，选择**删除**并确认。此操作永久移除 Service 中的配置和凭据，上游账号及原生资源保持原状。如果其他资源、保留的配置或待完成的清理操作仍引用该 provider，删除请求会返回 `provider_in_use`；此时可以先禁用它。删除前可在[环境 provider](environments.md#providers)中查看引用它的模板和环境。

## 出站凭据

出站凭据保存供 Envd 受控 HTTPS 请求使用的静态令牌。每个凭据属于一个工作空间，ID 以 `ecred_` 开头。创建、编辑、轮换和撤销均需要工作空间 `write` 权限。令牌值加密保存且只写，资源查询仅返回元数据和版本。

在 Console 中打开**能力 → 凭据**。选择**添加凭据**创建令牌资源，然后进入详情页修改名称和说明、轮换令牌或查看 Session 应用状态。**配置**页签显示不可修改的域名和撤销入口。令牌输入框不预填旧值，关闭弹窗后清空；已保存的值无法读取。保存成功只表示 Service 已保存页面显示的版本。**同步活跃 Session**请求异步重试，不会连接空闲 Session。应用状态区域在打开期间每 10 秒刷新。环境详情也提供**凭据**区域。展开后可查看该环境中的凭据引用和应用状态。

1. 通过 `POST /api/v1/egress-credentials` 创建资源，提交 `name`、可选的 `description`、`allowed_hosts` 和 `value`。允许域名必须是准确的 ASCII DNS 名称，例如 `api.github.com`；不接受 URL、IP 地址或通配符。Token 长度为 1–8192 个 UTF-8 字节，不能包含 ASCII 控制字符。
2. 读取资源并保留 ETag。通过 `PATCH /api/v1/egress-credentials/{id}` 携带 `If-Match` 修改名称或说明。允许域名创建后固定；需要修改时创建新资源。
3. 通过 `PUT /api/v1/egress-credentials/{id}/value` 携带 `If-Match` 和 `{"value": "<新 token>"}` 轮换。响应返回 `202` 和新的 `credential_version`。编辑元数据只增加普通 `version`。
4. 通过 `POST /api/v1/egress-credentials/{id}/revoke` 携带 `If-Match` 撤销。此操作清空存储的值，并永久标记凭据已撤销。需要继续使用时创建新资源；不提供恢复或硬删除操作。

通过 `GET /api/v1/egress-credentials/{id}/sessions` 查看各 Session 的凭据应用状态，或通过 `GET /api/v1/environments/{id}/credential-sessions` 查看一个环境。分页时保持查询目标不变，使用 `next_cursor` 继续。`applied` 表示记录中的原生 Session 已确认应用当前版本，此状态不检测连接是否在线。`pending` 和 `retry` 对应仍在跟踪的执行，分别等待同步或重试；`on_next_use` 等待下次连接，`on_create` 等待创建原生 Session，`unknown` 表示无法确认当前 Session。只有 Session 应用了撤销后的凭据版本，才确认该 Session 已完成撤销。

`POST /api/v1/egress-credentials/{id}/sync` 需要工作空间 `write` 权限。Service 请求活跃 Session 的持有者重新检查版本后返回 `202`。此操作适用于有效和已撤销的凭据，保持资源版本不变，无需 `If-Match`，也不会连接空闲的 Session。请通过上述接口查询各 Session 的应用状态，跟踪更新进度。

`202` 表示 Service 已保存轮换或撤销操作，并将 Session 更新加入异步队列。如果令牌泄露，还应到上游服务商处撤销令牌。Agent 平台工具和管理 MCP 均不提供凭据写操作；MCP 只提供元数据查询。

为 Agent 选择凭据时，在编辑页打开**环境 → 默认 Session 配置**。设置受控 HTTPS 出网、允许的目标，以及凭据绑定，例如为 `api.github.com` 配置 `GH_TOKEN`。使用目标白名单时，每个注入域名也必须加入允许的目标。**Agent 使用说明预览**展示变量名和命令示例。保存 Agent 后，新建主环境绑定会使用这些默认值；已有会话的环境绑定保留自己的配置。**编辑 Session JSON**可以修改其他 Session 设置，先应用到草稿，再保存 Agent。跨工作空间导入 Agent 时，需要选择目标工作空间中可用的凭据。

对于已有会话，可在环境挂载项中打开 **Session 配置**，查看或修改该绑定的持久配置。保存需要工作空间 `run` 权限，修改对后续 Run 生效。已接纳的 Run 保留原配置；已有任务仍在使用该绑定时，新 Run 不能替换其 Session 策略。保存发生冲突时，草稿会保留。加载当前版本，比对草稿后再保存。在 Run 详情中展开**环境与记忆 → 本次 Session 配置**，查看该 Run 接纳时固定的引用。页面同时显示凭据资源的当前版本，便于与本次 Run 的配置快照对照。

每个应用状态分页都包含全量 `summary` 统计，Console 将其展示在分页明细上方。同一绑定版本即使配置多个变量，也只计一次；选中的凭据全部应用后，才计为已确认。统计还分别显示等待活跃同步、重试、下次使用、创建及状态未确认的数量，不会为统计探测原生连接。

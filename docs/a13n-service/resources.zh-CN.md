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

出站凭据让 Envd Session 可以向指定域名发起经过认证的 HTTPS 请求。工作空间可以直接保存令牌，也可以引用外部机密管理器中的值。两种来源在 Agent 和 Session 的绑定中都使用同一个 `ecred_…` ID。

1. 在 Console 打开**能力 → 凭据 → 机密存储**，选择**添加机密存储**。选好后端，提供**工作空间凭据**，或选择该工作空间可用的**运维配置档案**。有工作空间 `run` 权限的用户可以选择**测试连接**，检查认证是否有效，无需选定某个机密。
2. 在**出站凭据**页签选择**添加凭据**，填写名称和准确的允许域名，再选择**外部机密存储**。选择一个已启用的存储，填写上游键；表单要求时填写字段（例如 Vault KV v2 条目中的 `token`），后端支持时也可填写版本以固定取值。要直接输入令牌，请选择**内联值**。
3. 按下文说明，在 Agent 或 Session 配置中绑定凭据。打开凭据详情中的 **Session 应用状态**页签，确认各 Session 已应用的版本。页面打开时每 10 秒刷新一次；要查看单个环境，可以展开环境详情的**凭据**区域。

```mermaid
flowchart TD
  Admin[工作空间写入者] --> Cred[出站凭据]
  Cred -->|内联| Inline[加密令牌]
  Cred -->|外部| Store[工作空间机密存储]
  Store --> Backend[机密管理器]
  Cred --> Session[Envd Session]
  class Admin app
  class Cred,Session a13n
  class Inline,Store store
  class Backend ext
```

**存储认证。** 两种模式都创建工作空间范围内的 `secret_stores` 资源，共用同一套 API 和列表。在工作空间凭据模式下，Service 加密保存后端认证信息；只改名称、说明或启用状态会保留原凭据，改动后端配置时需要提交完整的新凭据。在运维配置档案模式下，运维人员通过 `secrets.profiles` 管理后端配置和凭据，为每个档案配置包含 `{workspace_id}` 的键前缀模板，或显式设置互不重叠的工作空间绑定。每个配置档案默认信任自身配置的端点来源；要让工作空间自行创建的存储也能信任这些来源，请将其加入 `secrets.allowed_origins`。私有后端使用准确的 HTTPS 来源；HTTP 仅限受信任的回环来源。配置字段见[配置参考](configuration-reference.md)中的 `secrets` 部分。

Doppler（`doppler`）、Bitwarden Secrets Manager（`bitwarden_sm`）、1Password Connect（`onepassword_connect`）和 1Password Cloud（`onepassword_sdk`）的配置档案必须显式设置 `workspace_bindings`，不支持 `key_prefix_template`。在每个工作空间的绑定中填写对应的容器标识，共享配置档案的 `config` 中则省略该字段：Doppler 的 `config`、Bitwarden 的 `project_id` 或 1Password 的 `vault_id`。

| 传输方式                 | 内置机密管理器                                                                                                                                                                                                                        |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 受控 HTTPS               | HashiCorp Vault / OpenBao KV v2（`vault_kv2`）、Google Cloud Secret Manager（`gcp_secret_manager`）、Azure Key Vault（`azure_key_vault`）、1Password Connect（`onepassword_connect`）、Infisical（`infisical`）、Doppler（`doppler`） |
| 受控 HTTPS 与 AWS SigV4  | AWS Secrets Manager（`aws_secrets_manager`）、AWS Systems Manager Parameter Store（`aws_ssm`）                                                                                                                                        |
| 隔离运行的原生零知识 SDK | Bitwarden Secrets Manager（`bitwarden_sm`）、1Password Cloud（`onepassword_sdk`）                                                                                                                                                     |

**原地轮换。** 选择**轮换凭据**，然后选择所需来源。内联值和外部引用可双向切换，凭据 ID、允许域名和现有绑定保持不变。轮换成功后凭据版本递增，可在 Session 应用状态中追踪更新。定位信息和令牌只写，轮换表单不会预填旧值。

**上游轮换后刷新。** 选择**刷新外部机密**，或配置上游轮换 Webhook，使用具有工作空间 `write` 权限的 API 密钥调用 `POST /api/v1/egress-credentials/{id}/refresh`。对于有效的外部凭据，Service 会重新读取上游值，并在值变化、消失或恢复时递增凭据版本。Service 默认每五分钟检查活跃 Session 使用的外部凭据（`secrets.refresh_seconds`）；空闲 Session 在下次使用时获取更新。**同步活跃 Session**会再次检查应用状态，保持资源版本不变，也不会连接空闲 Session。

```bash
curl --fail-with-body -X POST \
  -H "Authorization: Bearer $SERVICE_API_KEY" \
  "$SERVICE_URL/api/v1/egress-credentials/$EGRESS_CREDENTIAL_ID/refresh"
```

**安全边界。** 工作空间 `read` 权限可查看元数据，`run` 可测试连接，`write` 可管理存储和凭据。删除存储前须移除对它的所有凭据引用。凭据页面显示来源和存储标识；Service 保护令牌和外部定位信息，明文不会进入 Agent 上下文或客户机进程环境。解析出的值只能用于凭据允许的 DNS 域名。直接请求走受控来源，原生 SDK 在独立进程中运行。

**HTTP 生命周期。** 使用 `POST /api/v1/egress-credentials` 创建凭据，提交 `name`、可选的 `description`、`allowed_hosts` 中的准确 DNS 域名，以及 `value` 或 `secret_ref` 二者之一。引用包含 `store_id`、`key` 和可选的 `field`、`version`；后端 schema 决定是否必填字段。令牌长度为 1–8192 个 UTF-8 字节，不含 ASCII 控制字符。保存 ETag，修改元数据（`PATCH /api/v1/egress-credentials/{id}`）、轮换（`PUT /api/v1/egress-credentials/{id}/value`，可选任一来源）或撤销（`POST /api/v1/egress-credentials/{id}/revoke`）时携带 `If-Match`。撤销会永久清除令牌或引用；重新启用访问时请创建新凭据。令牌泄露时也应在上游撤销。

通过 `GET /api/v1/egress-credentials/{id}/sessions` 查看各 Session 的凭据应用状态，或通过 `GET /api/v1/environments/{id}/credential-sessions` 查看一个环境。分页时保持查询目标不变，使用 `next_cursor` 继续。`applied` 表示记录中的原生 Session 已确认应用当前版本，此状态不检测连接是否在线。`pending` 和 `retry` 对应仍在跟踪的执行，分别等待同步或重试；`on_next_use` 等待下次连接，`on_create` 等待创建原生 Session，`unknown` 表示无法确认当前 Session。只有 Session 应用了撤销后的凭据版本，才确认该 Session 已完成撤销。

`POST /api/v1/egress-credentials/{id}/sync` 需要工作空间 `write` 权限。Service 请求活跃 Session 的持有者重新检查版本后返回 `202`。此操作适用于有效和已撤销的凭据，保持资源版本不变，无需 `If-Match`，也不会连接空闲的 Session。请通过上述接口查询各 Session 的应用状态，跟踪更新进度。

`202` 表示 Service 已保存轮换或撤销操作，并将 Session 更新加入异步队列。如果令牌泄露，还应到上游服务商处撤销令牌。Agent 平台工具和管理 MCP 均不提供凭据写操作；MCP 只提供元数据查询。

为 Agent 选择凭据时，在编辑页打开**环境 → 默认 Session 配置**。设置受控 HTTPS 出网、允许的目标，以及凭据绑定，例如为 `api.github.com` 配置 `GH_TOKEN`。使用目标白名单时，每个注入域名也必须加入允许的目标。**Agent 使用说明预览**展示变量名和命令示例。保存 Agent 后，新建主环境绑定会使用这些默认值；已有会话的环境绑定保留自己的配置。**编辑 Session JSON**可以修改其他 Session 设置，先应用到草稿，再保存 Agent。跨工作空间导入 Agent 时，需要选择目标工作空间中可用的凭据。

对于已有会话，可在环境挂载项中打开 **Session 配置**，查看或修改该绑定的持久配置。保存需要工作空间 `run` 权限，修改对后续 Run 生效。已接纳的 Run 保留原配置；已有任务仍在使用该绑定时，新 Run 不能替换其 Session 策略。保存发生冲突时，草稿会保留。加载当前版本，比对草稿后再保存。在 Run 详情中展开**环境与记忆 → 本次 Session 配置**，查看该 Run 接纳时固定的引用。页面同时显示凭据资源的当前版本，便于与本次 Run 的配置快照对照。

每个应用状态分页都包含全量 `summary` 统计，Console 将其展示在分页明细上方。同一绑定版本即使配置多个变量，也只计一次；选中的凭据全部应用后，才计为已确认。统计还分别显示等待活跃同步、重试、下次使用、创建及状态未确认的数量，不会为统计探测原生连接。

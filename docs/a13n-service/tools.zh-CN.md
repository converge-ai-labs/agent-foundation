---
title: 工具与连接
description: 在 Service 中挂载内置能力、接入远程 Model Context Protocol (MCP) 服务器、配置 OAuth 授权并启用动态工具发现。
---

Service 中的智能体通过**内置工具集**、**平台工具**以及**连接（Connections）**（远程 MCP 服务器与 Composio SaaS 连接器）与运行环境、互联网和业务系统交互。

## 内置工具集

通过 `GET /api/v1/toolsets` 查看部署支持的完整工具集目录，并在智能体版本上按需启用：

| 工具集     | 提供的能力                                                | 前提条件                                    |
| ---------- | --------------------------------------------------------- | ------------------------------------------- |
| `files`    | 查看、搜索、读取与编辑工作区文件                          | 挂载[运行环境](environments.md)（默认开启） |
| `shell`    | 执行命令并管理进程                                        | 挂载[运行环境](environments.md)（默认开启） |
| `computer` | 桌面截图、鼠标键盘控制与无障碍树                          | 支持桌面的沙箱模板                          |
| `web`      | `search`、`scrape`、`fetch` 与 `download`                 | 搜索/抓取使用模型原生或 Web 提供方          |
| `memory`   | 读写已挂载的记忆空间文档与记录                            | 挂载[记忆空间](memory.md)                   |
| `assets`   | 将环境中的产物发布到工作区资产存储                        | 在智能体版本上启用                          |
| `browser`  | 自动化控制托管或外部接入的 Chromium [浏览器](browsers.md) | 线程浏览器绑定                              |

## 平台工具

在智能体配置的 **工具 → 平台工具** 中按组启用平台工具（`agents`、`models`、`connections`、`skills`、`environment_templates`、`schedules`、`providers`、`execution`），让智能体在调用方工作区权限内查询或管理平台资源（读取默认自动放行，修改操作默认请求审批）。

在**高级 → 工具提供方式**中，**平台工具**统一控制所选平台工具集的发现方式。选择**按需发现工具 → 按来源自动分组**后，每个包含可用工具的工具集对应一个发现组。用**自定义分组**可以把智能体、模型等相关工具集合并到一组。通过 API 配置时，在 `tool_search.groups.<name>.platform_groups` 中填写工具集键，例如 `["agents", "models"]`。

内置的 Agent Composer 采用**按来源自动分组**，按需加载平台工具定义。已有工作区可将候选 Composer 修订版设为默认版本，以启用这项设置。

## 联网搜索与抓取

在智能体 `web` 工具集中分别为 `search` 和 `scrape` 配置有序 `backends` 列表。将 `"native"` 放在首位可优先使用模型原生能力（实时网页访问默认开启，设为 `native.external_web_access: false` 可限制仅使用缓存结果），并在 **Providers → Add provider** 创建第三方提供方（Tavily、Brave Search、Firecrawl、Exa 等）加入列表作为主机执行或回退后端：

```json
{
  "toolsets": {
    "web": {
      "enabled": true,
      "tools": {
        "search": {
          "enabled": true,
          "config": {"backends": ["native", "wprov_search_123"], "max_results": 5}
        },
        "fetch": {"enabled": true}
      }
    }
  }
}
```

## 连接

如果正在选择扩展方式，可参考 [MCP、Agent Skills 与 ACP 的对比](https://a13n.dev/blog/zh-CN/mcp-vs-skills-vs-acp/)，判断需要接入外部工具、复用操作流程，还是对接独立的运行时。

在 **Connections → New connection** 或通过 `POST /api/v1/connections` 注册共享的远程 Streamable HTTP MCP 服务器或 SaaS 连接器（创建需 `write`，使用需 `run`）：

```json
{
  "type": "mcp",
  "name": "Internal Knowledge Base",
  "auth": "bearer",
  "config": {
    "url": "https://mcp.internal.corp/v1",
    "tools": ["query_handbook", "search_docs"]
  },
  "credential": {"token": "secret_mcp_token_xyz"}
}
```

- 在连接菜单选择「归档」后，默认列表和智能体的新增连接选项会隐藏该连接。已引用它的智能体和事件订阅可继续使用。在状态筛选中选择「已归档」可找到它，再选择「取消归档」即可恢复显示。
- **认证方式：** 支持 `none`、`bearer`、`headers` 与 `oauth`（`authorization_code` 浏览器授权或 `client_credentials` 机器授权，自动刷新令牌）。可通过 `POST /api/v1/connections/{id}/test` 测试连通性，通过 `GET /api/v1/connections/{id}/tools` 查看已发现的工具 Schema。
- **服务器指令：** 可通过 API 设置 `config.authority`，也可在 Console 的 **新建连接** 或 **详情** 中选择 **服务器指令**。`operator`（系统指令，默认）在直连时作为系统指令，`user` 作为用户级上下文，`none` 仅作为参考数据，不具备指令效力。通过 Tool Search 分组延迟发现时，`operator` 的文本会随发现结果返回。更改此设置会保留凭据和工具权限。 设为 `user` 或 `none` 时，模型将工具目录视为数据，并通过本地定义门控（Definition Gate）调用工具。目标工具的标识和执行权限保持不变。若要使用由模型提供商执行的原生 MCP、显式代理 Tool Search 分组或 Live 会话，请选择 `operator`。 每次成功的门控调用占用 `tool_calls_limit` 的两个名额。审批时不能修改原始参数。
- **绑定到智能体：** 在 `connection_tools` 中引用连接并配置默认 `permission`（`"ask"`、`"allow"`、`"deny"`）及单工具 `permissions` 覆盖；非敏感上下文头可通过会话/线程的 `mcp_headers` 透传。禁用连接会立即阻断后续调用。
- **大规模工具发现：** 在智能体上配置 `tool_search`（`{"mode": "native", "sources": {}}` 或按业务领域划分的 `groups`），按需动态加载工具定义。交互式工具界面见[嵌入 MCP Apps](mcp-apps.md)。 自动代理 Tool Search 会跳过这些连接，保留其原有工具名前缀。

### Composio 连接

在工作区设置中添加 `composio` 连接器提供方，随后在 **Connections** 中选择目标 SaaS 应用（Jira、Slack、GitHub、Google Drive 等），完成浏览器 OAuth 授权后加入 `connection_tools`。

### MCP 服务器推荐

[集成目录](https://a13n.dev/integrations/)提供配置示例。[GitHub MCP 指南](https://a13n.dev/integrations/github/)介绍如何配置 Bearer 令牌并验证拉取请求的读取权限（均为英文）。第三方提供商可按[贡献指南](https://github.com/converge-ai-labs/agent-foundation/blob/main/CONTRIBUTING.md#mcp-integrations)提交社区条目。

运维人员可在 `service.toml` 中预置推荐企业 MCP 服务器卡片：

```toml title="service.toml"
[[providers.mcp_servers]]
key = "internal-handbook"
name = "Enterprise Handbook"
description = "Internal company wiki and documentation search"
url = "https://mcp.internal.corp/handbook"
auth = "oauth"
```

## 从业务后端调用连接工具

在 Console 的「工作空间设置 → 服务账号」打开目标账号，在「连接访问权限」勾选需要的连接。列表只显示已连接、已启用且未归档的连接。同名连接可通过 ID 和创建时间区分，也可点击「详情」查看。保存立即生效，授权覆盖连接开放的全部工具，包括写入工具。取消勾选即可撤销。已有的逐工具部署授权会显示为「仅限配置中指定的工具」，修改前继续按原范围生效。服务账号仍需拥有工作空间运行权限。

业务后端用该服务账号的 API key 请求 `POST /api/v1/connections/{connection_id}/tools/{tool_name}/execute`，请求体例如 `{"arguments":{"project_id":"123"}}`。Control 使用连接已有的凭据调用 Composio 或 Remote MCP 工具。

每次请求独立执行，同步返回 call_id 和状态。Composio 结果在 result.data，MCP 结果在 result.data 和 result.content。结果超过 8 MiB 时返回 result_too_large。可以用 call_id 查执行日志。日志只包含调用标识、工作空间、调用方、连接、工具名、状态和原因。写操作结果未知时，请先检查上游状态，再决定是否重新发起调用。
